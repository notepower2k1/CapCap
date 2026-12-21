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


def edit_sources(tracks, ids, linked, operation, *, cuts=(), delta=0, duration=0):
    """Calculate all changes before mutating either track. Reject collisions."""
    selected = [(tr, clip) for tr in tracks for clip in tr.layers if clip.id in ids]
    if not selected:
        return {}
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
                if inside and operation == "move":
                    piece = deepcopy(piece)
                    piece.start, piece.end = round(piece.start + delta, 3), round(piece.end + delta, 3)
                    if piece.start < 0:
                        raise ValueError("Keep clips at or after 0:00.")
                edited.append(piece)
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
