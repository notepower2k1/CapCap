"""Offscreen regression tests for the Skydive UI audit fixes (Worker 1)."""

from __future__ import annotations

import os
from pathlib import Path
import sys
import tempfile
import unittest
import uuid
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[1]
for directory in (ROOT, ROOT / "app", ROOT / "ui", ROOT / "tests"):
    if str(directory) not in sys.path:
        sys.path.insert(0, str(directory))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QLabel,
    QTableWidget,
    QVBoxLayout,
    QWidget,
)

class _UILogicTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app._capcap_test_mode = True

    def _process(self):
        self.app.processEvents()


class ContextDropdownTests(_UILogicTests):
    def test_context_mode_dropdown_is_stacked_with_item_and_current_tooltips(self):
        from ui.controllers.character_controller import CharacterController

        gui = QWidget()
        gui.current_segments = []
        gui.current_project_state = None
        gui.get_transcription_engine = lambda: "whisper"
        controller = CharacterController(gui)
        panel = controller.build_panel()
        try:
            layout = panel.layout()
            self.assertIsNotNone(layout.itemAt(1).layout())
            mode_layout = layout.itemAt(1).layout()
            self.assertIsInstance(mode_layout, QVBoxLayout)
            margins = mode_layout.contentsMargins()
            self.assertEqual((margins.left(), margins.top(), margins.right(), margins.bottom()), (18, 0, 0, 0))
            self.assertEqual(mode_layout.spacing(), 3)
            self.assertIs(mode_layout.itemAt(0).widget(), controller.diarization_mode_label)
            combo = gui.speaker_diarization_mode_combo
            self.assertIsInstance(combo, QComboBox)
            self.assertIs(mode_layout.itemAt(1).widget(), combo)
            self.assertEqual(combo.sizeAdjustPolicy(), QComboBox.AdjustToMinimumContentsLengthWithIcon)
            self.assertEqual(combo.minimumContentsLength(), 10)

            self.assertGreaterEqual(combo.count(), 2)
            for index in range(combo.count()):
                self.assertEqual(
                    combo.itemData(index, Qt.ToolTipRole),
                    combo.itemText(index),
                )
            self.assertEqual(combo.toolTip(), combo.currentText())
            combo.setCurrentIndex(1)
            self._process()
            self.assertEqual(combo.toolTip(), combo.itemText(1))
            combo.setCurrentIndex(0)
            self._process()
            self.assertEqual(combo.toolTip(), combo.itemText(0))
        finally:
            panel.deleteLater()
            gui.deleteLater()


class HelpGuideTests(_UILogicTests):
    def test_help_tree_wraps_tooltips_and_widens_left_pane(self):
        from ui.help.guide_dialog import HelpGuideDialog

        class _Controller:
            def can_locate(self, _help_id):
                return False

            def locate(self, _help_id):
                return False

            def start_inspect_mode(self, origin_widget=None):
                return False

        dialog = HelpGuideDialog(_Controller())
        try:
            self.assertGreaterEqual(dialog.left_pane.minimumWidth(), 310)
            self.assertEqual(dialog.left_pane.maximumWidth(), 480)
            tree = dialog.nav_tree
            self.assertTrue(tree.wordWrap())
            self.assertEqual(tree.textElideMode(), Qt.ElideNone)
            self.assertFalse(tree.uniformRowHeights())
            self.assertEqual(tree.horizontalScrollBarPolicy(), Qt.ScrollBarAlwaysOff)
            self.assertTrue(tree.header().stretchLastSection())

            self.assertGreater(tree.topLevelItemCount(), 0)
            for top_index in range(tree.topLevelItemCount()):
                group = tree.topLevelItem(top_index)
                self.assertEqual(group.toolTip(0), group.text(0))
                self.assertGreater(group.childCount(), 0)
                for child_index in range(group.childCount()):
                    child = group.child(child_index)
                    self.assertEqual(child.toolTip(0), child.text(0))

            # Search results category also carries a tooltip.
            dialog.search_input.setText("supporter")
            self._process()
            entry_groups = [
                tree.topLevelItem(i)
                for i in range(tree.topLevelItemCount())
                if tree.topLevelItem(i).text(0) in ("Controls & Popups", "Nút & Hộp thoại")
            ]
            self.assertTrue(entry_groups)
            for group in entry_groups:
                self.assertEqual(group.toolTip(0), group.text(0))
        finally:
            dialog.close()
            dialog.deleteLater()


