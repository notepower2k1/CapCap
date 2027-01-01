"""Picture-in-picture compositing and clip transition rendering helpers."""
from __future__ import annotations

import json
import math
import os
from pathlib import Path
import shutil
import subprocess

try:
    from h264_encoding import (
        cpu_fallback_command,
        is_hardware_command,
        preferred_args,
    )
except ImportError:
    from app.h264_encoding import (
        cpu_fallback_command,
        is_hardware_command,
        preferred_args,
    )

try:
    from video_processor import (
        _cancel_encoding,
        _live_preview_callback,
        _run_ffmpeg_command_with_progress,
    )
except ImportError:
    from app.video_processor import (
        _cancel_encoding,
        _live_preview_callback,
        _run_ffmpeg_command_with_progress,
    )

SUPPORTED_TRANSITIONS = (
    "fade",
    "fadeblack",
    "fadewhite",
    "wipeleft",
    "wiperight",
    "slideleft",
    "slideright",
    "dissolve",
)
PIP_TRACK_NAME = "P1 PiP"


def _ff_binary(name):
    try:
        from runtime_paths import bin_path
    except ImportError:
        from app.runtime_paths import bin_path

    path = bin_path("ffmpeg", f"{name}.exe")
    return path if Path(path).is_file() else name


def _hidden_kwargs():
    try:
        from runtime_paths import subprocess_hidden_kwargs
    except ImportError:
        from app.runtime_paths import subprocess_hidden_kwargs

    return subprocess_hidden_kwargs()


def _run_ffmpeg_with_fallback(command, *, fast=True, video_quality="medium", total_duration=None, on_progress=None):
    interactive = (
        callable(on_progress)
        or callable(_live_preview_callback.get())
        or callable(_cancel_encoding.get())
    )
    if interactive:
        try:
            return _run_ffmpeg_command_with_progress(
                command, total_duration=total_duration, on_progress=on_progress
            )
        except subprocess.CalledProcessError as error:
            if not is_hardware_command(command):
                raise RuntimeError((error.stderr or str(error)).strip()) from error
            fallback = cpu_fallback_command(command, fast=fast, video_quality=video_quality)
            try:
                return _run_ffmpeg_command_with_progress(
                    fallback, total_duration=total_duration, on_progress=on_progress
                )
            except subprocess.CalledProcessError as fallback_error:
                raise RuntimeError((fallback_error.stderr or str(fallback_error)).strip()) from fallback_error
    try:
        return subprocess.run(
            command,
            check=True,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            **_hidden_kwargs(),
        )
    except subprocess.CalledProcessError as error:
        if not is_hardware_command(command):
            raise RuntimeError((error.stderr or str(error)).strip()) from error
        fallback = cpu_fallback_command(command, fast=fast, video_quality=video_quality)
        try:
            return subprocess.run(
                fallback,
                check=True,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                **_hidden_kwargs(),
            )
        except subprocess.CalledProcessError as fallback_error:
            raise RuntimeError((fallback_error.stderr or str(fallback_error)).strip()) from fallback_error


def _probe_dims(path) -> tuple[int, int]:
    command = [
        _ff_binary("ffprobe"),
        "-v", "error",
        "-select_streams", "v:0",
        "-show_entries", "stream=width,height",
        "-of", "json",
        str(path),
    ]
    try:
        result = subprocess.run(
            command,
            check=True,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            **_hidden_kwargs(),
        )
        data = json.loads(result.stdout or "{}")
        stream = next(iter(data.get("streams") or []), None)
        if not stream:
            raise RuntimeError(f"Could not probe video dimensions: {Path(path).name}")
        return int(stream["width"]), int(stream["height"])
    except subprocess.CalledProcessError as error:
        raise RuntimeError((error.stderr or str(error)).strip()) from error
    except (KeyError, TypeError, ValueError, json.JSONDecodeError) as error:
        raise RuntimeError(f"Could not probe video dimensions: {Path(path).name}") from error


def _field(obj, name, default=None):
    if isinstance(obj, dict):
        return obj.get(name, default)
    return getattr(obj, name, default)


