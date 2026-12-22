"""Logo motion core, export expressions, preview animation, and UI tests."""
import ast
import math
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
for directory in (ROOT, ROOT / "app", ROOT / "ui"):
    if str(directory) not in sys.path:
        sys.path.insert(0, str(directory))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PIL import Image
from PySide6.QtWidgets import QApplication

from app.layers.base import LayerType
from app.layers.image import ImageLayer
from app.layers.logo_motion import (
    DEFAULT_LOGO_MOTION_SPEED,
    MAX_LOGO_MOTION_SPEED,
    MIN_LOGO_MOTION_SPEED,
    VALID_LOGO_MOTION_MODES,
    build_ffmpeg_logo_overlay_xy,
    evaluate_logo_motion,
    get_layer_logo_motion,
    is_logo_motion_active,
    normalize_logo_motion,
    set_layer_logo_motion,
)
from app.layers.transform import Transform
from app.workflows.export_workflow import ExportWorkflow


BASE_RECT = (0.2, 0.3, 0.2, 0.2)


def _make_png(path: Path, size=(16, 16), color=(255, 60, 60, 255)) -> str:
    Image.new("RGBA", size, color).save(path)
    return str(path)


def _ffmpeg_executable():
    try:
        import video_processor
        getter = getattr(video_processor, "get_ffmpeg_exe", None)
        if callable(getter):
            candidate = getter()
            if candidate and Path(candidate).is_file():
                return str(candidate)
    except Exception:
        pass
    return shutil.which("ffmpeg")


