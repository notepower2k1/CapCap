"""Large-project layout, cache invalidation and narrow-update regressions."""
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
for folder in (ROOT, ROOT / "app", ROOT / "ui"):
    sys.path.insert(0, str(folder))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtWidgets import QApplication
from PySide6.QtTest import QSignalSpy
from PySide6.QtGui import QPainter, QPixmap
from app.layers.base import LayerType
from app.layers.timeline import Track
from ui.views.editor.timeline import EditorTimeline


class TimelineRefreshTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.timeline = EditorTimeline()
        self.rows = [dict(start=i * 2., end=i * 2. + 1.8, text=f"Cue {i}") for i in range(1000)]
        self.timeline.set_segments(self.rows)

    def tearDown(self):
        self.timeline.close()
        self.timeline.deleteLater()
        self.app.processEvents()

    def test_batch_computes_one_layout_and_paint_reuses_it(self):
        timeline = self.timeline
        events = QSignalSpy(timeline.layoutChanged)
        with patch.object(timeline, "_compute_overlap_rows", wraps=timeline._compute_overlap_rows) as overlap:
            with timeline.batch_update():
                timeline.set_segments(self.rows)
                with timeline.batch_update():
                    timeline.set_video_time_warps([dict(type="freeze", time=5., duration=1.)])
                    timeline._redraw()
            self.assertEqual(events.count(), 1)
            self.assertEqual(overlap.call_count, 1)
            track = next(track for track in timeline._timeline.tracks if track.name == "TS1")
            pixmap = QPixmap(800, 200)
            painter = QPainter(pixmap)
            timeline._draw_track_layers(painter, track, 0, 30, 80)
            painter.end()
            self.assertEqual(overlap.call_count, 1)

    def test_batch_exception_releases_pending_layout(self):
        timeline = self.timeline
        events = QSignalSpy(timeline.layoutChanged)
        with self.assertRaises(ValueError):
            with timeline.batch_update():
                timeline.set_segments(self.rows[:3])
                raise ValueError("interrupted update")
        self.assertEqual(events.count(), 1)
        self.assertEqual(timeline._batch_depth, 0)
        timeline.set_segments(self.rows[:2])
        self.assertEqual(events.count(), 2)

    def test_warps_preserve_cue_layout_and_detect_in_place_input_change(self):
        timeline = self.timeline
        track = next(track for track in timeline._timeline.tracks if track.name == "TS1")
        cached = timeline._overlap_layout_cache[track.id]
        events = QSignalSpy(timeline.layoutChanged)
        warps = [dict(type="freeze", time=5., duration=1.)]
        timeline.set_video_time_warps(warps)
        timeline.set_video_time_warps(warps)
        warps[0]["duration"] = 2.
        timeline.set_video_time_warps(warps)
        self.assertEqual(events.count(), 0)
        self.assertIs(timeline._overlap_layout_cache[track.id], cached)
        self.assertEqual(timeline.get_video_time_warps()[0]["duration"], 2.)

    def test_blur_height_tracks_peak_concurrency_not_window_count(self):
        from app.layers.blur import BlurLayer
        timeline = self.timeline
        clips = [BlurLayer(start=i, end=i+1) for i in range(300)]
        track = Track(name="B1", type=LayerType.BLUR, layers=list(reversed(clips)))
        timeline._timeline.tracks.append(track)
        timeline._redraw()
        self.assertEqual(timeline._track_heights[track.id], timeline.CHILD_TRACK_H)
        extra = BlurLayer(start=10.5, end=11.5)
        track.layers.append(extra)
        timeline.redraw_track(track)
        rows = timeline._track_overlap_layout(track)[0]
        self.assertEqual(timeline._track_heights[track.id], 2 * timeline.CHILD_TRACK_H)
        for i in (10, 11):
            self.assertNotEqual(rows[extra.id], rows[clips[i].id])
        extra.start, extra.end = 300, 301
        timeline.redraw_track(track)
        self.assertEqual(timeline._track_heights[track.id], timeline.CHILD_TRACK_H)

    def test_overlay_rows_follow_time_and_hit_testing(self):
        from PySide6.QtCore import QPointF
        from app.layers.image import ImageLayer
        from app.layers.mask import MaskLayer
        from app.layers.text import TextLayer
        timeline = self.timeline
        timeline.pixels_per_second = 100
        for name, cls in (("L1 Logo", ImageLayer), ("M1", MaskLayer), ("T1 Text", TextLayer)):
            with self.subTest(name=name):
                a, b = cls(start=0, end=2), cls(start=2, end=4)
                track = Track(name=name, type=a.type, layers=[b, a])
                timeline._timeline.tracks[:] = [track]
                timeline._redraw()
                height = timeline.CHILD_TRACK_H
                self.assertEqual(timeline._track_heights[track.id], height)
                x = timeline.CONTENT_LEFT_PAD + 150
                y = timeline.RULER_HEIGHT + height / 2
                b.start = timeline._clamp_layer_move(track, b, 1, 3)
                b.end = b.start + 2
                timeline.redraw_track(track)
                self.assertEqual(timeline._track_heights[track.id], 2 * height)
                self.assertEqual(timeline._hit_test_layer(QPointF(x, y), 0), a.id)
                self.assertEqual(timeline._hit_test_layer(QPointF(x, y + height), 0), b.id)
                b.start = timeline._clamp_layer_resize(track, b, "left", 2)
                timeline.redraw_track(track)
                self.assertEqual(timeline._track_heights[track.id], height)
                self.assertEqual(timeline._hit_test_layer(QPointF(x + 100, y), 0), b.id)
                self.assertEqual([item.id for item in track.layers], [b.id, a.id])

    def test_overlay_layout_and_appearance_updates_keep_subtitle_geometry(self):
        from app.layers.blur import BlurLayer
        timeline = self.timeline
        blur = Track(name="B1", type=LayerType.BLUR, layers=[BlurLayer(start=0., end=5.)])
        timeline._timeline.tracks.append(blur)
        timeline._redraw()
        subtitle = next(track for track in timeline._timeline.tracks if track.name == "TS1")
        cached = timeline._overlap_layout_cache[subtitle.id]
        with patch.object(timeline, "_compute_overlap_rows", wraps=timeline._compute_overlap_rows) as overlap:
            blur.layers[0].end = 10.
            timeline.redraw_track(blur)
            subtitle.locked = True
            timeline.refresh_track_appearance()
            self.assertEqual(overlap.call_count, 0)
            self.assertIs(timeline._overlap_layout_cache[subtitle.id], cached)

    def test_drag_reuses_static_pixels_and_compacts_only_blur_on_release(self):
        from app.layers.blur import BlurLayer
        from PySide6.QtCore import Qt, QPointF, QEvent
        from PySide6.QtGui import QMouseEvent
        timeline = self.timeline
        timeline.resize(800, 500)
        timeline.pixels_per_second = 100
        a, b = BlurLayer(start=0, end=2), BlurLayer(start=3, end=4)
        blur = Track(name="B1", type=LayerType.BLUR, layers=[a, b])
        timeline._timeline.tracks.append(blur)
        timeline._redraw()
        timeline.show()
        self.app.processEvents()
        main = next(t for t in timeline._timeline.tracks if t.name == "TS1")
        cached = timeline._track_overlap_layout(main)
        timeline._drag_state = dict(type="resize_left", track_id=blur.id, layer_id=b.id,
                                    layer=b, track=blur, start_time=3., end_time=4., row_index=0)
        with patch.object(timeline, "_paint_static_content", wraps=timeline._paint_static_content) as paint:
            for px in (250, 200, 150):
                pos = QPointF(timeline.CONTENT_LEFT_PAD + px, 90)
                timeline.mouseMoveEvent(QMouseEvent(QEvent.MouseMove, pos, pos, Qt.NoButton, Qt.LeftButton, Qt.NoModifier))
                timeline.viewport().repaint()
            self.assertEqual(paint.call_count, 1)
        self.assertEqual(timeline._track_heights[blur.id], timeline.CHILD_TRACK_H)
        timeline.mouseReleaseEvent(QMouseEvent(QEvent.MouseButtonRelease, pos, pos, Qt.LeftButton, Qt.NoButton, Qt.NoModifier))
        self.assertEqual(timeline._track_heights[blur.id], timeline.CHILD_TRACK_H * 2)
        self.assertIs(timeline._track_overlap_layout(main), cached)

    def test_click_without_movement_does_not_create_an_undo_or_commit(self):
        from PySide6.QtCore import Qt, QPointF, QEvent
        from PySide6.QtGui import QMouseEvent
        timeline = self.timeline
        layer = next(t for t in timeline._timeline.tracks if t.name == "TS1").layers[0]
        started = QSignalSpy(timeline.segmentTimingEditStarted)
        committed = QSignalSpy(timeline.segmentTimingChanged)
        pos = QPointF(timeline.CONTENT_LEFT_PAD + 10, 50)
        for move in (False, True):
            with patch.object(timeline, "_hit_test_edge", return_value=("body", layer.id)):
                timeline.mousePressEvent(QMouseEvent(QEvent.MouseButtonPress, pos, pos, Qt.LeftButton, Qt.LeftButton, Qt.NoModifier))
            if move:
                layer.start, layer.end = .1, 1.9
            timeline.mouseReleaseEvent(QMouseEvent(QEvent.MouseButtonRelease, pos, pos, Qt.LeftButton, Qt.NoButton, Qt.NoModifier))
            self.assertEqual(started.count(), int(move))
            self.assertEqual(committed.count(), int(move))
        self.assertEqual(started.at(0), [0, 0., 1.8])
        self.assertEqual(committed.at(0), [0, .1, 1.9])

    def test_timing_edit_keeps_voice_and_other_layer_objects(self):
        timeline = self.timeline
        track = next(t for t in timeline._timeline.tracks if t.name == "TS1")
        layer, other = track.layers[200:202]
        layer.audio_path = "voice.wav"
        layer.metadata.update(_audio_end=402.2, _tts_dirty=True)
        self.rows[200].update(start=400.5, end=401.5, tts_group_start=400.5, tts_group_end=401.5)
        self.assertTrue(timeline.update_segment_timing(200, self.rows))
        self.assertIs(track.layers[201], other)
        self.assertIs(track.layers[200], layer)
        self.assertEqual(layer.metadata["_seg_dict"]["tts_group_start"], 400.5)
        self.assertEqual(layer.metadata["_audio_end"], 402.2)
        self.assertTrue(layer.metadata["_tts_dirty"])
        self.assertEqual(layer.audio_path, "voice.wav")
        self.assertFalse(timeline.update_segment_timing(200, self.rows[:-1]))

    def test_text_only_edit_preserves_identity_layout_and_tts_dirty_flag(self):
        timeline = self.timeline
        track = next(track for track in timeline._timeline.tracks if track.name == "TS1")
        layer = track.layers[200]
        cached = timeline._overlap_layout_cache[track.id]
        events = QSignalSpy(timeline.layoutChanged)
        self.assertTrue(timeline.update_subtitle_segment(200, dict(self.rows[200], text="Updated", _tts_dirty=True)))
        self.assertIs(track.layers[200], layer)
        self.assertEqual(layer.text, "Updated")

        self.assertEqual(layer.dub_text, "Updated")
        self.assertTrue(layer.metadata["_tts_dirty"])
        self.assertEqual(events.count(), 0)
        self.assertIs(timeline._overlap_layout_cache[track.id], cached)
        self.assertFalse(timeline.update_subtitle_segment(200, dict(self.rows[200], start=399., text="Timing changed")))
        self.assertEqual(layer.text, "Updated")

    def test_audio_overflow_rebuilds_overlap_height_after_explicit_geometry_refresh(self):
        timeline = self.timeline
        track = next(track for track in timeline._timeline.tracks if track.name == "TS1")
        self.assertEqual(timeline._track_heights[track.id], timeline.CHILD_TRACK_H)
        track.layers[0].metadata["_audio_end"] = 3.8
        timeline._rebuild_track_heights()
        self.assertEqual(timeline._track_heights[track.id], 2 * timeline.CHILD_TRACK_H)

    def test_repeated_active_cue_and_same_playhead_pixel_skip_work(self):
        timeline = self.timeline
        timeline.set_active_segment_index(200)
        class Indices(dict):
            def items(self):
                raise AssertionError("Repeated cue should not rescan all indices")
        timeline._segment_indices = Indices(timeline._segment_indices)
        timeline.set_active_segment_index(200)
        timeline._segment_indices = dict(timeline._segment_indices)
        # A manual-selection change must invalidate the quick return.
        timeline._manual_subtitle_selection = True
        timeline.set_active_segment_index(0)
        selected = timeline._selected_layer_id
        timeline._manual_subtitle_selection = False
        timeline.set_active_segment_index(0)
        self.assertNotEqual(timeline._selected_layer_id, selected)
        with patch.object(timeline.viewport(), "update") as update:
            timeline.set_playhead(1.)
            update.reset_mock()
            timeline.set_playhead(1.001)
            self.assertEqual(update.call_count, 0)
            timeline.set_playhead(1.1)
            self.assertEqual(update.call_count, 1)

    def test_paint_skips_tracks_outside_vertical_viewport(self):
        timeline = self.timeline
        timeline._timeline.tracks = [Track(name=f"Track {i}", type=LayerType.AUDIO, height=56) for i in range(100)]
        timeline._redraw()
        timeline.resize(800, 220)
        timeline.show()
        self.app.processEvents()
        with patch.object(timeline, "_draw_track_layers", wraps=timeline._draw_track_layers) as draw:
            timeline._invalidate_viewport_cache()
            timeline.viewport().repaint()
            self.assertLess(draw.call_count, 10)
            self.assertGreater(draw.call_count, 0)
            draw.reset_mock()
            timeline.verticalScrollBar().setValue(timeline.verticalScrollBar().maximum())
            timeline.viewport().repaint()
            drawn = [call.args[1] for call in draw.call_args_list]
            self.assertIn(timeline._timeline.tracks[-1], drawn)
            self.assertNotIn(timeline._timeline.tracks[0], drawn)

    def test_non_overlap_blur_track_uses_viewport_culling_and_skips_voice_timing(self):
        from app.layers.blur import BlurLayer
        timeline = self.timeline
        timeline.resize(800, 300)
        timeline.pixels_per_second = 100
        clips = [BlurLayer(start=float(i), end=float(i) + 0.8) for i in range(500)]
        track = Track(name="B1", type=LayerType.BLUR, layers=clips)
        timeline._timeline.tracks.append(track)
        timeline._redraw()

        visible_start = timeline._visible_layers_for_non_overlap_track(track, 0, 800)
        self.assertGreater(len(visible_start), 0)
        self.assertLess(len(visible_start), 20)
        self.assertIn(track.id, timeline._track_viewport_index_cache)

        visible_mid = timeline._visible_layers_for_non_overlap_track(track, 20000, 800)
        self.assertGreater(len(visible_mid), 0)
        self.assertLess(len(visible_mid), 20)
        self.assertTrue(all(195.0 <= layer.start <= 210.0 for layer in visible_mid))

        timeline.redraw_track(track)
        self.assertNotIn(track.id, timeline._track_viewport_index_cache)

        pixmap = QPixmap(800, 200)
        painter = QPainter(pixmap)
        try:
            with patch("ui.views.editor.timeline.layer_voice_timing_status") as mock_voice:
                timeline._draw_track_layers(painter, track, 0, 30, 80)
                self.assertEqual(mock_voice.call_count, 0)

            non_overlap_track = Track(name="V2", type=LayerType.VIDEO, layers=clips)
            with patch.object(
                timeline,
                "_visible_layers_for_non_overlap_track",
                wraps=timeline._visible_layers_for_non_overlap_track,
            ) as cull_spy, patch("ui.views.editor.timeline.layer_voice_timing_status") as mock_voice:
                timeline._draw_track_layers(painter, non_overlap_track, 20000, 30, 80)
                self.assertEqual(cull_spy.call_count, 1)
                self.assertEqual(mock_voice.call_count, 0)
        finally:
            painter.end()

    def test_text_renderer_layout_cache_isolates_returned_rect(self):
        from PySide6.QtCore import QRectF
        from app.layers.text_renderer import layout_text_layer

        item = {
            "text": "Hello World",
            "font_name": "Arial",
            "font_size": 48,
            "x": 0.5,
            "y": 0.5,
        }
        first = layout_text_layer(item, 1280, 720)
        expected_rect = QRectF(first.rect)
        first.rect.translate(120.0, 80.0)
        second = layout_text_layer(item, 1280, 720)
        self.assertEqual(second.rect, expected_rect)
        self.assertNotEqual(first.rect, second.rect)


if __name__ == "__main__":
    unittest.main()