class SystemDoctorTests(_UILogicTests):
    def test_system_doctor_wraps_rows_and_keeps_path_tooltips(self):
        from ui.views.system_doctor_dialog import build_system_doctor_dialog

        checks = [
            SimpleNamespace(
                key="ffmpeg",
                label="FFmpeg",
                status="ok",
                detail="C:/very/long/path/to/a/bundled/ffmpeg/binary/that/would/normally/be/truncated/in/the/table/cell",
                hint="Keep this path available",
            ),
            SimpleNamespace(
                key="disk",
                label="Disk Space",
                status="warn",
                detail="Only 2 GB free",
                hint="Free more disk space",
            ),
        ]
        with patch("ui.views.system_doctor_dialog.run_system_doctor", return_value=checks):
            dialog = build_system_doctor_dialog(".")
        try:
            self.assertGreaterEqual(dialog.minimumWidth(), 760)
            self.assertGreaterEqual(dialog.minimumHeight(), 460)
            table = dialog.findChild(QTableWidget, "doctorTable")
            self.assertIsNotNone(table)
            self.assertTrue(table.wordWrap())
            self.assertEqual(table.textElideMode(), Qt.ElideNone)
            self.assertFalse(table.horizontalHeader().stretchLastSection())
            for row, item in enumerate(checks):
                self.assertEqual(table.item(row, 2).toolTip(), item.detail)
                self.assertEqual(table.item(row, 3).toolTip(), item.hint)
            dialog.resize(1100, 640)
            self._process()
        finally:
            dialog.deleteLater()


class StylesheetTests(_UILogicTests):
    def test_editor_stylesheet_has_high_contrast_indicators_and_tokens(self):
        from ui.views.editor_stylesheet import CHECKMARK_SVG_URL, EDITOR_STYLESHEET

        svg_path = ROOT / "assets" / "icons" / "checkbox_check.svg"
        self.assertTrue(svg_path.is_file())
        svg = svg_path.read_text(encoding="utf-8")
        self.assertIn('stroke="#ffffff"', svg)
        self.assertIn('stroke-width="2.2"', svg)
        self.assertIn('viewBox="0 0 14 14"', svg)

        self.assertIn("QCheckBox::indicator:checked", EDITOR_STYLESHEET)
        self.assertIn("QRadioButton::indicator:checked", EDITOR_STYLESHEET)
        self.assertIn("QCheckBox::indicator:disabled", EDITOR_STYLESHEET)
        self.assertIn("QPushButton:disabled", EDITOR_STYLESHEET)
        self.assertIn("#121a27", EDITOR_STYLESHEET)
        self.assertIn("#647b96", EDITOR_STYLESHEET)
        self.assertIn("#1e2c40", EDITOR_STYLESHEET)
        self.assertTrue(CHECKMARK_SVG_URL.endswith("assets/icons/checkbox_check.svg"))
        self.assertNotIn("\\", CHECKMARK_SVG_URL)
        self.assertIn("image: url(" + CHECKMARK_SVG_URL + ")", EDITOR_STYLESHEET)

        sidebar_block = EDITOR_STYLESHEET.split("QPushButton#sidebarCollapseTab {", 1)[1].split("}", 1)[0]
        self.assertIn("font-size: 13px;", sidebar_block)
        self.assertIn("min-width: 20px;", sidebar_block)
        self.assertIn("max-width: 20px;", sidebar_block)

    def test_media_tools_and_feedback_use_dark_indicator_and_input_styles(self):
        from ui.views.feedback_dialog import _feedback_stylesheet
        from ui.views.media_tools_dialog import DIALOG_STYLE

        self.assertIn("QRadioButton::indicator:checked", DIALOG_STYLE)
        self.assertIn("QCheckBox::indicator:checked", DIALOG_STYLE)
        self.assertIn("#4ed0b3", DIALOG_STYLE)
        feedback_style = _feedback_stylesheet()
        self.assertIn("#3c5678", feedback_style)
        self.assertIn("QLineEdit, QPlainTextEdit, QTextEdit, QComboBox", feedback_style)
        self.assertIn("QCheckBox::indicator:checked", feedback_style)


