import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

PROJECT_ROOT = Path(__file__).resolve().parents[1]
for folder in (PROJECT_ROOT, PROJECT_ROOT / "app", PROJECT_ROOT / "ui"):
    sys.path.insert(0, str(folder))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, QPoint, QRectF, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QDoubleSpinBox,
    QFileDialog,
    QGridLayout,
    QLabel,
    QScrollArea,
)

from app.layers.base import LayerType
from app.layers.sync_bridge import (
    ensure_v1_a1_tracks,
    find_or_create_track,
    sync_blur_regions_to_layers,
    sync_segments_to_dub_subtitle_layers,
)
from app.layers.timeline import Timeline, Track
from ui.controllers.source_edits import SourceEdits
from ui.i18n import t
from ui.main_window import VideoTranslatorGUI
from ui.views.editor.timeline import EditorTimeline
from ui.views.editor.track_labels import TrackLabelBar
from ui.views.editor_stylesheet import EDITOR_STYLESHEET

app = QApplication.instance() or QApplication([])


class TestCompactTrackHeights(unittest.TestCase):
    def test_model_defaults_and_editor_constants(self):
        self.assertEqual(Track().height, 48)
        self.assertEqual(Track.from_dict({}).height, 48)
        self.assertEqual(Track.from_dict({"height": 120}).height, 120)
        self.assertEqual(EditorTimeline.RULER_HEIGHT, 30)
        self.assertEqual(EditorTimeline.TRACK_MIN_H, 28)
        self.assertEqual(EditorTimeline.TRACK_DEFAULT_H, 42)
        self.assertEqual(EditorTimeline.CHILD_TRACK_H, 38)
        self.assertEqual(EditorTimeline.MIN_PPS, 10)
        self.assertEqual(find_or_create_track(Timeline(), "X", LayerType.VIDEO).height, 48)

    def test_editor_default_tracks_are_compact(self):
        timeline = EditorTimeline()
        heights = {track.name: timeline._track_heights[track.id] for track in timeline._timeline.tracks}
        self.assertEqual(heights["V1 Video"], 54)
        self.assertEqual(heights["A1 Audio"], 44)

    def test_sync_bridge_compact_heights(self):
        model = Timeline(duration=5.0)
        sync_segments_to_dub_subtitle_layers(
            model, [{"start": 0.0, "end": 1.0, "text": "hello"}]
        )
        ts1 = next(track for track in model.tracks if track.name == "TS1")
        self.assertEqual(ts1.height, 52)

        sync_blur_regions_to_layers(
            model, [{"x": 0.1, "y": 0.1, "width": 0.2, "height": 0.2}]
        )
        b1 = next(track for track in model.tracks if track.name == "B1")
        self.assertEqual(b1.height, 38)

        ensure_v1_a1_tracks(model, "video.mp4", 5.0)
        by_name = {track.name: track for track in model.tracks}
        self.assertEqual(by_name["V1 Video"].height, 54)
        self.assertEqual(by_name["A1 Audio"].height, 44)

    def test_pip_track_created_with_compact_height(self):
        model = Timeline(duration=5.0, tracks=[
            Track(name="V1 Video", type=LayerType.VIDEO, height=54),
            Track(name="A1 Audio", type=LayerType.AUDIO, height=44),
        ])
        gui = SimpleNamespace(
            _preview_is_playing=lambda: False,
            timeline=SimpleNamespace(
                _timeline=model,
                source_tracks_edited=False,
                _selected_layer_id="",
            ),
            _push_timeline_undo_entry=lambda _entry: None,
        )
        stub = SimpleNamespace(
            gui=gui,
            tracks=lambda: model.tracks,
            apply=lambda _entry, _preview=False: None,
        )
        with tempfile.NamedTemporaryFile(suffix=".mp4", delete=False) as handle:
            path = handle.name
        try:
            ok = SourceEdits.add_pip_clip(
                stub,
                path,
                start=0.0,
                duration=1.0,
                probe_fn=lambda _p: {"has_video": True, "duration": 2.0, "has_audio": False},
            )
            self.assertTrue(ok)
            pip = next(track for track in model.tracks if track.name == "P1 PiP")
            self.assertEqual(pip.height, 44)
        finally:
            try:
                os.remove(path)
            except OSError:
                pass

    def test_legacy_saved_project_heights_are_normalized(self):
        cases = [
            ("V1 Video", 80, 54),
            ("V1", 80, 54),
            ("A1 Audio", 80, 44),
            ("TS1", 100, 52),
            ("TS2", 100, 52),
            ("A2 Music", 80, 40),
            ("P1 PiP", 80, 44),
            ("B1", 60, 38),
            ("M1", 80, 38),
            ("L1 Logo", 80, 38),
            ("I1 Image", 60, 38),
            ("T1 Text", 80, 38),
            ("Background", 55, 38),
            ("Background", 80, 38),
        ]
        for name, old, expected in cases:
            with self.subTest(name=name, height=old):
                track = SimpleNamespace(name=name, height=old)
                self.assertEqual(
                    VideoTranslatorGUI._normalize_compact_track_height(track),
                    expected,
                )
        for name in ("V1 Video", "A1 Audio", "TS1", "A2 Music", "P1 PiP", "B1", "Background"):
            with self.subTest(custom=name):
                track = SimpleNamespace(name=name, height=120)
                self.assertEqual(
                    VideoTranslatorGUI._normalize_compact_track_height(track),
                    120,
                )
        already = SimpleNamespace(name="V1 Video", height=54)
        self.assertEqual(VideoTranslatorGUI._normalize_compact_track_height(already), 54)


