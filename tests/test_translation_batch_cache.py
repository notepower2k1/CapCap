"""Persistent translation checkpoints with local, deterministic AI substitutes."""
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[1]
for directory in (ROOT, ROOT / "app"):
    if str(directory) not in sys.path:
        sys.path.insert(0, str(directory))

from app.translation.context_updates import BatchLines
from app.translation.orchestrator import TranslationOrchestrator
from app.translation.prompt_context import translation_prompt_scope
from app.translation.providers.browser_bridge_provider import BrowserBridgePolisherProvider, BrowserBridgeServer


class LocalAI:
    provider_id = "browser_ai"
    model_name = "model-a"
    platform = "chatgpt"
    supports_context_updates = False

    def __init__(self, fail_at=None):
        self.calls = []
        self.cached = []
        self.fail_at = fail_at

    def is_configured(self):
        return True

    def begin_batch_requests(self):
        pass

    def finish_session(self):
        pass

    def record_cached_batch(self, **kwargs):
        self.cached.append(kwargs)

    def polish_batch(self, **kwargs):
        self.calls.append(kwargs)
        source = kwargs["source_texts"]
        if source[0] == self.fail_at:
            raise InterruptedError("simulated interruption")
        tracker = getattr(self, "context_revisions", None)
        if tracker is not None:
            tracker.snapshot(kwargs["batch_number"], kwargs["start_offset"], source, kwargs["source_speakers"])
        return [f"translated-{text}" for text in source], [], self.provider_id


class TranslationBatchCacheTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.segments = [dict(start=i, end=i + 1, text=f"source-{i}", speaker="SPEAKER_00") for i in range(6)]
        self.environment = patch.dict(os.environ, {"CAPCAP_AUTO_TRANSLATION_CONTEXT": "0",
            "CAPCAP_BROWSER_AI_WORKERS": "1", "CAPCAP_TRANSLATION_PARALLEL_BATCHES": "0"})
        self.environment.start()
        self.addCleanup(self.environment.stop)

    def run_translation(self, ai, *, callback=None, parallel=False, **options):
        orch = TranslationOrchestrator()
        orch.google_web.translate_batch = MagicMock(side_effect=lambda texts, **_: [f"google-{t}" for t in texts])
        arguments = dict(segments=self.segments, src_lang="en", target_lang="vi", project_root=self.folder.name)
        arguments.update(options)

        def batches(**kwargs):
            texts, speakers = kwargs["source_texts"], kwargs["source_speakers"]
            return [(texts[i:i + 2], None, 1024, speakers[i:i + 2] if speakers else None)
                    for i in range(0, len(texts), 2)], False

        with patch.object(orch, "_resolve_ai_provider", return_value=("browser_ai", ai)), \
             patch.object(orch, "_build_ai_batches", side_effect=batches), \
             patch("app.translation.orchestrator.time.sleep"), \
             patch.dict(os.environ, {"CAPCAP_BROWSER_AI_WORKERS": "4" if parallel else "1"}):
            result = orch.translate_segments(**arguments, batch_callback=callback)
        return result, orch

    def checkpoints(self):
        return list((Path(self.folder.name) / "translation" / "batch_cache").glob("*/*.json"))

    def test_restart_only_requests_unfinished_batches_and_replays_callbacks(self):
        first = LocalAI(fail_at="source-2")
        result, orch = self.run_translation(first)
        self.assertFalse(result.success)
        orch.google_web.translate_batch.assert_not_called()
        self.assertEqual(len(self.checkpoints()), 1)

        resumed, updates = LocalAI(), []
        result, _ = self.run_translation(resumed, callback=lambda start, rows: updates.append((start, rows)))
        self.assertTrue(result.success)
        self.assertEqual([call["source_texts"][0] for call in resumed.calls], ["source-2", "source-4"])
        self.assertEqual([start for start, _ in updates], [0, 2, 4])
        self.assertIn("translated-source-1", resumed.calls[0]["context_guidance"])
        self.assertEqual([row["text"] for row in result.segments], [f"translated-source-{i}" for i in range(6)])
        cached = LocalAI()
        again, _ = self.run_translation(cached)
        self.assertTrue(again.success)
        self.assertEqual(cached.calls, [])
        self.assertEqual(sum(item["count"] for item in cached.cached), 6)

    def test_cache_uses_current_timestamps_instead_of_restoring_old_timeline(self):
        self.run_translation(LocalAI())
        moved = [dict(row, start=row["start"] + 10, end=row["end"] + 10) for row in self.segments]
        ai = LocalAI()
        result, _ = self.run_translation(ai, segments=moved)
        self.assertEqual(ai.calls, [])
        self.assertEqual([row["start"] for row in result.segments], list(range(10, 16)))

    def test_changes_invalidate_saved_batches(self):
        changes = [dict(target_lang="ja"), dict(src_lang="zh"), dict(style_instruction="formal"),
                   dict(custom_system_prompt="different instructions"), dict(context_guidance="new addressing rules"),
                   dict(use_speaker_tags=False), dict(segments=[dict(row, text=row["text"] + " edited") for row in self.segments])]
        for options in changes:
            with self.subTest(options=options), tempfile.TemporaryDirectory() as root:
                self.run_translation(LocalAI(fail_at="source-2"), project_root=root)
                ai = LocalAI()
                self.run_translation(ai, project_root=root, **options)
                self.assertEqual(len(ai.calls), 3)

    def test_provider_platform_model_and_preset_are_isolated(self):
        for change in ("platform", "model", "preset", "templates"):
            with self.subTest(change=change), tempfile.TemporaryDirectory() as root:
                with translation_prompt_scope("general_default"):
                    self.run_translation(LocalAI(fail_at="source-2"), project_root=root)
                ai = LocalAI()
                if change == "platform":
                    ai.platform = "gemini"
                if change == "model":
                    ai.model_name = "model-b"
                with translation_prompt_scope("another-preset" if change == "preset" else "general_default"):
                    if change == "templates":
                        with patch("app.translation.batch_cache.translation_settings", return_value={"templates": "changed"}):
                            self.run_translation(ai, project_root=root)
                    else:
                        self.run_translation(ai, project_root=root)
                self.assertEqual(len(ai.calls), 3)

    def test_saved_auto_context_is_reused_before_resuming_translation(self):
        contexts = []
        with patch.dict(os.environ, {"CAPCAP_AUTO_TRANSLATION_CONTEXT": "1"}), \
             patch("app.translation.orchestrator.learn_dialogue_context", return_value="stable learned context") as learn:
            self.run_translation(LocalAI(fail_at="source-2"), dialogue_context_callback=contexts.append)
            resumed = LocalAI()
            self.run_translation(resumed, dialogue_context_callback=contexts.append)
        learn.assert_called_once()
        self.assertEqual(contexts, ["stable learned context"] * 2)
        self.assertEqual(len(resumed.calls), 2)

    def test_parallel_checkpoint_survives_failure_in_an_earlier_batch(self):
        saved = threading.Event()

        class OutOfOrderAI(LocalAI):
            def polish_batch(self, **kwargs):
                text = kwargs["source_texts"][0]
                if text in ("source-0", "source-4"):
                    if not saved.wait(3):
                        raise AssertionError("later batch was not checkpointed")
                    raise InterruptedError("interrupted earlier batch")
                return super().polish_batch(**kwargs)

        result, _ = self.run_translation(OutOfOrderAI(), parallel=True,
                                         callback=lambda start, _: saved.set() if start == 2 else None)
        self.assertFalse(result.success)
        self.assertTrue(saved.is_set())
        ai = LocalAI()
        result, _ = self.run_translation(ai, parallel=True)
        self.assertTrue(result.success)
        self.assertEqual(sorted(call["source_texts"][0] for call in ai.calls), ["source-0", "source-4"])
        self.assertEqual([row["text"] for row in result.segments], [f"translated-source-{i}" for i in range(6)])

    def test_parallel_writes_remain_readable_and_all_batches_can_be_reused(self):
        rows = [dict(start=i, end=i + 1, text=f"source-{i}") for i in range(32)]
        first, _ = self.run_translation(LocalAI(), parallel=True, segments=rows)
        self.assertTrue(first.success)
        self.assertEqual(len(self.checkpoints()), 16)
        for path in self.checkpoints():
            self.assertEqual(len(json.loads(path.read_text(encoding="utf-8"))["payload"]["lines"]), 2)
        ai = LocalAI()
        result, _ = self.run_translation(ai, parallel=True, segments=rows)
        self.assertTrue(result.success)
        self.assertEqual(ai.calls, [])
        self.assertEqual(result.segments, first.segments)

    def test_malformed_reply_and_google_fallback_are_not_cached_as_ai(self):
        class MalformedAI(LocalAI):
            def polish_batch(self, **kwargs):
                if kwargs["source_texts"][0] == "source-2":
                    return ["missing cue"], [], self.provider_id
                return super().polish_batch(**kwargs)

        result, _ = self.run_translation(MalformedAI())
        self.assertTrue(result.used_fallback)
        self.assertEqual(len(self.checkpoints()), 1)
        ai = LocalAI()
        result, _ = self.run_translation(ai)
        self.assertTrue(result.success)
        self.assertEqual([call["source_texts"][0] for call in ai.calls], ["source-2", "source-4"])
        self.assertTrue(all(row["provider"] == "browser_ai" for row in result.segments))

    def test_corrupt_or_modified_cache_only_regenerates_affected_batch(self):
        for kind in ("truncated", "checksum"):
            with self.subTest(kind=kind), tempfile.TemporaryDirectory() as root:
                self.run_translation(LocalAI(), project_root=root)
                path = next((Path(root) / "translation" / "batch_cache").glob("*/*.json"))
                saved = json.loads(path.read_text(encoding="utf-8"))
                original_text = saved["payload"]["lines"][0].removeprefix("translated-")
                if kind == "truncated":
                    path.write_text('{"payload":', encoding="utf-8")
                else:
                    saved["payload"]["lines"][0] = "modified without matching checksum"
                    path.write_text(json.dumps(saved), encoding="utf-8")
                ai = LocalAI()
                result, _ = self.run_translation(ai, project_root=root)
                self.assertTrue(result.success)
                self.assertEqual([call["source_texts"][0] for call in ai.calls], [original_text])

    def test_cache_write_failure_does_not_trigger_translation_fallback(self):
        with patch("services.project_service.ProjectService._write_json_atomically", side_effect=OSError("disk full")):
            result, orch = self.run_translation(LocalAI())
        self.assertTrue(result.success)
        orch.google_web.translate_batch.assert_not_called()
        self.assertEqual(self.checkpoints(), [])

    def test_secondary_cache_storage_does_not_write_primary_context_workspace(self):
        for _ in range(2):
            ai = LocalAI()
            ai.supports_context_updates = True
            result, _ = self.run_translation(ai, project_root="", cache_root=self.folder.name,
                                              context_guidance="read-only shared character guidance")
            self.assertTrue(result.success)
            self.assertEqual(ai.context_revisions.root, "")
        self.assertEqual(ai.calls, [])
        self.assertFalse((Path(self.folder.name) / "analysis" / "characters.json").exists())
        self.assertFalse((Path(self.folder.name) / "analysis" / "translation_context.json").exists())

    def test_context_updates_replay_without_losing_original_version_or_review_flags(self):
        class TrackingAI(LocalAI):
            supports_context_updates = True

            def polish_batch(self, **kwargs):
                lines, warnings, provider = super().polish_batch(**kwargs)
                lines = BatchLines(lines)
                lines.context_updates = ([dict(kind="profile", field="role", value="student", speaker="SPEAKER_00",
                    evidence=[dict(cue=1, quote=kwargs["source_texts"][0])])] if kwargs["batch_number"] == 1 else [])
                lines.context_error = ""
                return lines, warnings, provider

        self.run_translation(TrackingAI(fail_at="source-2"), context_guidance="original context")
        original_workspace = json.loads((Path(self.folder.name) / "analysis" / "characters.json").read_text(encoding="utf-8"))
        self.assertEqual(original_workspace["context_version"], 1)
        resumed = TrackingAI()
        result, _ = self.run_translation(resumed, context_guidance="original context")
        self.assertTrue(result.success)
        self.assertEqual(len(resumed.calls), 2)
        tracker = resumed.context_revisions
        self.assertEqual(len(tracker.history), 1)
        self.assertIn("student", tracker.history[0]["text"])
        self.assertEqual(tracker.sent[1]["version"], 0)
        self.assertIn(0, tracker.affected)
        self.assertEqual(tracker.version, 1)

    def test_browser_progress_counts_cached_and_fresh_batches_together(self):
        server = BrowserBridgeServer(port=0)
        self.addCleanup(server.server_close)
        ai = BrowserBridgePolisherProvider(platform="chatgpt", bridge_server=server)
        ai.parallel_batches = True
        ai.begin_batch_requests()
        ai.record_cached_batch(batch_number=2, total_batches=3, start_offset=2, count=2, total_cues=6)
        self.assertEqual(server.get_sync_state()["completed_cues"], 2)
        with patch.object(ai, "_execute_prompt_on_browser", return_value="1. translated-a\n2. translated-b"):
            ai.polish_batch(source_texts=["a", "b"], src_lang="en", target_lang="vi",
                batch_number=1, total_batches=3, start_offset=0, total_cues=6)
        self.assertEqual(server.get_sync_state()["completed_cues"], 4)

    def test_prepare_workflow_resumes_and_invalidates_final_cache_when_prompt_changes(self):
        from workflows.prepare_workflow import PrepareWorkflow
        from translation.errors import TranslationError
        from translation.orchestrator import TranslationOrchestrator as RuntimeOrchestrator

        video = Path(self.folder.name) / "source.mp4"
        video.touch()
        ai = LocalAI(fail_at="source-2")
        workflow = PrepareWorkflow(self.folder.name)

        def batches(**kwargs):
            texts, speakers = kwargs["source_texts"], kwargs["source_speakers"]
            return [(texts[i:i + 2], None, 1024, speakers[i:i + 2] if speakers else None)
                    for i in range(0, len(texts), 2)], False

        options = dict(source_language="en", transcription_engine="ocr", analyze_dialogue_context=False)
        with patch.dict(os.environ, {"OPENAI_PROVIDER": "browser_ai", "CAPCAP_RUNTIME_PROFILE": "local"}), \
             patch("workflows.prepare_workflow.ResourceDownloadService.validate_pipeline_runtime", return_value=[]), \
             patch("workflows.prepare_workflow.ResourceDownloadService.validate_ocr_runtime", return_value=[]), \
             patch("workflows.prepare_workflow.subprocess.run"), \
             patch.object(workflow.engine_runtime, "transcribe_video_ocr", return_value=self.segments), \
             patch.object(RuntimeOrchestrator, "_resolve_ai_provider", return_value=("browser_ai", ai)), \
             patch.object(RuntimeOrchestrator, "_build_ai_batches", side_effect=batches), \
             patch("translation.orchestrator.time.sleep"):
            with self.assertRaises(TranslationError):
                workflow.run(str(video), **options)
            ai.fail_at = None
            ai.calls.clear()
            state = workflow.run(str(video), **options)
            self.assertEqual([call["source_texts"][0] for call in ai.calls], ["source-2", "source-4"])
            self.assertTrue(Path(state.artifacts["translation_final"]).is_file())
            ai.calls.clear()
            workflow.run(str(video), **options)
            self.assertEqual(ai.calls, [])
            with translation_prompt_scope("different-preset"):
                workflow.run(str(video), **options)
            self.assertEqual(len(ai.calls), 3)

    def test_resume_remembers_ordered_recovery_instead_of_repeating_failed_full_request(self):
        class FullReplyTooShort(LocalAI):
            def polish_batch(self, **kwargs):
                if len(kwargs["source_texts"]) > 2:
                    self.calls.append(kwargs)
                    return ["incomplete full-context reply"], [], "openai"
                return super().polish_batch(**kwargs)

        def batches(**kwargs):
            texts, speakers = kwargs["source_texts"], kwargs["source_speakers"]
            if not kwargs.get("force_ordered"):
                return [(texts, None, 8192, speakers)], True
            return [(texts[i:i + 2], None, 1024, speakers[i:i + 2]) for i in range(0, len(texts), 2)], False

        def run(ai):
            orch = TranslationOrchestrator()
            with patch.object(orch, "_resolve_ai_provider", return_value=("openai", ai)), \
                 patch.object(orch, "_build_ai_batches", side_effect=batches), \
                 patch("app.translation.orchestrator.time.sleep"):
                return orch.translate_segments(segments=self.segments, src_lang="en", project_root=self.folder.name)

        first = FullReplyTooShort(fail_at="source-2")
        self.assertFalse(run(first).success)
        self.assertEqual(len(first.calls[0]["source_texts"]), 6)
        resumed = FullReplyTooShort()
        self.assertTrue(run(resumed).success)
        self.assertEqual([call["source_texts"][0] for call in resumed.calls], ["source-2", "source-4"])

    def test_translation_worker_progress_counts_unique_cues_for_out_of_order_batches(self):
        from ui.worker_adapters.processing_workers import TranslationWorker
        from translation.models import TranslationResult

        worker = TranslationWorker("", "", "en", "vi", True, provider="browser_ai", segments=self.segments)
        progress, finished = [], []
        worker.progress.connect(lambda count, total: progress.append((count, total)))
        worker.finished.connect(lambda *args: finished.append(args))
        orchestrator = MagicMock()

        def translate(**options):
            for offset in (4, 0, 4, 2):
                options["batch_callback"](offset, self.segments[offset:offset + 2])
            return TranslationResult(success=True, segments=self.segments, primary_provider="browser_ai")

        orchestrator.translate_segments.side_effect = translate
        orchestrator.result_to_srt.return_value = "translated SRT"
        with patch("translation.TranslationOrchestrator", return_value=orchestrator):
            worker.run()
        self.assertEqual(progress, [(2, 6), (4, 6), (4, 6), (6, 6)])
        self.assertEqual(finished, [("translated SRT", "", "")])


if __name__ == "__main__":
    unittest.main()
