import json
import subprocess
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PIL import Image
from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QWidget

import test_performance_queue as harness
from app.capcut.draft_export import DraftExporter
from app.layers.base import LayerType
from app.layers.image import ImageLayer
from app.layers.mask import MaskLayer
from app.layers.timeline import Track
from app.layers.transform import Transform
from app.video_processor import embed_ass_subtitles
from app.workflows.export_workflow import ExportWorkflow
from runtime_paths import bin_path
from ui.controllers.capcut_export_controller import capture_snapshot


class OverlayStackTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        harness.PerformanceQueueTests.setUpClass()

    @classmethod
    def tearDownClass(cls):
        harness.PerformanceQueueTests.tearDownClass()

    def test_subtitle_refresh_does_not_raise_a_covered_logo_again(self):
        from widgets import mpv_video_view

        events = []

        def overlay(name):
            return SimpleNamespace(isVisible=Mock(return_value=True), installEventFilter=Mock(),
                                   raise_=lambda: events.append(name), hide=Mock())

        view = SimpleNamespace(overlay_order=["logo", "mask", "text"], logo_overlay=overlay("logo"),
                               mask_overlay=overlay("mask"), subtitle_item=overlay("subtitle"))
        sync = mpv_video_view.MpvVideoView._sync_overlay_stack_order
        with patch.object(mpv_video_view, "_is_valid_qobject", return_value=True), \
                patch.object(mpv_video_view, "_should_suppress_overlay", return_value=False), \
                patch.object(mpv_video_view, "_is_own_popup_menu", return_value=False):
            sync(view)
            self.assertEqual(events, ["logo", "mask", "subtitle"])
            events.clear()
            for visible in (False, True, True, False, True):
                view.subtitle_item.isVisible.return_value = visible
                sync(view)
            self.assertEqual(events, ["subtitle"] * 3)

            events.clear()
            view.overlay_order = ["mask", "logo", "text"]
            sync(view)
            self.assertEqual(events, ["mask", "logo", "subtitle"])

    def test_drop_changes_render_order_and_round_trips(self):
        host = harness.PerformanceQueueTests()
        host.setUp()
        self.addCleanup(host.tearDown)
        source = host.source()
        gui = host.editor(source)
        gui.on_add_timeline_layer("blur")
        blur = next(layer for layer in gui.timeline._timeline.all_layers() if layer.type == LayerType.BLUR)
        self.assertGreater(blur.position_y, .75)
        img = host.root / "red.png"
        Image.new("RGB", (32, 32), "red").save(img)
        model = gui.timeline._timeline
        model.tracks.extend([
            Track(name="L1 Logo", type=LayerType.IMAGE, layers=[
                ImageLayer(source=str(img), end=1, transform=Transform(x=25, y=25, scale_x=2.5, scale_y=2.5)),
            ]),
            Track(name="M1", type=LayerType.MASK, layers=[
                MaskLayer(position_x=.25, position_y=.25, width=.5, height=.5, color="#00FF00", end=1),
            ]),
        ])
        gui.timeline._redraw()
        gui._sync_track_labels()
        bar = gui.track_label_bar
        start = QPoint(12, bar._track_top(bar._track_names.index("M1")) + 8)
        end = QPoint(12, bar._track_top(bar._track_names.index("L1 Logo")) + 8)
        QTest.mousePress(bar, Qt.LeftButton, pos=start)
        QTest.mouseMove(bar, end)
        self.assertEqual(model.overlay_order, [])
        QTest.mouseRelease(bar, Qt.LeftButton, pos=end)
        self.assertEqual(model.overlay_order[:2], ["logo", "mask"])
        order_before_pin_attempt = list(model.overlay_order)
        gui.move_overlay_track("B1", "M1", True)
        self.assertEqual(model.overlay_order, order_before_pin_attempt)
        self.assertEqual(gui.video_view.overlay_order, model.overlay_order)
        self.assertTrue(gui.video_view.mask_overlay._mask_fills)
        self.assertTrue(gui.undo_last_timeline_timing_edit())
        self.assertEqual(model.overlay_order, [])
        self.assertTrue(gui.redo_last_timeline_timing_edit())

        ass = host.root / "empty.ass"
        ass.write_text("[Script Info]\nScriptType: v4.00+\nPlayResX: 320\nPlayResY: 180\n[Events]\n"
                       "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n", encoding="utf-8")
        ffmpeg = bin_path("ffmpeg", "ffmpeg.exe")
        masks, logos, _, _ = ExportWorkflow(str(host.root))._extract_overlay_layers(gui.current_project_state)

        def rendered_center(order):
            dest = host.root / ("-".join(order) + ".mp4")
            cfg = dict(gui.get_video_filter_state(), overlay_order=order)
            self.assertTrue(embed_ass_subtitles(str(source), str(ass), str(dest), ffmpeg_path=ffmpeg,
                                               mask_regions=masks, logo_layers=logos, video_filter_state=cfg))
            pixels = subprocess.check_output([ffmpeg, "-v", "error", "-i", str(dest), "-frames:v", "1",
                                             "-pix_fmt", "rgb24", "-f", "rawvideo", "-"])
            offset = (90 * 320 + 160) * 3
            return pixels[offset:offset+3]

        self.assertGreater(rendered_center(["logo", "mask", "text"])[1], 220)
        self.assertGreater(rendered_center(["mask", "logo", "text"])[0], 220)
        out = host.root / "draft"
        DraftExporter(ffmpeg=ffmpeg, ffprobe=bin_path("ffmpeg", "ffprobe.exe")).export(capture_snapshot(gui), out)
        tracks = json.loads((out / "draft_content.json").read_text(encoding="utf-8"))["tracks"]
        order = [track["name"] for track in tracks]
        self.assertLess(order.index("L1 Logo"), order.index("M1 Overlay"))
        recipe = gui.video_layout_controller.saved.capture()
        self.assertEqual(recipe["overlay_order"], model.overlay_order)
        expected = list(model.overlay_order)
        gui.load_project_context(gui.current_project_state)
        self.assertEqual(gui.timeline._timeline.overlay_order, expected)
        gui.on_add_timeline_layer("text")
        from app.layers.stack import TRACK_GROUPS
        rows = [TRACK_GROUPS[track.name] for track in gui.timeline._timeline.tracks if track.name in TRACK_GROUPS]
        self.assertEqual(rows, list(reversed(expected)))
        gui._mask_track_preview_visible = False
        self.assertEqual(gui.preview_controller._extract_overlay_layers()[0], [])

    def test_mask_mapping_clips_to_slot_and_preserves_image_crop(self):
        from app.video_processor import _map_normalized_overlays_to_canvas

        layout = dict(template="frame", inset=20, video_height=70)
        region = dict(x=0, y=0, width=1, height=1, mode="image")
        mapped, = _map_normalized_overlays_to_canvas([region], 320, 180, 320, 180, "fill",
                                                     video_layout=layout, clip_to_video_slot=True)
        self.assertAlmostEqual(mapped["y"] * 180, 36)
        self.assertAlmostEqual(mapped["height"] * 180, 108)
        self.assertEqual(mapped["image_crop"], (248, 140, 0, 16))


class UnifiedOverlayHostTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_mpv_video_view_uses_single_top_level_overlay_host(self):
        from ui.widgets.mpv_video_view import MpvVideoView

        container = QWidget()
        view = None
        try:
            container.resize(800, 600)
            view = MpvVideoView(container, native_surface=False)
            view.setGeometry(0, 0, 640, 360)
            view.set_video_dimensions(1920, 1080)
            view.set_logo("", 0.1, 0.1, 0.2, 0.2)
            view.set_text_layers([{"id": "t1", "text": "Hello", "x": 100, "y": 100, "visible": True}])

            host = getattr(view, "_overlay_host", None)
            self.assertIsNotNone(host)
            self.assertIsNone(host.parentWidget())
            self.assertTrue(bool(host.windowFlags() & Qt.Tool))

            overlays = [
                view.subtitle_item,
                view.blur_overlay,
                view.mask_overlay,
                view.logo_overlay,
                view.text_overlay,
            ]
            for ov in overlays:
                self.assertIsNotNone(ov)
                self.assertIs(ov.parentWidget(), host)
                self.assertFalse(bool(ov.windowFlags() & Qt.Tool))

            tool_windows = [w for w in [host, *overlays] if bool(w.windowFlags() & Qt.Tool)]
            self.assertEqual(tool_windows, [host])
        finally:
            if view is not None:
                view.close()
                view.deleteLater()
            container.close()
            container.deleteLater()
            self.app.processEvents()

    def test_hosted_logo_and_mask_have_no_polling_sync_timer(self):
        from ui.widgets.mpv_video_view import MpvVideoView

        container = QWidget()
        view = None
        try:
            view = MpvVideoView(container, native_surface=False)
            view.set_logo("", 0.1, 0.1, 0.2, 0.2)
            view.set_mask_regions(
                [{"x": 0.2, "y": 0.2, "width": 0.3, "height": 0.2}],
                active_index=0,
                editable=False,
            )

            self.assertIsNone(view.logo_overlay._sync_timer)
            self.assertIsNone(view.mask_overlay._sync_timer)
        finally:
            if view is not None:
                view.close()
                view.deleteLater()
            container.close()
            container.deleteLater()
            self.app.processEvents()

    def test_host_visibility_and_click_through_follow_children(self):
        from ui.widgets.mpv_video_view import MpvVideoView

        container = QWidget()
        dummy_modal = QWidget()
        view = None
        try:
            container.resize(800, 600)
            view = MpvVideoView(container, native_surface=False)
            view.setGeometry(0, 0, 640, 360)

            with patch.object(QApplication, "activePopupWidget", return_value=None), \
                    patch.object(QApplication, "activeModalWidget", return_value=None):
                container.show()
                container.activateWindow()
                view.show()
                self.app.processEvents()
                view.set_video_dimensions(1920, 1080)

                self.assertFalse(view._overlay_host.isVisible())
                self.assertTrue(view._overlay_host.testAttribute(Qt.WA_TransparentForMouseEvents))

                view.subtitle_item.set_text("Caption")
                view.set_subtitle_editable(False)
                view.reposition_subtitle()
                view.subtitle_item.show()
                self.app.processEvents()

                self.assertTrue(view._overlay_host.isVisible())
                self.assertTrue(view._overlay_host.testAttribute(Qt.WA_TransparentForMouseEvents))

                view.set_subtitle_editable(True)
                view.reposition_subtitle()
                self.app.processEvents()

                self.assertTrue(view._overlay_host.isVisible())
                self.assertFalse(view._overlay_host.testAttribute(Qt.WA_TransparentForMouseEvents))

                container._project_loading_in_progress = True
                view._overlay_host.sync_to_view()
                self.assertFalse(view._overlay_host.isVisible())

                container._project_loading_in_progress = False
                view._overlay_host.sync_to_view()
                self.assertTrue(view._overlay_host.isVisible())

                with patch.object(QApplication, "activeModalWidget", return_value=dummy_modal):
                    view._overlay_host.sync_to_view()
                    self.assertFalse(view._overlay_host.isVisible())

                view._overlay_host.sync_to_view()
                self.assertTrue(view._overlay_host.isVisible())

                view._hide_all_overlays()
                self.app.processEvents()
                self.assertFalse(view._overlay_host.isVisible())
        finally:
            dummy_modal.close()
            dummy_modal.deleteLater()
            if view is not None:
                view.close()
                view.deleteLater()
            container.close()
            container.deleteLater()
            self.app.processEvents()

    def test_static_video_view_embeds_overlay_host_as_child_widget(self):
        from ui.widgets.performance_preview import StaticVideoView

        container = QWidget()
        view = None
        try:
            container.resize(800, 600)
            view = StaticVideoView(container)
            view.setGeometry(0, 0, 640, 360)
            view.set_logo("", 0.1, 0.1, 0.2, 0.2)
            view.set_text_layers([{"id": "t1", "text": "Hello", "x": 100, "y": 100, "visible": True}])

            self.assertIs(view._overlay_host.parentWidget(), view)
            self.assertFalse(bool(view._overlay_host.windowFlags() & Qt.Tool))

            overlays = [
                view.subtitle_item,
                view.blur_overlay,
                view.mask_overlay,
                view.logo_overlay,
                view.text_overlay,
            ]
            for ov in overlays:
                self.assertIsNotNone(ov)
                self.assertIs(ov.parentWidget(), view._overlay_host)
        finally:
            if view is not None:
                view.close()
                view.deleteLater()
            container.close()
            container.deleteLater()
            self.app.processEvents()

    def test_unselected_blur_and_mask_draw_no_chrome_until_editable(self):
        from ui.widgets.mpv_video_view import MpvVideoView

        def _has_painted_pixels(widget) -> bool:
            img = QImage(max(1, widget.width()), max(1, widget.height()), QImage.Format_ARGB32_Premultiplied)
            img.fill(Qt.transparent)
            widget.render(img)
            return any(bytes(img.constBits())[3::4])

        container = QWidget()
        view = None
        try:
            container.resize(800, 600)
            view = MpvVideoView(container, native_surface=False)
            view.setGeometry(0, 0, 640, 360)

            with patch.object(QApplication, "activePopupWidget", return_value=None), \
                    patch.object(QApplication, "activeModalWidget", return_value=None):
                container.show()
                view.show()
                self.app.processEvents()
                view.set_video_dimensions(1920, 1080)

                view.set_blur_regions_normalized([dict(x=0.25, y=0.25, width=0.5, height=0.5)])
                view.set_blur_edit_enabled(False)
                view.set_mask_regions(
                    [dict(x=0.25, y=0.25, width=0.5, height=0.5)],
                    active_index=0,
                    editable=False,
                )
                self.app.processEvents()

                self.assertFalse(_has_painted_pixels(view.blur_overlay))
                self.assertFalse(_has_painted_pixels(view.mask_overlay))

                view.set_blur_edit_enabled(True)
                view.set_mask_editable(True)
                self.app.processEvents()

                self.assertTrue(_has_painted_pixels(view.blur_overlay))
                self.assertTrue(_has_painted_pixels(view.mask_overlay))
        finally:
            if view is not None:
                view.close()
                view.deleteLater()
            container.close()
            container.deleteLater()
            self.app.processEvents()

    def test_preview_clip_masks_skip_rebuild_when_size_unchanged(self):
        from ui.widgets.mpv_video_view import MpvVideoView

        container = QWidget()
        view = None
        try:
            container.resize(900, 600)
            view = MpvVideoView(container, native_surface=False)
            view.setGeometry(0, 0, 640, 360)
            view.set_video_dimensions(1920, 1080)
            self.app.processEvents()

            with patch.object(view, "setMask") as view_mask, \
                    patch.object(view.video_surface, "setMask") as surf_mask:
                view._sync_preview_stack()
                view._sync_preview_stack()
                view_mask.assert_not_called()
                surf_mask.assert_not_called()

                view.setGeometry(0, 0, 800, 450)
                view.video_surface.setGeometry(view._video_surface_rect())
                view._sync_preview_stack()
                self.app.processEvents()

                self.assertEqual(view_mask.call_count, 1)
                self.assertEqual(surf_mask.call_count, 1)
        finally:
            if view is not None:
                view.close()
                view.deleteLater()
            container.close()
            container.deleteLater()
            self.app.processEvents()
