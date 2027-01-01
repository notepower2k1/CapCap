"""Analysis provider resolution, early local_ai guard, speaker pruning, and settings UI."""
from __future__ import annotations

import contextlib
import importlib
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[1]
for directory in (ROOT, ROOT / "app", ROOT / "ui"):
    if str(directory) not in sys.path:
        sys.path.insert(0, str(directory))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDialog, QLabel, QLineEdit,
    QMessageBox, QVBoxLayout, QWidget,
)

from services.character_workspace import load_workspace, save_workspace
from services.project_service import ProjectService
from translation.errors import TranslationConfigError
from translation.orchestrator import (
    ANALYSIS_CAPABLE_PROVIDERS,
    OPENAI_COMPATIBLE_API_PROVIDERS,
    TRANSLATION_ONLY_PROVIDERS,
    TranslationOrchestrator,
    _normalize_provider_id,
    resolve_analysis_provider,
)
from ui import i18n
from ui.controllers.character_controller import CharacterController
from ui.i18n import t
from ui.views.translation_settings import build_translation_settings

APP = QApplication.instance() or QApplication([])


class _Settings:
    def __init__(self, **values):
        self.values = dict(values)

    def value(self, key, default=None):
        return self.values.get(key, default)

    def setValue(self, key, value):
        self.values[key] = value


def _env(**overrides):
    values = {
        "CAPCAP_ANALYSIS_PROVIDER": "",
        "OPENAI_PROVIDER": "",
        "AI_POLISHER_PROVIDER": "",
    }
    values.update(overrides)
    return patch.dict(os.environ, values, clear=False)


def test_normalize_provider_id_aliases():
    assert _normalize_provider_id(" Gemini ") == "google_ai_studio"
    assert _normalize_provider_id("gemini_web") == "browser_ai"
    assert _normalize_provider_id("chatgpt_web") == "browser_ai"
    assert _normalize_provider_id("chatgpt") == "openai"
    assert _normalize_provider_id("xai") == "grok"
    assert _normalize_provider_id(" OpenAI ") == "openai"
    assert TRANSLATION_ONLY_PROVIDERS == frozenset({"google", "bing", "supporter_ai", "local_ai"})
    assert set(ANALYSIS_CAPABLE_PROVIDERS) == {
        "browser_ai", "google_ai_studio", "openai", "deepseek",
        "grok", "openrouter", "custom_openai", "ollama",
    }

    with _env(OPENAI_PROVIDER="local_ai", CAPCAP_ANALYSIS_PROVIDER="chatgpt"):
        assert resolve_analysis_provider("local_ai") == "openai"
    with _env(OPENAI_PROVIDER="local_ai", CAPCAP_ANALYSIS_PROVIDER="xai"):
        assert resolve_analysis_provider("local_ai") == "grok"
    with _env(OPENAI_PROVIDER="local_ai", CAPCAP_ANALYSIS_PROVIDER="gemini"):
        assert resolve_analysis_provider("local_ai") == "google_ai_studio"

    orchestrator = TranslationOrchestrator()
    with patch.dict(
        os.environ,
        {
            "OPENAI_API_KEY": "key",
            "OPENAI_MODEL": "model",
            "GOOGLE_AI_STUDIO_API_KEY": "key",
            "GOOGLE_AI_STUDIO_MODEL": "model",
            "GROK_API_KEY": "key",
            "GROK_MODEL": "model",
        },
        clear=False,
    ):
        for alias, canonical in (
            ("chatgpt", "openai"),
            ("xai", "grok"),
            ("gemini", "google_ai_studio"),
        ):
            provider_type, provider = orchestrator._resolve_ai_provider(alias)
            assert provider_type == canonical
            assert provider.provider_id == canonical