class PinnedSidebarTests(_UILogicTests):
    def test_left_panel_header_is_pinned_above_scroll_area(self):
        from ui.main_window import VideoTranslatorGUI

        with (
            patch("ui.main_window.QTimer.singleShot"),
            patch("ui.main_window.apply_windows_dark_title_bar_impl"),
        ):
            gui = VideoTranslatorGUI()
            try:
                gui._initial_layout_finalized = True
                gui.setWindowState(Qt.WindowNoState)
                gui.resize(1920, 1080)
                gui.apply_responsive_layout(1920, 1080)
                gui.show()
                self._process()

                header = getattr(gui, "left_panel_header_widget", None)
                scroll = getattr(gui, "left_panel_scroll_area", None)
                self.assertIsNotNone(header)
                self.assertIsNotNone(scroll)
                self.assertIsNot(header, scroll)
                self.assertEqual(header.objectName(), "leftPanelHeader")
                self.assertEqual(header.width(), 360)
                self.assertIs(header.parentWidget(), scroll.parentWidget())
                self.assertTrue(gui.sidebar_wrapper.isAncestorOf(header))
                self.assertTrue(gui.sidebar_wrapper.isAncestorOf(scroll))

                column_layout = header.parentWidget().layout()
                self.assertLess(column_layout.indexOf(header), column_layout.indexOf(scroll))
                self.assertLessEqual(header.geometry().bottom(), scroll.geometry().top())

                media_tab = gui.workflow_tab_buttons["media"]
                self.assertTrue(header.isAncestorOf(media_tab))
                self.assertTrue(scroll.isAncestorOf(gui.left_panel_stack))
                from ui.i18n import t

                self.assertEqual(
                    gui.audio_tab_btn.toolTip(),
                    t("Available after loading a video project"),
                )

                # Assistant action sync is exposed and callable without args.
                gui._sync_assistant_action()
                self.assertIn(
                    gui.assistant_action.text(),
                    ("Ask CapCap Assistant", "Hỏi trợ lý CapCap"),
                )
            finally:
                gui.hide()
                gui._terminate_workers()
                gui.deleteLater()
                self._process()


class LauncherStyleTests(_UILogicTests):
    def test_device_buttons_and_about_close_button_have_dark_contrast_styles(self):
        from ui.views.launcher import LauncherWindow

        with tempfile.TemporaryDirectory() as tmp_dir:
            with (
                patch.object(LauncherWindow, "_detect_gpu_with_cuda", return_value=(False, "", False)),
                patch.object(LauncherWindow, "_load_recent"),
                patch.object(LauncherWindow, "_validate_resources_for_device"),
                patch("ui.views.launcher.QTimer.singleShot"),
                patch("ui.views.launcher.workspace_root", return_value=tmp_dir),
            ):
                launcher = LauncherWindow()
        try:
            for button in (launcher.cpu_btn, launcher.gpu_btn):
                style = button.styleSheet()
                self.assertIn("padding: 5px 12px", style)
                self.assertIn("font-size: 12px", style)
                self.assertIn("background-color: #111a28", style)
                self.assertIn("border: 1px solid #355273", style)
                self.assertIn("color: #9fb5ce", style)
                self.assertIn("background-color: #184a63", style)
                self.assertIn("color: #ffffff", style)
                self.assertIn("border: 1.5px solid #4ed0b3", style)

            with patch.object(QDialog, "exec", return_value=0):
                launcher._on_about()
            button_box = launcher.findChild(QDialogButtonBox)
            if button_box is None:
                # Some platforms create the box as a top-level parented dialog;
                # locate the dialog parent used by _on_about first.
                for dialog in launcher.findChildren(QDialog):
                    button_box = dialog.findChild(QDialogButtonBox)
                    if button_box is not None:
                        break
            self.assertIsNotNone(button_box)
            button_style = button_box.styleSheet()
            self.assertIn("background-color: #1a2536", button_style)
            self.assertIn("color: #eef4fc", button_style)
            self.assertIn("border: 1px solid #2c3e57", button_style)
            self.assertIn("border-radius: 7px", button_style)
            self.assertIn("padding: 5px 14px", button_style)
            self.assertIn("background-color: #24354d", button_style)
            self.assertIn("border-color: #466e99", button_style)
        finally:
            launcher.close()
            launcher.deleteLater()
            self._process()

    def test_dark_dialog_filter_is_idempotent(self):
        from ui.views.launcher import _install_dark_dialog_filter

        first = _install_dark_dialog_filter(self.app)
        second = _install_dark_dialog_filter(self.app)
        self.assertIs(first, second)
        self.assertIs(getattr(self.app, "_capcap_dark_dialog_filter", None), first)


