"""Focused tests for PiP chroma key, audio mixing, and draggable preview overlay."""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
for folder in (ROOT, ROOT / "app", ROOT / "ui", ROOT / "tests"):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))

import numpy as np
from PySide6.QtCore import QEvent, QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QImage, QMouseEvent, QPixmap
from PySide6.QtWidgets import QApplication, QWidget

from app.layers.base import LayerType
from app.layers.timeline import Timeline, Track
from app.layers.transform import Transform
from app.layers.video import VideoLayer
from app.runtime_paths import bin_path, subprocess_hidden_kwargs
from app.services.pip_and_transitions import (
    PIP_TRACK_NAME,
    apply_pip_layers,
    evaluate_pip_at_time,
    extract_pip_layers,
)
from ui.utils.pip_frame_decoder import apply_chroma_key_to_image
from ui.widgets.mpv_video_view import _PipLayerOverlayWindow


FFMPEG = bin_path("ffmpeg", "ffmpeg.exe")
FFPROBE = bin_path("ffmpeg", "ffprobe.exe")
FFMPEG_AVAILABLE = bool(FFMPEG and os.path.isfile(FFMPEG) and FFPROBE and os.path.isfile(FFPROBE))


def _run_ffmpeg(*args, timeout=90):
    return subprocess.run(
        [FFMPEG, "-nostdin", "-v", "error", "-y", *map(str, args)],
        check=True,
        capture_output=True,
        timeout=timeout,
        **subprocess_hidden_kwargs(),
    ).stdout


def _frame_rgb(path, time_sec, width=320, height=240):
    raw = _run_ffmpeg(
        "-ss", f"{time_sec:.3f}", "-i", path,
        "-frames:v", "1", "-an", "-pix_fmt", "rgb24", "-f", "rawvideo", "-",
    )
    expected = width * height * 3
    if len(raw) < expected:
        raise AssertionError(f"Could not decode frame from {path}")
    return np.frombuffer(raw[:expected], dtype=np.uint8).reshape(height, width, 3).astype(np.float64)


def _region_rgb(frame, x, y, w, h):
    return tuple(float(v) for v in frame[y:y + h, x:x + w].reshape(-1, 3).mean(axis=0))


def _decode_mono(path, start, duration, sample_rate=16000):
    proc = subprocess.run(
        [
            FFMPEG, "-nostdin", "-v", "error",
            "-ss", f"{start:.3f}", "-i", str(path), "-t", f"{duration:.3f}",
            "-map", "0:a:0", "-ac", "1", "-ar", str(sample_rate), "-f", "s16le", "-",
        ],
        capture_output=True,
        timeout=60,
        **subprocess_hidden_kwargs(),
    )
    if proc.returncode != 0 or not proc.stdout:
        return np.zeros(0, dtype=np.float64)
    return np.frombuffer(proc.stdout, dtype=np.int16).astype(np.float64)


def _rms(path, start, duration):
    samples = _decode_mono(path, start, duration)
    if samples.size == 0:
        return 0.0
    return float(np.sqrt(np.mean(samples ** 2)))


def _pip_timeline(source_path, *, filters=None, volume=1.0, muted=False):
    transform = Transform(x=0.05, y=0.05, scale_x=0.3, scale_y=0.3)
    layer = VideoLayer(
        id="pip_1",
        name="pip_1",
        source=str(source_path),
        start=0.0,
        end=2.0,
        transform=transform,
        filters=dict(filters or {}),
        metadata={"source_path": str(source_path), "normalized": True},
    )
    layer.volume = float(volume)
    layer.muted = bool(muted)
    return Timeline(
        duration=2.0,
        tracks=[Track(name=PIP_TRACK_NAME, type=LayerType.VIDEO, layers=[layer])],
        composition_width=320,
        composition_height=240,
        fps=24.0,
    )


