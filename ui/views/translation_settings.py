import json
import os
import sys
import threading
from dataclasses import dataclass

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QHBoxLayout, QLabel, QLineEdit,
    QMessageBox, QPushButton, QSpinBox, QVBoxLayout, QWidget,
)

from ui.i18n import t
from ui.widgets.supporter_translation_quota import SupporterQuotaMonitor

try:
    from translation.providers import browser_bridge_provider as _browser_bridge_provider
except Exception:
    try:
        from app.translation.providers import browser_bridge_provider as _browser_bridge_provider
    except Exception:
        _browser_bridge_provider = None

if _browser_bridge_provider is not None:
    request_open_web_tab = getattr(_browser_bridge_provider, "request_open_web_tab", None)
    request_detect_web_models = getattr(_browser_bridge_provider, "request_detect_web_models", None)
    request_detect_gemini_accounts = getattr(_browser_bridge_provider, "request_detect_gemini_accounts", None)
else:
    request_open_web_tab = None
    request_detect_web_models = None
    request_detect_gemini_accounts = None

if request_open_web_tab is None:
    def request_open_web_tab(platform="gemini", temporary_chat=True, account_index=None, model=None):
        return {"ok": False}

if request_detect_web_models is None:
    def request_detect_web_models(platform="gemini", *, temporary_chat=True, account_index=None, timeout=25.0):
        return {"ok": False, "models": [], "error": "Browser AI bridge is unavailable."}

if request_detect_gemini_accounts is None:
    def request_detect_gemini_accounts(timeout=25.0):
        return {"ok": False, "accounts": [], "error": "Browser AI bridge is unavailable."}


_ORIGINAL_BRIDGE_CALLABLES = {
    "request_open_web_tab": request_open_web_tab,
    "request_detect_web_models": request_detect_web_models,
    "request_detect_gemini_accounts": request_detect_gemini_accounts,
}


def _resolve_bridge_callable(attr_name):
    """Resolve a bridge function, honoring patches on either loaded module alias."""
    local_current = globals().get(attr_name)
    local_original = _ORIGINAL_BRIDGE_CALLABLES.get(attr_name)
    if local_current is not None and local_current is not local_original:
        return local_current
    for module_name in ("ui.views.translation_settings", "views.translation_settings"):
        other_module = sys.modules.get(module_name)
        if other_module is None or other_module is sys.modules.get(__name__):
            continue
        other_current = getattr(other_module, attr_name, None)
        other_original = getattr(other_module, "_ORIGINAL_BRIDGE_CALLABLES", {}).get(attr_name)
        if other_current is not None and other_original is not None and other_current is not other_original:
            return other_current
    if _browser_bridge_provider is not None:
        provider_current = getattr(_browser_bridge_provider, attr_name, None)
        if provider_current is not None and provider_current is not local_original:
            return provider_current
    return local_current


_API_PROVIDER_META = {
    "google_ai_studio": {
        "label": "Google AI Studio (Gemini)",
        "env_prefix": "GOOGLE_AI_STUDIO",
        "default_base_url": "https://generativelanguage.googleapis.com/v1beta/openai/",
        "model_placeholder": "e.g. gemini-3.8-flash",
        "hint": "Use a Google AI Studio Gemini API key: https://aistudio.google.com/apikey",
    },
    "openai": {
        "label": "OpenAI (ChatGPT)",
        "env_prefix": "OPENAI",
        "default_base_url": "https://api.openai.com/v1/",
        "model_placeholder": "e.g. gpt-4o-mini, gpt-4.1-mini",
        "hint": "Get an API key at https://platform.openai.com/api-keys",
    },
    "deepseek": {
        "label": "DeepSeek",
        "env_prefix": "DEEPSEEK",
        "default_base_url": "https://api.deepseek.com/v1",
        "model_placeholder": "e.g. deepseek-chat, deepseek-reasoner",
        "hint": "Use a DeepSeek API key: https://platform.deepseek.com/api_keys",
    },
    "grok": {
        "label": "xAI (Grok)",
        "env_prefix": "GROK",
        "default_base_url": "https://api.x.ai/v1",
        "model_placeholder": "e.g. grok-3-mini, grok-3",
        "hint": "Use an xAI (Grok) API key: https://console.x.ai/",
    },
    "openrouter": {
        "label": "OpenRouter",
        "env_prefix": "OPENROUTER",
        "default_base_url": "https://openrouter.ai/api/v1",
        "model_placeholder": "e.g. google/gemini-2.5-flash, anthropic/claude-sonnet-4",
        "hint": "Use an OpenRouter API key: https://openrouter.ai/keys",
    },
    "custom_openai": {
        "label": "Custom OpenAI-Compatible",
        "env_prefix": "CUSTOM_OPENAI",
        "default_base_url": "",
        "model_placeholder": "e.g. your-model-name",
        "hint": (
            "Use any OpenAI-compatible endpoint (LM Studio, proxy, relay, vLLM). "
            "Enter its API key, model name, and base URL."
        ),
    },
}
_API_PROVIDER_ORDER = (
    "google_ai_studio", "openai", "deepseek", "grok", "openrouter", "custom_openai",
)
_VALID_UI_PROVIDERS = frozenset({
    "google", "bing", "browser_ai", "supporter_ai", "local_ai", "ollama",
    *_API_PROVIDER_ORDER,
})


def _normalize_ui_provider_id(value) -> str:
    normalized = str(value or "").strip().lower()
    if normalized == "gemini":
        return "google_ai_studio"
    if normalized == "chatgpt":
        return "openai"
    if normalized == "xai":
        return "grok"
    if normalized in ("gemini_web", "chatgpt_web"):
        return "browser_ai"
    return normalized


class _ScanSignals(QObject):
    finished = Signal(str, str, dict)
    accounts_finished = Signal(dict)


@dataclass(frozen=True)
class TranslationSettingsFields:
    provider: QComboBox
    api_key: QLineEdit
    model: QLineEdit
    base_url: QLineEdit
    preset: QComboBox
    browser_platform: QComboBox
    browser_temp_chat: QCheckBox
    browser_workers: QComboBox
    browser_gemini_account: QComboBox
    browser_model: QComboBox
    browser_models: dict
    supporter_quota: QLabel | None = None
    local_ai_model: QComboBox | None = None
    local_ai_device: QComboBox | None = None
    local_ai_batch_size: QSpinBox | None = None
    local_ai_slots: QComboBox | None = None
    local_ai_status: QLabel | None = None
    fallback_mode: QComboBox | None = None
    analysis_provider: QComboBox | None = None


def _normalize_ui_account_index(value) -> str:
    try:
        index = int(str(value).strip())
    except (TypeError, ValueError):
        return "0"
    return str(index) if 0 <= index <= 4 else "0"


def _normalize_account_cache_index(value) -> str:
    try:
        index = int(str(value).strip())
    except (TypeError, ValueError):
        return "0"
    return str(index) if 0 <= index <= 9 else "0"


