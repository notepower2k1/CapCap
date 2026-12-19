import json
import os
from pathlib import Path
import sys
import threading
import time
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
for directory in (ROOT, ROOT / "app", ROOT / "ui"):
    if str(directory) not in sys.path:
        sys.path.insert(0, str(directory))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from app.services.processing_queue import ENV_KEYS
from app.translation.batch_cache import translation_settings
from app.translation.providers.browser_bridge_provider import (
    BrowserBridgePolisherProvider,
    BrowserBridgeServer,
    build_browser_ai_url,
    normalize_gemini_account_index,
    request_detect_gemini_accounts,
    request_detect_web_models,
    request_open_web_tab,
)

MODULE = "app.translation.providers.browser_bridge_provider"


class TestNormalizeGeminiAccountIndex(unittest.TestCase):
    def test_edge_cases(self):
        cases = [
            (None, "0"),
            ("", "0"),
            ("   ", "0"),
            ("-1", "0"),
            ("abc", "0"),
            ("0", "0"),
            ("2", "2"),
            ("99", "9"),
            (3, "3"),
            (0, "0"),
        ]
        for value, expected in cases:
            with self.subTest(value=value):
                self.assertEqual(normalize_gemini_account_index(value), expected)


class TestBuildBrowserAiUrl(unittest.TestCase):
    def test_gemini_urls(self):
        self.assertEqual(build_browser_ai_url("gemini"), "https://gemini.google.com/app")
        self.assertEqual(
            build_browser_ai_url("gemini", account_index="0"),
            "https://gemini.google.com/app",
        )
        self.assertEqual(
            build_browser_ai_url("gemini", account_index="1"),
            "https://gemini.google.com/u/1/app",
        )
        self.assertEqual(
            build_browser_ai_url("gemini", account_index=3),
            "https://gemini.google.com/u/3/app",
        )
        self.assertEqual(
            build_browser_ai_url("gemini", account_index="99"),
            "https://gemini.google.com/u/9/app",
        )
        # Gemini ignores model in the URL.
        self.assertEqual(
            build_browser_ai_url("gemini", account_index="2", model="2.5-pro"),
            "https://gemini.google.com/u/2/app",
        )

    def test_chatgpt_urls(self):
        self.assertEqual(
            build_browser_ai_url("chatgpt", temporary_chat=True, model=""),
            "https://chatgpt.com/?temporary-chat=true",
        )
        self.assertEqual(
            build_browser_ai_url("chatgpt", temporary_chat=False, model=""),
            "https://chatgpt.com/",
        )
        self.assertEqual(
            build_browser_ai_url("chatgpt", temporary_chat=True, model="gpt-4o"),
            "https://chatgpt.com/?temporary-chat=true&model=gpt-4o",
        )
        self.assertEqual(
            build_browser_ai_url("gpt", temporary_chat=False, model="o3-mini"),
            "https://chatgpt.com/?model=o3-mini",
        )
        self.assertEqual(
            build_browser_ai_url("chatgpt", temporary_chat=True, model="my model/v1"),
            "https://chatgpt.com/?temporary-chat=true&model=my%20model%2Fv1",
        )


