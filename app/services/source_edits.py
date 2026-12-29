"""Non-destructive edits on original media. All times are source-domain seconds."""
from copy import deepcopy
from uuid import uuid4

from app.services.render_plan import (
    EDIT_EPS as EPS,
    SOURCE_TRACKS,
    are_contiguous_layers as _are_contiguous,
    layer_source_end as _source_end,
    layer_source_id,
    layer_source_start as _source_start,
    layer_speed,
    render_plan,
)


def partition(layer, boundaries):
    cuts = sorted({round(t, 3) for t in boundaries if layer.start + EPS < t < layer.end - EPS})
    if not cuts:
        return [layer]
    pieces = []
    origin = _source_start(layer)
    speed = layer_speed(layer)
    for start, end in zip([layer.start, *cuts], [*cuts, layer.end]):
        part = deepcopy(layer)
        if pieces:
            part.id = uuid4().hex[:12]
        part.start, part.end = start, end
        part.source_start = round(origin + (start - layer.start) * speed, 6)
        part.metadata["source_start"] = part.source_start
        pieces.append(part)
    return pieces


def _merge_boundary_points(tracks, ids):
    """Return source-end cut points to heal for selected source clips."""
    points = set()
    id_set = set(ids)
    if len(id_set) == 1:
        for tr in tracks:
            ordered = sorted(tr.layers, key=lambda c: c.start)
            for first, second in zip(ordered, ordered[1:]):
                if first.id in id_set and _are_contiguous(first, second):
                    points.add(round(_source_end(first), 3))
                    return points
            # If the selected clip has no contiguous next piece (e.g. right after Split,
            # which selects the right-hand piece), fall back to merging with the previous piece.
            for first, second in zip(ordered, ordered[1:]):
                if second.id in id_set and _are_contiguous(first, second):
                    points.add(round(_source_end(first), 3))
                    return points
        return points
    for tr in tracks:
        ordered = sorted(tr.layers, key=lambda c: c.start)
        for first, second in zip(ordered, ordered[1:]):
            if first.id in id_set and second.id in id_set and _are_contiguous(first, second):
                points.add(round(_source_end(first), 3))
    return points


def can_merge_sources(tracks, ids, linked):
    """Return True when the selected source clip(s) can merge across contiguous cut(s)."""
    selected = [(tr, c) for tr in tracks for c in tr.layers if c.id in ids]
    if not selected:
        return False
    try:
        return bool(merge_sources(deepcopy(tracks), ids, linked))
    except ValueError:
        return False


def merge_sources(tracks, ids, linked):
    """Heal contiguous split boundaries on V1/A1 without changing media content."""
    selected = [(tr, c) for tr in tracks for c in tr.layers if c.id in ids]
    if not selected:
        return {}
    selected_tracks = {tr.name for tr, _ in selected}
    points = _merge_boundary_points(tracks, ids)
    if not points:
        return {}
    affected = {}
    for tr in tracks:
        if not linked and tr.name not in selected_tracks:
            continue
        ordered = sorted(tr.layers, key=lambda c: c.start)
        merged = []
        changed = False
        for clip in ordered:
            if (merged and _are_contiguous(merged[-1], clip)
                    and any(abs(_source_end(merged[-1]) - pt) <= EPS for pt in points)):
                if tr.locked or merged[-1].locked or clip.locked:
                    raise ValueError("Unlock the source tracks before editing.")
                combined = deepcopy(merged[-1])
                combined.end = round(merged[-1].end + (clip.end - clip.start), 3)
                merged[-1] = combined
                changed = True
            else:
                merged.append(clip)
        if changed:
            affected[tr.name] = merged
    return affected


def edit_sources(tracks, ids, linked, operation, *, cuts=(), delta=0, duration=0, ripple=False):
    """Calculate all changes before mutating either track. Reject collisions."""
    selected = [(tr, clip) for tr in tracks for clip in tr.layers if clip.id in ids]
    if not selected:
        return {}
    if operation == "move":
        if ripple and delta > 0:
            return _ripple_move_sources(tracks, selected, linked, delta)
        return _clamped_move_sources(tracks, selected, linked, delta)
    affected = {}
    for track in tracks:
        ranges = [(c.start, c.end) for tr, c in selected if linked or tr is track]
        if not ranges:
            continue
        if track.locked:
            raise ValueError("Unlock the source tracks before editing.")
        bounds = cuts if operation == "split" else [v for r in ranges for v in r]
        edited = []
        for clip in track.layers:
            if not any(a < clip.end - EPS and b > clip.start + EPS for a, b in ranges):
                edited.append(clip)
                continue
            if clip.locked:
                raise ValueError("Unlock the source tracks before editing.")
            for piece in partition(clip, bounds):
                inside = any(a - EPS <= piece.start and piece.end <= b + EPS for a, b in ranges)
                if inside and operation == "delete":
                    continue
                edited.append(piece)
        edited.sort(key=lambda c: c.start)
        if any(a.end > b.start + EPS for a, b in zip(edited, edited[1:])):
            raise ValueError("Move the clip into an empty space on both affected tracks.")
        affected[track.name] = edited
    return affected


