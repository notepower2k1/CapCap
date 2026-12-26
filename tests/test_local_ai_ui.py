"""Headless Qt unit tests for Local AI Translation UI integration."""

from __future__ import annotations

import contextlib
import importlib
import os
from pathlib import Path
import sys
import tempfile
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
    QDialog,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from qt_language_settings import isolate_language_settings
from services.resource_download_service import ResourceDownloadService
from ui import i18n
from ui.i18n import t
from ui.views.resource_manager import open_resource_manager
from ui.views.translation_settings import TranslationSettingsFields, build_translation_settings
from ui.widgets.translation_progress_dialog import provider_label


def setUpModule():
    isolate_language_settings()


@contextlib.contextmanager
def _patch_local_ai_status(side_effect_or_return):
    """Patch local_ai_status on every loaded import alias."""
    mock = MagicMock()
    if callable(side_effect_or_return):
        mock.side_effect = side_effect_or_return
    else:
        mock.return_value = side_effect_or_return
    with contextlib.ExitStack() as stack:
        patched = False
        for mod_name in ("services.local_translate_resources", "app.services.local_translate_resources"):
            try:
                mod = importlib.import_module(mod_name)
            except ImportError:
                continue
            stack.enter_context(patch.object(mod, "local_ai_status", mock))
            patched = True
        if not patched:
            raise RuntimeError("Could not import local_translate_resources module to patch")
        yield mock


@contextlib.contextmanager
def _patch_open_resource_manager():
    mock = MagicMock()
    with contextlib.ExitStack() as stack:
        for mod_name in ("views.resource_manager", "ui.views.resource_manager"):
            try:
                mod = importlib.import_module(mod_name)
            except ImportError:
                continue
            stack.enter_context(patch.object(mod, "open_resource_manager", mock))
        yield mock


def _make_sample_resources(tmpdir: str) -> list[dict]:
    """Return mock resource entries spanning main, omni, and all 6 local_ai items."""
    def _entry(rid: str, name: str, kind: str, status: str) -> dict:
        return {
            "id": rid,
            "name": name,
            "kind": kind,
            "status": status,
            "status_label": "Installed" if status == "installed" else "Not downloaded",
            "auto_download_supported": True,
            "target_dir": tmpdir,
        }

    return [
        # main tab
        _entry("sensevoice:model", "SenseVoice", "sensevoice", "installed"),
        _entry("whisper:base", "Whisper Base", "whisper", "missing"),
        # omni tab
        _entry("voice:omnivoice-model", "OmniVoice Model", "voice", "installed"),
        _entry("voice:omnivoice-cuda", "OmniVoice CUDA Runtime", "voice", "missing"),
        # local_ai tab (3 models + 3 runtimes)
        _entry("translate:index-translate-2b-q6_k", "Index-Translate-2B Q6_K", "translate_model", "installed"),
        _entry("translate:index-translate-2b-q8_0", "Index-Translate-2B Q8_0", "translate_model", "missing"),
        _entry("translate:index-translate-2b-q4_k_m", "Index-Translate-2B Q4_K_M", "translate_model", "missing"),
        _entry("translate:llama-runtime-cuda", "llama.cpp CUDA Runtime", "translate_runtime", "missing"),
        _entry("translate:llama-runtime-vulkan", "llama.cpp Vulkan Runtime", "translate_runtime", "missing"),
        _entry("translate:llama-runtime-cpu", "llama.cpp CPU Runtime", "translate_runtime", "installed"),
    ]


