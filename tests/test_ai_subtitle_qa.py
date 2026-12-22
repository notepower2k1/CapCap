"""Unit and offscreen Qt tests for AI subtitle content QA."""
from copy import deepcopy
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
for directory in (ROOT, ROOT / "app", ROOT / "ui"):
    if str(directory) not in sys.path:
        sys.path.insert(0, str(directory))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QObject, Qt
from PySide6.QtWidgets import QApplication, QWidget

from app.services.project_service import ProjectService
from translation.ai_subtitle_qa import QA_ISSUE_TYPES, _parse_qa_reply, run_ai_subtitle_qa
from translation.errors import TranslationConfigError, TranslationValidationError
from translation.orchestrator import TranslationOrchestrator
from ui.controllers.ai_subtitle_qa_controller import AiSubtitleQaController


class AiSubtitleQaTests(unittest.TestCase):
    @staticmethod
    def source(count=2):
        return dict(
            cues=[
                dict(
                    id=f"cue:{i}",
                    index=i,
                    start=float(i * 2),
                    end=float(i * 2 + 1.5),
                    speaker="SPEAKER_00",
                    original=f"原文 {i}",
                    translated=f"Bản dịch {i}",
                )
                for i in range(count)
            ],
            context="SPEAKER_00 addresses the listener as 'em'.",
            source_language="zh-Hans",
            target_language="vi",
            check_translation=True,
            check_transcript=True,
        )

    def test_ai_qa_prompt_and_batching_with_context_before_and_clean_batch(self):
        source = self.source(35)
        calls, callbacks, progress = [], [], []

        def generate_text(**kwargs):
            payload = json.loads(kwargs["user_msg"])
            calls.append((kwargs, payload))
            if payload["cues"][0]["id"] == "cue:0":
                return json.dumps(
                    {
                        "findings": [
                            dict(
                                id="cue:5",
                                issue_type="pronoun",
                                severity="high",
                                reason="Sai cách xưng hô.",
                                suggested_text="Em đi đâu?",
                            )
                        ]
                    },
                    ensure_ascii=False,
                )
            return '{"findings": []}'

        result = run_ai_subtitle_qa(
            source,
            generate_text,
            progress=lambda *args: progress.append(args),
            is_canceled=lambda: False,
            batch_callback=lambda findings, processed: callbacks.append(
                (deepcopy(findings), list(processed))
            ),
        )

        self.assertEqual(len(calls), 2)
        first_kwargs, first_payload = calls[0]
        second_kwargs, second_payload = calls[1]
        self.assertEqual(len(first_payload["cues"]), 30)
        self.assertEqual(len(second_payload["cues"]), 5)
        self.assertEqual(
            [cue["id"] for cue in second_payload["cues"]],
            [f"cue:{i}" for i in range(30, 35)],
        )
        self.assertNotIn("context_before", first_payload)
        self.assertEqual(
            [cue["id"] for cue in second_payload["context_before"]],
            ["cue:28", "cue:29"],
        )
        for context_cue in second_payload["context_before"]:
            self.assertNotIn("index", context_cue)
            self.assertNotIn("start", context_cue)
            self.assertNotIn("end", context_cue)
            self.assertTrue(
                set(context_cue) <= {"id", "speaker", "original", "translated"}
            )
        self.assertIn(source["context"], first_kwargs["system_msg"])
        self.assertIn("approved_context", first_kwargs["system_msg"])
        for issue_key in ("pronoun", "mistranslation", "terminology", "transcript_suspect", "unnatural"):
            self.assertIn(issue_key, first_kwargs["system_msg"])
        self.assertEqual(
            first_payload["response_schema"]["findings"][0]["issue_type"],
            "pronoun|mistranslation|terminology|transcript_suspect|unnatural",
        )
        self.assertEqual(second_kwargs["system_msg"], first_kwargs["system_msg"])
        self.assertNotIn("approved_context", first_payload)
        self.assertEqual(second_payload["cues"][0]["id"], "cue:30")
        self.assertEqual(first_kwargs["max_tokens"], 4000)

        self.assertEqual([finding["id"] for finding in result], ["cue:5"])
        self.assertEqual(result[0]["index"], 5)
        self.assertEqual(len(callbacks), 2)
        self.assertEqual([finding["id"] for finding in callbacks[0][0]], ["cue:5"])
        self.assertEqual(callbacks[0][1], [f"cue:{i}" for i in range(30)])
        self.assertEqual([finding["id"] for finding in callbacks[1][0]], ["cue:5"])
        self.assertEqual(callbacks[1][1], [f"cue:{i}" for i in range(35)])
        self.assertEqual(progress[-1], ("ai_qa", 35, 35))

        clean_callbacks = []
        clean_result = run_ai_subtitle_qa(
            source,
            lambda **_: '{"findings": []}',
            progress=lambda *_: None,
            is_canceled=lambda: False,
            batch_callback=lambda findings, processed: clean_callbacks.append(
                (list(findings), list(processed))
            ),
        )
        self.assertEqual(clean_result, [])
        self.assertEqual(len(clean_callbacks), 2)
        self.assertEqual(clean_callbacks[0][0], [])
        self.assertEqual(clean_callbacks[1][0], [])
        self.assertEqual(clean_callbacks[0][1], [f"cue:{i}" for i in range(30)])
        self.assertEqual(clean_callbacks[1][1], [f"cue:{i}" for i in range(35)])

    def test_ai_qa_parser_normalizes_issue_type_aliases(self):
        cues = self.source(2)["cues"]
        allowed = {"pronoun", "mistranslation", "terminology", "unnatural", "transcript_suspect"}
        reply = json.dumps(
            {
                "findings": [
                    dict(
                        id="cue:0",
                        issue_type="transcript",
                        severity="medium",
                        reason="ASR garbage",
                        suggested_text="",
                    ),
                    dict(
                        id="cue:1",
                        issue_type="translation",
                        severity="medium",
                        reason="Wrong meaning",
                        suggested_text="Fixed",
                    ),
                ]
            }
        )
        parsed = _parse_qa_reply(reply, cues, allowed)
        by_id = {finding["id"]: finding for finding in parsed}
        self.assertEqual(by_id["cue:0"]["issue_type"], "transcript_suspect")
        self.assertEqual(by_id["cue:1"]["issue_type"], "mistranslation")

    def test_ai_qa_parser_validates_dedupes_and_retries_once(self):
        source = self.source(2)
        replies = [
            "not json at all",
            json.dumps(
                {
                    "findings": [
                        dict(
                            id="cue:1",
                            issue_type="pronoun",
                            severity="medium",
                            reason="medium reason",
                            suggested_text="Old fix",
                        ),
                        dict(
                            id="cue:1",
                            issue_type="pronoun",
                            severity="high",
                            reason="high reason",
                            suggested_text="New fix",
                        ),
                        dict(
                            id="cue:99",
                            issue_type="mistranslation",
                            severity="high",
                            reason="unknown cue",
                            suggested_text="Unknown",
                        ),
                    ]
                },
                ensure_ascii=False,
            ),
        ]
        calls = []

        def generate_text(**kwargs):
            calls.append(kwargs)
            return replies[len(calls) - 1]

        result = run_ai_subtitle_qa(
            source,
            generate_text,
            progress=lambda *_: None,
            is_canceled=lambda: False,
        )
        self.assertEqual(len(calls), 2)
        self.assertIn("Return only the JSON object", calls[1]["user_msg"])
        self.assertNotIn("Return only the JSON object", calls[0]["user_msg"])
        self.assertEqual(
            result,
            [
                dict(
                    id="cue:1",
                    index=1,
                    issue_type="pronoun",
                    severity="high",
                    reason="high reason",
                    suggested_text="New fix",
                )
            ],
        )

        bad_calls = []

        def always_bad(**kwargs):
            bad_calls.append(kwargs)
            return "still not json"

        with self.assertRaises(TranslationValidationError):
            run_ai_subtitle_qa(
                source,
                always_bad,
                progress=lambda *_: None,
                is_canceled=lambda: False,
            )
        self.assertEqual(len(bad_calls), 2)

    def test_orchestrator_audit_subtitles_rejects_non_ai_and_reuses_conversation(self):
        source = self.source(1)
        orchestrator = TranslationOrchestrator()
        progress = lambda *_: None
        is_canceled = lambda: False

        for provider in ("google", "bing"):
            with self.subTest(provider=provider):
                with self.assertRaises(TranslationConfigError):
                    orchestrator.audit_subtitles(
                        source,
                        override_provider=provider,
                        progress=progress,
                        is_canceled=is_canceled,
                    )

        with patch.object(orchestrator, "_run_video_analysis", return_value=[]) as analysis:
            callback = lambda *_: None
            result = orchestrator.audit_subtitles(
                source,
                override_provider="openai",
                progress=progress,
                is_canceled=is_canceled,
                batch_callback=callback,
            )
            self.assertEqual(result, [])
            analysis.assert_called_once()
            args, kwargs = analysis.call_args
            self.assertIs(args[1], source)
            self.assertEqual(kwargs["json_reply_key"], "findings")
            self.assertIs(kwargs["reuse_conversation"], True)