def _clamped_move_sources(tracks, selected, linked, delta):
    """Move selected clip(s), clamping flush against neighbors or 0:00 instead of failing."""
    per_track = {}
    allowed = float(delta)
    for track in tracks:
        ranges = [(c.start, c.end) for tr, c in selected if linked or tr is track]
        if not ranges:
            continue
        if track.locked:
            raise ValueError("Unlock the source tracks before editing.")
        bounds = [v for r in ranges for v in r]
        moved, unmoved = [], []
        for clip in track.layers:
            if not any(a < clip.end - EPS and b > clip.start + EPS for a, b in ranges):
                unmoved.append(clip)
                continue
            if clip.locked:
                raise ValueError("Unlock the source tracks before editing.")
            for piece in partition(clip, bounds):
                inside = any(a - EPS <= piece.start and piece.end <= b + EPS for a, b in ranges)
                (moved if inside else unmoved).append(piece)
        for m in moved:
            if allowed > 0:
                for other in unmoved:
                    if other.start >= m.end - EPS:
                        allowed = min(allowed, round(other.start - m.end, 3))
            elif allowed < 0:
                allowed = max(allowed, round(-m.start, 3))
                for other in unmoved:
                    if other.end <= m.start + EPS:
                        allowed = max(allowed, round(other.end - m.start, 3))
        per_track[track.name] = (moved, unmoved)

    if abs(allowed) < EPS:
        return {}
    affected = {}
    for track in tracks:
        if track.name not in per_track:
            continue
        moved, unmoved = per_track[track.name]
        edited = list(unmoved)
        for piece in moved:
            shifted = deepcopy(piece)
            shifted.start = round(shifted.start + allowed, 3)
            shifted.end = round(shifted.end + allowed, 3)
            if shifted.start < 0:
                return {}
            edited.append(shifted)
        edited.sort(key=lambda c: c.start)
        if any(a.end > b.start + EPS for a, b in zip(edited, edited[1:])):
            return {}
        affected[track.name] = edited
    return affected


def _ripple_move_sources(tracks, selected, linked, delta):
    """Move selected source clip(s) right and push downstream colliding clips forward."""
    per_track = {}
    push_anchor = None
    global_push = 0.0
    for track in tracks:
        ranges = [(c.start, c.end) for tr, c in selected if linked or tr is track]
        if not ranges:
            continue
        if track.locked:
            raise ValueError("Unlock the source tracks before editing.")
        bounds = [v for r in ranges for v in r]
        moved, unmoved = [], []
        for clip in track.layers:
            if not any(a < clip.end - EPS and b > clip.start + EPS for a, b in ranges):
                unmoved.append((clip.start, clip))
                continue
            if clip.locked:
                raise ValueError("Unlock the source tracks before editing.")
            for piece in partition(clip, bounds):
                inside = any(a - EPS <= piece.start and piece.end <= b + EPS for a, b in ranges)
                if inside:
                    p = deepcopy(piece)
                    p.start, p.end = round(p.start + delta, 3), round(p.end + delta, 3)
                    if p.start < 0:
                        raise ValueError("Keep clips at or after 0:00.")
                    moved.append(p)
                else:
                    unmoved.append((piece.start, piece))
        for m in moved:
            for orig_start, other in unmoved:
                if orig_start >= min(a for a, _ in ranges) - EPS and m.start < other.end - EPS and m.end > other.start + EPS:
                    overlap = round(m.end - other.start, 3)
                    if overlap > EPS:
                        global_push = max(global_push, overlap)
                        if push_anchor is None or orig_start < push_anchor:
                            push_anchor = orig_start
        per_track[track.name] = (moved, unmoved)

    affected = {}
    for track in tracks:
        if track.name not in per_track:
            continue
        moved, unmoved = per_track[track.name]
        edited = list(moved)
        for orig_start, other in unmoved:
            if global_push > EPS and push_anchor is not None and orig_start >= push_anchor - EPS:
                if other.locked:
                    raise ValueError("Unlock the source tracks before editing.")
                shifted = deepcopy(other)
                shifted.start = round(shifted.start + global_push, 3)
                shifted.end = round(shifted.end + global_push, 3)
                edited.append(shifted)
            else:
                edited.append(other)
        edited.sort(key=lambda c: c.start)
        if any(a.end > b.start + EPS for a, b in zip(edited, edited[1:])):
            raise ValueError("Move the clip into an empty space on both affected tracks.")
        affected[track.name] = edited
    return affected


