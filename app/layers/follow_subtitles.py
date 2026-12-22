from __future__ import annotations

import copy
import math
from typing import Any, Iterable

from app.layers.blur import BlurLayer

FOLLOW_FLAG = "_follow_subtitles"
ORIGINAL = "_blur_original"


def merge_subtitle_windows(
    segments: Iterable[dict[str, Any]],
    *,
    gap: float = 0.35,
    pad: float = 0.05,
    min_duration: float = 0.12,
    duration: float | None = None,
) -> list[tuple[float, float]]:
    """Turn subtitle segments into padded, merged (start, end) windows in seconds."""
    raw: list[tuple[float, float]] = []
    for seg in segments or []:
        if not isinstance(seg, dict):
            continue
        try:
            s = float(seg.get("start"))
            e = float(seg.get("end"))
        except (TypeError, ValueError):
            continue
        if not (math.isfinite(s) and math.isfinite(e)) or e <= s:
            continue
        if not str(seg.get("text", "") or "").strip():
            continue
        s -= pad
        e += pad
        s = max(0.0, s)
        if duration is not None:
            e = min(float(duration), e)
            s = min(s, float(duration))
        if e > s:
            raw.append((s, e))
    raw.sort()
    merged: list[list[float]] = []
    for s, e in raw:
        if merged and s - merged[-1][1] <= gap:
            merged[-1][1] = max(merged[-1][1], e)
        else:
            merged.append([s, e])
    return [(s, e) for s, e in merged if e - s >= min_duration]


def build_follow_layers(template: BlurLayer, windows: Iterable[tuple[float, float]]) -> list[BlurLayer]:
    """Clone template geometry/style into one timed BlurLayer per window."""
    layers: list[BlurLayer] = []
    for i, (start, end) in enumerate(windows, 1):
        meta = copy.deepcopy(dict(template.metadata or {}))
        meta[FOLLOW_FLAG] = True
        if ORIGINAL not in meta:
            meta[ORIGINAL] = copy.deepcopy(template.to_dict())
        layers.append(BlurLayer(
            name=f"{template.name} (sub {i})",
            start=float(start),
            end=float(end),
            z_index=template.z_index,
            visible=template.visible,
            locked=template.locked,
            opacity=template.opacity,
            blend_mode=template.blend_mode,
            metadata=meta,
            position_x=template.position_x,
            position_y=template.position_y,
            width=template.width,
            height=template.height,
            blur_strength=template.blur_strength,
            blur_opacity=template.blur_opacity,
            pixelate=template.pixelate,
            pixelate_size=template.pixelate_size,
            delogo=bool(getattr(template, "delogo", False)),
        ))
    return layers


def follow_payload(layer):
    meta = getattr(layer, "metadata", None) or {}
    if not meta.get(FOLLOW_FLAG):
        return {}
    return {"follow_subtitles": True, ORIGINAL: meta.get(ORIGINAL)}


def group_id(layer):
    meta = layer.metadata or {}
    if not meta.get(FOLLOW_FLAG):
        return None
    # Older projects could only contain one generated group.
    return (meta.get(ORIGINAL) or {}).get("id") or "legacy"


def propagate_group_geometry(track, source_layer, *, x=None, y=None, width=None, height=None) -> bool:
    """Copy geometry changes from one member to all unlocked layers in the same follow group."""
    key = group_id(source_layer)
    if not key or track is None or getattr(track, "locked", False):
        return False
    changed = False
    for member in getattr(track, "layers", ()):
        if member is source_layer or group_id(member) != key or getattr(member, "locked", False):
            continue
        if x is not None:
            member.position_x = x
        if y is not None:
            member.position_y = y
        if width is not None:
            member.width = width
        if height is not None:
            member.height = height
        changed = True
    return changed


def propagate_group_style(track, source_layer) -> bool:
    """Copy blur style changes from one member to all unlocked layers in the same follow group."""
    key = group_id(source_layer)
    if not key or track is None or getattr(track, "locked", False):
        return False
    changed = False
    for member in getattr(track, "layers", ()):
        if member is source_layer or group_id(member) != key or getattr(member, "locked", False):
            continue
        member.blur_strength = source_layer.blur_strength
        member.blur_opacity = source_layer.blur_opacity
        member.pixelate = source_layer.pixelate
        member.pixelate_size = source_layer.pixelate_size
        member.delogo = bool(getattr(source_layer, "delogo", False))
        changed = True
    return changed


def replace_group(track, selected, windows=None, *, restore=False):
    """Replace just one region in its original stack position."""
    key = group_id(selected)
    members = [l for l in track.layers if group_id(l) == key] if key else [selected]
    if track.locked or any(l.locked for l in members):
        return "Blur is locked. Unlock the track and its layers first."
    original = selected.metadata.get(ORIGINAL)
    if restore:
        if not original:
            return "No original blur saved for this layer."
        output = [BlurLayer.from_dict(copy.deepcopy(original))]
    else:
        if not windows:
            return "No subtitles available to follow."
        template = copy.deepcopy(selected)
        if original:
            template.name = original["name"]
        elif key:
            template.metadata.pop(FOLLOW_FLAG, None)
            template.name = template.name.split(" (sub ")[0]
            template.start, template.end = 0.0, 0.0
        output = build_follow_layers(template, windows)
        if key == "legacy":
            # No original snapshot exists for old groups.
            for layer in output:
                layer.metadata.pop(ORIGINAL, None)
    first = track.layers.index(members[0])
    ids = {l.id for l in members}
    kept = [l for l in track.layers if l.id not in ids]
    track.layers[:] = kept[:first] + output + kept[first:]
    return output


def sync_follow_groups(model, segments, selected_id):
    track = next((t for t in getattr(model, "tracks", ()) if t.name == "B1"), None)
    if not track or track.locked:
        return False, selected_id
    groups = {}
    for layer in track.layers:
        key = group_id(layer)
        if key:
            groups.setdefault(key, []).append(layer)
    if not groups:
        return False, selected_id
    windows = merge_subtitle_windows(segments, duration=model.duration or None)
    if not windows:
        return False, selected_id
    changed = False
    for members in groups.values():
        if any(l.locked for l in members):
            continue
        if [(l.start, l.end) for l in members] == windows:
            continue
        changed = True
        if len(members) == len(windows):
            for layer, (start, end) in zip(members, windows):
                layer.start, layer.end = start, end
        else:
            output = replace_group(track, members[0], windows)
            for i, layer in enumerate(members):
                if layer.id == selected_id:
                    selected_id = output[min(i, len(output)-1)].id
    return changed, selected_id
