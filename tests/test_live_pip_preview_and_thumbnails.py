"""Focused tests for live PiP preview overlay and P1 PiP timeline thumbnails."""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
for folder in (ROOT, ROOT / "app", ROOT / "ui", ROOT / "tests"):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))

from PySide6.QtCore import QObject, QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPixmap
from PySide6.QtWidgets import QApplication, QWidget

from app.layers.base import LayerType
from app.layers.timeline import Timeline, Track
from app.layers.video import VideoLayer
from app.runtime_paths import bin_path, subprocess_hidden_kwargs
from app.services.pip_and_transitions import (
    PIP_TRACK_NAME,
    evaluate_pip_at_time,
)
from ui.controllers.source_edits import SourceEdits
from ui.utils.pip_frame_decoder import FPS_QUANT, PipFrameDecoder
from ui.views.editor.timeline import EditorTimeline
from ui.widgets.mpv_video_view import _PipLayerOverlayWindow


FFMPEG = bin_path("ffmpeg", "ffmpeg.exe")
FFMPEG_AVAILABLE = bool(FFMPEG and os.path.isfile(FFMPEG))


def _red_pixmap(width=64, height=36):
    pix = QPixmap(width, height)
    pix.fill(QColor(255, 0, 0))
    return pix


class EvaluatePipAtTimeTests(unittest.TestCase):
    def test_bounds_media_time_and_keyframe_interpolation(self):
        pip = {
            "id": "pip_1",
            "source": "clip.mp4",
            "start": 1.0,
            "end": 3.0,
            "source_start": 0.5,
            "x": 0.1,
            "y": 0.0,
            "scale_x": 0.3,
            "scale_y": 0.4,
            "normalized": True,
            "opacity": 1.0,
            "crop": {"x": 0.0, "y": 0.0, "w": 0.5, "h": 0.5},
            "z_index": 7,
            "keyframes": [
                {
                    "property": "x",
                    "keyframes": [
                        {"time": 0.0, "value": 0.1},
                        {"time": 2.0, "value": 0.5},
                    ],
                },
                {
                    "property_name": "y",
                    "keyframes": [
                        {"time": 0.0, "value": 0.0},
                        {"time": 2.0, "value": 1.0},
                    ],
                },
                {
                    "property": "opacity",
                    "keyframes": [
                        {"time": 1.0, "value": 0.2},
                        {"time": 2.0, "value": 0.8},
                    ],
                },
            ],
        }

        self.assertIsNone(evaluate_pip_at_time(pip, 0.999))
        self.assertIsNone(evaluate_pip_at_time(pip, 3.0))
        self.assertIsNone(evaluate_pip_at_time(dict(pip, source=""), 1.5))
        self.assertIsNone(evaluate_pip_at_time(dict(pip, end=1.0), 1.0))

        start_entry = evaluate_pip_at_time(pip, 1.0)
        self.assertIsNotNone(start_entry)
        self.assertAlmostEqual(start_entry["media_time"], 0.5)
        self.assertAlmostEqual(start_entry["x"], 0.1)
        self.assertAlmostEqual(start_entry["y"], 0.0)
        self.assertAlmostEqual(start_entry["opacity"], 0.2)

        mid = evaluate_pip_at_time(pip, 2.5)
        self.assertIsNotNone(mid)
        self.assertEqual(
            set(mid.keys()),
            {
                "id", "source", "media_time", "x", "y", "scale_x", "scale_y",
                "normalized", "opacity", "crop", "z_index",
                "chroma_key", "volume", "muted",
            },
        )
        self.assertEqual(mid["id"], "pip_1")
        self.assertEqual(mid["source"], "clip.mp4")
        self.assertAlmostEqual(mid["media_time"], 2.0)
        self.assertAlmostEqual(mid["x"], 0.4)
        self.assertAlmostEqual(mid["y"], 0.75)
        self.assertAlmostEqual(mid["opacity"], 0.5)
        self.assertAlmostEqual(mid["scale_x"], 0.3)
        self.assertAlmostEqual(mid["scale_y"], 0.4)
        self.assertTrue(mid["normalized"])
        self.assertEqual(mid["crop"], {"x": 0.0, "y": 0.0, "w": 0.5, "h": 0.5})
        self.assertEqual(mid["z_index"], 7)