class _StubSettings:
    def __init__(self, provider="openai"):
        self.provider = provider

    def value(self, key, default=None):
        return self.provider if key == "translation_provider" else default


class _StubShortening:
    def __init__(self, gui):
        self.gui = gui
        self.refresh_calls = []

    def _bank(self):
        return (
            "current_translated_segments"
            if self.gui.current_translated_segments
            else "current_segments"
        )

    def capture(self, roles):
        state = {}
        if "primary" in roles:
            bank = self._bank()
            state.update(
                bank=bank,
                primary=deepcopy(getattr(self.gui, bank)),
                split=deepcopy(getattr(self.gui, "_single_line_split_cache", None)),
            )
        return state

    def refresh(self, roles):
        self.refresh_calls.append(tuple(sorted(roles)))


class _StubGui(QWidget):
    def __init__(self, segments, translated):
        super().__init__()
        self.current_segments = segments
        self.current_translated_segments = translated
        self._single_line_split_cache = None
        self._pipeline_active = False
        self._preview_playing = False
        self.settings = _StubSettings("openai")
        self.undo_entries = []
        self.logs = []
        self.project_service = None

    def get_source_language_code(self):
        return "zh-Hans"

    def get_target_language_code(self):
        return "vi"

    def _preview_is_playing(self):
        return self._preview_playing

    def get_active_segments(self):
        return self.current_translated_segments or self.current_segments

    def _push_timeline_undo_entry(self, entry):
        self.undo_entries.append(entry)

    def log(self, message):
        self.logs.append(str(message))