class NotificationPopupTests(_UILogicTests):
    class _FakeController(QObject):
        changed = Signal(dict)

        def __init__(self, status):
            super().__init__()
            self.status = status
            self.busy = False

        def run(self, *_args):
            return None

        def mark_read(self, *_args):
            return None

    def _status_with(self, count):
        notifications = [
            {
                "id": "notice:" + str(uuid.uuid4()),
                "kind": "announcement",
                "title": f"Admin notice {index}",
                "content": "Short notice content",
                "created_at": "2026-12-07T10:00:00Z",
                "status": "",
                "version": "",
                "revision": "1",
                "private": False,
            }
            for index in range(count)
        ]
        return {
            "verified": True,
            "active": True,
            "entitlements": ["updates", "priority_support"],
            "notifications": notifications,
            "notifications_checked": True,
            "updates_checked": True,
        }

    def test_popup_height_compacts_for_one_and_two_notifications(self):
        from ui.views.notification_center import NotificationPopup

        controller = self._FakeController(self._status_with(1))
        bell = QWidget()
        bell.controller = controller
        popup = NotificationPopup(bell)
        try:
            popup.render(self._status_with(1))
            self._process()
            height_one = popup.preferred_height(440)
            self.assertGreaterEqual(height_one, 160)
            self.assertLessEqual(height_one, 440)
            self.assertLess(height_one, 440)

            popup.render(self._status_with(2))
            self._process()
            height_two = popup.preferred_height(440)
            self.assertGreaterEqual(height_two, height_one)
            self.assertLessEqual(height_two, 440)
            self.assertLess(height_two, 440)

            popup.render(self._status_with(10))
            self._process()
            height_ten = popup.preferred_height(440)
            self.assertGreaterEqual(height_ten, height_two)
            self.assertLessEqual(height_ten, 440)

            # Rendered labels use the larger, more readable fonts.
            styles = [label.styleSheet() for label in popup.findChildren(QLabel)]
            self.assertTrue(any("font-size:13px" in style for style in styles))
            self.assertTrue(any("font-size:12px" in style for style in styles))
        finally:
            popup.close()
            popup.deleteLater()
            bell.deleteLater()
            controller.deleteLater()