def test_resolve_analysis_provider_precedence():
    with _env(OPENAI_PROVIDER="local_ai", AI_POLISHER_PROVIDER="local_ai"):
        settings = _Settings(translation_provider="local_ai", analysis_provider="google_ai_studio")
        assert resolve_analysis_provider(settings=settings) == "google_ai_studio"

    with _env(OPENAI_PROVIDER="supporter_ai", AI_POLISHER_PROVIDER="supporter_ai"):
        settings = _Settings(translation_provider="supporter_ai", analysis_provider="browser_ai")
        assert resolve_analysis_provider(settings=settings) == "browser_ai"

    with _env(OPENAI_PROVIDER="local_ai", AI_POLISHER_PROVIDER="local_ai"):
        settings = _Settings(translation_provider="local_ai", analysis_provider="same")
        assert resolve_analysis_provider(settings=settings) == "local_ai"

    with _env(OPENAI_PROVIDER="local_ai", CAPCAP_ANALYSIS_PROVIDER="google_ai_studio"):
        settings = _Settings(translation_provider="local_ai", analysis_provider="google_ai_studio")
        assert resolve_analysis_provider("openai", settings=settings) == "openai"
        assert resolve_analysis_provider("gemini", settings=settings) == "google_ai_studio"
        assert resolve_analysis_provider("browser_ai", settings=settings) == "browser_ai"

    with _env(OPENAI_PROVIDER="local_ai", CAPCAP_ANALYSIS_PROVIDER="google_ai_studio"):
        settings = _Settings(translation_provider="local_ai", analysis_provider="same")
        assert resolve_analysis_provider("local_ai", settings=settings) == "google_ai_studio"
        assert resolve_analysis_provider("supporter_ai", settings=settings) == "google_ai_studio"
        assert resolve_analysis_provider("google", settings=settings) == "google_ai_studio"
        assert resolve_analysis_provider("bing", settings=settings) == "google_ai_studio"

    with _env(OPENAI_PROVIDER="local_ai", CAPCAP_ANALYSIS_PROVIDER="gemini_web"):
        assert resolve_analysis_provider("local_ai") == "browser_ai"

    with _env(OPENAI_PROVIDER="local_ai", CAPCAP_ANALYSIS_PROVIDER=""):
        settings = _Settings(translation_provider="local_ai", analysis_provider="openai")
        assert resolve_analysis_provider("local_ai", settings=settings) == "openai"


def test_run_video_analysis_rejects_translation_only_providers_with_settings_hint():
    orchestrator = TranslationOrchestrator()
    for provider, label in (("local_ai", "Local AI"), ("supporter_ai", "CapCap AI")):
        with _env(CAPCAP_ANALYSIS_PROVIDER="", OPENAI_PROVIDER=provider, AI_POLISHER_PROVIDER=provider):
            with pytest.raises(TranslationConfigError) as excinfo:
                orchestrator._run_video_analysis(
                    lambda *args, **kwargs: None,
                    [],
                    provider,
                    lambda *args: None,
                    lambda: False,
                    json_reply_key="profiles",
                )
            message = str(excinfo.value)
            assert label in message
            assert "Settings" in message


def test_run_video_analysis_uses_dedicated_analysis_provider_over_translation_only_override():
    orchestrator = TranslationOrchestrator()
    provider = MagicMock()
    provider.is_configured.return_value = True
    provider.generate_text.return_value = "ok"
    with _env(
        CAPCAP_ANALYSIS_PROVIDER="google_ai_studio",
        OPENAI_PROVIDER="local_ai",
        AI_POLISHER_PROVIDER="local_ai",
    ), patch.object(orchestrator, "_resolve_ai_provider", return_value=("google_ai_studio", provider)) as resolve:
        result = orchestrator._run_video_analysis(
            lambda source, generate_text, **kwargs: generate_text("prompt"),
            [],
            "local_ai",
            lambda *args: None,
            lambda: False,
            json_reply_key="profiles",
        )
    assert result == "ok"
    resolve.assert_called_once_with("google_ai_studio")


