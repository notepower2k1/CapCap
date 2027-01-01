"""Focused tests for PiP chroma key, audio mixing, and draggable preview overlay."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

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

    def test_extract_pip_layers_preserves_full_screen_transform(self):
        full_screen_layer = VideoLayer(
            id="pip_full",
            name="pip_full",
            source="clip.mp4",
            start=0.0,
            end=2.0,
            transform=Transform(x=0.0, y=0.0, scale_x=1.0, scale_y=1.0),
            metadata={"source_path": "clip.mp4", "normalized": True},
        )
        timeline = Timeline(
            duration=2.0,
            tracks=[Track(
                name=PIP_TRACK_NAME,
                type=LayerType.VIDEO,
                layers=[full_screen_layer],
            )],
            composition_width=320,
            composition_height=240,
            fps=24.0,
        )
        layers = extract_pip_layers(timeline)
        self.assertEqual(len(layers), 1)
        entry = layers[0]
        self.assertEqual(entry["x"], 0.0)
        self.assertEqual(entry["y"], 0.0)
        self.assertEqual(entry["scale_x"], 1.0)
        self.assertEqual(entry["scale_y"], 1.0)

        default_timeline = Timeline(
            duration=2.0,
            tracks=[{
                "name": PIP_TRACK_NAME,
                "type": "video",
                "layers": [{
                    "id": "pip_default",
                    "source": "clip.mp4",
                    "start": 0.0,
                    "end": 2.0,
                    "transform": None,
                }],
            }],
            composition_width=320,
            composition_height=240,
            fps=24.0,
        )
        default_layers = extract_pip_layers(default_timeline)
        self.assertEqual(len(default_layers), 1)
        default_entry = default_layers[0]
        self.assertEqual(default_entry["x"], 0.0)
        self.assertEqual(default_entry["y"], 0.0)
        self.assertEqual(default_entry["scale_x"], 0.3)
        self.assertEqual(default_entry["scale_y"], 0.3)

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


class PipExportAudioAndCleanupTests(unittest.TestCase):
    def test_pip_audio_tracks_include_unmuted_positive_volume_clips_with_audio(self):
        from ui.controllers.preview_controller import PreviewController

        with tempfile.TemporaryDirectory() as tmp:
            good = os.path.join(tmp, "good.mp4")
            muted_src = os.path.join(tmp, "muted.mp4")
            zero_src = os.path.join(tmp, "zero.mp4")
            noaudio_src = os.path.join(tmp, "noaudio.mp4")
            for path in (good, muted_src, zero_src, noaudio_src):
                with open(path, "wb") as handle:
                    handle.write(b"fake")
            pips = [
                {
                    "id": "good",
                    "source": good,
                    "start": 0.5,
                    "end": 2.5,
                    "source_start": 1.0,
                    "volume": 1.5,
                    "muted": False,
                    "has_audio": True,
                },
                {
                    "id": "muted",
                    "source": muted_src,
                    "start": 0.0,
                    "end": 2.0,
                    "source_start": 0.0,
                    "volume": 1.0,
                    "muted": True,
                    "has_audio": True,
                },
                {
                    "id": "zero",
                    "source": zero_src,
                    "start": 0.0,
                    "end": 2.0,
                    "source_start": 0.0,
                    "volume": 0.0,
                    "muted": False,
                    "has_audio": True,
                },
                {
                    "id": "noaudio",
                    "source": noaudio_src,
                    "start": 0.0,
                    "end": 2.0,
                    "source_start": 0.0,
                    "volume": 1.0,
                    "muted": False,
                    "has_audio": False,
                },
            ]
            gui = MagicMock()
            gui.timeline = MagicMock()
            controller = PreviewController(gui)
            with patch("app.services.pip_and_transitions.extract_pip_layers", return_value=pips):
                tracks = controller._pip_audio_tracks()

        self.assertEqual(len(tracks), 1)
        track = tracks[0]
        self.assertEqual(track["path"], good)
        self.assertEqual(track["start"], 0.5)
        self.assertEqual(track["end"], 2.5)
        self.assertEqual(track["source_start"], 1.0)
        self.assertEqual(track["volume"], 150.0)
        self.assertFalse(track["muted"])
        self.assertFalse(track["duck"])

    def test_apply_pip_layers_include_audio_false_uses_out_pad_and_an(self):
        from app.services import pip_and_transitions

        with tempfile.TemporaryDirectory() as tmp:
            base = os.path.join(tmp, "base.mp4")
            pip_source = os.path.join(tmp, "pip.mp4")
            output = os.path.join(tmp, "out.mp4")
            for path in (base, pip_source):
                with open(path, "wb") as handle:
                    handle.write(b"fake")
            pip = {
                "id": "pip_1",
                "source": pip_source,
                "start": 0.0,
                "end": 1.0,
                "source_start": 0.0,
                "x": 0.1,
                "y": 0.1,
                "scale_x": 0.5,
                "scale_y": 0.5,
                "normalized": True,
                "opacity": 1.0,
                "chroma_key": {"enabled": False},
                "volume": 1.0,
                "muted": False,
            }
            captured = {}

            def fake_run(command, **kwargs):
                captured["command"] = list(command)
                return MagicMock(returncode=0)

            with patch.object(pip_and_transitions, "_probe_dims", return_value=(320, 240)), \
                 patch.object(pip_and_transitions, "_has_audio_stream",
                              side_effect=AssertionError("must not probe PiP audio")) as has_audio, \
                 patch.object(pip_and_transitions, "_run_ffmpeg_with_fallback", side_effect=fake_run):
                pip_and_transitions.apply_pip_layers(
                    base, [pip], output, include_audio=False,
                )

        has_audio.assert_not_called()
        command = captured["command"]
        map_values = [command[i + 1] for i, token in enumerate(command) if token == "-map"]
        self.assertIn("[out]", map_values)
        self.assertFalse(any(value.startswith("[ov") for value in map_values))
        filter_index = command.index("-filter_complex")
        self.assertTrue(command[filter_index + 1].endswith("[out]"))
        self.assertIn("-an", command)
        self.assertNotIn("-c:a", command)
        self.assertNotIn("aac", command)
        self.assertFalse(any("amix" in str(token) for token in command))
        self.assertNotIn("[aout]", command)

    def test_export_workflow_single_pass_inline_pip_for_both_without_warps(self):
        import app.services.pip_and_transitions as pip_mod
        from app.workflows.export_workflow import ExportWorkflow

        with tempfile.TemporaryDirectory() as tmp:
            workflow = ExportWorkflow(workspace_root=tmp)
            workflow.engine_runtime = MagicMock()
            workflow.engine_runtime.get_video_dimensions.return_value = (1920, 1080)
            workflow.engine_runtime.get_video_duration.return_value = 10.0
            workflow._ensure_subtitle_ass = MagicMock(
                return_value=os.path.join(tmp, "subs.ass")
            )
            workflow._extract_overlay_layers = MagicMock(return_value=([], [], [], []))
            workflow._build_text_layer_images = MagicMock(return_value=[])
            workflow._export_subtitle_video = MagicMock(return_value=True)
            pip_layers = [{"source": "clip.mp4"}]
            output = os.path.join(tmp, "final.mp4")

            with patch.object(pip_mod, "apply_pip_layers") as apply_mock, \
                 patch("app.workflows.export_workflow._release_gpu_models_for_export"):
                workflow.run(
                    video_path=os.path.join(tmp, "source.mp4"),
                    output_path=output,
                    mode="both",
                    srt_path=os.path.join(tmp, "subs.srt"),
                    subtitle_style={"pip_layers": pip_layers},
                    project_temp_dir=tmp,
                )

            apply_mock.assert_not_called()
            kwargs = workflow._export_subtitle_video.call_args.kwargs
            self.assertEqual(kwargs.get("pip_layers"), pip_layers)
            self.assertEqual(
                [name for name in os.listdir(tmp) if name.startswith("pip_composited_")],
                [],
            )

    def test_export_workflow_cleans_up_pip_composited_file_on_success_and_error(self):
        import app.services.pip_and_transitions as pip_mod
        from app.workflows.export_workflow import ExportWorkflow

        warps = [{"id": "w1", "type": "slow", "time": 1.0, "speed": 0.5, "duration": 1.0}]
        scenarios = (
            ("voice_no_overlays", "voice", {}),
            ("warps", "both", {"video_time_warps": warps}),
        )
        for scenario, mode, style_extra in scenarios:
            for should_raise in (False, True):
                with self.subTest(scenario=scenario, should_raise=should_raise), \
                        tempfile.TemporaryDirectory() as tmp:
                    workflow = ExportWorkflow(workspace_root=tmp)
                    workflow.engine_runtime = MagicMock()
                    workflow.engine_runtime.get_video_dimensions.return_value = (1920, 1080)
                    workflow.engine_runtime.get_video_duration.return_value = 10.0
                    workflow._ensure_subtitle_ass = MagicMock(
                        return_value=os.path.join(tmp, "subs.ass")
                    )
                    workflow._extract_overlay_layers = MagicMock(return_value=([], [], [], []))
                    workflow._build_text_layer_images = MagicMock(return_value=[])
                    workflow._export_subtitle_video = MagicMock(return_value=True)
                    if scenario == "voice_no_overlays":
                        workflow.engine_runtime.mux_audio_for_preview.side_effect = (
                            RuntimeError("boom") if should_raise else None
                        )
                    elif should_raise:
                        workflow._export_subtitle_video.side_effect = RuntimeError("boom")
                    pip_out = os.path.join(tmp, f"pip_composited_{os.getpid()}.mp4")
                    output = os.path.join(tmp, "final.mp4")

                    def fake_apply(base, layers, out, **kwargs):
                        with open(out, "wb") as handle:
                            handle.write(b"pip")
                        return out

                    with patch.object(pip_mod, "apply_pip_layers", side_effect=fake_apply) as apply_mock, \
                         patch("app.workflows.export_workflow._release_gpu_models_for_export"):
                        subtitle_style = {"pip_layers": [{"source": "clip.mp4"}], **style_extra}
                        run_kwargs = dict(
                            video_path=os.path.join(tmp, "source.mp4"),
                            output_path=output,
                            mode=mode,
                            srt_path=os.path.join(tmp, "subs.srt"),
                            subtitle_style=subtitle_style,
                            project_temp_dir=tmp,
                        )
                        if should_raise:
                            with self.assertRaises(RuntimeError):
                                workflow.run(**run_kwargs)
                        else:
                            workflow.run(**run_kwargs)

                    apply_mock.assert_called_once()
                    self.assertFalse(os.path.exists(pip_out))
                    self.assertFalse(os.path.exists(os.path.join(tmp, "pip_composited.mp4")))

    def test_embed_ass_subtitles_inline_pip_input_order_in_simple_and_logo_branches(self):
        import video_processor

        with tempfile.TemporaryDirectory() as tmp:
            base = os.path.join(tmp, "base.mp4")
            pip_source = os.path.join(tmp, "pip.mp4")
            ass_path = os.path.join(tmp, "sub.ass")
            logo_source = os.path.join(tmp, "logo.png")
            text_image = os.path.join(tmp, "text.png")
            audio_path = os.path.join(tmp, "voice.wav")
            for path in (base, pip_source, ass_path, logo_source, text_image, audio_path):
                with open(path, "wb") as handle:
                    handle.write(b"fake")
            pip = {
                "id": "pip_1",
                "source": pip_source,
                "start": 0.0,
                "end": 2.0,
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
            text_layer = {"path": text_image, "x": 10, "y": 20, "start": 0.5, "end": 2.5}
            logo_layer = {"source": logo_source, "x": 0, "y": 0, "opacity": 1.0, "rotation": 0}
            captured = []

            def fake_run(command, **kwargs):
                captured.append(list(command))
                return MagicMock(stderr="", returncode=0)

            with patch.object(video_processor, "_run_ffmpeg_command_with_progress", side_effect=fake_run), \
                 patch.object(video_processor, "get_video_duration", return_value=10.0), \
                 patch.object(video_processor, "get_video_dimensions", return_value=(320, 240)), \
                 patch.object(video_processor, "_has_audio_stream", return_value=True):
                for label, extra in (
                    ("simple", {}),
                    ("logo", {"logo_layers": [logo_layer]}),
                ):
                    with self.subTest(branch=label):
                        captured.clear()
                        ok = video_processor.embed_ass_subtitles(
                            video_path=base,
                            ass_path=ass_path,
                            output_path=os.path.join(tmp, "out.mp4"),
                            text_image_layers=[text_layer],
                            pip_layers=[pip],
                            audio_input_path=audio_path,
                            **extra,
                        )
                        self.assertTrue(ok)
                        cmd = captured[-1]
                        inputs = [cmd[i + 1] for i, token in enumerate(cmd) if token == "-i"]
                        self.assertEqual(inputs[0], base)
                        if label == "logo":
                            self.assertEqual(inputs[1], logo_source)
                            self.assertEqual(inputs[2], text_image)
                            self.assertEqual(inputs[3], pip_source)
                        else:
                            self.assertEqual(inputs[1], text_image)
                            self.assertEqual(inputs[2], pip_source)
                        self.assertEqual(inputs[-1], audio_path)
                        self.assertEqual(inputs.count(audio_path), 1)
                        audio_index = len(inputs) - 1
                        map_values = [cmd[i + 1] for i, token in enumerate(cmd) if token == "-map"]
                        self.assertIn(f"{audio_index}:a:0", map_values)
                        filter_complex = cmd[cmd.index("-filter_complex") + 1]
                        self.assertIn("[pip_composited]", filter_complex)
                        self.assertIn("[pip_src_0]", filter_complex)

    def test_embed_ass_subtitles_composites_pip_after_scale_chain_in_canvas_coords(self):
        import video_processor

        with tempfile.TemporaryDirectory() as tmp:
            base = os.path.join(tmp, "base.mp4")
            pip_source = os.path.join(tmp, "pip.mp4")
            ass_path = os.path.join(tmp, "sub.ass")
            logo_source = os.path.join(tmp, "logo.png")
            for path in (base, pip_source, ass_path, logo_source):
                with open(path, "wb") as handle:
                    handle.write(b"fake")
            pip = {
                "id": "pip_1",
                "source": pip_source,
                "start": 0.0,
                "end": 2.0,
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
            logo_layer = {"source": logo_source, "x": 0, "y": 0, "opacity": 1.0, "rotation": 0}
            captured = []

            def fake_run(command, **kwargs):
                captured.append(list(command))
                return MagicMock(stderr="", returncode=0)

            with patch.object(video_processor, "_run_ffmpeg_command_with_progress", side_effect=fake_run), \
                 patch.object(video_processor, "get_video_duration", return_value=10.0), \
                 patch.object(video_processor, "get_video_dimensions", return_value=(1280, 720)), \
                 patch.object(video_processor, "_has_audio_stream", return_value=True):
                for label, extra in (
                    ("simple", {}),
                    ("logo", {"logo_layers": [logo_layer]}),
                ):
                    with self.subTest(branch=label):
                        captured.clear()
                        ok = video_processor.embed_ass_subtitles(
                            video_path=base,
                            ass_path=ass_path,
                            output_path=os.path.join(tmp, "out.mp4"),
                            pip_layers=[pip],
                            target_width=404,
                            target_height=720,
                            output_scale_mode="fit",
                            **extra,
                        )
                        self.assertTrue(ok)
                        filter_complex = captured[-1][
                            captured[-1].index("-filter_complex") + 1
                        ]
                        self.assertLess(
                            filter_complex.index("[scaled]"),
                            filter_complex.index("[pip_composited]"),
                        )
                        self.assertIn("[scaled][pip_src_0]overlay=", filter_complex)
                        # 0.4 * 404x720 = 161.6x288 -> even-rounded 162x288;
                        # using the 1280x720 source would have produced 512x288.
                        self.assertIn("scale=162:288", filter_complex)
                        self.assertNotIn("scale=512:288", filter_complex)


@unittest.skipUnless(FFMPEG_AVAILABLE, "Bundled FFmpeg required")
class InlinePipEmbedIntegrationTests(unittest.TestCase):
    def test_embed_ass_subtitles_renders_base_pip_ass_and_audio_in_one_pass(self):
        import video_processor

        with tempfile.TemporaryDirectory() as tmp:
            base = os.path.join(tmp, "base.mp4")
            pip_clip = os.path.join(tmp, "pip.mp4")
            ass_path = os.path.join(tmp, "sub.ass")
            audio_path = os.path.join(tmp, "voice.wav")
            output = os.path.join(tmp, "out.mp4")
            _run_ffmpeg(
                "-f", "lavfi", "-i", "color=c=blue:s=320x240:r=24:d=1",
                "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
                "-an", base,
            )
            _run_ffmpeg(
                "-f", "lavfi", "-i", "color=c=red:s=160x120:r=24:d=1",
                "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=1",
                "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
                "-c:a", "aac", "-b:a", "128k", "-shortest", pip_clip,
            )
            _run_ffmpeg(
                "-f", "lavfi", "-i", "sine=frequency=660:sample_rate=48000:duration=1",
                "-c:a", "pcm_s16le", audio_path,
            )
            with open(ass_path, "w", encoding="utf-8") as handle:
                handle.write(
                    "[Script Info]\nScriptType: v4.00+\nPlayResX: 320\nPlayResY: 240\n"
                    "[V4+ Styles]\n"
                    "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n"
                    "Style: Default,Arial,20,&H00FFFFFF,&H00FFFFFF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,2,0,2,10,10,10,1\n"
                    "[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
                    "Dialogue: 0,0:00:00.00,0:00:01.00,Default,,0,0,0,,Hello\n"
                )
            pip = {
                "id": "pip_1",
                "source": pip_clip,
                "start": 0.0,
                "end": 1.0,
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
            ok = video_processor.embed_ass_subtitles(
                base,
                ass_path,
                output,
                pip_layers=[pip],
                audio_input_path=audio_path,
            )
            self.assertTrue(ok)
            self.assertTrue(os.path.isfile(output))
            self.assertGreater(os.path.getsize(output), 0)
            probe = subprocess.run(
                [FFPROBE, "-v", "error", "-show_entries", "stream=codec_type", "-of", "json", output],
                check=True,
                capture_output=True,
                timeout=30,
                **subprocess_hidden_kwargs(),
            )
            stream_types = {
                stream.get("codec_type")
                for stream in json.loads(probe.stdout).get("streams", [])
            }
            self.assertIn("video", stream_types)
            self.assertIn("audio", stream_types)

    def test_embed_ass_subtitles_9_16_fit_places_pip_in_output_canvas_space(self):
        import video_processor

        with tempfile.TemporaryDirectory() as tmp:
            base = os.path.join(tmp, "base.mp4")
            pip_clip = os.path.join(tmp, "pip.mp4")
            ass_path = os.path.join(tmp, "sub.ass")
            output = os.path.join(tmp, "out.mp4")
            _run_ffmpeg(
                "-f", "lavfi", "-i", "color=c=blue:s=320x180:r=24:d=1",
                "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
                "-an", base,
            )
            _run_ffmpeg(
                "-f", "lavfi", "-i", "color=c=red:s=160x120:r=24:d=1",
                "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
                "-an", pip_clip,
            )
            with open(ass_path, "w", encoding="utf-8") as handle:
                handle.write(
                    "[Script Info]\nScriptType: v4.00+\nPlayResX: 180\nPlayResY: 320\n"
                    "[V4+ Styles]\n"
                    "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n"
                    "Style: Default,Arial,20,&H00FFFFFF,&H00FFFFFF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,2,0,2,10,10,10,1\n"
                    "[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
                )
            pip = {
                "id": "pip_1",
                "source": pip_clip,
                "start": 0.0,
                "end": 1.0,
                "source_start": 0.0,
                "x": 0.5,
                "y": 0.75,
                "scale_x": 0.4,
                "scale_y": 0.2,
                "normalized": True,
                "opacity": 1.0,
                "chroma_key": {"enabled": False},
                "volume": 1.0,
                "muted": False,
            }
            ok = video_processor.embed_ass_subtitles(
                base,
                ass_path,
                output,
                pip_layers=[pip],
                target_width=180,
                target_height=320,
                output_scale_mode="fit",
            )
            self.assertTrue(ok)
            self.assertTrue(os.path.isfile(output))
            probe = subprocess.run(
                [
                    FFPROBE, "-v", "error", "-select_streams", "v:0",
                    "-show_entries", "stream=width,height", "-of", "json", output,
                ],
                check=True,
                capture_output=True,
                timeout=30,
                **subprocess_hidden_kwargs(),
            )
            video_stream = json.loads(probe.stdout)["streams"][0]
            self.assertEqual(
                (int(video_stream["width"]), int(video_stream["height"])),
                (180, 320),
            )
            frame = _frame_rgb(output, 0.5, width=180, height=320)
            # PiP occupies x=90..162, y=240..304 in output-canvas space.
            r, g, b = frame[272, 126]
            self.assertGreater(r, 180, f"PiP center must be red: {(r, g, b)}")
            self.assertLess(g, 60, f"PiP center must be red: {(r, g, b)}")
            self.assertLess(b, 60, f"PiP center must be red: {(r, g, b)}")
            # Left side at mid-height is inside the letterboxed source video.
            r, g, b = frame[160, 30]
            self.assertGreater(b, 180, f"Video slot must be blue: {(r, g, b)}")
            self.assertLess(r, 60, f"Video slot must be blue: {(r, g, b)}")
            # Lower-left corner is fit-mode padding outside both video and PiP.
            r, g, b = frame[272, 30]
            self.assertLess(r, 30, f"Letterbox padding must be black: {(r, g, b)}")
            self.assertLess(g, 30, f"Letterbox padding must be black: {(r, g, b)}")
            self.assertLess(b, 30, f"Letterbox padding must be black: {(r, g, b)}")


if __name__ == "__main__":
    unittest.main()
