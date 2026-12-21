"""Non-destructive edits on original media. All times are source-domain seconds."""
from copy import deepcopy
from uuid import uuid4

SOURCE_TRACKS = {"V1 Video": "video", "A1 Audio": "audio"}
EPS = .0005


def partition(layer, boundaries):
    cuts = sorted({round(t, 3) for t in boundaries if layer.start + EPS < t < layer.end - EPS})
    if not cuts:
        return [layer]
    pieces = []
    origin = float(layer.metadata.get("source_start", layer.source_start))
    for start, end in zip([layer.start, *cuts], [*cuts, layer.end]):
        part = deepcopy(layer)
        if pieces:
            part.id = uuid4().hex[:12]
        part.start, part.end = start, end
        part.source_start = round(origin + start - layer.start, 6)
        part.metadata["source_start"] = part.source_start
        pieces.append(part)
    return pieces


def _source_start(clip):
    return float(clip.metadata.get("source_start", clip.source_start))


def _source_end(clip):
    return _source_start(clip) + (clip.end - clip.start)


def _are_contiguous(first, second):
    """True when second continues first's exact source media without overlap.

    Allows closing an accidental gap between consecutive slices (e.g. after a slight
    nudge or Ripple Move), while rejecting deletions where source frames are missing.
    """
    if second.start < first.end - EPS:
        return False
    return abs(_source_end(first) - _source_start(second)) <= EPS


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


def render_plan(tracks, duration, *, keep_splits=False):
    """Coalesce adjacent slices so a split by itself never triggers encoding."""
    base_duration = float(duration)
    clip_end = max((float(clip.end) for tr in tracks for clip in tr.layers), default=0.0)
    effective_duration = max(base_duration, clip_end)
    result = {"duration": effective_duration}
    changed = effective_duration > base_duration + EPS
    for tr in tracks:
        rows = []
        for clip in sorted(tr.layers, key=lambda c: c.start):
            start = float(clip.metadata.get("source_start", clip.source_start))
            if (not keep_splits and rows and abs(rows[-1]["end"] - clip.start) < EPS and
                    abs(rows[-1]["source_start"] + clip.start - rows[-1]["start"] - start) < EPS):
                rows[-1]["end"] = clip.end
            else:
                rows.append(dict(start=clip.start, end=clip.end, source_start=start))
        result[SOURCE_TRACKS[tr.name]] = rows
        if len(rows) != 1 or rows[0]["start"] > EPS or rows[0]["source_start"] > EPS or abs(rows[0]["end"] - base_duration) > EPS:
            changed = True
    return result if changed and "audio" in result and "video" in result else {}
