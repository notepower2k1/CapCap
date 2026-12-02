import json
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from app.translation.errors import TranslationConfigError, TranslationValidationError
from app.translation.orchestrator import TranslationOrchestrator
from app.translation.subtitle_shortening import generate_subtitle_shortening


class SubtitleShorteningTests(unittest.TestCase):
    def source(self, count=2):
        return dict(context="speaker_1 calls speaker_2 chi; preserve this relationship.", cues=[
            dict(id=f"primary:{i}", role="primary", start=i*2., end=i*2.+1.,
                 text="This is a longer sentence.", speaker="speaker_1", language="en",
                 target_characters=15, neighbors=[dict(text="Nearby dialogue", speaker="speaker_2")])
            for i in range(count)])

    def generate(self, source, request, **kwargs):
        return generate_subtitle_shortening(source, request, progress=kwargs.get("progress", lambda *_: None),
                                            is_canceled=kwargs.get("is_canceled", lambda: False))

    def test_fenced_json_reordered_ids_and_approved_context(self):
        source = self.source()
        request = Mock(return_value='```json\n{"rewrites":[{"id":"primary:1","text":"A sentence."},'
                                    '{"id":"primary:0","text":"A short sentence."}]}\n```')
        result = self.generate(source, request)
        self.assertEqual(result, {"primary:0": "A short sentence.", "primary:1": "A sentence."})
        payload = json.loads(request.call_args.kwargs["user_msg"])
        self.assertNotIn("approved_context", payload)
        self.assertIn(source["context"], request.call_args.kwargs["system_msg"])
        self.assertEqual(payload["cues"], source["cues"])
        self.assertIn("rewrites", payload["response_schema"])
        self.assertIn("Do not translate", request.call_args.kwargs["system_msg"])

    def test_bad_format_retries_once_without_returning_partial_results(self):
        request = Mock(side_effect=["not json", '{"rewrites":[{"id":"primary:0","text":"A sentence."}]}'])
        result = self.generate(self.source(1), request)
        self.assertEqual(result, {"primary:0": "A sentence."})
        self.assertEqual(request.call_count, 2)

    def test_incomplete_duplicate_unexpected_empty_and_longer_proposals_are_rejected(self):
        invalid = [[], [dict(id="other", text="Short")], [dict(id="primary:0", text="")],
                   [dict(id="primary:0", text="This answer is even longer than the original sentence by quite a lot.")],
                   [dict(id="primary:0", text="One"), dict(id="primary:0", text="Two")]]
        for rows in invalid:
            with self.subTest(rows=rows):
                request = Mock(return_value=json.dumps(dict(rewrites=rows)))
                with self.assertRaises(TranslationValidationError):
                    self.generate(self.source(2 if len(rows) == 2 else 1), request)
                self.assertEqual(request.call_count, 2)

    def test_bounded_batches_keep_all_ids_and_report_progress(self):
        progress, calls, shared_prompts = [], [], []
        def request(**kwargs):
            data = json.loads(kwargs["user_msg"])
            calls.append(data)
            shared_prompts.append(kwargs["system_msg"])
            return json.dumps(dict(rewrites=[dict(id=cue["id"], text="A sentence.") for cue in data["cues"]]))
        result = self.generate(self.source(25), request, progress=lambda *args: progress.append(args))
        self.assertEqual(len(result), 25)
        self.assertEqual([len(call["cues"]) for call in calls], [20, 5])
        self.assertEqual(progress[-1], ("shorten", 25, 25))
        self.assertTrue(all("approved_context" not in call for call in calls))
        self.assertEqual(len(set(shared_prompts)), 1)
        self.assertIn(self.source()["context"], shared_prompts[0])

    def test_cancel_before_request_and_after_response_never_returns_proposals(self):
        request = Mock()
        with self.assertRaises(InterruptedError):
            self.generate(self.source(), request, is_canceled=lambda: True)
        request.assert_not_called()
        canceled = False
        def reply(**kwargs):
            nonlocal canceled
            canceled = True
            return '{"rewrites":[{"id":"primary:0","text":"Short"}]}'
        with self.assertRaises(InterruptedError):
            self.generate(self.source(1), reply, is_canceled=lambda: canceled)

    def test_completed_batches_are_published_before_a_later_request_fails(self):
        saved = []
        def request(**kwargs):
            data = json.loads(kwargs["user_msg"])
            if data["cues"][0]["id"] == "primary:20":
                raise ConnectionError("Send button unavailable")
            return json.dumps(dict(rewrites=[dict(id=cue["id"], text="Short.") for cue in data["cues"]]))
        with self.assertRaises(ConnectionError):
            generate_subtitle_shortening(self.source(25), request, progress=lambda *_: None,
                is_canceled=lambda: False, batch_callback=saved.append)
        self.assertEqual(len(saved), 1)
        self.assertEqual(len(saved[0]), 20)

    def test_selected_ai_provider_is_used_and_google_does_not_fallback(self):
        request = Mock(return_value='{"rewrites":[{"id":"primary:0","text":"Short"}]}')
        provider = SimpleNamespace(is_configured=lambda: True, generate_text=request)
        orchestrator = TranslationOrchestrator()
        with patch.object(orchestrator, "_resolve_ai_provider", return_value=("openai", provider)) as resolve:
            result = orchestrator.shorten_subtitles(self.source(1), override_provider="openai",
                progress=lambda *_: None, is_canceled=lambda: False)
            resolve.assert_called_once_with("openai")
            self.assertEqual(result, {"primary:0": "Short"})
            with self.assertRaises(TranslationConfigError):
                orchestrator.shorten_subtitles(self.source(1), override_provider="google",
                    progress=lambda *_: None, is_canceled=lambda: False)