def build_translation_settings(dialog, content, layout, settings, log) -> TranslationSettingsFields:
    try:
        from translation.providers.browser_bridge_provider import (
            ensure_bridge_server_running,
            get_bridge_status,
        )
        ensure_bridge_server_running()
    except Exception:
        get_bridge_status = lambda: {"ok": False, "extension_connected": False}

    provider_layout = QHBoxLayout()
    provider_label = QLabel(t("Translator Provider:"), content)
    provider_layout.addWidget(provider_label)
    provider_combo = QComboBox(content)
    provider_combo.addItem("Google Translate (free, no key)", "google")
    provider_combo.addItem("Bing Translator (free, no key)", "bing")
    provider_combo.addItem(t("Direct Browser AI (Gemini / ChatGPT Web)"), "browser_ai")
    provider_combo.addItem(t("CapCap AI (Supporter)"), "supporter_ai")
    provider_combo.addItem(t("Local AI (Index-Translate-2B, Offline)"), "local_ai")
    for provider_id in _API_PROVIDER_ORDER:
        provider_combo.addItem(t(_API_PROVIDER_META[provider_id]["label"]), provider_id)
    provider_combo.addItem("Ollama (Local)", "ollama")
    current_provider = _normalize_ui_provider_id(
        os.getenv("OPENAI_PROVIDER")
        or os.getenv("AI_POLISHER_PROVIDER")
        or settings.value("translation_provider", "google")
    )
    if current_provider not in _VALID_UI_PROVIDERS:
        current_provider = "google"
    idx = provider_combo.findData(current_provider)
    if idx >= 0:
        provider_combo.setCurrentIndex(idx)
    provider_layout.addWidget(provider_combo, 1)
    layout.addLayout(provider_layout)

    def _provider_values(provider):
        if provider in ("supporter_ai", "local_ai"):
            return ("", "", "")
        if provider == "ollama":
            return (
                "",
                os.getenv("OLLAMA_MODEL", "") or os.getenv("OPENAI_MODEL", "") or str(settings.value("ollama_model", "") or "gemma4:31b-cloud"),
                os.getenv("OLLAMA_BASE_URL", "") or os.getenv("OPENAI_BASE_URL", "") or str(settings.value("ollama_base_url", "") or "http://localhost:11434/v1"),
            )
        meta = _API_PROVIDER_META.get(provider)
        if meta is None:
            return ("", "", "")
        env_prefix = meta["env_prefix"]
        settings_prefix = env_prefix.lower()
        if provider == "google_ai_studio":
            legacy = str(os.getenv("OPENAI_PROVIDER") or "").strip().lower() == "gemini"
            return (
                os.getenv("GOOGLE_AI_STUDIO_API_KEY", "") or (os.getenv("OPENAI_API_KEY", "") if legacy else "") or str(settings.value("google_ai_studio_api_key", "") or ""),
                os.getenv("GOOGLE_AI_STUDIO_MODEL", "") or (os.getenv("OPENAI_MODEL", "") if legacy else "") or str(settings.value("google_ai_studio_model", "") or ""),
                os.getenv("GOOGLE_AI_STUDIO_BASE_URL", "") or (os.getenv("OPENAI_BASE_URL", "") if legacy else "") or str(settings.value("google_ai_studio_base_url", "") or ""),
            )
        return (
            os.getenv(f"{env_prefix}_API_KEY", "") or str(settings.value(f"{settings_prefix}_api_key", "") or ""),
            os.getenv(f"{env_prefix}_MODEL", "") or str(settings.value(f"{settings_prefix}_model", "") or ""),
            os.getenv(f"{env_prefix}_BASE_URL", "") or str(settings.value(f"{settings_prefix}_base_url", "") or ""),
        )

    initial_key, initial_model, initial_base_url = _provider_values(current_provider)

    key_section_widget = QWidget(content)
    key_layout = QVBoxLayout(key_section_widget)
    key_layout.setContentsMargins(0, 0, 0, 0)
    key_label = QLabel(t("API Key:"), key_section_widget)
    key_edit = QLineEdit(key_section_widget)
    key_edit.setEchoMode(QLineEdit.Password)
    key_edit.setText(initial_key)
    key_layout.addWidget(key_label)
    key_layout.addWidget(key_edit)
    layout.addWidget(key_section_widget)

    model_layout = QVBoxLayout()
    model_label = QLabel(t("AI Model:"), content)
    model_edit = QLineEdit(content)
    model_edit.setText(initial_model)
    model_layout.addWidget(model_label)
    model_layout.addWidget(model_edit)
    layout.addLayout(model_layout)

    base_url_layout = QVBoxLayout()
    base_url_label = QLabel("API URL:", content)
    base_url_edit = QLineEdit(content)
    base_url_edit.setText(initial_base_url)
    base_url_layout.addWidget(base_url_label)
    base_url_layout.addWidget(base_url_edit)
    layout.addLayout(base_url_layout)

    browser_ai_widget = QWidget(content)
    browser_ai_layout = QVBoxLayout(browser_ai_widget)
    browser_ai_layout.setContentsMargins(0, 0, 0, 0)
    browser_ai_layout.setSpacing(8)

    browser_platform_layout = QHBoxLayout()
    browser_platform_label = QLabel(t("Web AI Platform:"), browser_ai_widget)
    browser_platform_combo = QComboBox(browser_ai_widget)
    browser_platform_combo.addItem("Google Gemini Web (gemini.google.com)", "gemini")
    browser_platform_combo.addItem("ChatGPT Web (chatgpt.com)", "chatgpt")
    initial_browser_plat = str(os.getenv("CAPCAP_BROWSER_AI_PLATFORM") or settings.value("browser_ai_platform", "gemini") or "gemini").strip().lower()
    idx_bp = browser_platform_combo.findData(initial_browser_plat)
    if idx_bp >= 0:
        browser_platform_combo.setCurrentIndex(idx_bp)
    browser_platform_layout.addWidget(browser_platform_label)
    browser_platform_layout.addWidget(browser_platform_combo, 1)
    browser_ai_layout.addLayout(browser_platform_layout)

    initial_gemini_account = _normalize_ui_account_index(
        os.getenv("CAPCAP_BROWSER_AI_GEMINI_ACCOUNT") or settings.value("browser_ai_gemini_account", "0")
    )
    browser_models = {
        "gemini": str(
            os.getenv("CAPCAP_BROWSER_AI_GEMINI_MODEL")
            or settings.value("browser_ai_gemini_model", "")
            or ""
        ).strip(),
        "chatgpt": str(
            os.getenv("CAPCAP_BROWSER_AI_CHATGPT_MODEL")
            or settings.value("browser_ai_chatgpt_model", "")
            or ""
        ).strip(),
    }

    def _parse_cached_models(raw):
        if not raw:
            return []
        try:
            data = json.loads(raw) if isinstance(raw, str) else raw
        except Exception:
            return []
        if not isinstance(data, list):
            return []
        cached = []
        for entry in data:
            if not isinstance(entry, dict):
                continue
            model_id = str(entry.get("id", "") or "").strip()
            if not model_id:
                continue
            label = str(entry.get("label", "") or model_id).strip() or model_id
            cached.append({"id": model_id, "label": label})
        return cached

    def _load_cached_models(platform, account_index="0"):
        platform_norm = "chatgpt" if str(platform).strip().lower() == "chatgpt" else "gemini"
        if platform_norm == "chatgpt":
            keys = ["browser_ai_chatgpt_models_cache"]
        else:
            account_norm = _normalize_account_cache_index(account_index)
            keys = [f"browser_ai_gemini_models_cache_u{account_norm}"]
            if account_norm == "0":
                keys.append("browser_ai_gemini_models_cache")
        for key in keys:
            cached = _parse_cached_models(settings.value(key, ""))
            if cached:
                return cached
        return []

    def _save_cached_models(platform, models, account_index="0"):
        platform_norm = "chatgpt" if str(platform).strip().lower() == "chatgpt" else "gemini"
        serialized = json.dumps(list(models or []), ensure_ascii=False)
        if platform_norm == "chatgpt":
            settings.setValue("browser_ai_chatgpt_models_cache", serialized)
            return
        account_norm = _normalize_account_cache_index(account_index)
        settings.setValue(f"browser_ai_gemini_models_cache_u{account_norm}", serialized)
        if account_norm == "0":
            settings.setValue("browser_ai_gemini_models_cache", serialized)

    def _load_cached_gemini_accounts():
        raw = settings.value("browser_ai_gemini_accounts_cache", "[]")
        if not raw:
            return []
        try:
            data = json.loads(raw) if isinstance(raw, str) else raw
        except Exception:
            return []
        if not isinstance(data, list):
            return []
        cached = []
        seen = set()
        for entry in data:
            if not isinstance(entry, dict):
                continue
            raw_index = str(entry.get("index", "") or "").strip()
            if not raw_index:
                continue
            index = _normalize_account_cache_index(raw_index)
            if index in seen:
                continue
            seen.add(index)
            email = str(entry.get("email", "") or "").strip()
            cached.append({"index": index, "email": email})
        return cached

    def _save_cached_gemini_accounts(accounts):
        cleaned = []
        seen = set()
        for entry in list(accounts or []):
            if not isinstance(entry, dict):
                continue
            raw_index = str(entry.get("index", "") or "").strip()
            if not raw_index:
                continue
            index = _normalize_account_cache_index(raw_index)
            if index in seen:
                continue
            seen.add(index)
            email = str(entry.get("email", "") or "").strip()
            cleaned.append({"index": index, "email": email})
        settings.setValue(
            "browser_ai_gemini_accounts_cache",
            json.dumps(cleaned, ensure_ascii=False),
        )

    browser_gemini_account_widget = QWidget(browser_ai_widget)
    browser_gemini_account_widget.setObjectName("browserAIGeminiAccountWidget")
    browser_gemini_account_outer_layout = QVBoxLayout(browser_gemini_account_widget)
    browser_gemini_account_outer_layout.setContentsMargins(0, 0, 0, 0)
    browser_gemini_account_outer_layout.setSpacing(4)
    browser_gemini_account_layout = QHBoxLayout()
    browser_gemini_account_label = QLabel(t("Google Account:"), browser_gemini_account_widget)
    browser_gemini_account_combo = QComboBox(browser_gemini_account_widget)
    browser_gemini_account_combo.setObjectName("browserAIGeminiAccountComboBox")
    browser_gemini_account_combo.setToolTip(
        t("Select which signed-in Google account (/u/0, /u/1, ...) Gemini Web opens in your browser profile.")
    )
    scan_accounts_btn = QPushButton(t("Scan Accounts"), browser_gemini_account_widget)
    scan_accounts_btn.setObjectName("browserAIScanAccountsBtn")
    browser_gemini_account_layout.addWidget(browser_gemini_account_label)
    browser_gemini_account_layout.addWidget(browser_gemini_account_combo, 1)
    browser_gemini_account_layout.addWidget(scan_accounts_btn)
    browser_gemini_account_outer_layout.addLayout(browser_gemini_account_layout)
    browser_account_status_label = QLabel(browser_gemini_account_widget)
    browser_account_status_label.setObjectName("browserAIAccountStatusLabel")
    browser_account_status_label.setWordWrap(True)
    browser_account_status_label.setVisible(False)
    browser_gemini_account_outer_layout.addWidget(browser_account_status_label)
    browser_ai_layout.addWidget(browser_gemini_account_widget)

    def _gemini_account_label(index, email):
        if index == "0":
            if email:
                return t("Default (/u/0 — {email})", email=email)
            return t("Default (/u/0 — primary account)")
        if email:
            return t("Account {index} (/u/{index} — {email})", index=index, email=email)
        return t("Account {index} (/u/{index})", index=index)

    def _populate_gemini_account_combo(selected_index=None):
        if selected_index is None:
            selected_index = browser_gemini_account_combo.currentData()
        selected = _normalize_account_cache_index(selected_index or "0")
        cached_accounts = _load_cached_gemini_accounts()
        blocked = browser_gemini_account_combo.blockSignals(True)
        try:
            browser_gemini_account_combo.clear()
            seen = set()
            if cached_accounts:
                for entry in cached_accounts:
                    index = entry["index"]
                    if index in seen:
                        continue
                    seen.add(index)
                    browser_gemini_account_combo.addItem(
                        _gemini_account_label(index, entry.get("email", "")),
                        index,
                    )
            else:
                for account_index in ("0", "1", "2", "3", "4"):
                    seen.add(account_index)
                    browser_gemini_account_combo.addItem(
                        _gemini_account_label(account_index, ""),
                        account_index,
                    )
            if selected not in seen:
                browser_gemini_account_combo.addItem(
                    _gemini_account_label(selected, ""),
                    selected,
                )
            idx_selected = browser_gemini_account_combo.findData(selected)
            browser_gemini_account_combo.setCurrentIndex(idx_selected if idx_selected >= 0 else 0)
        finally:
            browser_gemini_account_combo.blockSignals(blocked)

    browser_chatgpt_account_hint = QLabel(
        t("To switch ChatGPT accounts, use another Chrome/Edge profile or sign in via 'Open Web AI Tab'."),
        browser_ai_widget,
    )
    browser_chatgpt_account_hint.setObjectName("browserAIChatGPTAccountHint")
    browser_chatgpt_account_hint.setWordWrap(True)
    browser_chatgpt_account_hint.setStyleSheet("color: #94a3b8; font-size: 11px;")
    browser_ai_layout.addWidget(browser_chatgpt_account_hint)

    browser_model_row = QHBoxLayout()
    browser_model_label = QLabel(t("Web AI Model:"), browser_ai_widget)
    browser_model_combo = QComboBox(browser_ai_widget)
    browser_model_combo.setObjectName("browserAIModelComboBox")
    browser_model_combo.setEditable(True)
    browser_model_combo.setInsertPolicy(QComboBox.NoInsert)
    browser_model_combo.lineEdit().setPlaceholderText(t("Default on web (recommended)"))
    browser_model_combo.setToolTip(
        t(
            "Leave empty or choose 'Default on web' to use the browser's active model, click 'Scan Models' "
            "to detect models from your signed-in account, or type a model name/slug manually."
        )
    )
    scan_models_btn = QPushButton(t("Scan Models"), browser_ai_widget)
    scan_models_btn.setObjectName("browserAIScanModelsBtn")
    browser_model_row.addWidget(browser_model_label)
    browser_model_row.addWidget(browser_model_combo, 1)
    browser_model_row.addWidget(scan_models_btn)
    browser_ai_layout.addLayout(browser_model_row)

    browser_model_status_label = QLabel(browser_ai_widget)
    browser_model_status_label.setObjectName("browserAIModelStatusLabel")
    browser_model_status_label.setWordWrap(True)
    browser_model_status_label.setVisible(False)
    browser_ai_layout.addWidget(browser_model_status_label)

    browser_temp_chat_cb = QCheckBox(t("Temporary chat / Do not save chat history (prevents chat clutter)"), browser_ai_widget)
    initial_temp_chat = str(os.getenv("CAPCAP_BROWSER_AI_TEMP_CHAT", settings.value("browser_ai_temp_chat", "1"))).strip().lower() not in ("0", "false", "no")
    browser_temp_chat_cb.setChecked(initial_temp_chat)
    browser_temp_chat_cb.setToolTip(t("Uses Temporary Chat on ChatGPT and verifies Temporary Chat is enabled on Gemini before sending. If unavailable, translation stops with an error."))
    browser_ai_layout.addWidget(browser_temp_chat_cb)

    browser_workers_row = QHBoxLayout()
    browser_workers_row.addWidget(QLabel(t("Concurrent batches:"), browser_ai_widget))
    browser_workers_combo = QComboBox(browser_ai_widget)
    browser_workers_combo.setObjectName("browserAIWorkersComboBox")
    browser_workers_combo.addItem(t("1 — Sequential"), "1")
    for browser_worker_count in (2, 3, 4):
        browser_workers_combo.addItem(t("{count} — Parallel, separate chats", count=browser_worker_count), str(browser_worker_count))
    browser_workers_combo.setToolTip(t("Each parallel batch uses a separate tab or window. Keep Gemini windows visible and uncovered. Speed depends on your AI account limits."))
    initial_workers = str(os.getenv("CAPCAP_BROWSER_AI_WORKERS") or settings.value("browser_ai_workers", "1"))
    browser_workers_combo.setCurrentIndex(max(0, browser_workers_combo.findData(initial_workers)))
    browser_workers_row.addWidget(browser_workers_combo, 1)
    browser_ai_layout.addLayout(browser_workers_row)
    browser_workers_hint = QLabel(t("While translating, keep GPT/Gemini windows visible and large enough to show the chat controls. Do not minimize them to the taskbar or cover them completely; this may delay sending or reading replies."), browser_ai_widget)
    browser_workers_hint.setWordWrap(True)
    browser_ai_layout.addWidget(browser_workers_hint)

    ext_status_label = QLabel(browser_ai_widget)
    ext_status_label.setWordWrap(True)
    browser_ai_layout.addWidget(ext_status_label)

    extension_update_note = t(
        "After updating CapCap, click Reload for the CapCap extension at chrome://extensions or edge://extensions, then refresh open GPT/Gemini tabs. "
        "If the extension is in a different folder, update that copy or use Load unpacked with the new folder first."
    )

    def refresh_extension_status():
        st = get_bridge_status()
        if st.get("extension_connected"):
            port = st.get("port", 18765)
            ext_status_label.setText(t("🟢 Browser Extension Connected (Port {port}) — Synchronized with CapCap", port=port))
            ext_status_label.setStyleSheet("color: #34d399; font-weight: 500;")
        else:
            ext_status_label.setText(t("⚪ Browser Extension Not Connected — Click 'Quick Install Extension' below"))
            ext_status_label.setStyleSheet("color: #fbbf24; font-weight: 500;")

    active_plat = browser_platform_combo.currentData() or "gemini"
    active_gemini_account = initial_gemini_account
    gemini_account_models = {active_gemini_account: browser_models.get("gemini", "")}
    _scan_state = {
        "closed": False,
        "scanning": False,
        "scanning_accounts": False,
        "populating": False,
    }

    def _sync_browser_env():
        plat = browser_platform_combo.currentData() or "gemini"
        temp_chat = browser_temp_chat_cb.isChecked()
        os.environ["CAPCAP_BROWSER_AI_PLATFORM"] = plat
        os.environ["CAPCAP_BROWSER_AI_TEMP_CHAT"] = "1" if temp_chat else "0"
        os.environ["CAPCAP_BROWSER_AI_WORKERS"] = browser_workers_combo.currentData() or "1"
        os.environ["CAPCAP_BROWSER_AI_GEMINI_ACCOUNT"] = str(
            browser_gemini_account_combo.currentData() or "0"
        )
        os.environ["CAPCAP_BROWSER_AI_GEMINI_MODEL"] = str(browser_models.get("gemini", "") or "")
        os.environ["CAPCAP_BROWSER_AI_CHATGPT_MODEL"] = str(browser_models.get("chatgpt", "") or "")

    def _on_browser_settings_changed(*_args):
        _sync_browser_env()

    def _current_browser_model_value():
        default_label = t("Default on web (recommended)")
        raw_text = browser_model_combo.currentText()
        text = raw_text.strip()
        idx = browser_model_combo.currentIndex()
        if idx == 0 and (not text or text == default_label):
            return ""
        if idx > 0 and raw_text == browser_model_combo.itemText(idx):
            return str(browser_model_combo.itemData(idx) or "").strip()
        if not text or text == default_label:
            return ""
        return text

    def _populate_browser_model_combo(platform):
        platform_norm = "chatgpt" if str(platform).strip().lower() == "chatgpt" else "gemini"
        account_norm = "0"
        if platform_norm == "gemini":
            account_norm = _normalize_account_cache_index(browser_gemini_account_combo.currentData() or "0")
        model = str(browser_models.get(platform_norm, "") or "").strip()
        _scan_state["populating"] = True
        blocked_combo = browser_model_combo.blockSignals(True)
        line_edit = browser_model_combo.lineEdit()
        blocked_edit = line_edit.blockSignals(True) if line_edit is not None else False
        try:
            browser_model_combo.clear()
            browser_model_combo.addItem(t("Default on web (recommended)"), "")
            cached_ids = set()
            for entry in _load_cached_models(platform_norm, account_norm):
                model_id = str(entry.get("id", "") or "").strip()
                if not model_id or model_id in cached_ids:
                    continue
                cached_ids.add(model_id)
                label = str(entry.get("label", "") or model_id).strip() or model_id
                browser_model_combo.addItem(label, model_id)
            if model and model not in cached_ids:
                browser_model_combo.addItem(model, model)
            if model:
                idx = browser_model_combo.findData(model)
                if idx >= 0:
                    browser_model_combo.setCurrentIndex(idx)
                else:
                    browser_model_combo.setCurrentIndex(0)
                    browser_model_combo.setEditText(model)
            else:
                browser_model_combo.setCurrentIndex(0)
        finally:
            if line_edit is not None:
                line_edit.blockSignals(blocked_edit)
            browser_model_combo.blockSignals(blocked_combo)
            _scan_state["populating"] = False

    def _apply_browser_platform_visibility():
        plat = browser_platform_combo.currentData() or "gemini"
        browser_gemini_account_widget.setVisible(plat == "gemini")
        browser_chatgpt_account_hint.setVisible(plat == "chatgpt")

    def _set_scan_status(message, color="#fbbf24"):
        text = str(message or "")
        browser_model_status_label.setText(text)
        if text:
            browser_model_status_label.setStyleSheet(f"color: {color}; font-size: 11px;")
        else:
            browser_model_status_label.setStyleSheet("")
        browser_model_status_label.setVisible(bool(text))

    def _set_account_status(message, color="#fbbf24"):
        text = str(message or "")
        browser_account_status_label.setText(text)
        if text:
            browser_account_status_label.setStyleSheet(f"color: {color}; font-size: 11px;")
        else:
            browser_account_status_label.setStyleSheet("")
        browser_account_status_label.setVisible(bool(text))

    def _on_browser_platform_changed(*_args):
        nonlocal active_plat
        new_plat = browser_platform_combo.currentData() or "gemini"
        if new_plat == active_plat:
            _sync_browser_env()
            return
        browser_models[active_plat] = _current_browser_model_value()
        if active_plat == "gemini":
            gemini_account_models[active_gemini_account] = browser_models["gemini"]
        active_plat = new_plat
        if active_plat == "gemini":
            browser_models["gemini"] = gemini_account_models.get(active_gemini_account, "")
        _apply_browser_platform_visibility()
        _populate_browser_model_combo(active_plat)
        _set_scan_status("")
        _sync_browser_env()

    def _on_browser_model_changed(*_args):
        if _scan_state["populating"]:
            return
        plat = browser_platform_combo.currentData() or "gemini"
        value = _current_browser_model_value()
        browser_models[plat] = value
        if plat == "gemini":
            gemini_account_models[active_gemini_account] = value
        _sync_browser_env()

    def _on_gemini_account_changed(*_args):
        nonlocal active_gemini_account
        new_account = _normalize_account_cache_index(browser_gemini_account_combo.currentData() or "0")
        if new_account != active_gemini_account:
            if active_plat == "gemini":
                gemini_account_models[active_gemini_account] = _current_browser_model_value()
            active_gemini_account = new_account
            browser_models["gemini"] = gemini_account_models.get(active_gemini_account, "")
            if active_plat == "gemini":
                _populate_browser_model_combo("gemini")
                _set_scan_status("")
        _sync_browser_env()

    _scan_signals = _ScanSignals(dialog)

    def _on_scan_finished(platform, account_index, result):
        if _scan_state["closed"]:
            return
        _scan_state["scanning"] = False
        scan_models_btn.setEnabled(True)
        scan_models_btn.setText(t("Scan Models"))
        platform_norm = "chatgpt" if str(platform).strip().lower() == "chatgpt" else "gemini"
        account_norm = _normalize_account_cache_index(account_index)
        res = result if isinstance(result, dict) else {}
        raw_models = res.get("models") if isinstance(res.get("models"), list) else []
        cleaned_models = []
        for entry in raw_models:
            if not isinstance(entry, dict):
                continue
            model_id = str(entry.get("id", "") or "").strip()
            if not model_id:
                continue
            label = str(entry.get("label", "") or model_id).strip() or model_id
            cleaned_models.append({"id": model_id, "label": label})
        if res.get("ok") and cleaned_models:
            _save_cached_models(platform_norm, cleaned_models, account_norm)
            current_platform = browser_platform_combo.currentData() or "gemini"
            current_account = _normalize_account_cache_index(browser_gemini_account_combo.currentData() or "0")
            if current_platform == platform_norm and current_account == account_norm:
                _populate_browser_model_combo(platform_norm)
                browser_model_combo.hidePopup()
            preview = ", ".join(model["id"] for model in cleaned_models[:4])
            if len(cleaned_models) > 4:
                preview += ", ..."
            message = f"{t('Found {count} models', count=len(cleaned_models))}: {preview}"
            account_email = str(res.get("account_email", "") or "").strip()
            if account_email:
                message = f"{message} · {account_email}"
            _set_scan_status(message, "#34d399")
            return
        error_text = str(res.get("error", "") or "").strip()
        if error_text:
            _set_scan_status(t("Could not scan models: {error}", error=error_text), "#fbbf24")
        else:
            _set_scan_status(t("No models found. You can still type a model name manually."), "#fbbf24")

    _scan_signals.finished.connect(_on_scan_finished)

    def _on_accounts_scan_finished(result):
        if _scan_state["closed"]:
            return
        _scan_state["scanning_accounts"] = False
        scan_accounts_btn.setEnabled(True)
        scan_accounts_btn.setText(t("Scan Accounts"))
        res = result if isinstance(result, dict) else {}
        raw_accounts = res.get("accounts") if isinstance(res.get("accounts"), list) else []
        cleaned_accounts = []
        seen_accounts = set()
        for entry in raw_accounts:
            if not isinstance(entry, dict):
                continue
            raw_index = str(entry.get("index", entry.get("account_index", "")) or "").strip()
            if not raw_index:
                continue
            index = _normalize_account_cache_index(raw_index)
            if index in seen_accounts:
                continue
            seen_accounts.add(index)
            email = str(entry.get("email", entry.get("account_email", "")) or "").strip()
            cleaned_accounts.append({"index": index, "email": email})
        if res.get("ok") and cleaned_accounts:
            _save_cached_gemini_accounts(cleaned_accounts)
            current_selected = browser_gemini_account_combo.currentData() or "0"
            _populate_gemini_account_combo(current_selected)
            _sync_browser_env()
            preview_parts = []
            for account in cleaned_accounts[:4]:
                part = f"/u/{account['index']}"
                if account["email"]:
                    part += f" ({account['email']})"
                preview_parts.append(part)
            preview = ", ".join(preview_parts)
            if len(cleaned_accounts) > 4:
                preview += ", ..."
            message = f"{t('Found {count} Google accounts', count=len(cleaned_accounts))}: {preview}"
            _set_account_status(message, "#34d399")
            return
        error_text = str(res.get("error", "") or "").strip()
        if error_text:
            _set_account_status(t("Could not scan accounts: {error}", error=error_text), "#fbbf24")
        else:
            _set_account_status(t("No signed-in Google accounts detected."), "#fbbf24")

    _scan_signals.accounts_finished.connect(_on_accounts_scan_finished)

    def _scan_gemini_accounts():
        if _scan_state["scanning_accounts"] or _scan_state["closed"]:
            return
        _scan_state["scanning_accounts"] = True
        scan_accounts_btn.setEnabled(False)
        scan_accounts_btn.setText(t("Scanning..."))
        _set_account_status(t("Scanning signed-in Google accounts..."), "#fbbf24")

        def _worker():
            detect_accounts = _resolve_bridge_callable("request_detect_gemini_accounts")
            try:
                res = detect_accounts()
            except Exception as exc:
                res = {"ok": False, "accounts": [], "error": str(exc)}
            if not isinstance(res, dict):
                res = {"ok": False, "accounts": [], "error": "Invalid response from browser extension."}
            try:
                _scan_signals.accounts_finished.emit(res)
            except RuntimeError:
                pass

        threading.Thread(target=_worker, daemon=True).start()

    def _scan_web_models():
        if _scan_state["scanning"] or _scan_state["closed"]:
            return
        plat = browser_platform_combo.currentData() or "gemini"
        temp_chat = browser_temp_chat_cb.isChecked()
        acct = str(browser_gemini_account_combo.currentData() or "0")
        _scan_state["scanning"] = True
        scan_models_btn.setEnabled(False)
        scan_models_btn.setText(t("Scanning..."))
        _set_scan_status(t("Scanning models from browser..."), "#fbbf24")

        def _worker():
            detect_models = _resolve_bridge_callable("request_detect_web_models")
            try:
                res = detect_models(
                    platform=plat,
                    temporary_chat=temp_chat,
                    account_index=acct,
                )
            except Exception as exc:
                res = {"ok": False, "models": [], "error": str(exc)}
            if not isinstance(res, dict):
                res = {"ok": False, "models": [], "error": "Invalid response from browser extension."}
            try:
                _scan_signals.finished.emit(plat, acct, res)
            except RuntimeError:
                pass

        threading.Thread(target=_worker, daemon=True).start()

    scan_models_btn.clicked.connect(_scan_web_models)
    scan_accounts_btn.clicked.connect(_scan_gemini_accounts)
    dialog.finished.connect(lambda *_args: _scan_state.__setitem__("closed", True))

    _populate_gemini_account_combo(initial_gemini_account)
    _apply_browser_platform_visibility()
    _populate_browser_model_combo(active_plat)
    _sync_browser_env()

    browser_platform_combo.currentIndexChanged.connect(_on_browser_platform_changed)
    browser_temp_chat_cb.toggled.connect(_on_browser_settings_changed)
    browser_workers_combo.currentIndexChanged.connect(_on_browser_settings_changed)
    browser_gemini_account_combo.currentIndexChanged.connect(_on_gemini_account_changed)
    browser_model_combo.currentTextChanged.connect(_on_browser_model_changed)
    browser_model_combo.currentIndexChanged.connect(_on_browser_model_changed)
    if browser_model_combo.lineEdit() is not None:
        browser_model_combo.lineEdit().textChanged.connect(_on_browser_model_changed)

    def _install_extension():
        from app.utils.browser_extension_utils import get_browser_extension_dir
        try:
            ext_dir = get_browser_extension_dir()
        except FileNotFoundError as exc:
            QMessageBox.warning(dialog, t("Quick Install Extension"), str(exc))
            return
        QApplication.clipboard().setText(ext_dir)
        try:
            os.startfile(ext_dir)
        except Exception:
            pass
        QMessageBox.information(
            dialog,
            t("Quick Install Browser Extension (1-Time Setup)"),
            t(
                "1. Open Chrome or Edge and navigate to chrome://extensions (or edge://extensions).\n"
                "2. Turn ON Developer mode in the top right.\n"
                "3. Click 'Load unpacked' and paste (Ctrl+V) the folder path already copied to your clipboard (or drag and drop the opened 'browser_extension' folder into the browser)."
            ) + "\n\n" + extension_update_note,
        )

    def _open_web_tab():
        plat = browser_platform_combo.currentData() or "gemini"
        temp_chat = browser_temp_chat_cb.isChecked()
        acct = str(browser_gemini_account_combo.currentData() or "0")
        browser_models[plat] = _current_browser_model_value()
        _sync_browser_env()
        open_web_tab = _resolve_bridge_callable("request_open_web_tab")
        try:
            open_web_tab(
                platform=plat,
                temporary_chat=temp_chat,
                account_index=acct,
                model=browser_models[plat],
            )
        except TypeError:
            open_web_tab(platform=plat, temporary_chat=temp_chat)

    ext_btn_row = QHBoxLayout()
    install_ext_btn = QPushButton(t("Quick Install Extension"), browser_ai_widget)
    install_ext_btn.clicked.connect(_install_extension)
    open_web_btn = QPushButton(t("Open Web AI Tab"), browser_ai_widget)
    open_web_btn.clicked.connect(_open_web_tab)
    ext_btn_row.addWidget(install_ext_btn)
    ext_btn_row.addWidget(open_web_btn)
    browser_ai_layout.addLayout(ext_btn_row)

    extension_update_hint = QLabel(extension_update_note, browser_ai_widget)
    extension_update_hint.setWordWrap(True)
    extension_update_hint.setTextInteractionFlags(Qt.TextSelectableByMouse)
    browser_ai_layout.addWidget(extension_update_hint)

    ext_status_timer = QTimer(dialog)
    def _poll_ext_status():
        if provider_combo.currentData() == "browser_ai":
            refresh_extension_status()
    ext_status_timer.timeout.connect(_poll_ext_status)
    ext_status_timer.start(1500)
    dialog.finished.connect(ext_status_timer.stop)

    layout.addWidget(browser_ai_widget)

    supporter_ai_widget = QWidget(content)
    supporter_ai_layout = QVBoxLayout(supporter_ai_widget)
    supporter_ai_layout.setContentsMargins(0, 0, 0, 0)
    supporter_ai_layout.setSpacing(4)
    supporter_quota_label = QLabel(supporter_ai_widget)
    supporter_quota_label.setObjectName("supporterTranslationQuotaLabel")
    supporter_quota_label.setWordWrap(True)
    supporter_quota_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
    supporter_ai_layout.addWidget(supporter_quota_label)
    supporter_ai_widget.setVisible(False)
    layout.addWidget(supporter_ai_widget)
    supporter_quota_monitor = SupporterQuotaMonitor(supporter_quota_label, dialog)
    dialog.finished.connect(lambda *_args: supporter_quota_monitor.shutdown())

    local_ai_widget = QWidget(content)
    local_ai_layout = QVBoxLayout(local_ai_widget)
    local_ai_layout.setContentsMargins(0, 0, 0, 0)
    local_ai_layout.setSpacing(8)

    local_ai_model_row = QHBoxLayout()
    local_ai_model_row.addWidget(QLabel(t("Model Version:"), local_ai_widget))
    local_ai_model_combo = QComboBox(local_ai_widget)
    local_ai_model_combo.setObjectName("localAiModelCombo")
    local_ai_model_combo.addItem(t("Auto (Best installed)"), "auto")
    local_ai_model_combo.addItem(t("Balanced — Q6_K (1.50 GB, Recommended)"), "q6_k")
    local_ai_model_combo.addItem(t("High Quality — Q8_0 (1.93 GB)"), "q8_0")
    local_ai_model_combo.addItem(t("Light — Q4_K_M (1.22 GB)"), "q4_k_m")
    initial_local_ai_model = str(
        os.getenv("CAPCAP_LOCAL_AI_MODEL_VARIANT") or settings.value("local_ai_model", "auto") or "auto"
    ).strip().lower()
    idx_lm = local_ai_model_combo.findData(initial_local_ai_model)
    local_ai_model_combo.setCurrentIndex(idx_lm if idx_lm >= 0 else 0)
    local_ai_model_row.addWidget(local_ai_model_combo, 1)
    local_ai_layout.addLayout(local_ai_model_row)

    local_ai_device_row = QHBoxLayout()
    local_ai_device_row.addWidget(QLabel(t("Device:"), local_ai_widget))
    local_ai_device_combo = QComboBox(local_ai_widget)
    local_ai_device_combo.setObjectName("localAiDeviceCombo")
    local_ai_device_combo.addItem(t("Auto"), "auto")
    local_ai_device_combo.addItem(t("GPU (CUDA / Vulkan)"), "gpu")
    local_ai_device_combo.addItem(t("CPU"), "cpu")
    initial_local_ai_device = str(
        os.getenv("CAPCAP_LOCAL_AI_DEVICE") or settings.value("local_ai_device", "auto") or "auto"
    ).strip().lower()
    idx_ld = local_ai_device_combo.findData(initial_local_ai_device)
    local_ai_device_combo.setCurrentIndex(idx_ld if idx_ld >= 0 else 0)
    local_ai_device_row.addWidget(local_ai_device_combo, 1)
    local_ai_layout.addLayout(local_ai_device_row)

    local_ai_batch_row = QHBoxLayout()
    local_ai_batch_row.addWidget(QLabel(t("Lines per batch:"), local_ai_widget))
    local_ai_batch_spin = QSpinBox(local_ai_widget)
    local_ai_batch_spin.setObjectName("localAiBatchSpin")
    local_ai_batch_spin.setRange(5, 40)
    local_ai_batch_spin.setToolTip(
        t("15–25 lines per request is optimal for Index-Translate-2B accuracy and numbering stability.")
    )
    raw_batch = os.getenv("CAPCAP_LOCAL_AI_BATCH_SIZE") or settings.value("local_ai_batch_size", "20")
    try:
        initial_local_ai_batch = int(str(raw_batch).strip())
    except (TypeError, ValueError):
        initial_local_ai_batch = 20
    local_ai_batch_spin.setValue(max(5, min(40, initial_local_ai_batch)))
    local_ai_batch_row.addWidget(local_ai_batch_spin, 1)
    local_ai_layout.addLayout(local_ai_batch_row)

    local_ai_slots_row = QHBoxLayout()
    local_ai_slots_row.addWidget(QLabel(t("Parallel slots:"), local_ai_widget))
    local_ai_slots_combo = QComboBox(local_ai_widget)
    local_ai_slots_combo.setObjectName("localAiSlotsCombo")
    local_ai_slots_combo.addItem(t("Auto (Recommended)"), "auto")
    local_ai_slots_combo.addItem(t("1 (Low memory / CPU)"), "1")
    local_ai_slots_combo.addItem(t("2 (6 GB GPU)"), "2")
    local_ai_slots_combo.addItem(t("4 (8+ GB GPU)"), "4")
    initial_local_ai_slots = str(
        os.getenv("CAPCAP_LOCAL_AI_SLOTS") or settings.value("local_ai_slots", "auto") or "auto"
    ).strip().lower()
    idx_ls = local_ai_slots_combo.findData(initial_local_ai_slots)
    local_ai_slots_combo.setCurrentIndex(idx_ls if idx_ls >= 0 else 0)
    local_ai_slots_row.addWidget(local_ai_slots_combo, 1)
    local_ai_layout.addLayout(local_ai_slots_row)

    local_ai_status_row = QHBoxLayout()
    local_ai_status_label = QLabel(local_ai_widget)
    local_ai_status_label.setObjectName("localAiStatusLabel")
    local_ai_status_label.setWordWrap(True)
    local_ai_status_row.addWidget(local_ai_status_label, 1)
    local_ai_manage_btn = QPushButton(t("Download / Manage Local AI..."), local_ai_widget)
    local_ai_manage_btn.setObjectName("localAiManageBtn")
    local_ai_status_row.addWidget(local_ai_manage_btn)
    local_ai_layout.addLayout(local_ai_status_row)

    def _refresh_local_ai_status(*_args):
        variant = str(local_ai_model_combo.currentData() or "auto")
        device = str(local_ai_device_combo.currentData() or "auto")
        try:
            try:
                from runtime_paths import workspace_root as _ws_root
                ws = _ws_root()
            except Exception:
                ws = os.getcwd()
            try:
                from services.local_translate_resources import local_ai_status
            except ImportError:
                from app.services.local_translate_resources import local_ai_status
            st = local_ai_status(ws, variant=variant, device=device)
            if st.get("ready"):
                local_ai_status_label.setStyleSheet("color: #7bf5c1; font-size: 12px; font-weight: 500;")
                local_ai_status_label.setText(f"✓ {st.get('summary') or t('Local AI is ready.')}")
            else:
                local_ai_status_label.setStyleSheet("color: #ffd08a; font-size: 12px; font-weight: 500;")
                local_ai_status_label.setText(f"⚠ {st.get('summary') or t('Local AI model or runtime is missing.')}")
        except Exception as exc:
            local_ai_status_label.setStyleSheet("color: #ffd08a; font-size: 12px; font-weight: 500;")
            local_ai_status_label.setText(t("Could not check Local AI status: {error}", error=exc))

    def _open_local_ai_resources():
        try:
            from views.resource_manager import open_resource_manager
        except ImportError:
            from ui.views.resource_manager import open_resource_manager
        open_resource_manager(parent=dialog, initial_tab="local_ai", on_finished=_refresh_local_ai_status)

    local_ai_model_combo.currentIndexChanged.connect(_refresh_local_ai_status)
    local_ai_device_combo.currentIndexChanged.connect(_refresh_local_ai_status)
    local_ai_manage_btn.clicked.connect(_open_local_ai_resources)
    local_ai_widget.setVisible(False)
    layout.addWidget(local_ai_widget)

    analysis_row = QHBoxLayout()
    analysis_label = QLabel(t("AI for analysis & advanced tasks:"), content)
    analysis_tooltip = t(
        "Used for Context & Characters, Video Summary, Trailer, and Subtitle QA. "
        "Leave on 'Same as translator' unless your translator is Local AI, CapCap AI, Google, or Bing."
    )
    analysis_label.setToolTip(analysis_tooltip)
    analysis_provider_combo = QComboBox(content)
    analysis_provider_combo.setObjectName("analysisProviderCombo")
    analysis_provider_combo.setToolTip(analysis_tooltip)
    analysis_provider_combo.addItem(t("Same as translator (Default)"), "same")
    analysis_provider_combo.addItem(t("Direct Browser AI (Gemini / ChatGPT Web)"), "browser_ai")
    for provider_id in _API_PROVIDER_ORDER:
        analysis_provider_combo.addItem(t(_API_PROVIDER_META[provider_id]["label"]), provider_id)
    analysis_provider_combo.addItem("Ollama (Local)", "ollama")

    raw_analysis_provider = _normalize_ui_provider_id(
        os.getenv("CAPCAP_ANALYSIS_PROVIDER") or settings.value("analysis_provider", "same") or "same"
    )
    analysis_valid_values = {"same", *_VALID_UI_PROVIDERS}
    if raw_analysis_provider not in analysis_valid_values:
        raw_analysis_provider = "same"
    idx_analysis = analysis_provider_combo.findData(raw_analysis_provider)
    analysis_provider_combo.setCurrentIndex(idx_analysis if idx_analysis >= 0 else 0)
    analysis_row.addWidget(analysis_label)
    analysis_row.addWidget(analysis_provider_combo, 1)
    layout.addLayout(analysis_row)

    analysis_status_label = QLabel(content)
    analysis_status_label.setObjectName("helperLabel")
    analysis_status_label.setWordWrap(True)
    analysis_status_label.setVisible(False)
    layout.addWidget(analysis_status_label)

    _analysis_provider_labels = {
        "browser_ai": t("Direct Browser AI (Gemini / ChatGPT Web)"),
        "ollama": "Ollama (Local)",
        **{
            provider_id: t(_API_PROVIDER_META[provider_id]["label"])
            for provider_id in _API_PROVIDER_ORDER
        },
    }

    def _provider_has_credentials(provider):
        meta = _API_PROVIDER_META.get(provider)
        if meta is None:
            return True
        env_prefix = meta["env_prefix"]
        settings_prefix = env_prefix.lower()
        api_key = str(
            os.getenv(f"{env_prefix}_API_KEY", "")
            or settings.value(f"{settings_prefix}_api_key", "")
            or ""
        ).strip()
        if provider == "google_ai_studio" and not api_key:
            if str(os.getenv("OPENAI_PROVIDER") or "").strip().lower() == "gemini":
                api_key = str(os.getenv("OPENAI_API_KEY", "") or settings.value("openai_api_key", "") or "").strip()
        active_provider = _normalize_ui_provider_id(provider_combo.currentData())
        if active_provider == provider and key_edit.text().strip():
            api_key = key_edit.text().strip()
        if not api_key:
            return False
        if provider == "custom_openai":
            base_url = str(
                os.getenv("CUSTOM_OPENAI_BASE_URL", "")
                or settings.value("custom_openai_base_url", "")
                or ""
            ).strip()
            if active_provider == provider and base_url_edit.text().strip():
                base_url = base_url_edit.text().strip()
            if not base_url:
                return False
        return True

    def _update_analysis_status(*_args):
        selected = _normalize_ui_provider_id(analysis_provider_combo.currentData() or "same")
        translator = _normalize_ui_provider_id(provider_combo.currentData())
        effective = translator if selected == "same" else selected
        if effective in {"local_ai", "supporter_ai", "google", "bing"}:
            message = t(
                "Selected translator only translates subtitles. "
                "Pick an Analysis AI provider above to use Context, Summary, and QA."
            )
            color = "#fbbf24"
        elif (
            selected != "same"
            and selected in _API_PROVIDER_META
            and not _provider_has_credentials(selected)
        ):
            provider_label = _analysis_provider_labels.get(selected, selected)
            message = t(
                "API key for {provider} is not set yet. "
                "Select it in Translator Provider once to enter its key, then switch back.",
                provider=provider_label,
            )
            color = "#fbbf24"
        elif selected != "same":
            provider_label = _analysis_provider_labels.get(selected, selected)
            message = t(
                "Context, Summary, and QA will use {provider}.",
                provider=provider_label,
            )
            color = "#6ee7d6"
        else:
            message = ""
            color = ""
        analysis_status_label.setText(message)
        if message:
            analysis_status_label.setStyleSheet(f"color: {color}; font-size: 11px;")
            analysis_status_label.setVisible(True)
        else:
            analysis_status_label.setStyleSheet("")
            analysis_status_label.setVisible(False)

    analysis_provider_combo.currentIndexChanged.connect(_update_analysis_status)
    key_edit.textChanged.connect(_update_analysis_status)
    base_url_edit.textChanged.connect(_update_analysis_status)

    # Translation Prompt Preset Selector
    preset_layout = QVBoxLayout()
    preset_layout.setSpacing(4)
    preset_label = QLabel(t("Default Prompt Preset:"), content)
    translation_preset_combo = QComboBox(content)

    try:
        from translation import load_translation_presets
        available_presets = load_translation_presets()
    except Exception:
        available_presets = []

    for p in available_presets:
        p_id = p.get("id", "")
        p_name = p.get("name", p_id)
        translation_preset_combo.addItem(p_name, p_id)

    initial_preset_id = str(
        settings.value("translation_preset_id", os.getenv("CAPCAP_TRANSLATION_PRESET_ID", "general_default"))
        or os.getenv("CAPCAP_TRANSLATION_PRESET_ID", "general_default")
    ).strip()
    idx_preset = translation_preset_combo.findData(initial_preset_id)
    if idx_preset >= 0:
        translation_preset_combo.setCurrentIndex(idx_preset)
    elif translation_preset_combo.count() > 0:
        translation_preset_combo.setCurrentIndex(0)

    preset_desc_label = QLabel("", content)
    preset_desc_label.setObjectName("helperLabel")
    preset_desc_label.setWordWrap(True)

    def _update_preset_desc():
        curr_id = translation_preset_combo.currentData()
        for p in available_presets:
            if p.get("id") == curr_id:
                preset_desc_label.setText(t(p.get("description", "")))
                break
        else:
            preset_desc_label.setText("")

    translation_preset_combo.currentIndexChanged.connect(_update_preset_desc)
    _update_preset_desc()

    preset_layout.addWidget(preset_label)
    preset_layout.addWidget(translation_preset_combo)
    preset_layout.addWidget(preset_desc_label)
    layout.addLayout(preset_layout)

    fallback_widget = QWidget(content)
    fallback_widget.setObjectName("translationFallbackWidget")
    fallback_layout = QHBoxLayout(fallback_widget)
    fallback_layout.setContentsMargins(0, 0, 0, 0)
    fallback_label = QLabel(t("On AI translation error (Fallback):"), fallback_widget)
    fallback_combo = QComboBox(fallback_widget)
    fallback_combo.setObjectName("translationFallbackCombo")
    fallback_combo.addItem(t("Google Translate"), "google")
    fallback_combo.addItem(t("Bing Translator"), "bing")
    fallback_combo.addItem(t("Keep original text"), "keep_original")
    fallback_combo.addItem(t("Stop and show error"), "stop")
    raw_fallback = str(
        os.getenv("CAPCAP_TRANSLATION_FALLBACK") or settings.value("translation_fallback", "") or ""
    ).strip().lower()
    if raw_fallback in ("google", "bing", "keep_original", "stop"):
        initial_fallback = raw_fallback
    else:
        initial_fallback = "stop" if current_provider == "local_ai" else "google"
    idx_fb = fallback_combo.findData(initial_fallback)
    fallback_combo.setCurrentIndex(idx_fb if idx_fb >= 0 else 0)
    fallback_layout.addWidget(fallback_label)
    fallback_layout.addWidget(fallback_combo, 1)
    layout.addWidget(fallback_widget)

    provider_hint = QLabel("Get an API key at https://aistudio.google.com/apikey", content)
    provider_hint.setObjectName("helperLabel")
    provider_hint.setWordWrap(True)
    layout.addWidget(provider_hint)

    test_btn = QPushButton(t("Test Connection"), content)
    test_status = QLabel("", content)
    test_status.setObjectName("helperLabel")
    test_row = QHBoxLayout()
    test_row.addWidget(test_btn)
    test_row.addWidget(test_status, 1)
    layout.addLayout(test_row)

    def test_ai_connection():
        url = base_url_edit.text().strip()
        provider = provider_combo.currentData()
        key = key_edit.text().strip() or ("ollama" if provider == "ollama" else "")
        model = model_edit.text().strip()
        if not url:
            test_status.setText(t("Enter a server URL first."))
            return
        if not key:
            test_status.setText(t("Enter an API key first."))
            return
        if not model:
            test_status.setText(t("Enter a model name first."))
            return
        test_status.setText(t("Testing..."))
        test_status.repaint()
        try:
            from openai import OpenAI
            client = OpenAI(api_key=key, base_url=url, timeout=15.0)
            client.chat.completions.create(
                model=model,
                messages=[{"role": "user", "content": "Reply with OK."}],
                max_tokens=8,
            )
            test_status.setText(t("Connected: {model}", model=model))
        except Exception as e:
            if provider == "ollama":
                log(f"[Ollama] Connection test failed: {e}")
                test_status.setText(t("Unable to connect to Ollama. Please check your connection and settings."))
            else:
                test_status.setText(t("Failed: {error}", error=e))

    test_btn.clicked.connect(test_ai_connection)

    def update_provider_fields():
        p = provider_combo.currentData()
        model_edit.setPlaceholderText("")
        base_url_edit.setPlaceholderText("")
        is_browser_ai = p == "browser_ai"
        is_supporter_ai = p == "supporter_ai"
        is_local_ai = p == "local_ai"
        is_ai = p not in ("google", "bing")
        is_api_provider = p in _API_PROVIDER_META
        key_section_widget.setVisible(is_api_provider)
        base_url_label.setVisible(is_ai and not is_browser_ai and not is_supporter_ai and not is_local_ai)
        base_url_edit.setVisible(is_ai and not is_browser_ai and not is_supporter_ai and not is_local_ai)
        preset_label.setVisible(is_ai)
        translation_preset_combo.setVisible(is_ai)
        preset_desc_label.setVisible(is_ai)
        fallback_widget.setVisible(is_ai and not is_supporter_ai)
        test_btn.setVisible(is_ai and not is_browser_ai and not is_supporter_ai and not is_local_ai)
        test_status.setVisible(is_ai and not is_browser_ai and not is_supporter_ai and not is_local_ai)
        model_label.setVisible(is_ai and not is_browser_ai and not is_supporter_ai and not is_local_ai)
        model_edit.setVisible(is_ai and not is_browser_ai and not is_supporter_ai and not is_local_ai)
        browser_ai_widget.setVisible(is_browser_ai)
        supporter_ai_widget.setVisible(is_supporter_ai)
        local_ai_widget.setVisible(is_local_ai)
        if not is_supporter_ai:
            supporter_quota_monitor.show_idle()
        if p == "google":
            provider_hint.setText(t("Free Google web translate, no API key needed. Lower quality than AI translation."))
            key_edit.clear()
            model_edit.clear()
            base_url_edit.clear()
        elif p == "bing":
            provider_hint.setText(t("Free Bing web translate, no API key needed. Lower quality than AI translation."))
            key_edit.clear()
            model_edit.clear()
            base_url_edit.clear()
        elif is_browser_ai:
            provider_hint.setText(t("Translates directly using your logged-in Google Gemini or ChatGPT browser tab via the CapCap Extension. Free, no API key needed."))
            refresh_extension_status()
        elif is_supporter_ai:
            provider_hint.setText(t("CapCap AI (Supporter) translates subtitles only using your active Supporter key. No API key needed."))
            key_edit.clear()
            model_edit.clear()
            base_url_edit.clear()
            supporter_quota_monitor.refresh()
        elif is_local_ai:
            provider_hint.setText(t("Offline AI subtitle translation via Index-Translate-2B and llama.cpp. Supports 150 languages with zero API cost. Flash Attention and prompt caching are enabled automatically."))
            key_edit.clear()
            model_edit.clear()
            base_url_edit.clear()
            _refresh_local_ai_status()
        elif is_api_provider:
            meta = _API_PROVIDER_META[p]
            model_label.setText(t("AI Model:"))
            key, model, base_url = _provider_values(p)
            key_edit.setText(key)
            model_edit.setText(model)
            model_edit.setPlaceholderText(meta["model_placeholder"])
            if p == "custom_openai":
                base_url_edit.setText(base_url)
                base_url_edit.setPlaceholderText("https://your-api-endpoint/v1")
            else:
                base_url_edit.setText(base_url or meta["default_base_url"])
                base_url_edit.setPlaceholderText(meta["default_base_url"])
            provider_hint.setText(t(meta["hint"]))
        elif p == "ollama":
            model_label.setText(t("AI Model:"))
            key, model, base_url = _provider_values(p)
            base_url_edit.setText(base_url or "http://localhost:11434/v1")
            base_url_edit.setPlaceholderText("http://localhost:11434/v1")
            key_edit.clear()
            model_edit.setText(model or "gemma4:31b-cloud")
            model_edit.setPlaceholderText("e.g. gemma4:31b-cloud")
            provider_hint.setText(t("Requires a running Ollama server. Speed depends on your hardware; tasks will fail/fallback if timeout expires."))
        model_edit.setReadOnly(False)
        _update_analysis_status()

    provider_combo.currentIndexChanged.connect(update_provider_fields)
    update_provider_fields()
    _update_analysis_status()

    layout.addStretch(1)
    return TranslationSettingsFields(
        provider=provider_combo,
        api_key=key_edit,
        model=model_edit,
        base_url=base_url_edit,
        preset=translation_preset_combo,
        browser_platform=browser_platform_combo,
        browser_temp_chat=browser_temp_chat_cb,
        browser_workers=browser_workers_combo,
        browser_gemini_account=browser_gemini_account_combo,
        browser_model=browser_model_combo,
        browser_models=browser_models,
        supporter_quota=supporter_quota_label,
        local_ai_model=local_ai_model_combo,
        local_ai_device=local_ai_device_combo,
        local_ai_batch_size=local_ai_batch_spin,
        local_ai_slots=local_ai_slots_combo,
        local_ai_status=local_ai_status_label,
        fallback_mode=fallback_combo,
        analysis_provider=analysis_provider_combo,
    )
