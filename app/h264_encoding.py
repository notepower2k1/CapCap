"""Shared H.264 hardware selection for export and fast preview."""
import os
import subprocess
import threading

from runtime_paths import subprocess_text_kwargs

ENCODER_CACHE = {}
HARDWARE_ENCODERS = ("h264_nvenc", "h264_qsv", "h264_amf")
_HWACCEL_VALUE_FLAGS = {"-hwaccel", "-hwaccel_output_format", "-hwaccel_device"}
_LAST_ENCODER = threading.local()


def normalize_encoder_tag(name: str) -> str:
    key = str(name or "").strip().lower()
    if key in ("h264_nvenc", "nvenc"):
        return "nvenc"
    if key in ("h264_qsv", "qsv"):
        return "qsv"
    if key in ("h264_amf", "amf"):
        return "amf"
    if key == "libx264":
        return "libx264"
    return ""


def reset_last_used_encoder() -> None:
    _LAST_ENCODER.tag = ""


def record_last_used_encoder(name: str) -> None:
    _LAST_ENCODER.tag = normalize_encoder_tag(name)


def get_last_used_encoder() -> str:
    return getattr(_LAST_ENCODER, "tag", "")


def strip_hwaccel_args(command):
    """Strip hardware-acceleration flags and their values from an FFmpeg command."""
    result = []
    position = 0
    while position < len(command):
        if command[position] in _HWACCEL_VALUE_FLAGS and position + 1 < len(command):
            position += 2
        else:
            result.append(command[position])
            position += 1
    return result


def quality_levels(video_quality="medium"):
    key = str(video_quality or "medium").strip().lower().replace(" ", "_").replace("-", "_")
    if key in ("low", "fast", "economic"):
        return dict(crf="26", cq="28", nvenc_preset="p2", x264_preset="veryfast")
    return dict(crf="22", cq="25", nvenc_preset="p3", x264_preset="fast")


def encoder_args(encoder, *, fast=False, video_quality="medium"):
    levels = quality_levels(video_quality)
    if encoder == "h264_nvenc":
        options = ["-preset", "p2" if fast else levels["nvenc_preset"], "-cq", levels["cq"]]
    elif encoder == "h264_qsv":
        return ["-c:v", encoder, "-preset", "veryfast" if fast else "fast",
                "-global_quality", levels["cq"], "-pix_fmt", "nv12"]
    elif encoder == "h264_amf":
        options = ["-quality", "speed" if fast or levels["crf"] == "26" else "balanced",
                   "-rc", "cqp", "-qp_i", levels["cq"], "-qp_p", levels["cq"]]
    else:
        encoder = "libx264"
        options = ["-preset", "veryfast" if fast else levels["x264_preset"], "-crf", levels["crf"]]
    return ["-c:v", encoder, *options, "-pix_fmt", "yuv420p"]


def supports_encoder(ffmpeg, encoder):
    key = (os.path.abspath(ffmpeg), encoder)
    if key in ENCODER_CACHE:
        return ENCODER_CACHE[key]
    supported = False
    try:
        # Test actual device initialization and encode parameters. Merely being
        # listed by FFmpeg does not mean the user's GPU/driver supports it.
        probe = subprocess.run([
            ffmpeg, "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i",
            "color=c=black:s=256x256:r=25:d=0.12", "-frames:v", "3",
            *encoder_args(encoder), "-f", "null", "-",
        ], capture_output=True, timeout=5, **subprocess_text_kwargs())
        supported = probe.returncode == 0
        if not supported:
            print(f"[Encoder] {encoder} unavailable: {(probe.stderr or '').strip()[-500:]}")
    except (OSError, subprocess.SubprocessError) as exc:
        print(f"[Encoder] {encoder} probe failed: {exc}")
    ENCODER_CACHE[key] = supported
    return supported


def selected_encoder_name(ffmpeg, *, probe=supports_encoder) -> str:
    return next((name for name in HARDWARE_ENCODERS if probe(ffmpeg, name)), "libx264")


def is_hardware_command(command) -> bool:
    tokens = list(command)
    for idx, token in enumerate(tokens):
        if token == "-c:v" and idx + 1 < len(tokens) and tokens[idx + 1] in HARDWARE_ENCODERS:
            return True
    return False


def preferred_args(ffmpeg, *, fast=False, video_quality="medium", probe=supports_encoder):
    encoder = selected_encoder_name(ffmpeg, probe=probe)
    return encoder_args(encoder, fast=fast, video_quality=video_quality)


def cpu_fallback_command(command, *, fast=False, video_quality="medium"):
    command = strip_hwaccel_args(command)
    index = command.index("-c:v")
    result = list(command[:index])
    # Remove encoder-specific options rather than renaming the codec: QSV/AMF
    # rate control and NV12 settings cannot be passed unchanged to libx264.
    options = {"-preset", "-cq", "-crf", "-pix_fmt", "-global_quality", "-quality", "-rc", "-qp_i", "-qp_p"}
    position = index + 2
    result.extend(encoder_args("libx264", fast=fast, video_quality=video_quality))
    while position < len(command):
        if command[position] in options:
            position += 2
        else:
            result.append(command[position])
            position += 1
    return result
