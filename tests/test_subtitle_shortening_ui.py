from copy import deepcopy
import json
from pathlib import Path
import time
from threading import Event
import unittest
from unittest.mock import patch

from PySide6.QtCore import QSignalBlocker, Qt
import test_performance_queue as harness
from app.services.project_service import ProjectService
from app.services.result_review import cue_key, evaluate


class SubtitleShorteningUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        harness.PerformanceQueueTests.setUpClass()

    @classmethod
    def tearDownClass(cls):
        harness.PerformanceQueueTests.tearDownClass()

    def setUp(self):
        self.host = harness.PerformanceQueueTests()
        self.host.setUp()
        self.gui = self.host.editor(self.host.source())
        self.gui.current_segments = [dict(start=0., end=2., text="Original one"), dict(start=2., end=4., text="Original two")]
        self.gui.current_translated_segments = [
            dict(start=0., end=2., text="This is a long first subtitle.", speaker="speaker_1", _wav_path="old.wav", tts_group_id="group"),
            dict(start=2., end=4., text="This is a long second subtitle.", speaker="speaker_2", _wav_path="old.wav", tts_group_id="group"),
        ]
        self.gui.apply_segments_to_timeline()
        subtitle_dir = Path(self.gui.current_project_state.project_root) / "subtitle"
        subtitle_dir.mkdir(parents=True, exist_ok=True)
        self.gui.last_original_srt_path = str(subtitle_dir / "original.srt")
        self.gui.last_translated_srt_path = str(subtitle_dir / "translated.srt")
        Path(self.gui.last_original_srt_path).write_text(self.gui.format_to_srt(self.gui.current_segments), encoding="utf-8")
        Path(self.gui.last_translated_srt_path).write_text(self.gui.format_to_srt(self.gui.current_translated_segments), encoding="utf-8")
        self.review = self.gui.result_review_controller
        self.review.refresh_project()
        self.shortening = self.review.shortening
        self.provider = patch.dict("os.environ", {"OPENAI_PROVIDER": "openai"})
        self.provider.start()

    def tearDown(self):
        self.review.cancel()
        self.finish_review()
        self.provider.stop()
        self.host.tearDown()

    def item(self, role, index):
        row = self.shortening.rows(role)[index]
        return dict(target=dict(kind=role, index=index, key=cue_key(row)), findings=[dict(code="long_text")])

    def finish(self):
        deadline = time.monotonic()+10
        while self.shortening.job is not None and time.monotonic() < deadline:
            self.host.app.processEvents();time.sleep(.005)
        self.assertIsNone(self.shortening.job)

    def finish_review(self):
        deadline = time.monotonic()+10
        while self.review.job is not None and time.monotonic() < deadline:
            self.host.app.processEvents();time.sleep(.005)
        self.assertIsNone(self.review.job)

    def test_apply_and_undo_redo_reassess_and_update_open_report_and_cache(self):
        self.gui.current_translated_segments[0]["text"] = "Long original sentence. " * 25
        self.gui.apply_segments_to_timeline()
        self.review.start()
        self.finish_review()
        original_signature = self.review.report["signature"]
        self.review.open_details()
        self.assertTrue(any(issue["code"] == "read_speed" for issue in self.review.report["issues"]))
        self.propose([self.item("primary", 0)])
        # Merely generating proposals must keep the current assessment.
        self.assertEqual(self.review.report["signature"], original_signature)
        self.shortening.dialog.apply.click()
        self.assertIsNotNone(self.review.job)
        self.finish_review()
        shortened_signature = self.review.report["signature"]
        self.assertNotEqual(shortened_signature, original_signature)
        self.assertFalse(self.review.stale)
        self.assertFalse(any(issue["code"] == "read_speed" for issue in self.review.report["issues"]))
        self.assertEqual(self.review.dialog.model.issues, self.review.report["items"])
        cached = json.loads((Path(self.review.root)/"analysis/result_review.json").read_text(encoding="utf-8"))
        self.assertEqual(cached, self.review.report)
        self.assertTrue(self.gui.undo_last_timeline_timing_edit())
        self.finish_review()
        self.assertEqual(self.review.report["signature"], original_signature)
        self.assertTrue(any(issue["code"] == "read_speed" for issue in self.review.report["issues"]))
        self.assertTrue(self.gui.redo_last_timeline_timing_edit())
        self.finish_review()
        self.assertEqual(self.review.report["signature"], shortened_signature)

    def test_secondary_apply_replaces_inflight_assessment_and_ignores_its_late_result(self):
        presentation = self.gui.subtitle_presentation_controller
        presentation.mode.setCurrentIndex(presentation.mode.findData("bilingual"))
        presentation.replace_timeline_rows([dict(start=0., end=2., text="Long secondary sentence. "*25)])
        self.review.start()
        self.finish_review()
        previous = deepcopy(self.review.report)
        primary = deepcopy(self.gui.current_translated_segments)
        started, release, completed = Event(), Event(), Event()
        calls = []
        def assess(snapshot, **kwargs):
            calls.append(snapshot)
            if len(calls) == 1:
                started.set()
                release.wait(5)
                completed.set()
                return previous
            return evaluate(snapshot, **kwargs)
        with patch("ui.controllers.result_review_controller.evaluate", side_effect=assess):
            self.review.start()
            self.assertTrue(started.wait(2))
            old_job = self.review.job
            try:
                self.propose([self.item("secondary", 0)])
                self.shortening.dialog.apply.click()
                self.assertTrue(old_job.canceled.is_set())
                self.assertIsNot(self.review.job, old_job)
                self.finish_review()
                updated = deepcopy(self.review.report)
                self.assertNotEqual(updated["signature"], previous["signature"])
                self.assertFalse(any(issue["code"] == "read_speed" and issue["target"].get("kind") == "secondary"
                                     for issue in updated["issues"]))
                self.assertEqual(self.gui.current_translated_segments, primary)
            finally:
                release.set()
                self.assertTrue(completed.wait(2))
            for _ in range(20):
                self.host.app.processEvents();time.sleep(.005)
            self.assertEqual(self.review.report, updated)

    def propose(self, items):
        self.shortening.open(items)
        def generate(source, **kwargs):
            kwargs["progress"]("shorten", len(source["cues"]), len(source["cues"]))
            return {cue["id"]: f"Short {cue['index']}." for cue in source["cues"]}
        with patch("translation.TranslationOrchestrator.shorten_subtitles", side_effect=generate) as request:
            request.assert_not_called()
            self.shortening.dialog.generate.click()
            self.finish()
            self.assertEqual(request.call_count, 1)
            return request.call_args.args[0]

    def test_preview_only_then_apply_checked_rows_preserves_timing_and_undo_redo(self):
        before = deepcopy(self.gui.current_translated_segments)
        root = str(self.gui.current_project_state.project_root)
        ProjectService.save_dialogue_context(root, "speaker_1 addresses speaker_2 as chi.")
        request = self.propose([self.item("primary", 0), self.item("primary", 1)])
        self.assertIn("addresses speaker_2", request["context"])
        self.assertEqual(request["cues"][0]["speaker"], "speaker_1")
        self.assertEqual(request["cues"][0]["neighbors"][0]["text"], before[1]["text"])
        self.assertEqual(self.gui.current_translated_segments, before)
        dialog = self.shortening.dialog
        self.assertTrue(dialog.before.isReadOnly())
        self.assertTrue(dialog.after.isReadOnly())
        dialog.model.setData(dialog.model.index(1, 0), Qt.Unchecked, Qt.CheckStateRole)
        dialog.apply.click()
        after = deepcopy(self.gui.current_translated_segments)
        self.assertEqual(after[0]["text"], "Short 0.")
        self.assertEqual(after[0]["tts_text"], "Short 0.")
        self.assertEqual(after[1]["text"], before[1]["text"])
        self.assertTrue(all(row["_tts_dirty"] for row in after), "Shared TTS group must be regenerated")
        self.assertEqual([(row["start"], row["end"]) for row in after], [(0., 2.), (2., 4.)])
        self.assertEqual([row["speaker"] for row in after], ["speaker_1", "speaker_2"])
        loaded = self.gui.project_bridge.load_context(self.gui.current_project_state)["current_translated_segments"]
        self.assertEqual(loaded[0]["text"], "Short 0.")
        self.assertTrue(loaded[0]["_tts_dirty"])
        self.assertIn("Short 0.", Path(self.gui.last_translated_srt_path).read_text(encoding="utf-8"))
        self.assertTrue(self.gui.undo_last_timeline_timing_edit())
        self.assertEqual(self.gui.current_translated_segments[0]["text"], before[0]["text"])
        self.assertIn(before[0]["text"], Path(self.gui.last_translated_srt_path).read_text(encoding="utf-8"))
        self.assertTrue(self.gui.redo_last_timeline_timing_edit())
        self.assertEqual(self.gui.current_translated_segments[0]["text"], "Short 0.")

    def test_secondary_only_apply_does_not_change_primary_or_voice(self):
        presentation = self.gui.subtitle_presentation_controller
        presentation.mode.setCurrentIndex(presentation.mode.findData("bilingual"))
        presentation.replace_timeline_rows([dict(start=0., end=2., text="This is a long secondary subtitle.", speaker="speaker_2")])
        primary = deepcopy(self.gui.current_translated_segments)
        self.propose([self.item("secondary", 0)])
        self.shortening.dialog.apply.click()
        self.assertEqual(self.gui.current_translated_segments, primary)
        self.assertEqual(presentation.timeline_rows()[0]["text"], "Short 0.")
        self.assertEqual(presentation.timeline_rows()[0]["start"], 0.)
        self.assertEqual(presentation.timeline_rows()[0]["speaker"], "speaker_2")
        self.assertTrue(self.gui.undo_last_timeline_timing_edit())
        self.assertIn("long secondary", presentation.timeline_rows()[0]["text"])

    def test_primary_without_translation_can_be_shortened_and_undone(self):
        self.gui.current_translated_segments = []
        self.gui.apply_segments_to_timeline()
        self.propose([self.item("primary", 0)])
        self.shortening.dialog.apply.click()
        self.assertFalse(self.gui.current_translated_segments)
        self.assertEqual(self.gui.current_segments[0]["text"], "Short 0.")
        self.assertEqual(self.gui.current_segments[0]["original_text"], "Short 0.")
        loaded = self.gui.project_bridge.load_context(self.gui.current_project_state)["current_segments"]
        self.assertEqual(loaded[0]["text"], "Short 0.")
        self.assertTrue(loaded[0]["_tts_dirty"])
        self.assertTrue(self.gui.undo_last_timeline_timing_edit())
        self.assertEqual(self.gui.current_segments[0]["text"], "Original one")

    def test_mixed_tracks_share_one_undo_action_and_locked_cues_are_not_sent(self):
        presentation = self.gui.subtitle_presentation_controller
        presentation.mode.setCurrentIndex(presentation.mode.findData("bilingual"))
        presentation.replace_timeline_rows([dict(start=0., end=2., text="Long secondary subtitle.")])
        primary = deepcopy(self.gui.current_translated_segments)
        secondary = deepcopy(presentation.secondary_rows())
        self.propose([self.item("primary", 0), self.item("secondary", 0)])
        self.shortening.dialog.apply.click()
        self.assertEqual(len(self.gui._timeline_timing_undo_stack), 1)
        self.assertEqual(self.gui.current_translated_segments[0]["text"], "Short 0.")
        self.assertEqual(presentation.timeline_rows()[0]["text"], "Short 0.")
        self.assertTrue(self.gui.undo_last_timeline_timing_edit())
        self.assertEqual(self.gui.current_translated_segments[0]["text"], primary[0]["text"])
        self.assertEqual(presentation.secondary_rows(), secondary)
        self.shortening.clear()
        for track in self.gui.timeline._timeline.tracks:
            if track.name == "TS2":
                track.locked = True
        self.shortening.open([self.item("secondary", 0)])
        self.assertIsNone(self.shortening.dialog)

    def test_edited_cues_and_context_cannot_be_overwritten_by_old_proposals(self):
        self.propose([self.item("primary", 0)])
        self.gui.current_translated_segments[0]["text"] = "Manual edit"
        self.shortening.dialog.apply.click()
        self.assertEqual(self.gui.current_translated_segments[0]["text"], "Manual edit")
        self.assertFalse(self.gui._timeline_timing_undo_stack)
        self.propose([self.item("primary", 0)])
        ProjectService.save_dialogue_context(str(self.gui.current_project_state.project_root), "New address rules")
        self.shortening.dialog.apply.click()
        self.assertEqual(self.gui.current_translated_segments[0]["text"], "Manual edit")

    def test_speaker_metadata_is_sent_and_a_later_label_change_invalidates_proposals(self):
        row = self.gui.current_translated_segments[0]
        row.pop("speaker")
        row["metadata"] = dict(speaker="speaker_1")
        self.gui.apply_segments_to_timeline()
        request = self.propose([self.item("primary", 0)])
        self.assertEqual(request["cues"][0]["speaker"], "speaker_1")
        self.gui.current_translated_segments[0]["metadata"]["speaker"] = "speaker_9"
        self.shortening.dialog.apply.click()
        self.assertEqual(self.gui.current_translated_segments[0]["text"], "This is a long first subtitle.")
        self.assertFalse(self.gui._timeline_timing_undo_stack)

    def test_later_failure_keeps_proposals_and_retry_only_sends_missing_cues(self):
        self.shortening.open([self.item("primary", 0), self.item("primary", 1)])
        before = deepcopy(self.gui.current_translated_segments)
        def first(source, **kwargs):
            kwargs["batch_callback"]({"primary:0": "Short first."})
            raise RuntimeError("Send button unavailable")
        with patch("translation.TranslationOrchestrator.shorten_subtitles", side_effect=first):
            self.shortening.dialog.generate.click()
            self.finish()
        self.assertEqual(self.shortening.dialog.model.proposals, {"primary:0": "Short first."})
        self.assertTrue(self.shortening.dialog.apply.isEnabled())
        self.assertEqual(self.gui.current_translated_segments, before)
        with patch("translation.TranslationOrchestrator.shorten_subtitles", return_value={"primary:1": "Short second."}) as retry:
            self.shortening.dialog.generate.click()
            self.finish()
            self.assertEqual([cue["id"] for cue in retry.call_args.args[0]["cues"]], ["primary:1"])
        self.assertEqual(self.shortening.dialog.model.proposals, {"primary:0": "Short first.", "primary:1": "Short second."})
        self.assertEqual(self.gui.current_translated_segments, before)

    def test_single_line_split_cues_keep_displayed_timing_and_undo_restores_original_bank(self):
        self.gui.current_translated_segments = [dict(start=0., end=4., text="One full original sentence.")]
        blocker = QSignalBlocker(self.gui.subtitle_single_line_cb)
        self.gui.subtitle_single_line_cb.setChecked(True)
        del blocker
        self.gui._single_line_split_cache = [dict(start=0., end=2., text="First displayed part."),
                                             dict(start=2., end=4., text="Second displayed part.")]
        self.gui.apply_segments_to_timeline()
        self.propose([self.item("primary", 1)])
        self.shortening.dialog.apply.click()
        self.assertEqual(len(self.gui.current_translated_segments), 2)
        self.assertEqual(self.gui.get_active_segments()[1]["text"], "Short 1.")
        self.assertEqual([(row["start"], row["end"]) for row in self.gui.get_active_segments()], [(0., 2.), (2., 4.)])
        self.assertTrue(self.gui.undo_last_timeline_timing_edit())
        self.assertEqual(len(self.gui.current_translated_segments), 1)
        self.assertEqual(self.gui.get_active_segments()[1]["text"], "Second displayed part.")
        self.assertTrue(self.gui.redo_last_timeline_timing_edit())
        self.assertEqual(self.gui.get_active_segments()[1]["text"], "Short 1.")

    def test_cancel_discards_reply_and_project_switch_closes_old_dialog(self):
        self.shortening.open([self.item("primary", 0)])
        before = deepcopy(self.gui.current_translated_segments)
        started, release = Event(), Event()
        def generate(source, **kwargs):
            started.set();release.wait(3)
            return {cue["id"]: "Short." for cue in source["cues"]}
        with patch("translation.TranslationOrchestrator.shorten_subtitles", side_effect=generate):
            self.shortening.dialog.generate.click()
            self.assertTrue(started.wait(2))
            self.shortening.dialog.cancel.click()
            release.set()
            self.finish()
        self.assertEqual(self.gui.current_translated_segments, before)
        self.assertFalse(self.shortening.dialog.model.checked)
        self.gui.current_project_state = self.gui.project_service.ensure_project(str(self.host.source("other.mp4")))
        self.review.refresh_project()
        self.assertIsNone(self.shortening.dialog)

    def test_undo_refuses_to_overwrite_later_manual_edits(self):
        self.propose([self.item("primary", 0)])
        self.shortening.dialog.apply.click()
        self.gui.current_translated_segments[1]["text"] = "A newer manual edit"
        self.assertFalse(self.gui.undo_last_timeline_timing_edit())
        self.assertEqual(self.gui.current_translated_segments[0]["text"], "Short 0.")
        self.assertEqual(self.gui.current_translated_segments[1]["text"], "A newer manual edit")

    def test_preview_cache_changes_do_not_block_undo_but_workflow_and_regeneration_do(self):
        self.propose([self.item("primary", 0)])
        self.shortening.dialog.apply.click()
        self.gui.current_translated_segments[0]["_audio_end"] = 9.
        with patch.object(self.shortening, "workflow_busy", return_value=True):
            self.assertFalse(self.gui.undo_last_timeline_timing_edit())
        self.assertTrue(self.gui.undo_last_timeline_timing_edit())
        self.assertTrue(self.gui.redo_last_timeline_timing_edit())
        self.gui.current_translated_segments[0]["_tts_dirty"] = False
        self.assertFalse(self.gui.undo_last_timeline_timing_edit())

    def test_unchanged_proposals_are_not_auto_selected(self):
        self.shortening.open([self.item("primary", 0)])
        def unchanged(source, **kwargs):
            return {cue["id"]: cue["text"] for cue in source["cues"]}
        with patch("translation.TranslationOrchestrator.shorten_subtitles", side_effect=unchanged):
            self.shortening.dialog.generate.click()
            self.finish()
        self.assertFalse(self.shortening.dialog.model.checked)
        self.assertFalse(self.shortening.dialog.apply.isEnabled())
        self.assertFalse(self.gui._timeline_timing_undo_stack)

    def test_review_multi_selection_opens_only_selected_shortenable_cues(self):
        for row in self.gui.current_translated_segments:
            row["end"] = row["start"] + .1
        self.gui.apply_segments_to_timeline()
        self.review.start()
        deadline = time.monotonic()+10
        while self.review.job is not None and time.monotonic() < deadline:
            self.host.app.processEvents();time.sleep(.005)
        self.assertIsNone(self.review.job)
        self.review.open_details()
        dialog = self.review.dialog
        dialog.table.selectAll()
        self.assertTrue(dialog.shorten_button.isEnabled())
        dialog.shorten_button.click()
        self.assertEqual({cue["id"] for cue in self.shortening.cues}, {"primary:0", "primary:1"})
        self.assertIsNone(self.shortening.job, "Opening the comparison must not send an AI request")

    def test_escape_and_project_switch_discard_inflight_generation(self):
        self.shortening.open([self.item("primary", 0)])
        before = deepcopy(self.gui.current_translated_segments)
        started, release = Event(), Event()
        def generate(source, **kwargs):
            started.set();release.wait(3)
            return {cue["id"]: "Short." for cue in source["cues"]}
        with patch("translation.TranslationOrchestrator.shorten_subtitles", side_effect=generate):
            self.shortening.dialog.generate.click()
            self.assertTrue(started.wait(2))
            job = self.shortening.job
            self.shortening.dialog.reject()  # QDialog's Escape path.
            self.assertTrue(job.canceled.is_set())
            self.gui.current_project_state = self.gui.project_service.ensure_project(str(self.host.source("other.mp4")))
            self.review.refresh_project()
            self.assertIsNone(self.shortening.dialog)
            self.assertIsNone(self.shortening.job)
            release.set()
            for _ in range(20):
                self.host.app.processEvents();time.sleep(.005)
        self.assertEqual(self.gui.current_translated_segments, before)
        self.assertFalse(self.gui._timeline_timing_undo_stack)
