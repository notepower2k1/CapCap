#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Regression tests for long-export streaming audio mixing and non-blocking UI.

All tests are offline: they use synthetic audio, the bundled FFmpeg binary and
mocks. No paid AI/TTS API calls are made.
"""

import math
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import numpy as np
import soundfile as sf

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[1]
for _path in (ROOT, ROOT / "app", ROOT / "ui"):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

from PySide6.QtWidgets import QApplication

from app.audio_mixer import build_voice_track_from_srt_segments, mix_audio_tracks
from app.workflows.voice_workflow import VoiceWorkflow
from ui.controllers.preview_controller import PreviewController, run_export_audio_mix_job
from ui.worker_adapters.processing_workers import TimelineWaveformWorker

APP = QApplication.instance() or QApplication([])
FFMPEG = ROOT / "bin" / "ffmpeg" / "ffmpeg.exe"


def _write_tone(path, *, seconds=1.0, sr=16000, freq=440.0, amp=0.3, channels=1, subtype="PCM_16"):
    t = np.linspace(0.0, seconds, int(round(seconds * sr)), endpoint=False, dtype=np.float32)
    mono = (amp * np.sin(2.0 * np.pi * freq * t)).astype(np.float32)
    data = mono if channels == 1 else np.repeat(mono[:, None], channels, axis=1)
    sf.write(str(path), data, sr, subtype=subtype)
    return str(path)


def _rms(values):
    arr = np.asarray(values, dtype=np.float64)
    return float(np.sqrt(np.mean(np.square(arr)))) if arr.size else 0.0


def _make_long_video_gui(root: Path, *, duration_ms: int = 8_118_000, position_ms: int = 123_000):
    video = root / "long_source.mp4"
    video.write_bytes(b"fake-long-video")
    original = _write_tone(root / "original.wav", seconds=1.0, freq=220.0, amp=0.25)
    voice = _write_tone(root / "voice.wav", seconds=1.0, freq=660.0, amp=0.3)

    gui = MagicMock()
    gui.workspace_root = str(root)
    gui.export_thread = None
    gui.quick_preview_thread = None
    gui.preview_thread = None
    gui.frame_preview_thread = None
    gui._export_cancel_button = None
    gui.sequence_controller = None
    gui.subtitle_presentation_controller = None
    gui.current_project_state = None
    gui.project_service = MagicMock()
    gui.project_service.project_file.return_value = str(root / "project.json")
    gui.timeline = SimpleNamespace(source_tracks_edited=False, _timeline=None, duration=duration_ms)
    gui.source_edits = None
    gui.video_time_warps = []
    gui.current_segments = []
    gui.current_translated_segments = []
    gui.processed_artifacts = {}
    gui.last_translated_srt_path = ""
    gui.live_preview_ass_path = ""
    gui.last_voice_vi_path = ""
    gui.last_mixed_vi_path = ""
    gui.last_extracted_audio = ""
    gui.translated_text.toPlainText.return_value = ""
    gui.video_path_edit.text.return_value = str(video)
    gui.final_output_folder_edit.text.return_value = str(root / "out")
    gui.get_output_mode_key.return_value = "voice"
    gui.get_output_quality_key.return_value = "source"
    gui.get_output_fps_key.return_value = "source"
    gui.get_output_ratio_key.return_value = "source"
    gui.get_output_scale_mode_key.return_value = "fit"
    gui.get_output_fill_focus.return_value = (0.5, 0.5)
    gui.get_target_language_code.return_value = "vi"
    gui.get_audio_handling_mode.return_value = "fast"
    gui.get_export_audio_quality.return_value = "economy"
    gui.get_video_filter_state.return_value = {}
    gui.has_active_video_filters.return_value = False
    gui.has_active_overlay_layers.return_value = False
    gui.get_active_segments.return_value = []
    gui.using_existing_audio_source.return_value = False
    gui.resolve_selected_audio_path.return_value = ""
    gui._resolve_preview_voice_only_audio_path.return_value = voice
    gui._resolve_preview_original_audio_path.return_value = original
    gui._music_audio_tracks.return_value = []
    gui._tts_audio_track_state.return_value = {"volume": 100.0, "muted": False}
    gui._get_audio_track_volume.return_value = 100.0
    gui._is_audio_track_muted.return_value = False
    gui.audio_a1_volume_slider.value.return_value = 100
    gui.audio_a2_volume_slider.value.return_value = 100
    gui._percent_to_db.side_effect = lambda pct: -60.0 if pct <= 0 else float(20.0 * np.log10(pct / 100.0))
    gui._audio_total_duration_ms.return_value = duration_ms
    gui._audio_ducking_enabled.return_value = False
    gui._audio_ducking_db.return_value = -10.0
    gui._audio_ducking_segments.return_value = []
    gui.media_player.position.return_value = 0
    gui.media_player.timeline_position_ms.return_value = position_ms
    gui.media_player.duration.return_value = duration_ms
    gui._subtitle_render_dimensions.return_value = (1280, 720)
    gui.get_subtitle_export_style.return_value = {"subtitle_presentation": {"mode": "single"}}
    gui.export_btn = MagicMock()
    gui.preview_5s_btn = MagicMock()
    gui.progress_bar = MagicMock()
    gui.ensure_media_backend_ready = MagicMock()
    gui.sync_live_subtitle_preview = MagicMock()

    def temp_dir(name):
        path = root / "temp" / name
        path.mkdir(parents=True, exist_ok=True)
        return str(path)

    def temp_path(folder, filename, create_parent=False):
        path = root / "temp" / folder / filename
        if create_parent:
            path.parent.mkdir(parents=True, exist_ok=True)
        return str(path)

    gui.get_project_temp_dir.side_effect = temp_dir
    gui.get_project_temp_path.side_effect = temp_path
    return gui


@unittest.skipUnless(FFMPEG.is_file(), "Bundled FFmpeg integration")
class StreamingMixTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def test_streaming_multitrack_mix_with_mp4_loop_ducking_and_progress(self):
        mp4_bg = self.root / "music_bed.mp4"
        subprocess.run(
            [
                str(FFMPEG), "-hide_banner", "-loglevel", "error", "-y",
                "-f", "lavfi", "-i", "sine=frequency=220:sample_rate=48000:duration=2",
                "-ac", "2", "-c:a", "aac", str(mp4_bg),
            ],
            check=True, capture_output=True, timeout=30,
        )
        voice_wav = self.root / "voice_16k.wav"
        sr_voice = 16000
        total_s = 3.0
        voice_pcm = np.zeros(int(total_s * sr_voice), dtype=np.float32)
        burst_start = int(1.2 * sr_voice)
        burst_end = int(2.0 * sr_voice)
        burst = np.arange(burst_end - burst_start, dtype=np.float32) / sr_voice
        voice_pcm[burst_start:burst_end] = (0.35 * np.sin(2.0 * np.pi * 880.0 * burst)).astype(np.float32)
        sf.write(str(voice_wav), voice_pcm, sr_voice, subtype="PCM_16")

        bg_track = {
            "path": str(mp4_bg), "start": 0.0, "end": total_s,
            "volume": 100.0, "loop": True, "duck": True,
        }
        voice_track = {
            "path": str(voice_wav), "start": 0.0, "end": total_s,
            "volume": 80.0, "muted": False,
        }
        duck_segments = [{"start": 1.0, "end": 2.0}]
        duck_db = -12.0
        progress = []
        output = self.root / "mixed.wav"
        with patch.dict(os.environ, {"CAPCAP_MIX_STREAM_THRESHOLD": "1000"}):
            mix_audio_tracks(
                tracks=[bg_track, voice_track],
                output_wav_path=str(output),
                total_duration_ms=int(total_s * 1000),
                sample_rate=48000,
                channels=2,
                prevent_clipping=True,
                ducking_segments=duck_segments,
                ducking_amount_db=duck_db,
                on_progress=progress.append,
            )
            bg_ref = self.root / "bg_ref.wav"
            mix_audio_tracks(
                tracks=[dict(bg_track, duck=False)],
                output_wav_path=str(bg_ref),
                total_duration_ms=int(total_s * 1000),
                sample_rate=48000,
                channels=2,
                prevent_clipping=True,
            )
            bg_ducked = self.root / "bg_ducked.wav"
            mix_audio_tracks(
                tracks=[bg_track],
                output_wav_path=str(bg_ducked),
                total_duration_ms=int(total_s * 1000),
                sample_rate=48000,
                channels=2,
                prevent_clipping=True,
                ducking_segments=duck_segments,
                ducking_amount_db=duck_db,
            )

        info = sf.info(str(output))
        self.assertEqual(info.samplerate, 48000)
        self.assertEqual(info.channels, 2)
        self.assertEqual(info.format, "WAV")
        self.assertEqual(info.frames, int(round(total_s * 48000)))
        mixed, rate = sf.read(str(output), dtype="float32")
        self.assertEqual(rate, 48000)
        self.assertEqual(mixed.shape, (int(round(total_s * 48000)), 2))
        self.assertLessEqual(float(np.max(np.abs(mixed))), 1.0 + 1e-6)
        self.assertTrue(progress)
        self.assertEqual(progress[-1], 100)
        self.assertEqual(progress, sorted(progress))

        ref, _ = sf.read(str(bg_ref), dtype="float32")
        ducked, _ = sf.read(str(bg_ducked), dtype="float32")
        # Inside the speech window the music bed is attenuated by ~12 dB.
        inside = slice(int(1.2 * 48000), int(1.8 * 48000))
        ratio = _rms(ducked[inside]) / max(1e-9, _rms(ref[inside]))
        self.assertAlmostEqual(ratio, 10.0 ** (duck_db / 20.0), delta=0.04)
        # Before speech, ducking is not applied.
        before = slice(int(0.1 * 48000), int(0.5 * 48000))
        ratio_before = _rms(ducked[before]) / max(1e-9, _rms(ref[before]))
        self.assertAlmostEqual(ratio_before, 1.0, delta=0.04)
        # Music-only regions match the ducked music track.
        contribution_before = mixed[before] - ducked[before]
        self.assertLess(_rms(contribution_before), 0.02)

    def test_streaming_mix_cancel_raises_and_cleans_temp_file(self):
        source = self.root / "source.wav"
        _write_tone(source, seconds=1.0, freq=440.0, amp=0.2)
        output = self.root / "cancel.wav"
        with patch.dict(os.environ, {"CAPCAP_MIX_STREAM_THRESHOLD": "1000"}):
            with self.assertRaises(InterruptedError):
                mix_audio_tracks(
                    tracks=[{"path": source, "start": 0.0, "end": 1.0, "volume": 100.0}],
                    output_wav_path=str(output),
                    total_duration_ms=1000,
                    sample_rate=16000,
                    channels=1,
                    is_cancelled=lambda: True,
                )
        self.assertFalse(output.exists())
        leftovers = list(self.root.glob("cancel.wav.tmp_*"))
        self.assertEqual(leftovers, [])

    def test_windowed_mix_outputs_only_requested_window(self):
        sr = 16000
        t = np.arange(sr, dtype=np.float32) / sr
        segment0 = 0.1 * np.sin(2.0 * np.pi * 200.0 * t)
        segment1 = 0.6 * np.sin(2.0 * np.pi * 440.0 * t)
        segment2 = 0.2 * np.sin(2.0 * np.pi * 880.0 * t)
        source = self.root / "three_seconds.wav"
        sf.write(str(source), np.concatenate([segment0, segment1, segment2]).astype(np.float32), sr, subtype="PCM_16")
        output = self.root / "window_1_2.wav"
        mix_audio_tracks(
            tracks=[{"path": str(source), "start": 0.0, "end": 3.0, "volume": 100.0}],
            output_wav_path=str(output),
            total_duration_ms=3000,
            sample_rate=sr,
            channels=1,
            prevent_clipping=True,
            window_start_s=1.0,
            window_duration_s=1.0,
        )
        info = sf.info(str(output))
        self.assertEqual(info.samplerate, sr)
        self.assertEqual(info.channels, 1)
        self.assertEqual(info.frames, sr)
        data, _ = sf.read(str(output), dtype="float32")
        self.assertEqual(data.shape, (sr,))
        self.assertAlmostEqual(_rms(data), _rms(segment1), delta=0.03)
        spectrum = np.abs(np.fft.rfft(data))
        freqs = np.fft.rfftfreq(len(data), 1.0 / sr)
        dominant = float(freqs[int(np.argmax(spectrum[1:])) + 1])
        self.assertAlmostEqual(dominant, 440.0, delta=10.0)
        self.assertLessEqual(float(np.max(np.abs(data))), 1.0 + 1e-6)

    def test_streaming_mix_with_freeze_and_slow_warps_matches_in_memory(self):
        sr = 16000
        seconds = 3.0
        t = np.arange(int(round(seconds * sr)), dtype=np.float64) / sr
        freq = np.where(
            t < 0.5,
            220.0,
            np.where(t < 1.0, 330.0, np.where(t < 2.0, 440.0, 550.0)),
        )
        phase = 2.0 * np.pi * np.cumsum(freq) / sr
        left = 0.4 * np.sin(phase)
        right = 0.35 * np.sin(phase * 1.07)
        source = self.root / "warped_source.wav"
        sf.write(str(source), np.column_stack([left, right]).astype(np.float32), sr, subtype="PCM_16")

        warps = [
            {
                "type": "slow", "time": 1.0, "duration": 0.5,
                "media_start": 0.5, "media_end": 1.0, "speed": 0.5,
            },
            {
                "type": "freeze", "time": 2.0, "duration": 1.0,
                "media_start": 2.0, "media_end": 2.0, "speed": 1.0,
            },
        ]
        track = {
            "path": str(source),
            "start": 0.0,
            "end": 0.0,
            "volume": 100.0,
            "time_warps": warps,
        }
        streaming_out = self.root / "warp_streaming.wav"
        in_memory_out = self.root / "warp_in_memory.wav"
        with patch.dict(os.environ, {"CAPCAP_MIX_STREAM_THRESHOLD": "1000"}):
            mix_audio_tracks(
                tracks=[track],
                output_wav_path=str(streaming_out),
                total_duration_ms=0,
                sample_rate=sr,
                channels=2,
                prevent_clipping=True,
            )
        with patch.dict(os.environ, {"CAPCAP_MIX_STREAM_THRESHOLD": "100000000"}):
            mix_audio_tracks(
                tracks=[track],
                output_wav_path=str(in_memory_out),
                total_duration_ms=0,
                sample_rate=sr,
                channels=2,
                prevent_clipping=True,
            )

        info_s = sf.info(str(streaming_out))
        info_m = sf.info(str(in_memory_out))
        self.assertEqual(info_s.samplerate, sr)
        self.assertEqual(info_s.channels, 2)
        self.assertEqual(info_m.samplerate, sr)
        self.assertEqual(info_m.channels, 2)
        self.assertLessEqual(abs(info_s.frames - info_m.frames), 4)

        data_s, _ = sf.read(str(streaming_out), dtype="float32")
        data_m, _ = sf.read(str(in_memory_out), dtype="float32")
        n = min(len(data_s), len(data_m))
        self.assertGreater(n, int(4.0 * sr))
        corr = float(np.corrcoef(data_s[:n].reshape(-1), data_m[:n].reshape(-1))[0, 1])
        self.assertGreater(corr, 0.99)
        rms_s = _rms(data_s[:n])
        rms_m = _rms(data_m[:n])
        self.assertGreater(rms_s, 0.05)
        self.assertAlmostEqual(rms_s, rms_m, delta=0.01)
        self.assertLessEqual(float(np.max(np.abs(data_s))), 1.0 + 1e-6)

        # Timeline layout: 0-0.5 normal, 0.5-1.5 slow, 1.5-2.5 normal,
        # 2.5-3.5 freeze (silence in this compositor), 3.5-4.5 normal.
        freeze_slice = slice(int(2.6 * sr), int(3.4 * sr))
        self.assertLess(_rms(data_s[freeze_slice]), 1e-3)
        self.assertLess(_rms(data_m[freeze_slice]), 1e-3)
        for data in (data_s, data_m):
            self.assertGreater(_rms(data[int(0.1 * sr):int(0.4 * sr)]), 0.05)
            self.assertGreater(_rms(data[int(0.7 * sr):int(1.3 * sr)]), 0.05)
            self.assertGreater(_rms(data[int(3.6 * sr):int(4.3 * sr)]), 0.05)

    def test_streaming_mono_to_stereo_preserves_unity_gain(self):
        sr_src = 16000
        sr_out = 48000
        amp = 0.4
        source = self.root / "mono16k.wav"
        _write_tone(source, seconds=0.5, sr=sr_src, freq=440.0, amp=amp)
        track = {"path": str(source), "start": 0.0, "end": 0.5, "volume": 100.0}
        streaming_out = self.root / "mono_streaming.wav"
        in_memory_out = self.root / "mono_in_memory.wav"
        with patch.dict(os.environ, {"CAPCAP_MIX_STREAM_THRESHOLD": "1000"}):
            mix_audio_tracks(
                tracks=[track],
                output_wav_path=str(streaming_out),
                total_duration_ms=500,
                sample_rate=sr_out,
                channels=2,
                prevent_clipping=True,
            )
        with patch.dict(os.environ, {"CAPCAP_MIX_STREAM_THRESHOLD": "100000000"}):
            mix_audio_tracks(
                tracks=[track],
                output_wav_path=str(in_memory_out),
                total_duration_ms=500,
                sample_rate=sr_out,
                channels=2,
                prevent_clipping=True,
            )

        stream_data, _ = sf.read(str(streaming_out), dtype="float32")
        mem_data, _ = sf.read(str(in_memory_out), dtype="float32")
        n = min(len(stream_data), len(mem_data))
        self.assertGreater(n, int(0.3 * sr_out))
        expected_rms = amp / math.sqrt(2.0)
        stream_rms = _rms(stream_data[:n])
        mem_rms = _rms(mem_data[:n])
        self.assertAlmostEqual(stream_rms, mem_rms, delta=0.015)
        self.assertAlmostEqual(stream_rms, expected_rms, delta=0.02)
        # Both channels must carry the mono source at exact 0 dB (1.0x),
        # not FFmpeg's -3.01 dB (0.707x) stereo downmix attenuation.
        self.assertAlmostEqual(
            _rms(stream_data[:n, 0]), _rms(stream_data[:n, 1]), delta=0.005
        )
        self.assertGreater(stream_rms / expected_rms, 0.97)

    def test_soft_limiter_matches_between_streaming_and_in_memory(self):
        sr = 16000
        seconds = 1.0
        t = np.arange(int(seconds * sr), dtype=np.float32) / sr
        signal = (0.2 * np.sin(2.0 * np.pi * 330.0 * t)).astype(np.float32)
        burst_start = int(0.45 * sr)
        burst_end = int(0.55 * sr)
        signal[burst_start:burst_end] = (
            1.5 * np.sin(2.0 * np.pi * 660.0 * t[burst_start:burst_end])
        ).astype(np.float32)
        source = self.root / "peaky.wav"
        sf.write(str(source), signal, sr, subtype="FLOAT")
        track = {"path": str(source), "start": 0.0, "end": 1.0, "volume": 100.0}
        streaming_out = self.root / "peak_streaming.wav"
        in_memory_out = self.root / "peak_in_memory.wav"
        with patch.dict(os.environ, {"CAPCAP_MIX_STREAM_THRESHOLD": "1000"}):
            mix_audio_tracks(
                tracks=[track],
                output_wav_path=str(streaming_out),
                total_duration_ms=1000,
                sample_rate=sr,
                channels=1,
                prevent_clipping=True,
            )
        with patch.dict(os.environ, {"CAPCAP_MIX_STREAM_THRESHOLD": "100000000"}):
            mix_audio_tracks(
                tracks=[track],
                output_wav_path=str(in_memory_out),
                total_duration_ms=1000,
                sample_rate=sr,
                channels=1,
                prevent_clipping=True,
            )

        stream_data, _ = sf.read(str(streaming_out), dtype="float32")
        mem_data, _ = sf.read(str(in_memory_out), dtype="float32")
        n = min(len(stream_data), len(mem_data))
        self.assertGreater(n, int(0.9 * sr))
        self.assertAlmostEqual(_rms(stream_data[:n]), _rms(mem_data[:n]), delta=0.01)
        quiet = slice(int(0.05 * sr), int(0.35 * sr))
        expected_quiet_rms = 0.2 / math.sqrt(2.0)
        # Soft limiting must only affect the loud peak, never globally
        # attenuate the rest of the file.
        self.assertAlmostEqual(_rms(stream_data[quiet]), expected_quiet_rms, delta=0.01)
        self.assertAlmostEqual(_rms(mem_data[quiet]), expected_quiet_rms, delta=0.01)
        burst = slice(int(0.46 * sr), int(0.54 * sr))
        self.assertLessEqual(float(np.max(np.abs(stream_data[burst]))), 1.0 + 1e-6)
        self.assertGreater(float(np.max(np.abs(stream_data[burst]))), 0.85)

    def test_streaming_voice_track_assembly_placements_and_overlap(self):
        sr = 16000
        clip1 = self.root / "clip1.wav"
        clip2 = self.root / "clip2.wav"
        clip3 = self.root / "clip3.wav"
        _write_tone(clip1, seconds=0.5, sr=sr, freq=440.0, amp=0.5)
        _write_tone(clip2, seconds=0.3, sr=sr, freq=660.0, amp=0.5)
        _write_tone(clip3, seconds=0.25, sr=sr, freq=880.0, amp=0.5)
        segments = [
            {"start": 0.0, "end": 0.6, "text": "one"},
            {"start": 0.48, "end": 1.0, "text": "two"},
            {"start": 1.5, "end": 2.0, "text": "three"},
        ]
        output = self.root / "voice_track.wav"
        with patch.dict(os.environ, {"CAPCAP_MIX_STREAM_THRESHOLD": "1000"}):
            build_voice_track_from_srt_segments(
                segments=segments,
                tts_wav_paths=[str(clip1), str(clip2), str(clip3)],
                output_wav_path=str(output),
                total_duration_ms=2000,
            )
        info = sf.info(str(output))
        self.assertEqual(info.samplerate, sr)
        self.assertEqual(info.channels, 1)
        self.assertEqual(info.frames, 2 * sr)
        data, _ = sf.read(str(output), dtype="float32")

        def active_rms(start_s, end_s):
            return _rms(data[int(start_s * sr):int(end_s * sr)])

        self.assertGreater(active_rms(0.05, 0.4), 0.03)
        self.assertGreater(active_rms(0.55, 0.75), 0.03)
        self.assertGreater(active_rms(1.55, 1.72), 0.03)
        self.assertLess(active_rms(0.9, 1.4), 1e-3)
        self.assertLess(active_rms(1.85, 1.98), 1e-3)
        self.assertLessEqual(float(np.max(np.abs(data))), 1.0 + 1e-4)


class NonBlockingLongExportControllerTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def test_export_cancel_dialog_never_runs_audio_mix_on_long_video(self):
        gui = _make_long_video_gui(self.root)
        controller = PreviewController(gui)
        with patch("audio_mixer.mix_audio_tracks") as mix_mock, \
                patch("ui.controllers.preview_controller.QFileDialog.getSaveFileName", return_value=("", "")) as save_dlg, \
                patch.object(controller, "_confirm_export_summary") as confirm_mock, \
                patch("ui.controllers.preview_controller.FinalExportWorker") as worker_cls:
            controller.export_final_video()
        mix_mock.assert_not_called()
        confirm_mock.assert_not_called()
        worker_cls.assert_not_called()
        save_dlg.assert_called_once()

    def test_export_confirms_with_deferred_mix_job_and_job_produces_valid_wav(self):
        gui = _make_long_video_gui(self.root)
        controller = PreviewController(gui)
        output_mp4 = self.root / "out" / "long_export.mp4"
        output_mp4.parent.mkdir(parents=True, exist_ok=True)
        with patch("audio_mixer.mix_audio_tracks") as mix_mock, \
                patch("ui.controllers.preview_controller.QFileDialog.getSaveFileName", return_value=(str(output_mp4), "")), \
                patch.object(controller, "_confirm_export_summary", return_value=("medium", False)), \
                patch("ui.controllers.preview_controller.QMessageBox.warning") as warn_mock, \
                patch("ui.controllers.preview_controller.FinalExportWorker") as worker_cls:
            controller.export_final_video()
        mix_mock.assert_not_called()
        warn_mock.assert_not_called()
        worker_cls.assert_called_once()
        kwargs = worker_cls.call_args.kwargs
        job = kwargs.get("audio_mix_job")
        self.assertIsInstance(job, dict)
        self.assertEqual(job["kind"], "mix")
        self.assertEqual(kwargs["audio_path"], "")
        self.assertIsNone(job.get("window_start_s"))
        self.assertTrue(kwargs["audio_path"] != "__deferred_mix__")

        # Execute the captured job with a short bounded duration so the test
        # does not write a 2h15m WAV; the mix job structure is preserved.
        bounded_job = dict(job)
        bounded_job["duration_ms"] = 1000
        bounded_job["tracks"] = [
            dict(track, start=0.0, end=1.0) for track in job["tracks"]
        ]
        mixed = run_export_audio_mix_job(bounded_job)
        self.assertTrue(os.path.isfile(mixed))
        info = sf.info(mixed)
        self.assertEqual(info.samplerate, 16000)
        self.assertEqual(info.channels, 1)
        self.assertEqual(info.frames, 16000)
        data, _ = sf.read(mixed, dtype="float32")
        self.assertGreater(float(np.max(np.abs(data))), 0.01)

    def test_build_export_audio_mix_job_applies_track_gain_db(self):
        gui = _make_long_video_gui(self.root, duration_ms=1000)
        gui._get_audio_track_volume.return_value = 50.0
        gui._get_audio_track_gain_db.side_effect = (
            lambda name: 6.0 if name == "A1 Audio" else (-6.0 if name == "TS1" else 0.0)
        )
        gui._tts_audio_track_state.return_value = {
            "volume": 80.0,
            "muted": False,
            "track_name": "TS1",
        }
        controller = PreviewController(gui)
        job = controller._build_export_audio_mix_job()
        self.assertEqual(job["kind"], "mix")
        original_path = gui._resolve_preview_original_audio_path.return_value
        voice_path = gui._resolve_preview_voice_only_audio_path.return_value
        a1 = next(t for t in job["tracks"] if t.get("path") == original_path)
        voice = next(t for t in job["tracks"] if t.get("path") == voice_path)
        self.assertAlmostEqual(a1["volume"], 50.0 * (10.0 ** (6.0 / 20.0)), places=3)
        self.assertAlmostEqual(voice["volume"], 80.0 * (10.0 ** (-6.0 / 20.0)), places=3)

        # Legacy "A2 Dub" track name is also honored.
        gui._tts_audio_track_state.return_value = {
            "volume": 100.0,
            "muted": False,
            "track_name": "A2 Dub",
        }
        gui._get_audio_track_gain_db.side_effect = (
            lambda name: 3.0 if name == "A2 Dub" else 0.0
        )
        job2 = controller._build_export_audio_mix_job()
        voice2 = next(t for t in job2["tracks"] if t.get("path") == voice_path)
        self.assertAlmostEqual(voice2["volume"], 100.0 * (10.0 ** (3.0 / 20.0)), places=3)

    def test_build_export_audio_mix_job_gain_db_defaults_safely(self):
        # MagicMock auto-return (non-numeric) must default to 0.0 dB.
        gui = _make_long_video_gui(self.root, duration_ms=1000)
        job = PreviewController(gui)._build_export_audio_mix_job()
        self.assertEqual(job["kind"], "mix")
        self.assertEqual(len(job["tracks"]), 2)
        for track in job["tracks"]:
            self.assertEqual(track["volume"], 100.0)

        for bad_value in ("loud", None, True, MagicMock()):
            with self.subTest(bad_value=repr(bad_value)):
                gui2 = _make_long_video_gui(self.root, duration_ms=1000)
                gui2._get_audio_track_gain_db.return_value = bad_value
                job2 = PreviewController(gui2)._build_export_audio_mix_job()
                for track in job2["tracks"]:
                    self.assertEqual(track["volume"], 100.0)

    def test_original_audio_gain_db_for_render_includes_gain_db(self):
        gui = _make_long_video_gui(self.root, duration_ms=1000)
        controller = PreviewController(gui)
        gui._get_audio_track_volume.return_value = 100.0
        gui._is_audio_track_muted.return_value = False
        gui._get_audio_track_gain_db.return_value = 6.0
        self.assertAlmostEqual(
            controller._original_audio_gain_db_for_render("subtitle"), 6.0, places=3
        )
        gui._get_audio_track_volume.return_value = 0.0
        self.assertLessEqual(
            controller._original_audio_gain_db_for_render("subtitle"), -60.0
        )
        gui._get_audio_track_volume.return_value = 100.0
        gui._get_audio_track_gain_db.return_value = MagicMock()
        self.assertAlmostEqual(
            controller._original_audio_gain_db_for_render("subtitle"), 0.0, places=3
        )

    def test_fast_preview_long_video_defers_windowed_mix_to_worker(self):
        gui = _make_long_video_gui(self.root, position_ms=123_000)
        controller = PreviewController(gui)
        with patch("audio_mixer.mix_audio_tracks") as mix_mock, \
                patch("ui.controllers.preview_controller.QFileDialog.getExistingDirectory", return_value=str(self.root / "out")), \
                patch.object(controller, "_resolve_output_canvas_dimensions", return_value=(1280, 720)), \
                patch.object(controller, "_source_video_dimensions", return_value=(1280, 720)), \
                patch("ui.controllers.preview_controller.QMessageBox.warning") as warn_mock, \
                patch("ui.controllers.preview_controller.QuickPreviewWorker") as worker_cls:
            controller.preview_five_seconds()
        mix_mock.assert_not_called()
        warn_mock.assert_not_called()
        worker_cls.assert_called_once()
        kwargs = worker_cls.call_args.kwargs
        job = kwargs.get("audio_mix_job")
        self.assertIsInstance(job, dict)
        self.assertEqual(job["kind"], "mix")
        self.assertAlmostEqual(float(job["window_start_s"]), 123.0, places=3)
        self.assertAlmostEqual(float(job["window_duration_s"]), 5.0, places=3)
        self.assertEqual(kwargs["audio_path"], "")
        self.assertNotEqual(kwargs["audio_path"], "__deferred_mix__")


class MemoryHotspotFixTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def test_voice_workflow_loudness_uses_soundfile_blocks_not_pydub(self):
        path = _write_tone(self.root / "tone.wav", seconds=1.0, sr=16000, freq=440.0, amp=0.5)
        expected_db = 20.0 * math.log10(0.5 / math.sqrt(2.0))
        workflow = VoiceWorkflow.__new__(VoiceWorkflow)
        with patch("pydub.AudioSegment.from_file", side_effect=AssertionError("pydub must not load full audio")):
            measured = workflow._measure_audio_loudness_db(path)
        self.assertAlmostEqual(measured, expected_db, delta=0.2)

        silent = self.root / "silence.wav"
        sf.write(str(silent), np.zeros(16000, dtype=np.float32), 16000, subtype="PCM_16")
        with patch("pydub.AudioSegment.from_file", side_effect=AssertionError("pydub must not load full audio")):
            silent_db = workflow._measure_audio_loudness_db(str(silent))
        self.assertEqual(silent_db, float("-inf"))

    def test_timeline_waveform_worker_skips_long_audio_before_pydub(self):
        audio = _write_tone(self.root / "long_audio.wav", seconds=2.0, sr=16000, freq=330.0, amp=0.3)
        worker = TimelineWaveformWorker("req-long", "", audio, "", duration_s=0.0)
        completed = []
        worker.completed.connect(
            lambda sig, waveform, duration, error: completed.append((sig, waveform, duration, error))
        )
        with patch.dict(os.environ, {"CAPCAP_MAX_VISUAL_DURATION": "1"}), \
                patch("app.media_decode.has_audio_stream", return_value=None), \
                patch("pydub.AudioSegment.from_file", side_effect=AssertionError("pydub must not load full audio")):
            worker.run()
        self.assertEqual(len(completed), 1)
        sig, waveform, duration, error = completed[0]
        self.assertEqual(sig, "req-long")
        self.assertEqual(waveform, [])
        self.assertAlmostEqual(duration, 2.0, delta=0.05)
        self.assertEqual(error, "")


if __name__ == "__main__":
    unittest.main()
