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


if __name__ == "__main__":
    unittest.main()
