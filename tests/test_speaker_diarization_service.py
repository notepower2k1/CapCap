import sys
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pytest
import soundfile as sf

APP = Path(__file__).resolve().parents[1] / "app"
if str(APP) not in sys.path:
    sys.path.insert(0, str(APP))

from services import speaker_diarization_service as diarization
from services.speaker_diarization_service import SpeakerDiarizationService
from services.speaker_identity import SpeakerIdentityService


def test_nemotron_rttm_preserves_overlapping_speakers():
    turns = SpeakerDiarizationService._parse_rttm(
        "SPEAKER capcap 1 2.500 0.850 <NA> <NA> speaker_2 <NA> <NA>\n"
        "SPEAKER capcap 1 2.000 1.000 <NA> <NA> speaker_1 <NA> <NA>\n"
        "SPEAKER capcap 1 3.000 0.020 <NA> <NA> speaker_2 <NA> <NA>\n"
    )

    assert turns == [
        {"start": 2.0, "end": 3.0, "speaker": "SPEAKER_00"},
        {"start": 2.5, "end": 3.35, "speaker": "SPEAKER_01"},
    ]
    assert SpeakerDiarizationService._parse_rttm("") == []


@pytest.mark.parametrize(("mode", "expected"), [("cuda", ["cuda", "cpu"]), ("cpu", ["cpu"])])
def test_nemotron_uses_cpu_if_requested_or_cuda_fails(monkeypatch, tmp_path, mode, expected):
    audio = tmp_path / "audio.wav"
    audio.touch()
    service = SpeakerDiarizationService()
    calls = []
    cpu_turns = [{"start": 1.0, "end": 2.0, "speaker": "SPEAKER_00"}]

    def run(path, device, cuda_directory=None):
        calls.append(device)
        if device == "cuda":
            assert cuda_directory == tmp_path
            raise RuntimeError("CUDA driver is unavailable")
        return cpu_turns

    monkeypatch.setenv("CAPCAP_DEVICE", mode)
    monkeypatch.setattr(service, "has_model", lambda: True)
    monkeypatch.setattr(service, "_cuda_directory", lambda: tmp_path)
    monkeypatch.setattr(service, "_run", run)

    assert service.diarize(str(audio)) == cpu_turns
    assert calls == expected


