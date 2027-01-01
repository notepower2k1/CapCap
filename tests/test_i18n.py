import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QAction, QKeySequence, QWindow
from PySide6.QtCore import Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QCheckBox, QComboBox, QGroupBox, QLabel, QLineEdit, QMessageBox, QPlainTextEdit, QPushButton, QTabWidget, QWidget

from ui import i18n


class MemorySettings:
    def __init__(self):
        self.values = {}

    def value(self, key, default=None):
        return self.values.get(key, default)

    def setValue(self, key, value):
        self.values[key] = value


class I18nTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def tearDown(self):
        i18n.set_language("en", MemorySettings())

    def test_startup_reads_without_overwriting_language(self):
        settings = MemorySettings()
        with patch.object(i18n, "_settings", return_value=settings):
            self.assertEqual(i18n.restore_language(), "en")
            self.assertEqual(settings.values, {})
            settings.values["ui_language"] = "vi-VN"
            self.assertEqual(i18n.restore_language(), "vi")
            self.assertEqual(settings.values["ui_language"], "vi-VN")

    def test_language_survives_process_restart(self):
        script = """
import sys
from PySide6.QtCore import QSettings
from ui import i18n
i18n._settings = lambda: QSettings(sys.argv[1], QSettings.IniFormat)
if sys.argv[2] == 'select':
    i18n.set_language(sys.argv[3])
else:
    i18n.restore_language()
assert i18n.current_language() == sys.argv[3]
assert i18n.get_language() == sys.argv[3]
"""
        with tempfile.TemporaryDirectory() as folder:
            path = str(Path(folder) / "language.ini")
            for code in ("vi", "en"):
                for action in ("select", "restart"):
                    subprocess.run(
                        [sys.executable, "-c", script, path, action, code],
                        cwd=Path(__file__).resolve().parents[1], check=True, timeout=20,
                    )

    def test_vietnamese_translation_and_template_formatting(self):
        settings = MemorySettings()
        i18n.set_language("vi", settings)

        self.assertEqual(i18n.t("Start Export"), "Bắt đầu xuất")
        self.assertEqual(
            i18n.t("Could not download {resource_id}.", resource_id="cuda:whisper"),
            "Không thể tải cuda:whisper.",
        )

    def test_vietnamese_toolbar_labels_stay_compact(self):
        i18n.set_language("vi", MemorySettings())

        expected = {
            "Blur": "Blur",
            "Logo": "Logo",
            "Mask": "Mask",
            "Text": "Text",
            "Undo": "Undo",
            "Redo": "Redo",
            "Split": "Tách đoạn",
            "Layers": "Layers",
            "Fit": "Fit",
            "Auto-Fit All Voice": "Khớp giọng đọc toàn bộ",
            "Revert All Freezes": "Hoàn tác toàn bộ",
            "↺ Revert All Freezes": "↺ Hoàn tác toàn bộ",
            "⚡ Auto-Fit All Voice": "⚡ Khớp giọng đọc toàn bộ",
            "Style": "Kiểu subtitle",
            "Style:": "Kiểu subtitle:",
        }
        for source, translation in expected.items():
            with self.subTest(source=source):
                self.assertEqual(i18n.t(source), translation)

    def test_language_persistence_and_invalid_fallback(self):
        settings = MemorySettings()

        self.assertEqual(i18n.set_language("vi-VN", settings), "vi")
        self.assertEqual(i18n.get_language(settings), "vi")
        self.assertEqual(i18n.normalize_language("fr"), "en")

    def test_english_is_default_and_missing_text_falls_back(self):
        settings = MemorySettings()

        self.assertEqual(i18n.get_language(settings), "en")
        i18n.set_language("en", settings)
        self.assertEqual(i18n.t("Start Export"), "Start Export")
        self.assertEqual(i18n.t("Uncatalogued text"), "Uncatalogued text")

    def test_language_items_keep_stable_codes(self):
        self.assertEqual(
            i18n.language_items(),
            (("English", "en"), ("Tiếng Việt", "vi")),
        )

    def test_literal_ampersands_are_visible_on_buttons_in_both_languages(self):
        keys = ("Review & edit", "Review & edit characters", "Context & addressing analysis",
                "Use saved characters & context", "Save & translate again")
        for language in ("en", "vi"):
            i18n.set_language(language, MemorySettings())
            for source in keys:
                with self.subTest(language=language, source=source):
                    button = QPushButton(i18n.qt_label(source))
                    self.assertEqual(button.text().replace("&&", "&"), i18n.t(source))
                    self.assertTrue(QKeySequence.mnemonic(button.text()).isEmpty())
                    self.assertEqual(button.shortcut().toString(), "")

    def test_ampersands_round_trip_without_growing_or_altering_plain_copy(self):
        host = QWidget()
        source = "Review & edit"
        button = QPushButton(source, host)
        checkbox = QCheckBox("Context & addressing analysis", host)
        group = QGroupBox(source, host)
        tabs = QTabWidget(host)
        tabs.addTab(QWidget(), source)
        action = QAction(source, host)
        host.addAction(action)
        label = QLabel(source, host)
        button.setToolTip(source)
        host.setWindowTitle(source)
        prompt = QLineEdit(host)
        prompt.setText("A&B && &H00FFFFFF https://example.test/?a=1&b=2")
        original = prompt.text()
        for language in ("vi", "en", "vi", "en", "vi"):
            i18n.set_language(language, MemorySettings())
            i18n.localize_widget_tree(host)
            expected = i18n.t(source).replace("&", "&&")
            self.assertEqual(button.text(), expected)
            self.assertEqual(group.title(), expected)
            self.assertEqual(tabs.tabText(0), expected)
            self.assertEqual(action.text(), expected)
            self.assertEqual(checkbox.text(), i18n.t("Context & addressing analysis").replace("&", "&&"))
            self.assertEqual(label.text(), i18n.t(source))
            self.assertEqual(button.toolTip(), i18n.t(source))
            self.assertEqual(host.windowTitle(), i18n.t(source))
            self.assertEqual(prompt.text(), original)

    def test_authored_mnemonics_remain_shortcuts(self):
        host = QWidget()
        button = QPushButton("&File", host)
        i18n.localize_widget_tree(host)
        self.assertEqual(button.text(), "&File")
        self.assertFalse(QKeySequence.mnemonic(button.text()).isEmpty())

    def test_escaped_translated_label_keeps_its_source_on_language_change(self):
        i18n.set_language("vi", MemorySettings())
        button = QPushButton(i18n.qt_label("Review & edit characters"))
        i18n.localize_widget_tree(button)
        i18n.set_language("en", MemorySettings())
        i18n.localize_widget_tree(button)
        self.assertEqual(button.text(), "Review && edit characters")

    def test_localizer_accepts_non_widget_qt_windows(self):
        i18n.set_language("vi", MemorySettings())
        i18n.localize_widget_tree(QWindow())

    def test_message_box_keeps_custom_button_identity_after_localization(self):
        i18n.set_language("vi", MemorySettings())
        for role in (QMessageBox.AcceptRole, QMessageBox.RejectRole):
            with self.subTest(role=role):
                box = QMessageBox()
                box.setText(i18n.t("Subtitle Timeline Mismatch"))
                import_button = box.addButton(i18n.t("Import Anyway"), QMessageBox.AcceptRole)
                cancel_button = box.addButton(i18n.t("Cancel & Review"), QMessageBox.RejectRole)
                box.setDefaultButton(cancel_button)

                def click_choice():
                    button = next(button for button in box.buttons() if box.buttonRole(button) == role)
                    QTest.mouseClick(button, Qt.LeftButton)

                QTimer.singleShot(0, click_choice)
                box.exec()
                expected_button = import_button if role == QMessageBox.AcceptRole else cancel_button
                self.assertTrue(box.clickedButton() is expected_button)
                self.assertTrue(box.defaultButton() is cancel_button)
                box.deleteLater()

    def test_localizer_does_not_translate_ai_prompt_body(self):
        prompt = QPlainTextEdit()
        source_prompt = "You are a subtitle translator. Preserve the exact SRT structure."
        prompt.setPlainText(source_prompt)

        i18n.set_language("vi", MemorySettings())
        i18n.localize_widget_tree(prompt)

        self.assertEqual(prompt.toPlainText(), source_prompt)

    def test_localizer_round_trips_labels_and_combo_values(self):
        host = QWidget()
        label = QLabel("Start Export", host)
        combo = QComboBox(host)
        combo.addItem("Max (source)", "source")

        i18n.set_language("vi", MemorySettings())
        i18n.localize_widget_tree(host)
        self.assertEqual(label.text(), "Bắt đầu xuất")
        self.assertEqual(i18n.current_source_text(combo), "Max (source)")

        i18n.set_language("en", MemorySettings())
        i18n.localize_widget_tree(host)
        self.assertEqual(label.text(), "Start Export")
        self.assertEqual(combo.currentText(), "Max (source)")

    def test_localizer_does_not_translate_user_entered_prompt_fields(self):
        host = QWidget()
        prompt = QLineEdit(host)
        prompt.setText("Start Export")

        i18n.set_language("vi", MemorySettings())
        i18n.localize_widget_tree(host)

    def test_pipeline_progress_step_labels_and_live_translation(self):
        settings = MemorySettings()
        i18n.set_language("vi", settings)

        self.assertEqual(i18n.t("Subtitle Processing (AI)"), "Xử lý phụ đề (AI)")
        self.assertEqual(i18n.t("Synthesizing AI Voiceover"), "Tạo giọng đọc AI (TTS)")
        self.assertEqual(i18n.t("Preparing Video Preview"), "Chuẩn bị xem trước video")
        self.assertEqual(
            i18n.t("Translating subtitles: 30/120 cues (25%)"),
            "Đang dịch phụ đề: 30/120 câu (25%)",
        )


if __name__ == "__main__":
    unittest.main()
