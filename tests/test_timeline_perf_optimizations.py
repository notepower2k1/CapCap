"""Unit tests for the 6 timeline rendering & interaction optimizations."""

from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[1]
for folder in (ROOT, ROOT / "app", ROOT / "ui"):
    folder_str = str(folder)
    if folder_str not in sys.path:
        sys.path.insert(0, folder_str)

from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QColor, QMouseEvent, QPainter, QPixmap, QWheelEvent
from PySide6.QtWidgets import QApplication

import ui.views.editor.timeline as timeline_mod
from ui.views.editor.timeline import EditorTimeline


class TestTimelinePerfOptimizations(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.timeline = EditorTimeline()
        self.timeline.resize(800, 320)

    def tearDown(self):
        if hasattr(self, "timeline") and self.timeline is not None:
            self.timeline.close()
            self.timeline.reset_timeline()
            self.timeline.deleteLater()
            self.timeline = None
        self.app.processEvents()

    def test_static_viewport_backing_buffer_hits_on_playhead_and_invalidates_on_changes(self):
        timeline = self.timeline
        segments = [{"start": i * 2.0, "end": i * 2.0 + 1.5, "text": f"Cue {i}"} for i in range(40)]
        timeline.set_segments(segments)
        timeline.set_duration_ms(90000)
        timeline.show()
        self.app.processEvents()

        # Initial paint after show/processEvents should warm the backing buffer;
        # clear once to observe the first clean miss and subsequent hits cleanly.
        timeline._invalidate_viewport_cache()

        with patch.object(timeline, "_draw_track_layers", wraps=timeline._draw_track_layers) as draw_layers:
            timeline.viewport().repaint()
            first_calls = draw_layers.call_count
            self.assertGreater(first_calls, 0)
            self.assertIsNotNone(timeline._viewport_backing_cache)
            backing_key, backing_pix = timeline._viewport_backing_cache

            # Repeated playhead moves + repaints must hit the static backing buffer.
            draw_layers.reset_mock()
            for t in (0.5, 1.2, 2.4, 3.8):
                timeline.set_playhead(t)
                timeline.viewport().repaint()
            self.assertEqual(draw_layers.call_count, 0)
            self.assertIs(timeline._viewport_backing_cache[1], backing_pix)
            self.assertEqual(timeline._viewport_backing_cache[0], backing_key)

            # Selection range changes also paint on top without invalidating static buffer.
            timeline.set_selection_range(1.0, 3.0)
            timeline.viewport().repaint()
            timeline.clear_selection_range()
            timeline.viewport().repaint()
            self.assertEqual(draw_layers.call_count, 0)
            self.assertIs(timeline._viewport_backing_cache[1], backing_pix)

            # Changing horizontal scroll invalidates backing cache cleanly.
            timeline.horizontalScrollBar().setValue(120)
            timeline.viewport().repaint()
            self.assertGreater(draw_layers.call_count, 0)
            self.assertIsNot(timeline._viewport_backing_cache[1], backing_pix)

            # Zoom invalidates backing cache.
            draw_layers.reset_mock()
            prev_pix = timeline._viewport_backing_cache[1]
            timeline.zoom_in()
            timeline.viewport().repaint()
            self.assertGreater(draw_layers.call_count, 0)
            self.assertIsNot(timeline._viewport_backing_cache[1], prev_pix)

            # Selecting a different layer invalidates backing cache.
            draw_layers.reset_mock()
            prev_pix = timeline._viewport_backing_cache[1]
            track = next(t for t in timeline._timeline.tracks if timeline._is_subtitle_track(t))
            timeline.select_layer(track.layers[1].id)
            timeline.viewport().repaint()
            self.assertGreater(draw_layers.call_count, 0)
            self.assertIsNot(timeline._viewport_backing_cache[1], prev_pix)

            # Updating segments invalidates backing cache.
            draw_layers.reset_mock()
            prev_pix = timeline._viewport_backing_cache[1]
            timeline.set_segments(segments[:10])
            timeline.viewport().repaint()
            self.assertGreater(draw_layers.call_count, 0)
            self.assertIsNot(timeline._viewport_backing_cache[1], prev_pix)

    def test_waveform_tiled_lru_cache_for_wide_zoom(self):
        timeline = self.timeline
        samples = [((i % 10) + 1) / 10.0 for i in range(500)]
        timeline.set_duration_ms(120000)
        timeline.set_waveform_data(samples, 120.0)
        self.assertEqual(len(timeline._waveform_tile_cache), 0)

        w_total = 12000  # > 8192 triggers tiled cache
        h_bar = 60.0
        canvas = QPixmap(800, 100)

        # Draw tile 0 & tile 1 (vis [0, 1100))
        p = QPainter(canvas)
        timeline._draw_waveform(p, 0, 10.0, w_total, h_bar, 1100, left=0, right=1100)
        p.end()
        self.assertEqual(len(timeline._waveform_tile_cache), 2)
        self.assertIsNone(timeline._waveform_pixmap_cache)
        tile0_key = next(k for k in timeline._waveform_tile_cache if k[0] == 0)
        tile0_pix = timeline._waveform_tile_cache[tile0_key]

        # Re-drawing same visible region reuses cached QPixmap instance.
        p2 = QPainter(canvas)
        timeline._draw_waveform(p2, 0, 10.0, w_total, h_bar, 1100, left=0, right=1100)
        p2.end()
        self.assertIs(timeline._waveform_tile_cache[tile0_key], tile0_pix)

        # Pan across > 8 tiles to verify LRU eviction bounds cache size to _TILE_CACHE_MAX_ENTRIES.
        for tile_idx in range(2, 11):
            l_px = tile_idx * timeline._TILE_CACHE_WIDTH + 10
            p_pan = QPainter(canvas)
            timeline._draw_waveform(p_pan, 0, 10.0, w_total, h_bar, 800, left=l_px, right=l_px + 200)
            p_pan.end()

        self.assertEqual(len(timeline._waveform_tile_cache), timeline._TILE_CACHE_MAX_ENTRIES)
        self.assertNotIn(tile0_key, timeline._waveform_tile_cache)

        # New samples clear tile cache.
        timeline.set_waveform_data([0.2, 0.6, 0.4], 120.0)
        self.assertEqual(len(timeline._waveform_tile_cache), 0)

        # Reset timeline clears tile cache.
        p_fill = QPainter(canvas)
        timeline._draw_waveform(p_fill, 0, 10.0, w_total, h_bar, 800, left=0, right=500)
        p_fill.end()
        self.assertGreater(len(timeline._waveform_tile_cache), 0)
        timeline.reset_timeline()
        self.assertEqual(len(timeline._waveform_tile_cache), 0)

    def test_thumbnails_tiled_lru_cache_for_wide_zoom(self):
        timeline = self.timeline
        timeline.set_duration_ms(120000)
        thumb1 = QPixmap(64, 48)
        thumb1.fill(QColor("#336699"))
        thumb2 = QPixmap(64, 48)
        thumb2.fill(QColor("#993366"))
        thumbs = [(float(i * 10), thumb1 if i % 2 == 0 else thumb2) for i in range(12)]
        timeline.set_video_thumbnails(thumbs)
        self.assertEqual(len(timeline._thumbnails_tile_cache), 0)

        w_total = 12000  # > 8192 triggers tiled cache
        h_bar = 60.0
        canvas = QPixmap(800, 100)

        p = QPainter(canvas)
        timeline._draw_video_thumbnails(p, 0, 10.0, w_total, h_bar, 1100, left=0, right=1100)
        p.end()
        self.assertEqual(len(timeline._thumbnails_tile_cache), 2)
        self.assertIsNone(timeline._thumbnails_pixmap_cache)
        tile0_key = next(k for k in timeline._thumbnails_tile_cache if k[0] == 0)
        tile0_pix = timeline._thumbnails_tile_cache[tile0_key]

        # Re-drawing reuses tile QPixmap identity.
        p2 = QPainter(canvas)
        timeline._draw_video_thumbnails(p2, 0, 10.0, w_total, h_bar, 1100, left=0, right=1100)
        p2.end()
        self.assertIs(timeline._thumbnails_tile_cache[tile0_key], tile0_pix)

        # Evict past _TILE_CACHE_MAX_ENTRIES.
        for tile_idx in range(2, 11):
            l_px = tile_idx * timeline._TILE_CACHE_WIDTH + 10
            p_pan = QPainter(canvas)
            timeline._draw_video_thumbnails(p_pan, 0, 10.0, w_total, h_bar, 800, left=l_px, right=l_px + 200)
            p_pan.end()

        self.assertEqual(len(timeline._thumbnails_tile_cache), timeline._TILE_CACHE_MAX_ENTRIES)
        self.assertNotIn(tile0_key, timeline._thumbnails_tile_cache)

        # New thumbnails clear tile cache.
        thumb3 = QPixmap(64, 48)
        thumb3.fill(QColor("#00ff00"))
        timeline.set_video_thumbnails([(0.0, thumb3)])
        self.assertEqual(len(timeline._thumbnails_tile_cache), 0)

        # Reset clears tile cache.
        p_fill = QPainter(canvas)
        timeline._draw_video_thumbnails(p_fill, 0, 10.0, w_total, h_bar, 800, left=0, right=500)
        p_fill.end()
        self.assertGreater(len(timeline._thumbnails_tile_cache), 0)
        timeline.reset_timeline()
        self.assertEqual(len(timeline._thumbnails_tile_cache), 0)

    def test_zoom_preserves_overlap_layout_cache_and_anchors_cursor_time(self):
        timeline = self.timeline
        segments = [{"start": i * 1.5, "end": i * 1.5 + 1.2, "text": f"Cue {i}"} for i in range(120)]
        timeline.set_segments(segments)
        timeline.set_duration_ms(200000)
        timeline.show()
        self.app.processEvents()

        track = next(t for t in timeline._timeline.tracks if timeline._is_subtitle_track(t))
        orig_cache = timeline._overlap_layout_cache[track.id]

        with patch.object(timeline, "_compute_overlap_rows", wraps=timeline._compute_overlap_rows) as mock_overlap:
            timeline.zoom_in()
            self.assertIs(timeline._overlap_layout_cache[track.id], orig_cache)
            timeline.zoom_out()
            self.assertIs(timeline._overlap_layout_cache[track.id], orig_cache)
            timeline.fit_timeline()
            self.assertIs(timeline._overlap_layout_cache[track.id], orig_cache)
            timeline.reset_zoom()
            self.assertIs(timeline._overlap_layout_cache[track.id], orig_cache)
            self.assertEqual(mock_overlap.call_count, 0)

        # Cursor-anchored zoom preserves time under anchor_x
        timeline.reset_zoom()
        timeline.horizontalScrollBar().setValue(600)
        anchor_x = 340.0
        time_before = timeline._pos_to_time(anchor_x, timeline.horizontalScrollBar().value())

        timeline.zoom_in(anchor_x=anchor_x)
        time_after_in = timeline._pos_to_time(anchor_x, timeline.horizontalScrollBar().value())
        self.assertAlmostEqual(time_after_in, time_before, delta=1.5 / timeline.pixels_per_second)

        # Ctrl+Wheel zoom also anchors at cursor position
        wheel_ev = QWheelEvent(
            QPointF(anchor_x, 60.0),
            QPointF(anchor_x, 60.0),
            QPoint(0, 0),
            QPoint(0, -120),
            Qt.MouseButton.NoButton,
            Qt.KeyboardModifier.ControlModifier,
            Qt.ScrollPhase.NoScrollPhase,
            False,
        )
        timeline.wheelEvent(wheel_ev)
        self.assertTrue(wheel_ev.isAccepted())
        time_after_wheel = timeline._pos_to_time(anchor_x, timeline.horizontalScrollBar().value())
        self.assertAlmostEqual(time_after_wheel, time_before, delta=2.0 / timeline.pixels_per_second)

    def test_binary_search_hit_testing_on_1000_cues(self):
        timeline = self.timeline
        segments = [{"start": i * 2.0, "end": i * 2.0 + 1.5, "text": f"Cue {i}"} for i in range(1000)]
        timeline.set_segments(segments)
        timeline.set_duration_ms(2005000)

        track = next(t for t in timeline._timeline.tracks if timeline._is_subtitle_track(t))
        # Compute vertical center of the TS1 track
        track_y = timeline.RULER_HEIGHT
        for t in timeline._timeline.tracks:
            if not timeline.is_track_shown_on_timeline(t):
                continue
            if t is track:
                break
            track_y += timeline._track_heights.get(t.id, timeline.TRACK_DEFAULT_H)
        hit_y = float(track_y + 16)

        pps = timeline.pixels_per_second
        for idx in (0, 500, 995):
            layer = track.layers[idx]
            lx_abs = timeline.CONTENT_LEFT_PAD + layer.start * pps
            lw = layer.duration * pps
            scroll_x = max(0, int(lx_abs - 200))

            # Left handle
            left_pos = QPointF(lx_abs - scroll_x + 2.0, hit_y)
            self.assertEqual(timeline._hit_test_edge(left_pos, scroll_x), ("left", layer.id))

            # Body
            body_pos = QPointF(lx_abs - scroll_x + lw * 0.5, hit_y)
            self.assertEqual(timeline._hit_test_edge(body_pos, scroll_x), ("body", layer.id))
            self.assertEqual(timeline._hit_test_layer(body_pos, scroll_x), layer.id)

            # Right handle
            right_pos = QPointF(lx_abs - scroll_x + lw - 2.0, hit_y)
            self.assertEqual(timeline._hit_test_edge(right_pos, scroll_x), ("right", layer.id))

            # Gap after cue (before next cue at +2.0s)
            gap_x = timeline.CONTENT_LEFT_PAD + (layer.end + 0.25) * pps - scroll_x
            gap_pos = QPointF(gap_x, hit_y)
            self.assertEqual(timeline._hit_test_edge(gap_pos, scroll_x), (None, ""))
            self.assertEqual(timeline._hit_test_layer(gap_pos, scroll_x), "")

    def test_incremental_horizontal_drag_updates_cache_without_sorting_and_clamps_neighbors(self):
        timeline = self.timeline
        # Create cues on row 0 (with a gap around [2.0, 5.0]) and an overlapping cue on row 1
        segments = [
            {"start": 0.0, "end": 1.5, "text": "Prev", "row_index": 0},
            {"start": 2.0, "end": 3.0, "text": "Target", "row_index": 0},
            {"start": 2.4, "end": 4.0, "text": "Row1Overlap", "row_index": 1},
            {"start": 5.0, "end": 6.5, "text": "Next", "row_index": 0},
        ]
        timeline.set_segments(segments)
        timeline.set_duration_ms(10000)

        track = next(t for t in timeline._timeline.tracks if timeline._is_subtitle_track(t))
        target_layer = track.layers[1]
        entry = timeline._track_overlap_layout(track)
        orig_sorted_layers = entry[2]
        orig_sorted_starts = entry[3]

        track_y = timeline.RULER_HEIGHT
        for t in timeline._timeline.tracks:
            if not timeline.is_track_shown_on_timeline(t):
                continue
            if t is track:
                break
            track_y += timeline._track_heights.get(t.id, timeline.TRACK_DEFAULT_H)

        pps = timeline.pixels_per_second
        press_x = timeline.CONTENT_LEFT_PAD + 2.5 * pps
        press_y = float(track_y + 16)
        press_ev = QMouseEvent(
            QEvent.Type.MouseButtonPress,
            QPointF(press_x, press_y),
            QPointF(press_x, press_y),
            Qt.MouseButton.LeftButton,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
        )
        timeline.mousePressEvent(press_ev)
        self.assertIsNotNone(timeline._drag_state)
        self.assertEqual(timeline._drag_state["layer_id"], target_layer.id)
        self.assertAlmostEqual(timeline._drag_state["prev_end"], 1.5, places=3)
        self.assertAlmostEqual(timeline._drag_state["next_start"], 5.0, places=3)

        # Drag right across Row1Overlap's start (2.4s) without calling sorted()
        with patch.object(timeline_mod, "sorted", side_effect=AssertionError("sorted() should not be called"), create=True):
            for dx_sec in (0.2, 0.6, 1.0, 1.5):
                move_x = press_x + dx_sec * pps
                move_ev = QMouseEvent(
                    QEvent.Type.MouseMove,
                    QPointF(move_x, press_y),
                    QPointF(move_x, press_y),
                    Qt.MouseButton.NoButton,
                    Qt.MouseButton.LeftButton,
                    Qt.KeyboardModifier.NoModifier,
                )
                timeline.mouseMoveEvent(move_ev)

        updated_entry = timeline._overlap_layout_cache[track.id]
        self.assertIs(updated_entry[2], orig_sorted_layers)
        self.assertIs(updated_entry[3], orig_sorted_starts)
        self.assertEqual(orig_sorted_starts, [float(l.start) for l in orig_sorted_layers])
        self.assertEqual(orig_sorted_starts, list(sorted(orig_sorted_starts)))
        prefix = updated_entry[4]
        for i in range(1, len(prefix)):
            self.assertGreaterEqual(prefix[i], prefix[i - 1])

        # Pushing far right clamps cleanly at Next's start (5.0 - duration(1.0) = 4.0)
        far_right_x = press_x + 4.0 * pps
        timeline.mouseMoveEvent(
            QMouseEvent(
                QEvent.Type.MouseMove,
                QPointF(far_right_x, press_y),
                QPointF(far_right_x, press_y),
                Qt.MouseButton.NoButton,
                Qt.MouseButton.LeftButton,
                Qt.KeyboardModifier.NoModifier,
            )
        )
        self.assertAlmostEqual(target_layer.start, 4.0, places=3)
        self.assertAlmostEqual(target_layer.end, 5.0, places=3)

        # Pushing far left clamps cleanly at Prev's end (1.5)
        far_left_x = press_x - 3.0 * pps
        timeline.mouseMoveEvent(
            QMouseEvent(
                QEvent.Type.MouseMove,
                QPointF(far_left_x, press_y),
                QPointF(far_left_x, press_y),
                Qt.MouseButton.NoButton,
                Qt.MouseButton.LeftButton,
                Qt.KeyboardModifier.NoModifier,
            )
        )
        self.assertAlmostEqual(target_layer.start, 1.5, places=3)
        self.assertAlmostEqual(target_layer.end, 2.5, places=3)

        timeline.mouseReleaseEvent(
            QMouseEvent(
                QEvent.Type.MouseButtonRelease,
                QPointF(far_left_x, press_y),
                QPointF(far_left_x, press_y),
                Qt.MouseButton.LeftButton,
                Qt.MouseButton.NoButton,
                Qt.KeyboardModifier.NoModifier,
            )
        )

    def test_draw_track_layers_computes_voice_status_once_per_visible_bar(self):
        timeline = self.timeline
        segments = [{"start": i * 1.5, "end": i * 1.5 + 1.0, "text": f"Seg {i}"} for i in range(5)]
        timeline.set_segments(segments)
        timeline.set_duration_ms(20000)

        track = next(t for t in timeline._timeline.tracks if timeline._is_subtitle_track(t))
        canvas = QPixmap(800, 120)
        painter = QPainter(canvas)
        with patch.object(
            timeline_mod,
            "layer_voice_timing_status",
            wraps=timeline_mod.layer_voice_timing_status,
        ) as mock_status:
            timeline._draw_track_layers(painter, track, 0, 30, 60)
        painter.end()

        self.assertEqual(mock_status.call_count, 5)

    def test_compute_warp_timeline_spans_cached_and_invalidated(self):
        timeline = self.timeline
        timeline.set_duration_ms(20000)
        warps = [{"id": "w1", "type": "freeze", "time": 3.0, "duration": 1.0, "speed": 1.0}]
        timeline.set_video_time_warps(warps)

        from app.services.time_warp_service import TimeWarpService

        with patch.object(TimeWarpService, "compile_plan", wraps=TimeWarpService.compile_plan) as mock_compile:
            spans1 = timeline.compute_warp_timeline_spans()
            spans2 = timeline.compute_warp_timeline_spans()
            self.assertEqual(spans1, spans2)
            self.assertEqual(mock_compile.call_count, 1)

            timeline.set_video_time_warps([{"id": "w2", "type": "freeze", "time": 5.0, "duration": 1.5, "speed": 1.0}])
            timeline.compute_warp_timeline_spans()
            self.assertEqual(mock_compile.call_count, 2)

            timeline.set_duration_ms(25000)
            timeline.compute_warp_timeline_spans()
            self.assertEqual(mock_compile.call_count, 3)


if __name__ == "__main__":
    unittest.main()
