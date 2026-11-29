import sys
from pathlib import Path

import pytest

APP = Path(__file__).resolve().parents[1] / "app"
if str(APP) not in sys.path:
    sys.path.insert(0, str(APP))

from services.speaker_diarization_service import SpeakerDiarizationService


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
