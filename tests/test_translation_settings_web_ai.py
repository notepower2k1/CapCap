"""Test Web AI account selection and dynamic model settings in the real dialog."""

import json
import os
import time
import unittest
from unittest.mock import MagicMock, patch

import test_asr_filter_settings as settings_harness
from PySide6.QtWidgets import QApplication, QComboBox, QLabel, QPushButton, QWidget
from ui.i18n import t
import views.translation_settings as translation_settings_module


class TestTranslationSettingsWebAI(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        settings_harness.TestASRFilterSettings.setUpClass()

    def setUp(self):
        self.host = settings_harness.TestASRFilterSettings()
        self.host.setUp()

    def tearDown(self):
        self.host.tearDown()

    def _select_browser_ai(self, dialog):
        provider = next(
            combo
            for combo in dialog.findChildren(QComboBox)
            if combo.findData("browser_ai") >= 0
        )
        provider.setCurrentIndex(provider.findData("browser_ai"))

    def _platform_combo(self, dialog):
        return next(
            combo
            for combo in dialog.findChildren(QComboBox)
            if combo.findData("gemini") >= 0 and combo.findData("chatgpt") >= 0
        )

    def test_account_widgets_follow_selected_platform(self):
        def check_visibility():
            dialog = QApplication.activeModalWidget()
            self._select_browser_ai(dialog)
            platform = self._platform_combo(dialog)
            gemini_account = dialog.findChild(QWidget, "browserAIGeminiAccountWidget")
            chatgpt_hint = dialog.findChild(QLabel, "browserAIChatGPTAccountHint")
            platform.setCurrentIndex(platform.findData("gemini"))
            self.assertFalse(gemini_account.isHidden())
            self.assertTrue(chatgpt_hint.isHidden())
            platform.setCurrentIndex(platform.findData("chatgpt"))
            self.assertTrue(gemini_account.isHidden())
            self.assertFalse(chatgpt_hint.isHidden())
            dialog.reject()

        self.host._open_dialog(check_visibility)

    def test_account_and_models_are_saved_and_restored(self):
        def configure_and_save():
            dialog = QApplication.activeModalWidget()
            self._select_browser_ai(dialog)
            platform = self._platform_combo(dialog)
            account = dialog.findChild(QComboBox, "browserAIGeminiAccountComboBox")
            model_combo = dialog.findChild(QComboBox, "browserAIModelComboBox")
            self.assertIsNotNone(account)
            self.assertIsNotNone(model_combo)

            platform.setCurrentIndex(platform.findData("gemini"))
            account.setCurrentIndex(account.findData("2"))
            self.assertEqual(os.environ["CAPCAP_BROWSER_AI_GEMINI_ACCOUNT"], "2")
            model_combo.setEditText("gemini-2.5-pro")
            self.assertEqual(os.environ["CAPCAP_BROWSER_AI_GEMINI_MODEL"], "gemini-2.5-pro")

            platform.setCurrentIndex(platform.findData("chatgpt"))
            self.assertEqual(os.environ["CAPCAP_BROWSER_AI_GEMINI_MODEL"], "gemini-2.5-pro")
            model_combo.setEditText("gpt-5.1")
            self.assertEqual(os.environ["CAPCAP_BROWSER_AI_CHATGPT_MODEL"], "gpt-5.1")
            next(button for button in dialog.findChildren(QPushButton) if button.text() == t("Save")).click()

        self.host._open_dialog(configure_and_save)
        self.assertEqual(self.host.settings.value("browser_ai_gemini_account"), "2")
        self.assertEqual(self.host.settings.value("browser_ai_gemini_model"), "gemini-2.5-pro")
        self.assertEqual(self.host.settings.value("browser_ai_chatgpt_model"), "gpt-5.1")
        self.assertEqual(os.environ["CAPCAP_BROWSER_AI_GEMINI_ACCOUNT"], "2")
        self.assertEqual(os.environ["CAPCAP_BROWSER_AI_GEMINI_MODEL"], "gemini-2.5-pro")
        self.assertEqual(os.environ["CAPCAP_BROWSER_AI_CHATGPT_MODEL"], "gpt-5.1")

        for env_name in (
            "CAPCAP_BROWSER_AI_GEMINI_ACCOUNT",
            "CAPCAP_BROWSER_AI_GEMINI_MODEL",
            "CAPCAP_BROWSER_AI_CHATGPT_MODEL",
            "CAPCAP_BROWSER_AI_PLATFORM",
        ):
            os.environ.pop(env_name, None)

        def check_restored():
            dialog = QApplication.activeModalWidget()
            account = dialog.findChild(QComboBox, "browserAIGeminiAccountComboBox")
            platform = self._platform_combo(dialog)
            model_combo = dialog.findChild(QComboBox, "browserAIModelComboBox")
            self.assertEqual(account.currentData(), "2")
            self.assertEqual(platform.currentData(), "chatgpt")
            self.assertEqual(model_combo.currentText(), "gpt-5.1")
            platform.setCurrentIndex(platform.findData("gemini"))
            self.assertEqual(model_combo.currentText(), "gemini-2.5-pro")
            dialog.reject()

        self.host._open_dialog(check_restored)

    def test_scan_models_populates_combo_caches_and_updates_status(self):
        detected = {
            "ok": True,
            "models": [
                {"id": "gemini-2.5-pro", "label": "Gemini 2.5 Pro"},
                {"id": "gemini-2.5-flash", "label": "Gemini 2.5 Flash"},
            ],
            "active_model": "gemini-2.5-pro",
            "account_email": "user@example.com",
        }
        detect_mock = MagicMock(return_value=detected)
        with patch.object(translation_settings_module, "request_detect_web_models", detect_mock):
            def scan():
                dialog = QApplication.activeModalWidget()
                self._select_browser_ai(dialog)
                scan_button = dialog.findChild(QPushButton, "browserAIScanModelsBtn")
                status_label = dialog.findChild(QLabel, "browserAIModelStatusLabel")
                model_combo = dialog.findChild(QComboBox, "browserAIModelComboBox")
                self.assertTrue(scan_button.isEnabled())
                self.assertTrue(status_label.isHidden())

                scan_button.click()
                deadline = time.monotonic() + 5.0
                while time.monotonic() < deadline:
                    QApplication.processEvents()
                    if scan_button.isEnabled() and model_combo.count() >= 3:
                        break
                    time.sleep(0.01)
                QApplication.processEvents()

                detect_mock.assert_called_once_with(
                    platform="gemini",
                    temporary_chat=True,
                    account_index="0",
                )
                self.assertTrue(scan_button.isEnabled())
                self.assertEqual(scan_button.text(), t("Scan Models"))
                labels = [model_combo.itemText(i) for i in range(model_combo.count())]
                self.assertEqual(labels[0], t("Default on web (recommended)"))
                self.assertIn("Gemini 2.5 Pro", labels)
                self.assertIn("Gemini 2.5 Flash", labels)
                pro_index = model_combo.findText("Gemini 2.5 Pro")
                self.assertEqual(model_combo.itemData(pro_index), "gemini-2.5-pro")
                self.assertFalse(status_label.isHidden())
                self.assertIn(t("Found {count} models", count=2), status_label.text())
                self.assertIn("gemini-2.5-pro, gemini-2.5-flash", status_label.text())
                self.assertIn("user@example.com", status_label.text())
                dialog.reject()

            self.host._open_dialog(scan)

        cached = json.loads(self.host.settings.value("browser_ai_gemini_models_cache"))
        self.assertEqual(
            cached,
            [
                {"id": "gemini-2.5-pro", "label": "Gemini 2.5 Pro"},
                {"id": "gemini-2.5-flash", "label": "Gemini 2.5 Flash"},
            ],
        )

    def test_scan_accounts_populates_combo_caches_and_restores(self):
        detected = {
            "ok": True,
            "accounts": [
                {"index": "0", "email": "a@gmail.com"},
                {"index": "1", "email": "b@gmail.com"},
            ],
        }
        detect_accounts = MagicMock(return_value=detected)
        with patch.object(translation_settings_module, "request_detect_gemini_accounts", detect_accounts):
            def scan():
                dialog = QApplication.activeModalWidget()
                self._select_browser_ai(dialog)
                account_combo = dialog.findChild(QComboBox, "browserAIGeminiAccountComboBox")
                scan_button = dialog.findChild(QPushButton, "browserAIScanAccountsBtn")
                status_label = dialog.findChild(QLabel, "browserAIAccountStatusLabel")
                self.assertIsNotNone(scan_button)
                self.assertIsNotNone(status_label)
                self.assertTrue(scan_button.isEnabled())
                self.assertTrue(status_label.isHidden())

                scan_button.click()
                expected_default = t("Default (/u/0 — {email})", email="a@gmail.com")
                expected_second = t(
                    "Account {index} (/u/{index} — {email})",
                    index=1,
                    email="b@gmail.com",
                )
                deadline = time.monotonic() + 5.0
                while time.monotonic() < deadline:
                    QApplication.processEvents()
                    if scan_button.isEnabled() and account_combo.findText(expected_second) >= 0:
                        break
                    time.sleep(0.01)
                QApplication.processEvents()

                detect_accounts.assert_called_once_with()
                self.assertTrue(scan_button.isEnabled())
                self.assertEqual(scan_button.text(), t("Scan Accounts"))
                labels = [account_combo.itemText(i) for i in range(account_combo.count())]
                self.assertEqual(labels, [expected_default, expected_second])
                self.assertEqual(account_combo.currentData(), "0")
                self.assertFalse(status_label.isHidden())
                self.assertIn(t("Found {count} Google accounts", count=2), status_label.text())
                self.assertIn("/u/0 (a@gmail.com), /u/1 (b@gmail.com)", status_label.text())
                dialog.reject()

            self.host._open_dialog(scan)

        cached = json.loads(self.host.settings.value("browser_ai_gemini_accounts_cache"))
        self.assertEqual(
            cached,
            [
                {"index": "0", "email": "a@gmail.com"},
                {"index": "1", "email": "b@gmail.com"},
            ],
        )

        def check_restored():
            dialog = QApplication.activeModalWidget()
            self._select_browser_ai(dialog)
            account_combo = dialog.findChild(QComboBox, "browserAIGeminiAccountComboBox")
            labels = [account_combo.itemText(i) for i in range(account_combo.count())]
            self.assertEqual(
                labels,
                [
                    t("Default (/u/0 — {email})", email="a@gmail.com"),
                    t("Account {index} (/u/{index} — {email})", index=1, email="b@gmail.com"),
                ],
            )
            dialog.reject()

        self.host._open_dialog(check_restored)

    def test_gemini_model_cache_is_per_account(self):
        calls = []

        def detect_models(platform="gemini", temporary_chat=True, account_index="0"):
            calls.append((platform, str(account_index)))
            if str(account_index) == "0":
                return {
                    "ok": True,
                    "models": [{"id": "gemini-pro", "label": "Gemini Pro"}],
                    "account_email": "a@gmail.com",
                }
            return {
                "ok": True,
                "models": [{"id": "gemini-flash", "label": "Gemini Flash"}],
                "account_email": "b@gmail.com",
            }

        detect_mock = MagicMock(side_effect=detect_models)
        with patch.object(translation_settings_module, "request_detect_web_models", detect_mock):
            def check_per_account():
                dialog = QApplication.activeModalWidget()
                self._select_browser_ai(dialog)
                platform = self._platform_combo(dialog)
                platform.setCurrentIndex(platform.findData("gemini"))
                account_combo = dialog.findChild(QComboBox, "browserAIGeminiAccountComboBox")
                scan_button = dialog.findChild(QPushButton, "browserAIScanModelsBtn")
                model_combo = dialog.findChild(QComboBox, "browserAIModelComboBox")
                status_label = dialog.findChild(QLabel, "browserAIModelStatusLabel")

                def scan_and_wait(expected_id):
                    scan_button.click()
                    deadline = time.monotonic() + 5.0
                    while time.monotonic() < deadline:
                        QApplication.processEvents()
                        if scan_button.isEnabled() and model_combo.findData(expected_id) >= 0:
                            break
                        time.sleep(0.01)
                    QApplication.processEvents()
                    self.assertTrue(scan_button.isEnabled())
                    self.assertGreaterEqual(model_combo.findData(expected_id), 0)

                account_combo.setCurrentIndex(account_combo.findData("0"))
                scan_and_wait("gemini-pro")
                self.assertGreaterEqual(model_combo.findData("gemini-pro"), 0)

                account_combo.setCurrentIndex(account_combo.findData("1"))
                self.assertEqual(model_combo.findData("gemini-flash"), -1)
                self.assertTrue(status_label.isHidden())
                scan_and_wait("gemini-flash")
                self.assertEqual(model_combo.findData("gemini-pro"), -1)

                account_combo.setCurrentIndex(account_combo.findData("0"))
                self.assertGreaterEqual(model_combo.findData("gemini-pro"), 0)
                self.assertEqual(model_combo.findData("gemini-flash"), -1)

                account_combo.setCurrentIndex(account_combo.findData("1"))
                self.assertGreaterEqual(model_combo.findData("gemini-flash"), 0)
                self.assertEqual(model_combo.findData("gemini-pro"), -1)
                dialog.reject()

            self.host._open_dialog(check_per_account)

        self.assertEqual(calls, [("gemini", "0"), ("gemini", "1")])
        cache0 = json.loads(self.host.settings.value("browser_ai_gemini_models_cache_u0"))
        cache1 = json.loads(self.host.settings.value("browser_ai_gemini_models_cache_u1"))
        self.assertEqual(cache0, [{"id": "gemini-pro", "label": "Gemini Pro"}])
        self.assertEqual(cache1, [{"id": "gemini-flash", "label": "Gemini Flash"}])
        legacy = json.loads(self.host.settings.value("browser_ai_gemini_models_cache"))
        self.assertEqual(legacy, cache0)


if __name__ == "__main__":
    unittest.main()
