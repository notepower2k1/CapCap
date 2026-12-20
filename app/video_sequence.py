"""Project-local video sequence. Times in settings are seconds, rendering uses frames."""
from dataclasses import dataclass
from math import isfinite

KEY = "video_sequence"
EFFECTS = ("none", "fade", "fadeblack", "fadewhite", "dissolve")
OPENING = ("cover", "trailer", "intro")


def transition(value):
    value = value or {}
    effect = value.get("effect", "none")
    duration = float(value.get("duration", .5))
    if not isfinite(duration) or duration < 0 or effect not in EFFECTS:
        raise ValueError("Invalid video transition")
    return dict(effect=effect, duration=duration, crossfade=bool(value.get("crossfade", True)))


def active_parts(settings):
    """The main clip is implicit. A transition belongs to the outgoing part."""
    config = settings.get(KEY) or {}
    order = tuple(config.get("order") or OPENING)
    opening = list(dict.fromkeys(k for k in (*order, *OPENING) if k in OPENING))
    parts = []
    for name in (*opening, "main", "outro"):
        item = config.get(name) or {}
        if name == "main" or item.get("enabled"):
            parts.append(dict(item, role=name))
    return parts


def apply_to_all(settings, value):
    config = settings.setdefault(KEY, {})
    for part in active_parts(settings)[:-1]:
        config.setdefault(part["role"], {})["transition"] = transition(value)


@dataclass(frozen=True)
class Timing:
    starts: tuple[int, ...]
    overlaps: tuple[int, ...]
    total_frames: int


def plan_timing(lengths, transitions, fps):
    if (not lengths or min(lengths) < 1 or fps <= 0
            or len(transitions) != len(lengths) - 1):
        raise ValueError("Invalid sequence timing")
    overlaps = []
    for item in transitions:
        spec = transition(item)
        overlaps.append(0 if spec["effect"] == "none" else round(spec["duration"] * fps))

    # Limit both sides proportionally, retaining a clean frame even on short clips.
    for i, length in enumerate(lengths):
        left = overlaps[i - 1] if i else 0
        right = overlaps[i] if i < len(overlaps) else 0
        budget = length - 1
        if left + right > budget:
            used = round(budget * left / (left + right))
            if i:
                overlaps[i - 1] = used
            if i < len(overlaps):
                overlaps[i] = budget - used

    starts = [0]
    for length, overlap in zip(lengths, overlaps):
        starts.append(starts[-1] + length - overlap)
    return Timing(tuple(starts), tuple(overlaps), starts[-1] + lengths[-1])
