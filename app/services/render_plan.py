"""Canonical pure timeline plan and mapping for V1/A1 source media."""
from __future__ import annotations

from dataclasses import dataclass
import math

from app.services.media_sources import PRIMARY_SOURCE_ID, normalize_source_id
from app.services.pip_and_transitions import SUPPORTED_TRANSITIONS

SOURCE_TRACKS = {"V1 Video": "video", "A1 Audio": "audio"}
EDIT_EPS = 0.0005
PLAN_EPS = 1e-7


@dataclass(frozen=True)
class SourcePart:
    start: float
    end: float
    source_start: float | None
    speed: float = 1.0
    source_id: str = PRIMARY_SOURCE_ID
    volume: float = 1.0
    muted: bool = False
    transform: tuple | None = None
    freeze: bool = False
    transition: tuple | None = None


def layer_source_start(clip) -> float:
    return float(clip.metadata.get("source_start", clip.source_start))


def layer_speed(clip) -> float:
    raw = getattr(clip, "speed", 1.0)
    return 1.0 if raw is None else float(raw)


def layer_volume(clip) -> float:
    raw = getattr(clip, "volume", 1.0)
    return max(0.0, float(1.0 if raw is None else raw))


def layer_muted(clip) -> bool:
    return bool(getattr(clip, "muted", False))


def layer_freeze(clip) -> bool:
    metadata = getattr(clip, "metadata", None) or {}
    return bool(getattr(clip, "freeze_frame", False) or metadata.get("freeze_frame", False))


def _transform_value(transform, name: str, default: float) -> float:
    value = getattr(transform, name, default) if transform is not None else default
    return float(default if value is None else value)


def layer_clip_transform(clip) -> dict | None:
    transform = getattr(clip, "transform", None)
    x = _transform_value(transform, "x", 0.0)
    y = _transform_value(transform, "y", 0.0)
    scale_x = _transform_value(transform, "scale_x", 1.0)
    scale_y = _transform_value(transform, "scale_y", 1.0)
    rotation = _transform_value(transform, "rotation", 0.0)
    flip_h = bool(getattr(clip, "flip_h", False))
    flip_v = bool(getattr(clip, "flip_v", False))
    if (abs(x) <= PLAN_EPS and abs(y) <= PLAN_EPS
            and abs(scale_x - 1.0) <= PLAN_EPS and abs(scale_y - 1.0) <= PLAN_EPS
            and abs(rotation) <= PLAN_EPS and not flip_h and not flip_v):
        return None
    return {
        "x": round(x, 4),
        "y": round(y, 4),
        "scale_x": round(scale_x, 4),
        "scale_y": round(scale_y, 4),
        "rotation": round(rotation, 4),
        "flip_h": flip_h,
        "flip_v": flip_v,
    }


def transform_key(transform) -> tuple | None:
    if not transform:
        return None
    if isinstance(transform, tuple):
        return transform
    return tuple(sorted((key, value) for key, value in transform.items()))


def layer_transition(clip) -> dict | None:
    transition = getattr(clip, "transition", None)
    if not isinstance(transition, dict):
        return None
    tx_type = transition.get("type")
    if not isinstance(tx_type, str) or tx_type not in SUPPORTED_TRANSITIONS:
        return None
    try:
        duration = float(transition.get("duration", 0.0))
    except (TypeError, ValueError):
        return None
    if not math.isfinite(duration) or duration <= 0:
        return None
    return {"type": tx_type, "duration": round(duration, 4)}


def transition_key(tx) -> tuple | None:
    if not tx:
        return None
    if isinstance(tx, dict):
        try:
            tx_type = str(tx["type"])
            duration = round(float(tx["duration"]), 4)
        except (KeyError, TypeError, ValueError):
            return None
        if tx_type not in SUPPORTED_TRANSITIONS or not math.isfinite(duration) or duration <= 0:
            return None
        return (tx_type, duration)
    if isinstance(tx, tuple) and len(tx) == 2:
        return tx
    return None


def layer_source_id(clip) -> str:
    metadata = getattr(clip, "metadata", None) or {}
    value = metadata.get("source_id") if isinstance(metadata, dict) else None
    if not value:
        value = getattr(clip, "source_id", "")
    return normalize_source_id(value)


def layer_source_end(clip) -> float:
    return layer_source_start(clip) + (clip.end - clip.start) * layer_speed(clip)


def are_contiguous_layers(first, second) -> bool:
    """True when second continues first's exact source media without overlap.

    Allows closing an accidental gap between consecutive slices (e.g. after a slight
    nudge or Ripple Move), while rejecting deletions where source frames are missing
    or clips with different playback speeds.
    """
    if layer_source_id(first) != layer_source_id(second):
        return False
    if second.start < first.end - EDIT_EPS:
        return False
    if abs(layer_speed(first) - layer_speed(second)) > PLAN_EPS:
        return False
    return abs(layer_source_end(first) - layer_source_start(second)) <= EDIT_EPS


