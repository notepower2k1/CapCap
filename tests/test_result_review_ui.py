"""Real editor tests: manual start, advisory behavior, navigation and stale jobs."""
from copy import deepcopy
from pathlib import Path
from threading import Event
import time
import unittest
from unittest.mock import patch

import test_performance_queue as harness
from PySide6.QtCore import Qt
from app.services.result_review import cue_key, evaluate
from app.layers.base import LayerType
from app.layers.text import TextLayer
from app.layers.sync_bridge import find_or_create_track
from ui.controllers.result_review_controller import ResultReviewController
from ui.views.editor.timeline import EditorTimeline
from ui.widgets.result_review_dialog import location


class ResultReviewUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        harness.PerformanceQueueTests.setUpClass()

    @classmethod
    def tearDownClass(cls):
        harness.PerformanceQueueTests.tearDownClass()

    def setUp(self):
        self.host = harness.PerformanceQueueTests()
        self.host.setUp()

    def tearDown(self):
        self.host.tearDown()

    def editor(self):
        gui = self.host.editor(self.host.source())
        gui.current_segments = [dict(start=.1, end=.3, text="Original")]
        gui.current_translated_segments = [dict(start=.1, end=.3, text="A long sentence "*8)]
        gui.apply_segments_to_timeline()
        gui.result_review_controller.refresh_project()
        return gui

    def finish(self, review):
        deadline = time.monotonic()+8
        while review.job is not None and time.monotonic() < deadline:
            self.host.app.processEvents()
            time.sleep(.005)
        self.assertIsNone(review.job)
        self.assertIsNotNone(review.report, review.status.text())

    def test_tab_order_manual_start_progress_and_export_button_unchanged(self):
        gui = self.editor()
        review = gui.result_review_controller
        with patch("ui.controllers.result_review_controller.evaluate", wraps=evaluate) as engine:
            gui.workflow_tab_buttons["review"].setChecked(True)
            self.assertEqual(gui.left_panel_stack.currentIndex(), 8)
            gui.workflow_tab_buttons["advanced"].setChecked(True)
            self.assertEqual(gui.left_panel_stack.currentIndex(), 9)
            review.check_stale()
            self.assertIsNone(review.job)
            engine.assert_not_called()
            export_enabled = gui.export_btn.isEnabled()
            review.run_button.click()
            self.finish(review)
            self.assertEqual(engine.call_count, 1)
            self.assertEqual(gui.export_btn.isEnabled(), export_enabled)
        self.assertTrue(review.report["issues"])
        self.assertFalse(review.stale)
        self.assertEqual(review.progress.value(), 100)
        self.assertIsNone(review.dialog, "Do not open details automatically")
        self.assertTrue((Path(review.root)/"analysis/result_review.json").is_file())

    def test_non_modal_details_filters_and_navigates_primary_and_secondary(self):
        gui = self.editor()
        presentation = gui.subtitle_presentation_controller
        presentation.mode.setCurrentIndex(presentation.mode.findData("bilingual"))
        presentation.replace_timeline_rows([dict(start=.4, end=.6, text="Secondary "*12)])
        review = gui.result_review_controller
        review.start();self.finish(review)
        review.open_details()
        dialog = review.dialog
        self.assertFalse(dialog.isModal())
        self.assertEqual(dialog.windowModality(), Qt.NonModal)
        self.assertEqual(dialog.model.rowCount(), len(review.report["items"]))
        dialog.filter.setCurrentIndex(dialog.filter.findData("subtitles"))
        self.assertTrue(dialog.proxy.rowCount())
        primary = next(row for row in review.report["issues"] if row["target"].get("kind") == "primary")
        secondary = next(row for row in review.report["issues"] if row["target"].get("kind") == "secondary")
        with patch.object(gui, "set_position") as seek:
            review.navigate(primary)
            seek.assert_called_with(100)
            self.assertEqual(gui._selected_segment_index, 0)
            review.navigate(secondary)
            seek.assert_called_with(400)
            self.assertEqual(presentation.selected_secondary_index, 0)

    def test_edits_mark_result_stale_without_reassessing_and_cache_is_restored(self):
        gui = self.editor();review = gui.result_review_controller
        review.start();self.finish(review)
        previous = deepcopy(review.report)
        review.report = None;review.root = None
        review.refresh_project();review.check_stale()
        self.assertEqual(review.report, previous)
        self.assertFalse(review.stale)
        with patch("ui.controllers.result_review_controller.evaluate") as engine:
            gui.current_translated_segments[0]["text"] = "Edited"
            gui.schedule_timeline_project_persist()
            review.check_stale()
            engine.assert_not_called()
        self.assertTrue(review.stale)
        self.assertEqual(review.report, previous)

    def test_restart_after_edit_skips_when_review_never_started(self):
        gui = self.editor()
        review = gui.result_review_controller
        self.assertIsNone(review.report)
        self.assertIsNone(review.job)
        self.assertIsNone(review.dialog)
        with patch("ui.controllers.result_review_controller.evaluate", wraps=evaluate) as engine:
            review.restart_after_edit()
            self.assertIsNone(review.job)
            self.assertFalse(review.stale)
            engine.assert_not_called()
            review.start()
            self.finish(review)
            engine.reset_mock()
            review.restart_after_edit()
            self.assertIsNotNone(review.job)
            self.finish(review)
            self.assertEqual(engine.call_count, 1)

    def test_grouped_items_filter_by_each_category_and_priority_and_keep_navigation(self):
        gui = self.editor()
        wav = str(self.host.source("voice.wav"))
        gui.current_translated_segments = [
            dict(start=0., end=1., text="A long sentence "*8, _audio_end=3., _wav_path=wav),
            dict(start=2., end=3., text="", _audio_end=3., _wav_path=wav),
            dict(start=4., end=4.2, text="Hello", _audio_end=4.2, _wav_path=wav),
        ]
        gui.apply_segments_to_timeline()
        review = gui.result_review_controller
        review.start(); self.finish(review)
        review.open_details()
        dialog = review.dialog
        self.assertLess(dialog.model.rowCount(), len(review.report["issues"]))
        mixed = next(item for item in review.report["items"] if item["target"].get("index") == 0)
        self.assertEqual(set(mixed["categories"]), {"subtitles", "voice"})
        self.assertEqual(dialog.model.issues[0]["severity"], "attention")
        dialog.filter.setCurrentIndex(dialog.filter.findData("voice"))
        self.assertEqual(dialog.proxy.rowCount(), 1)
        self.assertEqual(dialog.selected()["target"]["index"], 0)
        for finding in mixed["findings"]:
            from i18n import t
            self.assertIn(t(finding["title"]), dialog.detail.toPlainText())
        dialog.level_filter.setCurrentIndex(dialog.level_filter.findData("suggestion"))
        self.assertEqual(dialog.proxy.rowCount(), 0)
        self.assertFalse(dialog.go_button.isEnabled())
        dialog.filter.setCurrentIndex(0)
        self.assertEqual(dialog.proxy.rowCount(), 1)
        with patch.object(gui, "set_position") as seek:
            dialog.go_button.click()
            seek.assert_called_once_with(4000)
        self.assertEqual(gui._selected_segment_index, 2)

    def test_style_role_and_settings_survive_assessment_and_style_changes_mark_stale(self):
        gui = self.editor()
        presentation = gui.subtitle_presentation_controller
        presentation.mode.setCurrentIndex(presentation.mode.findData("bilingual"))
        presentation.replace_timeline_rows([dict(start=0., end=2., text="Secondary")])
        presentation.style_role.setCurrentIndex(1)
        presentation.capture_style()
        before = deepcopy(presentation.cfg["styles"])
        review = gui.result_review_controller
        review.start(); self.finish(review)
        self.assertEqual(presentation.role, "secondary")
        self.assertEqual(presentation.cfg["styles"], before)
        self.assertFalse(review.stale)
        gui.subtitle_font_size_spin.setValue(gui.subtitle_font_size_spin.value() + 10)
        review.check_stale()
        self.assertTrue(review.stale)

    def test_navigation_reveals_offscreen_cues_and_layer_without_rebuilding_layout(self):
        gui = self.editor()
        rows = [dict(start=1., end=2., text="Early"),
                dict(start=240., end=241., text="Late")]
        gui.current_segments = deepcopy(rows)
        gui.current_translated_segments = deepcopy(rows)
        gui.apply_segments_to_timeline()
        presentation = gui.subtitle_presentation_controller
        presentation.mode.setCurrentIndex(presentation.mode.findData("bilingual"))
        presentation.replace_timeline_rows(deepcopy(rows))
        timeline = EditorTimeline()
        self.addCleanup(timeline.deleteLater)
        self.addCleanup(timeline.close)
        timeline._timeline = gui.timeline._timeline
        timeline._segment_indices = dict(gui.timeline._segment_indices)
        gui.timeline = timeline
        track = find_or_create_track(timeline._timeline, "T1 Text", LayerType.TEXT, 80)
        for i in range(8):
            track.layers.append(TextLayer(text=f"Layer {i}", start=240., end=250.))
        layer = track.layers[-1]
        timeline.resize(600, 200)
        timeline.set_duration_ms(300000)
        timeline.show()
        self.host.app.processEvents()
        timeline._redraw()
        cached = dict(timeline._overlap_layout_cache)
        zoom = timeline.pixels_per_second
        review = gui.result_review_controller

        def assert_time_visible(seconds):
            x = timeline.CONTENT_LEFT_PAD + seconds * zoom - timeline.horizontalScrollBar().value()
            self.assertGreaterEqual(x, 0)
            self.assertLess(x, timeline.viewport().width())

        with patch.object(timeline, "_redraw") as redraw, patch.object(gui, "set_position"):
            for kind in ("primary", "secondary", "layer", "primary"):
                timeline.horizontalScrollBar().setValue(0)
                timeline.verticalScrollBar().setValue(0)
                if kind == "layer":
                    target = dict(kind=kind, id=layer.id)
                else:
                    target = dict(kind=kind, index=1, key=cue_key(rows[1]))
                review.navigate(dict(target=target))
                assert_time_visible(240.)
                self.assertGreater(timeline.verticalScrollBar().value(), 0)
                selected_track, selected_layer = timeline._find_layer_by_id(timeline._selected_layer_id)
                if kind == "layer":
                    self.assertEqual(selected_layer.id, layer.id)
                    # The last layer's row must be above the scrollbar.
                    top = timeline.RULER_HEIGHT + sum(
                        timeline._track_heights[t.id] for t in timeline._timeline.tracks
                        if timeline.is_track_shown_on_timeline(t) and t.id != track.id
                    )
                    row_bottom = top + timeline._track_heights[track.id] - 4
                    self.assertLessEqual(row_bottom - timeline.verticalScrollBar().value(),
                                         timeline.viewport().height())
                else:
                    self.assertEqual(bool(selected_layer.metadata.get("secondary_subtitle")),
                                     kind == "secondary")
            # Navigate back from a later cue and a lower track.
            timeline.verticalScrollBar().setValue(timeline.verticalScrollBar().maximum())
            review.navigate(dict(target=dict(kind="primary", index=0, key=cue_key(rows[0]))))
            assert_time_visible(1.)
            self.assertLess(timeline.verticalScrollBar().value(), timeline.verticalScrollBar().maximum())
            redraw.assert_not_called()
        self.assertEqual(timeline.pixels_per_second, zoom)
        for track_id, layout in cached.items():
            self.assertIs(timeline._overlap_layout_cache[track_id], layout)

    def test_cancel_keeps_previous_result_and_old_project_reply_is_discarded(self):
        gui = self.editor();review = gui.result_review_controller
        review.start();self.finish(review)
        previous = review.report
        review.start();review.cancel();self.finish(review)
        self.assertIs(review.report, previous)
        gate = Event()
        started = Event()
        def slow(snapshot, **kwargs):
            started.set();gate.wait(3)
            return evaluate(snapshot, **kwargs)
        with patch("ui.controllers.result_review_controller.evaluate", side_effect=slow):
            review.start()
            self.assertTrue(started.wait(2))
            old_job = review.job
            other = self.host.source("other.mp4")
            gui.current_project_state = gui.project_service.ensure_project(str(other))
            review.refresh_project()
            self.assertTrue(old_job.canceled.is_set())
            gate.set()
            for _ in range(15):
                self.host.app.processEvents();time.sleep(.01)
            self.assertIsNone(review.report)

    def test_hidden_layers_are_ignored_and_canvas_bounds_detect_visible_text(self):
        gui = self.editor()
        track = find_or_create_track(gui.timeline._timeline, "T1 Text", LayerType.TEXT, 80)
        layer = TextLayer(text="Outside", start=0, end=1)
        layer.transform.x = 4.
        track.layers.append(layer)
        review = gui.result_review_controller
        review.start();self.finish(review)
        self.assertIn("off_canvas", [row["code"] for row in review.report["issues"]])
        track.visible = False
        snapshot = review.snapshot(full=True)
        self.assertNotIn(layer.id, [row["id"] for row in snapshot["layers"]])

    def test_translation_completeness_and_untranslated_findings_navigate_persist_stale_and_clear(self):
        gui = self.editor()
        src_idx = gui.lang_whisper_combo.findData("en")
        tgt_idx = gui.lang_target_combo.findData("vi")
        self.assertGreaterEqual(src_idx, 0)
        self.assertGreaterEqual(tgt_idx, 0)
        gui.lang_whisper_combo.setCurrentIndex(src_idx)
        gui.lang_target_combo.setCurrentIndex(tgt_idx)

        gui.current_segments = [
            dict(start=1.2, end=3.2, text="First English sentence."),
            dict(start=4.0, end=8.0, text="This sentence was never translated at all."),
        ]
        gui.persist_transcription_project_data(gui.current_segments)
        gui.current_translated_segments = [
            dict(start=4.0, end=8.0, text="This sentence was never translated at all."),
        ]
        gui.apply_segments_to_timeline()

        review = gui.result_review_controller
        review.start()
        self.finish(review)
        review.open_details()
        dialog = review.dialog

        by_code = {issue["code"]: issue for issue in review.report["issues"]}
        self.assertIn("missing_translation", by_code)
        self.assertEqual(by_code["missing_translation"]["severity"], "attention")
        self.assertEqual(by_code["missing_translation"]["target"]["kind"], "transcript")
        self.assertIn("possible_untranslated", by_code)
        self.assertEqual(by_code["possible_untranslated"]["severity"], "suggestion")

        model_codes = [f["code"] for item in dialog.model.issues for f in item["findings"]]
        self.assertIn("missing_translation", model_codes)
        self.assertIn("possible_untranslated", model_codes)

        missing_row = next(
            row for row, item in enumerate(dialog.model.issues)
            if any(f["code"] == "missing_translation" for f in item["findings"])
        )
        dialog.table.selectRow(missing_row)
        self.assertEqual(dialog.selected()["target"]["kind"], "transcript")
        with patch.object(gui, "set_position") as seek:
            dialog.go_button.click()
            seek.assert_called_with(1200)
            review.navigate(dialog.selected())
            seek.assert_called_with(1200)

        gui.current_translated_segments = [
            dict(start=1.2, end=3.2, text="Câu tiếng Anh đầu tiên."),
            dict(start=4.0, end=8.0, text="Câu này đã được dịch hoàn chỉnh."),
        ]
        gui.apply_segments_to_timeline()
        gui.persist_translation_project_data(gui.current_translated_segments)
        self.assertTrue(review.timer.isActive())
        review.check_stale()
        self.assertTrue(review.stale)

        review.start()
        self.finish(review)
        remaining_codes = {issue["code"] for issue in review.report["issues"]}
        self.assertNotIn("missing_translation", remaining_codes)
        self.assertNotIn("possible_untranslated", remaining_codes)
        self.assertFalse(review.stale)

    def test_missed_speech_location_formatting_and_timeline_navigation(self):
        issue = {
            "category": "subtitles",
            "code": "missed_speech",
            "severity": "suggestion",
            "title": "Possible missed speech",
            "detail": "Detected about {seconds:.1f}s of speech ({start} – {end}) with no transcript cue. Listen to verify or re-transcribe this range.",
            "params": {"seconds": 3.6, "start": "00:12", "end": "00:16"},
            "target": {"kind": "missed_speech", "start": 12.2, "end": 15.8},
        }
        from i18n import t
        loc = location(issue)
        self.assertEqual(loc, f"{t('Missed speech')} · 00:12–00:16")

        gui = self.editor()
        review = gui.result_review_controller
        snapshot = review.snapshot()
        self.assertIn("source_audio", snapshot)

        with patch.object(gui, "set_position") as seek, \
                patch.object(gui.timeline, "set_selection_range") as set_sel, \
                patch.object(gui.timeline, "reveal_position") as reveal:
            review.navigate(issue)
            seek.assert_called_once_with(12200)
            set_sel.assert_called_once_with(12.2, 15.8)
            reveal.assert_called_once_with(12.2)
