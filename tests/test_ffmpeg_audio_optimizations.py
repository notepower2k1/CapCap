"""Regression tests for FFmpeg audio pipeline optimizations.

These tests use real bundled FFmpeg, soundfile and numpy, with a lightweight
fake ONNX session and mocked engine boundaries. No paid API calls are made.
"""
import os
from pathlib import Path
import subprocess
import sys
import threading
import time
from unittest.mock import MagicMock, patch

import numpy as np
import soundfile as sf

ROOT = Path(__file__).resolve().parents[1]
for directory in (ROOT, ROOT / "app", ROOT / "ui"):
    sys.path.insert(0, str(directory))


def _write_sine_wav(path, samplerate, duration=2.0, amplitude=0.25, frequency=440.0):
    path = str(path)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    t = np.arange(int(round(samplerate * duration)), dtype=np.float64) / float(samplerate)
    samples = (amplitude * np.sin(2.0 * np.pi * frequency * t)).astype(np.float32)
    sf.write(path, samples, samplerate, subtype="PCM_16")
    return path


class _ZeroPredictionSession:
    """Fake ONNX session returning zeros with the same shape as its input."""

    def __init__(self):
        self.calls = 0

    def run(self, output_names, feed):
        self.calls += 1
        x = feed["input"]
        return [np.zeros_like(x, dtype=np.float32)]


def test_separate_vocals_44100_skips_ffmpeg_resample_and_reports_staged_progress(tmp_path):
    import vocal_processor

    wav_path = _write_sine_wav(tmp_path / "source_44100.wav", 44100, duration=2.0)
    out_dir = tmp_path / "out"

    fake_session = _ZeroPredictionSession()
    events = []

    real_popen = subprocess.Popen
    real_run = subprocess.run
    state = {"in_initial_run": False, "unexpected_popen": []}

    def wrapped_run(*args, **kwargs):
        state["in_initial_run"] = True
        try:
            return real_run(*args, **kwargs)
        finally:
            state["in_initial_run"] = False

    def guarded_popen(*args, **kwargs):
        if not state["in_initial_run"]:
            cmd = args[0] if args else kwargs.get("args")
            state["unexpected_popen"].append(cmd)
            raise AssertionError(
                "FFmpeg resample Popen must not be called when orig_sr == 44100"
            )
        return real_popen(*args, **kwargs)

    with patch.object(vocal_processor, "_get_session", return_value=fake_session), \
         patch.object(vocal_processor.subprocess, "run", side_effect=wrapped_run), \
         patch.object(vocal_processor.subprocess, "Popen", side_effect=guarded_popen):
        vocal_out, music_out = vocal_processor.separate_vocals(
            wav_path,
            str(out_dir),
            on_progress=lambda pct, msg: events.append((pct, msg)),
        )

    assert state["unexpected_popen"] == []
    assert fake_session.calls >= 1

    assert os.path.isfile(vocal_out)
    assert os.path.isfile(music_out)
    for output in (vocal_out, music_out):
        info = sf.info(output)
        assert info.samplerate == 44100
        assert info.channels == 1
        assert info.subtype == "PCM_16"

    assert len(events) >= 3
    assert all(pct <= 95 for pct, _ in events[:-2])
    assert events[-2] == (97, "Finalizing separated audio files...")
    assert events[-1] == (100, "Audio separation complete.")


def test_separate_vocals_16000_resamples_both_stems_in_parallel(tmp_path):
    import vocal_processor

    wav_path = _write_sine_wav(tmp_path / "source_16000.wav", 16000, duration=2.0)
    out_dir = tmp_path / "out"

    fake_session = _ZeroPredictionSession()
    events = []

    real_popen = subprocess.Popen
    real_run = subprocess.run
    lock = threading.Lock()
    state = {"in_initial_run": False, "active": 0, "max_in_flight": 0, "commands": []}

    class _ProcProxy:
        def __init__(self, proc):
            self._proc = proc
            self._released = False

        def _release(self):
            if not self._released:
                self._released = True
                with lock:
                    state["active"] -= 1

        def wait(self, *args, **kwargs):
            try:
                return self._proc.wait(*args, **kwargs)
            finally:
                self._release()

        def __getattr__(self, name):
            return getattr(self._proc, name)

    def wrapped_run(*args, **kwargs):
        state["in_initial_run"] = True
        try:
            return real_run(*args, **kwargs)
        finally:
            state["in_initial_run"] = False

    def spy_popen(*args, **kwargs):
        cmd = list(args[0] if args else kwargs.get("args"))
        if state["in_initial_run"]:
            return real_popen(*args, **kwargs)
        with lock:
            state["commands"].append(cmd)
            state["active"] += 1
            state["max_in_flight"] = max(state["max_in_flight"], state["active"])
        try:
            proc = real_popen(*args, **kwargs)
        except Exception:
            with lock:
                state["active"] -= 1
            raise
        return _ProcProxy(proc)

    with patch.object(vocal_processor, "_get_session", return_value=fake_session), \
         patch.object(vocal_processor.subprocess, "run", side_effect=wrapped_run), \
         patch.object(vocal_processor.subprocess, "Popen", side_effect=spy_popen):
        vocal_out, music_out = vocal_processor.separate_vocals(
            wav_path,
            str(out_dir),
            on_progress=lambda pct, msg: events.append((pct, msg)),
        )

    assert len(state["commands"]) == 2
    for cmd in state["commands"]:
        for required_flag in ("-nostdin", "-vn", "-sn", "-dn"):
            assert required_flag in cmd, f"Missing {required_flag} in {cmd}"
    assert state["max_in_flight"] == 2

    assert os.path.isfile(vocal_out)
    assert os.path.isfile(music_out)
    for output in (vocal_out, music_out):
        info = sf.info(output)
        assert info.samplerate == 16000
        assert info.channels == 1
        assert info.subtype == "PCM_16"

    assert events[-2][0] == 97
    assert events[-1] == (100, "Audio separation complete.")