class _FakeTargetView(QWidget):
    def __init__(self, width=200, height=200):
        super().__init__()
        self.resize(width, height)
        self.video_source_width = width
        self.video_source_height = height

    def get_preview_canvas_rect(self):
        return QRectF(0, 0, self.width(), self.height())


class LivePipOverlayTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_overlay_paints_red_region_and_leaves_outside_transparent(self):
        view = _FakeTargetView(200, 200)
        view.show()
        self.app.processEvents()
        self.addCleanup(view.close)
        overlay = _PipLayerOverlayWindow()
        self.addCleanup(overlay.close)
        overlay.attach_to_view(view)
        overlay.set_items([{
            "x": 0.65,
            "y": 0.05,
            "scale_x": 0.3,
            "scale_y": 0.3,
            "normalized": True,
            "opacity": 1.0,
            "pixmap": _red_pixmap(),
            "z_index": 1,
        }])
        self.app.processEvents()
        image = overlay.grab().toImage()
        inside = image.pixelColor(160, 40)
        self.assertGreater(inside.red(), inside.green() + 100)
        self.assertGreater(inside.red(), inside.blue() + 100)
        self.assertGreater(inside.alpha(), 200)
        outside = image.pixelColor(20, 20)
        self.assertEqual(outside.alpha(), 0)


