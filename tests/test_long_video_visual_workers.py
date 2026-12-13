#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""tests/test_long_video_visual_workers.py

Unit tests for long-video timeline visual thresholds, progressive thumbnail
batches, waveform disk caching, and thumbnail batch handlers.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import sys
import tempfile
import unittest
from collections import OrderedDict
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import numpy as np

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
APP_DIR = os.path.join(PROJECT_ROOT, "app")
UI_DIR = os.path.join(PROJECT_ROOT, "ui")
for p in (PROJECT_ROOT, APP_DIR, UI_DIR):
    if p not in sys.path:
        sys.path.insert(0, p)

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QImage, QPainter, QPixmap
from PySide6.QtWidgets import QApplication

from ui.main_window import VideoTranslatorGUI
from ui.views.editor.timeline import EditorTimeline
from ui.worker_adapters.processing_workers import (
    TimelineThumbnailWorker,
    TimelineWaveformWindowWorker,
)

_APP = QApplication.instance() or QApplication([])


class _DummyMainWindow:
    _normalize_local_file_path = VideoTranslatorGUI._normalize_local_file_path
    _timeline_waveform_request_signature = VideoTranslatorGUI._timeline_waveform_request_signature
    _timeline_thumbnail_request_signature = VideoTranslatorGUI._timeline_thumbnail_request_signature
    _load_launcher_timeline_visual_cache = VideoTranslatorGUI._load_launcher_timeline_visual_cache
    _save_launcher_timeline_visual_cache = VideoTranslatorGUI._save_launcher_timeline_visual_cache
    _on_timeline_waveform_ready = VideoTranslatorGUI._on_timeline_waveform_ready
    _reset_viewport_waveform_state = VideoTranslatorGUI._reset_viewport_waveform_state
    schedule_viewport_waveform_refresh = VideoTranslatorGUI.schedule_viewport_waveform_refresh
    _compute_viewport_waveform_window = VideoTranslatorGUI._compute_viewport_waveform_window
    _refresh_viewport_waveform = VideoTranslatorGUI._refresh_viewport_waveform
    _on_viewport_waveform_ready = VideoTranslatorGUI._on_viewport_waveform_ready
    _on_viewport_waveform_worker_finished = VideoTranslatorGUI._on_viewport_waveform_worker_finished
    _convert_thumbnail_items_to_pixmaps = staticmethod(
        VideoTranslatorGUI._convert_thumbnail_items_to_pixmaps
    )
    _reset_viewport_thumbnail_state = VideoTranslatorGUI._reset_viewport_thumbnail_state
    _merged_timeline_thumbnails = VideoTranslatorGUI._merged_timeline_thumbnails
    _on_timeline_video_thumbnails_batch = VideoTranslatorGUI._on_timeline_video_thumbnails_batch
    _on_timeline_video_thumbnails_ready = VideoTranslatorGUI._on_timeline_video_thumbnails_ready
    _compute_viewport_thumbnail_timestamps = VideoTranslatorGUI._compute_viewport_thumbnail_timestamps
    _on_viewport_video_thumbnails_ready = VideoTranslatorGUI._on_viewport_video_thumbnails_ready
    _on_viewport_thumbnail_worker_finished = VideoTranslatorGUI._on_viewport_thumbnail_worker_finished
    _initial_visuals_ready = VideoTranslatorGUI._initial_visuals_ready
    schedule_viewport_thumbnail_refresh = VideoTranslatorGUI.schedule_viewport_thumbnail_refresh
    _timeline_waveform_worker = None

    def __init__(self, temp_root: str, video_path: str):
        self.workspace_root = temp_root
        self._temp_root = temp_root
        self.video_path_edit = SimpleNamespace(text=lambda: video_path)
        self.timeline = MagicMock()
        self.timeline.duration = 0
        self.timeline._duration = 0.0
        self._desired_timeline_waveform_request = None
        self._timeline_waveform_cache_key = None
        self._timeline_waveform_samples = []
        self._timeline_waveform_duration_s = 0.0
        self._timeline_viewport_waveform_worker = None
        self._desired_viewport_waveform_request = None
        self._timeline_viewport_waveform_cache = OrderedDict()
        self._timeline_viewport_waveform_max_entries = 24
        self._timeline_viewport_waveform_timer = MagicMock()
        self._desired_timeline_thumbnail_request = None
        self._timeline_video_thumb_cache_key = None
        self._timeline_video_thumbnails = []
        self._timeline_overview_thumbnails = []
        self._timeline_viewport_thumb_cache = OrderedDict()
        self._timeline_viewport_thumb_max_entries = 160
        self._timeline_viewport_thumbnail_worker = None
        self._desired_viewport_thumb_request = None
        self._timeline_viewport_thumb_timer = MagicMock()

    def get_workspace_temp_root(self, create: bool = False) -> str:
        if create:
            os.makedirs(self._temp_root, exist_ok=True)
        return self._temp_root


