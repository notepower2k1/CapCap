"""Registry and helpers for primary and secondary V1/A1 media sources."""
from __future__ import annotations

from copy import deepcopy
from fractions import Fraction
import json
import os
import shutil
import subprocess
from uuid import uuid4

from app import runtime_paths

PRIMARY_SOURCE_ID = "primary"
SOURCE_TRACK_NAMES = {"V1 Video", "A1 Audio"}


def normalize_source_id(value) -> str:
    """Return a stable source id, defaulting empty values to the primary source."""
    if value is None:
        return PRIMARY_SOURCE_ID
    text = str(value).strip()
    return text or PRIMARY_SOURCE_ID


def _ffprobe_binary() -> str:
    bundled = runtime_paths.bin_path("ffmpeg", "ffprobe.exe")
    if bundled and os.path.isfile(bundled):
        return bundled
    return shutil.which("ffprobe") or "ffprobe"


def _parse_fps(*rates) -> float:
    for rate in rates:
        if not rate:
            continue
        text = str(rate).strip()
        if not text or text in ("0/0", "N/A"):
            continue
        try:
            value = float(Fraction(text))
        except (ValueError, ZeroDivisionError, TypeError):
            continue
        if value > 0:
            return value
    return 0.0


def probe_media_source(path: str) -> dict:
    """Probe a media file with ffprobe and return normalized metadata."""
    abs_path = os.path.abspath(path)
    if not os.path.isfile(abs_path):
        raise FileNotFoundError(abs_path)
    command = [
        _ffprobe_binary(),
        "-v", "error",
        "-of", "json",
        "-show_format",
        "-show_streams",
        abs_path,
    ]
    result = subprocess.run(
        command,
        capture_output=True,
        timeout=10,
        check=True,
        **runtime_paths.subprocess_hidden_kwargs(),
    )
    data = json.loads(result.stdout or "{}")
    streams = data.get("streams") or []
    video = next((stream for stream in streams if stream.get("codec_type") == "video"), {})
    audio = next((stream for stream in streams if stream.get("codec_type") == "audio"), {})
    width = int(video.get("width") or 0)
    height = int(video.get("height") or 0)
    rotation = 0
    for side_data in video.get("side_data_list") or []:
        if isinstance(side_data, dict) and "rotation" in side_data:
            try:
                rotation = int(float(side_data.get("rotation") or 0))
            except (TypeError, ValueError):
                rotation = 0
            break
    if rotation == 0:
        tags = video.get("tags") or {}
        try:
            rotation = int(float(tags.get("rotate") or 0))
        except (TypeError, ValueError, AttributeError):
            rotation = 0
    if abs(rotation) % 180 == 90:
        width, height = height, width
    fps = _parse_fps(video.get("avg_frame_rate"), video.get("r_frame_rate"))
    fmt = data.get("format") or {}
    duration_raw = fmt.get("duration")
    if duration_raw in (None, ""):
        duration_raw = video.get("duration", audio.get("duration"))
    try:
        duration = float(duration_raw or 0.0)
    except (TypeError, ValueError):
        duration = 0.0
    return {
        "path": abs_path,
        "label": os.path.basename(abs_path),
        "duration": duration,
        "width": width,
        "height": height,
        "fps": fps,
        "has_video": bool(video),
        "has_audio": bool(audio),
    }


def build_media_registry(primary_path: str = "", saved_sources: dict | None = None) -> dict[str, dict]:
    """Build a clean media source registry from saved entries and the primary path."""
    registry: dict[str, dict] = {}
    for raw_id, raw_entry in (saved_sources or {}).items():
        sid = normalize_source_id(raw_id)
        if isinstance(raw_entry, str):
            if not raw_entry.strip():
                continue
            entry = {"path": raw_entry, "label": os.path.basename(raw_entry)}
        elif isinstance(raw_entry, dict):
            entry = deepcopy(raw_entry)
            path = entry.get("path")
            if not path or not str(path).strip():
                continue
            entry["path"] = str(path)
            if not entry.get("label"):
                entry["label"] = os.path.basename(str(path))
        else:
            continue
        registry[sid] = entry
    if primary_path:
        entry = registry.setdefault(PRIMARY_SOURCE_ID, {})
        entry["path"] = os.path.abspath(primary_path)
        entry["label"] = os.path.basename(primary_path)
    return registry


