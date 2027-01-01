"""Offscreen UI tests for the Supporter AI subtitle-translation provider."""

from __future__ import annotations

import os
from pathlib import Path
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[1]
for directory in (ROOT, ROOT / "app", ROOT / "ui", ROOT / "tests"):
    if str(directory) not in sys.path:
        sys.path.insert(0, str(directory))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QLabel,
    QPushButton,
    QTabWidget,
    QWidget,
)

from services.supporter_client import SupporterError
from ui import i18n
from ui.i18n import t
from ui.views.supporter_dialog import benefits_text
from ui.widgets.supporter_translation_quota import (
    SupporterQuotaMonitor,
    format_reset_time,
    quota_error_text,
    quota_success_text,
)

import test_asr_filter_settings as settings_harness
from qt_language_settings import isolate_language_settings


def setUpModule():
    isolate_language_settings()


def supporter_ai_module():
    import importlib

    try:
        return importlib.import_module("translation.providers.supporter_ai")
    except ImportError:
        return importlib.import_module("app.translation.providers.supporter_ai")


def wait_until(app, predicate, timeout=4.0):
    deadline = time.monotonic() + timeout
    while not predicate() and time.monotonic() < deadline:
        app.processEvents()
        time.sleep(0.01)
    app.processEvents()
    return bool(predicate())


def quota_payload(**overrides):
    return {
        "limit": 100000,
        "used": 1200,
        "remaining": 98800,
        "reset_at": "2026-12-28T00:00:00+07:00",
        "enabled": True,
        **overrides,
    }


class QuotaTextTests(unittest.TestCase):
    def setUp(self):
        i18n.set_language("en")

    def tearDown(self):
        i18n.set_language("en")

    def test_supporter_benefits_qualify_default_weekly_translation_limit(self):
        i18n.set_language("en")
        english = benefits_text()
        self.assertIn("CapCap AI subtitle translation", english)
        self.assertIn("default 50,000 characters/week", english)
        self.assertIn("current limit is shown in Translation Settings", english)
        i18n.set_language("vi")
        vietnamese = benefits_text()
        self.assertIn("Dịch phụ đề CapCap AI", vietnamese)
        self.assertIn("mặc định 50.000 ký tự/tuần", vietnamese)
        self.assertIn("giới hạn hiện tại hiển thị trong Cài đặt dịch", vietnamese)

    def test_quota_uses_dynamic_limit_above_default_and_clamps_over_limit(self):
        large, large_tone = quota_success_text(
            quota_payload(limit=250000, used=10000, remaining=240000)
        )
        self.assertEqual(large_tone, "ok")
        self.assertIn("240000 / 250000", large)

        lowered, lowered_tone = quota_success_text(
            quota_payload(limit=50000, used=65000, remaining=0)
        )
        self.assertEqual(lowered_tone, "warn")
        self.assertIn("0 / 50000", lowered)
        self.assertNotIn("-15000", lowered)

        negative, negative_tone = quota_success_text(
            quota_payload(limit=50000, used=65000, remaining=-15000)
        )
        self.assertEqual(negative_tone, "warn")
        self.assertIn("0 / 50000", negative)
        self.assertNotIn("-15000", negative)

        stale_positive, stale_tone = quota_success_text(
            quota_payload(limit=50000, used=65000, remaining=1000)
        )
        self.assertEqual(stale_tone, "warn")
        self.assertIn("0 / 50000", stale_positive)

    def test_quota_success_and_guidance_are_localized(self):
        quota = quota_payload()
        self.assertEqual(format_reset_time(quota["reset_at"]), "28/12/2026 00:00")
        message, tone = quota_success_text(quota)
        self.assertEqual(tone, "ok")
        self.assertIn("98800", message)
        self.assertIn("100000", message)
        self.assertIn("28/12/2026 00:00", message)
        self.assertIn("reset", message.lower())

        disabled_message, disabled_tone = quota_success_text(quota_payload(enabled=False))
        self.assertEqual(disabled_tone, "warn")
        self.assertIn("disabled", disabled_message.lower())
        self.assertIn("98800", disabled_message)

        inactive = quota_error_text("DEVICE_INACTIVE")
        self.assertIn("Supporter key", inactive)
        self.assertIn("inactive", inactive.lower())
        self.assertIn("disabled", quota_error_text("TRANSLATION_DISABLED").lower())
        self.assertIn("busy", quota_error_text("TRANSLATION_BUSY").lower())
        self.assertIn("limit", quota_error_text("TRANSLATION_LIMIT").lower())

        i18n.set_language("vi")
        vi_message, _ = quota_success_text(quota)
        self.assertIn("Còn lại: 98800 / 100000 ký tự", vi_message)
        self.assertIn("Đặt lại tiếp theo: 28/12/2026 00:00 (UTC+7)", vi_message)
        self.assertIn("chưa kích hoạt", quota_error_text("SUPPORTER_REQUIRED"))
        self.assertIn("đang tắt", quota_error_text("TRANSLATION_DISABLED"))

    def test_missing_quota_fields_do_not_crash(self):
        message, tone = quota_success_text({"enabled": True})
        self.assertEqual(tone, "error")
        self.assertIn("unavailable", message.lower())
        message, tone = quota_success_text({"limit": 1000, "used": 250, "enabled": True})
        self.assertEqual(tone, "ok")
        self.assertIn("750", message)
        self.assertEqual(quota_success_text(None)[1], "error")


class QuotaMonitorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        i18n.set_language("en")

    def tearDown(self):
        i18n.set_language("en")

    def test_quota_lookup_is_async_and_stale_results_are_ignored(self):
        label = QLabel()
        started = threading.Event()
        release = threading.Event()

        def slow_quota():
            started.set()
            release.wait(3)
            return quota_payload()

        module = supporter_ai_module()
        with patch.object(module, "get_translation_quota", slow_quota):
            monitor = SupporterQuotaMonitor(label)
            began = time.monotonic()
            monitor.refresh()
            elapsed = time.monotonic() - began
            self.assertLess(elapsed, 0.5)
            self.assertTrue(started.wait(1.0))
            self.assertIn("Checking", label.text())
            # Switching away from supporter_ai invalidates the in-flight result.
            monitor.show_idle()
            release.set()
            deadline = time.monotonic() + 1.0
            while time.monotonic() < deadline:
                self.app.processEvents()
                time.sleep(0.01)
            self.assertEqual(label.text(), "")

    def test_monitor_presents_dynamic_limit_and_zero_remaining_after_lowering(self):
        label = QLabel()
        module = supporter_ai_module()
        with patch.object(
            module,
            "get_translation_quota",
            return_value=quota_payload(limit=250000, used=5000, remaining=245000),
        ):
            monitor = SupporterQuotaMonitor(label)
            monitor.refresh()
            self.assertTrue(wait_until(self.app, lambda: "245000 / 250000" in label.text()))
            self.assertNotIn("100000", label.text())

        with patch.object(
            module,
            "get_translation_quota",
            return_value=quota_payload(limit=40000, used=55000, remaining=-15000),
        ):
            monitor.refresh()
            self.assertTrue(wait_until(self.app, lambda: "0 / 40000" in label.text()))
            self.assertNotIn("-15000", label.text())
            self.assertNotIn("100000", label.text())
        monitor.shutdown()

    def test_error_codes_and_missing_keys_show_guidance(self):
        label = QLabel()
        module = supporter_ai_module()

        def inactive():
            raise SupporterError("DEVICE_INACTIVE")

        with patch.object(module, "get_translation_quota", inactive):
            monitor = SupporterQuotaMonitor(label)
            monitor.refresh()
            self.assertTrue(wait_until(self.app, lambda: "inactive" in label.text().lower()))
            self.assertIn("Supporter key", label.text())

        def disabled():
            raise SupporterError("TRANSLATION_DISABLED")

        with patch.object(module, "get_translation_quota", disabled):
            monitor.refresh()
            self.assertTrue(wait_until(self.app, lambda: "disabled" in label.text().lower()))

        with patch.object(module, "get_translation_quota", return_value={"enabled": True}):
            monitor.refresh()
            self.assertTrue(wait_until(self.app, lambda: "unavailable" in label.text().lower()))

        def limited():
            error = SupporterError("TRANSLATION_LIMIT")
            error.quota = quota_payload(remaining=0, used=100000)
            raise error

        with patch.object(module, "get_translation_quota", limited):
            monitor.refresh()
            self.assertTrue(
                wait_until(
                    self.app,
                    lambda: "0 / 100000" in label.text() and "limit" in label.text().lower(),
                )
            )

        i18n.set_language("vi")
        with patch.object(module, "get_translation_quota", return_value=quota_payload()):
            monitor.refresh()
            self.assertTrue(wait_until(self.app, lambda: "Còn lại: 98800" in label.text()))
            self.assertIn("28/12/2026 00:00", label.text())
        monitor.shutdown()


class TranslationSettingsUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        settings_harness.TestASRFilterSettings.setUpClass()

    def setUp(self):
        self.host = settings_harness.TestASRFilterSettings()
        self.host.setUp()
        self.app = QApplication.instance()
        i18n.set_language("en")

    def tearDown(self):
        i18n.set_language("en")
        self.host.tearDown()

    def _provider_combo(self, dialog):
        return next(
            combo
            for combo in dialog.findChildren(QComboBox)
            if combo.findData("supporter_ai") >= 0
        )

    def test_selecting_supporter_ai_shows_quota_and_saves_provider(self):
        module = supporter_ai_module()
        quota_mock = MagicMock(return_value=quota_payload())
        with patch.object(module, "get_translation_quota", quota_mock):
            def configure_and_save():
                dialog = QApplication.activeModalWidget()
                tabs = dialog.findChild(QTabWidget)
                if tabs is not None:
                    for index in range(tabs.count()):
                        if tabs.tabText(index) == t("AI Translation"):
                            tabs.setCurrentIndex(index)
                            break
                    self.app.processEvents()
                combo = self._provider_combo(dialog)
                supporter_index = combo.findData("supporter_ai")
                self.assertGreaterEqual(supporter_index, 0)
                self.assertEqual(combo.itemText(supporter_index), "CapCap AI (Supporter)")
                combo.setCurrentIndex(supporter_index)
                label = dialog.findChild(QLabel, "supporterTranslationQuotaLabel")
                self.assertIsNotNone(label)
                self.assertTrue(
                    wait_until(
                        self.app,
                        lambda: "98800" in label.text()
                        and "100000" in label.text()
                        and "28/12/2026 00:00" in label.text(),
                    )
                )
                quota_mock.assert_called_once_with()
                key_label = next(
                    label for label in dialog.findChildren(QLabel)
                    if label.text() == t("API Key:")
                )
                self.assertFalse(key_label.isVisible())
                hint = next(
                    label for label in dialog.findChildren(QLabel)
                    if "No API key needed" in label.text()
                )
                self.assertTrue(hint.isVisible())
                save = next(
                    button for button in dialog.findChildren(QPushButton)
                    if button.text() == t("Save")
                )
                save.click()

            self.host._open_dialog(configure_and_save)

        self.assertEqual(self.host.settings.value("translation_provider"), "supporter_ai")
        self.assertEqual(os.environ["OPENAI_PROVIDER"], "supporter_ai")
        self.assertEqual(os.environ["AI_POLISHER_PROVIDER"], "supporter_ai")
        env_text = (Path(self.host.temp_dir.name) / ".env").read_text(encoding="utf-8")
        self.assertIn("OPENAI_PROVIDER=supporter_ai", env_text)
        self.assertIn("AI_POLISHER_PROVIDER=supporter_ai", env_text)

    def test_saved_supporter_ai_is_restored_and_quota_refreshes(self):
        self.host.settings.setValue("translation_provider", "supporter_ai")
        os.environ["OPENAI_PROVIDER"] = "supporter_ai"
        os.environ["AI_POLISHER_PROVIDER"] = "supporter_ai"
        module = supporter_ai_module()
        quota_mock = MagicMock(return_value=quota_payload(enabled=False))
        with patch.object(module, "get_translation_quota", quota_mock):
            def inspect_restored():
                dialog = QApplication.activeModalWidget()
                tabs = dialog.findChild(QTabWidget)
                if tabs is not None:
                    for index in range(tabs.count()):
                        if tabs.tabText(index) == t("AI Translation"):
                            tabs.setCurrentIndex(index)
                            break
                    self.app.processEvents()
                combo = self._provider_combo(dialog)
                self.assertEqual(combo.currentData(), "supporter_ai")
                label = dialog.findChild(QLabel, "supporterTranslationQuotaLabel")
                self.assertTrue(
                    wait_until(
                        self.app,
                        lambda: "disabled" in label.text().lower()
                        and "98800" in label.text(),
                    )
                )
                cancel = next(
                    button for button in dialog.findChildren(QPushButton)
                    if button.text() == t("Cancel")
                )
                cancel.click()

            self.host._open_dialog(inspect_restored)


class TranslationPromptUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        i18n.set_language("en")
        self.env = patch.dict(
            os.environ,
            {"OPENAI_PROVIDER": "supporter_ai", "AI_POLISHER_PROVIDER": "supporter_ai"},
        )
        self.env.start()

    def tearDown(self):
        self.env.stop()
        i18n.set_language("en")

    def test_prompt_dialog_lists_supporter_and_loads_quota(self):
        from ui.controllers.subtitle_controller import TranslationPromptDialog

        module = supporter_ai_module()
        parent = QWidget()
        parent.settings = QSettings(
            str(Path(os.environ.get("TEMP", ".")) / "capcap_supporter_ui_test.ini"),
            QSettings.IniFormat,
        )
        parent.settings.setValue("translation_provider", "supporter_ai")
        quota_mock = MagicMock(return_value=quota_payload())
        with patch.object(module, "get_translation_quota", quota_mock):
            dialog = TranslationPromptDialog(
                parent,
                src_lang="en",
                target_lang="vi",
                segment_count=1,
                persist_preset=False,
            )
            try:
                self.assertGreaterEqual(dialog.provider_combo.findData("supporter_ai"), 0)
                self.assertEqual(dialog.provider_combo.currentData(), "supporter_ai")
                self.assertTrue(
                    wait_until(
                        self.app,
                        lambda: "98800" in dialog.supporter_quota_label.text()
                        and "28/12/2026 00:00" in dialog.supporter_quota_label.text(),
                    )
                )
                quota_mock.assert_called_once_with()
                self.assertIn("No API key needed", dialog.provider_hint.text())
            finally:
                dialog.reject()
                dialog.deleteLater()
                parent.deleteLater()
                self.app.processEvents()

    def test_context_status_without_saved_data_and_supporter_provider(self):
        from ui.controllers.subtitle_controller import TranslationPromptDialog

        module = supporter_ai_module()
        parent = QWidget()
        parent.settings = QSettings(
            str(Path(os.environ.get("TEMP", ".")) / "capcap_supporter_ui_test.ini"),
            QSettings.IniFormat,
        )
        parent.settings.setValue("translation_provider", "supporter_ai")
        with patch.object(module, "get_translation_quota", MagicMock(return_value=quota_payload())):
            dialog = TranslationPromptDialog(
                parent,
                src_lang="en",
                target_lang="vi",
                segment_count=1,
                persist_preset=False,
            )
            try:
                self.assertFalse(dialog.use_context_cb.isEnabled())
                self.assertEqual(
                    dialog.character_status.text(),
                    t("No saved context yet. CapCap AI only uses saved context."),
                )
                dialog.provider_combo.setCurrentIndex(
                    dialog.provider_combo.findData("google_ai_studio")
                )
                self.assertEqual(
                    dialog.character_status.text(),
                    t("No character analysis yet."),
                )
                dialog.provider_combo.setCurrentIndex(
                    dialog.provider_combo.findData("supporter_ai")
                )
                self.assertEqual(
                    dialog.character_status.text(),
                    t("No saved context yet. CapCap AI only uses saved context."),
                )
                i18n.set_language("vi")
                dialog._update_character_status()
                self.assertEqual(
                    dialog.character_status.text(),
                    "Chưa có ngữ cảnh. CapCap AI chỉ dùng ngữ cảnh đã lưu.",
                )
            finally:
                i18n.set_language("en")
                dialog.reject()
                dialog.deleteLater()
                parent.deleteLater()
                self.app.processEvents()

    def test_context_status_tracks_checkbox_and_return_from_edit(self):
        from services.project_service import ProjectService
        from ui.controllers.subtitle_controller import TranslationPromptDialog

        module = supporter_ai_module()
        with tempfile.TemporaryDirectory() as root:
            ProjectService.save_dialogue_context(root, "A calls B em")
            parent = QWidget()
            parent.settings = QSettings(
                str(Path(root) / "settings.ini"),
                QSettings.IniFormat,
            )
            parent.settings.setValue("translation_provider", "supporter_ai")
            parent.current_project_state = SimpleNamespace(project_root=root)
            workspace = {"stale": False}

            class FakeCharacterController:
                def workspace(self):
                    return workspace

                def open_editor(self):
                    path = ProjectService.dialogue_context_path(root)
                    if path and os.path.exists(path):
                        os.remove(path)

            parent.character_controller = FakeCharacterController()
            with patch.object(module, "get_translation_quota", MagicMock(return_value=quota_payload())):
                dialog = TranslationPromptDialog(
                    parent,
                    src_lang="en",
                    target_lang="vi",
                    segment_count=1,
                    persist_preset=False,
                )
                try:
                    self.assertTrue(dialog.use_context_cb.isEnabled())
                    self.assertTrue(dialog.use_context_cb.isChecked())
                    self.assertEqual(
                        dialog.character_status.text(),
                        t("Using saved characters & context"),
                    )
                    dialog.use_context_cb.setChecked(False)
                    self.assertEqual(
                        dialog.character_status.text(),
                        t("Not using saved characters & context"),
                    )
                    self.assertNotEqual(
                        dialog.character_status.text(),
                        t("Using saved characters & context"),
                    )
                    dialog.use_context_cb.setChecked(True)
                    self.assertEqual(
                        dialog.character_status.text(),
                        t("Using saved characters & context"),
                    )
                    dialog._open_characters()
                    self.assertFalse(dialog.use_context_cb.isEnabled())
                    self.assertFalse(dialog.use_context_cb.isChecked())
                    self.assertEqual(
                        dialog.character_status.text(),
                        t("No saved context yet. CapCap AI only uses saved context."),
                    )
                finally:
                    dialog.reject()
                    dialog.deleteLater()
                    parent.deleteLater()
                    self.app.processEvents()

    def test_provider_label_and_translation_branch(self):
        from ui.main_window import VideoTranslatorGUI
        from ui.widgets.translation_progress_dialog import provider_label

        self.assertEqual(provider_label("supporter_ai"), "CapCap AI (Supporter)")
        gui = SimpleNamespace(translator_ai_cb=None)
        self.assertTrue(VideoTranslatorGUI.is_ai_polish_enabled(gui))


if __name__ == "__main__":
    unittest.main()
