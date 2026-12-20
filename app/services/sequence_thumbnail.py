"""Save a cover image from a still image or a video frame using bundled FFmpeg."""
import math
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from runtime_paths import bin_path, subprocess_text_kwargs


_ALLOWED_SUFFIXES = {".jpg", ".jpeg", ".png"}


def _same_file(left, right):
    try:
        if os.path.samefile(left, right):
            return True
    except OSError:
        pass
    return os.path.normcase(str(Path(left).resolve())) == os.path.normcase(str(Path(right).resolve()))


def _parse_seconds(seconds):
    if isinstance(seconds, bool):
        raise ValueError("seconds must be a non-negative finite number")
    try:
        value = float(seconds)
    except (TypeError, ValueError) as exc:
        raise ValueError("seconds must be a non-negative finite number") from exc
    if not math.isfinite(value) or value < 0:
        raise ValueError("seconds must be a non-negative finite number")
    return value


def save_thumbnail(source, output, seconds=None, *, is_canceled=None):
    """Write a JPG/PNG thumbnail atomically, leaving the old output intact on failure."""
    if is_canceled and is_canceled():
        raise InterruptedError("Thumbnail capture canceled")
    source_path = Path(source)
    output_path = Path(output)
    suffix = output_path.suffix.lower()
    if suffix not in _ALLOWED_SUFFIXES:
        raise ValueError("Thumbnail output must be a JPG or PNG file")
    if _same_file(source_path, output_path):
        raise ValueError("Thumbnail output must not overwrite the source file")
    if not source_path.is_file():
        raise FileNotFoundError(source_path)
    seek = None if seconds is None else _parse_seconds(seconds)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    command = [bin_path("ffmpeg", "ffmpeg.exe"), "-hide_banner", "-loglevel", "error", "-nostdin", "-y"]
    if seek is not None:
        command += ["-ss", f"{seek:.6f}"]
    command += ["-i", str(source_path), "-frames:v", "1", "-an", "-sn", "-dn"]

    with TemporaryDirectory(dir=output_path.parent, prefix="capcap-thumb-") as folder:
        staged = Path(folder) / f"thumbnail{suffix}"
        process = subprocess.Popen(command + [str(staged)], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                   text=True, encoding="utf-8", errors="replace", **{
                                       key: value for key, value in subprocess_text_kwargs().items()
                                       if key not in ("text", "encoding", "errors")})
        try:
            while True:
                if is_canceled and is_canceled():
                    process.kill()
                    process.communicate()
                    raise InterruptedError("Thumbnail capture canceled")
                try:
                    stdout, stderr = process.communicate(timeout=.05)
                    break
                except subprocess.TimeoutExpired:
                    continue
        finally:
            if process.poll() is None:
                process.kill()
                process.communicate()
        if is_canceled and is_canceled():
            raise InterruptedError("Thumbnail capture canceled")
        if process.returncode:
            detail = (stderr or stdout or "").strip()[-1500:]
            raise RuntimeError(detail or "FFmpeg could not create the thumbnail")
        if not staged.is_file() or staged.stat().st_size == 0:
            raise RuntimeError("FFmpeg did not produce a thumbnail")
        if is_canceled and is_canceled():
            raise InterruptedError("Thumbnail capture canceled")
        os.replace(staged, output_path)
    return str(output_path)
