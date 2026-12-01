"""Speaker metadata and colors shared by subtitle preview and export."""
from bisect import bisect_left, bisect_right
import colorsys


def speaker_of(row):
    return str(row.get("speaker") or (row.get("metadata") or {}).get("speaker") or "").strip()


def speaker_color_hex(speaker):
    value = str(speaker or "").strip()
    try:
        index = int(value.rsplit("_", 1)[-1])
    except (TypeError, ValueError):
        index = sum(ord(char) for char in value)
    rgb = colorsys.hsv_to_rgb(((index * 137 + 20) % 360) / 360, 155 / 255, 205 / 255)
    return "#" + "".join(f"{round(channel * 255):02x}" for channel in rgb)


def speaker_colors(rows, enabled):
    if not enabled:
        return []
    result = []
    for row in rows:
        color = speaker_color_hex(speaker_of(row)) if speaker_of(row) else ""
        result.append(("&H00" + color[5:7] + color[3:5] + color[1:3]).upper() if color else "")
    return result


def inherit_speakers(rows, original, *, overwrite=False):
    """Attach labels by source-time overlap without changing text or geometry.

    Existing labels survive independent secondary edits. Ambiguous overlaps
    and gaps stay unassigned; no nearest-neighbour or cue-index guesses.
    The overlap index also handles cues spanning multiple source segments.
    """
    if not original:
        return rows
    turns = sorted((float(row["start"]), float(row["end"]), speaker_of(row)) for row in original)
    starts, ends, maximum = [], [], float("-inf")
    for start, end, _ in turns:
        starts.append(start)
        maximum = max(maximum, end)
        ends.append(maximum)
    output = list(rows)
    for index, row in enumerate(rows):
        if speaker_of(row) and not overwrite:
            continue
        start, end = float(row["start"]), float(row["end"])
        scores = {}
        for left, right, speaker in turns[bisect_right(ends, start):bisect_left(starts, end)]:
            overlap = min(end, right) - max(start, left)
            if overlap > 0:
                scores[speaker] = scores.get(speaker, 0.) + overlap
        ranked = sorted(scores.items(), key=lambda pair: pair[1], reverse=True)
        speaker = ranked[0][0] if ranked and (len(ranked) == 1 or ranked[0][1] - ranked[1][1] > 1e-6) else ""
        if speaker != speaker_of(row):
            output[index] = dict(row, speaker=speaker)
            if isinstance(row.get("metadata"), dict):
                output[index]["metadata"] = dict(row["metadata"], speaker=speaker)
    return output