class TestLongVideoVisualWorkers(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.mkdtemp(prefix="test_long_video_visuals_")
        self.video_path = os.path.join(self.temp_dir, "long_video.mp4")
        with open(self.video_path, "wb") as handle:
            handle.write(b"fake-video-bytes")
        self.thumb_dir = os.path.join(self.temp_dir, "thumbs")

    def tearDown(self):
        if os.path.exists(self.temp_dir):
            shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_long_video_thumbnail_worker_overview_and_progressive_batches(self):
        """2h video stays below default 14400s cap, builds ~40 overview frames with keyframe_only=False, width=160, and emits batch_ready at 12 & 24."""
        worker = TimelineThumbnailWorker(
            request_signature="req_2h",
            video_path=self.video_path,
            duration_s=7200.0,
            thumb_dir=self.thumb_dir,
        )

        batches = []
        completed = []
        worker.batch_ready.connect(lambda sig, items: batches.append((sig, len(items))))
        worker.completed.connect(lambda sig, items, err: completed.append((sig, items, err)))

        fake_frames = [
            (float(i * 180), np.full((90, 160, 3), i % 255, dtype=np.uint8))
            for i in range(40)
        ]

        env = {k: v for k, v in os.environ.items() if k != "CAPCAP_TIMELINE_VISUALS_MAX_DURATION"}
        with patch.dict(os.environ, env, clear=True), \
             patch("app.media_decode.iter_video_thumbnails", return_value=iter(fake_frames)) as mock_iter:
            worker.run()

        mock_iter.assert_called_once()
        args, kwargs = mock_iter.call_args
        requested_ts = args[1]
        self.assertEqual(len(requested_ts), 40)
        self.assertEqual(kwargs.get("width"), 160)
        self.assertIs(kwargs.get("keyframe_only"), False)

        self.assertEqual(batches, [("req_2h", 12), ("req_2h", 24), ("req_2h", 36)])
        self.assertEqual(len(completed), 1)
        sig, items, err = completed[0]
        self.assertEqual(sig, "req_2h")
        self.assertEqual(err, "")
        self.assertEqual(len(items), 40)
        self.assertIsInstance(items[0][1], QImage)

    def test_explicit_timestamps_thumbnail_worker_mode(self):
        """Explicit timestamps mode decodes exact clamped timestamps with width=160 and keyframe_only=False."""
        worker = TimelineThumbnailWorker(
            request_signature=("base", 1.0, 10.0, 13.0, 4),
            video_path=self.video_path,
            duration_s=120.0,
            thumb_dir=self.thumb_dir,
            timestamps=[-2.0, 10.0, 12.5, 125.0],
            width=160,
        )

        completed = []
        worker.completed.connect(lambda sig, items, err: completed.append((sig, items, err)))

        fake_frames = [
            (0.0, np.zeros((90, 160, 3), dtype=np.uint8)),
            (10.0, np.zeros((90, 160, 3), dtype=np.uint8)),
            (12.5, np.zeros((90, 160, 3), dtype=np.uint8)),
            (119.95, np.zeros((90, 160, 3), dtype=np.uint8)),
        ]
        with patch("app.media_decode.iter_video_thumbnails", return_value=iter(fake_frames)) as mock_iter:
            worker.run()

        mock_iter.assert_called_once()
        args, kwargs = mock_iter.call_args
        self.assertEqual(args[1], [0.0, 10.0, 12.5, 119.95])
        self.assertEqual(kwargs.get("width"), 160)
        self.assertIs(kwargs.get("keyframe_only"), False)
        self.assertEqual(len(completed), 1)
        self.assertEqual(len(completed[0][1]), 4)
        self.assertEqual(completed[0][2], "")

    def test_short_video_thumbnail_worker_uses_full_decode_width_180(self):
        """120s video passes width=180 and keyframe_only=False."""
        worker = TimelineThumbnailWorker(
            request_signature="req_120s",
            video_path=self.video_path,
            duration_s=120.0,
            thumb_dir=self.thumb_dir,
        )

        completed = []
        worker.completed.connect(lambda sig, items, err: completed.append((sig, items, err)))

        fake_frames = [(0.0, np.zeros((100, 180, 3), dtype=np.uint8))]
        with patch("app.media_decode.iter_video_thumbnails", return_value=iter(fake_frames)) as mock_iter:
            worker.run()

        mock_iter.assert_called_once()
        _, kwargs = mock_iter.call_args
        self.assertEqual(kwargs.get("width"), 180)
        self.assertIs(kwargs.get("keyframe_only"), False)
        self.assertEqual(len(completed), 1)
        self.assertEqual(len(completed[0][1]), 1)
        self.assertEqual(completed[0][2], "")

    def test_max_duration_env_override_skips_worker(self):
        """Setting CAPCAP_TIMELINE_VISUALS_MAX_DURATION=60 skips duration_s=120.0 cleanly."""
        worker = TimelineThumbnailWorker(
            request_signature="req_skip",
            video_path=self.video_path,
            duration_s=120.0,
            thumb_dir=self.thumb_dir,
        )

        completed = []
        worker.completed.connect(lambda sig, items, err: completed.append((sig, items, err)))

        with patch.dict(os.environ, {"CAPCAP_TIMELINE_VISUALS_MAX_DURATION": "60"}), \
             patch("app.media_decode.iter_video_thumbnails") as mock_iter:
            worker.run()

        mock_iter.assert_not_called()
        self.assertEqual(completed, [("req_skip", [], "")])

    def test_save_and_load_launcher_timeline_visual_cache_waveform(self):
        """_save_launcher_timeline_visual_cache writes compact rounded JSON preserving thumbnails and reloads cleanly."""
        gui = _DummyMainWindow(self.temp_dir, self.video_path)

        cache_dir = os.path.join(self.temp_dir, "timeline_visuals")
        os.makedirs(cache_dir, exist_ok=True)
        source_abs = os.path.abspath(self.video_path)
        digest = hashlib.md5(source_abs.encode("utf-8")).hexdigest()[:12]
        manifest_path = os.path.join(cache_dir, f"{digest}.json")

        existing_thumbs = [[0.0, "thumb_0.jpg"], [20.0, "thumb_1.jpg"]]
        with open(manifest_path, "w", encoding="utf-8") as handle:
            json.dump({"thumbnails": existing_thumbs}, handle)

        gui._desired_timeline_waveform_request = "wf_req_1"
        gui._on_timeline_waveform_ready("wf_req_1", [0.123456, 0.987654, 0.5], 7200.0, "")

        self.assertTrue(os.path.exists(manifest_path))
        with open(manifest_path, "r", encoding="utf-8") as handle:
            raw_text = handle.read()
        self.assertNotIn(", ", raw_text)
        self.assertNotIn(": ", raw_text)

        saved = json.loads(raw_text)
        self.assertEqual(saved["visual_version"], 4)
        self.assertEqual(saved["source"], source_abs)
        self.assertEqual(saved["duration_s"], 7200.0)
        self.assertEqual(saved["waveform"], [0.123, 0.988, 0.5])
        self.assertEqual(saved["thumbnails"], existing_thumbs)

        reloaded = gui._load_launcher_timeline_visual_cache()
        self.assertIsNotNone(reloaded)
        self.assertEqual(reloaded["waveform"], [0.123, 0.988, 0.5])
        self.assertEqual(reloaded["thumbnails"], existing_thumbs)

    def test_progressive_thumbnail_batch_updates_without_locking_cache_key(self):
        """_on_timeline_video_thumbnails_batch updates timeline progressively, ignores mismatches, and leaves cache key unlocked."""
        gui = _DummyMainWindow(self.temp_dir, self.video_path)
        gui._desired_timeline_thumbnail_request = "req_active"

        img = QImage(160, 90, QImage.Format_RGB888)
        img.fill(0xFF0000)

        # Mismatched signature must be ignored
        gui._on_timeline_video_thumbnails_batch("req_stale", [(0.0, img)])
        gui.timeline.set_video_thumbnails.assert_not_called()
        self.assertEqual(gui._timeline_video_thumbnails, [])
        self.assertIsNone(gui._timeline_video_thumb_cache_key)

        # Matching signature updates timeline progressively without locking cache key
        gui._on_timeline_video_thumbnails_batch("req_active", [(0.0, img), (10.0, img)])
        gui.timeline.set_video_thumbnails.assert_called_once()
        self.assertEqual(len(gui._timeline_video_thumbnails), 2)
        self.assertIsInstance(gui._timeline_video_thumbnails[0][1], QPixmap)
        self.assertIsNone(gui._timeline_video_thumb_cache_key)

        # Final ready handler locks the cache key
        gui._on_timeline_video_thumbnails_ready("req_active", [(0.0, img), (10.0, img), (20.0, img)], "")
        self.assertEqual(gui._timeline_video_thumb_cache_key, "req_active")
        self.assertEqual(len(gui._timeline_video_thumbnails), 3)

    def test_editor_timeline_visible_time_range_and_sorted_thumbnails(self):
        """EditorTimeline.visible_time_range computes clamped range and set_video_thumbnails sorts ascending."""
        tl = EditorTimeline()
        try:
            tl.set_duration(120000)
            tl.pixels_per_second = 50.0
            tl.viewport = lambda: SimpleNamespace(width=lambda: 500, update=lambda: None)
            tl.horizontalScrollBar = lambda: SimpleNamespace(value=lambda: 108)
            start_s, end_s, pps = tl.visible_time_range()
            self.assertAlmostEqual(pps, 50.0)
            self.assertAlmostEqual(start_s, 2.0)
            self.assertAlmostEqual(end_s, 12.0)

            pix = QPixmap(80, 45)
            pix.fill(0x112233)
            tl.set_video_thumbnails([(30.0, pix), (5.0, pix), (15.0, pix)])
            self.assertEqual([t for t, _ in tl.video_thumbnails], [5.0, 15.0, 30.0])
        finally:
            tl.close()
            tl.deleteLater()

    def test_compute_viewport_thumbnail_timestamps_grid_cache_and_cap(self):
        """_compute_viewport_thumbnail_timestamps snaps to grid, skips cached frames, and caps at 18."""
        gui = _DummyMainWindow(self.temp_dir, self.video_path)
        gui.timeline.duration = 7200 * 1000
        gui.timeline._duration = 7200.0
        # pps=100 -> raw_step=1.1 -> snapped step=1.0
        gui.timeline.visible_time_range = MagicMock(return_value=(10.3, 14.2, 100.0))

        missing, step = gui._compute_viewport_thumbnail_timestamps()
        self.assertEqual(step, 1.0)
        # floor(10.3/1)*1 = 10.0 up to 15.2 -> [10.0, 11.0, 12.0, 13.0, 14.0, 15.0]
        self.assertEqual(missing, [10.0, 11.0, 12.0, 13.0, 14.0, 15.0])

        # Populate cache near 11.0 and 13.2 (within 0.45 * 1.0 = 0.45s)
        pix = QPixmap(80, 45)
        pix.fill(0x223344)
        gui._timeline_viewport_thumb_cache[11.0] = pix
        gui._timeline_viewport_thumb_cache[13.2] = pix
        missing2, step2 = gui._compute_viewport_thumbnail_timestamps()
        self.assertEqual(step2, 1.0)
        self.assertEqual(missing2, [10.0, 12.0, 14.0, 15.0])

        # Wide viewport exceeding 18 candidates must cap at 18
        gui._timeline_viewport_thumb_cache.clear()
        gui.timeline.visible_time_range = MagicMock(return_value=(0.0, 100.0, 100.0))
        missing3, _ = gui._compute_viewport_thumbnail_timestamps()
        self.assertEqual(len(missing3), 18)

    def test_viewport_ready_lru_eviction_priority_merge_and_stale_sig(self):
        """Viewport ready handler ignores stale signatures, evicts LRU past 160, and overrides nearby overview thumbs."""
        gui = _DummyMainWindow(self.temp_dir, self.video_path)
        gui.timeline.duration = 7200 * 1000
        gui.timeline._duration = 7200.0
        base_sig = gui._timeline_thumbnail_request_signature()
        self.assertIsNotNone(base_sig)

        ov_pix = QPixmap(80, 45)
        ov_pix.fill(0xAA0000)
        vp_pix = QPixmap(80, 45)
        vp_pix.fill(0x00AA00)

        gui._timeline_overview_thumbnails = [(0.0, ov_pix), (10.0, ov_pix), (50.0, ov_pix)]

        # Stale base signature must be ignored
        gui._on_viewport_video_thumbnails_ready(("stale-base", 1.0, 0.0, 10.0, 2), [(10.1, vp_pix)], "")
        self.assertEqual(len(gui._timeline_viewport_thumb_cache), 0)

        # Matching base signature merges with priority (10.2 overrides overview 10.0 within 0.75s, 0.0 & 50.0 remain)
        gui._on_viewport_video_thumbnails_ready((base_sig, 1.0, 10.0, 12.0, 2), [(10.2, vp_pix), (11.2, vp_pix)], "")
        merged_ts = [t for t, _ in gui._timeline_video_thumbnails]
        self.assertEqual(merged_ts, [0.0, 10.2, 11.2, 50.0])

        # LRU eviction past 160
        gui._timeline_viewport_thumb_max_entries = 160
        bulk = [(float(i), vp_pix) for i in range(165)]
        gui._on_viewport_video_thumbnails_ready((base_sig, 1.0, 0.0, 164.0, 165), bulk, "")
        self.assertEqual(len(gui._timeline_viewport_thumb_cache), 160)
        # Earliest keys (0.0..4.0) should have been evicted
        self.assertNotIn(0.0, gui._timeline_viewport_thumb_cache)
        self.assertIn(164.0, gui._timeline_viewport_thumb_cache)

    def test_reset_viewport_thumbnail_state_clears_caches_and_stops_worker(self):
        """_reset_viewport_thumbnail_state clears overview, LRU cache, desired request, timer, and interrupts worker."""
        gui = _DummyMainWindow(self.temp_dir, self.video_path)
        pix = QPixmap(80, 45)
        pix.fill(0x123456)
        gui._timeline_overview_thumbnails = [(0.0, pix)]
        gui._timeline_viewport_thumb_cache[1.0] = pix
        gui._desired_viewport_thumb_request = ("sig", 1.0, 0.0, 1.0, 1)
        mock_worker = MagicMock()
        mock_worker.isRunning.return_value = True
        gui._timeline_viewport_thumbnail_worker = mock_worker

        gui._reset_viewport_thumbnail_state()

        self.assertEqual(gui._timeline_overview_thumbnails, [])
        self.assertEqual(len(gui._timeline_viewport_thumb_cache), 0)
        self.assertIsNone(gui._desired_viewport_thumb_request)
        gui._timeline_viewport_thumb_timer.stop.assert_called_once()
        mock_worker.requestInterruption.assert_called_once()

    def test_editor_timeline_waveform_detail_window_render_and_reset(self):
        """set_waveform_detail_window overrides overview inside [start_s, end_s], keeps overview outside, and clears on reset/set_waveform_data."""
        tl = EditorTimeline()
        try:
            tl.set_duration(100000)
            tl.pixels_per_second = 10.0
            tl.set_waveform_data([0.05] * 20, 100.0)
            tl.set_waveform_detail_window(20.0, 40.0, [0.95] * 20)
            self.assertIsNotNone(tl._waveform_detail_window)

            canvas = QImage(1000, 60, QImage.Format_ARGB32)
            canvas.fill(0)
            p = QPainter(canvas)
            tl._draw_waveform(p, 0, 0.0, 1000, 60.0, 1000)
            p.end()

            # Outside detail window (x=100 -> t=10s, amp ~1.3px): y=12 is transparent
            self.assertEqual(canvas.pixelColor(100, 12).alpha(), 0)
            # Inside detail window (x=300 -> t=30s, amp ~24.7px): y=12 is painted
            self.assertGreater(canvas.pixelColor(300, 12).alpha(), 0)

            # empty set_waveform_data clears detail window
            tl.set_waveform_data([], 100.0)
            self.assertIsNone(tl._waveform_detail_window)

            # reset_timeline clears detail window
            tl.set_waveform_detail_window(20.0, 40.0, [0.95] * 20)
            self.assertIsNotNone(tl._waveform_detail_window)
            tl.reset_timeline()
            self.assertIsNone(tl._waveform_detail_window)
        finally:
            tl.close()
            tl.deleteLater()

    def test_refresh_timeline_video_thumbnails_keeps_viewport_waveform(self):
        gui = MagicMock()
        gui.timeline.duration = 0
        gui.timeline._duration = 0.0
        gui._timeline_thumbnail_request_signature.return_value = "sig"
        gui._timeline_video_thumb_cache_key = None
        VideoTranslatorGUI.refresh_timeline_video_thumbnails(gui)
        gui._reset_viewport_thumbnail_state.assert_called_once()
        gui._reset_viewport_waveform_state.assert_not_called()

    def test_overview_reset_reschedules_visible_waveform_while_overview_still_running(self):
        gui = MagicMock()
        gui.timeline.duration = 16_416_000
        gui._timeline_waveform_request_signature.return_value = "new"
        gui._timeline_waveform_cache_key = None
        gui._load_launcher_timeline_visual_cache.return_value = None
        gui._timeline_waveform_worker.isRunning.return_value = True
        VideoTranslatorGUI.refresh_timeline_waveform(gui)
        gui._reset_viewport_waveform_state.assert_called_once()
        gui.schedule_viewport_waveform_refresh.assert_called_once_with(delay_ms=0)

    def test_thumbnail_timestamp_rounding_is_not_a_decode_failure(self):
        gui = self._ready_gui()
        signature = ("tsig", 1., 0., 2., 3)
        gui._timeline_viewport_thumb_attempt = (signature, (0., 1., 2.))
        pix = QPixmap(8, 8)
        gui._on_viewport_video_thumbnails_ready(signature, [(0., pix), (.9667, pix), (1.9667, pix)], "")
        self.assertFalse(getattr(gui, "_timeline_viewport_thumb_failures", set()))

    def test_16500s_video_accepted_under_default_max_duration(self):
        gui = MagicMock()
        gui.timeline.duration = 16_500_000
        gui._timeline_thumbnail_request_signature.return_value = "sig"
        gui._timeline_video_thumb_cache_key = None
        gui._load_launcher_timeline_visual_cache.return_value = None
        gui._timeline_thumbnail_worker = None
        env = {k: v for k, v in os.environ.items() if k != "CAPCAP_TIMELINE_VISUALS_MAX_DURATION"}
        with patch.dict(os.environ, env, clear=True), patch("ui.main_window.TimelineThumbnailWorker", create=True):
            VideoTranslatorGUI.refresh_timeline_video_thumbnails(gui)
        for call in gui.log.call_args_list:
            self.assertNotIn("skipped", str(call))

    def test_draw_waveform_uses_detail_window_with_empty_overview(self):
        tl = EditorTimeline()
        try:
            tl.set_duration(100000)
            tl.pixels_per_second = 10.0
            tl._waveform_duration_s = 100.0
            tl.set_waveform_detail_window(20.0, 40.0, [0.95] * 20)
            canvas = QImage(1000, 60, QImage.Format_ARGB32)
            canvas.fill(0)
            p = QPainter(canvas)
            tl._draw_waveform(p, 0, 0.0, 1000, 60.0, 1000)
            p.end()
            self.assertEqual(canvas.pixelColor(100, 12).alpha(), 0)
            self.assertGreater(canvas.pixelColor(300, 12).alpha(), 0)
        finally:
            tl.close()
            tl.deleteLater()

    def test_set_waveform_data_nonempty_preserves_detail_window(self):
        tl = EditorTimeline()
        try:
            tl.set_duration(100000)
            tl.set_waveform_detail_window(20.0, 40.0, [0.95] * 20)
            tl.set_waveform_data([0.05] * 20, 100.0)
            self.assertIsNotNone(tl._waveform_detail_window)
            tl.set_waveform_data([], 100.0)
            self.assertIsNone(tl._waveform_detail_window)
        finally:
            tl.close()
            tl.deleteLater()

    def test_compute_viewport_waveform_window_guards_and_alignment(self):
        """_compute_viewport_waveform_window skips when overview is dense or span > 90s, and aligns zoomed long-video windows."""
        gui = _DummyMainWindow(self.temp_dir, self.video_path)
        gui.timeline.duration = 7200 * 1000
        gui.timeline._duration = 7200.0

        # Case 1: overview already sharp enough (e.g., 1200 samples for 120s = 0.1s/sample, pps=10 -> 0.2*1.5=0.3s)
        gui.timeline.duration = 120 * 1000
        gui.timeline._duration = 120.0
        gui._timeline_waveform_samples = [0.2] * 1200
        gui.timeline.visible_time_range = MagicMock(return_value=(10.0, 30.0, 10.0))
        self.assertIsNone(gui._compute_viewport_waveform_window())

        # Case 2: long video, wide span > 90s -> skipped
        gui.timeline.duration = 7200 * 1000
        gui.timeline._duration = 7200.0
        gui._timeline_waveform_samples = [0.2] * 960
        gui.timeline.visible_time_range = MagicMock(return_value=(100.0, 220.0, 50.0))
        self.assertIsNone(gui._compute_viewport_waveform_window())

        # Case 3: zoomed into 2h video (vis_span=12s at pps=80) -> aligned window & buckets
        gui.timeline.visible_time_range = MagicMock(return_value=(100.5, 112.5, 80.0))
        win = gui._compute_viewport_waveform_window()
        self.assertIsNotNone(win)
        win_start, win_end, buckets = win
        # vis_span=12 -> align=3.0, pad=4.2 -> floor((100.5-4.2)/3)*3 = 96.0, ceil((112.5+4.2)/3)*3 = 117.0
        self.assertEqual(win_start, 96.0)
        self.assertEqual(win_end, 117.0)
        # (117 - 96) * 80 / 2 = 840 within [240, 900]
        self.assertEqual(buckets, 840)

    def test_viewport_waveform_cache_hit_lru_eviction_and_stale_sig(self):
        """_refresh_viewport_waveform serves cached windows without launching worker; ready handler enforces 24-entry LRU and stale signature guard."""
        gui = _DummyMainWindow(self.temp_dir, self.video_path)
        gui.timeline.duration = 7200 * 1000
        gui.timeline._duration = 7200.0
        gui._timeline_waveform_samples = [0.2] * 960
        gui.timeline.visible_time_range = MagicMock(return_value=(100.5, 112.5, 80.0))

        base_sig = gui._timeline_waveform_request_signature()
        win_start, win_end, buckets = gui._compute_viewport_waveform_window()
        cache_key = (base_sig, win_start, win_end, buckets)
        cached_samples = [0.75] * buckets
        gui._timeline_viewport_waveform_cache[cache_key] = cached_samples
        gui._project_loading_in_progress = True

        with patch("ui.main_window.TimelineWaveformWindowWorker") as mock_worker_cls:
            gui._refresh_viewport_waveform()

        mock_worker_cls.assert_not_called()
        gui.timeline.set_waveform_detail_window.assert_called_once_with(win_start, win_end, cached_samples)

        # Stale signature ignored
        gui.timeline.set_waveform_detail_window.reset_mock()
        gui._on_viewport_waveform_ready(("stale-base", 0.0, 10.0, 240), 0.0, 10.0, [0.5] * 10, "")
        gui.timeline.set_waveform_detail_window.assert_not_called()
        self.assertEqual(len(gui._timeline_viewport_waveform_cache), 1)

        # LRU eviction past 24 entries
        for i in range(26):
            key = (base_sig, float(i * 10), float(i * 10 + 10), 240)
            gui._on_viewport_waveform_ready(key, float(i * 10), float(i * 10 + 10), [0.4] * 10, "")
        self.assertEqual(len(gui._timeline_viewport_waveform_cache), 24)
        self.assertNotIn(cache_key, gui._timeline_viewport_waveform_cache)
        self.assertIn((base_sig, 250.0, 260.0, 240), gui._timeline_viewport_waveform_cache)

    def test_timeline_waveform_window_worker_calls_build_waveform_window(self):
        """TimelineWaveformWindowWorker calls build_waveform_window and emits completed."""
        worker = TimelineWaveformWindowWorker(
            request_signature=("sig", 10.0, 30.0, 300),
            video_path=self.video_path,
            start_s=10.0,
            end_s=30.0,
            bucket_count=300,
        )
        completed = []
        worker.completed.connect(lambda sig, s, e, samples, err: completed.append((sig, s, e, samples, err)))

        with patch(
            "app.media_decode.build_waveform_window",
            return_value=([0.1, 0.8, 0.4], 10.0, 30.0),
            create=True,
        ) as mock_build:
            worker.run()

        mock_build.assert_called_once_with(self.video_path, 10.0, 30.0, bucket_count=300)
        self.assertEqual(completed, [(("sig", 10.0, 30.0, 300), 10.0, 30.0, [0.1, 0.8, 0.4], "")])

    def _ready_gui(self):
        gui = _DummyMainWindow(self.temp_dir, self.video_path)
        gui.performance_mode = False
        gui.timeline.duration = 60 * 1000
        gui.timeline._duration = 60.0
        gui.timeline.visible_time_range = MagicMock(return_value=(0.0, 20.0, 50.0))
        gui._timeline_waveform_request_signature = lambda: "wsig"
        gui._timeline_thumbnail_request_signature = lambda: "tsig"
        return gui

    def test_initial_visuals_ready_logic(self):
        gui = self._ready_gui()
        pix = QPixmap(8, 8)
        # Thumbnails missing -> not ready
        gui._timeline_waveform_samples = [0.1] * 2000
        gui._timeline_waveform_cache_key = "wsig"
        self.assertFalse(gui._initial_visuals_ready())

        # Overview thumbs dense enough: no missing viewport items; waveform overview dense -> window None
        gui._timeline_overview_thumbnails = [(float(i), pix) for i in range(60)]
        gui._timeline_video_thumb_cache_key = "tsig"
        self.assertTrue(gui._initial_visuals_ready())

        # Sparse overview waveform needing a detail window that is not cached -> False, cached -> True
        gui._timeline_waveform_samples = [0.1] * 10
        window = gui._compute_viewport_waveform_window()
        self.assertIsNotNone(window)
        self.assertFalse(gui._initial_visuals_ready())
        gui._timeline_viewport_waveform_cache[("wsig",) + window] = [0.2]
        self.assertTrue(gui._initial_visuals_ready())

        # No audio: worker done with empty result -> waveform satisfied
        gui._timeline_waveform_samples = []
        gui._timeline_waveform_cache_key = "wsig"
        self.assertTrue(gui._initial_visuals_ready())
        gui._timeline_waveform_cache_key = None
        # The visible detail is sufficient while the full overview is pending.
        self.assertTrue(gui._initial_visuals_ready())
        gui._timeline_viewport_waveform_cache.clear()
        self.assertFalse(gui._initial_visuals_ready())
        gui._timeline_waveform_cache_key = "wsig"
        running = MagicMock()
        running.isRunning.return_value = True
        gui._timeline_waveform_worker = running
        self.assertFalse(gui._initial_visuals_ready())

        # Not applicable cases
        gui.performance_mode = True
        self.assertTrue(gui._initial_visuals_ready())
        gui.performance_mode = False
        gui.timeline.duration = 10 ** 9 * 1000
        self.assertTrue(gui._initial_visuals_ready())

    def test_visible_thumbnails_do_not_wait_for_whole_video_overview(self):
        gui = self._ready_gui()
        gui._timeline_waveform_cache_key = "wsig"
        gui._timeline_waveform_samples = [.1] * 2000
        missing, step = gui._compute_viewport_thumbnail_timestamps()
        self.assertTrue(missing)
        gui._timeline_viewport_thumb_attempt = (("tsig", step), tuple(missing))
        signature = gui._timeline_viewport_thumb_attempt[0]
        gui._on_viewport_video_thumbnails_ready(signature, [(t, QPixmap(8, 8)) for t in missing], "")
        self.assertTrue(gui._initial_visuals_ready())
        self.assertIsNone(gui._timeline_video_thumb_cache_key)

    def test_partial_or_failed_viewport_results_settle_loading_and_reset_on_reload(self):
        gui = self._ready_gui()
        gui._timeline_waveform_cache_key = "wsig"
        gui._timeline_waveform_samples = [.1] * 10
        missing, step = gui._compute_viewport_thumbnail_timestamps()
        signature = ("tsig", step)
        gui._timeline_viewport_thumb_attempt = (signature, tuple(missing))
        gui._on_viewport_video_thumbnails_ready(signature, [(missing[0], QPixmap(8, 8))], "")
        self.assertFalse(gui._initial_visuals_ready())  # waveform detail still pending
        window = gui._compute_viewport_waveform_window()
        gui._on_viewport_waveform_ready(("wsig",) + window, window[0], window[1], [], "decode failed")
        self.assertTrue(gui._initial_visuals_ready())
        gui._reset_viewport_thumbnail_state()
        gui._reset_viewport_waveform_state()
        self.assertFalse(gui._initial_visuals_ready())

    def test_old_or_interrupted_results_cannot_skip_initial_visuals(self):
        gui = self._ready_gui()
        gui._timeline_waveform_cache_key = "wsig"
        gui._timeline_waveform_samples = [.1] * 10
        missing, step = gui._compute_viewport_thumbnail_timestamps()
        signature = ("tsig", step)
        gui._timeline_viewport_thumb_attempt = (signature, tuple(missing))
        gui._on_viewport_video_thumbnails_ready(signature, [], "interrupted")
        self.assertFalse(gui._initial_visuals_ready())
        gui._on_viewport_video_thumbnails_ready(("old", step), [], "decode failed")
        self.assertFalse(gui._initial_visuals_ready())
        gui._on_viewport_video_thumbnails_ready(signature, [], "decode failed")
        window = gui._compute_viewport_waveform_window()
        gui._on_viewport_waveform_ready(("old",) + window, window[0], window[1], [], "decode failed")
        self.assertFalse(gui._initial_visuals_ready())
        gui._on_viewport_waveform_ready(("wsig",) + window, window[0], window[1], [], "")
        self.assertTrue(gui._initial_visuals_ready())

    def test_interrupted_viewport_workers_resume_missing_requests(self):
        gui = self._ready_gui()
        signature = ("tsig", 2., 0., 20., 11)
        gui._desired_viewport_thumb_request = signature
        gui._timeline_viewport_thumbnail_worker = worker = MagicMock()
        worker.request_signature = signature
        gui._refresh_viewport_video_thumbnails = MagicMock()
        gui._on_viewport_thumbnail_worker_finished(worker)
        gui._refresh_viewport_video_thumbnails.assert_called_once()
        gui._desired_viewport_waveform_request = ("wsig", 0., 30., 400)
        gui._timeline_viewport_waveform_worker = worker = MagicMock()
        worker.request_signature = gui._desired_viewport_waveform_request
        gui._refresh_viewport_waveform = MagicMock()
        gui._on_viewport_waveform_worker_finished(worker)
        gui._refresh_viewport_waveform.assert_called_once()

    def test_waveform_prefetch_reuses_window_during_small_playback_scroll(self):
        gui = self._ready_gui()
        gui.timeline._duration = 7200.
        gui.timeline.duration = 7200000
        gui.timeline.visible_time_range.return_value = (100., 112., 80.)
        visible = gui._compute_viewport_waveform_window()
        gui._timeline_viewport_waveform_cache[("wsig",) + visible] = [.2] * visible[2]
        gui._project_loading_in_progress = True
        with patch("ui.main_window.TimelineWaveformWindowWorker") as worker_cls:
            gui._refresh_viewport_waveform()
            worker_cls.assert_not_called()  # Loading waits only for visible data.
            gui._project_loading_in_progress = False
            gui._refresh_viewport_waveform()
            worker_cls.assert_called_once()
            args, kwargs = worker_cls.call_args
            ahead_key = args[0]
            self.assertGreaterEqual(ahead_key[2], 124.)
            self.assertLessEqual(ahead_key[2]-ahead_key[1], 90.)
            self.assertLessEqual(ahead_key[3], 1800)
            gui._timeline_viewport_waveform_worker = None
            gui._on_viewport_waveform_ready(ahead_key, ahead_key[1], ahead_key[2], [.3]*ahead_key[3], "")
            worker_cls.reset_mock()
            gui.timeline.visible_time_range.return_value = (101., 113., 80.)
            gui._refresh_viewport_waveform()
            worker_cls.assert_not_called()
            gui.timeline.visible_time_range.return_value = (102., 114., 80.)
            gui._refresh_viewport_waveform()
            worker_cls.assert_not_called()

    def test_thumbnail_prefetch_waits_for_visible_data_and_is_bounded(self):
        gui = self._ready_gui()
        gui._refresh_viewport_video_thumbnails = VideoTranslatorGUI._refresh_viewport_video_thumbnails.__get__(gui)
        gui.timeline._duration = 7200.
        gui.timeline.duration = 7200000
        missing, step = gui._compute_viewport_thumbnail_timestamps()
        gui._timeline_viewport_thumb_cache.update((ts, QPixmap(8, 8)) for ts in missing)
        gui._project_loading_in_progress = True
        with patch("ui.main_window.TimelineThumbnailWorker") as worker_cls:
            gui._refresh_viewport_video_thumbnails()
            worker_cls.assert_not_called()
            gui._project_loading_in_progress = False
            gui._refresh_viewport_video_thumbnails()
            worker_cls.assert_called_once()
            times = worker_cls.call_args.kwargs["timestamps"]
            self.assertTrue(all(ts > 20. for ts in times))
            self.assertLessEqual(len(times), 36)
            self.assertLessEqual(max(times), 42.)
            # Scrolling a little keeps the current job alive.
            gui._timeline_viewport_thumbnail_worker = worker_cls.return_value
            gui._timeline_viewport_thumbnail_worker.request_signature = worker_cls.call_args.args[0]
            gui._timeline_viewport_thumbnail_worker.isRunning.return_value = True
            gui.timeline.visible_time_range.return_value = (1., 21., 50.)
            gui._refresh_viewport_video_thumbnails()
            gui._timeline_viewport_thumbnail_worker.requestInterruption.assert_not_called()
            worker_cls.assert_called_once()

    def test_viewport_thumbnail_schedule_respects_initial_loading_flag(self):
        gui = self._ready_gui()
        gui._project_loading_in_progress = True
        gui._initial_visuals_loading = False
        gui.schedule_viewport_thumbnail_refresh(delay_ms=5)
        gui._timeline_viewport_thumb_timer.start.assert_not_called()
        gui._initial_visuals_loading = True
        gui.schedule_viewport_thumbnail_refresh(delay_ms=5)
        gui._timeline_viewport_thumb_timer.start.assert_called_once_with(5)

    def test_viewport_waveform_schedule_respects_initial_loading_flag(self):
        gui = self._ready_gui()
        gui._project_loading_in_progress = True
        gui._initial_visuals_loading = False
        gui.schedule_viewport_waveform_refresh(delay_ms=5)
        gui._timeline_viewport_waveform_timer.start.assert_not_called()
        gui._initial_visuals_loading = True
        gui.schedule_viewport_waveform_refresh(delay_ms=5)
        gui._timeline_viewport_waveform_timer.start.assert_called_once_with(5)


if __name__ == "__main__":
    unittest.main()