class TestRequestOpenWebTab(unittest.TestCase):
    def setUp(self):
        self.server = BrowserBridgeServer(port=0)
        self.server.start()
        self.addCleanup(self.server.stop)
        self.bridge_patch = patch(f"{MODULE}._global_bridge_server", self.server)
        self.bridge_patch.start()
        self.addCleanup(self.bridge_patch.stop)

    def test_extension_payload_uses_env_defaults_and_exact_url(self):
        self.server.update_heartbeat(["gemini"])
        with patch.dict(os.environ, {
            "CAPCAP_BROWSER_AI_GEMINI_ACCOUNT": "2",
            "CAPCAP_BROWSER_AI_GEMINI_MODEL": "2.5-flash",
        }):
            res = request_open_web_tab("gemini", temporary_chat=True)
        self.assertTrue(res.get("ok"))
        self.assertEqual(res.get("via"), "extension")
        self.assertEqual(res.get("url"), "https://gemini.google.com/u/2/app")
        task = self.server.pop_pending_task()
        self.assertIsNotNone(task)
        self.assertEqual(task.get("type"), "open_tab")
        self.assertEqual(task.get("platform"), "gemini")
        self.assertEqual(task.get("account_index"), "2")
        self.assertEqual(task.get("model"), "2.5-flash")
        self.assertEqual(task.get("url"), "https://gemini.google.com/u/2/app")

    def test_explicit_arguments_override_env(self):
        self.server.update_heartbeat(["gemini"])
        with patch.dict(os.environ, {
            "CAPCAP_BROWSER_AI_GEMINI_ACCOUNT": "2",
            "CAPCAP_BROWSER_AI_GEMINI_MODEL": "2.5-flash",
        }):
            res = request_open_web_tab("chatgpt", temporary_chat=False, model="gpt-4o")
        self.assertEqual(res.get("via"), "extension")
        self.assertEqual(res.get("url"), "https://chatgpt.com/?model=gpt-4o")
        task = self.server.pop_pending_task()
        self.assertEqual(task.get("platform"), "chatgpt")
        self.assertEqual(task.get("account_index"), "0")
        self.assertEqual(task.get("model"), "gpt-4o")
        self.assertEqual(task.get("url"), "https://chatgpt.com/?model=gpt-4o")

    def test_chatgpt_env_model_default(self):
        self.server.update_heartbeat(["chatgpt"])
        with patch.dict(os.environ, {"CAPCAP_BROWSER_AI_CHATGPT_MODEL": "o3-mini"}):
            res = request_open_web_tab("chatgpt", temporary_chat=True)
        self.assertEqual(res.get("url"), "https://chatgpt.com/?temporary-chat=true&model=o3-mini")
        task = self.server.pop_pending_task()
        self.assertEqual(task.get("model"), "o3-mini")
        self.assertEqual(task.get("account_index"), "0")

    def test_webbrowser_fallback_uses_exact_url(self):
        with self.server._lock:
            self.server._last_heartbeat_time = None
        with patch("webbrowser.open") as mock_open:
            res = request_open_web_tab(
                "gemini",
                temporary_chat=True,
                account_index=3,
                model="",
            )
        self.assertTrue(res.get("ok"))
        self.assertEqual(res.get("via"), "webbrowser")
        self.assertEqual(res.get("url"), "https://gemini.google.com/u/3/app")
        mock_open.assert_called_once_with("https://gemini.google.com/u/3/app")
        self.assertEqual(len(self.server._pending_tasks), 0)