def test_prepare_workflow_fast_wav_level_analysis_skips_ffmpeg_volumedetect(tmp_path):
    from workflows.prepare_workflow import PrepareWorkflow

    quiet_path = _write_sine_wav(
        tmp_path / "quiet.wav",
        16000,
        duration=1.0,
        amplitude=np.sqrt(2.0) * (10.0 ** (-35.0 / 20.0)),
    )
    normal_path = _write_sine_wav(
        tmp_path / "normal.wav",
        16000,
        duration=1.0,
        amplitude=np.sqrt(2.0) * (10.0 ** (-12.0 / 20.0)),
    )

    video = tmp_path / "video.mp4"
    video.touch()
    workflow = PrepareWorkflow(str(tmp_path))
    state = workflow.project_service.ensure_project(str(video))

    real_run = subprocess.run
    gain_cmds = []

    def fake_run(cmd, *args, **kwargs):
        cmd_list = list(cmd)
        if any("volumedetect" in str(part) for part in cmd_list):
            raise AssertionError("Should not call FFmpeg volumedetect for WAV")
        if any("volume=" in str(part) for part in cmd_list):
            gain_cmds.append(cmd_list)
            return real_run(cmd, *args, **kwargs)
        return real_run(cmd, *args, **kwargs)

    with patch("workflows.prepare_workflow.subprocess.run", side_effect=fake_run):
        quiet_result = workflow._prepare_asr_working_audio(quiet_path, state)
        quiet_profile = dict(state.settings.get("asr_audio_normalization") or {})
        normal_result = workflow._prepare_asr_working_audio(normal_path, state)
        normal_profile = dict(state.settings.get("asr_audio_normalization") or {})

    assert quiet_profile["applied"] is True
    assert quiet_profile["gain_db"] > 0
    assert -37.0 < quiet_profile["mean_db"] < -33.0
    assert quiet_result == quiet_profile["path"]
    assert os.path.isfile(quiet_result)
    normalized_info = sf.info(quiet_result)
    assert normalized_info.samplerate == 16000
    assert normalized_info.channels == 1
    assert normalized_info.subtype == "PCM_16"

    assert len(gain_cmds) == 1
    gain_cmd = gain_cmds[0]
    assert "-nostdin" in gain_cmd
    assert any(str(part).startswith("volume=") for part in gain_cmd)

    assert normal_profile["applied"] is False
    assert normal_profile["gain_db"] == 0.0
    assert -14.0 < normal_profile["mean_db"] < -10.0
    assert normal_result == normal_path
    assert len(gain_cmds) == 1


