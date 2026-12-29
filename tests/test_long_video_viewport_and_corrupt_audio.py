#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Focused regression tests for long-video viewport visuals and corrupt-audio recovery.

All tests are offline: they use synthetic files, mocks, or the bundled FFmpeg/FFprobe
binaries and never make live network or paid API calls.
"""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import wave
from types import SimpleNamespace
from unittest.mock import ANY, MagicMock, patch

import numpy as np

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
APP_DIR = os.path.join(PROJECT_ROOT, "app")
UI_DIR = os.path.join(PROJECT_ROOT, "ui")
for _path in (PROJECT_ROOT, APP_DIR, UI_DIR):
    if _path not in sys.path:
        sys.path.insert(0, _path)

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QThread
from PySide6.QtWidgets import QApplication

from app import media_decode, video_processor
from app.media_decode import _WAVEFORM_CACHE, build_waveform
from ui.main_window import VideoTranslatorGUI
from ui.worker_adapters.processing_workers import TimelineThumbnailWorker
import ui.views.launcher as launcher

_APP = QApplication.instance() or QApplication([])

_VISUAL_ENV_KEYS = (
    "CAPCAP_TIMELINE_VISUALS_MAX_DURATION",
    "CAPCAP_VIEWPORT_ONLY_VISUALS_DURATION",
)


def _clean_visual_env() -> dict:
    return {key: value for key, value in os.environ.items() if key not in _VISUAL_ENV_KEYS}


class TestLongVideoViewportAndCorruptAudio(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.mkdtemp(prefix="test_long_video_viewport_corrupt_audio_")
        _WAVEFORM_CACHE.clear()

    def tearDown(self):
        _WAVEFORM_CACHE.clear()
        if os.path.exists(self.temp_dir):
            shutil.rmtree(self.temp_dir, ignore_errors=True)

    def _write_sine_wav(self, filename: str, *, duration_s: float = 2.0, sample_rate: int = 16000) -> str:
        path = os.path.join(self.temp_dir, filename)
        count = int(round(duration_s * sample_rate))
        t = np.arange(count, dtype=np.float64) / float(sample_rate)
        samples = np.round(0.5 * 32767.0 * np.sin(2.0 * np.pi * 440.0 * t)).astype(np.int16)
        with wave.open(path, "wb") as handle:
            handle.setnchannels(1)
            handle.setsampwidth(2)
            handle.setframerate(sample_rate)
            handle.writeframes(samples.tobytes())
        return path

    def _write_pcm16_wav(self, path: str, *, frames: int = 1600, sample_rate: int = 16000) -> None:
        t = np.arange(frames, dtype=np.float64) / float(sample_rate)
        samples = np.round(0.25 * 32767.0 * np.sin(2.0 * np.pi * 440.0 * t)).astype(np.int16)
        with wave.open(path, "wb") as handle:
            handle.setnchannels(1)
            handle.setsampwidth(2)
            handle.setframerate(sample_rate)
            handle.writeframes(samples.tobytes())

    def test_build_waveform_cancelled_aborts_and_does_not_cache(self):
        wav_path = self._write_sine_wav("sine_2s.wav", duration_s=2.0, sample_rate=16000)
        _WAVEFORM_CACHE.clear()

        cancelled_wf, cancelled_dur = build_waveform(wav_path, is_cancelled=lambda: True)
        self.assertEqual(cancelled_wf, [])
        self.assertEqual(cancelled_dur, 0.0)

        # Cancellation must not poison the cache: a fresh call computes the real waveform.
        waveform, duration_s = build_waveform(wav_path, is_cancelled=None)
        self.assertGreater(len(waveform), 0)
        self.assertAlmostEqual(duration_s, 2.0, delta=0.05)
        self.assertTrue(all(0.0 <= value <= 1.0 for value in waveform))

        # Mid-loop cancellation: first callback check passes, the next one aborts.
        _WAVEFORM_CACHE.clear()
        calls = {"count": 0}

        def cancel_after_first_check() -> bool:
            calls["count"] += 1
            return calls["count"] > 1

        mid_cancel_wf, mid_cancel_dur = build_waveform(
            wav_path, is_cancelled=cancel_after_first_check
        )
        self.assertEqual(mid_cancel_wf, [])
        self.assertGreaterEqual(calls["count"], 2)
        self.assertAlmostEqual(mid_cancel_dur, 2.0, delta=0.05)

        # The mid-loop cancellation result also must not be cached.
        waveform_after_mid_cancel, _ = build_waveform(wav_path, is_cancelled=None)
        self.assertGreater(len(waveform_after_mid_cancel), 0)

    def test_long_video_uses_viewport_only_visuals_without_overview_workers(self):
        with patch.dict(os.environ, _clean_visual_env(), clear=True):
            gui = MagicMock()
            gui.timeline = MagicMock()
            gui.timeline.duration = 16_416_000
            gui.timeline._duration = 16416.0
            gui.timeline.source_tracks_edited = False
            gui._timeline_waveform_request_signature.return_value = "wave-sig"
            gui._timeline_thumbnail_request_signature.return_value = "thumb-sig"
            gui._load_launcher_timeline_visual_cache.return_value = None
            gui._timeline_waveform_cache_key = None
            gui._timeline_video_thumb_cache_key = None
            gui._timeline_waveform_worker = None
            gui._timeline_thumbnail_worker = None
            gui._timeline_viewport_waveform_worker = None
            gui._timeline_viewport_thumbnail_worker = None
            gui._merged_timeline_thumbnails.return_value = []

            with patch("ui.main_window.TimelineWaveformWorker") as mock_wave_worker:
                VideoTranslatorGUI.refresh_timeline_waveform(gui)

            mock_wave_worker.assert_not_called()
            gui.schedule_viewport_waveform_refresh.assert_called_once_with(delay_ms=0)
            gui.timeline.set_waveform_data.assert_any_call([], 16416.0)

            with patch("ui.main_window.TimelineThumbnailWorker") as mock_thumb_worker:
                VideoTranslatorGUI.refresh_timeline_video_thumbnails(gui)

            mock_thumb_worker.assert_not_called()
            gui.schedule_viewport_thumbnail_refresh.assert_called_once_with(delay_ms=0)
            for call in gui.log.call_args_list:
                self.assertNotIn("skipped", str(call).lower())

    def test_viewport_thumbnail_worker_uses_keyframe_only_for_long_video(self):
        def build_gui(duration_s: float) -> MagicMock:
            gui = MagicMock()
            gui.timeline = MagicMock()
            gui.timeline.duration = int(round(duration_s * 1000))
            gui.timeline._duration = float(duration_s)
            gui.timeline.source_tracks_edited = False
            gui._timeline_thumbnail_request_signature.return_value = ("sig", duration_s)
            gui._compute_viewport_thumbnail_timestamps.return_value = ([0.0, 1.0], 1.0)
            gui._timeline_viewport_thumbnail_worker = None
            gui._project_loading_in_progress = False
            gui._desired_viewport_thumb_request = None
            video_path = os.path.join(self.temp_dir, "clip.mp4")
            gui._normalize_local_file_path.return_value = video_path
            gui.video_path_edit = SimpleNamespace(text=lambda: video_path)
            gui.get_workspace_temp_root.return_value = self.temp_dir
            return gui

        with patch.dict(os.environ, _clean_visual_env(), clear=True):
            for duration_s, expected_keyframe_only in ((16416.0, True), (120.0, False)):
                with self.subTest(duration_s=duration_s):
                    gui = build_gui(duration_s)
                    with patch("ui.main_window.TimelineThumbnailWorker") as mock_worker_cls:
                        VideoTranslatorGUI._refresh_viewport_video_thumbnails(gui)

                    mock_worker_cls.assert_called_once()
                    _args, kwargs = mock_worker_cls.call_args
                    self.assertIs(kwargs.get("keyframe_only"), expected_keyframe_only)
                    self.assertEqual(kwargs.get("width"), 160)
                    self.assertEqual(kwargs.get("timestamps"), [0.0, 1.0])
                    mock_worker_cls.return_value.start.assert_called_once_with(QThread.LowPriority)

            video_path = os.path.join(self.temp_dir, "worker_clip.mp4")
            with open(video_path, "wb") as handle:
                handle.write(b"fake-video-bytes")
            worker = TimelineThumbnailWorker(
                "sig-run",
                video_path,
                16416.0,
                os.path.join(self.temp_dir, "thumbs"),
                timestamps=[0.0],
                width=160,
                keyframe_only=True,
            )
            completed = []
            worker.completed.connect(lambda sig, items, err: completed.append((sig, items, err)))
            fake_frame = np.zeros((90, 160, 3), dtype=np.uint8)

            with patch(
                "app.media_decode.iter_video_thumbnails",
                return_value=iter([(0.0, fake_frame)]),
            ) as mock_iter:
                worker.run()

            mock_iter.assert_called_once()
            _args, kwargs = mock_iter.call_args
            self.assertIs(kwargs.get("keyframe_only"), True)
            self.assertEqual(kwargs.get("width"), 160)
            self.assertEqual(len(completed), 1)
            self.assertEqual(completed[0][2], "")

    def test_launcher_visual_cache_skips_full_file_waveform_for_long_video(self):
        video_path = os.path.join(self.temp_dir, "long_video.mp4")
        with open(video_path, "wb") as handle:
            handle.write(b"fake-long-video-bytes")
        temp_root = os.path.join(self.temp_dir, "launcher_temp")
        progress_cb = MagicMock()

        with patch.dict(os.environ, _clean_visual_env(), clear=True), \
             patch.object(launcher, "_get_video_duration", return_value=16416.0), \
             patch(
                 "app.media_decode.build_waveform",
                 side_effect=AssertionError("Should not run full-file build_waveform"),
             ):
            launcher._prepare_timeline_visual_cache(
                video_path,
                temp_root,
                progress_cb=progress_cb,
            )

        source_abs = os.path.abspath(video_path)
        digest = hashlib.md5(source_abs.encode("utf-8")).hexdigest()[:12]
        manifest_path = os.path.join(temp_root, "timeline_visuals", f"{digest}.json")
        self.assertTrue(os.path.exists(manifest_path))
        with open(manifest_path, "r", encoding="utf-8") as handle:
            manifest = json.load(handle)
        self.assertEqual(manifest.get("waveform"), [])
        self.assertEqual(manifest.get("thumbnails"), [])
        self.assertEqual(manifest.get("duration_s"), 16416.0)
        progress_cb.assert_any_call(ANY, 100)

    def test_trim_ffmpeg_stderr_bounds_line_count_and_chars(self):
        lines = [f"AAC corrupt packet line {index:05d}" for index in range(9999)]
        lines.append("FINAL_AAC_MARKER_LINE")
        huge = "\n".join(lines)

        result = video_processor._trim_ffmpeg_stderr(huge)
        result_lines = result.splitlines()

        self.assertLessEqual(len(result_lines), 21)
        self.assertIn("FINAL_AAC_MARKER_LINE", result)
        self.assertNotIn("AAC corrupt packet line 00000", result)
        self.assertLessEqual(len(result), 2100)

    def test_extract_audio_recovers_with_corruption_tolerant_flags(self):
        ffmpeg_path = os.path.join(self.temp_dir, "ffmpeg.exe")
        video_path = os.path.join(self.temp_dir, "corrupt_audio.mp4")
        with open(ffmpeg_path, "wb") as handle:
            handle.write(b"fake-ffmpeg")
        with open(video_path, "wb") as handle:
            handle.write(b"fake-video")

        huge_stderr = "\n".join(
            f"AAC corrupt packet line {index:05d}" for index in range(9999)
        ) + "\nFINAL_AAC_MARKER_LINE"
        required_flags = (
            "-fflags",
            "+discardcorrupt+genpts",
            "-err_detect",
            "ignore_err",
            "-max_error_rate",
            "1.0",
        )

        for retry_returncode in (0, 1):
            with self.subTest(retry_returncode=retry_returncode):
                output_path = os.path.join(self.temp_dir, f"recovered_{retry_returncode}.wav")
                calls = []

                def fake_run(command, *args, **kwargs):
                    calls.append((list(command), dict(kwargs)))
                    if len(calls) == 1:
                        raise subprocess.CalledProcessError(
                            returncode=1, cmd=command, stderr=huge_stderr
                        )
                    for token in required_flags:
                        self.assertIn(token, command)
                    self.assertEqual(command[-1], output_path)
                    self._write_pcm16_wav(output_path)
                    return subprocess.CompletedProcess(
                        command, retry_returncode, "", "retry diagnostic" if retry_returncode else ""
                    )

                output_buffer = io.StringIO()
                with patch("app.video_processor.subprocess.run", side_effect=fake_run), \
                     contextlib.redirect_stdout(output_buffer):
                    recovered = video_processor.extract_audio(
                        video_path, output_path, ffmpeg_path=ffmpeg_path
                    )

                printed = output_buffer.getvalue()
                self.assertTrue(recovered)
                self.assertEqual(len(calls), 2)
                retry_command = calls[1][0]
                for token in required_flags:
                    self.assertIn(token, retry_command)
                self.assertTrue(os.path.exists(output_path))
                with wave.open(output_path, "rb") as wav_file:
                    self.assertEqual(wav_file.getnchannels(), 1)
                    self.assertEqual(wav_file.getsampwidth(), 2)
                    self.assertEqual(wav_file.getframerate(), 16000)
                    self.assertGreater(wav_file.getnframes(), 0)

                # Printed diagnostics must be bounded rather than dumping all 10k lines.
                self.assertNotIn("AAC corrupt packet line 00000", printed)
                self.assertIn("FINAL_AAC_MARKER_LINE", printed)
                self.assertLessEqual(printed.count("AAC corrupt packet line"), 20)
                self.assertLess(len(printed), 5000)

        for variant, partial_bytes in (("broken_partial", b"RIFF\x00\x00not-a-valid-wav"), ("no_file", None)):
            with self.subTest(retry_failure_variant=variant):
                output_path = os.path.join(self.temp_dir, f"broken_{variant}.wav")
                calls = []

                def fake_run_failure(command, *args, **kwargs):
                    calls.append((list(command), dict(kwargs)))
                    if len(calls) == 1:
                        raise subprocess.CalledProcessError(
                            returncode=1, cmd=command, stderr=huge_stderr
                        )
                    if partial_bytes is not None:
                        with open(output_path, "wb") as handle:
                            handle.write(partial_bytes)
                    return subprocess.CompletedProcess(command, 0, "", "retry produced no valid audio")

                output_buffer = io.StringIO()
                with patch("app.video_processor.subprocess.run", side_effect=fake_run_failure), \
                     contextlib.redirect_stdout(output_buffer):
                    recovered = video_processor.extract_audio(
                        video_path, output_path, ffmpeg_path=ffmpeg_path
                    )

                self.assertFalse(recovered)
                self.assertFalse(os.path.exists(output_path))

    def test_validate_video_file_fast_rejects_bad_and_accepts_valid_mp4(self):
        missing_path = os.path.join(self.temp_dir, "missing.mp4")
        ok, reason = video_processor.validate_video_file_fast(missing_path)
        self.assertFalse(ok)
        self.assertIsInstance(reason, str)
        self.assertTrue(reason)

        empty_path = os.path.join(self.temp_dir, "empty.mp4")
        with open(empty_path, "wb"):
            pass
        ok, reason = video_processor.validate_video_file_fast(empty_path)
        self.assertFalse(ok)
        self.assertIsInstance(reason, str)
        self.assertTrue(reason)

        garbage_path = os.path.join(self.temp_dir, "garbage.mp4")
        with open(garbage_path, "wb") as handle:
            handle.write(b"\xde\xad\xbe\xef not a real mp4 file " * 512)
        ok, reason = video_processor.validate_video_file_fast(garbage_path)
        self.assertFalse(ok)
        self.assertIsInstance(reason, str)
        self.assertTrue(reason)

        ffmpeg = os.path.join(PROJECT_ROOT, "bin", "ffmpeg", "ffmpeg.exe")
        if not os.path.isfile(ffmpeg):
            self.skipTest("Bundled FFmpeg unavailable")
        valid_path = os.path.join(self.temp_dir, "valid_1s_160x120.mp4")
        proc = subprocess.run(
            [
                ffmpeg,
                "-hide_banner",
                "-loglevel",
                "error",
                "-y",
                "-f",
                "lavfi",
                "-i",
                "testsrc=size=160x120:rate=10:duration=1",
                "-an",
                "-c:v",
                "libx264",
                "-pix_fmt",
                "yuv420p",
                valid_path,
            ],
            capture_output=True,
            text=True,
            timeout=60,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertTrue(os.path.isfile(valid_path))
        self.assertGreater(os.path.getsize(valid_path), 0)
        ok, reason = video_processor.validate_video_file_fast(valid_path)
        self.assertEqual((ok, reason), (True, ""))


if __name__ == "__main__":
    unittest.main()