def _merge_intervals(intervals):
    cleaned = []
    for start, end in intervals:
        start, end = float(start), float(end)
        if end - start > EPS:
            cleaned.append((start, end))
    cleaned.sort(key=lambda r: (r[0], r[1]))
    merged = []
    for start, end in cleaned:
        if merged and start <= merged[-1][1] + EPS:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return [(start, end) for start, end in merged if end - start > EPS]


def _map_time_after_deletions(t, merged_intervals):
    removed = sum(
        max(0.0, min(t, d_end) - d_start)
        for d_start, d_end in merged_intervals
    )
    return t - removed


def trim_sources(tracks, layer_id, edge, new_time, linked, *, media_durations=None, min_duration=0.1):
    """Trim a source clip edge, clamping against neighbors, media bounds, and locks."""
    if edge not in ("left", "right"):
        raise ValueError("Invalid trim edge.")
    target_track = None
    target_clip = None
    for track in tracks:
        for clip in track.layers:
            if clip.id == layer_id:
                target_track, target_clip = track, clip
                break
        if target_clip is not None:
            break
    if target_clip is None:
        return {}
    if getattr(target_track, "locked", False) or getattr(target_clip, "locked", False):
        raise ValueError("Unlock the source tracks before editing.")

    participating = [(target_track, target_clip)]
    if linked:
        for track in tracks:
            if track is target_track:
                continue
            for clip in track.layers:
                if edge == "left":
                    aligned = abs(clip.start - target_clip.start) <= EPS
                else:
                    aligned = abs(clip.end - target_clip.end) <= EPS
                overlaps = (
                    clip.start < target_clip.end - EPS
                    and clip.end > target_clip.start + EPS
                )
                if aligned and overlaps:
                    if getattr(track, "locked", False) or getattr(clip, "locked", False):
                        raise ValueError("Unlock the source tracks before editing.")
                    participating.append((track, clip))

    if edge == "left":
        requested_delta = float(new_time) - target_clip.start
        min_delta = float("-inf")
        max_delta = float("inf")
        for track, clip in participating:
            others = [c for c in track.layers if c is not clip]
            prev_end = max(
                (c.end for c in others if c.end <= clip.start + EPS),
                default=0.0,
            )
            min_delta = max(min_delta, round(-clip.start, 3))
            min_delta = max(min_delta, round(prev_end - clip.start, 3))
            speed = layer_speed(clip)
            if speed > 0:
                min_delta = max(min_delta, -_source_start(clip) / speed)
            max_delta = min(max_delta, (clip.end - clip.start) - min_duration)
    else:
        requested_delta = float(new_time) - target_clip.end
        min_delta = float("-inf")
        max_delta = float("inf")
        for track, clip in participating:
            others = [c for c in track.layers if c is not clip]
            next_start = min(
                (c.start for c in others if c.start >= clip.end - EPS),
                default=None,
            )
            min_delta = max(min_delta, min_duration - (clip.end - clip.start))
            if next_start is not None:
                max_delta = min(max_delta, next_start - clip.end)
            speed = layer_speed(clip)
            if media_durations is not None:
                sid = layer_source_id(clip) or "primary"
                if sid in media_durations:
                    if speed > 0:
                        max_delta = min(
                            max_delta,
                            (float(media_durations[sid]) - _source_end(clip)) / speed,
                        )

    delta = max(min_delta, min(max_delta, requested_delta))
    if abs(delta) < EPS:
        return {}

    edited_by_id = {}
    for track, clip in participating:
        edited = deepcopy(clip)
        if edge == "left":
            old_start = clip.start
            speed = layer_speed(clip)
            new_s = round(clip.start + delta, 3)
            new_src_s = round(max(0.0, _source_start(clip) + (new_s - old_start) * speed), 6)
            edited.start = new_s
            edited.source_start = new_src_s
            edited.metadata["source_start"] = new_src_s
        else:
            edited.end = round(clip.end + delta, 3)
        edited_by_id[id(clip)] = (track, edited)

    affected = {}
    for track in tracks:
        if not any(t is track for t, _ in participating):
            continue
        new_layers = [edited_by_id[id(c)][1] if id(c) in edited_by_id else c for c in track.layers]
        new_layers.sort(key=lambda c: c.start)
        if any(a.end > b.start + EPS for a, b in zip(new_layers, new_layers[1:])):
            return {}
        affected[track.name] = new_layers
    return affected