class LogoMotionCoreTests(unittest.TestCase):
    def test_normalize_and_layer_metadata_roundtrip(self):
        self.assertEqual(
            normalize_logo_motion(None),
            {"mode": "none", "speed": DEFAULT_LOGO_MOTION_SPEED},
        )
        self.assertEqual(
            normalize_logo_motion({"mode": "not-a-mode", "speed": 0.5}),
            {"mode": "none", "speed": 0.5},
        )
        self.assertEqual(
            normalize_logo_motion("malformed"),
            {"mode": "none", "speed": DEFAULT_LOGO_MOTION_SPEED},
        )
        self.assertEqual(normalize_logo_motion({"mode": "bounce", "speed": float("nan")})["speed"],
                         DEFAULT_LOGO_MOTION_SPEED)
        self.assertEqual(normalize_logo_motion({"mode": "bounce", "speed": float("inf")})["speed"],
                         DEFAULT_LOGO_MOTION_SPEED)
        self.assertEqual(normalize_logo_motion({"mode": "bounce", "speed": 100.0})["speed"],
                         MAX_LOGO_MOTION_SPEED)
        self.assertEqual(normalize_logo_motion({"mode": "bounce", "speed": -100.0})["speed"],
                         MIN_LOGO_MOTION_SPEED)
        self.assertEqual(normalize_logo_motion({"mode": "scroll_left", "speed": 0.123456})["speed"],
                         0.1235)
        for mode in VALID_LOGO_MOTION_MODES:
            normalized = normalize_logo_motion({"mode": mode, "speed": 0.5})
            self.assertEqual(normalized["mode"], mode)
            self.assertTrue(is_logo_motion_active(normalized) == (mode != "none"))

        layer = ImageLayer(name="Logo", source="logo.png")
        result = set_layer_logo_motion(layer, "bounce", speed=0.35)
        self.assertEqual(result, {"mode": "bounce", "speed": 0.35})
        self.assertEqual(get_layer_logo_motion(layer), {"mode": "bounce", "speed": 0.35})
        # Omitting speed preserves the existing layer speed.
        set_layer_logo_motion(layer, "scroll_right")
        self.assertEqual(get_layer_logo_motion(layer), {"mode": "scroll_right", "speed": 0.35})

        restored = ImageLayer.from_dict(layer.to_dict())
        self.assertEqual(get_layer_logo_motion(restored), {"mode": "scroll_right", "speed": 0.35})

        # Dict layers are supported too.
        dict_layer = {}
        set_layer_logo_motion(dict_layer, "diagonal", 0.4)
        self.assertEqual(dict_layer["metadata"]["motion"], {"mode": "diagonal", "speed": 0.4})
        self.assertEqual(get_layer_logo_motion(dict_layer), {"mode": "diagonal", "speed": 0.4})

    def test_evaluate_logo_motion_all_modes_and_continuity(self):
        x0, y0, w, h = BASE_RECT
        start = 1.0

        for t in (0.0, 0.5, 1.0, 2.5, 10.0):
            self.assertEqual(
                evaluate_logo_motion(x0, y0, w, h, t, start, {"mode": "none", "speed": 0.5}),
                (x0, y0),
            )

        for mode in VALID_LOGO_MOTION_MODES:
            for t in (0.0, 0.25, start):
                ex, ey = evaluate_logo_motion(
                    x0, y0, w, h, t, start, {"mode": mode, "speed": 0.5},
                )
                self.assertAlmostEqual(ex, x0, places=9, msg=f"mode={mode} t={t}")
                self.assertAlmostEqual(ey, y0, places=9, msg=f"mode={mode} t={t}")

        motion = {"mode": "scroll_right", "speed": 0.5}
        right_samples = [
            evaluate_logo_motion(x0, y0, w, h, start + i * 0.05, start, motion)
            for i in range(120)
        ]
        self.assertGreater(right_samples[1][0], right_samples[0][0])
        self.assertTrue(all(abs(y - y0) < 1e-9 for _, y in right_samples))
        self.assertTrue(all(-w - 1e-9 <= x < 1.0 for x, _ in right_samples))
        right_xs = [x for x, _ in right_samples]
        self.assertTrue(any(b > a for a, b in zip(right_xs, right_xs[1:])))
        wraps = [i for i in range(1, len(right_xs)) if right_xs[i] < right_xs[i - 1]]
        self.assertTrue(wraps)
        self.assertGreater(right_xs[wraps[0] - 1], 0.9)

        motion = {"mode": "scroll_left", "speed": 0.5}
        left_samples = [
            evaluate_logo_motion(x0, y0, w, h, start + i * 0.05, start, motion)
            for i in range(120)
        ]
        self.assertLess(left_samples[1][0], left_samples[0][0])
        self.assertTrue(all(abs(y - y0) < 1e-9 for _, y in left_samples))
        self.assertTrue(all(-w - 1e-9 <= x < 1.0 for x, _ in left_samples))
        left_xs = [x for x, _ in left_samples]
        wraps = [i for i in range(1, len(left_xs)) if left_xs[i] > left_xs[i - 1]]
        self.assertTrue(wraps)
        self.assertLess(left_xs[wraps[0] - 1], -w + 0.1)

        for mode in ("scroll_down", "scroll_up"):
            motion = {"mode": mode, "speed": 0.5}
            samples = [
                evaluate_logo_motion(x0, y0, w, h, start + i * 0.05, start, motion)
                for i in range(120)
            ]
            self.assertTrue(all(abs(x - x0) < 1e-9 for x, _ in samples))
            self.assertTrue(all(-h - 1e-9 <= y < 1.0 for _, y in samples))
            ys = [y for _, y in samples]
            if mode == "scroll_down":
                self.assertGreater(ys[1], ys[0])
                self.assertTrue(any(b < a for a, b in zip(ys, ys[1:])))
            else:
                self.assertLess(ys[1], ys[0])
                self.assertTrue(any(b > a for a, b in zip(ys, ys[1:])))

        motion = {"mode": "diagonal", "speed": 0.5}
        diag = [
            evaluate_logo_motion(x0, y0, w, h, start + i * 0.05, start, motion)
            for i in range(120)
        ]
        self.assertGreater(diag[1][0], diag[0][0])
        self.assertGreater(diag[1][1], diag[0][1])
        self.assertTrue(all(-w - 1e-9 <= x < 1.0 for x, _ in diag))
        self.assertTrue(all(-h - 1e-9 <= y < 1.0 for _, y in diag))
        self.assertTrue(any(b[0] < a[0] for a, b in zip(diag, diag[1:])))
        self.assertTrue(any(b[1] < a[1] for a, b in zip(diag, diag[1:])))

        motion = {"mode": "bounce", "speed": 0.5}
        bounce = [
            evaluate_logo_motion(x0, y0, w, h, start + i * 0.01, start, motion)
            for i in range(200)
        ]
        max_x = 1.0 - w
        max_y = 1.0 - h
        for x, y in bounce:
            self.assertGreaterEqual(x, -1e-9)
            self.assertLessEqual(x, max_x + 1e-9)
            self.assertGreaterEqual(y, -1e-9)
            self.assertLessEqual(y, max_y + 1e-9)
        xs = [x for x, _ in bounce]
        ys = [y for _, y in bounce]
        self.assertGreater(max(xs), max_x - 1e-3)
        self.assertGreater(max(ys), max_y - 1e-3)
        # Direction reverses after hitting an edge (the DVD bounce).
        dx = [b - a for a, b in zip(xs, xs[1:])]
        dy = [b - a for a, b in zip(ys, ys[1:])]
        self.assertTrue(any(a > 1e-9 and b < -1e-9 for a, b in zip(dx, dx[1:])))
        self.assertTrue(any(a > 1e-9 and b < -1e-9 for a, b in zip(dy, dy[1:])))

    def test_ffmpeg_overlay_xy_legacy_and_motion_expressions(self):
        self.assertEqual(
            build_ffmpeg_logo_overlay_xy(192, 108, 64, 48, 960, 540, 0.0, {"mode": "none", "speed": 0.5}),
            "192:108",
        )
        self.assertEqual(
            build_ffmpeg_logo_overlay_xy(192, 108, 64, 48, 960, 540, 0.0, None),
            "192:108",
        )

        for mode in ("scroll_right", "scroll_left", "scroll_down", "scroll_up", "diagonal", "bounce"):
            expr = build_ffmpeg_logo_overlay_xy(
                192, 108, 64, 48, 960, 540, 0.5, {"mode": mode, "speed": 0.35},
            )
            self.assertTrue(expr.startswith("x='"), msg=f"{mode}: {expr}")
            self.assertIn("':y='", expr)
            self.assertTrue(expr.endswith("'"), msg=f"{mode}: {expr}")
            if mode in ("scroll_right", "scroll_left", "diagonal"):
                self.assertIn("mod(mod(", expr)
                self.assertIn(",W+w)+W+w,W+w)-w", expr)
            if mode in ("scroll_down", "scroll_up", "diagonal"):
                self.assertIn(",H+h)+H+h,H+h)-h", expr)
            if mode == "bounce":
                self.assertIn("abs(mod(", expr)

        with tempfile.TemporaryDirectory() as tmp:
            png = _make_png(Path(tmp) / "logo.png")
            filter_parts = []
            result_label = __import__(
                "app.video_processor", fromlist=["_append_logo_image_parts"]
            )._append_logo_image_parts(
                filter_parts,
                "0:v",
                [{
                    "source": png,
                    "x": 0.1, "y": 0.2, "width": 0.1, "height": 0.15,
                    "opacity": 1.0, "rotation": 0.0, "start": 0.0, "end": 1.0,
                    "motion": {"mode": "scroll_left", "speed": 0.35},
                }],
                320, 180,
            )
            self.assertEqual(result_label, "with_logo0")
            overlay_part = next(part for part in filter_parts if "overlay=" in part)
            self.assertIn("mod(mod(", overlay_part)
            self.assertIn("x='", overlay_part)

            ffmpeg = _ffmpeg_executable()
            if not ffmpeg:
                self.skipTest("FFmpeg not available")
            for mode in ("scroll_left", "bounce"):
                expr = build_ffmpeg_logo_overlay_xy(
                    logo_x=32, logo_y=18, logo_w=16, logo_h=16,
                    video_w=160, video_h=90, start_seconds=0.0,
                    motion={"mode": mode, "speed": 0.5},
                )
                command = [
                    ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
                    "-f", "lavfi", "-i", "color=c=black:s=160x90:d=0.2:r=25",
                    "-loop", "1", "-i", png,
                    "-filter_complex", f"[0:v][1:v]overlay={expr}",
                    "-t", "0.2", "-f", "null", "-",
                ]
                result = subprocess.run(
                    command, capture_output=True, text=True, timeout=30,
                )
                self.assertEqual(
                    result.returncode, 0,
                    msg=f"FFmpeg failed for {mode}: {result.stderr}\n{command}",
                )


class LogoMotionExportAndUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import test_performance_queue as harness
        cls.harness = harness
        harness.PerformanceQueueTests.setUpClass()
        cls.app = QApplication.instance() or QApplication([])

    @classmethod
    def tearDownClass(cls):
        cls.harness.PerformanceQueueTests.tearDownClass()

    def test_export_workflow_extracts_logo_motion(self):
        state = SimpleNamespace(
            settings={},
            project_root=".",
            artifacts={
                "timeline": {
                    "tracks": [{
                        "type": "image",
                        "name": "L1 Logo",
                        "layers": [{
                            "visible": True,
                            "source": "logo.png",
                            "transform": {"x": 10.0, "y": 20.0, "scale_x": 1.0, "scale_y": 1.0},
                            "opacity": 1.0,
                            "start": 0.0,
                            "end": 5.0,
                            "metadata": {"motion": {"mode": "scroll_left", "speed": 0.35}},
                        }],
                    }],
                }
            },
        )
        with tempfile.TemporaryDirectory() as tmp:
            workflow = ExportWorkflow(tmp)
            _masks, logo_layers, _texts, _blurs = workflow._extract_overlay_layers(state)
        self.assertEqual(len(logo_layers), 1)
        self.assertEqual(logo_layers[0]["motion"], {"mode": "scroll_left", "speed": 0.35})

    def test_preview_animated_logo_fast_path_and_inspector_controls(self):
        from widgets.mpv_video_view import _LogoRegionOverlayWindow
        from app.layers.sync_bridge import find_or_create_track
        from ui.main_window import VideoTranslatorGUI

        # Overlay in-place position updates (no pixmap reload or view resync).
        overlay = _LogoRegionOverlayWindow()
        overlay.add_logo(0.1, 0.2, 0.3, 0.4)
        regions_list = overlay._regions
        self.assertTrue(overlay.set_logo_positions([(0.2, 0.3, 0.4, 0.5)]))
        self.assertIs(overlay._regions, regions_list)
        self.assertAlmostEqual(regions_list[0].x(), 0.2)
        self.assertAlmostEqual(regions_list[0].y(), 0.3)
        self.assertAlmostEqual(regions_list[0].width(), 0.4)
        self.assertAlmostEqual(regions_list[0].height(), 0.5)
        self.assertFalse(overlay.set_logo_positions([(0.2, 0.3, 0.4, 0.5)]))
        overlay.deleteLater()

        # Fast-path animation only touches video_view.update_logo_positions.
        update_fn = Mock()
        gui = SimpleNamespace(
            _animated_logo_entries=[{
                "layer": object(),
                "x": 0.2, "y": 0.3, "width": 0.2, "height": 0.2,
                "start": 0.0,
                "motion": {"mode": "scroll_right", "speed": 0.15},
            }],
            _logo_track_preview_visible=True,
            video_view=SimpleNamespace(update_logo_positions=update_fn),
        )
        VideoTranslatorGUI._update_animated_logo_preview(gui, 0.0)
        first_rects = update_fn.call_args[0][0]
        VideoTranslatorGUI._update_animated_logo_preview(gui, 2.0)
        second_rects = update_fn.call_args[0][0]
        self.assertNotEqual(first_rects[0][0], second_rects[0][0])
        expected_x, expected_y = evaluate_logo_motion(
            0.2, 0.3, 0.2, 0.2, 2.0, 0.0, {"mode": "scroll_right", "speed": 0.15},
        )
        self.assertAlmostEqual(second_rects[0][0], expected_x)
        self.assertAlmostEqual(second_rects[0][1], expected_y)

        update_fn.reset_mock()
        empty_gui = SimpleNamespace(
            _animated_logo_entries=[],
            _logo_track_preview_visible=True,
            video_view=SimpleNamespace(update_logo_positions=update_fn),
        )
        VideoTranslatorGUI._update_animated_logo_preview(empty_gui, 1.0)
        update_fn.assert_not_called()

        # Full editor inspector wiring and controller sync.
        host = self.harness.PerformanceQueueTests()
        host.setUp()
        self.addCleanup(host.tearDown)
        editor = host.editor(host.source())
        track = find_or_create_track(editor.timeline._timeline, "L1 Logo", LayerType.IMAGE, 80)
        layer = ImageLayer(
            source=str(ROOT / "assets" / "capcap.png"),
            start=0.0, end=0.8,
            transform=Transform(x=25.0, y=25.0),
        )
        track.layers.append(layer)
        editor.timeline._selected_layer_id = layer.id
        editor._logo_overlay_layer = layer
        editor._show_logo_inspector_for_track(track, layer)

        combo = editor.logo_inspector_motion_combo
        slider = editor.logo_inspector_motion_speed_slider
        value_label = editor.logo_inspector_motion_speed_value_label
        self.assertEqual(combo.currentData(), "none")
        self.assertFalse(slider.isEnabled())
        self.assertEqual(slider.value(), 15)
        self.assertEqual(value_label.text(), "15%")

        with patch.object(editor, "refresh_timed_layer_preview") as refresh, \
                patch.object(editor, "schedule_timeline_project_persist") as persist:
            bounce_index = combo.findData("bounce")
            self.assertGreaterEqual(bounce_index, 0)
            combo.setCurrentIndex(bounce_index)
            self.assertEqual(layer.metadata["motion"]["mode"], "bounce")
            self.assertTrue(slider.isEnabled())
            refresh.assert_called_once()
            persist.assert_called_once()
            self.assertIsNone(getattr(editor, "_timed_layer_preview_signature", None))

            refresh.reset_mock()
            persist.reset_mock()
            slider.setValue(40)
            self.assertEqual(layer.metadata["motion"], {"mode": "bounce", "speed": 0.4})
            self.assertEqual(value_label.text(), "40%")
            refresh.assert_called_once()
            persist.assert_called_once()

            refresh.reset_mock()
            persist.reset_mock()
            combo.setCurrentIndex(combo.findData("none"))
            self.assertEqual(layer.metadata["motion"]["mode"], "none")
            self.assertFalse(slider.isEnabled())
            refresh.assert_called_once()
            persist.assert_called_once()

        # Re-showing inspector syncs a preconfigured layer speed/mode.
        set_layer_logo_motion(layer, "bounce", speed=0.35)
        editor._show_logo_inspector_for_track(track, layer)
        self.assertEqual(combo.currentData(), "bounce")
        self.assertTrue(slider.isEnabled())
        self.assertEqual(slider.value(), 35)
        self.assertEqual(value_label.text(), "35%")

    def test_text_layer_motion_export_and_ffmpeg_filter(self):
        state = SimpleNamespace(
            settings={},
            project_root=".",
            artifacts={
                "timeline": {
                    "tracks": [{
                        "type": "text",
                        "name": "T1 Text",
                        "layers": [{
                            "visible": True,
                            "text": "Moving caption",
                            "transform": {"x": 0.5, "y": 0.5, "scale_x": 1.0, "scale_y": 1.0},
                            "start": 0.0,
                            "end": 2.0,
                            "metadata": {"motion": {"mode": "scroll_right", "speed": 0.25}},
                        }],
                    }],
                }
            },
        )
        with tempfile.TemporaryDirectory() as tmp:
            workflow = ExportWorkflow(tmp)
            extract = getattr(workflow, "_extract_overlay_regions", None) or workflow._extract_overlay_layers
            _masks, _logos, text_layers, _blurs = extract(state)
        self.assertEqual(len(text_layers), 1)
        self.assertEqual(text_layers[0]["motion"], {"mode": "scroll_right", "speed": 0.25})

        vp = __import__("app.video_processor", fromlist=["_append_text_image_filter_parts"])
        base_layer = {
            "x": 100, "y": 200, "width": 40, "height": 20,
            "canvas_w": 320, "canvas_h": 180,
            "start": 0.0, "end": 0.0,
        }
        filter_parts = []
        vp._append_text_image_filter_parts(
            filter_parts, "0:v",
            [dict(base_layer, motion={"mode": "none", "speed": 0.5})],
            1, 320, 180,
        )
        overlay_part = next(part for part in filter_parts if "overlay=" in part)
        self.assertEqual(overlay_part, "[0:v][text_image_0]overlay=100:200[with_text_image_0]")

        for mode in ("scroll_right", "bounce"):
            filter_parts = []
            vp._append_text_image_filter_parts(
                filter_parts, "0:v",
                [dict(base_layer, width=40, height=20,
                      motion={"mode": mode, "speed": 0.25})],
                1, 320, 180,
            )
            overlay_part = next(part for part in filter_parts if "overlay=" in part)
            self.assertIn("overlay=x='", overlay_part)
            self.assertIn("':y='", overlay_part)

        ffmpeg = _ffmpeg_executable()
        if not ffmpeg:
            self.skipTest("FFmpeg not available")
        with tempfile.TemporaryDirectory() as tmp:
            png = _make_png(Path(tmp) / "caption.png", size=(40, 20))
            moving_layer = {
                "x": 32, "y": 18, "width": 40, "height": 20,
                "canvas_w": 320, "canvas_h": 180,
                "start": 0.0, "end": 0.2,
                "motion": {"mode": "scroll_right", "speed": 0.25},
            }
            filter_parts = []
            final_label = vp._append_text_image_filter_parts(
                filter_parts, "0:v", [moving_layer], 1, 320, 180,
            )
            command = [
                ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
                "-f", "lavfi", "-i", "color=c=black:s=320x180:d=0.2:r=25",
                "-loop", "1", "-i", png,
                "-filter_complex", ";".join(filter_parts),
                "-map", f"[{final_label}]",
                "-t", "0.2", "-f", "null", "-",
            ]
            result = subprocess.run(command, capture_output=True, text=True, timeout=30)
            self.assertEqual(
                result.returncode, 0,
                msg=f"FFmpeg text overlay failed: {result.stderr}\n{command}",
            )

    def test_text_overlay_motion_preview_and_inspector_wiring(self):
        from widgets.mpv_video_view import _TextLayerOverlayWindow
        from app.layers.sync_bridge import find_or_create_track
        from app.layers.text import TextLayer
        from ui.main_window import VideoTranslatorGUI

        overlay = _TextLayerOverlayWindow()
        try:
            static_item = {
                "text": "Caption", "font_name": "Arial", "font_size": 36,
                "x": 0.5, "y": 0.5, "start": 0.0,
                "motion": {"mode": "none", "speed": 0.5},
            }
            moving_item = dict(
                static_item,
                motion={"mode": "scroll_right", "speed": 0.25},
            )
            overlay._items = [static_item]
            self.assertFalse(overlay.set_playback_time(0.5))

            overlay._items = [moving_item]
            overlay._playback_time_seconds = -1.0
            self.assertTrue(overlay.set_playback_time(0.0))
            base_rect = overlay._evaluated_layout(moving_item, 320, 180).rect
            self.assertTrue(overlay.set_playback_time(2.0))
            shifted_rect = overlay._evaluated_layout(moving_item, 320, 180).rect
            self.assertNotEqual(
                (base_rect.x(), base_rect.y()),
                (shifted_rect.x(), shifted_rect.y()),
            )
            self.assertFalse(overlay.set_playback_time(2.0))
        finally:
            overlay.deleteLater()

        host = self.harness.PerformanceQueueTests()
        host.setUp()
        self.addCleanup(host.tearDown)
        editor = host.editor(host.source())
        track = find_or_create_track(editor.timeline._timeline, "T1 Text", LayerType.TEXT, 80)
        layer = TextLayer(
            name="Caption", text="Hello", start=0.0, end=2.0,
            transform=Transform(x=50.0, y=50.0),
        )
        track.layers.append(layer)
        editor.timeline._selected_layer_id = layer.id
        editor._show_text_inspector_for_track(track, layer)

        combo = editor.text_inspector_motion_combo
        slider = editor.text_inspector_motion_speed_slider
        value_label = editor.text_inspector_motion_speed_value_label
        self.assertEqual(combo.currentData(), "none")
        self.assertFalse(slider.isEnabled())

        with patch.object(editor, "_refresh_text_layer_preview") as refresh, \
                patch.object(editor, "schedule_timeline_project_persist") as persist:
            diagonal_index = combo.findData("diagonal")
            self.assertGreaterEqual(diagonal_index, 0)
            combo.setCurrentIndex(diagonal_index)
            self.assertEqual(layer.metadata["motion"]["mode"], "diagonal")
            self.assertTrue(slider.isEnabled())
            refresh.assert_called_once()
            persist.assert_called_once()

            refresh.reset_mock()
            persist.reset_mock()
            slider.setValue(40)
            self.assertEqual(layer.metadata["motion"], {"mode": "diagonal", "speed": 0.4})
            self.assertEqual(value_label.text(), "40%")
            refresh.assert_called_once()
            persist.assert_called_once()

            refresh.reset_mock()
            persist.reset_mock()
            combo.setCurrentIndex(combo.findData("none"))
            self.assertEqual(layer.metadata["motion"]["mode"], "none")
            self.assertFalse(slider.isEnabled())
            refresh.assert_called_once()
            persist.assert_called_once()

    def test_logo_motion_i18n_vietnamese(self):
        from ui.i18n import VI_TRANSLATIONS

        self.assertEqual(VI_TRANSLATIONS["Motion"], "Chuyển động")
        self.assertEqual(VI_TRANSLATIONS["Bounce (DVD)"], "Nảy khung (DVD)")
        self.assertEqual(VI_TRANSLATIONS["Static"], "Tĩnh")
        source = (ROOT / "ui" / "i18n.py").read_text(encoding="utf-8")
        tree = ast.parse(source)
        keys = None
        for node in ast.walk(tree):
            targets = []
            if isinstance(node, ast.Assign):
                targets = node.targets
            elif isinstance(node, ast.AnnAssign):
                targets = [node.target]
            for target in targets:
                if isinstance(target, ast.Name) and target.id == "VI_TRANSLATIONS":
                    self.assertIsInstance(node.value, ast.Dict)
                    keys = [
                        value.value for value in node.value.keys
                        if isinstance(value, ast.Constant) and isinstance(value.value, str)
                    ]
        self.assertIsNotNone(keys)
        # Every logo-motion key (including the pre-existing "Static") must
        # appear exactly once so the new Step 2 entries added no duplicates.
        motion_keys = (
            "Static",
            "Motion",
            "Motion speed",
            "Left → Right",
            "Right → Left",
            "Top → Bottom",
            "Bottom → Top",
            "Diagonal ↘",
            "Bounce (DVD)",
            "Choose a continuous watermark motion direction for the logo.",
            "Movement speed across the video frame (% of frame per second).",
        )
        for key in motion_keys:
            self.assertEqual(keys.count(key), 1, msg=f"Duplicate/missing key: {key}")

    def test_logo_overlay_clips_instead_of_squashing_at_frame_edge(self):
        from PySide6.QtCore import QRectF
        from PySide6.QtGui import QColor, QImage, QPixmap
        from ui.widgets.mpv_video_view import _LogoRegionOverlayWindow

        app = QApplication.instance() or QApplication([])
        _ = app
        # Left half red, right half blue. When half past the right edge
        # (x=0.9, w=0.2), only the red left half must remain visible (no blue).
        src = QImage(40, 20, QImage.Format_ARGB32)
        src.fill(QColor(255, 0, 0, 255))
        for px in range(20, 40):
            for py in range(20):
                src.setPixelColor(px, py, QColor(0, 0, 255, 255))

        class _FakeView:
            def get_preview_canvas_rect(self):
                return QRectF(0.0, 0.0, 100.0, 50.0)

        overlay = _LogoRegionOverlayWindow()
        self.addCleanup(overlay.deleteLater)
        overlay._target_view = _FakeView()
        overlay.resize(100, 50)
        overlay._source_display_rect = lambda: QRectF(0.0, 0.0, 100.0, 50.0)
        overlay._visible_canvas_rect = lambda: QRectF(0.0, 0.0, 100.0, 50.0)
        overlay._regions = [QRectF(0.9, 0.2, 0.2, 0.4)]
        overlay._logo_items = [{"pixmap": QPixmap.fromImage(src), "opacity": 1.0, "rotation": 0.0}]
        overlay._editable = False
        overlay.show()

        rendered = overlay.grab().toImage()
        sample = rendered.pixelColor(95, 25)
        self.assertGreater(sample.red(), 200)
        self.assertLess(sample.blue(), 50)

        # Same check crossing the left edge (x=-0.1, w=0.2): only blue remains.
        overlay._regions = [QRectF(-0.1, 0.2, 0.2, 0.4)]
        overlay.update()
        rendered_left = overlay.grab().toImage()
        sample_left = rendered_left.pixelColor(5, 25)
        self.assertGreater(sample_left.blue(), 200)
        self.assertLess(sample_left.red(), 50)


if __name__ == "__main__":
    unittest.main()