class FinalPolishBatchTests(_UILogicTests):
    def test_keyframe_only_partial_thumbnails_suppress_log_spam_but_settle_failures(self):
        from collections import OrderedDict
        import contextlib
        import io

        from PySide6.QtGui import QPixmap
        from ui.main_window import VideoTranslatorGUI

        class _Host:
            def __init__(self):
                self._timeline_viewport_thumb_attempt = None
                self._timeline_viewport_thumb_failures = set()
                self._timeline_viewport_thumb_cache = OrderedDict()
                self._timeline_viewport_thumb_max_entries = 160
                self._timeline_video_thumbnails = []
                self.timeline = SimpleNamespace(set_video_thumbnails=lambda *_args: None)

            def _timeline_thumbnail_request_signature(self):
                return "tsig"

            def _convert_thumbnail_items_to_pixmaps(self, items):
                return [(float(ts), QPixmap(8, 8)) for ts, _ in items]

            def _merged_timeline_thumbnails(self):
                return sorted(self._timeline_viewport_thumb_cache.items(), key=lambda item: item[0])

        signature = ("tsig", 1.0, 0.0, 2.0, 3)
        timestamps = (0.0, 1.0, 2.0)

        host = _Host()
        host._timeline_viewport_thumb_attempt = (signature, timestamps, True)
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            VideoTranslatorGUI._on_viewport_video_thumbnails_ready(
                host, signature, [(0.0, object())], ""
            )
        self.assertEqual(output.getvalue().strip(), "")
        self.assertEqual(
            host._timeline_viewport_thumb_failures,
            {("tsig", 1.0), ("tsig", 2.0)},
        )

        # Genuine empty decode still logs even in keyframe-only mode.
        empty_host = _Host()
        empty_host._timeline_viewport_thumb_attempt = (signature, timestamps, True)
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            VideoTranslatorGUI._on_viewport_video_thumbnails_ready(empty_host, signature, [], "")
        self.assertIn("[Timeline]", output.getvalue())
        self.assertIn("viewport thumbnails unavailable", output.getvalue())
        self.assertIn("empty decode result", output.getvalue())
        self.assertEqual(
            empty_host._timeline_viewport_thumb_failures,
            {("tsig", 0.0), ("tsig", 1.0), ("tsig", 2.0)},
        )

        # A real decode error is never suppressed.
        error_host = _Host()
        error_host._timeline_viewport_thumb_attempt = (signature, timestamps, True)
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            VideoTranslatorGUI._on_viewport_video_thumbnails_ready(
                error_host, signature, [(0.0, object())], "decode failed"
            )
        self.assertIn("decode failed", output.getvalue())
        self.assertTrue(error_host._timeline_viewport_thumb_failures)

    def test_shortcuts_search_filter_hides_and_shows_matching_rows(self):
        from PySide6.QtWidgets import QLineEdit
        from ui.views.shortcuts_dialog import build_shortcuts_dialog

        dialog = build_shortcuts_dialog()
        try:
            search = dialog.findChild(QLineEdit, "shortcutsSearchEdit")
            table = dialog.findChild(QTableWidget, "shortcutsTable")
            self.assertIsNotNone(search)
            self.assertIsNotNone(table)
            self.assertTrue(search.isClearButtonEnabled())

            search.setText("f2")
            self._process()
            visible_rows = [r for r in range(table.rowCount()) if not table.isRowHidden(r)]
            self.assertEqual(len(visible_rows), 1)
            self.assertIn("F2", table.item(visible_rows[0], 0).text())

            search.setText("RIPPLE")
            self._process()
            visible_rows = [r for r in range(table.rowCount()) if not table.isRowHidden(r)]
            self.assertEqual(len(visible_rows), 1)
            self.assertIn("Ripple", table.item(visible_rows[0], 1).text())

            search.clear()
            self._process()
            self.assertTrue(all(not table.isRowHidden(r) for r in range(table.rowCount())))
        finally:
            dialog.close()
            dialog.deleteLater()
            self._process()

    def test_normalizer_dictionary_filter_and_empty_state_hint_toggle(self):
        from PySide6.QtWidgets import QLineEdit, QPushButton, QTabWidget, QTableWidget, QTableWidgetItem
        from ui.views.normalizer_dict_dialog import show_normalizer_dict_dialog

        class _State:
            project_id = "proj"
            settings = {}

            def set_setting(self, key, value):
                self.settings[key] = value

        with tempfile.TemporaryDirectory() as tmp_dir:
            gui = QWidget()
            gui.workspace_root = tmp_dir
            gui.video_path_edit = SimpleNamespace(text=lambda: "episode.mp4")
            gui.current_project_state = None
            gui.project_service = MagicMock()
            state = _State()
            gui.ensure_current_project = lambda: state
            gui._translation_phase_complete = lambda: True
            gui.refresh_ui_state = MagicMock()
            gui.log = MagicMock()
            captured = {}

            def _fake_exec(dialog_self):
                captured["dialog"] = dialog_self
                return QDialog.Rejected

            try:
                with patch.object(QDialog, "exec", _fake_exec):
                    show_normalizer_dict_dialog(gui)
                dialog = captured["dialog"]
                dialog.show()
                self._process()

                search = dialog.findChild(QLineEdit, "normalizerDictSearchEdit")
                self.assertIsNotNone(search)
                self.assertTrue(search.isClearButtonEnabled())
                tabs_widget = dialog.findChild(QTabWidget)
                self.assertIsNotNone(tabs_widget)
                self.assertEqual(tabs_widget.count(), 2)
                tab = tabs_widget.widget(0)
                table = tab.findChild(QTableWidget)
                self.assertIsNotNone(table)
                empty_hint = tab.findChild(QLabel, "emptyStateHint")
                self.assertIsNotNone(empty_hint)
                self.assertTrue(empty_hint.isVisible())
                self.assertEqual(table.rowCount(), 0)

                buttons = tab.findChildren(QPushButton)
                add_btn = next(b for b in buttons if b.objectName() != "dangerBtn")
                remove_btn = next(b for b in buttons if b.objectName() == "dangerBtn")

                add_btn.click()
                self._process()
                self.assertEqual(table.rowCount(), 1)
                self.assertFalse(empty_hint.isVisible())
                table.setItem(0, 0, QTableWidgetItem("NASA"))
                table.setItem(0, 1, QTableWidgetItem("na-xa"))

                add_btn.click()
                self._process()
                self.assertEqual(table.rowCount(), 2)
                table.setItem(1, 0, QTableWidgetItem("Beta"))
                table.setItem(1, 1, QTableWidgetItem("be-ta"))

                search.setText("beta")
                self._process()
                self.assertTrue(table.isRowHidden(0))
                self.assertFalse(table.isRowHidden(1))

                search.setText("NASA")
                self._process()
                self.assertFalse(table.isRowHidden(0))
                self.assertTrue(table.isRowHidden(1))

                search.clear()
                self._process()
                self.assertFalse(table.isRowHidden(0))
                self.assertFalse(table.isRowHidden(1))

                table.selectRow(0)
                remove_btn.click()
                self._process()
                self.assertEqual(table.rowCount(), 1)
                self.assertFalse(empty_hint.isVisible())
                table.selectRow(0)
                remove_btn.click()
                self._process()
                self.assertEqual(table.rowCount(), 0)
                self.assertTrue(empty_hint.isVisible())
                dialog.close()
                dialog.deleteLater()
            finally:
                gui.close()
                gui.deleteLater()
                self._process()

    def test_series_memory_empty_state_hint_toggles_with_selection(self):
        from copy import deepcopy
        from services.character_workspace import save_workspace
        from services.project_service import ProjectService
        from services.series_memory import SeriesMemoryStore
        from ui.controllers.character_controller import CharacterController
        from ui.widgets.series_memory_dialog import SeriesMemoryDialog

        cues = [dict(start=0, end=1, text="Hello", speaker="SPEAKER_00")]
        workspace = {"profiles": {"SPEAKER_00": {"name": "Minh"}}}
        with tempfile.TemporaryDirectory() as tmp_dir:
            gui = QWidget()
            gui.workspace_root = tmp_dir
            gui.project_service = ProjectService(tmp_dir)
            gui.current_project_state = gui.project_service.ensure_project(
                os.path.join(tmp_dir, "episode.mp4")
            )
            gui.current_segments = deepcopy(cues)
            gui.current_translated_segments = deepcopy(cues)
            gui.get_source_language_code = lambda: "en"
            gui.get_target_language_code = lambda: "vi"
            gui.get_transcription_engine = lambda: "whisper"
            gui._speaker_voice_assignments = (
                lambda: gui.current_project_state.settings.get("speaker_voice_assignments", {})
            )
            gui.refresh_ui_state = MagicMock()
            save_workspace(gui.current_project_state.project_root, deepcopy(workspace))
            controller = CharacterController(gui)
            dialog = SeriesMemoryDialog(controller)
            try:
                self.assertFalse(dialog.empty_series_hint.isHidden())
                self.assertTrue(dialog.links_container.isHidden())
                self.assertIn("#142132", dialog.empty_series_hint.styleSheet())

                store = SeriesMemoryStore(tmp_dir)
                series = store.create("Test series", "vi")
                dialog.reload(series["id"])
                self.assertTrue(dialog.empty_series_hint.isHidden())
                self.assertFalse(dialog.links_container.isHidden())

                dialog.selector.setCurrentIndex(0)
                self._process()
                self.assertFalse(dialog.empty_series_hint.isHidden())
                self.assertTrue(dialog.links_container.isHidden())
            finally:
                dialog.close()
                dialog.deleteLater()
                gui.close()
                gui.deleteLater()
                self._process()

    def test_model_settings_comfort_size_and_cache_cleanup_scope_label(self):
        from PySide6.QtCore import QSettings
        from ui.main_window import VideoTranslatorGUI
        from ui.views.cache_cleanup_dialog import build_cache_cleanup_dialog
        from ui.i18n import t

        captured = {}

        def _fake_exec(dialog_self):
            captured["dialog"] = dialog_self
            return QDialog.Rejected

        with tempfile.TemporaryDirectory() as tmp_dir:
            gui = QWidget()
            gui.settings = QSettings(os.path.join(tmp_dir, "settings.ini"), QSettings.IniFormat)
            gui.get_transcription_engine = lambda: "whisper"
            gui.get_whisper_model_name = lambda: "base"
            gui.selected_voice_engine = "piper"
            gui.selected_whisper_model_name = "base"
            gui.open_resource_manager_dialog = MagicMock()
            gui.log = MagicMock()
            try:
                with patch.object(QDialog, "exec", _fake_exec), patch(
                    "ui.main_window.is_remote_profile", return_value=False
                ):
                    VideoTranslatorGUI.open_model_settings_dialog(gui)
                dialog = captured["dialog"]
                self.assertGreaterEqual(dialog.width(), 740)
                self.assertGreaterEqual(dialog.height(), 640)
                self.assertGreaterEqual(dialog.minimumWidth(), 660)
                self.assertGreaterEqual(dialog.minimumHeight(), 540)
                self.assertIn("QCheckBox::indicator:checked", dialog.styleSheet())
                self.assertIn("QRadioButton::indicator:checked", dialog.styleSheet())
                dialog.deleteLater()

                cache_dialog = build_cache_cleanup_dialog(tmp_dir)
                try:
                    scope_labels = [
                        label
                        for label in cache_dialog.findChildren(QLabel)
                        if label.text() == t(
                            "Scope: cleans temporary caches across all projects; source videos and exported files are never deleted."
                        )
                    ]
                    self.assertEqual(len(scope_labels), 1)
                    self.assertIn("font-size: 13px", cache_dialog.styleSheet())
                    self.assertIn("QPushButton:hover", cache_dialog.styleSheet())
                finally:
                    cache_dialog.close()
                    cache_dialog.deleteLater()
            finally:
                gui.close()
                gui.deleteLater()
                self._process()


