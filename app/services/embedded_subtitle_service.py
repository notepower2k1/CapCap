"""Probe and extract text subtitle tracks embedded in source videos."""
import json
import os
import shutil
import subprocess

from runtime_paths import bin_path, subprocess_hidden_kwargs


TEXT_SUBTITLE_CODECS = frozenset({
    "subrip",
    "srt",
    "ass",
    "ssa",
    "mov_text",
    "webvtt",
    "text",
})


def _ffprobe_path() -> str:
    bundled = str(bin_path("ffmpeg", "ffprobe.exe") or "")
    if bundled and os.path.isfile(bundled):
        return bundled
    return shutil.which("ffprobe") or "ffprobe"


def _ffmpeg_path() -> str:
    bundled = str(bin_path("ffmpeg", "ffmpeg.exe") or "")
    if bundled and os.path.isfile(bundled):
        return bundled
    return shutil.which("ffmpeg") or "ffmpeg"


def probe_embedded_subtitles(video_path: str) -> list[dict]:
    """Return text subtitle tracks embedded in *video_path*."""
    if not video_path or not os.path.isfile(video_path):
        return []
    try:
        result = subprocess.run(
            [
                _ffprobe_path(),
                "-v", "error",
                "-select_streams", "s",
                "-show_entries",
                "stream=index,codec_name:stream_tags=language,title:disposition=default,forced",
                "-of", "json",
                str(video_path),
            ],
            capture_output=True,
            timeout=8,
            text=True,
            encoding="utf-8",
            errors="replace",
            **subprocess_hidden_kwargs(),
        )
        if result.returncode != 0:
            return []
        payload = json.loads(result.stdout or "{}")
        streams = payload.get("streams") or []
        if not isinstance(streams, list):
            return []
        tracks: list[dict] = []
        for subtitle_index, stream in enumerate(streams):
            if not isinstance(stream, dict):
                continue
            codec = str(stream.get("codec_name") or "").strip().lower()
            if codec not in TEXT_SUBTITLE_CODECS:
                continue
            tags = stream.get("tags") or {}
            if not isinstance(tags, dict):
                tags = {}
            disp = stream.get("disposition") or {}
            if not isinstance(disp, dict):
                disp = {}
            language = str(tags.get("language") or "").strip()
            title = str(tags.get("title") or "").strip()
            default = bool(disp.get("default"))
            forced = bool(disp.get("forced"))
            try:
                stream_index = int(stream.get("index", subtitle_index))
            except (TypeError, ValueError):
                stream_index = subtitle_index
            desc = " · ".join(part for part in (language, title) if part) or "Subtitle"
            label = f"Track {subtitle_index + 1} — {desc} ({codec.upper()})"
            if default:
                label += " [Default]"
            if forced:
                label += " [Forced]"
            tracks.append({
                "stream_index": stream_index,
                "subtitle_index": subtitle_index,
                "codec": codec,
                "language": language,
                "title": title,
                "default": default,
                "forced": forced,
                "label": label,
            })
        return tracks
    except Exception:
        return []


def extract_embedded_subtitle(video_path: str, subtitle_index: int, output_srt_path: str) -> str:
    """Extract embedded text subtitle track *subtitle_index* to *output_srt_path*."""
    if not video_path or not os.path.isfile(video_path):
        raise FileNotFoundError(f"Video file not found: {video_path}")
    try:
        index = int(subtitle_index)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Invalid subtitle index: {subtitle_index}") from exc
    if index < 0:
        raise ValueError(f"Invalid subtitle index: {subtitle_index}")
    os.makedirs(os.path.dirname(os.path.abspath(output_srt_path)), exist_ok=True)
    result = subprocess.run(
        [
            _ffmpeg_path(),
            "-y",
            "-i", str(video_path),
            "-map", f"0:s:{index}",
            "-c:s", "srt",
            str(output_srt_path),
        ],
        capture_output=True,
        timeout=60,
        text=True,
        encoding="utf-8",
        errors="replace",
        **subprocess_hidden_kwargs(),
    )
    if result.returncode != 0:
        detail = str(getattr(result, "stderr", "") or "").strip()
        message = f"Embedded subtitle extraction failed (exit code {result.returncode})."
        if detail:
            message += f" {detail[-500:]}"
        raise RuntimeError(message)
    if not os.path.isfile(output_srt_path) or os.path.getsize(output_srt_path) <= 0:
        raise RuntimeError("Embedded subtitle extraction did not produce an output subtitle file.")
    return output_srt_path