@unittest.skipUnless(FFMPEG_AVAILABLE, "Bundled FFmpeg required")
class PipFrameDecoderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _request_frame_and_wait(self, decoder, clip, media_time_s):
        received = []

        def _on_ready(path, bucket, image):
            received.append((path, bucket, image))

        decoder.frameReady.connect(_on_ready)
        try:
            image = decoder.request_frame(clip, media_time_s, max_width=420)
            if image is not None:
                return image
            deadline = time.time() + 8.0
            while not received and time.time() < deadline:
                self.app.processEvents()
                time.sleep(0.01)
            self.assertTrue(
                received,
                f"PipFrameDecoder did not emit frameReady for t={media_time_s}",
            )
            return received[-1][2]
        finally:
            try:
                decoder.frameReady.disconnect(_on_ready)
            except Exception:
                pass

    @staticmethod
    def _assert_center_color(image, color):
        center = image.pixelColor(image.width() // 2, image.height() // 2)
        r, g, b = center.red(), center.green(), center.blue()
        if color == "red":
            assert r > 180 and g < 60 and b < 60, f"expected red, got {(r, g, b)}"
        elif color == "green":
            assert g > 180 and r < 60 and b < 60, f"expected green, got {(r, g, b)}"
        elif color == "blue":
            assert b > 180 and r < 60 and g < 60, f"expected blue, got {(r, g, b)}"
        else:
            raise AssertionError(f"unknown color {color}")

    def test_pip_frame_decoder_reaches_late_frames_in_single_gop_clip(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        clip = os.path.join(tmp.name, "single_gop_rgb.mp4")
        subprocess.run(
            [
                FFMPEG, "-nostdin", "-v", "error", "-y",
                "-f", "lavfi", "-i", "color=c=red:s=160x90:r=30:d=1",
                "-f", "lavfi", "-i", "color=c=lime:s=160x90:r=30:d=1",
                "-f", "lavfi", "-i", "color=c=blue:s=160x90:r=30:d=1",
                "-filter_complex", "[0:v][1:v][2:v]concat=n=3:v=1:a=0[v]",
                "-map", "[v]",
                "-c:v", "libx264", "-preset", "ultrafast",
                "-g", "200", "-keyint_min", "200", "-sc_threshold", "0",
                "-pix_fmt", "yuv420p", "-an", clip,
            ],
            check=True,
            capture_output=True,
            **subprocess_hidden_kwargs(),
        )

        sequential = PipFrameDecoder()
        self.addCleanup(sequential.close)
        image = self._request_frame_and_wait(sequential, clip, 0.2)
        self.assertIsInstance(image, QImage)
        self._assert_center_color(image, "red")
        image = self._request_frame_and_wait(sequential, clip, 1.5)
        self.assertIsInstance(image, QImage)
        self._assert_center_color(image, "green")
        image = self._request_frame_and_wait(sequential, clip, 2.6)
        self.assertIsInstance(image, QImage)
        self._assert_center_color(image, "blue")

        direct = PipFrameDecoder()
        self.addCleanup(direct.close)
        image = self._request_frame_and_wait(direct, clip, 2.6)
        self.assertIsInstance(image, QImage)
        self._assert_center_color(image, "blue")

    def test_decodes_red_frame_and_caches_synchronously(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        clip = os.path.join(tmp.name, "red.mp4")
        subprocess.run(
            [
                FFMPEG, "-nostdin", "-v", "error", "-y",
                "-f", "lavfi", "-i", "color=c=red:s=160x120:r=24:d=2",
                "-c:v", "libx264", "-preset", "ultrafast",
                "-pix_fmt", "yuv420p", "-an", clip,
            ],
            check=True,
            capture_output=True,
            **subprocess_hidden_kwargs(),
        )
        decoder = PipFrameDecoder()
        self.addCleanup(decoder.close)
        received = []
        decoder.frameReady.connect(
            lambda path, bucket, image: received.append((path, bucket, image))
        )
        self.assertIsNone(decoder.request_frame(clip, 0.5, max_width=420))
        deadline = time.time() + 8.0
        while not received and time.time() < deadline:
            self.app.processEvents()
            time.sleep(0.01)
        self.assertTrue(received, "PipFrameDecoder did not emit frameReady")
        norm_path, bucket, image = received[0]
        self.assertEqual(norm_path, os.path.normcase(os.path.abspath(clip)))
        self.assertEqual(bucket, int(round(0.5 * FPS_QUANT)))
        self.assertIsInstance(image, QImage)
        self.assertFalse(image.isNull())
        self.assertLessEqual(image.width(), 420)
        self.assertEqual(image.width() % 2, 0)
        self.assertEqual(image.height() % 2, 0)
        center = image.pixelColor(image.width() // 2, image.height() // 2)
        self.assertGreater(center.red(), center.green() + 100)
        self.assertGreater(center.red(), center.blue() + 100)

        cached = decoder.request_frame(clip, 0.5, max_width=420)
        self.assertIsInstance(cached, QImage)
        self.assertFalse(cached.isNull())
        cached_center = cached.pixelColor(cached.width() // 2, cached.height() // 2)
        self.assertGreater(cached_center.red(), cached_center.green() + 100)

        decoder.close()
        self.assertTrue(decoder._thread is None or not decoder._thread.is_alive())
        self.assertEqual(len(decoder._frame_cache), 0)
        self.assertEqual(len(decoder._containers), 0)


class P1TimelineThumbnailTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_p1_range_and_thumbnail_painting(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        primary = os.path.join(tmp.name, "primary.mp4")
        pip_path = os.path.join(tmp.name, "pip.mp4")
        for path in (primary, pip_path):
            with open(path, "wb") as handle:
                handle.write(b"placeholder")

        timeline = EditorTimeline()
        timeline.resize(640, 260)
        timeline.pixels_per_second = 100.0
        timeline.source_tracks_edited = True
        timeline._base_video_duration = 2.0
        v1 = next(t for t in timeline._timeline.tracks if t.name == "V1 Video")
        v1.layers = [
            VideoLayer(
                name="primary.mp4",
                source=primary,
                source_id="primary",
                start=0.0,
                end=2.0,
            )
        ]
        pip_layer = VideoLayer(
            name="pip.mp4",
            source=pip_path,
            source_id="",
            start=0.0,
            end=2.0,
        )
        pip_track = Track(
            name=PIP_TRACK_NAME,
            type=LayerType.VIDEO,
            layers=[pip_layer],
            height=80,
        )
        timeline._timeline.tracks.insert(1, pip_track)
        timeline._track_heights[pip_track.id] = 80
        timeline.set_duration_ms(2000)
        timeline.show()
        self.app.processEvents()
        self.addCleanup(timeline.close)

        entries = timeline.visible_secondary_video_ranges()
        matching = [
            entry for entry in entries
            if timeline._normalize_thumb_source_key(entry[1])
            == timeline._normalize_thumb_source_key(pip_path)
        ]
        self.assertEqual(len(matching), 1, entries)
        _sid, resolved, _src_dur, ranges = matching[0]
        self.assertEqual(
            timeline._normalize_thumb_source_key(resolved),
            timeline._normalize_thumb_source_key(pip_path),
        )
        self.assertEqual(len(ranges), 1)
        self.assertAlmostEqual(ranges[0][0], 0.0, places=3)
        self.assertAlmostEqual(ranges[0][1], 2.0, places=3)

        red = _red_pixmap()
        timeline.set_source_video_thumbnails(
            pip_path, [(0.0, red), (2.0, red)]
        )
        timeline.viewport().repaint()
        self.app.processEvents()
        image = timeline.viewport().grab().toImage()
        y = EditorTimeline.RULER_HEIGHT + 80 + 4 + 36
        samples = []
        for t in (1.0, 1.2, 1.4, 1.6, 1.8):
            x = timeline.CONTENT_LEFT_PAD + int(round(t * timeline.pixels_per_second))
            samples.append(image.pixelColor(x, y))
        red_count = sum(
            1 for color in samples
            if color.red() > color.green() + 100 and color.red() > color.blue() + 100
        )
        self.assertGreaterEqual(red_count, len(samples) - 1, [c.name() for c in samples])


class _FakeTimelineHost:
    def __init__(self):
        self._timeline = Timeline(duration=2.0)
        self._timeline.tracks = [
            Track(name="V1 Video", type=LayerType.VIDEO),
            Track(name="A1 Audio", type=LayerType.AUDIO),
            Track(name=PIP_TRACK_NAME, type=LayerType.VIDEO),
        ]
        self._base_video_duration = 2.0
        self._duration = 2.0
        self.source_tracks_edited = False
        self._selected_layer_id = ""
        self._selected_layer_ids = set()
        self.cleared_selection = 0
        self.invalidated = 0
        self.redrawn = 0

    def clear_selection_range(self):
        self.cleared_selection += 1

    def _source_tracks_end(self):
        return 0.0

    def _invalidate_viewport_cache(self):
        self.invalidated += 1

    def _redraw(self):
        self.redrawn += 1


class _FakeGui(QObject):
    def __init__(self, timeline):
        super().__init__()
        self.timeline = timeline
        self.calls = []

    def schedule_viewport_waveform_refresh(self):
        self.calls.append("waveform")

    def schedule_viewport_thumbnail_refresh(self):
        self.calls.append("thumbnail")

    def refresh_timed_layer_preview(self):
        self.calls.append("timed_preview")

    def on_timeline_layer_selected(self, _layer_id):
        self.calls.append("layer_selected")

    def persist_current_timeline_project_data(self, **_kwargs):
        self.calls.append("persist")

    def refresh_ui_state(self):
        self.calls.append("refresh_ui")


class SourceEditsAuxRefreshTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_apply_with_aux_after_triggers_thumbnail_and_timed_preview_refresh(self):
        timeline = _FakeTimelineHost()
        gui = _FakeGui(timeline)
        edits = SourceEdits(gui)
        self.addCleanup(edits._timer.stop)
        entry = {
            "before": {"V1 Video": [], "A1 Audio": []},
            "after": {"V1 Video": [], "A1 Audio": []},
            "aux_before": {PIP_TRACK_NAME: []},
            "aux_after": {PIP_TRACK_NAME: []},
            "edited_before": False,
            "selected_before": "",
            "selected_after": "",
        }
        edits.apply(entry, True)
        self.assertIn("thumbnail", gui.calls)
        self.assertIn("timed_preview", gui.calls)
        self.assertNotIn("waveform", gui.calls)


if __name__ == "__main__":
    unittest.main()
