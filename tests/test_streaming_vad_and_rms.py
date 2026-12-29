"""Offline tests for bounded-RAM streaming VAD and frame-RMS analysis."""

from __future__ import annotations

from collections import deque
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest.mock

import numpy as np
import pytest
import soundfile as sf

ROOT = Path(__file__).resolve().parents[1]
for directory in (ROOT, ROOT / "app"):
    if str(directory) not in sys.path:
        sys.path.insert(0, str(directory))


def _write_test_wav(
    path: Path,
    *,
    sr: int = 16000,
    duration: float = 4.5,
    bursts: tuple[tuple[float, float], ...] = ((1.0, 2.0), (3.0, 4.0)),
) -> np.ndarray:
    n_samples = int(round(duration * sr))
    samples = np.zeros(n_samples, dtype=np.float32)
    t_axis = np.arange(n_samples, dtype=np.float32) / float(sr)
    tone = 0.25 * np.sin(2.0 * np.pi * 440.0 * t_axis)
    for start_s, end_s in bursts:
        i0 = int(round(start_s * sr))
        i1 = int(round(end_s * sr))
        samples[i0:i1] = tone[i0:i1]
    sf.write(str(path), samples, sr)
    return samples


class _FakeVADDetector:
    """Minimal offline voice activity detector with the sherpa_onnx surface."""

    def __init__(self, *args, **kwargs):
        self.reset()

    def reset(self):
        self._pos = 0
        self._active_start = None
        self._queue = deque()

    def accept_waveform(self, samples):
        window = np.asarray(samples, dtype=np.float32)
        energy = float(np.sqrt(np.mean(window ** 2))) if window.size else 0.0
        active = energy > 0.05
        if active and self._active_start is None:
            self._active_start = self._pos
        elif not active and self._active_start is not None:
            self._queue.append(
                SimpleNamespace(
                    start=self._active_start,
                    samples=np.zeros(self._pos - self._active_start, dtype=np.float32),
                )
            )
            self._active_start = None
        self._pos += len(window)

    def flush(self):
        if self._active_start is not None:
            self._queue.append(
                SimpleNamespace(
                    start=self._active_start,
                    samples=np.zeros(self._pos - self._active_start, dtype=np.float32),
                )
            )
            self._active_start = None

    def empty(self):
        return not self._queue

    @property
    def front(self):
        return self._queue[0]

    def pop(self):
        self._queue.popleft()


@pytest.fixture
def fake_vad(monkeypatch):
    import vad_processor

    detector = _FakeVADDetector()
    monkeypatch.setattr(vad_processor, "_VAD", detector, raising=True)
    monkeypatch.setattr(vad_processor, "_VAD_CONFIG", None, raising=True)
    monkeypatch.setattr(vad_processor, "_WINDOW_SIZE", 160, raising=True)
    monkeypatch.setattr(vad_processor, "_ensure_vad", lambda: None, raising=True)
    return vad_processor, detector


def test_extract_audio_speech_intervals_streams_without_full_read(tmp_path, monkeypatch):
    from app.services.hybrid_transcript import _extract_audio_speech_intervals

    wav = tmp_path / "speech.wav"
    _write_test_wav(wav)

    read_calls = []

    def fail_read(*args, **kwargs):
        read_calls.append((args, kwargs))
        raise AssertionError("must not read full file")

    monkeypatch.setattr(sf, "read", fail_read)

    intervals = _extract_audio_speech_intervals(str(wav), frame_ms=30)

    assert read_calls == []
    assert intervals == pytest.approx([(0.99, 2.01), (3.0, 4.02)], abs=1e-6)


def test_get_speech_segments_from_file_streams_and_matches_in_memory(
    tmp_path, fake_vad, monkeypatch
):
    vad_processor, _detector = fake_vad
    wav = tmp_path / "speech.wav"
    samples = _write_test_wav(wav)

    read_calls = []

    def fail_read(*args, **kwargs):
        read_calls.append((args, kwargs))
        raise AssertionError("must not read full file")

    block_calls = []
    real_blocks = sf.blocks

    def spy_blocks(*args, **kwargs):
        block_calls.append((args, kwargs))
        yield from real_blocks(*args, **kwargs)

    monkeypatch.setattr(sf, "read", fail_read)
    monkeypatch.setattr(sf, "blocks", spy_blocks)

    via_file = vad_processor.get_speech_segments_from_file(str(wav), sr=16000)
    readonly_file = vad_processor.get_speech_segments(samples, sr=16000)

    assert read_calls == []
    assert len(block_calls) >= 1
    assert via_file == [{"start": 1.0, "end": 2.0}, {"start": 3.0, "end": 4.0}]
    assert via_file == readonly_file


def test_get_speech_segments_from_file_respects_cancel_and_rejects_bad_input(
    tmp_path, fake_vad, monkeypatch
):
    vad_processor, _detector = fake_vad
    wav = tmp_path / "speech.wav"
    _write_test_wav(wav)

    def fail_read(*args, **kwargs):
        raise AssertionError("must not read full file")

    monkeypatch.setattr(sf, "read", fail_read)

    assert vad_processor.get_speech_segments_from_file(
        str(wav), sr=16000, is_cancelled=lambda: True
    ) == []
    assert vad_processor.get_speech_segments_from_file(
        str(tmp_path / "missing.wav"), sr=16000
    ) == []

    bad_sr = tmp_path / "speech_44k.wav"
    _write_test_wav(bad_sr, sr=44100)
    assert vad_processor.get_speech_segments_from_file(str(bad_sr), sr=16000) == []


def test_speech_timing_uses_streaming_vad_when_unmocked(monkeypatch):
    from app.services.speech_timing import SpeechTiming
    import vad_processor

    assert not isinstance(vad_processor.get_speech_segments, unittest.mock.Base)

    calls = []

    def fake_from_file(audio_path, sr=16000, *, is_cancelled=None):
        calls.append((audio_path, sr, is_cancelled))
        return [{"start": 5.0, "end": 8.0}]

    def fail_read(*args, **kwargs):
        raise AssertionError("must not read full file")

    monkeypatch.setattr(vad_processor, "get_speech_segments_from_file", fake_from_file)
    monkeypatch.setattr(sf, "read", fail_read)

    cue = {"start": 2.0, "end": 9.0, "text": "Hello"}
    [aligned] = SpeechTiming("speech.wav").align([cue])

    assert len(calls) == 1
    assert calls[0][0] == "speech.wav"
    assert calls[0][1] == 16000
    assert (aligned["start"], aligned["end"]) == (4.92, 8.08)


def test_result_review_uses_streaming_vad_when_unmocked(tmp_path, monkeypatch):
    from app import vad_processor as app_vad
    from app.services.result_review import _load_or_detect_vad_segments

    assert not isinstance(app_vad.get_speech_segments, unittest.mock.Base)

    wav = tmp_path / "speech.wav"
    _write_test_wav(wav)
    expected = [{"start": 1.0, "end": 2.0}]
    calls = []

    def fake_from_file(audio_path, sr=16000, *, is_cancelled=None):
        calls.append((audio_path, sr, is_cancelled))
        return expected

    def fail_read(*args, **kwargs):
        raise AssertionError("must not read full file")

    monkeypatch.setattr(app_vad, "get_speech_segments_from_file", fake_from_file)
    monkeypatch.setattr(sf, "read", fail_read)

    segments = _load_or_detect_vad_segments(tmp_path, str(wav))

    assert segments == expected
    assert len(calls) == 1
    assert calls[0][0] == str(wav)
    assert calls[0][1] == 16000
    assert callable(calls[0][2])