class HiddenTimelineFeaturesTests(_UILogicTests):
    class _Settings:
        def __init__(self):
            self.values = {}

        def value(self, key, default=None):
            return self.values.get(key, default)

        def setValue(self, key, value):
            self.values[key] = value

    def test_source_track_context_menu_removes_pip_action_but_keeps_transition(self):
        from ui import i18n
        from ui.views.editor.timeline import EditorTimeline

        try:
            for language, transition_text in (
                ("en", "Clip Transition…"),
                ("vi", "Chuyển cảnh đoạn…"),
            ):
                i18n.set_language(language, self._Settings())
                timeline = EditorTimeline()
                try:
                    menu = timeline._build_source_track_context_menu()
                    try:
                        texts = [
                            action.text()
                            for action in menu.actions()
                            if not action.isSeparator()
                        ]
                        self.assertNotIn("Add PiP Clip…", texts)
                        self.assertNotIn("Thêm video phủ (PiP)…", texts)
                        self.assertIn(transition_text, texts)
                        self.assertEqual(texts[-1], transition_text)
                    finally:
                        menu.close()
                        menu.deleteLater()
                finally:
                    timeline.close()
                    timeline.deleteLater()
                    self._process()
        finally:
            i18n.set_language("en", self._Settings())

    def test_shortcuts_include_hidden_timeline_gestures_and_filter_in_both_languages(self):
        from PySide6.QtWidgets import QLineEdit
        from ui import i18n
        from ui.views.shortcuts_dialog import SHORTCUT_ITEMS, build_shortcuts_dialog

        keys = [keys for keys, _description in SHORTCUT_ITEMS]
        for expected in (
            "Shift + Drag ruler",
            "Right-click V1 / A1 clip",
            "Right-click selected range",
            "Ctrl + Mouse wheel (Timeline)",
            "Drag clip edges",
            "Drag ≡ handle on track label",
            "Click link icon (V1–A1)",
        ):
            self.assertIn(expected, keys)
        self.assertEqual(SHORTCUT_ITEMS[0][0], "Alt + ← / Alt + →")
        self.assertEqual(SHORTCUT_ITEMS[11][0], "Shift + F1")
        self.assertEqual(len(SHORTCUT_ITEMS), 19)

        try:
            i18n.set_language("en", self._Settings())
            dialog = build_shortcuts_dialog()
            try:
                search = dialog.findChild(QLineEdit, "shortcutsSearchEdit")
                table = dialog.findChild(QTableWidget, "shortcutsTable")
                self.assertIsNotNone(search)
                self.assertIsNotNone(table)
                for query, expected_label in (
                    ("Shift + Drag ruler", "Shift + Drag ruler"),
                    ("Right-click V1 / A1 clip", "Right-click V1 / A1 clip"),
                    ("Ctrl + Mouse wheel", "Ctrl + Mouse wheel (Timeline)"),
                ):
                    search.setText(query)
                    self._process()
                    labels = [
                        table.item(row, 0).text()
                        for row in range(table.rowCount())
                        if not table.isRowHidden(row)
                    ]
                    self.assertIn(expected_label, labels)
            finally:
                dialog.close()
                dialog.deleteLater()

            i18n.set_language("vi", self._Settings())
            dialog_vi = build_shortcuts_dialog()
            try:
                search = dialog_vi.findChild(QLineEdit, "shortcutsSearchEdit")
                table = dialog_vi.findChild(QTableWidget, "shortcutsTable")
                self.assertEqual(
                    table.item(12, 0).text(),
                    i18n.t("Shift + Drag ruler"),
                )
                self.assertNotEqual(
                    table.item(12, 0).text(),
                    "Shift + Drag ruler",
                )
                for query, source_label in (
                    ("chuột phải", "Right-click V1 / A1 clip"),
                    ("Kéo mép clip", "Drag clip edges"),
                    ("Cuộn chuột", "Ctrl + Mouse wheel (Timeline)"),
                ):
                    search.setText(query)
                    self._process()
                    labels = [
                        table.item(row, 0).text()
                        for row in range(table.rowCount())
                        if not table.isRowHidden(row)
                    ]
                    self.assertIn(i18n.t(source_label), labels)
            finally:
                dialog_vi.close()
                dialog_vi.deleteLater()
        finally:
            i18n.set_language("en", self._Settings())
            self._process()

    def test_timeline_header_hint_mentions_shift_and_right_click_v1_clip(self):
        from ui import i18n
        from ui.main_window import VideoTranslatorGUI

        hint_key = (
            "Shift + drag ruler: select range · Right-click V1 clip: "
            "clips/speed/transitions · Ctrl + wheel: zoom"
        )
        try:
            i18n.set_language("en", self._Settings())
            with (
                patch("ui.main_window.QTimer.singleShot"),
                patch("ui.main_window.apply_windows_dark_title_bar_impl"),
            ):
                gui = VideoTranslatorGUI()
            try:
                texts = [label.text() for label in gui.findChildren(QLabel)]
                self.assertIn(i18n.t(hint_key), texts)
                self.assertTrue(
                    any("Shift +" in text and "Right-click V1 clip" in text for text in texts)
                )
            finally:
                gui.hide()
                gui._terminate_workers()
                gui.deleteLater()
                self._process()
        finally:
            i18n.set_language("en", self._Settings())

    def test_assistant_search_synonyms_normalize_pip_and_timeline_gesture_queries(self):
        from ui.help import assistant_search as assistant

        expected_phrases = {
            "xóa phông xanh": "xoa phong xanh",
            "video phủ": "video phu",
            "chuột phải": "chuot phai",
            "chọn vùng": "chon vung",
        }
        for original, normalized in expected_phrases.items():
            self.assertEqual(assistant._normalize_text(original), normalized)
            self.assertIn(normalized, assistant._PHRASE_SYNONYMS)

        for token in ("pip", "chroma", "phong", "xanh", "chuot", "phai", "vung", "freeze", "transition", "zoom"):
            self.assertIn(token, assistant._TOKEN_SYNONYMS)

        self.assertIn("chroma_key", assistant._query_weights("xóa phông xanh"))
        self.assertIn("video_overlay", assistant._query_weights("video phủ"))
        self.assertIn("right_click", assistant._query_weights("chuột phải"))
        self.assertIn("select_range", assistant._query_weights("chọn vùng"))
        self.assertIn("freeze_frame", assistant._query_weights("đóng băng khung hình"))
        zoom_weights = assistant._query_weights("thu nhỏ timeline")
        self.assertIn("timeline_zoom", zoom_weights)
        self.assertIn("zoom", zoom_weights)


if __name__ == "__main__":
    unittest.main()