def render_plan(tracks, duration, *, keep_splits=False, sources=None) -> dict:
    """Coalesce adjacent slices so a split by itself never triggers encoding."""
    base_duration = float(duration)
    clip_end = max(
        (float(clip.end) for tr in tracks if tr.name in SOURCE_TRACKS for clip in tr.layers),
        default=0.0,
    )
    effective_duration = max(base_duration, clip_end)
    result = {"duration": effective_duration}
    changed = effective_duration > base_duration + EDIT_EPS
    used_sids: set[str] = set()
    for tr in tracks:
        if tr.name not in SOURCE_TRACKS:
            continue
        rows = []
        prev_sid = None
        prev_volume = 1.0
        prev_muted = False
        prev_freeze = False
        prev_tx_key = None
        prev_transition = None
        for clip in sorted(tr.layers, key=lambda c: c.start):
            sid = layer_source_id(clip)
            used_sids.add(sid)
            if sid != PRIMARY_SOURCE_ID:
                changed = True
            start = layer_source_start(clip)
            speed = layer_speed(clip)
            volume = layer_volume(clip)
            muted = layer_muted(clip)
            freeze = layer_freeze(clip)
            tx = layer_clip_transform(clip)
            tx_key = transform_key(tx)
            tr_value = layer_transition(clip)
            tr_key = transition_key(tr_value)
            if (abs(volume - 1.0) > PLAN_EPS or muted or freeze or tx is not None
                    or tr_value is not None):
                changed = True
            clip_start = float(clip.start)
            clip_end_t = float(clip.end)
            if (not all(math.isfinite(value) for value in (clip_start, clip_end_t, start, speed))
                    or start < 0 or speed <= 0 or clip_start < 0 or clip_end_t < clip_start):
                raise ValueError("Invalid source clip range")
            prev_speed = float(rows[-1].get("speed", 1.0)) if rows else 1.0
            if (not keep_splits and rows and prev_sid == sid
                    and abs(rows[-1]["end"] - clip_start) < EDIT_EPS
                    and abs(prev_speed - speed) < PLAN_EPS
                    and abs(rows[-1]["source_start"] + (clip_start - rows[-1]["start"]) * prev_speed - start) < EDIT_EPS
                    and abs(prev_volume - volume) <= PLAN_EPS
                    and prev_muted == muted
                    and prev_freeze == freeze
                    and prev_tx_key == tx_key
                    and prev_transition is None
                    and tr_key is None):
                rows[-1]["end"] = clip.end
            else:
                row = dict(start=clip.start, end=clip.end, source_start=start)
                if abs(speed - 1.0) > PLAN_EPS:
                    row["speed"] = speed
                if sid != PRIMARY_SOURCE_ID:
                    row["source_id"] = sid
                if abs(volume - 1.0) > PLAN_EPS:
                    row["volume"] = volume
                if muted:
                    row["muted"] = True
                if freeze:
                    row["freeze"] = True
                if tx is not None:
                    row["transform"] = tx
                if tr_value is not None:
                    row["transition"] = tr_value
                rows.append(row)
            prev_sid = sid
            prev_volume = volume
            prev_muted = muted
            prev_freeze = freeze
            prev_tx_key = tx_key
            prev_transition = tr_key
        result[SOURCE_TRACKS[tr.name]] = rows
        if (len(rows) != 1 or abs(rows[0]["start"]) > EDIT_EPS or rows[0]["source_start"] > EDIT_EPS
                or abs(rows[0]["end"] - base_duration) > EDIT_EPS
                or abs(float(rows[0].get("speed", 1.0)) - 1.0) > PLAN_EPS):
            changed = True
    if any(sid != PRIMARY_SOURCE_ID for sid in used_sids):
        plan_sources = {}
        for sid in used_sids:
            entry = (sources or {}).get(sid)
            if isinstance(entry, str):
                path = entry
            elif isinstance(entry, dict):
                path = entry.get("path")
            else:
                path = ""
            path = str(path or "")
            if path:
                plan_sources[sid] = path
        if plan_sources:
            result["sources"] = plan_sources
    return result if changed and "audio" in result and "video" in result else {}


