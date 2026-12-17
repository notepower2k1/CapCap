import json
import os
import subprocess
from pathlib import Path
import sys
import threading
import time
import unittest
from types import SimpleNamespace
import urllib.parse
import urllib.request
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[1]
for directory in (ROOT, ROOT / "app", ROOT / "ui"):
    if str(directory) not in sys.path:
        sys.path.insert(0, str(directory))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from app.translation.errors import (
    BrowserBridgeConnectionError, BrowserExtensionDisconnectedError,
    TranslationProviderError, TranslationValidationError,
)
from app.translation.orchestrator import TranslationOrchestrator
from app.translation.providers.browser_bridge_provider import (
    BrowserAITimeoutError,
    BrowserBridgePolisherProvider,
    BrowserBridgeRequestHandler,
    BrowserBridgeServer,
    RemoteBridgeClient,
    ensure_bridge_server_running,
    get_bridge_status,
    request_open_web_tab,
    stop_bridge_server,
)


class TestBrowserBridgeServerEndpoints(unittest.TestCase):
    def test_client_disconnect_during_reply_closes_connection_without_second_response(self):
        for phase in ("headers", "body"):
            for error in (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                with self.subTest(phase=phase, error=error.__name__):
                    handler = SimpleNamespace(
                        command="GET", path="/heartbeat", close_connection=False,
                        send_response=MagicMock(), send_header=MagicMock(),
                        _send_cors_headers=MagicMock(), end_headers=MagicMock(),
                        wfile=MagicMock(), log_message=MagicMock(),
                    )
                    target = handler.end_headers if phase == "headers" else handler.wfile.write
                    target.side_effect = error("Client closed the connection")
                    BrowserBridgeRequestHandler._send_json(handler, 200, {"ok": True})
                    handler.send_response.assert_called_once_with(200)
                    target.assert_called_once()
                    self.assertTrue(handler.close_connection)
                    handler.log_message.assert_called_once()

    @classmethod
    def setUpClass(cls):
        cls.server = BrowserBridgeServer(port=0)
        cls.server.start()
        cls.port = cls.server.actual_port
        cls.base_url = f"http://127.0.0.1:{cls.port}"

    @classmethod
    def tearDownClass(cls):
        cls.server.stop()

    def _http_request(self, method: str, path: str, body: dict | None = None, headers: dict | None = None):
        url = f"{self.base_url}{path}"
        data = json.dumps(body).encode("utf-8") if body is not None else None
        req = urllib.request.Request(url, data=data, method=method)
        req.add_header("Content-Type", "application/json")
        if headers:
            for k, v in headers.items():
                req.add_header(k, v)
        try:
            with urllib.request.urlopen(req) as resp:
                resp_body = resp.read().decode("utf-8")
                return resp.status, resp.headers, json.loads(resp_body) if resp_body else {}
        except urllib.error.HTTPError as err:
            err_body = err.read().decode("utf-8")
            return err.code, err.headers, json.loads(err_body) if err_body else {}

    def test_options_cors(self):
        status, headers, body = self._http_request("OPTIONS", "/status")
        self.assertEqual(status, 204)
        self.assertEqual(headers.get("Access-Control-Allow-Origin"), "*")
        self.assertIn("GET", headers.get("Access-Control-Allow-Methods", ""))

    def test_get_status_initial(self):
        status, headers, body = self._http_request("GET", "/status")
        self.assertEqual(status, 200)
        self.assertTrue(body.get("ok"))
        self.assertEqual(body.get("port"), self.port)
        self.assertIn("sync_state", body)
        sync = body["sync_state"]
        self.assertIsInstance(sync, dict)
        # Check alias keys
        self.assertIn("status_text", sync)
        self.assertIn("translated_subs", sync)
        self.assertIn("total_subs", sync)

    def test_sync_state_idle_env_refresh(self):
        with patch.dict(os.environ, {"CAPCAP_BROWSER_AI_PLATFORM": "chatgpt", "CAPCAP_BROWSER_AI_TEMP_CHAT": "0"}):
            sync = self.server.get_sync_state()
            self.assertEqual(sync["platform"], "chatgpt")
            self.assertEqual(sync["platform_label"], "ChatGPT Web")
            self.assertFalse(sync["temporary_chat"])

    def test_poll_and_heartbeat(self):
        # Initial poll
        status, headers, body = self._http_request("POST", "/poll", body={"platforms": ["gemini", "chatgpt"]})
        self.assertEqual(status, 200)
        self.assertTrue(body.get("ok"))
        self.assertFalse(body.get("has_task"))
        self.assertIn("sync_state", body)
        self.assertIn("canceled_task_ids", body)
        self.assertTrue(self.server.extension_connected)

        # GET /poll also works
        status, headers, body = self._http_request("GET", "/poll")
        self.assertEqual(status, 200)
        self.assertTrue(body.get("ok"))
        self.assertIn("canceled_task_ids", body)

        # GET /heartbeat also works
        status, headers, body = self._http_request("GET", "/heartbeat?platforms=gemini")
        self.assertEqual(status, 200)
        self.assertTrue(body.get("ok"))
        self.assertIn("sync_state", body)
        self.assertIn("canceled_task_ids", body)

    def test_heartbeat_does_not_pop_pending_task(self):
        # Enqueue a task
        task_id, event = self.server.enqueue_task(
            task_type="translate",
            payload={"prompt": "Task for heartbeat test", "platform": "gemini"},
        )
        self.assertGreaterEqual(len(self.server._pending_tasks), 1)

        # GET /heartbeat?platforms=gemini
        status, headers, body = self._http_request("GET", "/heartbeat?platforms=gemini")
        self.assertEqual(status, 200)
        self.assertTrue(body.get("ok"))
        self.assertIn("sync_state", body)
        self.assertIn("canceled_task_ids", body)
        self.assertIsInstance(body["canceled_task_ids"], list)
        self.assertNotIn("has_task", body)
        self.assertNotIn("task", body)

        # POST /heartbeat also does not pop
        post_status, _, post_body = self._http_request("POST", "/heartbeat", body={"platforms": ["gemini"]})
        self.assertEqual(post_status, 200)
        self.assertTrue(post_body.get("ok"))
        self.assertIn("canceled_task_ids", post_body)
        self.assertNotIn("has_task", post_body)

        # Ensure task is STILL pending and popped by /poll
        poll_status, _, poll_body = self._http_request("GET", "/poll")
        self.assertEqual(poll_status, 200)
        self.assertTrue(poll_body.get("has_task"))
        self.assertEqual(poll_body.get("task", {}).get("id"), task_id)
        self.assertIn("canceled_task_ids", poll_body)

        # Clean up task
        self.server.record_task_result(task_id, success=True, text="done")

    def test_canceling_dispatched_vs_pending_task_canceled_ids(self):
        # 1. Enqueue task 1 and dispatch it via /poll
        task1_id, event1 = self.server.enqueue_task(
            task_type="translate",
            payload={"prompt": "Dispatched then canceled", "platform": "gemini"},
        )
        status, _, body = self._http_request("GET", "/poll")
        self.assertEqual(status, 200)
        self.assertTrue(body.get("has_task"))
        self.assertEqual(body.get("task", {}).get("id"), task1_id)

        # Cancel task 1 after it was dispatched
        self.server.cancel_task(task1_id)
        self.assertTrue(event1.is_set())

        # 2. Enqueue task 2 but cancel it while still pending (never dispatched)
        task2_id, event2 = self.server.enqueue_task(
            task_type="translate",
            payload={"prompt": "Pending canceled", "platform": "gemini"},
        )
        self.server.cancel_task(task2_id)
        self.assertTrue(event2.is_set())

        # Check /heartbeat
        hb_status, _, hb_body = self._http_request("GET", "/heartbeat")
        self.assertEqual(hb_status, 200)
        hb_canceled = hb_body.get("canceled_task_ids", [])
        self.assertIn(task1_id, hb_canceled)
        self.assertNotIn(task2_id, hb_canceled)

        # Check /poll
        poll_status, _, poll_body = self._http_request("GET", "/poll")
        self.assertEqual(poll_status, 200)
        poll_canceled = poll_body.get("canceled_task_ids", [])
        self.assertIn(task1_id, poll_canceled)
        self.assertNotIn(task2_id, poll_canceled)

    def test_canceled_dispatched_ids_capped_at_50(self):
        server = BrowserBridgeServer(port=0)
        task_ids = []
        for i in range(60):
            tid, _ = server.enqueue_task("translate", {"index": i})
            server.pop_pending_task()
            server.cancel_task(tid)
            task_ids.append(tid)

        canceled = server.get_canceled_task_ids()
        self.assertEqual(len(canceled), 50)
        for tid in task_ids[:10]:
            self.assertNotIn(tid, canceled)
        for tid in task_ids[10:]:
            self.assertIn(tid, canceled)
        self.assertEqual(canceled, sorted(canceled))

    def test_enqueue_poll_and_result_flow(self):
        # Enqueue task
        task_id, event = self.server.enqueue_task(
            task_type="translate",
            payload={"prompt": "1. Hello", "platform": "gemini"},
        )
        self.assertEqual(len(self.server._pending_tasks), 1)

        # Extension polls task
        status, headers, body = self._http_request("GET", "/poll")
        self.assertEqual(status, 200)
        self.assertTrue(body.get("has_task"))
        task = body.get("task")
        self.assertEqual(task.get("id"), task_id)
        self.assertEqual(task.get("prompt"), "1. Hello")

        # Extension posts result
        result_payload = {
            "task_id": task_id,
            "success": True,
            "text": "1. Xin chào",
            "error": "",
        }
        status, headers, body = self._http_request("POST", "/result", body=result_payload)
        self.assertEqual(status, 200)
        self.assertTrue(body.get("ok"))

        # Event should be set immediately
        self.assertTrue(event.is_set())
        res = self.server.get_task_result(task_id)
        self.assertIsNotNone(res)
        self.assertTrue(res.get("success"))
        self.assertEqual(res.get("text"), "1. Xin chào")


class TestBrowserBridgePolisherProvider(unittest.TestCase):
    def setUp(self):
        self.server = BrowserBridgeServer(port=0)
        self.server.start()

    def tearDown(self):
        self.server.stop()

    def test_shortening_batches_reuse_one_verified_temporary_conversation(self):
        from app.translation.subtitle_shortening import generate_subtitle_shortening

        for platform in ("chatgpt", "gemini"):
            with self.subTest(platform=platform):
                provider = BrowserBridgePolisherProvider(platform=platform, temporary_chat=True, bridge_server=self.server)
                provider.MIN_GENERATE_TIMEOUT_SECONDS = .5
                self.server.update_heartbeat([platform])
                tasks = []
                def extension():
                    deadline = time.monotonic()+8
                    while len(tasks) < 2 and time.monotonic() < deadline:
                        task = self.server.pop_pending_task()
                        if task:
                            tasks.append(task)
                            cues = json.loads(task["batch_prompt"])["cues"]
                            self.server.record_task_result(task["id"], True, text=json.dumps({
                                "rewrites": [{"id": cue["id"], "text": "Short"} for cue in cues],
                            }))
                        else:
                            time.sleep(.01)
                worker = threading.Thread(target=extension, daemon=True)
                worker.start()
                source = dict(context="A addresses B as senior.", cues=[
                    dict(id=f"primary:{i}", text="Long original subtitle", start=i*2, end=i*2+1)
                    for i in range(25)
                ])
                result = provider.run_video_analysis(generate_subtitle_shortening, source,
                    progress=lambda *_: None, is_canceled=lambda: False,
                    json_reply_key="rewrites", reuse_conversation=True)
                worker.join(2)
                self.assertEqual(result, {cue["id"]: "Short" for cue in source["cues"]})
                self.assertEqual([task["new_chat"] for task in tasks], [True, False])
                self.assertEqual(len({task["session_id"] for task in tasks}), 1)
                self.assertEqual(len({task["prompt_scope"] for task in tasks}), 1)
                self.assertEqual(len({task["shared_prompt"] for task in tasks}), 1)
                self.assertTrue(all(source["context"] in task["shared_prompt"] for task in tasks))
                self.assertTrue(all(source["context"] not in task["batch_prompt"] for task in tasks))
                self.assertTrue(all(task["reuse_chat"] and task["temporary_chat"] and task["isolated"] for task in tasks))
                self.assertTrue(all(task["json_reply_key"] == "rewrites" for task in tasks))
                cleanup = self.server.pop_pending_task()
                self.assertEqual(cleanup["type"], "cleanup_session")

    def test_other_analysis_requests_keep_their_existing_fresh_chat_behavior(self):
        provider = BrowserBridgePolisherProvider(bridge_server=self.server)
        def generate(source, request, **kwargs):
            return [request(system_msg="Summarize", user_msg=f"Part {i}", timeout=1) for i in range(2)]
        with patch.object(provider, "_execute_prompt_on_browser", return_value="Summary") as request:
            provider.run_video_analysis(generate, {}, progress=lambda *_: None,
                is_canceled=lambda: False, json_reply_key="summary")
            self.assertEqual([call.kwargs["fresh_chat"] for call in request.call_args_list], [True, True])
            self.assertFalse(any(call.kwargs["reuse_conversation"] for call in request.call_args_list))

    def test_provider_initialization_defaults(self):
        with patch.dict(os.environ, {}, clear=True):
            provider = BrowserBridgePolisherProvider(bridge_server=self.server)
            self.assertEqual(provider.platform, "gemini")
            self.assertTrue(provider.temporary_chat)
            self.assertEqual(provider.display_name, "Gemini Web")
            self.assertIn("Temp Chat", provider.model_name)
            self.assertTrue(provider.is_configured())

    def test_provider_initialization_chatgpt(self):
        with patch.dict(os.environ, {"CAPCAP_BROWSER_AI_PLATFORM": "chatgpt", "CAPCAP_BROWSER_AI_TEMP_CHAT": "0"}):
            provider = BrowserBridgePolisherProvider(bridge_server=self.server)
            self.assertEqual(provider.platform, "chatgpt")
            self.assertFalse(provider.temporary_chat)
            self.assertEqual(provider.display_name, "ChatGPT Web")
            self.assertIn("Standard", provider.model_name)

    def test_finish_session_enqueues_cleanup_when_temp_chat(self):
        provider = BrowserBridgePolisherProvider(platform="gemini", temporary_chat=True, bridge_server=self.server)
        provider.finish_session()
        self.assertEqual(len(self.server._pending_tasks), 1)
        task = self.server._pending_tasks[0]
        self.assertEqual(task["type"], "cleanup_session")
        self.assertEqual(task["platform"], "gemini")

    def test_finish_session_no_cleanup_when_standard_chat(self):
        provider = BrowserBridgePolisherProvider(temporary_chat=False, bridge_server=self.server)
        provider.finish_session()
        self.assertEqual(len(self.server._pending_tasks), 0)

    def test_polish_batch_successful_flow(self):
        provider = BrowserBridgePolisherProvider(bridge_server=self.server)
        # Mark extension connected
        self.server.update_heartbeat(["gemini"])

        def mock_extension_worker():
            # Wait for task to be queued
            for _ in range(50):
                task = self.server.pop_pending_task()
                if task:
                    self.server.record_task_result(
                        task_id=task["id"],
                        success=True,
                        text="1. Xin chào\n2. Thế giới",
                    )
                    break
                time.sleep(0.05)

        worker = threading.Thread(target=mock_extension_worker)
        worker.start()

        lines, warnings, provider_id = provider.polish_batch(
            source_texts=["Hello", "World"],
            src_lang="en",
            target_lang="vi",
            batch_number=1,
            total_batches=1,
            start_offset=0,
        )
        worker.join()

        self.assertEqual(lines, ["Xin chào", "Thế giới"])
        self.assertEqual(provider_id, "browser_ai")
        # Check sync_state progress
        sync = self.server.get_sync_state()
        self.assertEqual(sync["completed_cues"], 2)
        self.assertEqual(sync["progress_percent"], 100)

    def test_generate_text_successful_flow(self):
        provider = BrowserBridgePolisherProvider(bridge_server=self.server)
        self.server.update_heartbeat(["gemini"])
        status_during = []

        def mock_extension_worker():
            for _ in range(50):
                task = self.server.pop_pending_task()
                if task:
                    status_during.append(self.server.get_sync_state().get("status_message", ""))
                    self.server.record_task_result(
                        task_id=task["id"],
                        success=True,
                        text="Tóm tắt nội dung video",
                    )
                    break
                time.sleep(0.05)

        worker = threading.Thread(target=mock_extension_worker)
        worker.start()

        text = provider.generate_text(system_msg="Tóm tắt", user_msg="Đoạn văn", timeout=10)
        worker.join()
        self.assertEqual(text, "Tóm tắt nội dung video")
        self.assertTrue(any("có thể mất tới vài chục giây" in s for s in status_during))

    def test_extension_not_connected_raises_error(self):
        provider = BrowserBridgePolisherProvider(bridge_server=self.server)
        # Extension is not connected (heartbeat is None)
        with patch.object(time, "sleep", return_value=None):
            with patch.object(time, "monotonic", side_effect=[0.0, 1.0, 21.0, 22.0]):
                with self.assertRaises(TranslationProviderError) as ctx:
                    provider._execute_prompt_on_browser(system_msg="", user_msg="Hello", timeout=5)
                self.assertIn("Browser AI Extension is not connected", str(ctx.exception))
                self.assertIn("chrome://extensions", str(ctx.exception))

    def test_polish_batch_validation_error(self):
        provider = BrowserBridgePolisherProvider(bridge_server=self.server)
        self.server.update_heartbeat(["gemini"])

        def mock_extension_worker():
            for _ in range(50):
                task = self.server.pop_pending_task()
                if task:
                    # Returns only 1 item for 2 requested cues
                    self.server.record_task_result(
                        task_id=task["id"],
                        success=True,
                        text="1. Chỉ có một dòng",
                    )
                    break
                time.sleep(0.05)

        worker = threading.Thread(target=mock_extension_worker)
        worker.start()

        with self.assertRaises(TranslationValidationError):
            provider.polish_batch(
                source_texts=["Hello", "World"],
                src_lang="en",
                target_lang="vi",
                max_retries=1,
            )
        worker.join()

    def test_polish_batch_plain_lines_positional_mapping(self):
        provider = BrowserBridgePolisherProvider(bridge_server=self.server)
        self.server.update_heartbeat(["gemini"])

        def mock_extension_worker():
            for _ in range(50):
                task = self.server.pop_pending_task()
                if task:
                    self.server.record_task_result(
                        task_id=task["id"],
                        success=True,
                        text="Dòng một\nDòng hai\nDòng ba",
                    )
                    break
                time.sleep(0.05)

        worker = threading.Thread(target=mock_extension_worker)
        worker.start()

        lines, warnings, provider_id = provider.polish_batch(
            source_texts=["Line 1", "Line 2", "Line 3"],
            src_lang="en",
            target_lang="vi",
            batch_number=1,
            total_batches=1,
            start_offset=0,
        )
        worker.join()

        self.assertEqual(lines, ["Dòng một", "Dòng hai", "Dòng ba"])
        self.assertEqual(provider_id, "browser_ai")

    def test_polish_batch_plain_lines_count_mismatch_raises_validation_error(self):
        provider = BrowserBridgePolisherProvider(bridge_server=self.server)
        self.server.update_heartbeat(["gemini"])

        def mock_extension_worker():
            for _ in range(50):
                task = self.server.pop_pending_task()
                if task:
                    self.server.record_task_result(
                        task_id=task["id"],
                        success=True,
                        text="Dòng một\nDòng hai",
                    )
                    break
                time.sleep(0.05)

        worker = threading.Thread(target=mock_extension_worker)
        worker.start()

        with self.assertRaises(TranslationValidationError):
            provider.polish_batch(
                source_texts=["Line 1", "Line 2", "Line 3"],
                src_lang="en",
                target_lang="vi",
                max_retries=1,
            )
        worker.join()

    def test_browser_ai_timeout_error_inheritance(self):
        self.assertTrue(issubclass(BrowserAITimeoutError, TranslationProviderError))

    def test_generate_text_timeout_no_retry(self):
        provider = BrowserBridgePolisherProvider(bridge_server=self.server)
        provider.MIN_GENERATE_TIMEOUT_SECONDS = 0.6
        provider.CONNECT_WAIT_SECONDS = 0.5
        self.server.update_heartbeat(["gemini"])

        with self.assertRaises(TranslationProviderError) as ctx:
            provider.generate_text(
                system_msg="Tóm tắt",
                user_msg="Đoạn văn",
                timeout=1,
                max_retries=2,
            )

        self.assertIn("generate_text failed", str(ctx.exception))
        self.assertIsInstance(ctx.exception.__cause__, BrowserAITimeoutError)
        self.assertEqual(len(self.server._tasks), 1)

    def test_generate_text_effective_timeout_floor(self):
        provider = BrowserBridgePolisherProvider(bridge_server=self.server)
        provider.MIN_GENERATE_TIMEOUT_SECONDS = 1.5
        provider.CONNECT_WAIT_SECONDS = 0.5
        self.server.update_heartbeat(["gemini"])

        def delayed_worker():
            time.sleep(0.6)
            task = self.server.pop_pending_task()
            if task:
                self.server.record_task_result(
                    task_id=task["id"],
                    success=True,
                    text="Phân tích thành công",
                )

        worker = threading.Thread(target=delayed_worker)
        worker.start()

        # timeout=0.1 would fail without the 1.5s floor because delayed_worker waits 0.6s
        text = provider.generate_text(
            system_msg="Tóm tắt",
            user_msg="Đoạn văn",
            timeout=0.1,
        )
        worker.join()
        self.assertEqual(text, "Phân tích thành công")

    def test_polish_batch_timeout_no_retry(self):
        provider = BrowserBridgePolisherProvider(bridge_server=self.server)
        provider.MIN_GENERATE_TIMEOUT_SECONDS = 0.5
        provider.CONNECT_WAIT_SECONDS = 0.5
        self.server.update_heartbeat(["gemini"])

        with self.assertRaises(TranslationProviderError) as ctx:
            provider.polish_batch(
                source_texts=["Hello", "World"],
                src_lang="en",
                target_lang="vi",
                timeout=0.5,
                max_retries=2,
            )

        self.assertIn("failed", str(ctx.exception))
        self.assertIsInstance(ctx.exception.__cause__, BrowserAITimeoutError)
        self.assertEqual(len(self.server._tasks), 1)

    def test_unpicked_pending_task_fast_fails_when_extension_disconnects(self):
        provider = BrowserBridgePolisherProvider(bridge_server=self.server)
        provider.CONNECT_WAIT_SECONDS = 0.2
        self.server.update_heartbeat(["gemini"])

        def expire_heartbeat():
            with self.server._lock:
                self.server._last_heartbeat_time = time.monotonic() - 20.0

        timer = threading.Timer(0.05, expire_heartbeat)
        timer.start()
        self.addCleanup(timer.cancel)

        start = time.monotonic()
        with self.assertRaises(BrowserExtensionDisconnectedError):
            provider._execute_prompt_on_browser(
                system_msg="Translate",
                user_msg="Hello",
                timeout=10.0,
            )
        elapsed = time.monotonic() - start
        timer.join(timeout=1.0)

        self.assertLess(elapsed, 3.0)
        self.assertEqual(len(self.server._pending_tasks), 0)


class TestOrchestratorBrowserBridgeIntegration(unittest.TestCase):
    def setUp(self):
        # Do not mutate a running app's bridge or depend on its heartbeat.
        self.server = BrowserBridgeServer(port=0)
        self.server.start()
        self.addCleanup(self.server.stop)
        self.bridge_patch = patch(
            "app.translation.providers.browser_bridge_provider._global_bridge_server", self.server,
        )
        self.bridge_patch.start()
        self.addCleanup(self.bridge_patch.stop)
        self.orch = TranslationOrchestrator()

    def test_resolve_ai_provider_browser_ai(self):
        with patch.dict(os.environ, {"CAPCAP_BROWSER_AI_PLATFORM": "gemini", "CAPCAP_BROWSER_AI_TEMP_CHAT": "1"}):
            provider_type, polisher = self.orch._resolve_ai_provider("browser_ai")
            self.assertEqual(provider_type, "browser_ai")
            self.assertIsInstance(polisher, BrowserBridgePolisherProvider)
            self.assertEqual(polisher.platform, "gemini")
            self.assertTrue(polisher.temporary_chat)

    def test_resolve_ai_provider_chatgpt_web(self):
        provider_type, polisher = self.orch._resolve_ai_provider("chatgpt_web")
        self.assertEqual(provider_type, "browser_ai")
        self.assertIsInstance(polisher, BrowserBridgePolisherProvider)
        self.assertEqual(polisher.platform, "chatgpt")

    def test_describe_ai_provider(self):
        desc = self.orch._describe_ai_provider("browser_ai")
        self.assertIn("Web Browser AI", desc)

    def test_build_ai_batches_browser_ai_limits(self):
        # 150 items should exceed the 120 cue limit for safe_single_pass on browser_ai
        source_texts = [f"Line {i}" for i in range(150)]
        batches, full_context = self.orch._build_ai_batches(
            source_texts=source_texts,
            translated_texts=None,
            requested_max_segments=0,
            provider_type="browser_ai",
        )
        self.assertFalse(full_context)
        # Should chunk by default_max_segments = 80
        self.assertGreater(len(batches), 1)
        self.assertLessEqual(len(batches[0][0]), 80)

    @patch("webbrowser.open")
    def test_request_open_web_tab_webbrowser_fallback(self, mock_webbrowser):
        # When extension is not connected, fallback to webbrowser.open
        server = ensure_bridge_server_running()
        server._last_heartbeat_time = None  # Ensure disconnected
        res = request_open_web_tab("gemini", temporary_chat=True)
        self.assertTrue(res.get("ok"))
        self.assertEqual(res.get("via"), "webbrowser")
        self.assertIn("gemini.google.com", res.get("url"))
        mock_webbrowser.assert_called_once()

    def test_request_open_web_tab_extension_task(self):
        server = ensure_bridge_server_running()
        server.update_heartbeat(["chatgpt"])
        res = request_open_web_tab("chatgpt", temporary_chat=True)
        self.assertTrue(res.get("ok"))
        self.assertEqual(res.get("via"), "extension")
        self.assertIn("temporary-chat=true", res.get("url"))
        # Verify task enqueued
        task = server.pop_pending_task()
        self.assertIsNotNone(task)
        self.assertEqual(task.get("type"), "open_tab")
        self.assertEqual(task.get("platform"), "chatgpt")


class TestRemoteBridgeClient(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = BrowserBridgeServer(port=0)
        cls.server.start()
        cls.client = RemoteBridgeClient(port=cls.server.actual_port)

    @classmethod
    def tearDownClass(cls):
        cls.server.stop()

    def test_remote_client_status_and_sync(self):
        status = self.client.get_status()
        self.assertTrue(status.get("ok"))
        self.assertEqual(status.get("port"), self.server.actual_port)

        self.client.update_sync_state(status_message="IPC Test Message")
        sync = self.client.get_sync_state()
        self.assertEqual(sync.get("status_message"), "IPC Test Message")

    def test_remote_client_enqueue_and_result(self):
        task_id, event = self.client.enqueue_task(
            task_type="translate",
            payload={"prompt": "Translate this", "platform": "gemini"},
            timeout=10,
        )
        self.assertTrue(bool(task_id))
        self.assertFalse(event.is_set())

        # Verify server received the task in pending_tasks
        server_task = self.server.pop_pending_task()
        self.assertIsNotNone(server_task)
        self.assertEqual(server_task.get("id"), task_id)

        # Simulate extension posting result
        self.server.record_task_result(task_id, success=True, text="1. Translated")

        # Wait for client event to be set
        self.assertTrue(event.wait(timeout=2.0))
        result = self.client.get_task_result(task_id)
        self.assertIsNotNone(result)
        self.assertTrue(result.get("success"))
        self.assertEqual(result.get("text"), "1. Translated")

    def test_remote_client_fire_and_forget(self):
        task_id = self.client.enqueue_fire_and_forget_task({
            "type": "cleanup_session",
            "session_id": "sess-test",
        })
        self.assertTrue(bool(task_id))
        server_task = self.server.pop_pending_task()
        self.assertIsNotNone(server_task)
        self.assertEqual(server_task.get("id"), task_id)

    def test_remote_client_cancel_task(self):
        task_id, event = self.client.enqueue_task(
            task_type="translate",
            payload={"prompt": "Cancel me"},
        )
        self.client.cancel_task(task_id)
        # Should be removed from pending tasks
        self.assertNotIn(task_id, [t.get("id") for t in self.server._pending_tasks])

    def test_enqueue_failure_does_not_wait_for_an_empty_task_id(self):
        with patch.object(self.client, "_post", return_value={"ok": False, "error": "Connection refused"}), \
                patch("app.translation.providers.browser_bridge_provider.threading.Thread") as thread:
            with self.assertRaisesRegex(BrowserBridgeConnectionError, "enqueue failed.*Connection refused"):
                self.client.enqueue_task("translate", {"prompt": "test"})
            thread.assert_not_called()

    def test_remote_client_bypasses_system_proxy_for_localhost(self):
        with patch.dict(os.environ, {
            "HTTP_PROXY": "http://127.0.0.1:9",
            "HTTPS_PROXY": "http://127.0.0.1:9",
            "http_proxy": "http://127.0.0.1:9",
            "https_proxy": "http://127.0.0.1:9",
        }):
            self.assertTrue(self.client.get_status().get("ok"))
            fresh_client = RemoteBridgeClient(port=self.server.actual_port)
            status = fresh_client.get_status()
        self.assertTrue(status.get("ok"))
        self.assertEqual(status.get("port"), self.server.actual_port)


class TestBridgeProcessOwnership(unittest.TestCase):
    def setUp(self):
        self.server = BrowserBridgeServer(port=0)
        self.server.start()
        self.addCleanup(self.server.stop)

    def test_second_server_cannot_listen_on_the_same_port(self):
        with self.assertRaises(OSError):
            duplicate = BrowserBridgeServer(port=self.server.actual_port)
            self.addCleanup(duplicate.server_close)

    def test_server_can_restart_on_the_same_port_after_shutdown(self):
        RemoteBridgeClient(port=self.server.actual_port).get_status()
        self.server.stop()
        restarted = BrowserBridgeServer(port=self.server.actual_port)
        self.addCleanup(restarted.stop)
        restarted.start()
        self.assertTrue(RemoteBridgeClient(port=restarted.actual_port).get_status()["ok"])

    def test_connection_failures_distinguish_ipc_from_extension_heartbeat(self):
        client = RemoteBridgeClient(port=self.server.actual_port)
        provider = BrowserBridgePolisherProvider(bridge_server=client)
        provider.CONNECT_WAIT_SECONDS = 0
        for status, error in (
            ({"ok": False, "error": "Connection refused"}, BrowserBridgeConnectionError),
            ({"ok": True, "extension_connected": False, "pid": os.getpid()}, BrowserExtensionDisconnectedError),
        ):
            with self.subTest(error=error.__name__), patch.object(client, "get_status", return_value=status), \
                    patch.object(client, "enqueue_task") as enqueue:
                with self.assertRaises(error):
                    provider._execute_prompt_on_browser(system_msg="Translate", user_msg="Hello", timeout=1)
                enqueue.assert_not_called()

    def test_worker_process_shares_owner_connection_and_prompt_results(self):
        # Use a real child process: an in-process singleton test misses the
        # Windows SO_REUSEADDR bug that split GUI/worker heartbeat state.
        code = '''
import json,sys
sys.path.insert(0, 'app')
from translation.providers.browser_bridge_provider import (
    ensure_bridge_server_running, BrowserBridgePolisherProvider, stop_bridge_server,
)
bridge = ensure_bridge_server_running(port=int(sys.argv[1]))
state = dict(type=type(bridge).__name__, status=bridge.get_status())
provider = BrowserBridgePolisherProvider(platform=sys.argv[2], bridge_server=bridge)
try:
    state['reply'] = provider._execute_prompt_on_browser(
        system_msg='Translate', user_msg='Hello', expected_cues=1, timeout=8,
    )
finally:
    stop_bridge_server()
print('RESULT=' + json.dumps(state))
'''
        for platform in ("chatgpt", "gemini"):
            with self.subTest(platform=platform):
                self.server.update_heartbeat([platform])
                child = subprocess.Popen(
                    [sys.executable, "-c", code, str(self.server.actual_port), platform],
                    cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
                tasks = []
                try:
                    deadline = time.monotonic() + 15
                    while child.poll() is None and time.monotonic() < deadline:
                        # Simulate the extension polling the owner's HTTP server
                        # and posting a response, rather than touching child state.
                        base = f"http://127.0.0.1:{self.server.actual_port}"
                        with urllib.request.urlopen(base + "/poll", timeout=2) as response:
                            body = json.load(response)
                        if body.get("has_task"):
                            task = body["task"]
                            tasks.append(task)
                            req = urllib.request.Request(base + "/result", data=json.dumps({
                                "task_id": task["id"], "success": True, "text": "1. Xin chao",
                            }).encode(), headers={"Content-Type": "application/json"})
                            with urllib.request.urlopen(req, timeout=2) as response:
                                response.read()
                        time.sleep(.02)
                    stdout, stderr = child.communicate(timeout=2)
                finally:
                    if child.poll() is None:
                        child.kill()
                        child.communicate()
                self.assertEqual(child.returncode, 0, stdout + stderr)
                result = json.loads(next(line[7:] for line in stdout.splitlines() if line.startswith("RESULT=")))
                self.assertEqual(result["type"], "RemoteBridgeClient")
                self.assertEqual(result["status"]["pid"], os.getpid())
                self.assertTrue(result["status"]["extension_connected"])
                self.assertEqual(result["reply"], "1. Xin chao")
                self.assertEqual(len(tasks), 1)
                self.assertEqual(tasks[0]["platform"], platform)
                self.assertEqual(tasks[0]["prompt"], "Translate\n\nHello")
                self.assertTrue(self.server.is_running, "A client must not stop the owner's server")

    def test_occupied_port_with_unrelated_service_is_reported(self):
        module = "app.translation.providers.browser_bridge_provider"
        with patch(module + "._global_bridge_server", None), \
                patch.object(RemoteBridgeClient, "get_status", return_value={"ok": True, "service": "other"}):
            with self.assertRaisesRegex(BrowserBridgeConnectionError, "not serving a compatible"):
                ensure_bridge_server_running(port=self.server.actual_port)

    def test_remote_client_is_running_property_and_recovery_after_owner_stops(self):
        module = "app.translation.providers.browser_bridge_provider"
        owner = BrowserBridgeServer(port=0)
        owner.start()
        port = owner.actual_port
        try:
            with patch(module + "._global_bridge_server", None):
                try:
                    client = ensure_bridge_server_running(port=port)
                    self.assertIsInstance(client, RemoteBridgeClient)
                    self.assertTrue(client.is_running)

                    owner.stop()
                    self.assertFalse(client.is_running)

                    recovered = ensure_bridge_server_running(port=port)
                    self.assertIsInstance(recovered, BrowserBridgeServer)
                    self.assertTrue(recovered.is_running)
                    self.assertEqual(recovered.actual_port, port)
                finally:
                    stop_bridge_server()
        finally:
            owner.stop()


class TestUiAiPolishEnabled(unittest.TestCase):
    def test_is_ai_polish_enabled_browser_ai(self):
        from ui.main_window import VideoTranslatorGUI
        for prov in ("browser_ai", "gemini_web", "chatgpt_web"):
            with patch.dict(os.environ, {"OPENAI_PROVIDER": prov}):
                dummy = MagicMock(spec=VideoTranslatorGUI)
                res = VideoTranslatorGUI.is_ai_polish_enabled(dummy)
                self.assertTrue(res, f"Expected is_ai_polish_enabled() to return True for {prov}")

    def test_is_ai_polish_enabled_google_web(self):
        from ui.main_window import VideoTranslatorGUI
        with patch.dict(os.environ, {"OPENAI_PROVIDER": "google"}):
            dummy = MagicMock(spec=VideoTranslatorGUI)
            dummy.translator_ai_cb = None
            res = VideoTranslatorGUI.is_ai_polish_enabled(dummy)
            self.assertFalse(res)


class TestBrowserForegroundFocusAndProgressHint(unittest.TestCase):
    def test_allow_browser_foreground_focus_called_on_open_tab_and_execute_prompt(self):
        server = BrowserBridgeServer(port=0)
        server.start()
        self.addCleanup(server.stop)
        server.update_heartbeat(["gemini"])

        with patch(
            "app.translation.providers.browser_bridge_provider._global_bridge_server", server
        ), patch(
            "app.translation.providers.browser_bridge_provider._allow_browser_foreground_focus"
        ) as allow_focus:
            res = request_open_web_tab("gemini", temporary_chat=True)
            self.assertEqual(res.get("via"), "extension")
            allow_focus.assert_called_once_with()

            # Clear the open_tab task before testing _execute_prompt_on_browser
            while server.pop_pending_task() is not None:
                pass
            allow_focus.reset_mock()

            provider = BrowserBridgePolisherProvider(bridge_server=server)

            def mock_extension_worker():
                for _ in range(50):
                    task = server.pop_pending_task()
                    if task:
                        server.record_task_result(
                            task_id=task["id"],
                            success=True,
                            text="Xin chao",
                        )
                        break
                    time.sleep(0.02)

            worker = threading.Thread(target=mock_extension_worker)
            worker.start()
            try:
                result = provider._execute_prompt_on_browser(
                    system_msg="Translate",
                    user_msg="Hello",
                    timeout=5.0,
                )
            finally:
                worker.join(timeout=2.0)

            self.assertEqual(result, "Xin chao")
            allow_focus.assert_called_once_with()

    def test_translation_progress_dialog_browser_visibility_hint(self):
        from PySide6.QtWidgets import QApplication
        from i18n import VI_TRANSLATIONS, t
        from ui.widgets.translation_progress_dialog import TranslationProgressDialog

        app = QApplication.instance() or QApplication([])
        expected_hint = t(TranslationProgressDialog.BROWSER_VISIBILITY_HINT)
        self.assertIn(TranslationProgressDialog.BROWSER_VISIBILITY_HINT, VI_TRANSLATIONS)

        def make_dialog(prov):
            dialog = TranslationProgressDialog(None, provider=prov)

            def cleanup_dialog():
                dialog.dispose()
                app.processEvents()

            self.addCleanup(cleanup_dialog)
            return dialog

        for prov in ("browser_ai", "gemini_web", "chatgpt_web"):
            with self.subTest(provider=prov):
                dialog = make_dialog(prov)
                self.assertIn(expected_hint, dialog.labelText())

        for prov in ("openai", "google"):
            with self.subTest(provider=prov):
                dialog = make_dialog(prov)
                self.assertNotIn(expected_hint, dialog.labelText())

        switched = make_dialog("google")
        self.assertNotIn(expected_hint, switched.labelText())
        switched.set_status("browser_ai")
        self.assertIn(expected_hint, switched.labelText())


class TestProgressTelemetryAndTimeoutDiagnostics(unittest.TestCase):
    def setUp(self):
        self.server = BrowserBridgeServer(port=0)
        self.server.start()
        self.addCleanup(self.server.stop)
        self.client = RemoteBridgeClient(port=self.server.actual_port)

    def test_post_progress_stores_and_exposes_progress_on_server_and_remote_client(self):
        task_id, _ = self.server.enqueue_task(
            task_type="translate",
            payload={"prompt": "Translate", "platform": "gemini"},
            timeout=10.0,
        )
        self.assertIsNone(self.server.get_task_progress(task_id))
        self.assertIsNone(self.client.get_task_progress(task_id))

        payload = {
            "task_id": task_id,
            "phase": "generating",
            "chars": 128,
            "generating": True,
            "complete": False,
            "streaming": True,
            "visibility": "visible",
        }
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.server.actual_port}/progress",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=2.0) as resp:
            self.assertEqual(resp.status, 200)
            body = json.load(resp)
            self.assertTrue(body.get("ok"))

        server_prog = self.server.get_task_progress(task_id)
        self.assertIsNotNone(server_prog)
        self.assertEqual(server_prog.get("phase"), "generating")
        self.assertEqual(server_prog.get("chars"), 128)
        self.assertTrue(server_prog.get("generating"))
        self.assertIn("received_at", server_prog)

        remote_prog = self.client.get_task_progress(task_id)
        self.assertEqual(remote_prog, server_prog)
        self.assertIsNone(self.server.get_task_progress("missing-task-id"))
        self.assertIsNone(self.client.get_task_progress("missing-task-id"))

    def test_timeout_writes_last_progress_diagnostic_file_without_dom_for_short_timeout(self):
        import tempfile

        self.server.update_heartbeat(["gemini"])
        provider = BrowserBridgePolisherProvider(platform="gemini", bridge_server=self.server)
        provider.CONNECT_WAIT_SECONDS = 0.5
        stop_worker = threading.Event()

        def worker():
            while not stop_worker.is_set():
                task = self.server.pop_pending_task()
                if task and task.get("type") == "translate":
                    self.server.record_task_progress(
                        task["id"],
                        {
                            "phase": "generating",
                            "chars": 42,
                            "generating": True,
                            "complete": False,
                            "streaming": True,
                            "visibility": "visible",
                        },
                    )
                    return
                time.sleep(0.01)

        t = threading.Thread(target=worker, daemon=True)
        t.start()
        self.addCleanup(lambda: (stop_worker.set(), t.join(timeout=1.0)))

        with tempfile.TemporaryDirectory() as tmpdir:
            expected_diag = os.path.join(tmpdir, "browser_ai_timeout_diag.json")
            with patch("app.runtime_paths.temp_path", return_value=expected_diag):
                with self.assertRaises(BrowserAITimeoutError):
                    provider._execute_prompt_on_browser(
                        system_msg="Translate",
                        user_msg="Hello",
                        timeout=0.3,
                    )

            self.assertTrue(os.path.exists(expected_diag))
            with open(expected_diag, "r", encoding="utf-8") as f:
                diag = json.load(f)

        self.assertEqual(diag.get("platform"), "gemini")
        self.assertEqual(diag.get("task_status"), "dispatched")
        self.assertTrue(diag.get("extension_connected"))
        self.assertIsInstance(diag.get("last_progress"), dict)
        self.assertEqual(diag["last_progress"].get("phase"), "generating")
        self.assertEqual(diag["last_progress"].get("chars"), 42)
        self.assertIsNone(diag.get("dom_snapshots"))

    def test_timeout_captures_dom_snapshots_when_timeout_at_least_10s_and_dispatched(self):
        import tempfile

        fake_now = [1000.0]
        stop_worker = threading.Event()
        expected_snapshot = [{"platform": "gemini", "generating": True, "textLen": 256}]

        def fake_monotonic():
            return fake_now[0]

        def worker():
            dispatched_translate = False
            while not stop_worker.is_set():
                task = self.server.pop_pending_task()
                if task:
                    if task.get("type") == "translate" and not dispatched_translate:
                        dispatched_translate = True
                        self.server.record_task_progress(
                            task["id"],
                            {
                                "phase": "waiting_reply",
                                "chars": 256,
                                "generating": True,
                                "complete": False,
                                "streaming": True,
                                "visibility": "hidden",
                            },
                        )
                        fake_now[0] = 1005.0
                        self.server.update_heartbeat(["gemini"])
                        fake_now[0] = 1010.5
                    elif task.get("type") == "diagnose_tasks":
                        self.server.record_task_result(
                            task_id=task["id"],
                            success=True,
                            text=json.dumps(expected_snapshot),
                        )
                        return
                time.sleep(0.01)

        with tempfile.TemporaryDirectory() as tmpdir:
            expected_diag = os.path.join(tmpdir, "browser_ai_timeout_diag.json")
            with patch(
                "app.translation.providers.browser_bridge_provider.time.monotonic",
                side_effect=fake_monotonic,
            ), patch("app.runtime_paths.temp_path", return_value=expected_diag):
                self.server.update_heartbeat(["gemini"])
                provider = BrowserBridgePolisherProvider(platform="gemini", bridge_server=self.server)
                provider.CONNECT_WAIT_SECONDS = 0.5
                t = threading.Thread(target=worker, daemon=True)
                t.start()
                self.addCleanup(lambda: (stop_worker.set(), t.join(timeout=1.0)))

                with self.assertRaises(BrowserAITimeoutError):
                    provider._execute_prompt_on_browser(
                        system_msg="Translate",
                        user_msg="Hello",
                        timeout=10.0,
                    )

            self.assertTrue(os.path.exists(expected_diag))
            with open(expected_diag, "r", encoding="utf-8") as f:
                diag = json.load(f)

        self.assertEqual(diag.get("task_status"), "dispatched")
        self.assertTrue(diag.get("extension_connected"))
        self.assertEqual(diag.get("last_progress", {}).get("phase"), "waiting_reply")
        self.assertEqual(diag.get("dom_snapshots"), expected_snapshot)


if __name__ == "__main__":
    unittest.main()