def _float_value(value, default: float) -> float:
    if value is None:
        return float(default)
    try:
        return float(value)
    except (TypeError, ValueError):
        return float(default)


def _transform_value(transform, name: str, default: float) -> float:
    if transform is None:
        return float(default)
    value = _field(transform, name, None)
    return _float_value(value, default)


def _extract_keyframes(transform) -> list[dict]:
    if transform is None:
        return []
    raw_tracks = _field(transform, "keyframes", None) or []
    result = []
    for track in raw_tracks:
        if isinstance(track, dict):
            prop = track.get("property")
            if prop is None:
                prop = track.get("property_name", "")
            raw_keyframes = track.get("keyframes", []) or []
        else:
            prop = getattr(track, "property_name", getattr(track, "property", ""))
            raw_keyframes = getattr(track, "keyframes", []) or []
        prop = str(prop or "")
        if not prop:
            continue
        entries = []
        for keyframe in raw_keyframes:
            if isinstance(keyframe, dict):
                raw_time = keyframe.get("time", 0.0)
                raw_value = keyframe.get("value", 0.0)
                easing = keyframe.get("easing", "linear")
            else:
                raw_time = getattr(keyframe, "time", 0.0)
                raw_value = getattr(keyframe, "value", 0.0)
                easing = getattr(keyframe, "easing", "linear")
            try:
                time_value = float(raw_time)
                value = float(raw_value)
            except (TypeError, ValueError):
                continue
            if not (math.isfinite(time_value) and math.isfinite(value)):
                continue
            entries.append({
                "time": time_value,
                "value": value,
                "easing": str(easing or "linear"),
            })
        result.append({"property": prop, "keyframes": entries})
    return result


def _extract_crop(layer, filters: dict, metadata: dict) -> dict | None:
    raw_crop = None
    if isinstance(filters, dict):
        raw_crop = filters.get("crop")
    if not raw_crop and isinstance(metadata, dict):
        raw_crop = metadata.get("crop")
    if not isinstance(raw_crop, dict):
        return None
    if "w" not in raw_crop or "h" not in raw_crop:
        return None
    try:
        return {
            "x": _float_value(raw_crop.get("x", 0.0), 0.0),
            "y": _float_value(raw_crop.get("y", 0.0), 0.0),
            "w": _float_value(raw_crop.get("w", 0.0), 0.0),
            "h": _float_value(raw_crop.get("h", 0.0), 0.0),
        }
    except (TypeError, ValueError):
        return None


def _extract_chroma_key(layer, filters: dict, metadata: dict) -> dict:
    raw = (filters or {}).get("chroma_key") or (metadata or {}).get("chroma_key") or {}
    if not isinstance(raw, dict):
        raw = {}
    enabled = bool(raw.get("enabled", False))
    mode = str(raw.get("mode") or "green").strip().lower()
    if mode not in {"green", "black", "custom"}:
        mode = "green"
    color = str(raw.get("color") or "#00ff00").strip()
    similarity = max(0.01, min(0.50, _float_value(raw.get("similarity", 0.18), 0.18)))
    blend = max(0.0, min(0.30, _float_value(raw.get("blend", 0.08), 0.08)))
    return {
        "enabled": enabled,
        "mode": mode,
        "color": color,
        "similarity": similarity,
        "blend": blend,
    }


def _chroma_key_hex(chroma_key: dict) -> str:
    mode = str((chroma_key or {}).get("mode") or "green").lower()
    if mode == "black":
        return "0x000000"
    if mode == "green":
        return "0x00FF00"
    raw = str((chroma_key or {}).get("color") or "00ff00").strip()
    if raw.lower().startswith("0x"):
        raw = raw[2:]
    elif raw.startswith("#"):
        raw = raw[1:]
    if len(raw) != 6:
        raw = "00FF00"
    try:
        int(raw, 16)
    except ValueError:
        raw = "00FF00"
    return f"0x{raw.upper()}"


