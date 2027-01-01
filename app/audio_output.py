"""Audio formats and loudness normalization helpers for export and previews."""
import os
import shutil
import subprocess

DEFAULT_QUALITY = "standard"

FORMATS = {
    "high": (48000, 2, "256k"),
    "standard": (48000, 2, "128k"),
    "economy": (16000, 1, "64k"),
}

LUFS_TARGETS = {
    "off": None,
    "-14": -14.0,
    "-16": -16.0,
    "-18": -18.0,
}
DEFAULT_LUFS_KEY = "off"


def normalize_audio_quality(quality):
    return quality if isinstance(quality, str) and quality in FORMATS else DEFAULT_QUALITY


def normalize_target_lufs(value) -> str:
    """Return canonical LUFS target key ('off', '-14', '-16', '-18')."""
    if value is None or value is False:
        return DEFAULT_LUFS_KEY
    key = str(value).strip().lower()
    if key in LUFS_TARGETS:
        return key
    try:
        num = int(round(float(key)))
        candidate = str(num)
        if candidate in LUFS_TARGETS:
            return candidate
    except (TypeError, ValueError):
        pass
    return DEFAULT_LUFS_KEY


def loudnorm_filter(target_lufs) -> str:
    """Build FFmpeg ``loudnorm`` filter string for ``target_lufs`` or empty when disabled."""
    key = normalize_target_lufs(target_lufs)
    target = LUFS_TARGETS.get(key)
    if target is None:
        return ""
    return f"loudnorm=I={target:.1f}:TP=-1.5:LRA=11"


def normalize_video_audio_lufs(
    video_path: str,
    target_lufs,
    *,
    ffmpeg_path: str | None = None,
    audio_quality: str | None = None,
) -> bool:
    """Normalize the audio stream of ``video_path`` in place with ``-c:v copy``.

    Returns True when normalization ran and replaced the file, False when skipped
    (disabled or no audio stream).
    """
    filt = loudnorm_filter(target_lufs)
    if not filt or not video_path or not os.path.isfile(video_path):
        return False
    ffmpeg = str(ffmpeg_path or "").strip()
    if not ffmpeg:
        candidates = []
        try:
            from app.video_processor import _ffmpeg_path
            candidates.append(_ffmpeg_path())
        except Exception:
            pass
        try:
            from app.runtime_paths import bin_path
            candidates.append(bin_path("ffmpeg", "ffmpeg.exe"))
        except Exception:
            pass
        for candidate in candidates:
            candidate = str(candidate or "").strip()
            if candidate and os.path.isfile(candidate):
                ffmpeg = candidate
                break
        if not ffmpeg:
            ffmpeg = shutil.which("ffmpeg") or ""
    if not ffmpeg or not os.path.isfile(ffmpeg):
        return False
    try:
        from app.video_processor import _has_audio_stream
        if not _has_audio_stream(video_path):
            return False
    except Exception:
        pass

    root, ext = os.path.splitext(video_path)
    tmp_path = f"{root}.lufs_tmp{ext or '.mp4'}"
    cmd = [
        ffmpeg, "-nostdin", "-y", "-hide_banner", "-loglevel", "error",
        "-i", video_path,
        "-map", "0:v?", "-map", "0:a",
        "-c:v", "copy",
        "-af", filt,
        *audio_encoding_args(audio_quality),
    ]
    if os.environ.get("CAPCAP_EXPORT_FASTSTART", "").strip().lower() in ("1", "true", "yes"):
        cmd += ["-movflags", "+faststart"]
    cmd.append(tmp_path)
    kwargs = {"capture_output": True, "text": True, "encoding": "utf-8", "errors": "replace"}
    if os.name == "nt":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        proc = subprocess.run(cmd, **kwargs)
        if proc.returncode != 0 or not os.path.isfile(tmp_path) or os.path.getsize(tmp_path) <= 0:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)
            return False
        os.replace(tmp_path, video_path)
        return True
    except Exception:
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass
        return False


def audio_encoding_args(quality=None):
    if not isinstance(quality, str) or quality not in FORMATS:
        return ["-c:a", "aac", "-b:a", "192k"]
    rate, channels, bitrate = FORMATS[quality]
    return ["-c:a", "aac", "-ar", str(rate), "-ac", str(channels), "-b:a", bitrate]