class ExtractAndEvaluatePipMetadataTests(unittest.TestCase):
    def test_extract_pip_layers_preserves_chroma_key_volume_and_muted(self):
        chroma = {
            "enabled": True,
            "mode": "custom",
            "color": "#123456",
            "similarity": 0.25,
            "blend": 0.12,
        }
        timeline = _pip_timeline("clip.mp4", filters={"chroma_key": chroma}, volume=1.75, muted=True)
        layers = extract_pip_layers(timeline)
        self.assertEqual(len(layers), 1)
        entry = layers[0]
        self.assertEqual(entry["chroma_key"], {
            "enabled": True,
            "mode": "custom",
            "color": "#123456",
            "similarity": 0.25,
            "blend": 0.12,
        })
        self.assertAlmostEqual(entry["volume"], 1.75)
        self.assertTrue(entry["muted"])

        default_layers = extract_pip_layers(_pip_timeline("clip.mp4"))
        self.assertEqual(default_layers[0]["chroma_key"], {
            "enabled": False,
            "mode": "green",
            "color": "#00ff00",
            "similarity": 0.18,
            "blend": 0.08,
        })
        self.assertAlmostEqual(default_layers[0]["volume"], 1.0)
        self.assertFalse(default_layers[0]["muted"])

    def test_evaluate_pip_at_time_preserves_and_normalizes_fields(self):
        pip = {
            "id": "pip_1",
            "source": "clip.mp4",
            "start": 0.0,
            "end": 2.0,
            "chroma_key": {
                "enabled": True,
                "mode": "green",
                "similarity": 0.9,
                "blend": -1.0,
            },
            "volume": 5.0,
            "muted": True,
        }
        evaluated = evaluate_pip_at_time(pip, 0.5)
        self.assertIsNotNone(evaluated)
        self.assertTrue(evaluated["chroma_key"]["enabled"])
        self.assertEqual(evaluated["chroma_key"]["mode"], "green")
        self.assertAlmostEqual(evaluated["chroma_key"]["similarity"], 0.50)
        self.assertAlmostEqual(evaluated["chroma_key"]["blend"], 0.0)
        self.assertAlmostEqual(evaluated["volume"], 2.0)
        self.assertTrue(evaluated["muted"])

        defaults = evaluate_pip_at_time({"source": "clip.mp4", "start": 0.0, "end": 2.0, "volume": -2.0}, 0.5)
        self.assertFalse(defaults["chroma_key"]["enabled"])
        self.assertAlmostEqual(defaults["volume"], 0.0)
        self.assertFalse(defaults["muted"])


class ChromaKeyImageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    @staticmethod
    def _green_with_red_center_image():
        image = QImage(40, 30, QImage.Format_RGBA8888)
        image.fill(QColor(0, 255, 0, 255))
        for y in range(10, 20):
            for x in range(15, 25):
                image.setPixelColor(x, y, QColor(255, 0, 0, 255))
        return image

    def test_green_screen_mode_makes_green_transparent_and_keeps_red(self):
        image = self._green_with_red_center_image()
        out = apply_chroma_key_to_image(image, {
            "enabled": True, "mode": "green", "similarity": 0.18, "blend": 0.08,
        })
        self.assertIsNot(out, image)
        self.assertEqual(out.pixelColor(2, 2).alpha(), 0)
        center = out.pixelColor(20, 15)
        self.assertEqual(center.alpha(), 255)
        self.assertGreater(center.red(), 200)
        self.assertLess(center.green(), 60)

    def test_black_screen_mode_makes_black_transparent_and_keeps_red(self):
        image = QImage(40, 30, QImage.Format_RGBA8888)
        image.fill(QColor(0, 0, 0, 255))
        for y in range(10, 20):
            for x in range(15, 25):
                image.setPixelColor(x, y, QColor(255, 0, 0, 255))
        out = apply_chroma_key_to_image(image, {
            "enabled": True, "mode": "black", "similarity": 0.18, "blend": 0.08,
        })
        self.assertEqual(out.pixelColor(2, 2).alpha(), 0)
        center = out.pixelColor(20, 15)
        self.assertEqual(center.alpha(), 255)
        self.assertGreater(center.red(), 200)

    def test_disabled_returns_unchanged_image(self):
        image = self._green_with_red_center_image()
        self.assertIs(apply_chroma_key_to_image(image, {"enabled": False}), image)
        self.assertIs(apply_chroma_key_to_image(image, None), image)
        self.assertEqual(image.pixelColor(2, 2).alpha(), 255)