def register_media_source(sources: dict, path: str, *, probe_fn=None) -> tuple[str, dict]:
    """Return an existing or newly registered source id for path."""
    abs_path = os.path.abspath(path)
    norm = os.path.normcase(abs_path)
    for sid, entry in sources.items():
        existing = entry.get("path") if isinstance(entry, dict) else entry
        if not existing:
            continue
        try:
            if os.path.normcase(os.path.abspath(str(existing))) == norm:
                return sid, entry
        except (TypeError, ValueError, OSError):
            continue
    entry = (probe_fn or probe_media_source)(abs_path)
    sid = f"src_{uuid4().hex[:8]}"
    while sid in sources:
        sid = f"src_{uuid4().hex[:8]}"
    sources[sid] = entry
    return sid, entry


def resolve_source_path(source_id: str, sources: dict | None, default_path: str = "") -> str:
    """Resolve a source id to a file path, falling back to the primary default."""
    sid = normalize_source_id(source_id)
    entry = (sources or {}).get(sid)
    resolved = ""
    if isinstance(entry, dict):
        resolved = str(entry.get("path") or "")
    elif isinstance(entry, str):
        resolved = entry
    if not resolved and sid == PRIMARY_SOURCE_ID:
        return str(default_path or "")
    return resolved


def _layer_source_id(layer) -> str:
    metadata = getattr(layer, "metadata", None) or {}
    value = metadata.get("source_id") if isinstance(metadata, dict) else None
    if not value:
        value = getattr(layer, "source_id", "")
    return normalize_source_id(value)


def find_missing_sources(tracks, sources: dict | None, default_path: str = "") -> list[dict]:
    """Return source groups referenced by V1/A1 layers whose files are missing."""
    grouped: dict[str, dict] = {}
    for track in tracks or []:
        if getattr(track, "name", "") not in SOURCE_TRACK_NAMES:
            continue
        for layer in getattr(track, "layers", []) or []:
            sid = _layer_source_id(layer)
            entry = grouped.get(sid)
            if entry is None:
                path = resolve_source_path(sid, sources, default_path)
                entry = {
                    "source_id": sid,
                    "path": path,
                    "label": os.path.basename(path) or sid,
                    "clip_ids": [],
                }
                grouped[sid] = entry
            clip_id = str(getattr(layer, "id", "") or "")
            if clip_id and clip_id not in entry["clip_ids"]:
                entry["clip_ids"].append(clip_id)
    missing = []
    for entry in grouped.values():
        path = entry["path"]
        if not path or not os.path.isfile(path):
            missing.append(entry)
    return missing


def relink_media_source(sources: dict, tracks, source_id: str, new_path: str, *, probe_fn=None) -> dict:
    """Point a source id and all matching V1/A1 layers at a new file without touching edits."""
    sid = normalize_source_id(source_id)
    abs_new = os.path.abspath(new_path)
    entry = (probe_fn or probe_media_source)(abs_new)
    sources[sid] = entry
    label = os.path.basename(abs_new)
    for track in tracks or []:
        if getattr(track, "name", "") not in SOURCE_TRACK_NAMES:
            continue
        for layer in getattr(track, "layers", []) or []:
            if _layer_source_id(layer) != sid:
                continue
            metadata = getattr(layer, "metadata", None)
            if not isinstance(metadata, dict):
                metadata = {}
                layer.metadata = metadata
            layer.source = abs_new
            layer.source_id = sid
            layer.name = label
            metadata["source_path"] = abs_new
            metadata["source_id"] = sid
    return entry