def test_ollama_provider_reads_ollama_env_with_openai_fallback():
    orchestrator = TranslationOrchestrator()
    with _env(
        OPENAI_PROVIDER="local_ai",
        OPENAI_MODEL="openai-model",
        OPENAI_BASE_URL="http://openai.test/v1",
        OPENAI_API_KEY="ollama",
        OLLAMA_MODEL="ollama-model",
        OLLAMA_BASE_URL="http://ollama.test/v1",
        OLLAMA_API_KEY="",
    ):
        provider_type, provider = orchestrator._resolve_ai_provider("ollama")
        assert provider_type == "ollama"
        assert provider.model_name == "ollama-model"
        assert provider.base_url == "http://ollama.test/v1"
        assert provider.api_key

    with _env(
        OPENAI_PROVIDER="local_ai",
        OPENAI_MODEL="openai-model",
        OPENAI_BASE_URL="http://openai.test/v1",
        OPENAI_API_KEY="ollama",
        OLLAMA_MODEL="",
        OLLAMA_BASE_URL="",
        OLLAMA_API_KEY="",
    ):
        provider_type, provider = orchestrator._resolve_ai_provider("ollama")
        assert provider_type == "ollama"
        assert provider.model_name == "openai-model"
        assert provider.base_url == "http://openai.test/v1"


def test_all_openai_compatible_api_providers_resolve_independently():
    orchestrator = TranslationOrchestrator()
    for provider_id, (display_name, env_prefix, default_base_url, default_model) in OPENAI_COMPATIBLE_API_PROVIDERS.items():
        with patch.dict(
            os.environ,
            {
                f"{env_prefix}_API_KEY": f"key-{provider_id}",
                f"{env_prefix}_MODEL": f"model-{provider_id}",
            },
            clear=False,
        ):
            os.environ.pop(f"{env_prefix}_BASE_URL", None)
            provider_type, provider = orchestrator._resolve_ai_provider(provider_id)
            assert provider_type == provider_id
            assert provider.provider_id == provider_id
            assert provider.display_name == display_name
            assert provider.api_key == f"key-{provider_id}"
            assert provider.model_name == f"model-{provider_id}"
            assert provider.base_url == default_base_url

        with patch.dict(os.environ, {}, clear=False):
            for suffix in ("_API_KEY", "_MODEL", "_BASE_URL"):
                os.environ.pop(f"{env_prefix}{suffix}", None)
            provider_type, provider = orchestrator._resolve_ai_provider(provider_id)
            assert provider_type == provider_id
            assert provider.model_name == default_model
            assert provider.base_url == default_base_url


def test_resolve_analysis_provider_supports_all_api_providers_with_local_ai_translator():
    for provider_id in OPENAI_COMPATIBLE_API_PROVIDERS:
        with _env(
            OPENAI_PROVIDER="local_ai",
            AI_POLISHER_PROVIDER="local_ai",
            CAPCAP_ANALYSIS_PROVIDER="",
        ):
            settings = _Settings(translation_provider="local_ai", analysis_provider=provider_id)
            assert resolve_analysis_provider(settings=settings) == provider_id
            assert resolve_analysis_provider("local_ai", settings=settings) == provider_id
        with _env(
            OPENAI_PROVIDER="local_ai",
            AI_POLISHER_PROVIDER="local_ai",
            CAPCAP_ANALYSIS_PROVIDER=provider_id,
        ):
            assert resolve_analysis_provider("local_ai") == provider_id


def _make_character_gui(tmp_path, *, segments=None, settings_values=None):
    gui = QWidget()
    gui.workspace_root = str(tmp_path)
    gui.project_service = ProjectService(str(tmp_path))
    gui.current_project_state = gui.project_service.ensure_project(str(tmp_path / "source.mp4"))
    gui.current_segments = segments or [
        {"start": 1.0, "end": 2.0, "text": "Hello", "speaker": "SPEAKER_00"},
    ]
    gui.current_translated_segments = []
    gui.video_path_edit = QLineEdit()
    gui._speaker_voice_assignments = lambda: gui.current_project_state.settings.get("speaker_voice_assignments", {})
    gui._speaker_timeline_color_hex = lambda _: "#83befc"
    gui._voice_display_entries = lambda **_: []
    gui.highlight_timeline_speaker = MagicMock()
    gui.get_source_language_code = lambda: "en"
    gui.get_target_language_code = lambda: "vi"
    gui.get_transcription_engine = lambda: "whisper"
    gui.ensure_current_project = lambda: gui.current_project_state
    gui._detected_speaker_ids = lambda: []
    gui.settings = _Settings(**(settings_values or {}))
    for name in (
        "_sync_segment_models_from_current_segments",
        "_refresh_speaker_subtitle_colors_if_needed",
        "persist_current_timeline_project_data",
        "refresh_ui_state",
        "get_active_segments",
    ):
        setattr(gui, name, MagicMock())
    gui.timeline = MagicMock()
    controller = CharacterController(gui)
    controller._test_panel = controller.build_panel()
    return gui, controller