def test_multi_speaker_clusters_six_speakers_across_chunks_and_assigns_short_turns(monkeypatch, tmp_path):
    samplerate = 8000
    duration = 40.0
    audio_data = np.zeros(int(duration * samplerate), dtype=np.float32)
    segments = [
        (0.2, 1.4, 200.0),   # Speaker A
        (1.5, 2.6, 400.0),   # Speaker B
        (2.7, 3.8, 600.0),   # Speaker C
        (4.2, 5.4, 800.0),   # Speaker D
        (5.5, 6.8, 200.0),   # Speaker A again in another chunk
        (6.9, 7.2, 200.0),   # Speaker A, short turn
        (8.2, 9.4, 1000.0),  # Speaker E
        (9.5, 10.7, 1200.0), # Speaker F
    ]
    for start, end, frequency in segments:
        i0, i1 = int(start * samplerate), int(end * samplerate)
        t = np.arange(i1 - i0) / samplerate
        audio_data[i0:i1] = 0.3 * np.sin(2 * np.pi * frequency * t)
    audio = tmp_path / "long.wav"
    sf.write(audio, audio_data, samplerate, subtype="PCM_16")

    chunk_turns = {
        0: [
            {"start": 0.2, "end": 1.4, "speaker": "SPEAKER_00"},
            {"start": 1.5, "end": 2.6, "speaker": "SPEAKER_01"},
            {"start": 2.7, "end": 3.8, "speaker": "SPEAKER_02"},
        ],
        1: [
            {"start": 0.2, "end": 1.4, "speaker": "SPEAKER_00"},
            {"start": 1.5, "end": 2.8, "speaker": "SPEAKER_01"},
            {"start": 2.9, "end": 3.2, "speaker": "SPEAKER_01"},
        ],
        2: [
            {"start": 0.2, "end": 1.4, "speaker": "SPEAKER_00"},
            {"start": 1.5, "end": 2.7, "speaker": "SPEAKER_01"},
        ],
    }
    chunk_calls = []

    def fake_run_nemotron(path):
        index = len(chunk_calls)
        chunk_calls.append(Path(path).name)
        return chunk_turns.get(index, [])

    class FakeStream:
        def __init__(self):
            self.waveform = None

        def accept_waveform(self, rate, waveform):
            self.waveform = np.asarray(waveform, dtype=np.float32)

        def input_finished(self):
            pass

    class FakeExtractor:
        def __init__(self, config):
            pass

        def create_stream(self):
            return FakeStream()

        def is_ready(self, stream):
            return True

        def compute(self, stream):
            waveform = stream.waveform
            spectrum = np.abs(np.fft.rfft(waveform))
            frequencies = np.fft.rfftfreq(len(waveform), d=1.0 / samplerate)
            frequency = frequencies[int(np.argmax(spectrum))]
            axis = min(5, max(0, int(round(frequency / 200.0)) - 1))
            vector = [0.0] * 512
            vector[axis] = 1.0
            return vector

    service = SpeakerDiarizationService()
    monkeypatch.setattr(diarization, "MULTI_SPEAKER_CHUNK_SECONDS", 4.0)
    monkeypatch.setattr(service, "has_model", lambda: True)
    monkeypatch.setattr(service, "_run_nemotron", fake_run_nemotron)
    monkeypatch.setattr(
        SpeakerIdentityService,
        "ensure_model",
        lambda self, project_root="", **kwargs: tmp_path / "model.onnx",
    )
    with patch("sherpa_onnx.SpeakerEmbeddingExtractor", FakeExtractor):
        turns = service.diarize(str(audio), multi_speaker=True)

    assert len(chunk_calls) > 1
    speakers = {turn["speaker"] for turn in turns}
    assert speakers == {f"SPEAKER_{index:02d}" for index in range(6)}

    first_start = {}
    for turn in turns:
        first_start.setdefault(turn["speaker"], turn["start"])
    assert sorted(first_start, key=first_start.get) == [f"SPEAKER_{index:02d}" for index in range(6)]

    def speaker_at(start, end):
        matches = [turn["speaker"] for turn in turns
                   if abs(turn["start"] - start) < 1e-3 and abs(turn["end"] - end) < 1e-3]
        assert len(matches) == 1
        return matches[0]

    assert speaker_at(0.2, 1.4) == speaker_at(5.5, 6.8) == "SPEAKER_00"
    assert speaker_at(6.9, 7.2) == "SPEAKER_00"
    assert service.cache_key(multi_speaker=True) != service.cache_key(multi_speaker=False)


def test_multi_speaker_cancel_raises_interrupted(monkeypatch, tmp_path):
    audio = tmp_path / "audio.wav"
    sf.write(audio, np.zeros(8000, dtype=np.float32), 8000)
    service = SpeakerDiarizationService()
    called = []
    monkeypatch.setattr(service, "has_model", lambda: True)
    monkeypatch.setattr(service, "_run_nemotron", lambda path: called.append(path) or [])

    with pytest.raises(InterruptedError):
        service.diarize(str(audio), multi_speaker=True, is_canceled=lambda: True)
    assert not called


def _harmonic_wave(frequency, duration, samplerate):
    t = np.arange(int(duration * samplerate), dtype=np.float32) / samplerate
    wave = sum(np.sin(2 * np.pi * frequency * harmonic * t) / harmonic for harmonic in (1, 2, 3))
    peak = float(np.max(np.abs(wave)))
    if peak <= 0:
        return np.zeros_like(t, dtype=np.float32)
    return (0.5 * wave / peak).astype(np.float32)