def copy_source_clips(tracks, ids, linked):
    """Copy selected source clips into a normalized clipboard payload."""
    selected = [(tr, c) for tr in tracks for c in tr.layers if c.id in ids]
    if not selected:
        return {}
    ranges = [(c.start, c.end) for _, c in selected]
    if linked:
        bounds = [v for r in ranges for v in r]
        collected = []
        for tr in tracks:
            for clip in tr.layers:
                overlaps = any(
                    a < clip.end - EPS and b > clip.start + EPS
                    for a, b in ranges
                )
                if not overlaps:
                    continue
                for piece in partition(clip, bounds):
                    inside = any(
                        a - EPS <= piece.start and piece.end <= b + EPS
                        for a, b in ranges
                    )
                    if inside:
                        collected.append((tr, piece))
    else:
        collected = list(selected)
    base = min(c.start for _, c in collected)
    span = round(max(c.end for _, c in collected) - base, 3)
    items = [
        {
            "track_name": tr.name,
            "offset": round(c.start - base, 3),
            "layer": deepcopy(c),
        }
        for tr, c in sorted(collected, key=lambda p: (p[0].name, p[1].start))
    ]
    return {"items": items, "duration": span, "linked": bool(linked)}


def paste_source_clips(tracks, clipboard, insert_at, linked):
    """Insert copied source clips at insert_at, splitting and shifting downstream clips."""
    if not clipboard or not clipboard.get("items"):
        return {}
    items = clipboard["items"]
    insert_at = max(0.0, round(float(insert_at), 3))
    span = float(clipboard.get("duration") or 0.0)
    if span <= EPS:
        span = max(
            (float(it["offset"]) + (it["layer"].end - it["layer"].start) for it in items),
            default=0.0,
        )
    if linked:
        target_tracks = list(tracks)
    else:
        names = {it["track_name"] for it in items}
        target_tracks = [tr for tr in tracks if tr.name in names]
    if not target_tracks:
        return {}
    for track in target_tracks:
        if getattr(track, "locked", False):
            raise ValueError("Unlock the source tracks before editing.")

    per_track = {}
    for track in target_tracks:
        pieces = []
        for clip in track.layers:
            if clip.start + EPS < insert_at < clip.end - EPS:
                if getattr(clip, "locked", False):
                    raise ValueError("Unlock the source tracks before editing.")
                pieces.extend(partition(clip, [insert_at]))
            else:
                pieces.append(clip)
        per_track[track.name] = pieces

    push_amount = 0.0
    for track in target_tracks:
        for piece in per_track[track.name]:
            if piece.start >= insert_at - EPS and piece.start < insert_at + span - EPS:
                push_amount = max(
                    push_amount,
                    round(insert_at + span - piece.start, 3),
                )

    if push_amount > EPS:
        for track in target_tracks:
            shifted_layers = []
            for piece in per_track[track.name]:
                if piece.start >= insert_at - EPS:
                    if getattr(piece, "locked", False):
                        raise ValueError("Unlock the source tracks before editing.")
                    shifted = deepcopy(piece)
                    shifted.start = round(piece.start + push_amount, 3)
                    shifted.end = round(piece.end + push_amount, 3)
                    shifted_layers.append(shifted)
                else:
                    shifted_layers.append(piece)
            per_track[track.name] = shifted_layers

    by_name = {track.name: track for track in target_tracks}
    pasted = {}
    for it in items:
        track = by_name.get(it["track_name"])
        if track is None:
            continue
        orig = it["layer"]
        duration = orig.end - orig.start
        start = round(insert_at + float(it["offset"]), 3)
        end = round(start + duration, 3)
        copy = deepcopy(orig)
        copy.id = uuid4().hex[:12]
        copy.locked = False
        copy.start = start
        copy.end = end
        pasted.setdefault(track.name, []).append(copy)

    affected = {}
    for track in target_tracks:
        edited = list(per_track[track.name]) + list(pasted.get(track.name, []))
        edited.sort(key=lambda c: c.start)
        if any(a.end > b.start + EPS for a, b in zip(edited, edited[1:])):
            raise ValueError("Move the clip into an empty space on both affected tracks.")
        original_ids = {id(c) for c in track.layers}
        changed = bool(pasted.get(track.name)) or any(id(c) not in original_ids for c in edited)
        if changed:
            affected[track.name] = edited
    return affected