def _cleanup_character_controller(gui, controller):
    controller.busy = False
    if controller.dialog is not None:
        controller.dialog.close()
        controller.dialog.deleteLater()
        controller.dialog = None
    gui.deleteLater()
    APP.processEvents()


def test_character_run_blocks_local_ai_context_before_worker(tmp_path):
    gui, controller = _make_character_gui(
        tmp_path,
        settings_values={"translation_provider": "local_ai", "analysis_provider": "same"},
    )
    gui._last_translation_provider = "local_ai"
    try:
        with _env(CAPCAP_ANALYSIS_PROVIDER="", OPENAI_PROVIDER="local_ai", AI_POLISHER_PROVIDER="local_ai"):
            with patch.object(QMessageBox, "information") as info, \
                 patch.object(QMessageBox, "question") as question, \
                 patch("ui.controllers.character_controller.CharacterAnalysisWorker") as worker_cls:
                controller.run(speakers=True, context=True)
        worker_cls.assert_not_called()
        question.assert_not_called()
        info.assert_called_once()
        message = info.call_args.args[2]
        assert message == t(
            "Local AI (Index-Translate-2B) only translates subtitles. "
            "Choose an Analysis AI provider in Settings → AI Translation."
        )
        assert controller.busy is False
    finally:
        _cleanup_character_controller(gui, controller)


def test_character_run_allows_offline_speakers_only_with_local_ai(tmp_path):
    gui, controller = _make_character_gui(
        tmp_path,
        settings_values={"translation_provider": "local_ai", "analysis_provider": "same"},
    )
    gui._last_translation_provider = "local_ai"
    try:
        with _env(CAPCAP_ANALYSIS_PROVIDER="", OPENAI_PROVIDER="local_ai", AI_POLISHER_PROVIDER="local_ai"):
            with patch.object(QMessageBox, "information") as info, \
                 patch("ui.controllers.character_controller.CharacterAnalysisWorker") as worker_cls:
                controller.run(speakers=True, context=False)
        info.assert_not_called()
        worker_cls.assert_called_once()
        assert worker_cls.call_args.args[3] is True
        assert worker_cls.call_args.args[4] is False
    finally:
        _cleanup_character_controller(gui, controller)


def test_character_run_uses_dedicated_analysis_provider_when_context_requested(tmp_path):
    gui, controller = _make_character_gui(
        tmp_path,
        settings_values={"translation_provider": "local_ai", "analysis_provider": "google_ai_studio"},
    )
    gui._last_translation_provider = "local_ai"
    try:
        with _env(CAPCAP_ANALYSIS_PROVIDER="", OPENAI_PROVIDER="local_ai", AI_POLISHER_PROVIDER="local_ai"):
            with patch.object(QMessageBox, "information") as info, \
                 patch("ui.controllers.character_controller.CharacterAnalysisWorker") as worker_cls:
                controller.run(speakers=True, context=True)
        info.assert_not_called()
        worker_cls.assert_called_once()
        assert worker_cls.call_args.args[3] is True
        assert worker_cls.call_args.args[4] is True
        assert worker_cls.call_args.args[7] == "google_ai_studio"
    finally:
        _cleanup_character_controller(gui, controller)


