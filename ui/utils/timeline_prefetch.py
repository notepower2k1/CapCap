"""Reuse waveform windows across small timeline movements at the same zoom."""


def covering_waveform(cache, source, window):
    start, end, buckets = window
    density = buckets / max(.001, end-start)
    for key, samples in reversed(list(cache.items())):
        sig, left, right, count = key
        if (sig == source and left <= start and right >= end and samples
                and count / max(.001, right-left) >= density * .99):
            return key, samples
    return None