def duplicate_source_clips(tracks, ids, linked):
    """Copy selected source clips and paste them right after the selection."""
    clip_data = copy_source_clips(tracks, ids, linked)
    if not clip_data or not clip_data.get("items"):
        return {}
    max_end = max(c.end for tr in tracks for c in tr.layers if c.id in ids)
    return paste_source_clips(tracks, clip_data, max_end, linked)


def ripple_delete_sources(tracks, ids, linked):
    """Delete selected source ranges and ripple downstream clips left."""
    selected = [(tr, c) for tr in tracks for c in tr.layers if c.id in ids]
    if not selected:
        return {}, []
    deleted = _merge_intervals([(c.start, c.end) for _, c in selected])
    if not deleted:
        return {}, []
    selected_tracks = {tr.name for tr, _ in selected}
    boundaries = [v for r in deleted for v in r]
    affected = {}
    for track in tracks:
        if not linked and track.name not in selected_tracks:
            continue
        if getattr(track, "locked", False):
            raise ValueError("Unlock the source tracks before editing.")
        edited = []
        for clip in track.layers:
            overlaps = any(
                clip.start < d_end - EPS and clip.end > d_start + EPS
                for d_start, d_end in deleted
            )
            if not overlaps:
                shift = _map_time_after_deletions(clip.start, deleted) - clip.start
                if abs(shift) > EPS:
                    if getattr(clip, "locked", False):
                        raise ValueError("Unlock the source tracks before editing.")
                    moved = deepcopy(clip)
                    moved.start = round(max(0.0, clip.start + shift), 3)
                    moved.end = round(max(0.0, clip.end + shift), 3)
                    edited.append(moved)
                else:
                    edited.append(clip)
                continue
            for piece in partition(clip, boundaries):
                inside = any(
                    d_start - EPS <= piece.start and piece.end <= d_end + EPS
                    for d_start, d_end in deleted
                )
                if inside:
                    if getattr(piece, "locked", False):
                        raise ValueError("Unlock the source tracks before editing.")
                    continue
                shift = _map_time_after_deletions(piece.start, deleted) - piece.start
                if abs(shift) > EPS:
                    if getattr(piece, "locked", False):
                        raise ValueError("Unlock the source tracks before editing.")
                    moved = deepcopy(piece)
                    moved.start = round(max(0.0, piece.start + shift), 3)
                    moved.end = round(max(0.0, piece.end + shift), 3)
                    edited.append(moved)
                else:
                    edited.append(piece)
        edited.sort(key=lambda c: c.start)
        if any(a.end > b.start + EPS for a, b in zip(edited, edited[1:])):
            raise ValueError("Move the clip into an empty space on both affected tracks.")
        affected[track.name] = edited
    return affected, deleted


def apply_ripple_delete_to_auxiliary_tracks(tracks, deleted_intervals, *, skip_tracks=SOURCE_TRACKS):
    """Trim/shift unlocked auxiliary layers around deleted source intervals."""
    deleted = _merge_intervals(deleted_intervals)
    if not deleted:
        return {}
    affected = {}
    for track in tracks:
        if track.name in skip_tracks or getattr(track, "locked", False):
            continue
        edited = []
        changed = False
        for layer in track.layers:
            if getattr(layer, "locked", False):
                edited.append(layer)
                continue
            new_s = _map_time_after_deletions(float(layer.start), deleted)
            new_e = _map_time_after_deletions(float(layer.end), deleted)
            if new_e - new_s < EPS:
                changed = True
                continue
            if abs(new_s - layer.start) > EPS or abs(new_e - layer.end) > EPS:
                moved = deepcopy(layer)
                moved.start = round(max(0.0, new_s), 3)
                moved.end = round(new_e, 3)
                edited.append(moved)
                changed = True
            else:
                edited.append(layer)
        if changed or len(edited) != len(track.layers):
            affected[track.name] = edited
    return affected


def apply_ripple_delete_to_segments(segments, deleted_intervals):
    """Shift/trim unlocked segment dicts around deleted source intervals."""
    copied = deepcopy(list(segments))
    deleted = _merge_intervals(deleted_intervals)
    if not deleted:
        return copied
    result = []
    for seg in segments:
        copy_seg = deepcopy(seg)
        if copy_seg.get("locked"):
            result.append(copy_seg)
            continue
        new_s = _map_time_after_deletions(float(copy_seg.get("start", 0.0)), deleted)
        new_e = _map_time_after_deletions(float(copy_seg.get("end", 0.0)), deleted)
        if new_e - new_s < EPS:
            continue
        copy_seg["start"] = round(max(0.0, new_s), 3)
        copy_seg["end"] = round(new_e, 3)
        result.append(copy_seg)
    return result
