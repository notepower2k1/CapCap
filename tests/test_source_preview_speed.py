import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
for folder in (ROOT, ROOT / "app", ROOT / "ui", ROOT / "tests"):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))

from PySide6.QtGui import QColor, QPainter, QPixmap
from PySide6.QtWidgets import QApplication

from ui.controllers.source_edits import SourceEdits
from ui.performance_editor import PerformanceEditor
from ui.views.editor.timeline import EditorTimeline


class _DummyStatusBar:
    def __init__(self):
        self.messages = []
        self.cleared = 0

    def showMessage(self, text, *_args):
        self.messages.append(text)

    def clearMessage(self):
        self.cleared += 1


class _DummyGui:
    def __init__(self, source_path, temp_dir):
        self.performance_mode = False
        self.video_path_edit = SimpleNamespace(text=lambda: source_path)
        self.media_player = SimpleNamespace(
            backend_name="mpv",
            _native_audio_active=True,
            _native_audio_initializing=False,
            _native_audio_engine=object(),
        )
        self._status_bar = _DummyStatusBar()
        self.logs = []
        self.last_preview_video_path = "stale"
        self.applied = 0
        self._temp_dir = temp_dir

    def statusBar(self):
        return self._status_bar

    def get_project_temp_dir(self, _name):
        return self._temp_dir

    def log(self, message):
        self.logs.append(message)

    def _apply_preview_audio_track_selection(self):
        self.applied += 1


class _DummyThreadPool:
    def __init__(self):
        self.started = []

    def start(self, runnable):
        self.started.append(runnable)


class SourcePreviewSpeedTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.source = Path(self.tmp.name) / "video.mp4"
        self.source.write_bytes(b"mock")
        self.timeline = EditorTimeline()
        self.timeline.resize(900, 350)
        self.timeline.set_video_source("original.mp4", 20)
        self.timeline.pixels_per_second = 100
        self.addCleanup(self.timeline.close)
        self.video, self.audio = self.timeline._timeline.tracks

    def _make_source_edits(self, plan):
        gui = _DummyGui(str(self.source), self.tmp.name)
        edits = SourceEdits.__new__(SourceEdits)
        edits.gui = gui
        edits._plan = plan
        edits._generation = 1
        edits._backend_wait = 0
        edits._running = False
        edits._pending = False
        edits.proxy = ""
        edits.audio_proxy = ""
        edits.edl_uri = ""
        edits.direct_preview = False
        edits._timer = SimpleNamespace(start=lambda _ms: None, stop=lambda: None)
        return edits, gui

    def test_a1_only_speed_uses_ffmpeg_proxy_fallback(self):
        plan = {
            "duration": 10.0,
            "video": [{"start": 0.0, "end": 10.0, "source_start": 0.0}],
            "audio": [{"start": 0.0, "end": 10.0, "source_start": 0.0, "speed": 1.5}],
        }
        edits, gui = self._make_source_edits(plan)
        pool = _DummyThreadPool()
        with patch("ui.controllers.source_edits.QThreadPool.globalInstance", return_value=pool), \
                patch("app.services.source_render.build_mpv_edl", side_effect=AssertionError("should not build EDL")):
            edits._prepare()

        self.assertFalse(edits.direct_preview)
        self.assertEqual(edits.edl_uri, "")
        self.assertTrue(edits._running)
        self.assertEqual(len(pool.started), 1)
        self.assertEqual(gui.applied, 0)
        self.assertTrue(any("Direct audio speed preview unavailable" in m for m in gui.logs))

    def test_v1_cut_with_a1_speed_uses_ffmpeg_proxy_fallback(self):
        plan = {
            "duration": 10.0,
            "video": [{"start": 2.0, "end": 10.0, "source_start": 0.0}],
            "audio": [{"start": 0.0, "end": 5.0, "source_start": 0.0, "speed": 0.75}],
        }
        edits, gui = self._make_source_edits(plan)
        pool = _DummyThreadPool()
        with patch("ui.controllers.source_edits.QThreadPool.globalInstance", return_value=pool), \
                patch("app.services.source_render.build_mpv_edl", side_effect=AssertionError("should not build EDL")):
            edits._prepare()

        self.assertFalse(edits.direct_preview)
        self.assertEqual(len(pool.started), 1)
        self.assertEqual(gui.applied, 0)

    def test_normal_speed_direct_edl_preserved(self):
        plan = {
            "duration": 10.0,
            "video": [{"start": 2.0, "end": 10.0, "source_start": 0.0}],
            "audio": [{"start": 2.0, "end": 10.0, "source_start": 0.0}],
        }
        edits, gui = self._make_source_edits(plan)
        pool = _DummyThreadPool()
        with patch("ui.controllers.source_edits.QThreadPool.globalInstance", return_value=pool), \
                patch("app.services.source_render.build_mpv_edl", return_value="edl://ok") as build_edl:
            edits._prepare()

        build_edl.assert_called_once()
        self.assertTrue(edits.direct_preview)
        self.assertEqual(edits.edl_uri, "edl://ok")
        self.assertEqual(len(pool.started), 0)
        self.assertEqual(gui.applied, 1)

    def test_normal_speed_a1_only_direct_preview_preserved(self):
        plan = {
            "duration": 10.0,
            "video": [{"start": 0.0, "end": 10.0, "source_start": 0.0}],
            "audio": [{"start": 2.0, "end": 10.0, "source_start": 0.0}],
        }
        edits, gui = self._make_source_edits(plan)
        pool = _DummyThreadPool()
        with patch("ui.controllers.source_edits.QThreadPool.globalInstance", return_value=pool):
            edits._prepare()

        self.assertTrue(edits.direct_preview)
        self.assertEqual(edits.edl_uri, "")
        self.assertEqual(len(pool.started), 0)
        self.assertEqual(gui.applied, 1)

    def test_performance_editor_still_frame_uses_clip_speed(self):
        class _FakeWorker:
            created = []

            def __init__(self, source, output, seconds, parent=None):
                self.source = source
                self.output = output
                self.seconds = seconds
                self.ready = SimpleNamespace(connect=lambda fn: None)
                self.__class__.created.append(seconds)

            def isRunning(self):
                return False

            def start(self):
                pass

        cases = [
            ({"start": 3.0, "end": 7.0, "source_start": 10.0, "speed": 2.0}, 4.5, 13.0),
            ({"start": 1.0, "end": 5.0, "source_start": 2.0, "speed": 0.5}, 3.0, 3.0),
            ({"start": 2.0, "end": 6.0, "source_start": 4.0}, 3.5, 5.5),
            ({"start": 2.0, "end": 6.0, "source_start": 4.0, "speed": 2.0}, 1.0, 0),
        ]
        for clip, requested, expected in cases:
            _FakeWorker.created.clear()
            editor = PerformanceEditor.__new__(PerformanceEditor)
            editor._frame_worker = None
            editor._frame_button = SimpleNamespace(setEnabled=lambda _v: None)
            editor._frame_time = SimpleNamespace(value=lambda r=requested: r)
            editor.video_path_edit = SimpleNamespace(text=lambda: str(self.source))
            editor.get_project_temp_dir = lambda _name: self.tmp.name
            editor.source_edits = SimpleNamespace(plan=lambda c=clip: {"duration": 20.0, "video": [c]})
            with patch("ui.performance_editor.StillFrameWorker", _FakeWorker):
                editor._request_still()
            self.assertEqual(_FakeWorker.created, [expected])

    def test_visible_source_ranges_respects_speed_and_time_warp(self):
        self.timeline.source_tracks_edited = True
        self.timeline._base_video_duration = 60
        self.timeline.set_duration_ms(60000)
        self.timeline.set_video_time_warps([{"type": "freeze", "time": 2, "duration": 2}])
        for track, source_start, speed in [(self.video, 40.0, 2.0), (self.audio, 30.0, 0.5)]:
            clip = track.layers[0]
            clip.start, clip.end = 3.0, 6.0
            clip.metadata["source_start"] = source_start
            clip.speed = speed
        self.timeline.visible_time_range = lambda: (5.5, 6.5, 100)

        self.assertEqual(self.timeline.visible_source_ranges("V1 Video"), [(41.0, 43.0)])
        self.assertEqual(self.timeline.visible_waveform_source_range(), (30.25, 30.75))

    def test_draw_video_thumbnails_and_waveform_respect_speed_and_cache(self):
        red, blue = QPixmap(30, 30), QPixmap(30, 30)
        red.fill(QColor("red"))
        blue.fill(QColor("blue"))
        self.timeline.set_video_thumbnails([(0.0, red), (1.0, blue)])
        self.timeline.set_waveform_data([0.0, 1.0], 2.0)

        def draw(speed):
            target = QPixmap(140, 90)
            target.fill(QColor("black"))
            painter = QPainter(target)
            self.timeline._draw_video_thumbnails(painter, 10, 0, 100, 40, 140, source_start=0.0, speed=speed)
            self.timeline._draw_waveform(painter, 10, 45, 100, 40, 140, source_start=0.0, speed=speed)
            painter.end()
            return target.toImage()

        normal = draw(1.0)
        fast = draw(2.0)
        slow = draw(0.5)

        # At pps=100, w=100 covers 1.0s timeline:
        # Check waveform at y=60 (5px above center line at y=65).
        # 1.0x shows source [0, 1) -> all red, waveform all silent
        self.assertEqual(normal.pixelColor(70, 15), QColor("red"))
        self.assertEqual(normal.pixelColor(70, 60), QColor("black"))
        # 2.0x shows source [0, 2) -> red [0, 50), blue [50, 100); waveform loud at x=70
        self.assertEqual(fast.pixelColor(30, 15), QColor("red"))
        self.assertEqual(fast.pixelColor(70, 15), QColor("blue"))
        self.assertNotEqual(fast.pixelColor(70, 60), QColor("black"))
        # 0.5x shows source [0, 0.5) -> all red, waveform silent
        self.assertEqual(slow.pixelColor(70, 15), QColor("red"))
        self.assertEqual(slow.pixelColor(70, 60), QColor("black"))

    def test_draw_with_time_warp_and_speed_combined(self):
        from app.services.time_warp_service import TimeWarpService

        red, blue = QPixmap(30, 30), QPixmap(30, 30)
        red.fill(QColor("red"))
        blue.fill(QColor("blue"))
        self.timeline.set_video_thumbnails([(10.0, red), (13.0, blue)])
        self.timeline.set_waveform_data([0.0] * 10 + [0.0, 0.0, 0.0, 1.0, 1.0, 1.0], 16.0)
        plan = TimeWarpService.compile_plan([{"type": "freeze", "time": 2.0, "duration": 2.0}])

        # Clip media [1.0, 3.0], source_start=10.0, speed=2.0 -> timeline [1.0, 5.0] (w=400 at pps=100)
        # Source 13.0 is media offset 1.5 -> media time 2.5 -> timeline 4.5 (local x=350)
        target = QPixmap(420, 90)
        target.fill(QColor("black"))
        painter = QPainter(target)
        self.timeline._draw_video_thumbnails(
            painter, 0, 0, 400, 40, 420,
            source_start=10.0, media_start=1.0, draw_start=1.0, source_plan=plan, speed=2.0,
        )
        self.timeline._draw_waveform(
            painter, 0, 45, 400, 40, 420,
            source_start=10.0, media_start=1.0, draw_start=1.0, source_plan=plan, speed=2.0,
        )
        painter.end()
        img = target.toImage()

        # Avoid the 14px thumbnail edge fade at x=350 and the waveform center line at y=65.
        self.assertEqual(img.pixelColor(325, 15), QColor("red"))
        self.assertEqual(img.pixelColor(370, 15), QColor("blue"))
        self.assertEqual(img.pixelColor(340, 60), QColor("black"))
        self.assertNotEqual(img.pixelColor(360, 60), QColor("black"))

    def test_draw_track_layers_passes_layer_speed(self):
        self.timeline.source_tracks_edited = True
        self.video.layers[0].start, self.video.layers[0].end = 0.0, 2.0
        self.video.layers[0].metadata["source_start"] = 3.0
        self.video.layers[0].speed = 2.0
        self.audio.layers[0].start, self.audio.layers[0].end = 0.0, 2.0
        self.audio.layers[0].metadata["source_start"] = 4.0
        self.audio.layers[0].speed = 0.5

        target = QPixmap(300, 200)
        painter = QPainter(target)
        try:
            with patch.object(self.timeline, "_draw_video_thumbnails") as draw_thumbs, \
                    patch.object(self.timeline, "_draw_waveform") as draw_wave:
                self.timeline._draw_track_layers(painter, self.video, 0, 0, 80)
                self.timeline._draw_track_layers(painter, self.audio, 0, 80, 80)
        finally:
            painter.end()

        self.assertEqual(draw_thumbs.call_args.kwargs["speed"], 2.0)
        self.assertEqual(draw_thumbs.call_args.kwargs["source_start"], 3.0)
        self.assertEqual(draw_wave.call_args.kwargs["speed"], 0.5)
        self.assertEqual(draw_wave.call_args.kwargs["source_start"], 4.0)


if __name__ == "__main__":
    unittest.main()