class TestRequestDetectWebModels(unittest.TestCase):
    def setUp(self):
        self.server = BrowserBridgeServer(port=0)
        self.server.start()
        self.addCleanup(self.server.stop)
        self.bridge_patch = patch(f"{MODULE}._global_bridge_server", self.server)
        self.bridge_patch.start()
        self.addCleanup(self.bridge_patch.stop)

    def test_disconnected_returns_error(self):
        with self.server._lock:
            self.server._last_heartbeat_time = None
        res = request_detect_web_models("gemini", timeout=0.2)
        self.assertFalse(res.get("ok"))
        self.assertEqual(res.get("models"), [])
        self.assertEqual(res.get("error"), "Browser AI Extension is not connected.")

    def test_connected_parses_deduplicates_and_preserves_metadata(self):
        self.server.update_heartbeat(["gemini"])
        captured = []

        def mock_extension():
            deadline = time.monotonic() + 5.0
            while time.monotonic() < deadline:
                task = self.server.pop_pending_task()
                if task:
                    captured.append(task)
                    payload = {
                        "models": [
                            {"id": "2.5-pro", "label": "2.5 Pro"},
                            {"id": " 2.5-pro ", "label": "Duplicate"},
                            {"id": "2.5-flash", "label": ""},
                            {"id": "", "label": "ignored"},
                        ],
                        "active_model": "2.5-pro",
                        "account_email": "user@example.com",
                    }
                    self.server.record_task_result(task["id"], True, text=json.dumps(payload))
                    return
                time.sleep(0.01)

        worker = threading.Thread(target=mock_extension, daemon=True)
        worker.start()
        res = request_detect_web_models(
            "gemini",
            temporary_chat=True,
            account_index=2,
            timeout=5.0,
        )
        worker.join(timeout=2.0)

        self.assertTrue(res.get("ok"))
        self.assertEqual(res.get("models"), [
            {"id": "2.5-pro", "label": "2.5 Pro"},
            {"id": "2.5-flash", "label": "2.5-flash"},
        ])
        self.assertEqual(res.get("active_model"), "2.5-pro")
        self.assertEqual(res.get("account_email"), "user@example.com")
        self.assertEqual(len(captured), 1)
        task = captured[0]
        self.assertEqual(task.get("type"), "list_models")
        self.assertEqual(task.get("platform"), "gemini")
        self.assertEqual(task.get("temporary_chat"), True)
        self.assertEqual(task.get("account_index"), "2")
        self.assertEqual(task.get("url"), "https://gemini.google.com/u/2/app")

    def test_connected_tolerates_raw_list_response(self):
        self.server.update_heartbeat(["chatgpt"])

        def mock_extension():
            deadline = time.monotonic() + 5.0
            while time.monotonic() < deadline:
                task = self.server.pop_pending_task()
                if task:
                    self.server.record_task_result(
                        task["id"],
                        True,
                        text=json.dumps([
                            {"id": "gpt-4o", "label": "GPT-4o"},
                            "o3-mini",
                        ]),
                    )
                    return
                time.sleep(0.01)

        worker = threading.Thread(target=mock_extension, daemon=True)
        worker.start()
        res = request_detect_web_models("chatgpt", temporary_chat=False, timeout=5.0)
        worker.join(timeout=2.0)

        self.assertTrue(res.get("ok"))
        self.assertEqual(res.get("models"), [
            {"id": "gpt-4o", "label": "GPT-4o"},
            {"id": "o3-mini", "label": "o3-mini"},
        ])
        self.assertEqual(res.get("active_model"), "")
        self.assertEqual(res.get("account_email"), "")

    def test_timeout_cancels_task_and_returns_error(self):
        self.server.update_heartbeat(["gemini"])
        res = request_detect_web_models("gemini", timeout=0.05)
        self.assertFalse(res.get("ok"))
        self.assertEqual(res.get("models"), [])
        self.assertEqual(res.get("error"), "Timed out waiting for browser models.")
        self.assertEqual(len(self.server._pending_tasks), 0)

    def test_extension_error_result_is_reported(self):
        self.server.update_heartbeat(["gemini"])

        def mock_extension():
            deadline = time.monotonic() + 5.0
            while time.monotonic() < deadline:
                task = self.server.pop_pending_task()
                if task:
                    self.server.record_task_result(task["id"], False, error="No models found")
                    return
                time.sleep(0.01)

        worker = threading.Thread(target=mock_extension, daemon=True)
        worker.start()
        res = request_detect_web_models("gemini", timeout=5.0)
        worker.join(timeout=2.0)

        self.assertFalse(res.get("ok"))
        self.assertEqual(res.get("models"), [])
        self.assertEqual(res.get("error"), "No models found")