def test_prepare_workflow_enhance_vocals_caches_and_skips_redundant_level_check(tmp_path):
    from workflows.prepare_workflow import PrepareWorkflow

    video = tmp_path / "video.mp4"
    video.touch()
    workflow = PrepareWorkflow(str(tmp_path))

    real_run = subprocess.run
    enhancement_cmds = []

    def wrapped_run(cmd, *args, **kwargs):
        cmd_list = list(cmd)
        if any("afftdn" in str(part) or "aresample=16000,highpass" in str(part) for part in cmd_list):
            enhancement_cmds.append(cmd_list)
        return real_run(cmd, *args, **kwargs)

    def fake_extract_audio(video_path, output_path):
        _write_sine_wav(output_path, 16000, duration=2.0)
        return True

    def fake_separate_vocals(audio_path, separated_root, on_progress=None):
        os.makedirs(separated_root, exist_ok=True)
        vocal_path = _write_sine_wav(
            os.path.join(separated_root, "vocals.wav"), 44100, duration=2.0
        )
        music_path = _write_sine_wav(
            os.path.join(separated_root, "no_vocals.wav"), 44100, duration=2.0
        )
        if on_progress:
            on_progress(100, "done")
        return vocal_path, music_path

    separate_mock = MagicMock(side_effect=fake_separate_vocals)
    transcribe_mock = MagicMock(return_value=[{"start": 0.0, "end": 1.0, "text": "hello"}])
    generate_srt_mock = MagicMock()
    asr_prep_mock = MagicMock(
        side_effect=AssertionError("_prepare_asr_working_audio must be skipped for enhanced vocals")
    )

    with patch("workflows.prepare_workflow.ResourceDownloadService.validate_pipeline_runtime", return_value=[]), \
         patch("workflows.prepare_workflow.is_remote_profile", return_value=False), \
         patch("services.usage_telemetry.record_usage"), \
         patch("services.speech_timing.SpeechTiming") as speech_timing, \
         patch("workflows.prepare_workflow.subprocess.run", side_effect=wrapped_run), \
         patch.object(workflow, "_prepare_asr_working_audio", asr_prep_mock), \
         patch.object(workflow.engine_runtime, "extract_audio", side_effect=fake_extract_audio), \
         patch.object(workflow.engine_runtime, "separate_vocals", separate_mock), \
         patch.object(workflow.engine_runtime, "transcribe_audio", transcribe_mock), \
         patch.object(workflow.engine_runtime, "generate_srt", generate_srt_mock):
        speech_timing.return_value.align.side_effect = lambda rows: rows

        state_1 = workflow.run(
            str(video),
            source_language="en",
            target_language="vi",
            mode="voice",
            audio_handling_mode="clean",
            translator_ai=False,
            skip_translation=True,
        )

        assert len(enhancement_cmds) == 1
        enhanced_cmd = enhancement_cmds[0]
        assert "aresample=16000,highpass=f=80,afftdn=nf=-25,dynaudnorm=f=150:g=15:p=0.9" in enhanced_cmd
        first_signature = state_1.settings.get("vocals_enhanced_signature")
        assert first_signature
        vocal_path = state_1.artifacts.get("vocals")
        enhanced_path = os.path.join(os.path.dirname(vocal_path), "vocals_enhanced.wav")
        assert os.path.isfile(enhanced_path)
        asr_prep_mock.assert_not_called()
        assert separate_mock.call_count == 1
        assert transcribe_mock.call_count == 1

        # Second run with the same vocal_path must reuse the cached enhanced vocals.
        state_2 = workflow.run(
            str(video),
            source_language="en",
            target_language="vi",
            mode="voice",
            audio_handling_mode="clean",
            translator_ai=False,
            skip_translation=True,
        )

    assert len(enhancement_cmds) == 1
    assert state_2.settings.get("vocals_enhanced_signature") == first_signature
    assert state_2.artifacts.get("vocals") == vocal_path
    asr_prep_mock.assert_not_called()
    assert separate_mock.call_count == 1
    assert transcribe_mock.call_count == 1


def test_real_ffmpeg_enhance_chain_speedup_benchmark(tmp_path):
    import vocal_processor

    ffmpeg_bin = vocal_processor._get_ffmpeg()
    assert os.path.isfile(ffmpeg_bin), f"Bundled FFmpeg not found: {ffmpeg_bin}"

    samplerate = 44100
    duration = 60.0
    rng = np.random.default_rng(12345)
    t = np.arange(int(round(samplerate * duration)), dtype=np.float64) / float(samplerate)
    signal = (
        0.20 * np.sin(2.0 * np.pi * 440.0 * t)
        + 0.01 * rng.standard_normal(t.shape)
    ).astype(np.float32)

    source_path = str(tmp_path / "benchmark_source_60s.wav")
    sf.write(source_path, signal, samplerate, subtype="PCM_16")

    old_output = str(tmp_path / "benchmark_old.wav")
    new_output = str(tmp_path / "benchmark_new.wav")

    old_filter = "afftdn,loudnorm=I=-16:LRA=11:TP=-1.5"
    new_filter = "aresample=16000,highpass=f=80,afftdn=nf=-25,dynaudnorm=f=150:g=15:p=0.9"

    old_cmd = [
        ffmpeg_bin, "-nostdin", "-hide_banner", "-loglevel", "error", "-y",
        "-i", source_path,
        "-vn", "-sn", "-dn",
        "-af", old_filter,
        "-ar", "16000", "-ac", "1", "-c:a", "pcm_s16le",
        old_output,
    ]
    new_cmd = [
        ffmpeg_bin, "-nostdin", "-hide_banner", "-loglevel", "error", "-y",
        "-i", source_path,
        "-vn", "-sn", "-dn",
        "-af", new_filter,
        "-ar", "16000", "-ac", "1", "-c:a", "pcm_s16le",
        new_output,
    ]

    t_old_start = time.perf_counter()
    subprocess.run(old_cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    t_old = time.perf_counter() - t_old_start

    t_new_start = time.perf_counter()
    subprocess.run(new_cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    t_new = time.perf_counter() - t_new_start

    print(f"[BENCH] 60s old={t_old:.3f}s new={t_new:.3f}s speedup={t_old / t_new:.2f}x")

    assert os.path.isfile(new_output)
    new_info = sf.info(new_output)
    assert new_info.samplerate == 16000
    assert new_info.channels == 1
    assert new_info.subtype == "PCM_16"
    assert abs(new_info.duration - 60.0) < 0.5
    assert t_new < t_old
