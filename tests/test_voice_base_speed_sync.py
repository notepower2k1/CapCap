import array
import math
import os
import sys
import wave
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
for extra in (str(ROOT), str(ROOT / "app"), str(ROOT / "ui")):
    if extra not in sys.path:
        sys.path.insert(0, extra)

from app.services.voice_speed_sync import (
    AUTO_MAX_MULTIPLIER,
    clamp_base_speed,
    compute_speed_multipliers,
    get_cached_voice_speed,
    measure_active_speech_duration,
    measure_voices_speed,
)


def _write_tone_wav(path: Path, *, lead_s: float, active_s: float, tail_s: float, sample_rate: int = 16000):
    samples = array.array("h")
    samples.extend([0] * int(round(lead_s * sample_rate)))
    active_frames = int(round(active_s * sample_rate))
    for i in range(active_frames):
        samples.append(int(12000 * math.sin(2.0 * math.pi * 220.0 * i / sample_rate)))
    samples.extend([0] * int(round(tail_s * sample_rate)))
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(sample_rate)
        handle.writeframes(samples.tobytes())


def test_measure_active_speech_duration_trims_silence(tmp_path):
    wav = tmp_path / "tone.wav"
    _write_tone_wav(wav, lead_s=0.4, active_s=1.2, tail_s=0.5)
    measured = measure_active_speech_duration(wav)
    assert 1.15 <= measured <= 1.25, measured


def test_compute_speed_multipliers_modes_and_cap():
    # Two voices: auto matches the faster voice and never slows it down.
    two = compute_speed_multipliers({"a": 5.0, "b": 4.2}, mode="auto")
    assert two == {"a": 1.0, "b": 1.19}

    # Three+ voices with a very fast outlier: nearest-rank P75 ignores the outlier.
    cast = {"slow": 3.5, "mid": 4.2, "normal": 4.4, "outlier": 6.5}
    auto_cast = compute_speed_multipliers(cast, mode="auto")
    assert auto_cast["normal"] == 1.0
    assert auto_cast["outlier"] == 1.0
    assert auto_cast["mid"] == 1.05
    assert auto_cast["slow"] == 1.26

    # Cap at 1.30x for extreme slow outliers.
    extreme = compute_speed_multipliers({"slow": 2.5, "fast": 5.0}, mode="fastest")
    assert extreme == {"slow": AUTO_MAX_MULTIPLIER, "fast": 1.0}

    # Median mode leaves voices at or above median untouched.
    med = compute_speed_multipliers(cast, mode="median")
    assert med["normal"] == 1.0
    assert med["outlier"] == 1.0
    assert med["slow"] > 1.0

    # Reference mode matches the chosen speaker rate.
    ref = compute_speed_multipliers({"a": 4.0, "b": 5.0}, mode="reference", reference_key="b")
    assert ref == {"a": 1.25, "b": 1.0}

    assert clamp_base_speed(0.2) == 0.5
    assert clamp_base_speed(3.5) == 2.0
    assert clamp_base_speed("bad") == 1.0


def test_measure_voices_speed_caches_and_skips_paid_api(tmp_path):
    cache_file = tmp_path / "voice_speed_cache.json"
    calls = []

    def fake_synth(*, text, wav_path, voice, speed, **kwargs):
        calls.append((voice, speed))
        active_s = 3.0 if voice == "vieneu_clone:fast" else 4.0
        _write_tone_wav(Path(wav_path), lead_s=0.2, active_s=active_s, tail_s=0.2)

    results = measure_voices_speed(
        ["vieneu_clone:fast", "vieneu_clone:slow", "elevenlabs:paid_voice"],
        target_language="vi",
        cache_path=cache_file,
        work_dir=tmp_path / "work",
        synthesize_fn=fake_synth,
    )
    assert set(results.keys()) == {"vieneu_clone:fast", "vieneu_clone:slow"}
    assert len(calls) == 2
    assert results["vieneu_clone:fast"]["units_per_sec"] > results["vieneu_clone:slow"]["units_per_sec"]

    # Second call reuses the global cache without re-running synthesis.
    calls.clear()
    cached_results = measure_voices_speed(
        ["vieneu_clone:fast", "vieneu_clone:slow"],
        target_language="vi",
        cache_path=cache_file,
        work_dir=tmp_path / "work",
        synthesize_fn=fake_synth,
    )
    assert calls == []
    assert cached_results["vieneu_clone:fast"]["units_per_sec"] == results["vieneu_clone:fast"]["units_per_sec"]
    assert get_cached_voice_speed("vieneu_clone:slow", target_language="vi", cache_path=cache_file) is not None


