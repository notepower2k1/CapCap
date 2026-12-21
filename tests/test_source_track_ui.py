import os
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
for folder in (ROOT, ROOT / "app", ROOT / "ui", ROOT / "tests"):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))

from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QColor, QPainter, QPixmap
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from app.layers.audio import AudioLayer
from app.layers.base import LayerType
from app.layers.timeline import Track
from ui.views.editor.timeline import EditorTimeline
from ui.views.editor.track_labels import TrackLabelBar


class SourceTrackUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.timeline = EditorTimeline()
        self.timeline.resize(900, 350)
        self.timeline.set_video_source("original.mp4", 8)
        self.timeline.pixels_per_second = 100
        self.timeline.show()
        self.app.processEvents()
        self.addCleanup(self.timeline.close)
        self.video, self.audio = self.timeline._timeline.tracks

    def _point(self, seconds, track):
        index = self.timeline._timeline.tracks.index(track)
        y = self.timeline.RULER_HEIGHT + 15 + sum(
            self.timeline._track_heights[item.id] for item in self.timeline._timeline.tracks[:index]
        )
        x = self.timeline.CONTENT_LEFT_PAD + round(seconds * self.timeline.pixels_per_second)
        return QPoint(x, y)

    def test_refresh_keeps_source_clips_and_music_duration(self):
        clip = self.video.layers[0]
        clip.start, clip.end = 2, 4
        clip.metadata["source_start"] = 5.0
        self.timeline.source_tracks_edited = True
        self.audio.layers.clear()
        music = AudioLayer(start=1, end=3)
        self.timeline._timeline.tracks.append(Track(name="A2 Music", type=LayerType.AUDIO, layers=[music]))

        self.timeline.set_segments([{"start": 9, "end": 10, "text": "Subtitle"}])
        self.timeline.set_duration_ms(11000)
        self.timeline.set_video_source("original.mp4", 8)

        self.assertIs(self.video.layers[0], clip)
        self.assertEqual((clip.start, clip.end, clip.metadata["source_start"]), (2, 4, 5.0))
        self.assertEqual(self.audio.layers, [])
        self.assertEqual((music.start, music.end), (1, 3))

    def test_drag_from_source_edge_emits_move_only_on_release(self):
        viewport = self.timeline.viewport()
        clip = self.video.layers[0]
        moved, trimmed = [], []
        self.timeline.sourceMoveRequested.connect(lambda *args: moved.append(args))
        self.timeline.layerTimingChanged.connect(lambda *args: trimmed.append(args))
        QTest.mousePress(viewport, Qt.LeftButton, pos=self._point(0.01, self.video))
        QTest.mouseMove(viewport, self._point(1.01, self.video))
        self.assertEqual(moved, [])
        self.assertEqual((clip.start, clip.end), (0, 8))
        QTest.mouseRelease(viewport, Qt.LeftButton, pos=self._point(1.01, self.video))

        self.assertEqual(moved, [(clip.id, 1.0)])
        self.assertEqual(trimmed, [])
        self.assertEqual(self.timeline._selected_layer_id, clip.id)

    def test_warped_clip_hit_and_move_use_source_seconds(self):
        self.timeline.source_tracks_edited = True
        clip = self.audio.layers[0]
        clip.start, clip.end = 3, 4
        self.timeline.set_video_time_warps([{"type": "freeze", "time": 2, "duration": 2}])
        viewport = self.timeline.viewport()
        moved = []
        self.timeline.sourceMoveRequested.connect(lambda *args: moved.append(args))
        QTest.mousePress(viewport, Qt.LeftButton, pos=self._point(5.2, self.audio))
        QTest.mouseMove(viewport, self._point(6.2, self.audio))
        QTest.mouseRelease(viewport, Qt.LeftButton, pos=self._point(6.2, self.audio))
        self.assertEqual(moved, [(clip.id, 4.0)])

    def test_locked_source_and_playback_do_not_start_a_drag(self):
        clip = self.video.layers[0]
        viewport = self.timeline.viewport()
        moved = []
        self.timeline.sourceMoveRequested.connect(lambda *args: moved.append(args))
        for track_locked, clip_locked, playing in [(True, False, False), (False, True, False), (False, False, True)]:
            self.video.locked, clip.locked = track_locked, clip_locked
            self.timeline.set_playing(playing)
            QTest.mousePress(viewport, Qt.LeftButton, pos=self._point(0.5, self.video))
            QTest.mouseMove(viewport, self._point(1.5, self.video))
            QTest.mouseRelease(viewport, Qt.LeftButton, pos=self._point(1.5, self.video))
        self.assertEqual(moved, [])

    def test_ctrl_click_toggles_selection_and_normal_click_replaces_it(self):
        viewport = self.timeline.viewport()
        video_id, audio_id = self.video.layers[0].id, self.audio.layers[0].id
        QTest.mouseClick(viewport, Qt.LeftButton, pos=self._point(0.5, self.video))
        QTest.mouseClick(viewport, Qt.LeftButton, Qt.ControlModifier, self._point(0.5, self.audio))
        self.assertEqual(self.timeline._selected_layer_ids, {video_id, audio_id})
        QTest.mouseClick(viewport, Qt.LeftButton, Qt.ControlModifier, self._point(0.5, self.audio))
        self.assertEqual(self.timeline._selected_layer_ids, {video_id})
        QTest.mouseClick(viewport, Qt.LeftButton, pos=self._point(0.5, self.audio))
        self.assertEqual(self.timeline._selected_layer_ids, {audio_id})

    def test_source_offset_changes_thumbnail_and_waveform_cache(self):
        red, blue = QPixmap(30, 30), QPixmap(30, 30)
        red.fill(QColor("red"))
        blue.fill(QColor("blue"))
        self.timeline.set_video_thumbnails([(0.0, red), (2.0, blue)])
        self.timeline.set_waveform_data([0.0, 0.0, 1.0, 1.0], 4.0)

        def draw(source_start):
            target = QPixmap(220, 90)
            target.fill(QColor("black"))
            painter = QPainter(target)
            self.timeline._draw_video_thumbnails(painter, 25, 0, 100, 40, 220, source_start=source_start)
            self.timeline._draw_waveform(painter, 25, 45, 100, 40, 220, source_start=source_start)
            painter.end()
            return target.toImage()

        first, later = draw(0.0), draw(2.0)
        self.assertEqual(first.pixelColor(50, 15), QColor("red"))
        self.assertEqual(later.pixelColor(50, 15), QColor("blue"))
        self.assertEqual(later.pixelColor(150, 15), QColor("black"))
        self.assertEqual(first.pixelColor(51, 60), QColor("black"))
        self.assertNotEqual(later.pixelColor(51, 60), QColor("black"))

    def test_prefetch_requests_moved_clip_source_intervals(self):
        from ui.main_window import VideoTranslatorGUI

        self.timeline.source_tracks_edited = True
        self.timeline._base_video_duration = 60
        self.timeline.set_duration_ms(60000)
        self.timeline.set_video_time_warps([{"type": "freeze", "time": 2, "duration": 2}])
        for track, offset in [(self.video, 40), (self.audio, 30)]:
            clip = track.layers[0]
            clip.start, clip.end = 3, 5
            clip.metadata["source_start"] = offset
        self.timeline.visible_time_range = lambda: (5.5, 6.5, 100)
        gui = SimpleNamespace(timeline=self.timeline, _timeline_thumbnail_request_signature=lambda: "source")

        self.assertEqual(self.timeline.visible_source_ranges("V1 Video"), [(40.5, 41.5)])
        self.assertEqual(self.timeline.visible_waveform_source_range(), (30.5, 31.5))
        start, end, _ = VideoTranslatorGUI._compute_viewport_waveform_window(gui)
        self.assertLessEqual(start, 30.5)
        self.assertGreaterEqual(end, 31.5)
        timestamps, _ = VideoTranslatorGUI._compute_viewport_thumbnail_timestamps(gui)
        self.assertEqual(timestamps, [40.0, 41.0, 42.0])

    def test_link_control_toggles_and_disables_during_playback(self):
        bar = TrackLabelBar()
        bar.resize(188, 250)
        bar.set_tracks(["V1 Video", "A1 Audio"], [80, 80])
        bar.show()
        self.addCleanup(bar.close)
        changes = []
        bar.sourceLinkToggled.connect(changes.append)
        bar.sourceLinkToggled.connect(bar.set_source_linked)
        point = bar._source_link_rect().center().toPoint()
        self.assertEqual(point.y(), bar.RULER_HEIGHT + 80)
        self.assertLess(point.x(), bar.width())
        self.assertTrue(all(icon.isValid() for icon in bar._source_link_icons.values()))
        QTest.mouseClick(bar, Qt.LeftButton, pos=point)
        QTest.mouseClick(bar, Qt.LeftButton, pos=point)
        bar.set_tracks(["V1 Video", "A1 Audio"], [36, 36])
        point = bar._source_link_rect().center().toPoint()
        self.assertEqual(point.y(), bar.RULER_HEIGHT + 36)
        bar.set_controls_enabled(False)
        QTest.mouseClick(bar, Qt.LeftButton, pos=point)
        self.assertEqual(changes, [False, True])
