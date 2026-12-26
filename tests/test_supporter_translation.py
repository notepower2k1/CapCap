import copy
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import unittest
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[1]
for directory in (ROOT, ROOT / "app"):
    if str(directory) not in sys.path:
        sys.path.insert(0, str(directory))

from app.translation.orchestrator import TranslationOrchestrator
from app.translation.providers import supporter_ai
from app.translation.providers.supporter_ai import (
    SupporterTranslationProvider,
    get_translation_quota,
)
from app.services.supporter_client import SupporterClient, SupporterError
from app.services.usage_telemetry import APP_VERSION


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


def make_supporter(endpoint, **overrides):
    store = activated_store(endpoint, **overrides)
    supporter = SupporterClient(endpoint=endpoint, store=store, transport=lambda *args: None)
    return supporter, store


def quota_payload(**overrides):
    return {
        "limit": 100000,
        "used": 1200,
        "remaining": 98800,
        "reset_at": "2026-12-28T00:00:00+07:00",
        "enabled": True,
        **overrides,
    }


def json_response(handler, status, payload):
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json")
    handler.send_header("Content-Length", str(len(body)))
    handler.end_headers()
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


class SupporterTranslationTests(unittest.TestCase):
    def setUp(self):
        self.env = patch.dict(os.environ, {
            "CAPCAP_AUTO_TRANSLATION_CONTEXT": "0",
            "CAPCAP_TRANSLATION_PARALLEL_BATCHES": "0",
            "OPENAI_PROVIDER": "google",
        })
        self.env.start()
        self.addCleanup(self.env.stop)

    def test_standalone_quota_uses_supporter_session_and_returns_quota_dict(self):
        quota = quota_payload()

        def responder(handler, request):
            json_response(handler, 200, {"ok": True, "quota": quota})

        with LocalServer(responder) as server:
            supporter, store = make_supporter(server.endpoint)
            with patch.object(supporter_ai, "supporter_client", return_value=supporter):
                result = get_translation_quota()
            self.assertEqual(result, quota)
            self.assertEqual(len(server.requests), 1)
            request = server.requests[0]
            self.assertEqual(request["path"], "/api/licenses/translation-quota")
            self.assertEqual(request["headers"]["authorization"], "Bearer " + store.data["credential"])
            self.assertEqual(request["json"], {
                "device_id": store.data["device_id"],
                "app_version": APP_VERSION,
            })

    def test_quota_errors_preserve_code_and_quota_without_retry(self):
        responses = [
            (429, {"error": "Weekly limit", "code": "TRANSLATION_LIMIT", "quota": quota_payload(used=100000, remaining=0)}),
            (429, {"error": "Busy", "code": "TRANSLATION_BUSY"}),
            (503, {"error": "Disabled", "code": "TRANSLATION_DISABLED"}),
            (403, {"error": "Inactive", "code": "DEVICE_INACTIVE"}),
        ]
        current = {"value": responses[0]}

        def responder(handler, request):
            status, payload = current["value"]
            json_response(handler, status, payload)

        with LocalServer(responder) as server:
            supporter, _ = make_supporter(server.endpoint)
            with patch.object(supporter_ai, "supporter_client", return_value=supporter):
                for response in responses:
                    current["value"] = response
                    with self.assertRaises(SupporterError) as error:
                        get_translation_quota()
                    self.assertEqual(error.exception.code, response[1]["code"])
                    if response[1]["code"] == "TRANSLATION_LIMIT":
                        self.assertEqual(error.exception.quota["remaining"], 0)
            self.assertEqual(len(server.requests), len(responses))

    def test_quota_missing_credential_redirect_and_malformed_response_are_safe(self):
        def responder(handler, request):
            json_response(handler, 200, {"ok": True, "quota": quota_payload()})

        with LocalServer(responder) as server:
            supporter, _ = make_supporter(server.endpoint, credential="")
            with patch.object(supporter_ai, "supporter_client", return_value=supporter):
                with self.assertRaises(SupporterError) as error:
                    get_translation_quota()
            self.assertEqual(error.exception.code, "SUPPORTER_REQUIRED")
            self.assertEqual(server.requests, [])

        def redirect(handler, request):
            handler.send_response(302)
            handler.send_header("Location", "/stolen")
            handler.end_headers()

        with LocalServer(redirect) as server:
            supporter, _ = make_supporter(server.endpoint)
            with patch.object(supporter_ai, "supporter_client", return_value=supporter):
                with self.assertRaises(SupporterError):
                    get_translation_quota()
            self.assertEqual([r["path"] for r in server.requests], ["/api/licenses/translation-quota"])

        malformed = [
            {"ok": True},
            {"ok": True, "quota": quota_payload(enabled="yes")},
            {"ok": True, "quota": quota_payload(reset_at="not-a-date")},
            {"ok": True, "quota": quota_payload(remaining=-1)},
            {"ok": False, "error": "bad", "code": "INVALID_REQUEST"},
        ]
        current = {"value": malformed[0]}

        def bad(handler, request):
            json_response(handler, 200, current["value"])

        with LocalServer(bad) as server:
            supporter, _ = make_supporter(server.endpoint)
            with patch.object(supporter_ai, "supporter_client", return_value=supporter):
                for payload in malformed:
                    current["value"] = payload
                    with self.assertRaises(SupporterError) as error:
                        get_translation_quota()
                    expected = "INVALID_REQUEST" if payload.get("ok") is False else "INVALID_RESPONSE"
                    self.assertEqual(error.exception.code, expected)

    def test_orchestrator_success_passes_style_context_speakers_and_quota_contract(self):
        def responder(handler, request):
            texts = request["json"]["texts"]
            json_response(handler, 200, {
                "ok": True,
                "quota": quota_payload(),
                "translations": [f"VI:{text}" for text in texts],
            })

        segments = [
            {"start": 0, "end": 1, "text": "你好", "speaker": "SPEAKER_00"},
            {"start": 1, "end": 2, "text": "再见", "metadata": {"speaker": "SPEAKER_01"}},
        ]
        updates = []
        statuses = []
        with LocalServer(responder) as server:
            supporter, store = make_supporter(server.endpoint)
            with patch.object(supporter_ai, "supporter_client", return_value=supporter):
                orch = TranslationOrchestrator()
                with patch.object(orch.google_web, "translate_batch") as google, \
                     patch.object(orch.bing_web, "translate_batch") as bing:
                    result = orch.translate_segments(
                        segments=segments,
                        src_lang="zh-Hans",
                        target_lang="vi",
                        enable_polish=True,
                        override_provider="supporter_ai",
                        style_instruction="Natural, concise",
                        custom_system_prompt="Keep names",
                        context_guidance="Use anh/em for the couple.",
                        batch_callback=lambda start, cues: updates.append((start, cues)),
                        status_callback=lambda provider, msg: statuses.append(provider),
                    )
                google.assert_not_called()
                bing.assert_not_called()
            self.assertTrue(result.success, result.errors)
            self.assertEqual([seg["text"] for seg in result.segments], ["VI:你好", "VI:再见"])
            self.assertEqual([seg["provider"] for seg in result.segments], ["supporter_ai", "supporter_ai"])
            self.assertTrue(all(seg["polished"] for seg in result.segments))
            self.assertEqual([start for start, _ in updates], [0])
            self.assertIn("CapCap AI (Supporter)", statuses)
            self.assertEqual(len(server.requests), 1)
            request = server.requests[0]
            self.assertEqual(request["path"], "/api/licenses/translate")
            self.assertEqual(request["headers"]["authorization"], "Bearer " + store.data["credential"])
            body = request["json"]
            self.assertEqual(body["device_id"], store.data["device_id"])
            self.assertEqual(body["app_version"], APP_VERSION)
            self.assertEqual(body["source_lang"], "zh-Hans")
            self.assertEqual(body["target_lang"], "vi")
            self.assertEqual(body["texts"], ["你好", "再见"])
            self.assertIn("Natural, concise", body["style"])
            self.assertIn("Keep names", body["style"])
            self.assertIn("Use anh/em for the couple.", body["context"])
            self.assertIn("SPEAKER_00", body["context"])
            self.assertIn("SPEAKER_01", body["context"])
            self.assertNotIn("question", body)
            self.assertNotIn("history", body)

    def test_orchestrator_batches_by_40_cues_and_6000_codepoints(self):
        def responder(handler, request):
            texts = request["json"]["texts"]
            json_response(handler, 200, {
                "ok": True,
                "quota": quota_payload(),
                "translations": [f"T:{text}" for text in texts],
            })

        segments = [{"start": i, "end": i + 1, "text": f"字{i}"} for i in range(45)]
        with LocalServer(responder) as server:
            supporter, _ = make_supporter(server.endpoint)
            with patch.object(supporter_ai, "supporter_client", return_value=supporter):
                result = TranslationOrchestrator().translate_segments(
                    segments=segments, src_lang="zh-Hans", target_lang="vi",
                    override_provider="supporter_ai",
                )
            self.assertTrue(result.success, result.errors)
            self.assertEqual(len(server.requests), 2)
            self.assertEqual(len(server.requests[0]["json"]["texts"]), 40)
            self.assertEqual(len(server.requests[1]["json"]["texts"]), 5)

        long_segments = [{"start": i, "end": i + 1, "text": "x" * 2500} for i in range(4)]
        with LocalServer(responder) as server:
            supporter, _ = make_supporter(server.endpoint)
            with patch.object(supporter_ai, "supporter_client", return_value=supporter):
                result = TranslationOrchestrator().translate_segments(
                    segments=long_segments, src_lang="en", target_lang="vi",
                    override_provider="supporter_ai",
                )
            self.assertTrue(result.success, result.errors)
            self.assertEqual(len(server.requests), 2)
            for request in server.requests:
                self.assertLessEqual(len(request["json"]["texts"]), 40)
                self.assertLessEqual(sum(len(t) for t in request["json"]["texts"]), 6000)

    def test_long_style_and_context_are_sent_in_full(self):
        def responder(handler, request):
            texts = request["json"]["texts"]
            json_response(handler, 200, {
                "ok": True,
                "quota": quota_payload(),
                "translations": [f"T:{text}" for text in texts],
            })

        segments = [{"start": 0, "end": 1, "text": "hello"}]
        with LocalServer(responder) as server:
            supporter, _ = make_supporter(server.endpoint)
            with patch.object(supporter_ai, "supporter_client", return_value=supporter):
                result = TranslationOrchestrator().translate_segments(
                    segments=segments, src_lang="en", target_lang="vi",
                    override_provider="supporter_ai",
                    style_instruction="s" * 3000,
                    context_guidance="c" * 5000,
                )
            self.assertTrue(result.success, result.errors)
            body = server.requests[0]["json"]
            self.assertIn("s" * 3000, body["style"])
            self.assertEqual(body["context"], "c" * 5000)

    def test_long_custom_prompt_keeps_format_related_user_instructions(self):
        prompt = "Đầu\n" + "quy tắc\n" * 450 + "Keep names even in numbered lines. Format: N. translated text is an example.\nCuối"
        self.assertEqual(supporter_ai.SupporterTranslationProvider._compose_style("", prompt), prompt)

    def test_request_size_is_checked_in_utf8_without_clipping_or_sending(self):
        with LocalServer(lambda *_: self.fail("unexpected request")) as server:
            supporter, _ = make_supporter(server.endpoint)
            client = supporter_ai.SupporterTranslationClient(supporter)
            with self.assertRaises(supporter_ai.SupporterError) as caught:
                client.translate(source_lang="zh", target_lang="vi", texts=["你好"], context="雪" * 45000)
            self.assertEqual(caught.exception.code, "TRANSLATION_REQUEST_TOO_LARGE")
            self.assertFalse(server.requests)

    def test_quota_errors_in_orchestrator_fail_clearly_without_fallback_or_retry(self):
        cases = [
            (429, {"error": "limit", "code": "TRANSLATION_LIMIT", "quota": quota_payload(used=100000, remaining=0)}, "TRANSLATION_LIMIT"),
            (429, {"error": "busy", "code": "TRANSLATION_BUSY"}, "TRANSLATION_BUSY"),
            (503, {"error": "off", "code": "TRANSLATION_DISABLED"}, "TRANSLATION_DISABLED"),
            (413, {"code": "TRANSLATION_REQUEST_TOO_LARGE"}, "TRANSLATION_REQUEST_TOO_LARGE"),
            (422, {"code": "TRANSLATION_CONTEXT_TOO_LONG"}, "TRANSLATION_CONTEXT_TOO_LONG"),
            (403, {"error": "inactive", "code": "DEVICE_INACTIVE"}, "DEVICE_INACTIVE"),
        ]
        segments = [{"start": 0, "end": 1, "text": "hello"}]
        for status, payload, code in cases:
            with self.subTest(code=code):
                def responder(handler, request, status=status, payload=payload):
                    json_response(handler, status, payload)

                with LocalServer(responder) as server:
                    supporter, _ = make_supporter(server.endpoint)
                    with patch.object(supporter_ai, "supporter_client", return_value=supporter):
                        orch = TranslationOrchestrator()
                        with patch.object(orch.google_web, "translate_batch") as google, \
                             patch.object(orch.bing_web, "translate_batch") as bing:
                            result = orch.translate_segments(
                                segments=segments, src_lang="en", target_lang="vi",
                                override_provider="supporter_ai",
                            )
                        google.assert_not_called()
                        bing.assert_not_called()
                    self.assertFalse(result.success)
                    self.assertFalse(result.used_fallback)
                    self.assertTrue(any(code in error for error in result.errors), result.errors)
                    self.assertEqual(len(server.requests), 1)
                    if code == "TRANSLATION_LIMIT":
                        self.assertTrue(any("reset" in error.lower() or "2026-12-28" in error for error in result.errors))

    def test_non_supporter_provider_selection_is_unchanged_and_supporter_rejects_non_translation(self):
        segments = [{"start": 0, "end": 1, "text": "hello"}]
        with patch.dict(os.environ, {"OPENAI_PROVIDER": "google"}):
            orch = TranslationOrchestrator()
            with patch.object(orch.google_web, "translate_batch", return_value=["XIN CHÀO"]) as google, \
                 patch.object(supporter_ai, "supporter_client") as supporter_factory:
                result = orch.translate_segments(
                    segments=segments, src_lang="en", target_lang="vi",
                    enable_polish=False, override_provider="google",
                )
            self.assertTrue(result.success)
            self.assertEqual(result.segments[0]["provider"], "google-web")
            google.assert_called_once()
            supporter_factory.assert_not_called()

        orch = TranslationOrchestrator()
        provider_type, provider = orch._resolve_ai_provider("supporter_ai")
        self.assertEqual(provider_type, "supporter_ai")
        self.assertIsInstance(provider, SupporterTranslationProvider)
        with patch.dict(os.environ, {"OPENAI_PROVIDER": "supporter_ai"}), \
             patch.object(supporter_ai, "supporter_client") as supporter_factory:
            rewrite = orch.rewrite_segments(segments, segments, src_lang="en", target_lang="vi")
            supporter_factory.assert_not_called()
        self.assertFalse(rewrite.success)
        with self.assertRaises(Exception) as context_error:
            orch.extract_dialogue_context(segments, src_lang="en", target_lang="vi", override_provider="supporter_ai")
        self.assertIn("only supports subtitle translation", str(context_error.exception).lower())
        with self.assertRaises(Exception) as video_error:
            orch.summarize_video("transcript", override_provider="supporter_ai", progress=None, is_canceled=None)
        self.assertIn("only supports subtitle translation", str(video_error.exception).lower())

    def test_cancellation_stops_before_request_and_between_batches(self):
        def responder(handler, request):
            texts = request["json"]["texts"]
            json_response(handler, 200, {
                "ok": True,
                "quota": quota_payload(),
                "translations": [f"T:{text}" for text in texts],
            })

        segments = [{"start": i, "end": i + 1, "text": f"line-{i}"} for i in range(45)]
        with LocalServer(responder) as server:
            supporter, _ = make_supporter(server.endpoint)
            with patch.object(supporter_ai, "supporter_client", return_value=supporter):
                result = TranslationOrchestrator().translate_segments(
                    segments=segments, src_lang="en", target_lang="vi",
                    override_provider="supporter_ai",
                    is_canceled=lambda: True,
                )
            self.assertFalse(result.success)
            self.assertEqual(result.errors, ["canceled"])
            self.assertEqual(server.requests, [])

        canceled = {"value": False}

        def cancel_after_first(start, cues):
            canceled["value"] = True

        with LocalServer(responder) as server:
            supporter, _ = make_supporter(server.endpoint)
            with patch.object(supporter_ai, "supporter_client", return_value=supporter), \
                 patch("app.translation.orchestrator.time.sleep"):
                result = TranslationOrchestrator().translate_segments(
                    segments=segments, src_lang="en", target_lang="vi",
                    override_provider="supporter_ai",
                    batch_callback=cancel_after_first,
                    is_canceled=lambda: canceled["value"],
                )
            self.assertFalse(result.success)
            self.assertEqual(result.errors, ["canceled"])
            self.assertEqual(len(server.requests), 1)

    def test_progress_cache_and_secondary_translation_use_supporter_provider(self):
        calls = []

        def responder(handler, request):
            calls.append(request)
            texts = request["json"]["texts"]
            json_response(handler, 200, {
                "ok": True,
                "quota": quota_payload(),
                "translations": [f"VI:{text}" for text in texts],
            })

        segments = [{"start": 0, "end": 1, "text": "one"}, {"start": 1, "end": 2, "text": "two"}]
        with tempfile.TemporaryDirectory() as folder, LocalServer(responder) as server:
            supporter, _ = make_supporter(server.endpoint)
            with patch.object(supporter_ai, "supporter_client", return_value=supporter):
                orch = TranslationOrchestrator()
                first = orch.translate_segments(
                    segments=segments, src_lang="en", target_lang="vi",
                    override_provider="supporter_ai", project_root=folder,
                    custom_system_prompt="Secondary preset instructions",
                )
                self.assertTrue(first.success, first.errors)
                self.assertEqual(len(calls), 1)
                self.assertIn("Secondary preset instructions", calls[0]["json"]["style"])
                cached = orch.translate_segments(
                    segments=segments, src_lang="en", target_lang="vi",
                    override_provider="supporter_ai", project_root=folder,
                    custom_system_prompt="Secondary preset instructions",
                )
                self.assertTrue(cached.success, cached.errors)
                self.assertEqual(len(calls), 1)

                from app.subtitle_presentation import build_secondary

                class EngineAdapter:
                    def translate_segments(self, rows, **kwargs):
                        result = orch.translate_segments(segments=rows, **kwargs)
                        if not result.success:
                            raise RuntimeError("; ".join(result.errors))
                        return result.segments

                settings = {
                    "mode": "bilingual",
                    "source": "translate",
                    "language": "vi",
                    "secondary_preset_id": "general_default",
                    "secondary_prompt": "",
                }
                built = build_secondary(
                    settings, segments,
                    engine=EngineAdapter(), source_language="en", translator_ai=True,
                    translation_options={"override_provider": "supporter_ai"},
                )
                self.assertEqual([row["text"] for row in built["secondary_segments"]], ["VI:one", "VI:two"])
                self.assertEqual(len(calls), 2)

    def test_provider_rejects_invalid_direct_inputs_without_network(self):
        with patch.object(supporter_ai, "supporter_client") as factory:
            provider = SupporterTranslationProvider()
            with self.assertRaises(Exception):
                provider.polish_batch(
                    source_texts=["x" * 6001], src_lang="en", target_lang="vi",
                )
            with self.assertRaises(Exception):
                provider.polish_batch(
                    source_texts=[""] , src_lang="en", target_lang="vi",
                )
            with self.assertRaises(Exception):
                provider.polish_batch(
                    source_texts=[str(i) for i in range(41)], src_lang="en", target_lang="vi",
                )
            factory.assert_not_called()

        with LocalServer(lambda h, r: json_response(h, 200, {"ok": True, "quota": quota_payload(), "translations": ["ok"]})) as server:
            supporter, _ = make_supporter(server.endpoint)
            with patch.object(supporter_ai, "supporter_client", return_value=supporter):
                provider = SupporterTranslationProvider()
                with self.assertRaises(Exception):
                    provider.polish_batch(
                        source_texts=["hello"], translated_texts=["xin chào"],
                        src_lang="en", target_lang="vi",
                    )
            self.assertEqual(server.requests, [])

    def test_env_provider_selection_and_explicit_override(self):
        def responder(handler, request):
            texts = request["json"]["texts"]
            json_response(handler, 200, {
                "ok": True,
                "quota": quota_payload(),
                "translations": [f"T:{text}" for text in texts],
            })

        segments = [{"start": 0, "end": 1, "text": "hello"}]
        with LocalServer(responder) as server:
            supporter, _ = make_supporter(server.endpoint)
            with patch.object(supporter_ai, "supporter_client", return_value=supporter):
                with patch.dict(os.environ, {"OPENAI_PROVIDER": "supporter_ai"}):
                    result = TranslationOrchestrator().translate_segments(
                        segments=segments, src_lang="en", target_lang="vi",
                    )
                self.assertTrue(result.success, result.errors)
                self.assertEqual(result.segments[0]["provider"], "supporter_ai")

                explicit = TranslationOrchestrator().translate_segments(
                    segments=segments, src_lang="en", target_lang="vi",
                    override_provider="supporter_ai", enable_polish=False,
                )
                self.assertTrue(explicit.success, explicit.errors)
                self.assertEqual(explicit.segments[0]["provider"], "supporter_ai")
            self.assertEqual(len(server.requests), 2)

    def test_chinese_to_vietnamese_multi_batch_captures_speakers_context_preset_and_style(self):
        def responder(handler, request):
            texts = request["json"]["texts"]
            json_response(handler, 200, {
                "ok": True,
                "quota": quota_payload(),
                "translations": [f"VI:{text}" for text in texts],
            })

        segments = [
            {
                "start": i,
                "end": i + 1,
                "text": f"中文台词{i}",
                "speaker": "SPEAKER_00" if i % 2 == 0 else "SPEAKER_01",
            }
            for i in range(45)
        ]
        manual_and_series = "\n".join([
            "Manual approved note: A calls B anh, B calls A em.",
            "Filler note line " + ("x" * 80),
            *["Filler note line " + ("x" * 80) for _ in range(45)],
            "### Reviewed series terminology and rules",
            "学长 -> đàn anh",
            "[SPEAKER_00] Triệu Tịch — female. Sinh viên năm 3.",
            "[SPEAKER_01] Lâm Thiên — male. Học trưởng.",
            "[SPEAKER_00] → [SPEAKER_01] Lâm Thiên: self=em, address=anh. Quan hệ học trưởng - học muội.",
            "[SPEAKER_01] → [SPEAKER_00] Triệu Tịch: self=anh, address=em. Quan hệ học trưởng - học muội.",
        ])
        self.assertGreater(len(manual_and_series), 4000)
        full_style = "Natural spoken Vietnamese, concise subtitles\n" + "Tên riêng: 雪\n" * 220 + "Cuối: giữ tên."

        with patch.dict(os.environ, {"CAPCAP_TRANSLATION_PRESET_ID": "zh_short_drama"}), \
             LocalServer(responder) as server:
            supporter, _ = make_supporter(server.endpoint)
            with patch.object(supporter_ai, "supporter_client", return_value=supporter):
                result = TranslationOrchestrator().translate_segments(
                    segments=segments,
                    src_lang="zh-Hans",
                    target_lang="vi",
                    override_provider="supporter_ai",
                    style_instruction=full_style,
                    context_guidance=manual_and_series,
                    use_speaker_tags=True,
                )
            self.assertTrue(result.success, result.errors)
            self.assertEqual(len(server.requests), 2)
            self.assertEqual(len(server.requests[0]["json"]["texts"]), 40)
            self.assertEqual(len(server.requests[1]["json"]["texts"]), 5)
            self.assertEqual(
                [seg["text"] for seg in result.segments],
                [f"VI:中文台词{i}" for i in range(45)],
            )
            for index, request in enumerate(server.requests):
                body = request["json"]
                style = body.get("style", "")
                context = body.get("context", "")
                self.assertIn(full_style, style)
                self.assertIn("Short Drama / Douyin / Fast-Paced video", style)
                self.assertIn(manual_and_series, context)
                self.assertIn("Natural spoken Vietnamese, concise subtitles", style)
                self.assertIn("anh - em", style)
                self.assertIn("Mandatory Expressive Address", style)
                self.assertNotIn("Return EXACTLY numbered lines", style)
                self.assertNotIn("Format: N. translated text", style)
                self.assertNotIn("Never merge, omit, reorder, or split cue numbers", style)
                self.assertIn("Manual approved note: A calls B anh, B calls A em.", context)
                self.assertIn("学长 -> đàn anh", context)
                self.assertIn("self=em, address=anh", context)
                self.assertIn("self=anh, address=em", context)
                self.assertIn("Speaker tags by cue number:", context)
                self.assertIn("SPEAKER_00", context)
                self.assertIn("SPEAKER_01", context)
                # Speaker cue numbers are relative to this batch.
                if index == 0:
                    self.assertIn("40: SPEAKER_01", context)
                    self.assertNotIn("41:", context)
                else:
                    self.assertIn("5: SPEAKER_00", context)
                    self.assertNotIn("40:", context)
                self.assertEqual(body["source_lang"], "zh-Hans")
                self.assertEqual(body["target_lang"], "vi")

    def test_context_opt_out_and_style_only_without_saved_context_or_speakers(self):
        def responder(handler, request):
            texts = request["json"]["texts"]
            json_response(handler, 200, {
                "ok": True,
                "quota": quota_payload(),
                "translations": [f"VI:{text}" for text in texts],
            })

        segments = [
            {"start": 0, "end": 1, "text": "你好", "speaker": "SPEAKER_00"},
            {"start": 1, "end": 2, "text": "再见", "speaker": "SPEAKER_01"},
        ]
        with patch.dict(os.environ, {"CAPCAP_TRANSLATION_PRESET_ID": "general_default"}), \
             LocalServer(responder) as server:
            supporter, _ = make_supporter(server.endpoint)
            with patch.object(supporter_ai, "supporter_client", return_value=supporter):
                result = TranslationOrchestrator().translate_segments(
                    segments=segments,
                    src_lang="zh-Hans",
                    target_lang="vi",
                    override_provider="supporter_ai",
                    style_instruction="Punchy dialogue",
                    context_guidance="__SKIP__",
                    use_speaker_tags=False,
                )
            self.assertTrue(result.success, result.errors)
            self.assertEqual(len(server.requests), 1)
            body = server.requests[0]["json"]
            self.assertNotIn("context", body)
            self.assertIn("Punchy dialogue", body["style"])
            self.assertNotIn("SPEAKER_00", body["style"])
            self.assertNotIn("Return EXACTLY numbered lines", body["style"])
            self.assertEqual(body["texts"], ["你好", "再见"])

    def test_supporter_prepare_workflow_reuses_saved_manual_context_and_series_without_ai_analysis(self):
        from services.character_workspace import save_workspace, source_signature
        from services.project_service import ProjectService
        from workflows.prepare_workflow import PrepareWorkflow

        cues = [
            {"text": "你好", "start": 0.0, "end": 0.5, "speaker": "SPEAKER_00"},
            {"text": "再见", "start": 0.5, "end": 1.0, "speaker": "SPEAKER_01"},
        ]
        with tempfile.TemporaryDirectory() as folder:
            workflow = PrepareWorkflow(folder)
            video = Path(folder) / "episode.mp4"
            video.touch()
            state = workflow.project_service.ensure_project(str(video))
            ProjectService.save_dialogue_context(
                state.project_root, "Manual context: SPEAKER_00 calls SPEAKER_01 anh, self em."
            )
            with patch.dict(os.environ, {
                "CAPCAP_RUNTIME_PROFILE": "local",
                "OPENAI_PROVIDER": "supporter_ai",
                "CAPCAP_AUTO_TRANSLATION_CONTEXT": "0",
            }), \
                 patch("workflows.prepare_workflow.ResourceDownloadService.validate_pipeline_runtime", return_value=[]), \
                 patch("workflows.prepare_workflow.ResourceDownloadService.validate_ocr_runtime", return_value=[]), \
                 patch("workflows.prepare_workflow.subprocess.run"), \
                 patch.object(workflow.engine_runtime, "transcribe_video_ocr", return_value=cues), \
                 patch.object(workflow.engine_runtime, "translate_segments", return_value=cues) as translate, \
                 patch("services.character_workspace.analyze_characters") as analyze:
                workflow.run(
                    str(video), source_language="zh-Hans", target_language="vi",
                    transcription_engine="ocr", reuse_saved_analysis=True,
                )
                analyze.assert_not_called()
                self.assertIn(
                    "Manual context: SPEAKER_00 calls SPEAKER_01 anh, self em.",
                    translate.call_args.kwargs["context_guidance"],
                )

            series_workspace = {
                "context": "Manual reviewed context",
                "profiles": {
                    "SPEAKER_00": {
                        "name": "Triệu Tịch", "gender": "female", "role": "student",
                        "description": "female lead",
                        "relations": {
                            "SPEAKER_01": {"self": "em", "address": "anh", "relationship": "senior-junior"},
                        },
                    },
                    "SPEAKER_01": {"name": "Lâm Thiên", "gender": "male", "role": "senior",
                                   "description": "male lead", "relations": {}},
                },
                "series_memory": {
                    "id": "series-1", "name": "Series", "revision": 1,
                    "guidance": "学长 -> đàn anh",
                    "source_signature": source_signature(cues, "zh-Hans", "vi"),
                    "target_language": "vi", "shared_only": False,
                },
                "source_signature": source_signature(cues, "zh-Hans", "vi"),
                "stale": False,
            }
            save_workspace(state.project_root, series_workspace)
            with patch.dict(os.environ, {
                "CAPCAP_RUNTIME_PROFILE": "local",
                "OPENAI_PROVIDER": "supporter_ai",
                "CAPCAP_AUTO_TRANSLATION_CONTEXT": "0",
            }), \
                 patch("workflows.prepare_workflow.ResourceDownloadService.validate_pipeline_runtime", return_value=[]), \
                 patch("workflows.prepare_workflow.ResourceDownloadService.validate_ocr_runtime", return_value=[]), \
                 patch("workflows.prepare_workflow.subprocess.run"), \
                 patch.object(workflow.engine_runtime, "transcribe_video_ocr", return_value=cues), \
                 patch.object(workflow.engine_runtime, "translate_segments", return_value=cues) as translate, \
                 patch("services.character_workspace.analyze_characters") as analyze:
                workflow.run(
                    str(video), source_language="zh-Hans", target_language="vi",
                    transcription_engine="ocr", analyze_dialogue_context=True,
                )
                analyze.assert_not_called()
                context = translate.call_args.kwargs["context_guidance"]
                self.assertIn("Manual reviewed context", context)
                self.assertIn("学长 -> đàn anh", context)
                self.assertIn("self=em, address=anh", context)

    def test_secondary_rendered_preset_prompt_is_sanitized_and_keeps_address_rules(self):
        from app.subtitle_presentation import build_secondary

        requests = []

        def responder(handler, request):
            requests.append(request)
            texts = request["json"]["texts"]
            json_response(handler, 200, {
                "ok": True,
                "quota": quota_payload(),
                "translations": [f"VI:{text}" for text in texts],
            })

        segments = [{"start": 0, "end": 1, "text": "你好"}]

        class EngineAdapter:
            def __init__(self, orch):
                self.orch = orch

            def translate_segments(self, rows, **kwargs):
                result = self.orch.translate_segments(segments=rows, **kwargs)
                if not result.success:
                    raise RuntimeError("; ".join(result.errors))
                return result.segments

        with LocalServer(responder) as server:
            supporter, _ = make_supporter(server.endpoint)
            with patch.object(supporter_ai, "supporter_client", return_value=supporter):
                built = build_secondary(
                    {
                        "mode": "bilingual",
                        "source": "translate",
                        "language": "vi",
                        "secondary_preset_id": "zh_short_drama",
                        "secondary_prompt": "",
                    },
                    segments,
                    engine=EngineAdapter(TranslationOrchestrator()),
                    source_language="zh",
                    translator_ai=True,
                    translation_options={"override_provider": "supporter_ai"},
                )
            self.assertEqual(built["secondary_segments"][0]["text"], "VI:你好")
            self.assertEqual(len(requests), 1)
            style = requests[0]["json"].get("style", "")
            self.assertIn("anh - em", style)
            self.assertIn("Mandatory Expressive Address", style)
            self.assertNotIn("Return EXACTLY numbered lines", style)
            self.assertNotIn("Format: N. translated text", style)
            self.assertNotIn("{{context_guidance}}", style)

    def test_prepare_workflow_supporter_relaxations_stay_limited_and_reject_stale_context(self):
        from services.character_workspace import save_workspace, source_signature
        from services.project_service import ProjectService
        from workflows.prepare_workflow import PrepareWorkflow

        cues = [
            {"text": "你好", "start": 0.0, "end": 0.5, "speaker": "SPEAKER_00"},
            {"text": "再见", "start": 0.5, "end": 1.0, "speaker": "SPEAKER_01"},
        ]

        def run_case(provider, *, analyze=None, reuse=False, setup=None):
            with tempfile.TemporaryDirectory() as folder:
                workflow = PrepareWorkflow(folder)
                video = Path(folder) / "episode.mp4"
                video.touch()
                state = workflow.project_service.ensure_project(str(video))
                if setup:
                    setup(state.project_root)
                with patch.dict(os.environ, {
                    "CAPCAP_RUNTIME_PROFILE": "local",
                    "OPENAI_PROVIDER": provider,
                    "CAPCAP_AUTO_TRANSLATION_CONTEXT": "0",
                }), \
                     patch("workflows.prepare_workflow.ResourceDownloadService.validate_pipeline_runtime", return_value=[]), \
                     patch("workflows.prepare_workflow.ResourceDownloadService.validate_ocr_runtime", return_value=[]), \
                     patch("workflows.prepare_workflow.subprocess.run"), \
                     patch.object(workflow.engine_runtime, "transcribe_video_ocr", return_value=cues), \
                     patch.object(workflow.engine_runtime, "translate_segments", return_value=cues) as translate:
                    workflow.run(
                        str(video), source_language="zh-Hans", target_language="vi",
                        transcription_engine="ocr", reuse_saved_analysis=reuse,
                        analyze_dialogue_context=analyze,
                    )
                    return translate.call_args.kwargs["context_guidance"]

        def manual_only(root):
            ProjectService.save_dialogue_context(root, "Manual context without signature")

        def valid_workspace(root):
            save_workspace(root, {
                "context": "Saved analyzed context",
                "profiles": {},
                "source_signature": source_signature(cues, "zh-Hans", "vi"),
                "stale": False,
            })

        def stale_workspace(root):
            save_workspace(root, {
                "context": "Stale saved context",
                "profiles": {},
                "source_signature": source_signature(cues, "zh-Hans", "vi"),
                "stale": True,
            })

        # Non-supporter reuse still requires a matching source_signature.
        self.assertEqual(
            run_case("google_ai_studio", reuse=True, setup=manual_only), "__SKIP__"
        )
        # Non-supporter analyze=None still returns "" without using saved context.
        self.assertEqual(
            run_case("google_ai_studio", analyze=None, setup=valid_workspace), ""
        )
        # Supporter must reject stale workspace context in both new paths.
        self.assertEqual(
            run_case("supporter_ai", reuse=True, setup=stale_workspace), "__SKIP__"
        )
        self.assertEqual(
            run_case("supporter_ai", analyze=None, setup=stale_workspace), ""
        )

    def test_queue_environment_restores_translation_provider(self):
        from app.services.processing_queue import ENV_KEYS, restore_profile_environment
        self.assertIn("OPENAI_PROVIDER", ENV_KEYS)
        self.assertIn("AI_POLISHER_PROVIDER", ENV_KEYS)
        with patch.dict(os.environ, {}, clear=False):
            restore_profile_environment({"environment": {
                "OPENAI_PROVIDER": "supporter_ai",
                "AI_POLISHER_PROVIDER": "supporter_ai",
            }})
            self.assertEqual(os.environ["OPENAI_PROVIDER"], "supporter_ai")
            self.assertEqual(os.environ["AI_POLISHER_PROVIDER"], "supporter_ai")

    def test_in_flight_request_is_aborted_quickly_when_is_canceled_becomes_true(self):
        import time

        started = threading.Event()
        release = threading.Event()
        canceled = threading.Event()

        def slow_responder(handler, request):
            started.set()
            release.wait(10.0)
            try:
                json_response(handler, 200, {
                    "ok": True,
                    "quota": quota_payload(),
                    "translations": ["VI:hello"],
                })
            except OSError:
                pass

        with LocalServer(slow_responder) as server:
            supporter, _ = make_supporter(server.endpoint)
            client = supporter_ai.SupporterTranslationClient(supporter)
            outcome = {}

            def run():
                start = time.monotonic()
                try:
                    client.translate(
                        source_lang="en",
                        target_lang="vi",
                        texts=["hello"],
                        is_canceled=canceled.is_set,
                    )
                except BaseException as exc:
                    outcome["error"] = exc
                finally:
                    outcome["elapsed"] = time.monotonic() - start

            thread = threading.Thread(target=run, daemon=True)
            thread.start()
            try:
                self.assertTrue(started.wait(4.0))
                time.sleep(0.05)
                canceled.set()
                thread.join(timeout=2.0)
                self.assertFalse(thread.is_alive(), "is_canceled did not abort slow request in time")
                self.assertIsInstance(outcome.get("error"), InterruptedError)
                self.assertLess(outcome["elapsed"], 2.0)
            finally:
                release.set()
                thread.join(timeout=2.0)


if __name__ == "__main__":
    unittest.main()