class TestCompactTrackLabelBar(unittest.TestCase):
    def setUp(self):
        self.bar = TrackLabelBar()
        self.bar.resize(TrackLabelBar.TRACK_HEADER_W, 500)
        self.names = ["TS1", "V1 Video", "A1 Audio", "M1", "L1 Logo"]
        self.heights = [52, 54, 44, 38, 38]
        self.bar.set_tracks(self.names, self.heights, [False] * 5, [False] * 5)
        self.bar.show()
        self.addCleanup(self.bar.close)

    def _center_y(self, name):
        index = self.names.index(name)
        return int(self.bar._track_top(index) + self.heights[index] / 2)

    def _click(self, name, x):
        QTest.mouseClick(
            self.bar,
            Qt.LeftButton,
            pos=QPoint(int(x), self._center_y(name)),
        )

    def test_header_width_and_hitboxes(self):
        self.assertEqual(TrackLabelBar.TRACK_HEADER_W, 146)
        width = TrackLabelBar.TRACK_HEADER_W

        muted, subtitles, locked, selected, links = [], [], [], [], []
        self.bar.muteToggled.connect(lambda n, s: muted.append((n, s)))
        self.bar.subtitleToggled.connect(lambda n, s: subtitles.append((n, s)))
        self.bar.lockToggled.connect(lambda n, s: locked.append((n, s)))
        self.bar.trackSelected.connect(selected.append)
        self.bar.sourceLinkToggled.connect(links.append)

        self._click("TS1", width - 55)
        self.assertEqual(muted[-1], ("TS1", True))
        self._click("TS1", width - 33)
        self.assertEqual(subtitles[-1], ("TS1", False))
        self._click("TS1", width - 10)
        self.assertEqual(locked[-1], ("TS1", True))
        self._click("A1 Audio", width - 37)
        self.assertEqual(muted[-1], ("A1 Audio", True))
        self._click("A1 Audio", width - 10)
        self.assertEqual(locked[-1], ("A1 Audio", True))
        self._click("V1 Video", 50)
        self.assertEqual(selected[-1], "V1 Video")

        point = self.bar._source_link_rect().center().toPoint()
        QTest.mouseClick(self.bar, Qt.LeftButton, pos=point)
        self.assertEqual(links, [False])

    def test_drag_handle_hitbox_moves_overlay_stack(self):
        moved = []
        self.bar.stackMoved.connect(lambda *args: moved.append(args))
        start = QPoint(12, self.bar._track_top(self.names.index("M1")) + 8)
        end = QPoint(12, self.bar._track_top(self.names.index("L1 Logo")) + 8)
        QTest.mousePress(self.bar, Qt.LeftButton, pos=start)
        QTest.mouseMove(self.bar, end)
        QTest.mouseRelease(self.bar, Qt.LeftButton, pos=end)
        self.assertEqual(len(moved), 1)
        self.assertEqual(moved[0][0], "M1")
        self.assertEqual(moved[0][1], "L1 Logo")