def _has_audio_stream(path: str) -> bool:
    command = [
        _ff_binary("ffprobe"),
        "-v", "error",
        "-select_streams", "a:0",
        "-show_entries", "stream=codec_type",
        "-of", "json",
        str(path),
    ]
    try:
        result = subprocess.run(
            command,
            check=True,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            **_hidden_kwargs(),
        )
        data = json.loads(result.stdout or "{}")
        return bool(data.get("streams"))
    except Exception:
        return False


def _probe_duration(path: str) -> float:
    command = [
        _ff_binary("ffprobe"),
        "-v", "error",
        "-show_entries", "format=duration",
        "-of", "json",
        str(path),
    ]
    try:
        result = subprocess.run(
            command,
            check=True,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            **_hidden_kwargs(),
        )
        data = json.loads(result.stdout or "{}")
        return float((data.get("format") or {}).get("duration") or 0.0)
    except Exception:
        return 0.0


def extract_pip_layers(timeline_or_dict) -> list[dict]:
    """Extract visible PiP layers from the dedicated PiP track."""
    if timeline_or_dict is None:
        return []
    if isinstance(timeline_or_dict, dict):
        tracks = timeline_or_dict.get("tracks") or []
    elif isinstance(timeline_or_dict, (list, tuple)):
        tracks = timeline_or_dict
    else:
        tracks = getattr(timeline_or_dict, "tracks", None) or []

    layers: list[dict] = []
    for track in tracks:
        if str(_field(track, "name", "") or "") != PIP_TRACK_NAME:
            continue
        if not bool(_field(track, "visible", True)):
            continue
        for layer in _field(track, "layers", None) or []:
            if not bool(_field(layer, "visible", True)):
                continue
            source = str(_field(layer, "source", "") or "").strip()
            if not source:
                continue
            start = _float_value(_field(layer, "start", 0.0), 0.0)
            end = _float_value(_field(layer, "end", 0.0), 0.0)
            if not (math.isfinite(start) and math.isfinite(end) and end > start):
                continue
            source_start = _float_value(_field(layer, "source_start", 0.0), 0.0)
            z_index = int(_float_value(_field(layer, "z_index", 0), 0))
            opacity = _float_value(_field(layer, "opacity", 1.0), 1.0)
            metadata = _field(layer, "metadata", None)
            if not isinstance(metadata, dict):
                metadata = {}
            filters = _field(layer, "filters", None)
            if not isinstance(filters, dict):
                filters = {}

            transform = _field(layer, "transform", None)
            x = _transform_value(transform, "x", 0.0)
            y = _transform_value(transform, "y", 0.0)
            scale_x = _transform_value(transform, "scale_x", 0.3)
            scale_y = _transform_value(transform, "scale_y", 0.3)
            if transform is None:
                x, y, scale_x, scale_y = 0.0, 0.0, 0.3, 0.3

            entry = {
                "id": str(_field(layer, "id", "") or ""),
                "source": source,
                "start": start,
                "end": end,
                "source_start": source_start,
                "z_index": z_index,
                "opacity": opacity,
                "x": x,
                "y": y,
                "scale_x": scale_x,
                "scale_y": scale_y,
                "normalized": metadata.get("normalized") is not False,
                "keyframes": _extract_keyframes(transform),
                "chroma_key": _extract_chroma_key(layer, filters, metadata),
                "volume": max(0.0, min(2.0, _float_value(_field(layer, "volume", 1.0), 1.0))),
                "muted": bool(_field(layer, "muted", False)),
            }
            crop = _extract_crop(layer, filters, metadata)
            if crop is not None:
                entry["crop"] = crop
            layers.append(entry)
    layers.sort(key=lambda item: (int(item.get("z_index", 0)), float(item.get("start", 0.0))))
    return layers


