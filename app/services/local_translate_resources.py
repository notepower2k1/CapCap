"""Pinned, optional llama.cpp binaries and Index-Translate-2B GGUF resources."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import zipfile
from pathlib import Path

try:
    from runtime_paths import subprocess_text_kwargs
except ModuleNotFoundError:  # pragma: no cover - package import fallback
    from app.runtime_paths import subprocess_text_kwargs

RUNTIME_VERSION = "b13721"
RUNTIME_RELEASE_BASE = f"https://github.com/ggml-org/llama.cpp/releases/download/{RUNTIME_VERSION}/"
MODEL_REPO_BASE = "https://huggingface.co/IndexTeam/Index-Translate-2B-GGUF/resolve/main/"
CUDA_LIBRARIES = ("cudart64_12.dll", "cublas64_12.dll", "cublasLt64_12.dll")

MODEL_Q4_ID = "translate:index-translate-2b-q4_k_m"
MODEL_Q6_ID = "translate:index-translate-2b-q6_k"
MODEL_Q8_ID = "translate:index-translate-2b-q8_0"

CUDA_ID = "translate:llama-runtime-cuda"
VULKAN_ID = "translate:llama-runtime-vulkan"
CPU_ID = "translate:llama-runtime-cpu"

MODEL_PRIORITY = ("q8_0", "q6_k", "q4_k_m")

MODELS: dict[str, dict] = {
    "q6_k": {
        "id": MODEL_Q6_ID,
        "variant": "q6_k",
        "filename": "Index-Translate-2B.Q6_K.gguf",
        "size": 1606323712,
        "sha256": "3ec6fa4e5a5efa25620f17ecfce8daec1ec8fb35a53c82b419a6707581a505b9",
        "name": "Index-Translate-2B Balanced — Recommended (GGUF Q6_K, 1.50 GB)",
        "description": (
            "Recommended offline subtitle translation model. Good balance between quality, "
            "VRAM/RAM usage, and speed. Requires a llama.cpp runtime."
        ),
    },
    "q8_0": {
        "id": MODEL_Q8_ID,
        "variant": "q8_0",
        "filename": "Index-Translate-2B.Q8_0.gguf",
        "size": 2076674560,
        "sha256": "a09d287f41d297206947a2e51acc29dd03c8b22356111fdb1e289c0c97c173f3",
        "name": "Index-Translate-2B High Quality (GGUF Q8_0, 1.93 GB)",
        "description": (
            "Highest quality quantization for Index-Translate-2B offline subtitle translation. "
            "Requires a llama.cpp runtime and more VRAM/RAM."
        ),
    },
    "q4_k_m": {
        "id": MODEL_Q4_ID,
        "variant": "q4_k_m",
        "filename": "Index-Translate-2B.Q4_K_M.gguf",
        "size": 1312164352,
        "sha256": "044b313d29342bd3b2c77cbb64023ca0d209bd9b3247763f9d162767ef2d746a",
        "name": "Index-Translate-2B Light (GGUF Q4_K_M, 1.22 GB)",
        "description": (
            "Smallest Index-Translate-2B quantization for lower VRAM/RAM systems. "
            "Requires a llama.cpp runtime."
        ),
    },
}

_MODEL_BY_ID = {spec["id"]: spec for spec in MODELS.values()}

_RUNTIMES: dict[str, dict] = {
    CUDA_ID: {
        "backend": "cuda",
        "zip": f"llama-{RUNTIME_VERSION}-bin-win-cuda-12.4-x64.zip",
        "cudart_zip": "cudart-llama-bin-win-cuda-12.4-x64.zip",
        "name": "Local AI llama.cpp CUDA GPU runtime",
        "description": (
            "Recommended for NVIDIA GPUs. Reuses a complete GPU Acceleration Pack when installed, "
            "or downloads CUDA 12.4 runtime libraries automatically."
        ),
    },
    VULKAN_ID: {
        "backend": "vulkan",
        "zip": f"llama-{RUNTIME_VERSION}-bin-win-vulkan-x64.zip",
        "name": "Local AI llama.cpp Vulkan GPU runtime (30 MB)",
        "description": (
            "Optional GPU runtime using Vulkan. Works on AMD, Intel, and NVIDIA GPUs with a "
            "compatible graphics driver."
        ),
    },
    CPU_ID: {
        "backend": "cpu",
        "zip": f"llama-{RUNTIME_VERSION}-bin-win-cpu-x64.zip",
        "name": "Local AI llama.cpp CPU runtime (27 MB)",
        "description": "Offline CPU runtime for llama.cpp. No GPU or CUDA installation required.",
    },
}

IDS = (MODEL_Q6_ID, MODEL_Q8_ID, MODEL_Q4_ID, CUDA_ID, VULKAN_ID, CPU_ID)

_nvidia_gpu_detected: bool | None = None


def _unload_local_ai() -> None:
    try:
        from translation.providers.local_ai import unload_local_ai
        unload_local_ai()
    except Exception:
        try:
            from app.translation.providers.local_ai import unload_local_ai
            unload_local_ai()
        except Exception:
            pass


def _shared_cuda_dir(workspace) -> Path | None:
    root = Path(workspace)
    for name in ("cuda12_fw", "cuda12_fw_new"):
        directory = root / "bin" / name
        try:
            if all((directory / dll).is_file() and (directory / dll).stat().st_size > 0 for dll in CUDA_LIBRARIES):
                return directory.resolve()
        except OSError:
            continue
    return None


def _cuda_lib_dir(runtime_dir: Path, workspace) -> Path | None:
    try:
        if all((runtime_dir / dll).is_file() and (runtime_dir / dll).stat().st_size > 0 for dll in CUDA_LIBRARIES):
            return runtime_dir.resolve()
    except OSError:
        pass
    return _shared_cuda_dir(workspace)


def _backend(resource_id: str) -> str:
    spec = _RUNTIMES.get(resource_id)
    return spec["backend"] if spec else ""


def _target(workspace, resource_id: str) -> Path:
    root = Path(workspace)
    model_spec = _MODEL_BY_ID.get(resource_id)
    if model_spec is not None:
        return root / "models" / "index_translate" / model_spec["filename"]
    return root / "bin" / "llama_cpp" / _backend(resource_id) / "llama-server.exe"


def _legacy_cuda_server(workspace) -> Path:
    return Path(workspace) / "bin" / "llama_cpp" / f"{RUNTIME_VERSION}-cuda12" / "llama-server.exe"


def _is_valid_pe(path: Path) -> bool:
    try:
        with path.open("rb") as handle:
            return handle.read(2) == b"MZ"
    except OSError:
        return False


def _is_valid_gguf(path: Path, expected_size: int | None = None) -> bool:
    try:
        if not path.is_file():
            return False
        if expected_size is not None and path.stat().st_size != expected_size:
            return False
        with path.open("rb") as handle:
            return handle.read(4) == b"GGUF"
    except OSError:
        return False


def _has_runtime_receipt(runtime_dir: Path) -> bool:
    try:
        receipt = json.loads((runtime_dir / "capcap-runtime.json").read_text(encoding="utf-8"))
        return isinstance(receipt, dict) and receipt.get("version") == RUNTIME_VERSION
    except (OSError, ValueError, TypeError):
        return False


def _infer_variant_from_path(path: Path) -> str:
    lowered = path.name.lower()
    for variant in MODEL_PRIORITY:
        if variant in lowered:
            return variant
    return "custom"


def _cuda_runtime_at(server_exe: Path, workspace, *, require_receipt: bool) -> tuple[Path, Path] | None:
    if require_receipt and not _has_runtime_receipt(server_exe.parent):
        return None
    if not _is_valid_pe(server_exe):
        return None
    if not (server_exe.parent / "ggml-cuda.dll").is_file():
        return None
    cuda_dir = _cuda_lib_dir(server_exe.parent, workspace)
    if cuda_dir is None:
        return None
    return server_exe, cuda_dir


def _vulkan_runtime_at(server_exe: Path, *, require_receipt: bool) -> Path | None:
    if require_receipt and not _has_runtime_receipt(server_exe.parent):
        return None
    if not _is_valid_pe(server_exe):
        return None
    if not (server_exe.parent / "ggml-vulkan.dll").is_file():
        return None
    return server_exe


def _cpu_runtime_at(server_exe: Path, *, require_receipt: bool) -> Path | None:
    if require_receipt and not _has_runtime_receipt(server_exe.parent):
        return None
    if not _is_valid_pe(server_exe):
        return None
    return server_exe


def installed(workspace, resource_id: str) -> bool:
    model_spec = _MODEL_BY_ID.get(resource_id)
    if model_spec is not None:
        return _is_valid_gguf(_target(workspace, resource_id), model_spec["size"])
    if resource_id == CUDA_ID:
        if _cuda_runtime_at(_target(workspace, CUDA_ID), workspace, require_receipt=True) is not None:
            return True
        return _cuda_runtime_at(_legacy_cuda_server(workspace), workspace, require_receipt=False) is not None
    if resource_id == VULKAN_ID:
        return _vulkan_runtime_at(_target(workspace, VULKAN_ID), require_receipt=True) is not None
    if resource_id == CPU_ID:
        return _cpu_runtime_at(_target(workspace, CPU_ID), require_receipt=True) is not None
    return False


def entries(workspace) -> list[dict]:
    result: list[dict] = []
    for resource_id in IDS:
        target = _target(workspace, resource_id)
        model_spec = _MODEL_BY_ID.get(resource_id)
        if model_spec is not None:
            url = MODEL_REPO_BASE + model_spec["filename"]
            name = model_spec["name"]
            description = model_spec["description"]
        else:
            runtime_spec = _RUNTIMES[resource_id]
            url = RUNTIME_RELEASE_BASE + runtime_spec["zip"]
            name = runtime_spec["name"]
            description = runtime_spec["description"]
        result.append(
            {
                "id": resource_id,
                "name": name,
                "kind": "local_translate",
                "status": "installed" if installed(workspace, resource_id) else "missing",
                "target_dir": str(target.parent),
                "expected_filename": target.name,
                "download_url": url,
                "auto_download_supported": True,
                "description": description,
            }
        )
    return result


def installed_model_variants(workspace) -> list[str]:
    found: list[str] = []
    for variant in MODEL_PRIORITY:
        spec = MODELS[variant]
        if _is_valid_gguf(_target(workspace, spec["id"]), spec["size"]):
            found.append(variant)
    return found


def resolve_model_path(workspace, variant: str = "auto") -> tuple[str, Path] | tuple[None, None]:
    override = os.getenv("CAPCAP_LOCAL_AI_MODEL_PATH", "").strip()
    if override:
        override_path = Path(override)
        if _is_valid_gguf(override_path):
            return _infer_variant_from_path(override_path), override_path
    normalized = str(variant or "auto").strip().lower()
    if normalized == "auto":
        for candidate in MODEL_PRIORITY:
            spec = MODELS[candidate]
            path = _target(workspace, spec["id"])
            if _is_valid_gguf(path, spec["size"]):
                return candidate, path
        return None, None
    spec = MODELS.get(normalized)
    if spec is None:
        return None, None
    path = _target(workspace, spec["id"])
    if _is_valid_gguf(path, spec["size"]):
        return normalized, path
    return None, None


def _resolve_cuda_exe(workspace) -> tuple[Path, Path] | None:
    standard = _cuda_runtime_at(_target(workspace, CUDA_ID), workspace, require_receipt=True)
    if standard is not None:
        return standard
    return _cuda_runtime_at(_legacy_cuda_server(workspace), workspace, require_receipt=False)


def resolve_runtime(workspace, device: str = "auto") -> tuple[str, Path, Path | None] | tuple[None, None, None]:
    override = os.getenv("CAPCAP_LLAMA_SERVER", "").strip()
    if override:
        override_path = Path(override)
        if _is_valid_pe(override_path):
            if str(device or "auto").strip().lower() == "cpu":
                return "cpu", override_path, None
            if (override_path.parent / "ggml-cuda.dll").is_file():
                cuda_dir = _cuda_lib_dir(override_path.parent, workspace)
                return "cuda", override_path, cuda_dir
            if (override_path.parent / "ggml-vulkan.dll").is_file():
                return "vulkan", override_path, None
            return "cpu", override_path, None

    normalized = str(device or "auto").strip().lower()
    if normalized == "cpu":
        cpu_exe = _cpu_runtime_at(_target(workspace, CPU_ID), require_receipt=True)
        if cpu_exe is not None:
            return "cpu", cpu_exe, None
        vulkan_exe = _vulkan_runtime_at(_target(workspace, VULKAN_ID), require_receipt=True)
        if vulkan_exe is not None:
            return "cpu", vulkan_exe, None
        cuda_info = _resolve_cuda_exe(workspace)
        if cuda_info is not None:
            return "cpu", cuda_info[0], None
        return None, None, None

    if normalized == "gpu":
        order = ("cuda", "vulkan")
    elif normalized == "auto":
        env_device = os.getenv("CAPCAP_DEVICE", "").strip().lower()
        order = ("cpu", "cuda", "vulkan") if env_device == "cpu" else ("cuda", "vulkan", "cpu")
    else:
        order = ("cuda", "vulkan", "cpu")

    for backend in order:
        if backend == "cuda":
            cuda_info = _resolve_cuda_exe(workspace)
            if cuda_info is not None:
                return "cuda", cuda_info[0], cuda_info[1]
        elif backend == "vulkan":
            vulkan_exe = _vulkan_runtime_at(_target(workspace, VULKAN_ID), require_receipt=True)
            if vulkan_exe is not None:
                return "vulkan", vulkan_exe, None
        elif backend == "cpu":
            cpu_exe = _cpu_runtime_at(_target(workspace, CPU_ID), require_receipt=True)
            if cpu_exe is not None:
                return "cpu", cpu_exe, None
    return None, None, None


def _detect_nvidia_gpu(workspace) -> bool:
    if _shared_cuda_dir(workspace) is not None:
        return True
    global _nvidia_gpu_detected
    if _nvidia_gpu_detected is not None:
        return _nvidia_gpu_detected
    try:
        result = subprocess.run(
            ["nvidia-smi", "--query-gpu=name", "--format=csv,noheader"],
            capture_output=True,
            timeout=2,
            **subprocess_text_kwargs(),
        )
        _nvidia_gpu_detected = result.returncode == 0 and bool((result.stdout or "").strip())
    except Exception:
        _nvidia_gpu_detected = False
    return _nvidia_gpu_detected


def local_ai_status(workspace, variant: str = "auto", device: str = "auto") -> dict:
    model_variant, model_path = resolve_model_path(workspace, variant=variant)
    backend, runtime_path, cuda_dir = resolve_runtime(workspace, device=device)
    variants = installed_model_variants(workspace)
    missing_model = model_path is None
    missing_runtime = runtime_path is None
    ready = not missing_model and not missing_runtime
    recommended_runtime_id = CUDA_ID if _detect_nvidia_gpu(workspace) else VULKAN_ID
    if ready:
        summary = f"Ready: Index-Translate-2B ({model_variant}) via {backend}"
    elif missing_model and missing_runtime:
        summary = "Local AI is missing both an Index-Translate-2B model and a llama.cpp runtime."
    elif missing_model:
        req = str(variant or "auto").strip().lower()
        if req != "auto" and req in MODELS:
            summary = f"Index-Translate-2B ({req}) model is not installed."
        else:
            summary = "No Index-Translate-2B model is installed."
    else:
        req_dev = str(device or "auto").strip().lower()
        if req_dev == "gpu":
            summary = "No GPU llama.cpp runtime (CUDA or Vulkan) is installed."
        else:
            summary = "No llama.cpp runtime is installed."
    return {
        "ready": ready,
        "model_variant": model_variant,
        "model_path": str(model_path) if model_path is not None else "",
        "installed_variants": variants,
        "backend": backend,
        "runtime_path": str(runtime_path) if runtime_path is not None else "",
        "cuda_dir": str(cuda_dir) if cuda_dir is not None else "",
        "missing_model": missing_model,
        "missing_runtime": missing_runtime,
        "recommended_runtime_id": recommended_runtime_id,
        "summary": summary,
    }


def _extract_zip_into(source_zip: Path, dest_dir: Path) -> None:
    """Safely extract a zip into dest_dir, flattening a single top-level wrapper folder."""
    with tempfile.TemporaryDirectory(prefix=".unpack-", dir=dest_dir.parent) as temp_dir:
        temp_root = Path(temp_dir)
        resolved_root = temp_root.resolve()
        with zipfile.ZipFile(source_zip) as package:
            for member in package.infolist():
                member_path = (temp_root / member.filename).resolve()
                if not member_path.is_relative_to(resolved_root) or (member.external_attr >> 16) & 0o170000 == 0o120000:
                    raise RuntimeError("Unsafe llama.cpp archive entry.")
            package.extractall(temp_root)

        entries_in_root = list(temp_root.iterdir())
        content_root = temp_root
        if len(entries_in_root) == 1 and entries_in_root[0].is_dir():
            content_root = entries_in_root[0]

        for item in content_root.iterdir():
            target = dest_dir / item.name
            if target.exists():
                if target.is_dir():
                    shutil.rmtree(target)
                else:
                    target.unlink()
            shutil.move(str(item), str(target))


def download(service, resource_id: str, progress_cb=None) -> None:
    if resource_id not in IDS:
        raise ValueError(f"Unsupported Local AI translation resource: {resource_id}")
    entry = next(e for e in entries(service.workspace_root) if e["id"] == resource_id)
    target = _target(service.workspace_root, resource_id)
    target.parent.mkdir(parents=True, exist_ok=True)
    _unload_local_ai()

    model_spec = _MODEL_BY_ID.get(resource_id)
    staging_parent = target.parent if model_spec is not None else target.parent.parent
    staging_parent.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix=".local-translate-install-", dir=staging_parent) as folder_str:
        folder = Path(folder_str)
        archive = folder / (model_spec["filename"] if model_spec is not None else "runtime.zip")

        def stage_progress(start: int, span: int):
            if not progress_cb:
                return None

            def _cb(percent, message):
                if percent is None or percent < 0:
                    progress_cb(start, message)
                else:
                    clamped = min(100, max(0, int(percent)))
                    progress_cb(start + clamped * span // 100, message)

            return _cb

        if model_spec is not None:
            service._download_file(entry["download_url"], str(archive), progress_cb, entry["name"])
            with archive.open("rb") as handle:
                if handle.read(4) != b"GGUF" or archive.stat().st_size != model_spec["size"]:
                    raise RuntimeError("Invalid Index-Translate-2B GGUF download.")
                handle.seek(0)
                if hashlib.file_digest(handle, "sha256").hexdigest() != model_spec["sha256"]:
                    raise RuntimeError("Index-Translate-2B model checksum mismatch. Please download it again.")
            os.replace(archive, target)
        else:
            runtime_spec = _RUNTIMES[resource_id]
            backend = runtime_spec["backend"]
            shared_cuda = _shared_cuda_dir(service.workspace_root) if resource_id == CUDA_ID else None
            need_cudart = resource_id == CUDA_ID and shared_cuda is None

            primary_cb = stage_progress(0, 50) if need_cudart else progress_cb
            service._download_file(entry["download_url"], str(archive), primary_cb, entry["name"])

            archives = [archive]
            if need_cudart:
                cudart_path = folder / "cudart.zip"
                cudart_url = RUNTIME_RELEASE_BASE + runtime_spec["cudart_zip"]
                service._download_file(
                    cudart_url,
                    str(cudart_path),
                    stage_progress(50, 45),
                    "llama.cpp CUDA 12.4 runtime libraries",
                )
                archives.append(cudart_path)

            staged = folder / "unpacked"
            staged.mkdir()
            for source_zip in archives:
                _extract_zip_into(source_zip, staged)

            binary = staged / "llama-server.exe"
            if not binary.is_file():
                found = next(staged.rglob("llama-server.exe"), None)
                if found is None:
                    raise RuntimeError("llama-server.exe is missing from the runtime archive.")
                binary_dir = found.parent
                for item in list(binary_dir.iterdir()):
                    dest = staged / item.name
                    if not dest.exists():
                        shutil.move(str(item), str(dest))
                binary = staged / "llama-server.exe"

            if not _is_valid_pe(binary):
                raise RuntimeError("Invalid llama-server.exe executable.")

            if resource_id == CUDA_ID:
                if not (staged / "ggml-cuda.dll").is_file():
                    raise RuntimeError("ggml-cuda.dll is missing from the CUDA runtime archive.")
                if not shared_cuda and not all((staged / name).is_file() for name in CUDA_LIBRARIES):
                    raise RuntimeError("The llama.cpp CUDA runtime libraries are incomplete.")
            elif resource_id == VULKAN_ID:
                if not (staged / "ggml-vulkan.dll").is_file():
                    raise RuntimeError("ggml-vulkan.dll is missing from the Vulkan runtime archive.")

            (staged / "capcap-runtime.json").write_text(
                json.dumps({"version": RUNTIME_VERSION, "backend": backend}),
                encoding="utf-8",
            )
            destination = target.parent.resolve()
            if not destination.is_relative_to(Path(service.workspace_root).resolve()):
                raise RuntimeError("Runtime destination must be inside the workspace.")

            if destination.exists():
                backup = folder / "previous"
                destination.rename(backup)
                try:
                    staged.rename(destination)
                except OSError:
                    backup.rename(destination)
                    raise
            else:
                staged.rename(destination)

    if not installed(service.workspace_root, resource_id):
        raise RuntimeError("Local AI translation resource installation could not be verified.")
    if progress_cb:
        progress_cb(100, "Local AI translation resource is ready.")
