"""Environment diagnostics helper for CapCap System Doctor (offline, safe)."""
from __future__ import annotations

from dataclasses import dataclass
import importlib.util
import os
from pathlib import Path
import shutil
import sys
import tempfile
from typing import Iterable


@dataclass(frozen=True)
class DoctorCheck:
    key: str
    label: str
    status: str  # "ok" | "warn" | "error"
    detail: str
    hint: str = ""


def _check_binary(key: str, label: str, getter_name: str, fallback_cmd: str, hint: str) -> DoctorCheck:
    path = ""
    try:
        import video_processor
        getter = getattr(video_processor, getter_name, None)
        if callable(getter):
            path = str(getter() or "")
    except Exception:
        path = ""
    if not path or not os.path.isfile(path):
        path = ""
        try:
            from app.runtime_paths import bin_path
            candidate = str(bin_path("ffmpeg", f"{fallback_cmd}.exe") or "")
            if candidate and os.path.isfile(candidate):
                path = candidate
        except Exception:
            path = ""
    if not path or not os.path.isfile(path):
        path = shutil.which(fallback_cmd) or ""
    if path and os.path.isfile(path):
        return DoctorCheck(key, label, "ok", path, "")
    return DoctorCheck(key, label, "error", "Not found", hint)


def _check_mpv() -> DoctorCheck:
    try:
        try:
            from ui.utils.media_backend import is_mpv_backend_available
        except ImportError:
            from utils.media_backend import is_mpv_backend_available
        if is_mpv_backend_available():
            return DoctorCheck("mpv", "libmpv Preview", "ok", "Available", "")
        return DoctorCheck(
            "mpv",
            "libmpv Preview",
            "warn",
            "Unavailable (fallback to Qt player)",
            "Place libmpv-2.dll in the application folder or install mpv for smooth EDL preview.",
        )
    except Exception as exc:
        return DoctorCheck(
            "mpv",
            "libmpv Preview",
            "warn",
            f"Check failed: {exc}",
            "Verify mpv runtime installation.",
        )


def _check_gpu() -> DoctorCheck:
    backends: list[str] = []
    if importlib.util.find_spec("onnxruntime") is not None:
        try:
            import onnxruntime
            if "CUDAExecutionProvider" in onnxruntime.get_available_providers():
                backends.append("ONNX Runtime CUDA")
        except Exception:
            pass
    if importlib.util.find_spec("ctranslate2") is not None:
        try:
            import ctranslate2
            count = int(ctranslate2.get_cuda_device_count() or 0)
            if count > 0:
                backends.append(f"CTranslate2 CUDA ({count})")
        except Exception:
            pass
    if importlib.util.find_spec("torch") is not None:
        try:
            import torch
            if torch.cuda.is_available():
                backends.append(f"PyTorch ({torch.cuda.get_device_name(0)})")
        except Exception:
            pass
    if backends:
        return DoctorCheck("gpu", "GPU / CUDA", "ok", " · ".join(backends), "")
    return DoctorCheck(
        "gpu",
        "GPU / CUDA",
        "warn",
        "CPU mode (CUDA unavailable)",
        "Check NVIDIA driver / CUDA runtime if you have a supported GPU.",
    )


def _check_rapidocr() -> DoctorCheck:
    if importlib.util.find_spec("rapidocr") is not None:
        return DoctorCheck("ocr", "RapidOCR", "ok", "Installed (rapidocr)", "")
    if importlib.util.find_spec("rapidocr_onnxruntime") is not None:
        return DoctorCheck("ocr", "RapidOCR", "ok", "Installed (rapidocr_onnxruntime)", "")
    return DoctorCheck(
        "ocr",
        "RapidOCR",
        "warn",
        "Not installed",
        "Install rapidocr to enable hard-subtitle OCR.",
    )


def _check_browser_extension(root: Path) -> DoctorCheck:
    candidates = [root / "browser_extension"]
    if getattr(sys, "frozen", False):
        try:
            from app.utils.browser_extension_utils import get_browser_extension_dir
            bundled = get_browser_extension_dir()
            if bundled:
                candidates.append(Path(bundled))
        except Exception:
            pass
    for ext_dir in candidates:
        manifest = ext_dir / "manifest.json"
        content = ext_dir / "content.js"
        if manifest.is_file() and content.is_file():
            return DoctorCheck("extension", "Browser Extension", "ok", str(ext_dir), "")
    return DoctorCheck(
        "extension",
        "Browser Extension",
        "warn",
        "Missing manifest.json or content.js",
        "Keep the browser_extension folder intact to use Web AI (Gemini / ChatGPT).",
    )


def _check_disk_space(root: Path) -> DoctorCheck:
    target = root if root.exists() else Path.home()
    try:
        usage = shutil.disk_usage(str(target))
        free_gb = usage.free / (1024 ** 3)
        detail = f"{free_gb:.1f} GB free"
        if free_gb < 1.0:
            return DoctorCheck(
                "disk",
                "Disk Space",
                "error",
                detail,
                "Free disk space immediately before processing or exporting videos.",
            )
        if free_gb < 5.0:
            return DoctorCheck(
                "disk",
                "Disk Space",
                "warn",
                detail,
                "Low free space. Run Cache Cleanup or remove old exports.",
            )
        return DoctorCheck("disk", "Disk Space", "ok", detail, "")
    except Exception as exc:
        return DoctorCheck("disk", "Disk Space", "warn", f"Check failed: {exc}", "")


def _check_writable_dirs(root: Path) -> DoctorCheck:
    failed: list[str] = []
    for name in ("projects", "temp"):
        folder = root / name
        try:
            folder.mkdir(parents=True, exist_ok=True)
            fd, probe = tempfile.mkstemp(prefix=".doctor_", dir=str(folder))
            os.close(fd)
            os.remove(probe)
        except OSError as exc:
            failed.append(f"{name}: {exc}")
    if not failed:
        return DoctorCheck("write", "Workspace Permissions", "ok", "projects/ and temp/ writable", "")
    return DoctorCheck(
        "write",
        "Workspace Permissions",
        "error",
        "; ".join(failed),
        "Move CapCap out of protected folders (e.g. Program Files) or grant write permission.",
    )


def run_system_doctor(workspace_root: str | Path) -> list[DoctorCheck]:
    """Run all offline diagnostic checks against ``workspace_root``."""
    root = Path(workspace_root).resolve()
    return [
        _check_binary(
            "ffmpeg", "FFmpeg", "_ffmpeg_path", "ffmpeg",
            "Install FFmpeg or place ffmpeg.exe in the tools/ folder.",
        ),
        _check_binary(
            "ffprobe", "FFprobe", "_ffprobe_path", "ffprobe",
            "Install FFprobe alongside FFmpeg.",
        ),
        _check_mpv(),
        _check_gpu(),
        _check_rapidocr(),
        _check_browser_extension(root),
        _check_disk_space(root),
        _check_writable_dirs(root),
    ]


def format_doctor_report(checks: Iterable[DoctorCheck]) -> str:
    """Format doctor checks as plain text suitable for clipboard/support reports."""
    lines = ["CapCap System Doctor Report", "=" * 30]
    for item in checks:
        tag = item.status.upper()
        lines.append(f"[{tag}] {item.label}: {item.detail}")
        if item.hint:
            lines.append(f"  Hint: {item.hint}")
    return "\n".join(lines) + "\n"