@unittest.skipUnless(FFMPEG_AVAILABLE, "Bundled FFmpeg required")
class PipChromaAndAudioFFmpegTests(unittest.TestCase):
    def test_green_screen_pip_over_blue_base_keeps_blue_and_red(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = os.path.join(tmp, "base.mp4")
            pip_clip = os.path.join(tmp, "pip.mp4")
            output = os.path.join(tmp, "out.mp4")
            _run_ffmpeg(
                "-f", "lavfi", "-i", "color=c=blue:s=320x240:r=24:d=1",
                "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
                "-an", base,
            )
            _run_ffmpeg(
                "-f", "lavfi", "-i", "color=c=lime:s=160x120:r=24:d=1",
                "-vf", "drawbox=x=40:y=30:w=80:h=60:color=red:t=fill",
                "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
                "-an", pip_clip,
            )
            pip = {
                "id": "pip_1",
                "source": pip_clip,
                "start": 0.0,
                "end": 1.0,
                "source_start": 0.0,
                "x": 0.1,
                "y": 0.1,
                "scale_x": 0.5,
                "scale_y": 0.5,
                "normalized": True,
                "opacity": 1.0,
                "chroma_key": {
                    "enabled": True,
                    "mode": "green",
                    "similarity": 0.18,
                    "blend": 0.08,
                },
                "volume": 1.0,
                "muted": False,
            }
            apply_pip_layers(base, [pip], output, window_start=0.0, window_duration=None)
            self.assertTrue(os.path.isfile(output))
            frame = _frame_rgb(output, 0.5)
            # PiP occupies x=32..192, y=24..144; red box becomes x=72..152, y=54..114.
            r, g, b = _region_rgb(frame, 38, 28, 12, 8)
            self.assertGreater(b, 150.0, f"keyed green should reveal blue base: {(r, g, b)}")
            self.assertLess(g, 90.0, f"keyed green should reveal blue base: {(r, g, b)}")
            r, g, b = _region_rgb(frame, 100, 70, 20, 20)
            self.assertGreater(r, 150.0, f"red foreground must remain visible: {(r, g, b)}")
            self.assertLess(g, 90.0, f"red foreground must remain visible: {(r, g, b)}")

    def test_pip_audio_is_mixed_into_silent_base_and_respects_muted(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = os.path.join(tmp, "base.mp4")
            pip_clip = os.path.join(tmp, "pip.mp4")
            output = os.path.join(tmp, "mixed.mp4")
            muted_output = os.path.join(tmp, "muted.mp4")
            _run_ffmpeg(
                "-f", "lavfi", "-i", "color=c=blue:s=160x120:r=24:d=2",
                "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo:d=2",
                "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
                "-c:a", "aac", "-b:a", "128k", "-shortest", base,
            )
            _run_ffmpeg(
                "-f", "lavfi", "-i", "color=c=red:s=160x120:r=24:d=1",
                "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=1",
                "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
                "-c:a", "aac", "-b:a", "128k", "-shortest", pip_clip,
            )
            pip = {
                "id": "pip_1",
                "source": pip_clip,
                "start": 0.5,
                "end": 1.5,
                "source_start": 0.0,
                "x": 0.1,
                "y": 0.1,
                "scale_x": 0.4,
                "scale_y": 0.4,
                "normalized": True,
                "opacity": 1.0,
                "chroma_key": {"enabled": False},
                "volume": 1.0,
                "muted": False,
            }
            apply_pip_layers(base, [pip], output, window_start=0.0, window_duration=None)
            apply_pip_layers(
                base, [dict(pip, muted=True)], muted_output,
                window_start=0.0, window_duration=None,
            )
            before_rms = _rms(output, 0.0, 0.35)
            active_rms = _rms(output, 0.65, 0.65)
            muted_rms = _rms(muted_output, 0.65, 0.65)
            self.assertLess(before_rms, 150.0, f"audio before PiP should be quiet: {before_rms}")
            self.assertGreater(active_rms, 500.0, f"PiP tone must be audible: {active_rms}")
            self.assertLess(muted_rms, 150.0, f"muted PiP must stay silent: {muted_rms}")


class _FakeTargetView(QWidget):
    def __init__(self, width=200, height=200):
        super().__init__()
        self.resize(width, height)
        self.video_source_width = width
        self.video_source_height = height

    def get_preview_canvas_rect(self):
        return QRectF(0, 0, self.width(), self.height())


class PipOverlayDragInteractionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _create_overlay(self, editable=True):
        view = _FakeTargetView(200, 200)
        view.show()
        self.app.processEvents()
        self.addCleanup(view.close)
        overlay = _PipLayerOverlayWindow()
        self.addCleanup(overlay.close)
        overlay.attach_to_view(view)
        pix = QPixmap(40, 40)
        pix.fill(QColor(255, 0, 0))
        overlay.set_items([{
            "id": "pip_1",
            "x": 0.1,
            "y": 0.2,
            "scale_x": 0.3,
            "scale_y": 0.3,
            "normalized": True,
            "opacity": 1.0,
            "pixmap": pix,
            "z_index": 1,
        }], active_id="pip_1", editable=editable)
        self.app.processEvents()
        overlay.grab()
        self.app.processEvents()
        return overlay

    @staticmethod
    def _mouse(event_type, x, y, button, buttons):
        return QMouseEvent(
            event_type, QPointF(x, y), button, buttons, Qt.NoModifier
        )

    def test_click_through_when_not_editable(self):
        overlay = self._create_overlay(editable=False)
        self.assertTrue(overlay.testAttribute(Qt.WA_TransparentForMouseEvents))
        overlay_editable = self._create_overlay(editable=True)
        self.assertFalse(overlay_editable.testAttribute(Qt.WA_TransparentForMouseEvents))

    def test_drag_move_emits_normalized_rect_and_edit_finished(self):
        overlay = self._create_overlay(editable=True)
        changed = []
        finished = []
        overlay.pipRectChanged.connect(lambda *args: changed.append(args))
        overlay.pipEditFinished.connect(lambda layer_id: finished.append(layer_id))
        # Rect is (20, 40, 60, 60); drag body by (+20, +20).
        overlay.mousePressEvent(self._mouse(
            QEvent.MouseButtonPress, 50, 70, Qt.LeftButton, Qt.LeftButton,
        ))
        overlay.mouseMoveEvent(self._mouse(
            QEvent.MouseMove, 70, 90, Qt.NoButton, Qt.LeftButton,
        ))
        self.assertTrue(changed)
        layer_id, x, y, sx, sy = changed[-1]
        self.assertEqual(layer_id, "pip_1")
        self.assertAlmostEqual(x, 0.2, places=4)
        self.assertAlmostEqual(y, 0.3, places=4)
        self.assertAlmostEqual(sx, 0.3, places=4)
        self.assertAlmostEqual(sy, 0.3, places=4)
        overlay.mouseReleaseEvent(self._mouse(
            QEvent.MouseButtonRelease, 70, 90, Qt.LeftButton, Qt.NoButton,
        ))
        self.assertEqual(finished, ["pip_1"])

    def test_bottom_right_resize_emits_updated_scales(self):
        overlay = self._create_overlay(editable=True)
        changed = []
        finished = []
        overlay.pipRectChanged.connect(lambda *args: changed.append(args))
        overlay.pipEditFinished.connect(lambda layer_id: finished.append(layer_id))
        # Rect is (20, 40, 60, 60); bottom-right corner at (80, 100).
        overlay.mousePressEvent(self._mouse(
            QEvent.MouseButtonPress, 80, 100, Qt.LeftButton, Qt.LeftButton,
        ))
        overlay.mouseMoveEvent(self._mouse(
            QEvent.MouseMove, 100, 110, Qt.NoButton, Qt.LeftButton,
        ))
        self.assertTrue(changed)
        layer_id, x, y, sx, sy = changed[-1]
        self.assertEqual(layer_id, "pip_1")
        self.assertAlmostEqual(x, 0.1, places=4)
        self.assertAlmostEqual(y, 0.2, places=4)
        self.assertAlmostEqual(sx, 0.4, places=4)
        self.assertAlmostEqual(sy, 0.35, places=4)
        overlay.mouseReleaseEvent(self._mouse(
            QEvent.MouseButtonRelease, 100, 110, Qt.LeftButton, Qt.NoButton,
        ))
        self.assertEqual(finished, ["pip_1"])


if __name__ == "__main__":
    unittest.main()