def compile_keyframe_expr(keyframes, prop, default_val, *, time_offset=0.0, scale_expr=None) -> str:
    """Compile a keyframe track into an FFmpeg expression for output-window time t."""
    default_val = float(default_val)
    match = None
    for entry in keyframes or []:
        if isinstance(entry, dict):
            name = entry.get("property")
            if name is None:
                name = entry.get("property_name")
        else:
            name = getattr(entry, "property_name", getattr(entry, "property", None))
        if name == prop:
            match = entry
            break

    raw_keyframes = []
    if match is not None:
        if isinstance(match, dict):
            raw_keyframes = match.get("keyframes", []) or []
        else:
            raw_keyframes = getattr(match, "keyframes", []) or []

    points: list[tuple[float, float]] = []
    offset = float(time_offset)
    for keyframe in raw_keyframes:
        if isinstance(keyframe, dict):
            raw_time = keyframe.get("time", 0.0)
            raw_value = keyframe.get("value", default_val)
        else:
            raw_time = getattr(keyframe, "time", 0.0)
            raw_value = getattr(keyframe, "value", default_val)
        try:
            t = float(raw_time) - offset
            v = float(raw_value)
        except (TypeError, ValueError):
            continue
        if math.isfinite(t) and math.isfinite(v):
            points.append((t, v))
    points.sort(key=lambda item: item[0])

    if not points:
        if scale_expr:
            return f"({default_val:.6g}*{scale_expr})"
        return f"{default_val:.6g}"
    if len(points) == 1:
        value = points[0][1]
        if scale_expr:
            return f"({value:.6g}*{scale_expr})"
        return f"{value:.6g}"

    ts = [point[0] for point in points]
    vs = [point[1] for point in points]
    expr = f"{vs[-1]:.6g}"
    for index in range(len(points) - 1, 0, -1):
        t0, v0 = ts[index - 1], vs[index - 1]
        t1, v1 = ts[index], vs[index]
        if abs(t1 - t0) > 1e-12:
            slope = (v1 - v0) / (t1 - t0)
            segment = f"{v0:.6g}+({slope:.6g})*(t-({t0:.6g}))"
        else:
            segment = f"{v1:.6g}"
        expr = f"if(lt(t,{t1:.6g}),{segment},{expr})"
    expr = f"if(lt(t,{ts[0]:.6g}),{vs[0]:.6g},{expr})"
    expr = expr.replace(",", r"\,")
    if scale_expr:
        return f"({expr})*{scale_expr}"
    return expr


def _eval_keyframe_value(keyframes, prop, default_val, local_t) -> float:
    """Evaluate a keyframe track at layer-local time ``local_t``."""
    default_val = float(default_val)
    match = None
    for entry in keyframes or []:
        if isinstance(entry, dict):
            name = entry.get("property")
            if name is None:
                name = entry.get("property_name")
        else:
            name = getattr(entry, "property_name", getattr(entry, "property", None))
        if name == prop:
            match = entry
            break

    raw_keyframes = []
    if match is not None:
        if isinstance(match, dict):
            raw_keyframes = match.get("keyframes", []) or []
        else:
            raw_keyframes = getattr(match, "keyframes", []) or []

    points: list[tuple[float, float]] = []
    for keyframe in raw_keyframes:
        if isinstance(keyframe, dict):
            raw_time = keyframe.get("time", 0.0)
            raw_value = keyframe.get("value", default_val)
        else:
            raw_time = getattr(keyframe, "time", 0.0)
            raw_value = getattr(keyframe, "value", default_val)
        try:
            t = float(raw_time)
            v = float(raw_value)
        except (TypeError, ValueError):
            continue
        if math.isfinite(t) and math.isfinite(v):
            points.append((t, v))
    points.sort(key=lambda item: item[0])

    if not points:
        return float(default_val)
    if local_t <= points[0][0]:
        return float(points[0][1])
    if local_t >= points[-1][0]:
        return float(points[-1][1])
    for index in range(len(points) - 1):
        t0, v0 = points[index]
        t1, v1 = points[index + 1]
        if t0 <= local_t <= t1:
            if abs(t1 - t0) <= 1e-12:
                return float(v1)
            ratio = (local_t - t0) / (t1 - t0)
            return float(v0 + (v1 - v0) * ratio)
    return float(points[-1][1])