def test_character_finished_prunes_stale_speaker_profiles_and_relations(tmp_path):
    detected = ["SPEAKER_00", "SPEAKER_01", "SPEAKER_02"]
    all_old = [f"SPEAKER_{index:02d}" for index in range(7)]
    cues = [
        {"start": float(index), "end": float(index) + 0.5, "text": f"Line {index}", "speaker": speaker}
        for index, speaker in enumerate(detected)
    ]
    gui, controller = _make_character_gui(tmp_path, segments=cues)
    try:
        old_profiles = {
            speaker: {
                "name": speaker,
                "relations": {
                    other: {"self": "I", "address": "you", "relationship": ""}
                    for other in all_old
                    if other != speaker
                },
            }
            for speaker in all_old
        }
        save_workspace(controller.root(), {"context": "Old context", "profiles": old_profiles})
        worker = SimpleNamespace(
            isInterruptionRequested=lambda: False,
            requestInterruption=MagicMock(),
            audio=str(Path(controller.root()) / "source" / "extracted_audio.wav"),
            diarization_mode="standard",
        )
        gui.character_analysis_thread = worker
        controller.finished(
            controller.root(),
            True,
            worker,
            {
                "workspace": None,
                "turns": [
                    {"start": float(index), "end": float(index) + 0.5, "speaker": speaker}
                    for index, speaker in enumerate(detected)
                ],
            },
            cues,
            "",
        )
        profiles = load_workspace(controller.root())["profiles"]
        assert set(profiles) == set(detected)
        for speaker in detected:
            assert set(profiles[speaker]["relations"]) == set(detected) - {speaker}
    finally:
        _cleanup_character_controller(gui, controller)


@contextlib.contextmanager
def _patch_local_ai_status():
    mock = MagicMock(return_value={"ready": True, "summary": "Ready"})
    with contextlib.ExitStack() as stack:
        patched = False
        for module_name in ("services.local_translate_resources", "app.services.local_translate_resources"):
            try:
                module = importlib.import_module(module_name)
            except ImportError:
                continue
            stack.enter_context(patch.object(module, "local_ai_status", mock))
            patched = True
        assert patched
        yield mock


def _find_label_with_text(content, expected):
    return next(
        (label for label in content.findChildren(QLabel) if label.text() == expected),
        None,
    )


