"""Estimate pre-export disk requirements for exported video and temp files."""

from __future__ import annotations

import os
import shutil


def _quality_multiplier(video_quality: str) -> float:
    key = str(video_quality or "medium").strip().lower()
    return {"low": 0.6, "medium": 0.9, "high": 1.4}.get(key, 1.0)


def _heuristic_base_bps(target_width, target_height, output_quality) -> float:
    try:
        width = int(target_width or 0)
    except (TypeError, ValueError):
        width = 0
    try:
        height = int(target_height or 0)
    except (TypeError, ValueError):
        height = 0
    if width > 0 or height > 0:
        if height >= 1600 or width >= 2880:
            return 20_000_000.0
        if height >= 900 or width >= 1600:
            return 8_000_000.0
        if height >= 600 or width >= 1000:
            return 4_000_000.0
        return 2_000_000.0

    key = str(output_quality or "").strip().lower()
    if "4k" in key or "2160" in key:
        return 20_000_000.0
    if "1080" in key:
        return 8_000_000.0
    if "720" in key:
        return 4_000_000.0
    if "480" in key:
        return 2_000_000.0
    return 6_000_000.0


def _nearest_existing_dir(path: str) -> str:
    raw = str(path or "").strip()
    if not raw:
        return ""
    try:
        candidate = os.path.abspath(raw)
    except (TypeError, ValueError, OSError):
        return ""
    if os.path.isfile(candidate):
        candidate = os.path.dirname(candidate)
    while candidate and not os.path.isdir(candidate):
        parent = os.path.dirname(candidate)
        if parent == candidate:
            break
        candidate = parent
    return candidate if candidate and os.path.isdir(candidate) else ""


def _drive_key(directory: str):
    if not directory:
        return ""
    abs_dir = os.path.abspath(directory)
    if os.name == "nt":
        drive = os.path.splitdrive(abs_dir)[0].upper()
        if drive:
            return drive
    try:
        return os.stat(abs_dir).st_dev
    except OSError:
        if os.name == "nt":
            drive = os.path.splitdrive(abs_dir)[0].upper()
            if drive:
                return drive
        return ""


def _format_bytes(value) -> str:
    size = float(value or 0.0)
    if size >= 1024 ** 3:
        return f"{size / (1024 ** 3):.2f} GB"
    return f"{size / (1024 ** 2):.1f} MB"


def estimate_export_disk_requirements(
    *,
    video_path: str = "",
    output_path: str = "",
    temp_dir: str = "",
    duration_s: float = 0.0,
    video_quality: str = "medium",
    output_quality: str = "source",
    target_width: int = 0,
    target_height: int = 0,
    output_fps: float = 30.0,
    needs_audio_mix: bool = False,
    audio_sample_rate: int = 48000,
    audio_channels: int = 2,
    has_time_warps: bool = False,
    has_pip: bool = False,
    safety_margin: float = 1.2,
    disk_usage_fn=None,
) -> dict:
    try:
        duration = float(duration_s or 0.0)
    except (TypeError, ValueError):
        duration = 0.0
    if duration <= 0.0:
        return {
            "ok": True,
            "same_drive": True,
            "output_bytes": 0,
            "temp_bytes": 0,
            "checks": [],
            "warning_summary": "",
        }

    quality_mult = _quality_multiplier(video_quality)
    out_quality_key = str(output_quality or "source").strip().lower()
    est_bps = None
    if out_quality_key == "source" and video_path and os.path.isfile(video_path):
        try:
            raw_bps = (os.path.getsize(video_path) * 8.0 / duration) * quality_mult
            est_bps = max(500_000.0, min(35_000_000.0, raw_bps))
        except OSError:
            est_bps = None
    if est_bps is None:
        try:
            fps = float(output_fps or 30.0)
        except (TypeError, ValueError):
            fps = 30.0
        fps_ratio = max(0.5, min(2.0, fps / 30.0))
        base_bps = _heuristic_base_bps(target_width, target_height, out_quality_key)
        est_bps = base_bps * quality_mult * fps_ratio

    try:
        margin = float(safety_margin)
    except (TypeError, ValueError):
        margin = 1.2
    if margin <= 0:
        margin = 1.2
    output_bytes = int(round((est_bps / 8.0) * duration * margin))

    temp_bytes = 0
    if needs_audio_mix:
        try:
            sample_rate = int(audio_sample_rate or 48000)
            channels = int(audio_channels or 2)
        except (TypeError, ValueError):
            sample_rate, channels = 48000, 2
        temp_bytes += int(round(duration * sample_rate * channels * 2 * 1.05))
    if has_time_warps or has_pip:
        temp_bytes += int(round(0.8 * output_bytes))

    output_dir = _nearest_existing_dir(output_path)
    temp_dir_existing = _nearest_existing_dir(temp_dir)
    output_key = _drive_key(output_dir) if output_dir else ""
    temp_key = _drive_key(temp_dir_existing) if temp_dir_existing else ""

    same_drive = True
    if output_key and temp_key:
        same_drive = output_key == temp_key

    usage_fn = disk_usage_fn or shutil.disk_usage
    checks = []

    def _append_check(directory, drive_key, role, required_bytes):
        try:
            usage = usage_fn(directory)
            free_bytes = int(getattr(usage, "free"))
        except (OSError, TypeError, ValueError, AttributeError):
            return
        required = int(required_bytes)
        shortfall = max(0, required - free_bytes)
        checks.append(
            {
                "drive": str(drive_key),
                "required_bytes": required,
                "free_bytes": free_bytes,
                "shortfall_bytes": shortfall,
                "role": role,
            }
        )

    if output_dir and temp_dir_existing and same_drive:
        _append_check(
            output_dir,
            output_key or temp_key,
            "output+temp",
            output_bytes + temp_bytes,
        )
    else:
        if output_dir:
            _append_check(output_dir, output_key, "output", output_bytes)
        if temp_dir_existing and temp_bytes > 0:
            _append_check(temp_dir_existing, temp_key, "temp", temp_bytes)

    ok = all(check["shortfall_bytes"] <= 0 for check in checks)
    warning_parts = []
    if not ok:
        for check in checks:
            if check["shortfall_bytes"] <= 0:
                continue
            drive_text = str(check["drive"] or "target")
            warning_parts.append(
                f"{drive_text} ({check['role']}): need {_format_bytes(check['required_bytes'])}, "
                f"only {_format_bytes(check['free_bytes'])} free, "
                f"short by {_format_bytes(check['shortfall_bytes'])}"
            )
    return {
        "ok": ok,
        "same_drive": same_drive,
        "output_bytes": output_bytes,
        "temp_bytes": temp_bytes,
        "checks": checks,
        "warning_summary": "; ".join(warning_parts),
    }