class TestRequestDetectGeminiAccounts(unittest.TestCase):
    def setUp(self):
        self.server = BrowserBridgeServer(port=0)
        self.server.start()
        self.addCleanup(self.server.stop)
        self.bridge_patch = patch(f"{MODULE}._global_bridge_server", self.server)
        self.bridge_patch.start()
        self.addCleanup(self.bridge_patch.stop)

    def test_disconnected_returns_error(self):
        with self.server._lock:
            self.server._last_heartbeat_time = None
        res = request_detect_gemini_accounts(timeout=0.2)
        self.assertFalse(res.get("ok"))
        self.assertEqual(res.get("accounts"), [])
        self.assertEqual(res.get("error"), "Browser AI Extension is not connected.")

    def test_connected_parses_sanitizes_deduplicates_and_sorts(self):
        self.server.update_heartbeat(["gemini"])
        captured = []

        def mock_extension():
            deadline = time.monotonic() + 5.0
            while time.monotonic() < deadline:
                task = self.server.pop_pending_task()
                if task:
                    captured.append(task)
                    payload = {
                        "accounts": [
                            {"index": "2", "email": " third@example.com "},
                            {"index": "0", "email": " first@example.com "},
                            {"index": "1", "email": " second@example.com "},
                            {"index": "1", "email": "duplicate@example.com"},
                        ]
                    }
                    self.server.record_task_result(task["id"], True, text=json.dumps(payload))
                    return
                time.sleep(0.01)

        worker = threading.Thread(target=mock_extension, daemon=True)
        worker.start()
        res = request_detect_gemini_accounts(max_accounts=3, timeout=5.0)
        worker.join(timeout=2.0)

        self.assertTrue(res.get("ok"))
        self.assertEqual(res.get("accounts"), [
            {"index": "0", "email": "first@example.com"},
            {"index": "1", "email": "second@example.com"},
            {"index": "2", "email": "third@example.com"},
        ])
        self.assertEqual(len(captured), 1)
        task = captured[0]
        self.assertEqual(task.get("type"), "list_accounts")
        self.assertEqual(task.get("platform"), "gemini")
        self.assertEqual(task.get("max_accounts"), 3)

    def test_timeout_cancels_task_and_returns_error(self):
        self.server.update_heartbeat(["gemini"])
        res = request_detect_gemini_accounts(timeout=0.05)
        self.assertFalse(res.get("ok"))
        self.assertEqual(res.get("accounts"), [])
        self.assertEqual(res.get("error"), "Timed out waiting for Google accounts.")
        self.assertEqual(len(self.server._pending_tasks), 0)