class TestResourceManagerLocalAI(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        i18n.set_language("en")

    def tearDown(self):
        i18n.set_language("en")

    def _open_and_inspect(self, resources: list[dict], inspector, *, initial_tab=None):
        with tempfile.TemporaryDirectory() as tmpdir:
            def _fake_exec(dialog):
                try:
                    inspector(dialog)
                finally:
                    dialog.accept()
                return QDialog.Accepted

            with (
                patch.object(ResourceDownloadService, "list_resources", return_value=resources),
                patch.object(ResourceDownloadService, "supports_auto_download", return_value=True),
                patch.object(QDialog, "exec", _fake_exec),
            ):
                open_resource_manager(tmpdir, initial_tab=initial_tab)

    def test_local_ai_tab_position_and_six_cards(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            resources = _make_sample_resources(tmpdir)

            def inspect(dialog):
                tabs = dialog.findChild(QTabWidget, "resourceTabs")
                self.assertIsNotNone(tabs)
                self.assertEqual(tabs.count(), 3)
                self.assertEqual(tabs.tabText(1), "OmniVoice")
                self.assertEqual(tabs.tabText(2), t("Local AI Translation"))

                rows = dialog._resource_rows
                expected_ids = {
                    "translate:index-translate-2b-q4_k_m",
                    "translate:index-translate-2b-q6_k",
                    "translate:index-translate-2b-q8_0",
                    "translate:llama-runtime-cuda",
                    "translate:llama-runtime-vulkan",
                    "translate:llama-runtime-cpu",
                }
                local_ai_ids = {rid for rid, row in rows.items() if row["tab"] == "local_ai"}
                self.assertEqual(local_ai_ids, expected_ids)

            self._open_and_inspect(resources, inspect)

    def test_initial_tab_selection(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            resources = _make_sample_resources(tmpdir)

            self._open_and_inspect(
                resources,
                lambda dialog: self.assertEqual(dialog.findChild(QTabWidget, "resourceTabs").currentIndex(), 2),
                initial_tab="local_ai",
            )
            self._open_and_inspect(
                resources,
                lambda dialog: self.assertEqual(dialog.findChild(QTabWidget, "resourceTabs").currentIndex(), 1),
                initial_tab="omni",
            )

    def test_filter_pills_across_all_three_tabs(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            resources = _make_sample_resources(tmpdir)

            def inspect(dialog):
                rows = dialog._resource_rows
                tabs = ("main", "omni", "local_ai")

                # All
                dialog._filter_buttons["all"].click()
                for tab_key in tabs:
                    tab_rows = [row for row in rows.values() if row["tab"] == tab_key]
                    self.assertTrue(tab_rows)
                    for row in tab_rows:
                        self.assertFalse(row["card"].isHidden(), f"Expected visible under 'all': {row['item']['id']}")

                # Installed
                dialog._filter_buttons["installed"].click()
                for tab_key in tabs:
                    tab_rows = [row for row in rows.values() if row["tab"] == tab_key]
                    for row in tab_rows:
                        is_installed = row["item"]["status"] == "installed"
                        self.assertEqual(
                            not row["card"].isHidden(),
                            is_installed,
                            f"Wrong visibility under 'installed' for {row['item']['id']}",
                        )

                # Not downloaded
                dialog._filter_buttons["missing"].click()
                for tab_key in tabs:
                    tab_rows = [row for row in rows.values() if row["tab"] == tab_key]
                    for row in tab_rows:
                        is_missing = row["item"]["status"] != "installed"
                        self.assertEqual(
                            not row["card"].isHidden(),
                            is_missing,
                            f"Wrong visibility under 'missing' for {row['item']['id']}",
                        )

            self._open_and_inspect(resources, inspect)

    def test_download_button_labels_for_models_and_runtimes(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            resources = _make_sample_resources(tmpdir)
            for item in resources:
                if item["id"].startswith("translate:"):
                    item["status"] = "missing"
                    item["status_label"] = "Not downloaded"

            def inspect(dialog):
                rows = dialog._resource_rows
                for rid in (
                    "translate:index-translate-2b-q4_k_m",
                    "translate:index-translate-2b-q6_k",
                    "translate:index-translate-2b-q8_0",
                ):
                    btn = rows[rid]["download_btn"]
                    self.assertIsNotNone(btn)
                    self.assertEqual(btn.text(), t("Download Model"))
                    self.assertEqual(btn.objectName(), "primaryBtn")

                for rid in (
                    "translate:llama-runtime-cuda",
                    "translate:llama-runtime-vulkan",
                    "translate:llama-runtime-cpu",
                ):
                    btn = rows[rid]["download_btn"]
                    self.assertIsNotNone(btn)
                    self.assertEqual(btn.text(), t("Download Runtime"))
                    self.assertEqual(btn.objectName(), "primaryBtn")

            self._open_and_inspect(resources, inspect)


class TestTranslationSettingsLocalAI(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        i18n.set_language("en")
        self._tmpdir = tempfile.TemporaryDirectory()
        self.settings = QSettings(str(Path(self._tmpdir.name) / "settings.ini"), QSettings.IniFormat)
        self._env_patch = patch.dict(
            os.environ,
            {
                "OPENAI_PROVIDER": "",
                "AI_POLISHER_PROVIDER": "",
                "CAPCAP_LOCAL_AI_MODEL_VARIANT": "",
                "CAPCAP_LOCAL_AI_DEVICE": "",
                "CAPCAP_LOCAL_AI_BATCH_SIZE": "",
                "CAPCAP_LOCAL_AI_SLOTS": "",
            },
        )
        self._env_patch.start()

    def tearDown(self):
        self._env_patch.stop()
        self._tmpdir.cleanup()
        i18n.set_language("en")

    def _build_panel(self):
        dialog = QDialog()
        content = QWidget(dialog)
        layout = QVBoxLayout(content)
        with (
            patch(
                "translation.providers.browser_bridge_provider.ensure_bridge_server_running",
                return_value=None,
            ),
            patch(
                "translation.providers.browser_bridge_provider.get_bridge_status",
                return_value={"ok": False, "extension_connected": False},
            ),
        ):
            fields = build_translation_settings(dialog, content, layout, self.settings, lambda *_args: None)
        return dialog, content, fields

    def _dispose(self, dialog):
        dialog.reject()
        dialog.deleteLater()
        self.app.processEvents()

    def test_fields_and_provider_combo_include_local_ai(self):
        with _patch_local_ai_status({"ready": False, "summary": "Missing model"}):
            dialog, _content, fields = self._build_panel()
            try:
                self.assertIsInstance(fields, TranslationSettingsFields)
                self.assertGreaterEqual(fields.provider.findData("local_ai"), 0)
                self.assertIsInstance(fields.local_ai_model, QComboBox)
                self.assertIsInstance(fields.local_ai_device, QComboBox)
                self.assertIsInstance(fields.local_ai_batch_size, QSpinBox)
                self.assertIsInstance(fields.local_ai_slots, QComboBox)
                self.assertIsInstance(fields.local_ai_status, QLabel)
            finally:
                self._dispose(dialog)

    def test_selecting_local_ai_visibility_and_option_values(self):
        with _patch_local_ai_status({"ready": True, "summary": "Q6_K + CUDA ready"}):
            dialog, content, fields = self._build_panel()
            try:
                fields.provider.setCurrentIndex(fields.provider.findData("local_ai"))

                local_ai_widget = fields.local_ai_model.parentWidget()
                self.assertFalse(local_ai_widget.isHidden())
                self.assertFalse(fields.preset.isHidden())

                # API / browser / supporter controls hidden
                self.assertTrue(fields.api_key.parentWidget().isHidden())
                self.assertTrue(fields.base_url.isHidden())
                self.assertTrue(fields.model.isHidden())
                self.assertTrue(fields.browser_platform.parentWidget().isHidden())
                self.assertTrue(fields.supporter_quota.parentWidget().isHidden())

                test_btn = next(
                    btn for btn in content.findChildren(QPushButton)
                    if btn.text() == t("Test Connection")
                )
                self.assertTrue(test_btn.isHidden())

                # Model choices
                model_values = [fields.local_ai_model.itemData(i) for i in range(fields.local_ai_model.count())]
                self.assertEqual(model_values, ["auto", "q6_k", "q8_0", "q4_k_m"])

                # Device choices
                device_values = [fields.local_ai_device.itemData(i) for i in range(fields.local_ai_device.count())]
                self.assertEqual(device_values, ["auto", "gpu", "cpu"])

                # Batch spinbox range & default
                self.assertEqual(fields.local_ai_batch_size.minimum(), 5)
                self.assertEqual(fields.local_ai_batch_size.maximum(), 40)
                self.assertEqual(fields.local_ai_batch_size.value(), 20)

                # Slot choices
                slot_values = [fields.local_ai_slots.itemData(i) for i in range(fields.local_ai_slots.count())]
                self.assertEqual(slot_values, ["auto", "1", "2", "4"])
            finally:
                self._dispose(dialog)

    def test_status_label_updates_on_model_and_device_change(self):
        def fake_status(_ws, *, variant="auto", device="auto"):
            if variant == "q6_k" and device == "gpu":
                return {"ready": True, "summary": "Q6_K + CUDA ready"}
            return {"ready": False, "summary": f"Missing {variant} ({device})"}

        with _patch_local_ai_status(fake_status) as status_mock:
            dialog, _content, fields = self._build_panel()
            try:
                fields.provider.setCurrentIndex(fields.provider.findData("local_ai"))
                # Default auto/auto -> missing (amber)
                self.assertIn("Missing auto (auto)", fields.local_ai_status.text())
                self.assertIn("⚠", fields.local_ai_status.text())
                self.assertIn("#ffd08a", fields.local_ai_status.styleSheet())

                # Switch to q6_k + gpu -> ready (green)
                fields.local_ai_model.setCurrentIndex(fields.local_ai_model.findData("q6_k"))
                self.assertIn("Missing q6_k (auto)", fields.local_ai_status.text())
                fields.local_ai_device.setCurrentIndex(fields.local_ai_device.findData("gpu"))
                self.assertIn("Q6_K + CUDA ready", fields.local_ai_status.text())
                self.assertIn("✓", fields.local_ai_status.text())
                self.assertIn("#7bf5c1", fields.local_ai_status.styleSheet())

                # Switch device to cpu -> missing (amber)
                fields.local_ai_device.setCurrentIndex(fields.local_ai_device.findData("cpu"))
                self.assertIn("Missing q6_k (cpu)", fields.local_ai_status.text())
                self.assertIn("⚠", fields.local_ai_status.text())
                self.assertIn("#ffd08a", fields.local_ai_status.styleSheet())

                self.assertGreaterEqual(status_mock.call_count, 3)
            finally:
                self._dispose(dialog)


class TestSubtitleControllerLocalAI(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        i18n.set_language("en")
        self._tmpdir = tempfile.TemporaryDirectory()
        self.settings = QSettings(str(Path(self._tmpdir.name) / "settings.ini"), QSettings.IniFormat)
        self._env_patch = patch.dict(
            os.environ,
            {
                "OPENAI_PROVIDER": "",
                "AI_POLISHER_PROVIDER": "",
                "CAPCAP_LOCAL_AI_MODEL_VARIANT": "",
                "CAPCAP_LOCAL_AI_DEVICE": "",
            },
        )
        self._env_patch.start()

    def tearDown(self):
        self._env_patch.stop()
        self._tmpdir.cleanup()
        i18n.set_language("en")

    def test_prompt_dialog_accepts_local_ai_from_settings_and_env_ready_vs_missing(self):
        from ui.controllers.subtitle_controller import TranslationPromptDialog

        # Case 1: from QSettings (ready=True)
        parent = QWidget()
        parent.settings = self.settings
        parent.settings.setValue("translation_provider", "local_ai")
        with _patch_local_ai_status({"ready": True, "summary": "Q6_K + CUDA ready"}):
            dlg = TranslationPromptDialog(
                parent,
                src_lang="en",
                target_lang="vi",
                segment_count=3,
                persist_preset=False,
            )
            try:
                self.assertGreaterEqual(dlg.provider_combo.findData("local_ai"), 0)
                self.assertEqual(dlg.provider_combo.currentData(), "local_ai")
                self.assertTrue(dlg.prompt_edit.isEnabled())
                self.assertTrue(dlg.preset_combo.isEnabled())
                self.assertIn("✓", dlg.provider_hint.text())
                self.assertIn("Q6_K + CUDA ready", dlg.provider_hint.text())
                self.assertEqual(
                    dlg.character_status.text(),
                    t("No saved context yet. Local AI uses saved context when available."),
                )
            finally:
                dlg.reject()
                dlg.deleteLater()
                parent.deleteLater()
                self.app.processEvents()

        # Case 2: from env OPENAI_PROVIDER (ready=False)
        parent2 = QWidget()
        parent2.settings = self.settings
        parent2.settings.setValue("translation_provider", "google")
        with (
            patch.dict(os.environ, {"OPENAI_PROVIDER": "local_ai"}),
            _patch_local_ai_status({"ready": False, "summary": "Runtime missing"}),
        ):
            dlg = TranslationPromptDialog(
                parent2,
                src_lang="en",
                target_lang="vi",
                segment_count=2,
                persist_preset=False,
            )
            try:
                self.assertEqual(dlg.provider_combo.currentData(), "local_ai")
                self.assertTrue(dlg.prompt_edit.isEnabled())
                self.assertTrue(dlg.preset_combo.isEnabled())
                self.assertIn("⚠", dlg.provider_hint.text())
                self.assertIn("Runtime missing", dlg.provider_hint.text())
                self.assertIn("Manage Resources", dlg.provider_hint.text())
                self.assertEqual(
                    dlg.character_status.text(),
                    t("No saved context yet. Local AI uses saved context when available."),
                )
            finally:
                dlg.reject()
                dlg.deleteLater()
                parent2.deleteLater()
                self.app.processEvents()

    def _make_controller(self, workspace_root: str):
        from ui.controllers.subtitle_controller import SubtitleController

        gui = QWidget()
        gui.settings = self.settings
        gui.settings.setValue("translation_provider", "local_ai")
        gui.workspace_root = workspace_root
        gui.translation_thread = None
        gui.transcript_text = SimpleNamespace(toPlainText=lambda: "1\n00:00:00,000 --> 00:00:01,000\nHello\n")
        gui.translated_text = SimpleNamespace(toPlainText=lambda: "", setText=lambda *_a: None)
        gui.current_segments = []
        gui.current_translated_segments = []
        gui.progress_bar = SimpleNamespace(setValue=lambda *_a: None)
        gui.translate_btn = SimpleNamespace(setEnabled=lambda *_a: None)
        gui.character_controller = None
        gui.subtitle_presentation_controller = None
        gui.ensure_current_project = lambda: None
        gui.build_current_translation_signature = lambda: ""
        gui.get_source_language_code = lambda: "en"
        gui.get_target_language_code = lambda: "vi"
        gui.log = lambda *_a: None
        return SubtitleController(gui), gui

    def test_preflight_aborts_and_opens_resource_manager_on_manage_click(self):
        import ui.controllers.subtitle_controller as sc

        for click_manage in (False, True):
            with self.subTest(click_manage=click_manage):
                controller, gui = self._make_controller(self._tmpdir.name)
                try:
                    def _fake_msg_exec(box):
                        if click_manage:
                            manage = next(
                                btn for btn in box.buttons()
                                if btn.text() == t("Manage Resources")
                            )
                            box._clicked_button = manage
                        else:
                            cancel = next(
                                btn for btn in box.buttons()
                                if btn.text() == t("Cancel")
                            )
                            box._clicked_button = cancel
                        return 0

                    def _fake_clicked(box):
                        return getattr(box, "_clicked_button", None)

                    worker_mock = MagicMock()
                    with (
                        _patch_local_ai_status({"ready": False, "summary": "Model not downloaded"}),
                        _patch_open_resource_manager() as open_rm_mock,
                        patch.object(sc, "TranslationWorker", worker_mock),
                        patch.object(QMessageBox, "exec", _fake_msg_exec),
                        patch.object(QMessageBox, "clickedButton", _fake_clicked),
                    ):
                        controller.run_translation(show_prompt_dialog=False)

                    worker_mock.assert_not_called()
                    if click_manage:
                        open_rm_mock.assert_called_once_with(
                            self._tmpdir.name,
                            parent=gui,
                            initial_tab="local_ai",
                        )
                    else:
                        open_rm_mock.assert_not_called()
                finally:
                    gui.deleteLater()
                    self.app.processEvents()


class TestTranslationProgressDialogLocalAI(unittest.TestCase):
    def test_provider_label_local_ai(self):
        self.assertEqual(provider_label("local_ai"), "Local AI (Index-Translate-2B)")


class TestTranslationFallbackUI(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        i18n.set_language("en")
        self._tmpdir = tempfile.TemporaryDirectory()
        self.settings = QSettings(str(Path(self._tmpdir.name) / "settings.ini"), QSettings.IniFormat)
        self._env_patch = patch.dict(
            os.environ,
            {
                "OPENAI_PROVIDER": "",
                "AI_POLISHER_PROVIDER": "",
                "CAPCAP_TRANSLATION_FALLBACK": "",
            },
        )
        self._env_patch.start()
        os.environ.pop("CAPCAP_TRANSLATION_FALLBACK", None)

    def tearDown(self):
        self._env_patch.stop()
        self._tmpdir.cleanup()
        i18n.set_language("en")

    def _build_panel(self):
        dialog = QDialog()
        content = QWidget(dialog)
        layout = QVBoxLayout(content)
        with (
            patch(
                "translation.providers.browser_bridge_provider.ensure_bridge_server_running",
                return_value=None,
            ),
            patch(
                "translation.providers.browser_bridge_provider.get_bridge_status",
                return_value={"ok": False, "extension_connected": False},
            ),
            _patch_local_ai_status({"ready": True, "summary": "Ready"}),
        ):
            fields = build_translation_settings(dialog, content, layout, self.settings, lambda *_args: None)
        return dialog, fields

    def _dispose(self, dialog):
        dialog.reject()
        dialog.deleteLater()
        self.app.processEvents()

    def test_fallback_combo_options_and_provider_visibility(self):
        dialog, fields = self._build_panel()
        try:
            self.assertIsInstance(fields.fallback_mode, QComboBox)
            option_values = [
                fields.fallback_mode.itemData(i)
                for i in range(fields.fallback_mode.count())
            ]
            self.assertEqual(option_values, ["google", "bing", "keep_original", "stop"])

            fallback_widget = fields.fallback_mode.parentWidget()
            for provider in ("google_ai_studio", "openai", "ollama", "browser_ai", "local_ai"):
                with self.subTest(provider=provider, expect_visible=True):
                    idx = fields.provider.findData(provider)
                    self.assertGreaterEqual(idx, 0)
                    fields.provider.setCurrentIndex(idx)
                    self.assertFalse(fallback_widget.isHidden())

            for provider in ("google", "bing", "supporter_ai"):
                with self.subTest(provider=provider, expect_visible=False):
                    idx = fields.provider.findData(provider)
                    self.assertGreaterEqual(idx, 0)
                    fields.provider.setCurrentIndex(idx)
                    self.assertTrue(fallback_widget.isHidden())
        finally:
            self._dispose(dialog)

    def test_fallback_default_selection_when_unset(self):
        self.settings.remove("translation_fallback")
        for provider, expected in (("local_ai", "stop"), ("openai", "google")):
            with self.subTest(provider=provider, expected=expected):
                self.settings.setValue("translation_provider", provider)
                dialog, fields = self._build_panel()
                try:
                    self.assertEqual(fields.provider.currentData(), provider)
                    self.assertEqual(fields.fallback_mode.currentData(), expected)
                finally:
                    self._dispose(dialog)


if __name__ == "__main__":
    unittest.main()
