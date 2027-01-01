import copy
import json
import os
from pathlib import Path
import socket
import sys
import tempfile
import threading
import types
import unittest
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "ui"), str(ROOT / "app"), str(ROOT)]
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from services.assistant_client import AssistantClient
from services.supporter_client import SupporterClient, SupporterError
from services.usage_telemetry import APP_VERSION


class MemoryStore:
    def __init__(self, data=None):
        self.data = copy.deepcopy(data or {})

    def load(self):
        return copy.deepcopy(self.data)

    def save(self, value):
        self.data = copy.deepcopy(value)


def activated_store(endpoint, **overrides):
    return MemoryStore({
        "endpoint": endpoint,
        "device_id": str(uuid.uuid4()),
        "credential": "CCDV." + str(uuid.uuid4()) + "." + "A" * 43,
        "status": {"active": True},
        **overrides,
    })


def stream_response(handler, lines, status=200, split=False):
    body = b"".join((line if isinstance(line, bytes) else json.dumps(line).encode("utf-8") + b"\n")
                    for line in lines)
    handler.send_response(status)
    handler.send_header("Content-Type", "application/x-ndjson")
    handler.send_header("Content-Length", str(len(body)))
    handler.end_headers()
    if split and body:
        middle = len(body) // 2
        handler.wfile.write(body[:middle])
        handler.wfile.flush()
        handler.wfile.write(body[middle:])
    else:
        handler.wfile.write(body)
    handler.wfile.flush()


class LocalServer:
    def __init__(self, responder):
        self.requests = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0"))
                raw = self.rfile.read(length)
                try:
                    payload = json.loads(raw.decode("utf-8"))
                except ValueError:
                    payload = None
                request = {
                    "path": self.path,
                    "headers": {key.lower(): value for key, value in self.headers.items()},
                    "raw": raw,
                    "json": payload,
                }
                outer.requests.append(request)
                responder(self, request)

            def log_message(self, *args):
                pass

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.httpd.daemon_threads = True
        self.thread = threading.Thread(target=self.httpd.serve_forever, args=(0.05,), daemon=True)

    @property
    def endpoint(self):
        return f"http://127.0.0.1:{self.httpd.server_port}"

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=2)


def make_client(endpoint, **store_overrides):
    store = activated_store(endpoint, **store_overrides)
    supporter = SupporterClient(endpoint=endpoint, store=store, transport=lambda *args: None)
    return AssistantClient(supporter), store


