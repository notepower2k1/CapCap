"""Canonical pure timeline plan and mapping for V1/A1 source media."""
from __future__ import annotations

from dataclasses import dataclass
import math

SOURCE_TRACKS = {"V1 Video": "video", "A1 Audio": "audio"}
EDIT_EPS = 0.0005
PLAN_EPS = 1e-7


@dataclass(frozen=True)
class SourcePart:
    start: float
    end: float
    source_start: float | None
    speed: float = 1.0


def layer_source_start(clip) -> float:
    return float(clip.metadata.get("source_start", clip.source_start))


def layer_speed(clip) -> float:
    raw = getattr(clip, "speed", 1.0)
    return 1.0 if raw is None else float(raw)


def layer_source_end(clip) -> float:
    return layer_source_start(clip) + (clip.end - clip.start) * layer_speed(clip)


def are_contiguous_layers(first, second) -> bool:
    """True when second continues first's exact source media without overlap.

    Allows closing an accidental gap between consecutive slices (e.g. after a slight
    nudge or Ripple Move), while rejecting deletions where source frames are missing
    or clips with different playback speeds.
    """
    if second.start < first.end - EDIT_EPS:
        return False
    if abs(layer_speed(first) - layer_speed(second)) > PLAN_EPS:
        return False
    return abs(layer_source_end(first) - layer_source_start(second)) <= EDIT_EPS


def render_plan(tracks, duration, *, keep_splits=False) -> dict:
    """Coalesce adjacent slices so a split by itself never triggers encoding."""
    base_duration = float(duration)
    clip_end = max(
        (float(clip.end) for tr in tracks if tr.name in SOURCE_TRACKS for clip in tr.layers),
        default=0.0,
    )
    effective_duration = max(base_duration, clip_end)
    result = {"duration": effective_duration}
    changed = effective_duration > base_duration + EDIT_EPS
    for tr in tracks:
        if tr.name not in SOURCE_TRACKS:
            continue
        rows = []
        for clip in sorted(tr.layers, key=lambda c: c.start):
            start = layer_source_start(clip)
            speed = layer_speed(clip)
            clip_start = float(clip.start)
            clip_end_t = float(clip.end)
            if (not all(math.isfinite(value) for value in (clip_start, clip_end_t, start, speed))
                    or start < 0 or speed <= 0 or clip_start < 0 or clip_end_t < clip_start):
                raise ValueError("Invalid source clip range")
            prev_speed = float(rows[-1].get("speed", 1.0)) if rows else 1.0
            if (not keep_splits and rows and abs(rows[-1]["end"] - clip_start) < EDIT_EPS
                    and abs(prev_speed - speed) < PLAN_EPS
                    and abs(rows[-1]["source_start"] + (clip_start - rows[-1]["start"]) * prev_speed - start) < EDIT_EPS):
                rows[-1]["end"] = clip.end
            else:
                row = dict(start=clip.start, end=clip.end, source_start=start)
                if abs(speed - 1.0) > PLAN_EPS:
                    row["speed"] = speed
                rows.append(row)
        result[SOURCE_TRACKS[tr.name]] = rows
        if (len(rows) != 1 or abs(rows[0]["start"]) > EDIT_EPS or rows[0]["source_start"] > EDIT_EPS
                or abs(rows[0]["end"] - base_duration) > EDIT_EPS
                or abs(float(rows[0].get("speed", 1.0)) - 1.0) > PLAN_EPS):
            changed = True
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
        if not all(math.isfinite(value) for value in (start, end, source, speed)) or source < 0 or speed <= 0:
            raise ValueError("Invalid source clip range")
        left, right = max(cursor, start), min(duration, end)
        if right <= left + PLAN_EPS:
            continue
        if left > cursor + PLAN_EPS:
            ranges.append(SourcePart(cursor, left, None))
        source += (left - start) * speed
        previous = ranges[-1] if ranges else None
        if (merge and previous and previous.source_start is not None and abs(previous.end - left) < PLAN_EPS
                and abs(previous.speed - speed) < PLAN_EPS
                and abs(previous.source_start + (previous.end - previous.start) * speed - source) < PLAN_EPS):
            ranges[-1] = SourcePart(previous.start, right, previous.source_start, speed)
        else:
            ranges.append(SourcePart(left, right, source, speed))
        cursor = right
    if cursor < duration - PLAN_EPS:
        ranges.append(SourcePart(cursor, duration, None))
    return ranges


def edited_parts(plan, track) -> list[SourcePart]:
    if track not in (plan or {}):
        return []
    parts = source_parts(plan, track)
    if (len(parts) == 1 and parts[0].source_start == 0 and abs(parts[0].start) < PLAN_EPS
            and abs(parts[0].end - float(plan["duration"])) < PLAN_EPS
            and abs(parts[0].speed - 1.0) < PLAN_EPS):
        return []
    return parts


def has_source_edits(plan, track) -> bool:
    return bool(edited_parts(plan, track))


def warped_source_parts(parts, clock_parts):
    """Yield source/timeline mappings after applying the global Fit Voice clock.

    Each result is (source, start, duration, speed, freeze). A None source
    represents a gap, including freezes whose anchor lands inside a gap.
    """
    if not parts:
        return
    for media, target, duration, speed, freeze in clock_parts:
        if freeze:
            anchor = min(media, max(0.0, parts[-1].end - PLAN_EPS))
            for clip in parts:
                if clip.start <= anchor < clip.end:
                    source = None if clip.source_start is None else clip.source_start + (anchor - clip.start) * clip.speed
                    yield source, target, duration, 1.0, True
                    break
            continue
        right = media + duration * speed
        for clip in parts:
            left, end = max(media, clip.start), min(right, clip.end)
            if end <= left + PLAN_EPS:
                continue
            source = None if clip.source_start is None else clip.source_start + (left - clip.start) * clip.speed
            yield source, target + (left - media) / speed, (end - left) / speed, clip.speed * speed, False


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
