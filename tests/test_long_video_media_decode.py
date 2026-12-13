#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""tests/test_long_video_media_decode.py

Unit tests for keyframe-only fast thumbnail decoding and sampled-seek long-video waveform extraction.
"""

from __future__ import annotations

from fractions import Fraction
import os
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

import av
import numpy as np
import soundfile as sf

# Ensure project root and app are in sys.path
PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
APP_DIR = os.path.join(PROJECT_ROOT, "app")
for p in (PROJECT_ROOT, APP_DIR):
    if p not in sys.path:
        sys.path.insert(0, p)

from app.media_decode import _WAVEFORM_CACHE, build_waveform, build_waveform_window, iter_video_thumbnails


class TestLongVideoMediaDecode(unittest.TestCase):
    """Test keyframe-only thumbnail decoding and sampled-seek long-video waveform extraction."""

    def setUp(self):
        self.temp_dir = tempfile.mkdtemp(prefix="test_long_video_media_decode_")
        _WAVEFORM_CACHE.clear()
        self.video_path = self._create_synthetic_av_mp4("long_synth.mp4")

    def tearDown(self):
        _WAVEFORM_CACHE.clear()
        if os.path.exists(self.temp_dir):
            shutil.rmtree(self.temp_dir, ignore_errors=True)

    def _create_synthetic_av_mp4(self, filename: str) -> str:
        """Create a ~4.0s MP4 with short-GOP H.264 video and loud-then-quiet AAC audio."""
        video_path = os.path.join(self.temp_dir, filename)
        container = av.open(video_path, mode="w", format="mp4")

        vstream = container.add_stream("h264", rate=25)
        vstream.width = 320
        vstream.height = 240
        vstream.pix_fmt = "yuv420p"
        vstream.codec_context.gop_size = 15
        vstream.options = {"g": "15", "keyint_min": "15", "sc_threshold": "0"}

        astream = container.add_stream("aac", rate=48000, layout="mono")
        astream.time_base = Fraction(1, 48000)

        # 100 video frames at 25 fps = 4.0s
        for i in range(100):
            arr = np.zeros((240, 320, 3), dtype=np.uint8)
            arr[:, :, 0] = (i * 2) % 256
            arr[:, :, 1] = (255 - i * 2) % 256
            arr[:, :, 2] = 128
            frame = av.VideoFrame.from_ndarray(arr, format="rgb24")
            frame.pts = i
            for pkt in vstream.encode(frame):
                container.mux(pkt)

        # 188 AAC frames * 1024 samples / 48000 Hz = ~4.01s
        t = np.linspace(0, 1024 / 48000.0, 1024, endpoint=False, dtype=np.float32)
        loud_chunk = (0.8 * np.sin(2 * np.pi * 440.0 * t)).astype(np.float32)
        quiet_chunk = (0.02 * np.sin(2 * np.pi * 440.0 * t)).astype(np.float32)

        pts = 0
        for idx in range(188):
            samples = loud_chunk if idx < 94 else quiet_chunk
            aframe = av.AudioFrame.from_ndarray(samples.reshape(1, -1), format="fltp", layout="mono")
            aframe.rate = 48000
            aframe.pts = pts
            pts += 1024
            for pkt in astream.encode(aframe):
                container.mux(pkt)

        for pkt in vstream.encode(None):
            container.mux(pkt)
        for pkt in astream.encode(None):
            container.mux(pkt)

        container.close()
        return video_path

    def test_iter_video_thumbnails_keyframe_only(self):
        """Keyframe-only decoding returns width-160 frames with monotonic, deduplicated PTS and respects max_bytes."""
        with patch("subprocess.Popen", side_effect=AssertionError("CLI invoked")), \
             patch("subprocess.run", side_effect=AssertionError("CLI invoked")):
            thumbs = list(
                iter_video_thumbnails(
                    self.video_path,
                    [0.0, 0.5, 1.5, 2.5, 3.5],
                    width=160,
                    keyframe_only=True,
                )
            )

        self.assertGreater(len(thumbs), 0)

        pts_list = []
        for pts, rgb in thumbs:
            self.assertEqual(rgb.shape[1], 160)
            self.assertEqual(rgb.shape[2], 3)
            self.assertEqual(rgb.dtype, np.uint8)
            pts_list.append(pts)

        for i in range(1, len(pts_list)):
            self.assertGreater(pts_list[i], pts_list[i - 1])
            self.assertGreaterEqual(abs(pts_list[i] - pts_list[i - 1]), 1e-3)

        # Verify max_bytes bounds yielded frames
        one_frame_bytes = int(thumbs[0][1].nbytes)
        limited = list(
            iter_video_thumbnails(
                self.video_path,
                [0.0, 1.5, 2.5, 3.5],
                width=160,
                max_bytes=one_frame_bytes + 16,
                keyframe_only=True,
            )
        )
        self.assertEqual(len(limited), 1)

        too_small = list(
            iter_video_thumbnails(
                self.video_path,
                [0.0, 1.5, 2.5, 3.5],
                width=160,
                max_bytes=16,
                keyframe_only=True,
            )
        )
        self.assertEqual(len(too_small), 0)

    def test_build_waveform_sampled_seek_long_video(self):
        """Sampled-seek mode triggers above long_duration_threshold_s and captures loud-then-quiet energy."""
        with patch("subprocess.Popen", side_effect=AssertionError("CLI invoked")), \
             patch("subprocess.run", side_effect=AssertionError("CLI invoked")):
            wf, dur = build_waveform(
                self.video_path,
                bucket_count=60,
                long_duration_threshold_s=1.0,
            )

        self.assertAlmostEqual(dur, 4.0, delta=0.25)
        self.assertEqual(len(wf), 60)
        self.assertTrue(all(0.03 <= x <= 1.0 for x in wf))

        first_half_avg = sum(wf[:30]) / 30.0
        second_half_avg = sum(wf[30:]) / 30.0
        self.assertGreater(first_half_avg, second_half_avg * 3.0)

    def test_build_waveform_default_linear_scan(self):
        """Default build_waveform uses optimized linear scan and preserves loud-then-quiet profile."""
        with patch("subprocess.Popen", side_effect=AssertionError("CLI invoked")), \
             patch("subprocess.run", side_effect=AssertionError("CLI invoked")):
            wf, dur = build_waveform(self.video_path, bucket_count=60)

        self.assertAlmostEqual(dur, 4.0, delta=0.25)
        self.assertGreater(len(wf), 0)
        self.assertTrue(all(0.03 <= x <= 1.0 for x in wf))

        mid = len(wf) // 2
        first_half_avg = sum(wf[:mid]) / float(mid)
        second_half_avg = sum(wf[mid:]) / float(len(wf) - mid)
        self.assertGreater(first_half_avg, second_half_avg * 3.0)

    def _create_synthetic_wav(self, filename: str) -> str:
        """Create a 4.0s 48kHz WAV with loud [0..2s] and quiet [2..4s] audio."""
        wav_path = os.path.join(self.temp_dir, filename)
        sr = 48000
        n_half = sr * 2
        t = np.arange(n_half, dtype=np.float32) / float(sr)
        loud = (0.8 * np.sin(2 * np.pi * 440.0 * t)).astype(np.float32)
        quiet = (0.02 * np.sin(2 * np.pi * 440.0 * t)).astype(np.float32)
        samples = np.concatenate([loud, quiet])
        sf.write(wav_path, samples, sr, subtype="FLOAT")
        return wav_path

    def _create_no_audio_mp4(self, filename: str) -> str:
        """Create a short MP4 containing only a video stream (no audio)."""
        video_path = os.path.join(self.temp_dir, filename)
        container = av.open(video_path, mode="w", format="mp4")
        vstream = container.add_stream("h264", rate=25)
        vstream.width = 160
        vstream.height = 120
        vstream.pix_fmt = "yuv420p"
        for i in range(25):
            arr = np.zeros((120, 160, 3), dtype=np.uint8)
            frame = av.VideoFrame.from_ndarray(arr, format="rgb24")
            frame.pts = i
            for pkt in vstream.encode(frame):
                container.mux(pkt)
        for pkt in vstream.encode(None):
            container.mux(pkt)
        container.close()
        return video_path

    def test_build_waveform_window_mp4(self):
        """Windowed waveform extraction on MP4 handles loud, quiet, and straddling windows."""
        with patch("subprocess.Popen", side_effect=AssertionError("CLI invoked")), \
             patch("subprocess.run", side_effect=AssertionError("CLI invoked")):
            wf_loud, ws_l, we_l = build_waveform_window(self.video_path, 0.2, 1.8, bucket_count=120)
            wf_quiet, ws_q, we_q = build_waveform_window(self.video_path, 2.2, 3.8, bucket_count=120)
            wf_mid, ws_m, we_m = build_waveform_window(self.video_path, 1.0, 3.0, bucket_count=120)

        self.assertEqual(len(wf_loud), 120)
        self.assertEqual((ws_l, we_l), (0.2, 1.8))
        self.assertGreater(sum(wf_loud) / 120.0, 0.7)

        self.assertEqual(len(wf_quiet), 120)
        self.assertEqual((ws_q, we_q), (2.2, 3.8))
        # Silence-safe floor keeps quiet window low instead of normalizing noise to 1.0
        self.assertLess(max(wf_quiet), 0.35)
        self.assertLess(sum(wf_quiet) / 120.0, 0.25)

        self.assertEqual(len(wf_mid), 120)
        self.assertEqual((ws_m, we_m), (1.0, 3.0))
        first_half_avg = sum(wf_mid[:60]) / 60.0
        second_half_avg = sum(wf_mid[60:]) / 60.0
        self.assertGreater(first_half_avg, second_half_avg * 3.0)

    def test_build_waveform_window_wav_fast_path_and_clamping(self):
        """SoundFile fast path produces loud/quiet contrast and clamps window edges."""
        wav_path = self._create_synthetic_wav("synth.wav")
        with patch("subprocess.Popen", side_effect=AssertionError("CLI invoked")), \
             patch("subprocess.run", side_effect=AssertionError("CLI invoked")):
            wf_loud, ws_l, we_l = build_waveform_window(wav_path, 0.2, 1.8, bucket_count=120)
            wf_quiet, ws_q, we_q = build_waveform_window(wav_path, 2.2, 3.8, bucket_count=120)
            wf_mid, ws_m, we_m = build_waveform_window(wav_path, 1.0, 3.0, bucket_count=120)
            wf_neg, ws_n, we_n = build_waveform_window(wav_path, -1.0, 1.0, bucket_count=60)
            wf_past, ws_p, we_p = build_waveform_window(wav_path, 3.0, 10.0, bucket_count=60)
            wf_oob, ws_o, we_o = build_waveform_window(wav_path, 5.0, 6.0, bucket_count=60)

        self.assertEqual(len(wf_loud), 120)
        self.assertEqual((ws_l, we_l), (0.2, 1.8))
        self.assertGreater(sum(wf_loud) / 120.0, 0.7)

        self.assertEqual(len(wf_quiet), 120)
        self.assertEqual((ws_q, we_q), (2.2, 3.8))
        self.assertLess(max(wf_quiet), 0.35)

        self.assertEqual(len(wf_mid), 120)
        self.assertEqual((ws_m, we_m), (1.0, 3.0))
        self.assertGreater(sum(wf_mid[:60]) / 60.0, (sum(wf_mid[60:]) / 60.0) * 3.0)

        self.assertEqual(len(wf_neg), 60)
        self.assertEqual((ws_n, we_n), (0.0, 1.0))

        self.assertEqual(len(wf_past), 60)
        self.assertEqual((ws_p, we_p), (3.0, 4.0))

        self.assertEqual(wf_oob, [])
        self.assertEqual((ws_o, we_o), (4.0, 4.0))

    def test_build_waveform_window_edge_cases(self):
        """Empty/missing paths, invalid ranges, and no-audio videos return empty buckets."""
        self.assertEqual(build_waveform_window("", 0.0, 1.0), ([], 0.0, 0.0))
        missing = os.path.join(self.temp_dir, "does_not_exist.mp4")
        self.assertEqual(build_waveform_window(missing, 0.0, 1.0), ([], 0.0, 0.0))
        self.assertEqual(build_waveform_window(self.video_path, 2.0, 1.0), ([], 2.0, 2.0))

        no_audio_mp4 = self._create_no_audio_mp4("no_audio.mp4")
        wf, ws, we = build_waveform_window(no_audio_mp4, 0.0, 1.0)
        self.assertEqual(wf, [])
        self.assertEqual((ws, we), (0.0, 0.0))


if __name__ == "__main__":
    unittest.main()