def evaluate_pip_at_time(pip: dict, time_seconds: float) -> dict | None:
    """Return the evaluated PiP layer payload at timeline ``time_seconds``."""
    if not isinstance(pip, dict):
        return None
    source = str(pip.get("source") or "").strip()
    if not source:
        return None
    try:
        start = float(pip.get("start", 0.0))
        end = float(pip.get("end", 0.0))
        t = float(time_seconds)
    except (TypeError, ValueError):
        return None
    if not (math.isfinite(start) and math.isfinite(end) and end > start):
        return None
    if not math.isfinite(t):
        return None
    if t < start or t >= end:
        return None
    local_t = max(0.0, t - start)
    media_time = max(
        0.0,
        _float_value(pip.get("source_start", 0.0), 0.0) + local_t,
    )
    keyframes = pip.get("keyframes") or []
    x = _eval_keyframe_value(keyframes, "x", _float_value(pip.get("x", 0.0), 0.0), local_t)
    y = _eval_keyframe_value(keyframes, "y", _float_value(pip.get("y", 0.0), 0.0), local_t)
    scale_x = _eval_keyframe_value(
        keyframes, "scale_x", _float_value(pip.get("scale_x", 0.3), 0.3), local_t
    )
    scale_y = _eval_keyframe_value(
        keyframes, "scale_y", _float_value(pip.get("scale_y", 0.3), 0.3), local_t
    )
    opacity = _eval_keyframe_value(
        keyframes, "opacity", _float_value(pip.get("opacity", 1.0), 1.0), local_t
    )
    crop = pip.get("crop")
    return {
        "id": str(pip.get("id", "") or ""),
        "source": source,
        "media_time": media_time,
        "x": x,
        "y": y,
        "scale_x": scale_x,
        "scale_y": scale_y,
        "normalized": bool(pip.get("normalized", True)),
        "opacity": opacity,
        "crop": dict(crop) if isinstance(crop, dict) else crop,
        "z_index": int(_float_value(pip.get("z_index", 0), 0)),
        "chroma_key": _extract_chroma_key({}, {}, pip) if isinstance(pip.get("chroma_key"), dict) else _extract_chroma_key({}, {}, {}),
        "volume": max(0.0, min(2.0, _float_value(pip.get("volume", 1.0), 1.0))),
        "muted": bool(pip.get("muted", False)),
    }


def filter_active_pip_layers(pip_layers, *, window_start=0.0, window_duration=None) -> list[dict]:
    """Return PiP layers whose sources exist and overlap the target window."""
    window_start = float(window_start)
    window_end = None if window_duration is None else window_start + float(window_duration)
    active = []
    for pip in pip_layers or []:
        source = str((pip or {}).get("source") or "")
        if not source or not os.path.isfile(source):
            continue
        try:
            start = float(pip.get("start", 0.0))
            end = float(pip.get("end", 0.0))
        except (TypeError, ValueError):
            continue
        if not (math.isfinite(start) and math.isfinite(end) and end > start):
            continue
        if end <= window_start:
            continue
        if window_end is not None and start >= window_end:
            continue
        active.append(pip)
    return active