class _StubReview(QObject):
    def __init__(self, gui, root):
        super().__init__()
        self.gui = gui
        self.root = str(root)
        self.message = ""
        self.shortening = _StubShortening(gui)
        self.navigated = []
        self.restart_count = 0

    def project_root(self):
        return self.root

    def navigate(self, issue):
        self.navigated.append(issue)

    def render_state(self):
        pass

    def restart_after_edit(self):
        self.restart_count += 1


class AiSubtitleQaDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.root = Path(self.folder.name) / "project"
        self.root.mkdir(parents=True, exist_ok=True)
        self.context = "SPEAKER_00 calls SPEAKER_01 'em'."
        ProjectService.save_dialogue_context(str(self.root), self.context)
        self.env = patch.dict(
            os.environ,
            {"OPENAI_PROVIDER": "", "AI_POLISHER_PROVIDER": ""},
            clear=False,
        )
        self.env.start()
        self.addCleanup(self.env.stop)

    def wait_until(self, predicate, timeout=8.0):
        deadline = time.monotonic() + timeout
        while not predicate() and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(0.005)
        self.app.processEvents()
        self.assertTrue(predicate(), "Timed out waiting for Qt state")

    def test_ai_qa_dialog_filter_edit_apply_cache_and_undo_redo(self):
        self.assertEqual(len(QA_ISSUE_TYPES), 5)
        original_translated = [
            dict(start=0.0, end=2.0, text="Cũ một", _wav_path="old1.wav", speaker="SPEAKER_00"),
            dict(
                start=2.0,
                end=4.0,
                text="Cũ hai",
                _wav_path="old2.wav",
                speaker="SPEAKER_01",
                metadata={"_wav_path": "old2.wav"},
            ),
        ]
        original_source = [
            dict(start=0.0, end=2.0, text="原文一"),
            dict(start=2.0, end=4.0, text="原文二"),
        ]
        before = deepcopy(original_translated)
        gui = _StubGui(original_source, original_translated)
        self.addCleanup(gui.deleteLater)
        review = _StubReview(gui, self.root)
        qa = AiSubtitleQaController(review)
        self.addCleanup(qa.clear)

        findings = [
            dict(
                id="cue:0",
                index=0,
                issue_type="pronoun",
                severity="high",
                reason="Sai cách xưng hô.",
                suggested_text="Em đi đâu?",
            ),
            dict(
                id="cue:1",
                index=1,
                issue_type="transcript_suspect",
                severity="medium",
                reason="Nghi ngờ lỗi phiên âm.",
                suggested_text="",
            ),
        ]
        audit_calls = []

        def fake_audit(source, **kwargs):
            audit_calls.append((deepcopy(source), kwargs))
            kwargs["progress"]("ai_qa", len(source["cues"]), len(source["cues"]))
            return deepcopy(findings)

        qa.open()
        self.assertIsNotNone(qa.dialog)
        self.assertEqual(qa.dialog.model.rowCount(), 0)

        with patch("translation.TranslationOrchestrator.audit_subtitles", side_effect=fake_audit):
            qa.dialog.run_btn.click()
            self.wait_until(lambda: qa.job is None and qa.dialog.model.rowCount() == 2)

        self.assertEqual(len(audit_calls), 1)
        source_sent, call_kwargs = audit_calls[0]
        self.assertEqual(source_sent["context"], self.context)
        self.assertEqual(source_sent["source_language"], "zh-Hans")
        self.assertEqual(source_sent["target_language"], "vi")
        self.assertEqual([cue["id"] for cue in source_sent["cues"]], ["cue:0", "cue:1"])
        self.assertEqual(source_sent["cues"][0]["original"], "原文一")
        self.assertEqual(source_sent["cues"][0]["translated"], "Cũ một")
        self.assertTrue(source_sent["check_translation"])
        self.assertTrue(source_sent["check_transcript"])
        self.assertTrue(callable(call_kwargs["batch_callback"]))
        self.assertTrue(callable(call_kwargs["is_canceled"]))
        self.assertEqual([finding["id"] for finding in qa.findings], ["cue:0", "cue:1"])

        cache_path = Path(self.root) / "analysis" / "ai_subtitle_qa.json"
        self.assertTrue(cache_path.is_file())
        cached = json.loads(cache_path.read_text(encoding="utf-8"))
        self.assertTrue(cached["complete"])
        self.assertEqual(cached["fingerprint"], qa.fingerprint_value)
        self.assertEqual(cached["processed_ids"], ["cue:0", "cue:1"])
        self.assertEqual([finding["id"] for finding in cached["findings"]], ["cue:0", "cue:1"])

        model = qa.dialog.model
        self.assertEqual(model.checked, {"cue:0"})
        medium_finding = next(
            finding for finding in model.findings if finding["issue_type"] == "transcript_suspect"
        )
        medium_row = model.findings.index(medium_finding)
        medium_index = model.index(medium_row, 0)
        self.assertFalse(model.is_applicable(medium_finding))
        self.assertFalse(bool(model.flags(medium_index) & Qt.ItemIsUserCheckable))
        self.assertFalse(model.setData(medium_index, Qt.Checked, Qt.CheckStateRole))
        self.assertNotIn("cue:1", model.checked)

        # Reopen reloads the saved analysis when cues and context are unchanged.
        qa.clear()
        qa.open()
        self.assertEqual(len(audit_calls), 1)
        self.assertEqual(qa.processed_ids, {"cue:0", "cue:1"})
        self.assertEqual([finding["id"] for finding in qa.findings], ["cue:0", "cue:1"])
        self.assertIsNone(qa.job)
        self.assertIsNone(qa.load_cache("stale-fingerprint"))
        self.assertNotEqual(
            qa.compute_fingerprint(
                qa.cues, "changed context", qa.source_language, qa.target_language
            ),
            qa.fingerprint_value,
        )

        dialog = qa.dialog
        model = dialog.model
        self.assertEqual(model.rowCount(), 2)
        self.assertEqual([finding["id"] for finding in model.findings], ["cue:0", "cue:1"])
        self.assertIn("2", dialog.status.text())
        self.assertEqual(model.checked, {"cue:0"})

        medium_finding = next(
            finding for finding in model.findings if finding["issue_type"] == "transcript_suspect"
        )
        medium_row = model.findings.index(medium_finding)
        medium_index = model.index(medium_row, 0)
        self.assertFalse(model.is_applicable(medium_finding))
        self.assertFalse(bool(model.flags(medium_index) & Qt.ItemIsUserCheckable))
        self.assertFalse(model.setData(medium_index, Qt.Checked, Qt.CheckStateRole))

        dialog.type_filter.setCurrentIndex(dialog.type_filter.findData("pronoun"))
        self.assertEqual(dialog.proxy.rowCount(), 1)
        self.assertEqual(dialog.proxy.index(0, 0).data(Qt.UserRole), "pronoun")
        dialog.type_filter.setCurrentIndex(dialog.type_filter.findData("transcript_suspect"))
        self.assertEqual(dialog.proxy.rowCount(), 1)
        self.assertEqual(dialog.proxy.index(0, 0).data(Qt.UserRole), "transcript_suspect")
        dialog.type_filter.setCurrentIndex(dialog.type_filter.findData("mistranslation"))
        self.assertEqual(dialog.proxy.rowCount(), 0)
        dialog.type_filter.setCurrentIndex(0)
        self.assertEqual(dialog.proxy.rowCount(), 2)

        medium_proxy = dialog.proxy.mapFromSource(model.index(medium_row, 0))
        self.assertTrue(medium_proxy.isValid())
        dialog.table.setCurrentIndex(medium_proxy)
        self.assertEqual(dialog.selected_finding()["id"], "cue:1")
        dialog.suggested_edit.setPlainText("Câu sửa cho câu hai.")
        self.assertEqual(model.effective_suggestion(medium_finding), "Câu sửa cho câu hai.")
        self.assertTrue(model.is_applicable(medium_finding))
        self.assertTrue(bool(model.flags(medium_index) & Qt.ItemIsUserCheckable))
        self.assertIn("cue:1", model.checked)
        self.assertTrue(dialog.apply_btn.isEnabled())

        qa.apply()
        after = deepcopy(gui.current_translated_segments)
        self.assertEqual(after[0]["text"], "Em đi đâu?")
        self.assertEqual(after[1]["text"], "Câu sửa cho câu hai.")
        self.assertEqual(after[0]["tts_text"], "Em đi đâu?")
        self.assertEqual(after[1]["tts_text"], "Câu sửa cho câu hai.")
        for row in after:
            self.assertTrue(row["_tts_dirty"])
            self.assertFalse(row["voice_edited"])
            self.assertNotIn("_wav_path", row)
        self.assertNotIn("_wav_path", after[1]["metadata"])
        self.assertEqual([(row["start"], row["end"]) for row in after], [(0.0, 2.0), (2.0, 4.0)])
        self.assertEqual(len(gui.undo_entries), 1)
        entry = gui.undo_entries[0]
        self.assertEqual(entry["type"], "ai_subtitle_qa")
        self.assertEqual(entry["root"], str(self.root))
        self.assertFalse(cache_path.exists())
        self.assertGreaterEqual(review.restart_count, 1)

        self.assertTrue(qa.apply_history(entry, use_after=False))
        self.assertEqual(gui.current_translated_segments, before)
        self.assertTrue(qa.apply_history(entry, use_after=True))
        self.assertEqual(gui.current_translated_segments, after)

    def test_ai_qa_apply_skips_locked_cues(self):
        original_source = [
            dict(start=0.0, end=2.0, text="原文一", speaker="SPEAKER_00"),
        ]
        original_translated = [
            dict(
                start=0.0,
                end=2.0,
                text="Cũ một",
                speaker="SPEAKER_00",
                locked=True,
                _wav_path="keep.wav",
            ),
        ]
        gui = _StubGui(original_source, original_translated)
        self.addCleanup(gui.deleteLater)
        review = _StubReview(gui, self.root)
        qa = AiSubtitleQaController(review)
        self.addCleanup(qa.clear)

        findings = [
            dict(
                id="cue:0",
                index=0,
                issue_type="pronoun",
                severity="high",
                reason="Sai cách xưng hô.",
                suggested_text="Em đi đâu?",
            )
        ]

        def fake_audit(source, **kwargs):
            kwargs["progress"]("ai_qa", len(source["cues"]), len(source["cues"]))
            return deepcopy(findings)

        qa.open()
        with patch("translation.TranslationOrchestrator.audit_subtitles", side_effect=fake_audit):
            qa.dialog.run_btn.click()
            self.wait_until(lambda: qa.job is None and qa.dialog.model.rowCount() == 1)

        qa.apply()
        after = gui.current_translated_segments
        self.assertEqual(after[0]["text"], "Cũ một")
        self.assertTrue(after[0]["locked"])
        self.assertEqual(after[0]["_wav_path"], "keep.wav")
        self.assertNotIn("_tts_dirty", after[0])
        self.assertEqual(gui.undo_entries, [])
        status = qa.dialog.status.text().lower()
        self.assertTrue("locked" in status or "khóa" in status)

    def test_ai_qa_auto_analyzes_missing_context_before_audit(self):
        original_source = [
            dict(start=0.0, end=2.0, text="原文一", speaker="SPEAKER_00"),
            dict(start=2.0, end=4.0, text="", speaker="SPEAKER_01"),
        ]
        original_translated = [
            dict(start=0.0, end=2.0, text="Cũ một", speaker="SPEAKER_00"),
            dict(start=2.0, end=4.0, text="Cũ hai", speaker="SPEAKER_01"),
        ]
        extracted = "Auto extracted context: SPEAKER_00 -> em"
        findings = [
            dict(
                id="cue:0",
                index=0,
                issue_type="pronoun",
                severity="high",
                reason="Sai cách xưng hô.",
                suggested_text="Em đi đâu?",
            )
        ]

        # Scenario 1: missing saved context + checkbox checked (default).
        context_path = ProjectService.dialogue_context_path(str(self.root))
        self.assertTrue(os.path.isfile(context_path))
        os.remove(context_path)

        gui = _StubGui(deepcopy(original_source), deepcopy(original_translated))
        self.addCleanup(gui.deleteLater)
        review = _StubReview(gui, self.root)
        qa = AiSubtitleQaController(review)
        self.addCleanup(qa.clear)

        audit_contexts = []

        def fake_audit(source, **kwargs):
            audit_contexts.append(source["context"])
            kwargs["progress"]("ai_qa", len(source["cues"]), len(source["cues"]))
            return deepcopy(findings)

        qa.open()
        self.assertIsNotNone(qa.dialog)
        self.assertTrue(qa.dialog.analyze_context_cb.isChecked())
        self.assertFalse(qa.dialog.analyze_context_cb.isHidden())

        with patch(
            "translation.TranslationOrchestrator.extract_dialogue_context",
            return_value=extracted,
        ) as extract_mock, patch(
            "translation.TranslationOrchestrator.audit_subtitles",
            side_effect=fake_audit,
        ):
            qa.dialog.run_btn.click()
            self.wait_until(lambda: qa.job is None and qa.dialog.model.rowCount() == 1)
            extract_mock.assert_called_once()
            call_kwargs = extract_mock.call_args.kwargs
            self.assertEqual(
                call_kwargs["segments"],
                [
                    dict(start=0.0, end=2.0, text="原文一", speaker="SPEAKER_00"),
                    dict(start=2.0, end=4.0, text="Cũ hai", speaker="SPEAKER_01"),
                ],
            )
            self.assertEqual(call_kwargs["src_lang"], "zh-Hans")
            self.assertEqual(call_kwargs["target_lang"], "vi")
            self.assertEqual(call_kwargs["override_provider"], "openai")

        self.assertEqual(audit_contexts, [extracted])
        self.assertEqual(ProjectService.load_dialogue_context(str(self.root)), extracted)
        self.assertTrue(qa.dialog.analyze_context_cb.isHidden())
        self.assertTrue(qa.unchanged())
        self.assertEqual(qa.dialog.model.checked, {"cue:0"})

        qa.apply()
        self.assertEqual(gui.current_translated_segments[0]["text"], "Em đi đâu?")

        # Scenario 2: missing saved context + user unchecks analyze_context_cb.
        if os.path.isfile(context_path):
            os.remove(context_path)
        gui2 = _StubGui(deepcopy(original_source), deepcopy(original_translated))
        self.addCleanup(gui2.deleteLater)
        review2 = _StubReview(gui2, self.root)
        qa2 = AiSubtitleQaController(review2)
        self.addCleanup(qa2.clear)
        audit_contexts2 = []

        def fake_audit2(source, **kwargs):
            audit_contexts2.append(source["context"])
            return []

        qa2.open()
        self.assertTrue(qa2.dialog.analyze_context_cb.isChecked())
        qa2.dialog.analyze_context_cb.setChecked(False)
        with patch(
            "translation.TranslationOrchestrator.extract_dialogue_context",
            return_value=extracted,
        ) as extract_mock2, patch(
            "translation.TranslationOrchestrator.audit_subtitles",
            side_effect=fake_audit2,
        ):
            qa2.dialog.run_btn.click()
            self.wait_until(lambda: qa2.job is None and len(qa2.processed_ids) == 2)
            extract_mock2.assert_not_called()
        self.assertEqual(audit_contexts2, [""])

        # Scenario 3: existing saved context.
        ProjectService.save_dialogue_context(str(self.root), self.context)
        gui3 = _StubGui(deepcopy(original_source), deepcopy(original_translated))
        self.addCleanup(gui3.deleteLater)
        review3 = _StubReview(gui3, self.root)
        qa3 = AiSubtitleQaController(review3)
        self.addCleanup(qa3.clear)
        audit_contexts3 = []

        def fake_audit3(source, **kwargs):
            audit_contexts3.append(source["context"])
            return []

        qa3.open()
        self.assertTrue(qa3.dialog.analyze_context_cb.isHidden())
        self.assertFalse(qa3.dialog.analyze_context_cb.isChecked())
        with patch(
            "translation.TranslationOrchestrator.extract_dialogue_context",
            return_value=extracted,
        ) as extract_mock3, patch(
            "translation.TranslationOrchestrator.audit_subtitles",
            side_effect=fake_audit3,
        ):
            qa3.dialog.run_btn.click()
            self.wait_until(lambda: qa3.job is None and len(qa3.processed_ids) == 2)
            extract_mock3.assert_not_called()
        self.assertEqual(audit_contexts3, [self.context])