class AssistantClientTests(unittest.TestCase):
    def test_stream_success_validates_payload_limits_history_and_skips_redundant_search(self):
        history = [
            {"question": f"q{i}", "answer": f"a{i}"} for i in range(5)
        ]

        def responder(handler, request):
            stream_response(handler, [
                {"delta": "Mở "},
                {"delta": "Xuất."},
                {"done": True, "remaining_today": 29, "daily_limit": 30,
                 "help_ids": ["help.export"]},
            ], split=True)

        with LocalServer(responder) as server:
            client, store = make_client(server.endpoint)
            deltas = []
            with patch("services.assistant_client.search_help_ids") as search:
                result = client.ask("  Làm sao xuất video?  ", "vi", ["help.current"], history, deltas.append)
                search.assert_not_called()
            self.assertEqual(result, {
                "remaining_today": 29,
                "daily_limit": 30,
                "help_ids": ["help.export"],
                "answer": "Mở Xuất.",
            })
            self.assertEqual(deltas, ["Mở ", "Xuất."])
            self.assertEqual(len(server.requests), 1)
            request = server.requests[0]
            self.assertEqual(request["path"], "/api/licenses/assistant")
            self.assertEqual(request["headers"]["authorization"], "Bearer " + store.data["credential"])
            payload = request["json"]
            self.assertEqual(payload["device_id"], store.data["device_id"])
            self.assertEqual(payload["app_version"], APP_VERSION)
            self.assertEqual(payload["question"], "  Làm sao xuất video?  ")
            self.assertEqual(payload["lang"], "vi")
            self.assertEqual(payload["help_ids"], ["help.current"])
            self.assertEqual(payload["history"], history[-3:])

    def test_search_uses_question_then_previous_question_when_no_help_ids_supplied(self):
        def responder(handler, request):
            stream_response(handler, [
                {"delta": "ok"},
                {"done": True, "remaining_today": 1, "daily_limit": 30, "help_ids": []},
            ])

        with LocalServer(responder) as server:
            client, _ = make_client(server.endpoint)
            history = [{"question": "Where is export?", "answer": "Bottom right."}]
            calls = []

            def empty_then_fallback(question, lang, limit=5):
                calls.append((question, lang, limit))
                return [] if question == "Follow up?" else ["help.export"]

            with patch("services.assistant_client.search_help_ids", side_effect=empty_then_fallback):
                client.ask("Follow up?", "en", [], history, lambda _: None)
            self.assertEqual(calls, [
                ("Follow up?", "en", 5),
                ("Where is export?", "en", 5),
            ])
            self.assertEqual(server.requests[-1]["json"]["help_ids"], ["help.export"])

            calls.clear()
            with patch("services.assistant_client.search_help_ids", return_value=["help.current"]) as search:
                client.ask("Current question?", "en", [], history, lambda _: None)
                search.assert_called_once_with("Current question?", "en", limit=5)
            self.assertEqual(server.requests[-1]["json"]["help_ids"], ["help.current"])

    def test_search_help_ids_is_imported_from_the_ui_search_module(self):
        module = types.ModuleType("ui.help.assistant_search")
        calls = []

        def fake_search(question, lang, limit=5):
            calls.append((question, lang, limit))
            return ["help.fake"]

        module.search_help_ids = fake_search

        def responder(handler, request):
            stream_response(handler, [
                {"delta": "ok"},
                {"done": True, "remaining_today": 1, "daily_limit": 30, "help_ids": []},
            ])

        with LocalServer(responder) as server:
            client, _ = make_client(server.endpoint)
            with patch.dict(sys.modules, {"ui.help.assistant_search": module}):
                client.ask("question", "en", [], [], lambda _: None)
            self.assertEqual(calls, [("question", "en", 5)])
            self.assertEqual(server.requests[0]["json"]["help_ids"], ["help.fake"])

    def test_input_validation_and_missing_credential_never_hit_the_network(self):
        def responder(handler, request):
            stream_response(handler, [
                {"done": True, "remaining_today": 1, "daily_limit": 30, "help_ids": []},
            ])

        with LocalServer(responder) as server:
            client, _ = make_client(server.endpoint)
            with patch("services.assistant_client.search_help_ids", return_value=[]):
                cases = [
                    (lambda: client.ask("x" * 501, "vi", [], [], lambda _: None), "INVALID_QUESTION"),
                    (lambda: client.ask("", "vi", [], [], lambda _: None), "INVALID_QUESTION"),
                    (lambda: client.ask("hi", "fr", [], [], lambda _: None), "INVALID_LANG"),
                    (lambda: client.ask("hi", "vi", "bad", [], lambda _: None), "INVALID_HELP_IDS"),
                    (lambda: client.ask("hi", "vi", [], [{"question": "q", "answer": "x" * 4001}],
                                        lambda _: None), "INVALID_HISTORY"),
                    (lambda: client.ask("hi", "vi", [], [{"question": "q" * 501, "answer": "a"}],
                                        lambda _: None), "INVALID_HISTORY"),
                ]
                for call, expected in cases:
                    with self.assertRaises(SupporterError) as error:
                        call()
                    self.assertEqual(error.exception.code, expected)
                self.assertEqual(server.requests, [])

                no_credential, _ = make_client(server.endpoint, credential="")
                with self.assertRaises(SupporterError) as error:
                    no_credential.ask("hi", "vi", [], [], lambda _: None)
                self.assertEqual(error.exception.code, "SUPPORTER_REQUIRED")
                self.assertEqual(server.requests, [])

    def test_http_and_stream_error_codes_are_preserved(self):
        responses = [
            (429, {"code": "ASSISTANT_LIMIT"}),
            (503, {"code": "ASSISTANT_DISABLED"}),
            (409, {"code": "ASSISTANT_BUSY"}),
        ]
        current = {"value": responses[0]}

        def responder(handler, request):
            status, payload = current["value"]
            body = json.dumps(payload).encode("utf-8")
            handler.send_response(status)
            handler.send_header("Content-Type", "application/json")
            handler.send_header("Content-Length", str(len(body)))
            handler.end_headers()
            handler.wfile.write(body)

        with LocalServer(responder) as server:
            client, _ = make_client(server.endpoint)
            with patch("services.assistant_client.search_help_ids", return_value=[]):
                for response in responses:
                    current["value"] = response
                    with self.assertRaises(SupporterError) as error:
                        client.ask("hi", "vi", [], [], lambda _: None)
                    self.assertEqual(error.exception.code, response[1]["code"])

        def stream_error(handler, request):
            stream_response(handler, [
                {"delta": "partial"},
                {"error": "ASSISTANT_BUSY"},
            ])

        with LocalServer(stream_error) as server:
            client, _ = make_client(server.endpoint)
            deltas = []
            with patch("services.assistant_client.search_help_ids", return_value=[]):
                with self.assertRaises(SupporterError) as error:
                    client.ask("hi", "vi", [], [], deltas.append)
            self.assertEqual(error.exception.code, "ASSISTANT_BUSY")
            self.assertEqual(deltas, ["partial"])

    def test_malformed_truncated_and_oversized_streams_fail_safely(self):
        bodies = [
            [{"delta": "no done"}],
            [{"done": True, "remaining_today": 1, "daily_limit": 30, "help_ids": []}],
            [{"delta": "   "}, {"done": True, "remaining_today": 1, "daily_limit": 30, "help_ids": []}],
            [{"done": True, "remaining_today": "29", "daily_limit": 30, "help_ids": []}],
            [{"done": True, "remaining_today": 1, "daily_limit": 30, "help_ids": "bad"}],
            [{"delta": "x" * 4001}, {"done": True, "remaining_today": 1, "daily_limit": 30, "help_ids": []}],
            [b"not json\n"],
            [b'{"delta":"' + b"x" * 70000 + b'"}\n'],
        ]

        for lines in bodies:
            with self.subTest(lines=lines):
                def responder(handler, request, lines=lines):
                    stream_response(handler, lines)

                with LocalServer(responder) as server:
                    client, _ = make_client(server.endpoint)
                    with patch("services.assistant_client.search_help_ids", return_value=[]):
                        with self.assertRaises(SupporterError) as error:
                            client.ask("hi", "vi", [], [], lambda _: None)
                    self.assertEqual(error.exception.code, "INVALID_RESPONSE")

    def test_redirects_are_not_followed_and_network_failures_are_network(self):
        def redirect(handler, request):
            handler.send_response(302)
            handler.send_header("Location", "/stolen")
            handler.end_headers()

        with LocalServer(redirect) as server:
            client, _ = make_client(server.endpoint)
            with patch("services.assistant_client.search_help_ids", return_value=[]):
                with self.assertRaises(SupporterError):
                    client.ask("hi", "vi", [], [], lambda _: None)
            self.assertEqual([request["path"] for request in server.requests], ["/api/licenses/assistant"])

        probe = socket.socket()
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
        probe.close()
        client, _ = make_client(f"http://127.0.0.1:{port}")
        with patch("services.assistant_client.search_help_ids", return_value=[]):
            with self.assertRaises(SupporterError) as error:
                client.ask("hi", "vi", [], [], lambda _: None)
        self.assertEqual(error.exception.code, "NETWORK")

    def test_max_answer_length_and_failures_are_not_saved_to_history(self):
        from services.assistant_history import ChatHistory

        def responder(handler, request):
            stream_response(handler, [
                {"delta": "x" * 4000},
                {"done": True, "remaining_today": 1, "daily_limit": 30, "help_ids": []},
            ])

        with LocalServer(responder) as server:
            client, _ = make_client(server.endpoint)
            with patch("services.assistant_client.search_help_ids", return_value=[]):
                result = client.ask("question", "vi", ["help.x"], [], lambda _: None)
            self.assertEqual(len(result["answer"]), 4000)

        def failing_responder(handler, request):
            stream_response(handler, [
                {"delta": "partial"},
                {"delta": "x" * 3996},
                {"done": True, "remaining_today": 1, "daily_limit": 30, "help_ids": []},
            ])

        with tempfile.TemporaryDirectory() as folder:
            history = ChatHistory("owner", Path(folder) / "history.sqlite3")
            with LocalServer(failing_responder) as server:
                client, _ = make_client(server.endpoint)
                with patch("services.assistant_client.search_help_ids", return_value=[]):
                    try:
                        answer = client.ask("question", "vi", ["help.x"], [], lambda _: None)
                    except SupporterError as error:
                        self.assertEqual(error.code, "INVALID_RESPONSE")
                    else:
                        history.append(None, "question", answer["answer"], answer["help_ids"])
            with LocalServer(lambda handler, request: stream_response(handler, [
                    {"delta": "no done"}])) as server:
                client, _ = make_client(server.endpoint)
                with patch("services.assistant_client.search_help_ids", return_value=[]):
                    try:
                        answer = client.ask("question", "vi", ["help.x"], [], lambda _: None)
                    except SupporterError:
                        pass
                    else:
                        history.append(None, "question", answer["answer"], answer["help_ids"])
            with LocalServer(lambda handler, request: stream_response(handler, [
                    {"done": True, "remaining_today": 1, "daily_limit": 30, "help_ids": []}])) as server:
                client, _ = make_client(server.endpoint)
                with patch("services.assistant_client.search_help_ids", return_value=[]):
                    try:
                        answer = client.ask("question", "vi", ["help.x"], [], lambda _: None)
                    except SupporterError:
                        pass
                    else:
                        history.append(None, "question", answer["answer"], answer["help_ids"])
            self.assertEqual(history.conversations(), [])

    def test_timeout_constants_tolerate_slow_streams_within_a_bounded_deadline(self):
        from services import assistant_client
        self.assertGreaterEqual(assistant_client.REQUEST_TIMEOUT, 25.0)
        self.assertGreater(assistant_client.STREAM_DEADLINE_SECONDS, 25.0)
        self.assertLessEqual(assistant_client.STREAM_DEADLINE_SECONDS, 60.0)

    def test_untrusted_endpoint_and_credential_read_under_supporter_lock(self):
        class BadSupporter:
            endpoint = "http://remote.example"

        with self.assertRaises(SupporterError) as error:
            AssistantClient(BadSupporter())
        self.assertEqual(error.exception.code, "INVALID_ENDPOINT")

        entered = []

        class TrackingLock:
            def __enter__(self):
                entered.append(True)
                return self

            def __exit__(self, *args):
                entered.append(False)

        class FakeSupporter:
            endpoint = "https://capcap-3al.pages.dev"
            _lock = TrackingLock()

            def _state(self):
                entered.append("state")
                return {"credential": "CCDV.x.y", "device_id": "device-1"}

        def responder(handler, request):
            stream_response(handler, [
                {"delta": "ok"},
                {"done": True, "remaining_today": 0, "daily_limit": 30, "help_ids": []},
            ])

        with LocalServer(responder) as server:
            FakeSupporter.endpoint = server.endpoint
            client = AssistantClient(FakeSupporter())
            with patch("services.assistant_client.search_help_ids", return_value=[]):
                client.ask("hi", "vi", [], [], lambda _: None)
            self.assertEqual(entered, [True, "state", False])
            self.assertEqual(server.requests[0]["headers"]["authorization"], "Bearer CCDV.x.y")

    def test_cancel_aborts_in_flight_stream_quickly_with_canceled_error(self):
        import time

        started = threading.Event()
        release = threading.Event()

        def hanging_stream(handler, request):
            started.set()
            handler.send_response(200)
            handler.send_header("Content-Type", "application/x-ndjson")
            handler.end_headers()
            try:
                handler.wfile.write(b'{"delta":"hi"}\n')
                handler.wfile.flush()
                release.wait(10.0)
            except OSError:
                pass

        with LocalServer(hanging_stream) as server:
            client, _ = make_client(server.endpoint)
            outcome = {}

            def run():
                start = time.monotonic()
                try:
                    with patch("services.assistant_client.search_help_ids", return_value=[]):
                        client.ask("hi", "en", [], [], lambda _: None)
                except SupporterError as exc:
                    outcome["error"] = exc
                except Exception as exc:
                    outcome["unexpected"] = exc
                finally:
                    outcome["elapsed"] = time.monotonic() - start

            thread = threading.Thread(target=run, daemon=True)
            thread.start()
            try:
                self.assertTrue(started.wait(4.0))
                time.sleep(0.05)
                client.cancel()
                thread.join(timeout=2.0)
                self.assertFalse(thread.is_alive(), "cancel() did not abort hanging stream in time")
                self.assertNotIn("unexpected", outcome)
                self.assertIn("error", outcome)
                self.assertEqual(outcome["error"].code, "CANCELED")
                self.assertLess(outcome["elapsed"], 2.0)
            finally:
                release.set()
                thread.join(timeout=2.0)


if __name__ == "__main__":
    unittest.main()