class TestCompactTimelineUI(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch("ui.main_window.QTimer.singleShot"))
        self.enterContext(patch("ui.main_window.apply_windows_dark_title_bar_impl"))
        self.gui = VideoTranslatorGUI()
        self.gui._initial_layout_finalized = True
        self.gui.setWindowState(Qt.WindowNoState)
        self.gui.resize(1920, 1080)
        self.gui.show()
        app.processEvents()

    def tearDown(self):
        self.gui.hide()
        self.gui._terminate_workers()
        self.gui.deleteLater()
        app.processEvents()

    def test_sidebar_collapse_tab_toggles_and_respects_review_mode(self):
        gui = self.gui
        scroll = gui.left_panel_scroll_area
        tab = gui.sidebar_collapse_tab
        self.assertFalse(hasattr(gui, "timeline_expand_btn"))
        self.assertEqual(tab.width(), 20)
        self.assertEqual(tab.cursor().shape(), Qt.PointingHandCursor)
        self.assertEqual(tab.toolTip(), t("Hide/show AI panel"))
        self.assertTrue(tab.isCheckable())
        self.assertTrue(tab.isChecked())

        tab.click()
        app.processEvents()
        self.assertFalse(scroll.isVisible())
        self.assertFalse(tab.isChecked())

        tab.click()
        app.processEvents()
        self.assertTrue(scroll.isVisible())
        self.assertTrue(tab.isChecked())

        # While review mode locks the panel, the collapse tab must keep the
        # panel visible and resync its own checked state.
        gui._review_mode_active = True
        tab.click()
        app.processEvents()
        self.assertTrue(scroll.isVisible())
        self.assertTrue(tab.isChecked())

        gui._review_mode_active = False
        tab.click()
        app.processEvents()
        self.assertFalse(scroll.isVisible())
        self.assertFalse(tab.isChecked())

        gui._review_mode_active = True
        tab.click()
        app.processEvents()
        self.assertFalse(scroll.isVisible())
        self.assertFalse(tab.isChecked())

    def test_compact_desktop_layout_metrics(self):
        gui = self.gui
        gui.set_workspace_layout_mode("landscape")
        for width, height in ((1920, 1080), (1536, 864)):
            with self.subTest(width=width, height=height):
                gui.resize(width, height)
                gui.apply_responsive_layout(width, height)
                app.processEvents()
                self.assertEqual(gui.left_panel_scroll_area.width(), 360)
                margins = gui.root_layout.contentsMargins()
                self.assertEqual(
                    (margins.left(), margins.top(), margins.right(), margins.bottom()),
                    (6, 6, 6, 6),
                )
                self.assertEqual(gui.root_layout.spacing(), 6)
                self.assertEqual(gui.content_layout.spacing(), 6)
                self.assertEqual(gui.run_all_btn.minimumHeight(), 34)
                self.assertEqual(gui.export_btn.minimumHeight(), 34)
                self.assertEqual(gui.more_actions_btn.minimumHeight(), 34)
                self.assertEqual(gui.video_inspector_card.maximumWidth(), 560)

    def test_compact_quick_layer_buttons_and_chrome(self):
        gui = self.gui
        gui.apply_responsive_layout(1920, 1080)
        app.processEvents()
        for name in (
            "blur_add_btn",
            "add_logo_btn",
            "add_pip_btn",
            "add_mask_btn",
            "add_text_btn",
            "add_background_btn",
            "ocr_region_btn",
            "ocr_translator_btn",
        ):
            with self.subTest(button=name):
                self.assertEqual(getattr(gui, name).height(), 34)
        self.assertEqual(gui.ocr_detect_btn.maximumHeight(), 34)
        self.assertEqual(gui.vertical_text_btn.height(), 30)
        self.assertEqual(gui.vertical_ocr_btn.height(), 30)
        self.assertEqual(gui.preview_timeline_splitter.handleWidth(), 5)
        self.assertEqual(gui.preview_workspace_widget.minimumHeight(), 280)
        self.assertEqual(gui.timeline_card.minimumHeight(), 280)

    def test_compact_stylesheet_density_tokens(self):
        for token in (
            "padding: 5px 11px",
            "padding: 5px 7px",
            "width: 8px",
            "border-radius: 8px",
        ):
            with self.subTest(token=token):
                self.assertIn(token, EDITOR_STYLESHEET)

    def test_inspector_cards_share_compact_margins(self):
        gui = self.gui
        gui.apply_responsive_layout(1920, 1080)
        from ui.controllers.pip_inspector_controller import controller as pip_controller
        pip_controller(gui).build_inspector()
        app.processEvents()
        for name in (
            "audio_inspector_card",
            "blur_inspector_card",
            "logo_inspector_card",
            "mask_inspector_card",
            "text_inspector_card",
            "video_inspector_card",
            "pip_inspector_card",
        ):
            with self.subTest(card=name):
                card = getattr(gui, name)
                self.assertIsNotNone(card)
                margins = card.layout().contentsMargins()
                self.assertEqual(
                    (margins.left(), margins.top(), margins.right(), margins.bottom()),
                    (8, 6, 8, 6),
                )
                self.assertEqual(card.layout().spacing(), 6)
        self.assertEqual(gui.subtitle_list_search_edit.minimumHeight(), 28)
        self.assertEqual(gui.subtitle_list_filter_combo.minimumHeight(), 28)

    def test_a1_audio_selection_opens_audio_inspector(self):
        from app.layers.audio import AudioLayer

        gui = self.gui
        model = gui.timeline._timeline
        a1 = next((track for track in model.tracks if track.name == "A1 Audio"), None)
        if a1 is None:
            a1 = Track(name="A1 Audio", type=LayerType.AUDIO)
            model.tracks.append(a1)
        layer = AudioLayer(
            id="a1-audit-layer",
            name="clip.wav",
            source="clip.wav",
            start=0.0,
            end=1.0,
        )
        a1.layers.append(layer)
        with patch.object(
            gui,
            "_show_audio_inspector_for_track",
            wraps=gui._show_audio_inspector_for_track,
        ) as show_audio:
            gui.on_timeline_layer_selected(layer.id)
        show_audio.assert_called_once()
        self.assertIs(show_audio.call_args.args[0], a1)
        self.assertIs(show_audio.call_args.args[1], layer)
        self.assertEqual(gui.inspector_stack.currentIndex(), 1)

    def test_ts1_edit_voice_actions_use_2x2_grid(self):
        gui = self.gui
        row = gui.inspector_voice_actions_row
        self.assertIsInstance(row, QGridLayout)
        self.assertEqual(row.horizontalSpacing(), 6)
        self.assertEqual(row.verticalSpacing(), 4)
        expected = {
            (0, 0): gui.restore_subtitle_timing_btn,
            (0, 1): gui.subtitle_merge_next_btn,
            (1, 0): gui.audio_inspector_regenerate_voice_btn,
            (1, 1): gui.subtitle_lock_cue_btn,
        }
        for (row_index, col_index), button in expected.items():
            with self.subTest(row=row_index, col=col_index):
                item = row.itemAtPosition(row_index, col_index)
                self.assertIsNotNone(item)
                self.assertIs(item.widget(), button)

    def test_add_layer_menu_items_are_translated_in_vietnamese(self):
        from ui import i18n

        previous = i18n._current_language
        i18n._current_language = "vi"
        gui = None
        try:
            with patch("ui.main_window.QTimer.singleShot"), patch(
                "ui.main_window.apply_windows_dark_title_bar_impl"
            ):
                gui = VideoTranslatorGUI()
            texts = [action.text() for action in gui._layer_menu.actions()]
            self.assertIn(t("Subtitle Segment"), texts)
            self.assertIn(t("Video Overlay (PiP)"), texts)
            self.assertIn(t("Background"), texts)
            self.assertIn(t("Text"), texts)
            self.assertIn(t("Logo / Watermark"), texts)
            self.assertIn(t("Blur"), texts)
            self.assertIn(t("Mask"), texts)
            self.assertNotEqual(t("Subtitle Segment"), "Subtitle Segment")
        finally:
            i18n._current_language = previous
            if gui is not None:
                gui.hide()
                gui._terminate_workers()
                gui.deleteLater()
                app.processEvents()

    def test_pip_inspector_pinned_header_and_collapsible_sections(self):
        from app.layers.video import VideoLayer
        from ui.controllers.pip_inspector_controller import controller as pip_controller

        gui = self.gui
        layer = VideoLayer(
            id="pip-audit-layer",
            name="pip.mp4",
            source="pip.mp4",
            start=0.0,
            end=2.0,
            filters={},
        )
        track = Track(name="P1 PiP", type=LayerType.VIDEO, layers=[layer])
        gui.timeline._timeline.tracks.append(track)
        ctrl = pip_controller(gui)
        ctrl.show(layer)
        app.processEvents()

        self.assertIs(gui.pip_inspector_card, ctrl.card)
        self.assertIs(gui.inspector_stack.currentWidget(), ctrl.scroll)
        self.assertIs(ctrl.scroll.widget(), ctrl.card)
        card_layout = ctrl.card.layout()
        self.assertEqual(
            (
                card_layout.contentsMargins().left(),
                card_layout.contentsMargins().top(),
                card_layout.contentsMargins().right(),
                card_layout.contentsMargins().bottom(),
            ),
            (8, 6, 8, 6),
        )
        self.assertGreaterEqual(card_layout.indexOf(ctrl.header_label), 0)
        self.assertIsInstance(ctrl.inner_scroll, QScrollArea)
        self.assertGreaterEqual(card_layout.indexOf(ctrl.inner_scroll), 0)
        self.assertFalse(ctrl.inner_scroll.isAncestorOf(ctrl.header_label))

        self.assertTrue(ctrl.chroma_toggle_btn.isCheckable())
        self.assertFalse(ctrl.chroma_toggle_btn.isChecked())
        self.assertTrue(ctrl.chroma_section.isHidden())
        self.assertTrue(ctrl.audio_toggle_btn.isCheckable())
        self.assertFalse(ctrl.audio_toggle_btn.isChecked())
        self.assertTrue(ctrl.audio_section.isHidden())

        ctrl.audio_toggle_btn.click()
        self.assertTrue(ctrl.audio_toggle_btn.isChecked())
        self.assertFalse(ctrl.audio_section.isHidden())
        ctrl.audio_toggle_btn.click()
        self.assertFalse(ctrl.audio_toggle_btn.isChecked())
        self.assertTrue(ctrl.audio_section.isHidden())

        layer.filters = {
            "chroma_key": {
                "enabled": True,
                "mode": "green",
                "color": "#00ff00",
                "similarity": 0.18,
                "blend": 0.08,
            }
        }
        ctrl.show(layer)
        self.assertTrue(ctrl.chroma_toggle_btn.isChecked())
        self.assertFalse(ctrl.chroma_section.isHidden())
        self.assertIn(t("Chroma Key"), ctrl.chroma_toggle_btn.text())

        layer.filters = {"chroma_key": {"enabled": False, "mode": "off"}}
        ctrl.show(layer)
        self.assertFalse(ctrl.chroma_toggle_btn.isChecked())
        self.assertTrue(ctrl.chroma_section.isHidden())

    def test_clip_speed_volume_transform_dialogs_have_units(self):
        from app.layers.transform import Transform

        gui = self.gui
        layer = SimpleNamespace(
            id="clip-audit",
            speed=1.5,
            volume=1.25,
            transform=Transform(
                x=10.0,
                y=20.0,
                scale_x=1.5,
                scale_y=0.5,
                rotation=45.0,
            ),
            flip_h=False,
            flip_v=False,
        )
        track = SimpleNamespace(name="V1 Video")
        captured = []

        def fake_exec(dialog):
            spins = {
                spin.objectName(): spin
                for spin in dialog.findChildren(QDoubleSpinBox)
            }
            labels = [
                label.text()
                for label in dialog.findChildren(QLabel)
                if label.objectName() == "helperLabel"
            ]
            captured.append((spins, labels))
            return QDialog.Rejected

        with patch.object(
            gui, "_selected_source_clip", return_value=(track, layer)
        ), patch.object(QDialog, "exec", fake_exec):
            self.assertFalse(gui.edit_selected_source_clip_speed())
            self.assertFalse(gui.edit_selected_source_clip_volume())
            self.assertFalse(gui.edit_selected_source_clip_transform())

        self.assertEqual(len(captured), 3)
        speed_spins, speed_labels = captured[0]
        speed_spin = speed_spins["sourceClipSpeedSpin"]
        self.assertEqual(speed_spin.decimals(), 2)
        self.assertEqual(speed_spin.suffix(), "×")
        self.assertIn(t("1.00× = original speed"), speed_labels)

        volume_spins, volume_labels = captured[1]
        volume_spin = volume_spins["sourceClipVolumeSpin"]
        self.assertEqual(volume_spin.decimals(), 2)
        self.assertEqual(volume_spin.suffix(), "×")
        self.assertIn(t("1.00× = original volume"), volume_labels)

        transform_spins, _labels = captured[2]
        expected_suffixes = {
            "sourceClipTransformXSpin": " px",
            "sourceClipTransformYSpin": " px",
            "sourceClipTransformScaleXSpin": "×",
            "sourceClipTransformScaleYSpin": "×",
            "sourceClipTransformRotationSpin": "°",
        }
        for name, suffix in expected_suffixes.items():
            with self.subTest(spin=name):
                spin = transform_spins[name]
                self.assertEqual(spin.decimals(), 2)
                self.assertEqual(spin.suffix(), suffix)

    def test_text_overlay_mask_expands_upward_for_outside_badge(self):
        from ui.widgets.mpv_video_view import _TextLayerOverlayWindow

        window = _TextLayerOverlayWindow()
        self.addCleanup(window.deleteLater)
        window._editable = True
        window._offset_x = 0.0
        window._offset_y = 0.0
        window._items = [{"id": "text-audit"}]
        rect = QRectF(100.0, 100.0, 200.0, 50.0)
        window._rect_for = lambda _item: (rect, None, None, [])
        window._update_mask()
        mask_rect = window.mask().boundingRect()
        self.assertGreaterEqual(rect.top() - mask_rect.top(), 20)
        self.assertLessEqual(mask_rect.left(), 96)

    def test_add_text_layer_shows_editable_overlay_and_raises_host(self):
        gui = self.gui
        with tempfile.NamedTemporaryFile(suffix=".mp4", delete=False) as handle:
            video_path = handle.name
        self.addCleanup(lambda: os.remove(video_path) if os.path.exists(video_path) else None)
        gui.video_path_edit.setText(video_path)
        gui.timeline._timeline.duration = 10.0

        gui.on_add_timeline_layer("text")
        app.processEvents()

        layer = gui._text_layers()[-1]
        self.assertEqual(gui._preview_edit_layer_id, layer.id)
        self.assertTrue(gui.video_view.text_overlay.isVisible())
        self.assertTrue(gui.video_view.text_overlay._editable)
        self.assertEqual(gui.video_view.text_overlay._active_id, layer.id)
        if gui.video_view._overlay_host is not None:
            self.assertTrue(gui.video_view._overlay_host.isVisible())
        self.assertIn("#0f172a", gui.text_inspector_color_btn.styleSheet())

        gui.video_view.text_overlay.set_editable(False)
        app.processEvents()
        self.assertTrue(gui.video_view.text_overlay.mask().isEmpty())
        self.assertTrue(gui.video_view.text_overlay.isVisible())

    def test_dark_dialog_titlebar_filter_is_idempotent_and_skips_file_dialog(self):
        from ui import main_window as main_window_module

        first = main_window_module._install_dark_dialog_titlebar_filter()
        second = main_window_module._install_dark_dialog_titlebar_filter()
        self.assertIsNotNone(first)
        self.assertIs(first, second)
        self.assertIs(getattr(app, "_capcap_dark_dialog_filter", None), first)

        dialog = QDialog()
        file_dialog = QFileDialog()
        self.addCleanup(dialog.deleteLater)
        self.addCleanup(file_dialog.deleteLater)
        with patch("ui.main_window.apply_windows_dark_title_bar_impl") as apply_mock:
            app.sendEvent(dialog, QEvent(QEvent.Show))
            app.sendEvent(file_dialog, QEvent(QEvent.Show))
        apply_mock.assert_called_once_with(dialog)


if __name__ == "__main__":
    unittest.main()