def test_apply_speaker_base_speed_in_main_window_and_voice_workflow(tmp_path):
    from app.workflows.voice_workflow import VoiceWorkflow
    from ui.main_window import VideoTranslatorGUI

    gui = VideoTranslatorGUI.__new__(VideoTranslatorGUI)
    gui.current_project_state = SimpleNamespace(
        settings={
            "speaker_voice_assignments": {
                "SPEAKER_00": {"name": "A", "voice": "vieneu_clone:fast", "base_speed": 1.0},
                "SPEAKER_01": {"name": "B", "voice": "vieneu_clone:slow", "base_speed": 1.18},
            }
        }
    )
    segs = gui._apply_speaker_voice_assignments([
        {"start": 0.0, "end": 2.0, "text": "Hello", "speaker": "SPEAKER_00"},
        {"start": 2.0, "end": 4.0, "text": "World", "speaker": "SPEAKER_01"},
    ])
    assert segs[0]["voice_name"] == "vieneu_clone:fast"
    assert "speaker_base_speed" not in segs[0]
    assert segs[1]["voice_name"] == "vieneu_clone:slow"
    assert segs[1]["speaker_base_speed"] == 1.18

    raw_wav = tmp_path / "raw.wav"
    _write_tone_wav(raw_wav, lead_s=0.0, active_s=2.0, tail_s=0.0)
    speed_calls = []

    class FakeRuntime:
        def trim_tts_boundary_silence(self, *, input_wav_path, output_wav_path):
            return input_wav_path

        def change_wav_speed(self, *, input_wav_path, output_wav_path, speed_ratio):
            speed_calls.append(speed_ratio)
            _write_tone_wav(Path(output_wav_path), lead_s=0.0, active_s=2.0 / speed_ratio, tail_s=0.0)
            return output_wav_path

    wf = VoiceWorkflow.__new__(VoiceWorkflow)
    wf.engine_runtime = FakeRuntime()
    wf._probe_wav_duration_seconds = lambda p: measure_active_speech_duration(p)

    wf._apply_safe_timing_polish(
        segments=[dict(segs[1])],
        wavs=[str(raw_wav)],
        tmp_dir=str(tmp_path),
        voice_speed=1.0,
        sync_mode="reading rhythm",
    )
    assert speed_calls == [1.18]


def test_character_editor_base_speed_and_sync_dialog(tmp_path, monkeypatch):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication, QDialog
    import ui.widgets.character_editor as ce

    _app = QApplication.instance() or QApplication([])

    monkeypatch.setattr(
        ce,
        "get_cached_voice_speed",
        lambda voice, target_language="vi": (
            {"units_per_sec": 5.0} if voice == "vieneu_clone:fast"
            else ({"units_per_sec": 4.0} if voice == "vieneu_clone:slow" else None)
        ),
    )

    fake_editor = QDialog()
    fake_editor.gui = SimpleNamespace(
        get_target_language_code=lambda: "vi",
        get_active_voice_name=lambda: "",
        voice_catalog_map={},
    )
    fake_editor.workspace = {
        "profiles": {
            "SPEAKER_00": {"name": "Nam"},
            "SPEAKER_01": {"name": "Nu"},
        }
    }
    fake_editor.assignments = {
        "SPEAKER_00": {"voice": "vieneu_clone:fast"},
        "SPEAKER_01": {"voice": "vieneu_clone:slow"},
    }
    fake_editor.cues = [
        {"speaker": "SPEAKER_00", "text": "Hi"},
        {"speaker": "SPEAKER_01", "text": "Hello"},
    ]
    fake_editor.model = SimpleNamespace(pending=set(), refresh_labels=lambda: None)
    refreshed = []
    fake_editor.refresh_base_speed_controls = lambda: refreshed.append(True)
    fake_editor.changed = lambda: refreshed.append("changed")

    dlg = ce.VoiceSpeedSyncDialog(fake_editor)
    assert dlg.apply_btn.isEnabled() is True
    dlg.apply_and_close()
    assert "base_speed" not in fake_editor.assignments["SPEAKER_00"]
    assert fake_editor.assignments["SPEAKER_01"]["base_speed"] == 1.25
    assert refreshed == [True, "changed"]
    dlg.close()
    fake_editor.close()