def test_build_translation_settings_analysis_provider_and_status():
    i18n.set_language("en", _Settings())
    with tempfile.TemporaryDirectory() as folder:
        settings = QSettings(str(Path(folder) / "settings.ini"), QSettings.IniFormat)
        settings.setValue("translation_provider", "google")
        settings.remove("analysis_provider")
        dialog = QDialog()
        content = QWidget(dialog)
        layout = QVBoxLayout(content)
        stack = contextlib.ExitStack()
        provider_env = {
            "OPENAI_PROVIDER": "google",
            "AI_POLISHER_PROVIDER": "google",
            "CAPCAP_ANALYSIS_PROVIDER": "",
            "OLLAMA_MODEL": "",
            "OLLAMA_BASE_URL": "",
        }
        for env_prefix in (
            "GOOGLE_AI_STUDIO", "OPENAI", "DEEPSEEK", "GROK",
            "OPENROUTER", "CUSTOM_OPENAI",
        ):
            settings_prefix = env_prefix.lower()
            settings.remove(f"{settings_prefix}_api_key")
            settings.remove(f"{settings_prefix}_model")
            settings.remove(f"{settings_prefix}_base_url")
            provider_env[f"{env_prefix}_API_KEY"] = ""
            provider_env[f"{env_prefix}_MODEL"] = ""
            provider_env[f"{env_prefix}_BASE_URL"] = ""
        stack.enter_context(_env(**provider_env))
        stack.enter_context(_patch_local_ai_status())
        stack.enter_context(patch(
            "translation.providers.browser_bridge_provider.ensure_bridge_server_running",
            return_value=None,
        ))
        stack.enter_context(patch(
            "translation.providers.browser_bridge_provider.get_bridge_status",
            return_value={"ok": False, "extension_connected": False},
        ))
        fields = build_translation_settings(dialog, content, layout, settings, lambda *_args: None)
        try:
            provider_values = [fields.provider.itemData(index) for index in range(fields.provider.count())]
            for provider_id in OPENAI_COMPATIBLE_API_PROVIDERS:
                assert provider_id in provider_values
            combo = fields.analysis_provider
            assert isinstance(combo, QComboBox)
            assert combo.objectName() == "analysisProviderCombo"
            values = [combo.itemData(index) for index in range(combo.count())]
            assert values == [
                "same", "browser_ai", "google_ai_studio", "openai",
                "deepseek", "grok", "openrouter", "custom_openai", "ollama",
            ]
            for provider_id in OPENAI_COMPATIBLE_API_PROVIDERS:
                assert provider_id in values
            assert combo.currentData() == "same"

            placeholders = {
                "google_ai_studio": "e.g. gemini-3.8-flash",
                "openai": "e.g. gpt-4o-mini, gpt-4.1-mini",
                "deepseek": "e.g. deepseek-chat, deepseek-reasoner",
                "grok": "e.g. grok-3-mini, grok-3",
                "openrouter": "e.g. google/gemini-2.5-flash, anthropic/claude-sonnet-4",
                "custom_openai": "e.g. your-model-name",
            }
            default_bases = {
                "google_ai_studio": "https://generativelanguage.googleapis.com/v1beta/openai/",
                "openai": "https://api.openai.com/v1/",
                "deepseek": "https://api.deepseek.com/v1",
                "grok": "https://api.x.ai/v1",
                "openrouter": "https://openrouter.ai/api/v1",
                "custom_openai": "",
            }
            for provider_id in OPENAI_COMPATIBLE_API_PROVIDERS:
                fields.provider.setCurrentIndex(fields.provider.findData(provider_id))
                APP.processEvents()
                assert fields.model.text() == ""
                assert fields.model.placeholderText() == placeholders[provider_id]
                assert fields.base_url.text() == default_bases[provider_id]
                assert not fields.api_key.parentWidget().isHidden()
                assert not fields.model.isHidden()
                assert not fields.base_url.isHidden()
                if provider_id == "custom_openai":
                    assert fields.base_url.placeholderText() == "https://your-api-endpoint/v1"

            fields.provider.setCurrentIndex(fields.provider.findData("local_ai"))
            APP.processEvents()
            selected_message = t(
                "Selected translator only translates subtitles. "
                "Pick an Analysis AI provider above to use Context, Summary, and QA."
            )
            status_label = _find_label_with_text(content, selected_message)
            assert status_label is not None
            assert not status_label.isHidden()
            assert "#fbbf24" in status_label.styleSheet()

            fields.provider.setCurrentIndex(fields.provider.findData("google_ai_studio"))
            APP.processEvents()
            assert status_label.text() == ""
            assert status_label.isHidden()

            combo.setCurrentIndex(combo.findData("google_ai_studio"))
            APP.processEvents()
            key_message = t(
                "API key for {provider} is not set yet. "
                "Select it in Translator Provider once to enter its key, then switch back.",
                provider="Google AI Studio (Gemini)",
            )
            assert status_label.text() == key_message
            assert "#fbbf24" in status_label.styleSheet()

            fields.api_key.setText("test-key")
            APP.processEvents()
            teal_message = t(
                "Context, Summary, and QA will use {provider}.",
                provider="Google AI Studio (Gemini)",
            )
            assert status_label.text() == teal_message
            assert "#6ee7d6" in status_label.styleSheet()

            fields.api_key.clear()
            APP.processEvents()
            assert status_label.text() == key_message
            assert "#fbbf24" in status_label.styleSheet()

            combo.setCurrentIndex(combo.findData("ollama"))
            APP.processEvents()
            ollama_message = t("Context, Summary, and QA will use {provider}.", provider="Ollama (Local)")
            assert status_label.text() == ollama_message
            assert "#6ee7d6" in status_label.styleSheet()

            combo.setCurrentIndex(combo.findData("same"))
            fields.provider.setCurrentIndex(fields.provider.findData("openai"))
            APP.processEvents()
            assert status_label.text() == ""
            assert status_label.isHidden()
        finally:
            stack.close()
            dialog.reject()
            dialog.deleteLater()
            APP.processEvents()