def test_estimate_voiced_f0_distinguishes_male_and_female_pitch():
    samplerate = 16000
    male_f0 = SpeakerDiarizationService._estimate_voiced_f0(
        _harmonic_wave(115.0, 1.5, samplerate), samplerate
    )
    female_f0 = SpeakerDiarizationService._estimate_voiced_f0(
        _harmonic_wave(220.0, 1.5, samplerate), samplerate
    )
    assert male_f0 is not None and 105.0 < male_f0 < 125.0
    assert male_f0 < 165.0
    assert female_f0 is not None and 210.0 < female_f0 < 230.0
    assert female_f0 > 165.0
    rng = np.random.default_rng(0)
    noise = rng.normal(0.0, 0.001, samplerate).astype(np.float32)
    assert SpeakerDiarizationService._estimate_voiced_f0(noise, samplerate) is None
    louder_noise = rng.normal(0.0, 0.05, samplerate).astype(np.float32)
    assert SpeakerDiarizationService._estimate_voiced_f0(louder_noise, samplerate) is None


def test_gender_2_mode_groups_six_speakers_into_male_and_female_voices(monkeypatch, tmp_path):
    samplerate = 16000
    duration = 12.0
    audio_data = np.zeros(int(duration * samplerate), dtype=np.float32)
    speaker_specs = [
        (0.2, 1.7, 100.0, "male"),
        (2.0, 3.5, 115.0, "male"),
        (3.8, 5.3, 130.0, "male"),
        (5.6, 7.1, 145.0, "male"),
        (7.4, 8.9, 205.0, "female"),
        (9.2, 10.7, 230.0, "female"),
    ]
    frequencies = [spec[2] for spec in speaker_specs]
    for start, end, frequency, _gender in speaker_specs:
        i0, i1 = int(start * samplerate), int(end * samplerate)
        audio_data[i0:i1] = _harmonic_wave(frequency, (i1 - i0) / samplerate, samplerate)
    audio = tmp_path / "voices.wav"
    sf.write(audio, audio_data, samplerate, subtype="PCM_16")

    raw_turns = [
        {"start": start, "end": end, "speaker": f"SPEAKER_{index:02d}"}
        for index, (start, end, _frequency, _gender) in enumerate(speaker_specs)
    ]

    class FakeStream:
        def __init__(self):
            self.waveform = None

        def accept_waveform(self, rate, waveform):
            self.waveform = np.asarray(waveform, dtype=np.float32)

        def input_finished(self):
            pass

    class FakeExtractor:
        def __init__(self, config):
            pass

        def create_stream(self):
            return FakeStream()

        def is_ready(self, stream):
            return True

        def compute(self, stream):
            waveform = stream.waveform
            spectrum = np.abs(np.fft.rfft(waveform))
            freqs = np.fft.rfftfreq(len(waveform), d=1.0 / samplerate)
            peak = float(freqs[int(np.argmax(spectrum))])
            axis = min(range(len(frequencies)), key=lambda i: abs(frequencies[i] - peak))
            vector = [0.0] * 512
            vector[axis] = 1.0
            return vector

    service = SpeakerDiarizationService()
    monkeypatch.setattr(service, "has_model", lambda: True)
    monkeypatch.setattr(service, "_run_nemotron", lambda path: raw_turns)
    monkeypatch.setattr(
        SpeakerIdentityService,
        "ensure_model",
        lambda self, project_root="", **kwargs: tmp_path / "model.onnx",
    )
    with patch("sherpa_onnx.SpeakerEmbeddingExtractor", FakeExtractor):
        result = service.diarize(str(audio), mode="gender_2")

    assert len(result) == len(speaker_specs)
    for turn, (start, end, _frequency, expected_gender) in zip(result, speaker_specs):
        assert abs(turn["start"] - start) < 1e-3
        assert abs(turn["end"] - end) < 1e-3
        assert turn["gender"] == expected_gender
        assert turn["speaker"] == ("SPEAKER_00" if expected_gender == "male" else "SPEAKER_01")
    assert {turn["speaker"] for turn in result} == {"SPEAKER_00", "SPEAKER_01"}
    assert service.cache_key(mode="gender_2") != service.cache_key(mode="standard")
    assert service.cache_key(mode="gender_2") != service.cache_key(mode="multi")
