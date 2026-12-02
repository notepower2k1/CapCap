"""Read-only voice timing shared by timeline painting and result assessment."""
import math


def _number(value, default=0.):
    try:
        value = float(value)
        return value if math.isfinite(value) else default
    except (TypeError, ValueError):
        return default


def voice_timing_status(*, end, audio_end=None, extended_duration=0., sync_mode="Smart"):
    end = _number(end)
    audio_end = _number(audio_end)
    extended = _number(extended_duration)
    priority = str(sync_mode or "").strip().lower() in {"timeline", "timeline priority"}
    excess = round(audio_end - end, 2)
    overflow = excess if not priority and extended <= .001 and excess > .05 else 0.
    return dict(end=end, audio_end=audio_end, extended_duration=extended,
                playback_end=min(audio_end, end) if priority or extended > .001 else audio_end,
                overflow=overflow, can_fit=overflow > .05)


def layer_voice_timing_status(layer, sync_mode="Smart"):
    metadata = getattr(layer, "metadata", None) or {}
    segment = metadata.get("_seg_dict", {}) or {}
    audio_end = metadata.get("_audio_end")
    if audio_end is None:
        audio_end = segment.get("_audio_end", getattr(layer, "_audio_end", None))
    extended = _number(metadata.get("extended_duration"))
    if extended <= 0.:
        extended = _number(segment.get("extended_duration"))
    if extended <= 0.:
        extended = _number(getattr(layer, "extended_duration", 0.))
    return voice_timing_status(end=layer.end, audio_end=audio_end,
                               extended_duration=extended, sync_mode=sync_mode)
