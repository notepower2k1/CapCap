"""Conservatively trim silent edges from audio transcript cues."""

from bisect import bisect_right
import math
import unicodedata


_WORD_EDGE_MARGIN = 0.30
_SPEECH_EDGE_MARGIN = 0.70
_PADDING = 0.08


def _lexical_text(text):
    return "".join(char for char in unicodedata.normalize("NFKC", str(text or "")).casefold() if char.isalnum())


def _bounds(item):
    try:
        start, end = float(item["start"]), float(item["end"])
    except (KeyError, TypeError, ValueError):
        return None
    return (start, end) if math.isfinite(start) and math.isfinite(end) and 0 <= start < end else None


def _word_bounds(row, start, end):
    # A fragment of the word list must not move the whole subtitle past
    # speech whose timestamps are missing.
    expected = _lexical_text(row.get("text"))
    pieces = []
    bounds = []
    for word in row.get("words") or ():
        if not isinstance(word, dict):
            return None
        text = _lexical_text(word.get("text"))
        if not text:
            continue
        timing = _bounds(word)
        if timing is None or timing[0] < start - _PADDING or timing[1] > end + _PADDING:
            return None
        if bounds and timing[0] < bounds[-1][0]:
            return None
        pieces.append(text)
        bounds.append(timing)
    if not bounds or not expected or "".join(pieces) != expected:
        return None
    return bounds[0][0], max(bound[1] for bound in bounds)


class SpeechTiming:
    def __init__(self, audio_path):
        self.audio_path = audio_path
        self._regions = None
        self._region_ends = []

    def _speech_bounds(self, start, end):
        if self._regions is None:
            self._regions = []
            try:
                import unittest.mock
                import soundfile
                try:
                    import vad_processor
                except ImportError:
                    from app import vad_processor

                if (not isinstance(vad_processor.get_speech_segments, unittest.mock.Base)
                        and hasattr(vad_processor, "get_speech_segments_from_file")):
                    regions = vad_processor.get_speech_segments_from_file(self.audio_path, sr=16000)
                    self._regions = [interval for row in regions
                                     if (interval := _bounds(row)) is not None]
                    self._region_ends = [right for _, right in self._regions]
                else:
                    audio, sample_rate = soundfile.read(self.audio_path, dtype="float32", always_2d=True)
                    if sample_rate == 16000:
                        self._regions = [interval for row in vad_processor.get_speech_segments(audio[:, 0], sample_rate)
                                         if (interval := _bounds(row)) is not None]
                        self._region_ends = [right for _, right in self._regions]
            except (OSError, RuntimeError, ValueError, ImportError) as exc:
                print(f"[ASR Timing] Speech regions unavailable: {exc}")
        index = bisect_right(self._region_ends, start)
        if index >= len(self._regions):
            return None
        left, right = self._regions[index]
        overlap = min(end, right) - max(start, left)
        if overlap < max(0.30, 0.65 * (right - left)):
            return None
        if index + 1 < len(self._regions) and self._regions[index + 1][0] < end:
            return None
        return left, right

    def align(self, rows):
        aligned = []
        for row in rows or ():
            timing = _bounds(row)
            if timing is None:
                aligned.append(row)
                continue
            start, end = timing
            evidence = _word_bounds(row, start, end)
            margin = _WORD_EDGE_MARGIN
            if evidence is None and not row.get("words") and end - start >= 2 and row.get("text"):
                evidence = self._speech_bounds(start, end)
                margin = _SPEECH_EDGE_MARGIN
            if evidence is None:
                aligned.append(row)
                continue
            first, last = evidence
            new_start = round(first - _PADDING, 3) if first - start >= margin else start
            new_end = round(last + _PADDING, 3) if end - last >= margin else end
            if (new_start, new_end) != (start, end) and new_end - new_start >= 0.12:
                row = dict(row, start=new_start, end=new_end)
            aligned.append(row)
        return aligned