def source_parts(plan, track, *, merge=True) -> list[SourcePart]:
    """Return a continuous clock of source ranges and gaps for one track."""
    duration = float(plan.get("duration", 0))
    if not math.isfinite(duration) or duration <= 0:
        raise ValueError("Invalid source timeline duration")
    if track not in plan:
        return [SourcePart(0, duration, 0)]
    ranges = []
    cursor = 0.0
    for clip in sorted(plan[track], key=lambda clip: clip["start"]):
        start, end, source = (float(clip[field]) for field in ("start", "end", "source_start"))
        speed = float(clip.get("speed", 1.0))
        sid = normalize_source_id(clip.get("source_id"))
        raw_volume = clip.get("volume", 1.0)
        volume = max(0.0, float(1.0 if raw_volume is None else raw_volume))
        muted = bool(clip.get("muted", False))
        freeze = bool(clip.get("freeze", False))
        tx_key = transform_key(clip.get("transform"))
        tr_key = transition_key(clip.get("transition"))
        if not all(math.isfinite(value) for value in (start, end, source, speed)) or source < 0 or speed <= 0:
            raise ValueError("Invalid source clip range")
        left, right = max(cursor, start), min(duration, end)
        if right <= left + PLAN_EPS:
            continue
        if left > cursor + PLAN_EPS:
            ranges.append(SourcePart(cursor, left, None))
        source += (left - start) * speed
        previous = ranges[-1] if ranges else None
        if (merge and previous and previous.source_start is not None and previous.source_id == sid
                and abs(previous.end - left) < PLAN_EPS
                and abs(previous.speed - speed) < PLAN_EPS
                and abs(previous.source_start + (previous.end - previous.start) * speed - source) < PLAN_EPS
                and abs(previous.volume - volume) <= PLAN_EPS
                and previous.muted == muted
                and previous.freeze == freeze
                and previous.transform == tx_key
                and previous.transition is None
                and tr_key is None):
            ranges[-1] = SourcePart(previous.start, right, previous.source_start, speed, sid,
                                    previous.volume, previous.muted, previous.transform, previous.freeze,
                                    previous.transition)
        else:
            ranges.append(SourcePart(left, right, source, speed, sid, volume, muted, tx_key, freeze, tr_key))
        cursor = right
    if cursor < duration - PLAN_EPS:
        ranges.append(SourcePart(cursor, duration, None))
    return ranges


def edited_parts(plan, track) -> list[SourcePart]:
    if track not in (plan or {}):
        return []
    parts = source_parts(plan, track)
    if (len(parts) == 1 and parts[0].source_id == PRIMARY_SOURCE_ID
            and parts[0].source_start == 0 and abs(parts[0].start) < PLAN_EPS
            and abs(parts[0].end - float(plan["duration"])) < PLAN_EPS
            and abs(parts[0].speed - 1.0) < PLAN_EPS
            and abs(parts[0].volume - 1.0) <= PLAN_EPS
            and not parts[0].muted and not parts[0].freeze
            and parts[0].transform is None
            and parts[0].transition is None):
        return []
    return parts


def has_source_edits(plan, track) -> bool:
    return bool(edited_parts(plan, track))


def warped_source_segments(parts, clock_parts):
    """Yield (source_id, source, start, duration, speed, freeze) clock mappings."""
    if not parts:
        return
    for media, target, duration, speed, freeze in clock_parts:
        if freeze:
            anchor = min(media, max(0.0, parts[-1].end - PLAN_EPS))
            for clip in parts:
                if clip.start <= anchor < clip.end:
                    source = None if clip.source_start is None else clip.source_start + (anchor - clip.start) * clip.speed
                    yield clip.source_id, source, target, duration, 1.0, True
                    break
            continue
        right = media + duration * speed
        for clip in parts:
            left, end = max(media, clip.start), min(right, clip.end)
            if end <= left + PLAN_EPS:
                continue
            source = None if clip.source_start is None else clip.source_start + (left - clip.start) * clip.speed
            yield clip.source_id, source, target + (left - media) / speed, (end - left) / speed, clip.speed * speed, False


def warped_source_parts(parts, clock_parts):
    """Yield source/timeline mappings after applying the global Fit Voice clock.

    Each result is (source, start, duration, speed, freeze). A None source
    represents a gap, including freezes whose anchor lands inside a gap.
    """
    for _source_id, source, start, duration, speed, freeze in warped_source_segments(parts, clock_parts):
        yield source, start, duration, speed, freeze


def timeline_to_source_point(plan, track, timeline_t: float) -> tuple[str, float] | None:
    """Map a timeline time to (source_id, source_time), or None in a gap/outside."""
    t = float(timeline_t)
    for part in source_parts(plan, track):
        if part.start - PLAN_EPS <= t < part.end - PLAN_EPS:
            if part.source_start is None:
                return None
            return part.source_id, part.source_start + (t - part.start) * part.speed
    return None


def source_to_timeline_points(plan, track, source_id: str, source_t: float) -> list[float]:
    """Map a source time on one source id to all matching timeline times."""
    sid = normalize_source_id(source_id)
    t = float(source_t)
    points = []
    for part in source_parts(plan, track):
        if part.source_start is None or part.source_id != sid:
            continue
        source_end = part.source_start + (part.end - part.start) * part.speed
        if part.source_start - PLAN_EPS <= t <= source_end + PLAN_EPS:
            points.append(part.start + (t - part.source_start) / part.speed)
    return sorted(points)


def video_gaps(plan, warps=None):
    if "video" not in (plan or {}):
        return []
    parts = source_parts(plan, "video")
    if not warps:
        return [(part.start, part.end) for part in parts if part.source_start is None]
    from app.services.time_warp_service import TimeWarpService

    clock = TimeWarpService.build_video_parts(float(plan["duration"]), warps)
    gaps = []
    for source, start, duration, _, _ in warped_source_parts(parts, clock):
        if source is None:
            if gaps and abs(gaps[-1][1] - start) < PLAN_EPS:
                gaps[-1] = (gaps[-1][0], start + duration)
            else:
                gaps.append((start, start + duration))
    return gaps