def build_pip_video_filter_parts(
    active,
    *,
    base_label: str,
    base_w: int,
    base_h: int,
    input_start_index: int,
    window_start: float = 0.0,
    window_duration=None,
    final_pad_name: str = "[out]",
) -> tuple[list[str], list[str], str, list[tuple[int, str, float, float, float]]]:
    """Build FFmpeg input args and video filter chains for active PiP layers.

    Returns ``(input_args, chains, output_label, audio_candidates)`` without
    probing any media files.
    """
    window_start = float(window_start)
    window_end = None if window_duration is None else window_start + float(window_duration)
    active = list(active or [])
    input_args: list[str] = []
    chains: list[str] = []
    audio_candidates: list[tuple[int, str, float, float, float]] = []
    prev_label = base_label

    for index, pip in enumerate(active):
        in_idx = input_start_index + index
        pip_start = float(pip.get("start", 0.0))
        pip_end = float(pip.get("end", 0.0))
        win_end = window_end if window_end is not None else pip_end
        clip_start = max(pip_start, window_start)
        clip_end = min(pip_end, win_end) if window_duration is not None else pip_end
        rel_start = max(0.0, clip_start - window_start)
        rel_end = max(rel_start + 0.01, clip_end - window_start)
        pip_seek = max(
            0.0,
            float(pip.get("source_start", 0.0) or 0.0) + (clip_start - pip_start),
        )
        pip_dur = max(0.04, rel_end - rel_start)
        source = str(pip["source"])
        input_args += [
            "-ss", f"{pip_seek:.6f}",
            "-t", f"{pip_dur:.6f}",
            "-i", source,
        ]

        filters: list[str] = []
        crop = pip.get("crop")
        if isinstance(crop, dict) and "w" in crop and "h" in crop:
            try:
                cx = _float_value(crop.get("x", 0.0), 0.0)
                cy = _float_value(crop.get("y", 0.0), 0.0)
                cw = _float_value(crop.get("w", 0.0), 0.0)
                ch = _float_value(crop.get("h", 0.0), 0.0)
            except (TypeError, ValueError):
                cx = cy = cw = ch = 0.0
            if cw > 0 and ch > 0:
                if all(value <= 1.01 for value in (cx, cy, cw, ch)):
                    filters.append(f"crop=iw*{cw:.6g}:ih*{ch:.6g}:iw*{cx:.6g}:ih*{cy:.6g}")
                else:
                    filters.append(
                        f"crop={int(cw)}:{int(ch)}:{int(cx)}:{int(cy)}"
                    )

        chroma_key = (
            _extract_chroma_key({}, {}, pip)
            if isinstance(pip.get("chroma_key"), dict)
            else _extract_chroma_key({}, {}, {})
        )
        if chroma_key.get("enabled"):
            filters.append(
                f"format=rgba,colorkey={_chroma_key_hex(chroma_key)}:"
                f"{chroma_key['similarity']:.3f}:{chroma_key['blend']:.3f}"
            )

        scale_x = _float_value(pip.get("scale_x", 0.3), 0.3)
        scale_y = _float_value(pip.get("scale_y", 0.3), 0.3)
        tw = max(2, int(round(base_w * scale_x)) // 2 * 2)
        th = max(2, int(round(base_h * scale_y)) // 2 * 2)
        filters.append(f"scale={tw}:{th}")

        opacity = _float_value(pip.get("opacity", 1.0), 1.0)
        if opacity < 0.999:
            filters.append(f"format=rgba,colorchannelmixer=aa={opacity:.4f}")
        filters.append(f"setpts=PTS-STARTPTS+{rel_start:.6f}/TB")
        source_label = f"[pip_src_{index}]"
        chains.append(f"[{in_idx}:v]{','.join(filters)}{source_label}")

        pip_vol = max(0.0, min(2.0, _float_value(pip.get("volume", 1.0), 1.0)))
        pip_muted = bool(pip.get("muted", False))
        if not pip_muted and pip_vol > 1e-4:
            audio_candidates.append((in_idx, source, rel_start, pip_dur, pip_vol))

        normalized = bool(pip.get("normalized", True))
        time_offset = window_start - pip_start
        x_expr = compile_keyframe_expr(
            pip.get("keyframes") or [],
            "x",
            _float_value(pip.get("x", 0.0), 0.0),
            time_offset=time_offset,
            scale_expr="main_w" if normalized else None,
        )
        y_expr = compile_keyframe_expr(
            pip.get("keyframes") or [],
            "y",
            _float_value(pip.get("y", 0.0), 0.0),
            time_offset=time_offset,
            scale_expr="main_h" if normalized else None,
        )
        out_label = final_pad_name if index == len(active) - 1 else f"[pip_ov_{index}]"
        chains.append(
            f"{prev_label}{source_label}overlay="
            f"x={x_expr}:y={y_expr}:"
            f"enable='between(t,{rel_start:.6f},{rel_end:.6f})':"
            f"eof_action=pass:shortest=0{out_label}"
        )
        prev_label = out_label

    return input_args, chains, prev_label, audio_candidates


def build_pip_audio_filter_parts(base_video_path, audio_candidates, *, audio_out_label: str = "[aout]") -> tuple[list[str], str | None]:
    """Build audio mix filter chains for PiP clips that actually have audio."""
    audio_pips: list[tuple[int, float, float, float]] = []
    for candidate in audio_candidates or []:
        try:
            in_idx, source, rel_start, pip_dur, pip_vol = candidate
        except (TypeError, ValueError):
            continue
        if not _has_audio_stream(source):
            continue
        audio_pips.append((in_idx, rel_start, pip_dur, pip_vol))
    if not audio_pips:
        return [], None

    chains: list[str] = []
    for k, (in_idx, rel_s, p_dur, p_vol) in enumerate(audio_pips):
        delay_ms = max(0, int(round(rel_s * 1000.0)))
        delay_part = f",adelay={delay_ms}|{delay_ms}" if delay_ms > 0 else ""
        chains.append(
            f"[{in_idx}:a]atrim=duration={p_dur:.6f},"
            f"asetpts=PTS-STARTPTS,aresample=48000,"
            f"aformat=channel_layouts=stereo,"
            f"volume={p_vol:.4f}{delay_part}[pipa{k}]"
        )
    if _has_audio_stream(base_video_path):
        chains.append("[0:a]aresample=48000,aformat=channel_layouts=stereo[abase]")
    else:
        base_dur = max(0.1, _probe_duration(base_video_path))
        chains.append(f"anullsrc=r=48000:cl=stereo:d={base_dur:.6f}[abase]")
    mix_inputs = "[abase]" + "".join(f"[pipa{k}]" for k in range(len(audio_pips)))
    chains.append(
        f"{mix_inputs}amix=inputs={1 + len(audio_pips)}:"
        f"duration=first:dropout_transition=0:normalize=0{audio_out_label}"
    )
    return chains, audio_out_label


def apply_pip_layers(
    base_video_path,
    pip_layers,
    output_path,
    *,
    window_start=0.0,
    window_duration=None,
    threads=None,
    include_audio=True,
    on_progress=None,
) -> str:
    """Composite active PiP layers onto a base video."""
    window_start = float(window_start)
    active = filter_active_pip_layers(
        pip_layers, window_start=window_start, window_duration=window_duration
    )
    if not active:
        return base_video_path

    base_w, base_h = _probe_dims(base_video_path)
    command = [_ff_binary("ffmpeg"), "-nostdin", "-v", "error", "-y", "-i", str(base_video_path)]
    input_args, chains, output_label, audio_candidates = build_pip_video_filter_parts(
        active,
        base_label="[0:v]",
        base_w=base_w,
        base_h=base_h,
        input_start_index=1,
        window_start=window_start,
        window_duration=window_duration,
        final_pad_name="[out]",
    )
    command += input_args
    pip_aout = None
    if include_audio:
        audio_chains, pip_aout = build_pip_audio_filter_parts(
            base_video_path, audio_candidates, audio_out_label="[aout]"
        )
        if pip_aout:
            chains.extend(audio_chains)

    if not include_audio:
        command += [
            "-filter_complex", ";".join(chains),
            "-map", output_label,
            "-an",
            *preferred_args(_ff_binary("ffmpeg"), fast=True),
        ]
    elif pip_aout:
        command += [
            "-filter_complex", ";".join(chains),
            "-map", output_label,
            "-map", pip_aout,
            "-c:a", "aac",
            "-b:a", "192k",
            *preferred_args(_ff_binary("ffmpeg"), fast=True),
        ]
    else:
        command += [
            "-filter_complex", ";".join(chains),
            "-map", output_label,
            "-map", "0:a?",
            "-c:a", "copy",
            *preferred_args(_ff_binary("ffmpeg"), fast=True),
        ]
    if threads:
        command += ["-threads", str(max(1, int(threads)))]
    command.append(str(output_path))
    interactive = callable(on_progress) or callable(_live_preview_callback.get())
    if window_duration is not None:
        total_duration = float(window_duration)
    elif interactive:
        total_duration = _probe_duration(base_video_path)
    else:
        total_duration = None
    _run_ffmpeg_with_fallback(
        command,
        fast=True,
        total_duration=total_duration,
        on_progress=on_progress,
    )
    return str(output_path)


def _parse_transition(tx):
    if isinstance(tx, dict):
        tx_type = tx.get("type")
        raw_duration = tx.get("duration", 0.0)
    elif isinstance(tx, (tuple, list)) and len(tx) >= 2:
        tx_type = tx[0]
        raw_duration = tx[1]
    else:
        return None
    if not isinstance(tx_type, str) or tx_type not in SUPPORTED_TRANSITIONS:
        return None
    try:
        duration = float(raw_duration)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(duration) or duration <= 0:
        return None
    return tx_type, duration


def apply_clip_transitions(
    segment_paths,
    segment_durations,
    transitions,
    output_path,
    *,
    audio=False,
    threads=None,
) -> str:
    """Join rendered segments with hard cuts and supported FFmpeg transitions."""
    segment_paths = list(segment_paths or [])
    segment_durations = list(segment_durations or [])
    transitions = list(transitions or [])
    count = len(segment_paths)
    if count == 0:
        raise ValueError("No segments to assemble")
    if count != len(segment_durations):
        raise ValueError("Segment durations must match segment paths")
    if count == 1:
        source = str(segment_paths[0])
        target = str(output_path)
        if os.path.abspath(source) != os.path.abspath(target):
            shutil.copyfile(source, target)
        return target

    command = [_ff_binary("ffmpeg"), "-nostdin", "-v", "error", "-y"]
    for path in segment_paths:
        command += ["-i", str(path)]

    chains: list[str] = []
    if audio:
        prev = "[0:a]"
    else:
        for index in range(count):
            chains.append(f"[{index}:v]settb=AVTB,format=yuv420p[v{index}]")
        prev = "[v0]"

    cumulative = float(segment_durations[0])
    for index in range(1, count):
        dur_prev = float(segment_durations[index - 1])
        dur_curr = float(segment_durations[index])
        tx = transitions[index - 1] if index - 1 < len(transitions) else None
        final = index == count - 1
        if audio:
            input_label = f"[{index}:a]"
            out_label = "[aout]" if final else f"[s{index}]"
        else:
            input_label = f"[v{index}]"
            out_label = "[vout]" if final else f"[s{index}]"

        parsed = _parse_transition(tx)
        used_transition = False
        if parsed is not None:
            tx_type, tx_duration = parsed
            overlap = min(tx_duration, min(dur_prev, dur_curr) * 0.45)
            if overlap > 0.005:
                if audio:
                    chains.append(
                        f"{prev}{input_label}acrossfade=d={overlap:.6f}:c1=tri:c2=tri{out_label}"
                    )
                else:
                    offset = max(0.0, cumulative - overlap)
                    chains.append(
                        f"{prev}{input_label}xfade=transition={tx_type}:"
                        f"duration={overlap:.6f}:offset={offset:.6f}{out_label}"
                    )
                cumulative = cumulative + dur_curr - overlap
                used_transition = True
        if not used_transition:
            if audio:
                chains.append(
                    f"{prev}{input_label}concat=n=2:v=0:a=1{out_label}"
                )
            else:
                chains.append(
                    f"{prev}{input_label}concat=n=2:v=1:a=0{out_label}"
                )
            cumulative += dur_curr
        prev = out_label

    command += ["-filter_complex", ";".join(chains), "-map", prev]
    if audio:
        command += ["-c:a", "pcm_s16le", "-vn"]
    else:
        command += [
            *preferred_args(_ff_binary("ffmpeg"), fast=True),
        ]
        if threads:
            command += ["-threads", str(max(1, int(threads)))]
        command += ["-an"]
    command.append(str(output_path))
    _run_ffmpeg_with_fallback(command, fast=True)
    return str(output_path)