class TestProviderAccountAndModel(unittest.TestCase):
    def setUp(self):
        self.server = BrowserBridgeServer(port=0)
        self.server.start()
        self.addCleanup(self.server.stop)

    def test_defaults_keep_model_name_unchanged_when_model_empty(self):
        with patch.dict(os.environ, {}, clear=True):
            provider = BrowserBridgePolisherProvider(bridge_server=self.server)
        self.assertEqual(provider.account_index, "0")
        self.assertEqual(provider.browser_model, "")
        self.assertEqual(provider.model_name, "Gemini Web (Temp Chat)")

    def test_gemini_env_defaults_are_applied(self):
        with patch.dict(os.environ, {
            "CAPCAP_BROWSER_AI_GEMINI_ACCOUNT": "3",
            "CAPCAP_BROWSER_AI_GEMINI_MODEL": "2.5-pro",
        }):
            provider = BrowserBridgePolisherProvider(
                platform="gemini",
                temporary_chat=True,
                bridge_server=self.server,
            )
        self.assertEqual(provider.account_index, "3")
        self.assertEqual(provider.browser_model, "2.5-pro")
        self.assertEqual(provider.model_name, "Gemini Web [2.5-pro] (Temp Chat)")

    def test_chatgpt_env_defaults_are_applied(self):
        with patch.dict(os.environ, {
            "CAPCAP_BROWSER_AI_GEMINI_ACCOUNT": "4",
            "CAPCAP_BROWSER_AI_CHATGPT_MODEL": "gpt-4o",
        }):
            provider = BrowserBridgePolisherProvider(
                platform="chatgpt",
                temporary_chat=False,
                bridge_server=self.server,
            )
        self.assertEqual(provider.account_index, "0")
        self.assertEqual(provider.browser_model, "gpt-4o")
        self.assertEqual(provider.model_name, "ChatGPT Web [gpt-4o] (Standard)")

    def test_explicit_kwargs_override_env_and_trim_model(self):
        with patch.dict(os.environ, {
            "CAPCAP_BROWSER_AI_GEMINI_ACCOUNT": "3",
            "CAPCAP_BROWSER_AI_GEMINI_MODEL": "2.5-pro",
        }):
            provider = BrowserBridgePolisherProvider(
                platform="gemini",
                temporary_chat=False,
                account_index=5,
                model="  2.5-flash  ",
                bridge_server=self.server,
            )
        self.assertEqual(provider.account_index, "5")
        self.assertEqual(provider.browser_model, "2.5-flash")
        self.assertEqual(provider.model_name, "Gemini Web [2.5-flash] (Standard)")

    def test_translate_payload_includes_account_and_model(self):
        provider = BrowserBridgePolisherProvider(
            platform="gemini",
            temporary_chat=True,
            account_index=2,
            model="2.5-pro",
            bridge_server=self.server,
        )
        self.server.update_heartbeat(["gemini"])
        tasks = []

        def mock_extension():
            deadline = time.monotonic() + 5.0
            while time.monotonic() < deadline:
                task = self.server.pop_pending_task()
                if task and task.get("type") == "translate":
                    tasks.append(task)
                    self.server.record_task_result(task["id"], True, text="Xin chao")
                    return
                time.sleep(0.01)

        worker = threading.Thread(target=mock_extension, daemon=True)
        worker.start()
        result = provider._execute_prompt_on_browser(
            system_msg="Translate",
            user_msg="Hello",
            timeout=5.0,
        )
        worker.join(timeout=2.0)

        self.assertEqual(result, "Xin chao")
        self.assertEqual(len(tasks), 1)
        self.assertEqual(tasks[0].get("account_index"), "2")
        self.assertEqual(tasks[0].get("model"), "2.5-pro")

    def test_cleanup_session_payload_includes_account_and_model(self):
        provider = BrowserBridgePolisherProvider(
            platform="gemini",
            temporary_chat=True,
            account_index=3,
            model="2.5-flash",
            bridge_server=self.server,
        )
        provider.finish_session()
        cleanup = self.server.pop_pending_task()
        self.assertIsNotNone(cleanup)
        self.assertEqual(cleanup.get("type"), "cleanup_session")
        self.assertEqual(cleanup.get("account_index"), "3")
        self.assertEqual(cleanup.get("model"), "2.5-flash")

    def test_idle_sync_state_exposes_account_and_model_from_env(self):
        with patch.dict(os.environ, {
            "CAPCAP_BROWSER_AI_PLATFORM": "gemini",
            "CAPCAP_BROWSER_AI_GEMINI_ACCOUNT": "4",
            "CAPCAP_BROWSER_AI_GEMINI_MODEL": "2.5-pro",
        }):
            sync = self.server.get_sync_state()
        self.assertEqual(sync.get("gemini_account_index"), "4")
        self.assertEqual(sync.get("browser_model"), "2.5-pro")

        with patch.dict(os.environ, {
            "CAPCAP_BROWSER_AI_PLATFORM": "chatgpt",
            "CAPCAP_BROWSER_AI_CHATGPT_MODEL": "gpt-4o",
        }):
            sync = self.server.get_sync_state()
        self.assertEqual(sync.get("browser_model"), "gpt-4o")


class TestTranslationSettingsEnvKeys(unittest.TestCase):
    NEW_KEYS = (
        "CAPCAP_BROWSER_AI_GEMINI_ACCOUNT",
        "CAPCAP_BROWSER_AI_GEMINI_MODEL",
        "CAPCAP_BROWSER_AI_CHATGPT_MODEL",
    )

    def test_processing_queue_env_keys_include_new_keys(self):
        for key in self.NEW_KEYS:
            self.assertIn(key, ENV_KEYS)

    def test_translation_settings_includes_new_keys(self):
        env = {
            "CAPCAP_BROWSER_AI_GEMINI_ACCOUNT": "2",
            "CAPCAP_BROWSER_AI_GEMINI_MODEL": "2.5-pro",
            "CAPCAP_BROWSER_AI_CHATGPT_MODEL": "gpt-4o",
        }
        with patch.dict(os.environ, env):
            settings = translation_settings()
        for key in self.NEW_KEYS:
            self.assertIn(key, settings["environment"])
            self.assertEqual(settings["environment"][key], env[key])


if __name__ == "__main__":
    unittest.main()
