import json
import os
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
for directory in (ROOT, ROOT / "app", ROOT / "ui"):
    if str(directory) not in sys.path:
        sys.path.insert(0, str(directory))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QThreadPool
from PySide6.QtWidgets import QApplication, QMessageBox, QPushButton
from translation.errors import TranslationValidationError
from translation.video_summary import transcript_snapshot
from translation.video_trailer import generate_video_trailer
from ui.widgets.sequence_trailer import TrailerEditor


ROWS, DIGEST = transcript_snapshot([dict(start=i, end=i + 1, text=str(i)) for i in (1, 5, 9)])


class Suggestions(unittest.TestCase):
    def generate(self, reply, rows=ROWS, canceled=lambda: False):
        return generate_video_trailer((rows, "Overview", 15, 10, "vi"), reply,
                                      progress=Mock(), is_canceled=canceled)

    def test_invalid_and_overlapping(self):
        reply = Mock(return_value=json.dumps({"scenes": [
            {"first": 3, "last": 2}, {"first": False, "last": 1}, {"first": 3, "last": 3},
            {"first": 3, "last": 3}, {"first": 1, "last": 3}, {"first": 1, "last": 1},
            {"first": 1, "last": 20}, {"start": -3, "end": 99},
        ]}))
        scenes = self.generate(reply)
        self.assertEqual([(s["start"], s["end"]) for s in scenes], [(9, 10), (1, 2)])
        prompt = json.loads(reply.call_args.kwargs["user_msg"])
        self.assertEqual(prompt["summary"], "Overview")
        self.assertEqual(prompt["target_seconds"], 15)

    def test_failure_paths(self):
        reply = Mock(return_value='{"scenes":[{"first":2,"last":11}]}')
        with self.assertRaises(TranslationValidationError):
            self.generate(reply, [])
        reply.assert_not_called()
        with self.assertRaises(TranslationValidationError):
            self.generate(reply)
        with self.assertRaises(InterruptedError):
            self.generate(reply, canceled=Mock(side_effect=[False, True]))
        with self.assertRaises(TimeoutError):
            self.generate(Mock(side_effect=TimeoutError()))


class Editor(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.gui = SimpleNamespace(
            current_project_state=None, _current_video_path="sample.mp4",
            using_existing_audio_source=lambda: False, _resolve_preview_voice_only_audio_path=lambda: __file__,
            media_player=Mock(), _audio_total_duration_ms=lambda: 11000, current_segments=ROWS,
            settings=Mock(value=Mock(return_value="google_ai_studio")),
            video_summary_controller=SimpleNamespace(result=dict(transcript_digest=DIGEST, summary="Overview")),
            get_target_language_code=lambda: "vi",
        )
        self.editor = TrailerEditor(self.gui)
        self.addCleanup(self.editor.deleteLater)
        self.initial = dict(enabled=True, scenes=[dict(start=0, end=1)], transition={"effect": "fade"})
        self.editor.set_value(self.initial)
        self.changes = []
        self.editor.changed.connect(self.changes.append)

    def test_fit_voice_source_clock_for_mark_in_out_and_ai_cues(self):
        e = self.editor
        self.gui.video_time_warps = [dict(type="slow", media_start=0, media_end=2, duration=2)]
        self.gui._audio_total_duration_ms = lambda: 12000
        self.gui._preview_has_warps = True
        self.gui.last_preview_video_path = __file__
        self.gui.media_player._source_path = __file__
        self.gui.media_player.position.return_value = 5000
        next(b for b in e.findChildren(QPushButton) if b.text() in ("Mark in", "Đánh dấu đầu")).click()
        self.assertAlmostEqual(e.start.value(), 3.0, places=3)
        e.start.setValue(9.0)
        e.end.setValue(10.5)
        e._save(False)
        self.assertEqual(len(e.preview_value()["scenes"]), 1)
        e.start.setValue(3.0)
        e.end.setValue(4.0)
        e._save(False)
        self.assertEqual(len(e.preview_value()["scenes"]), 2)

        self.gui.current_segments = [dict(start=5, end=6, text="Later")]
        _, digest = transcript_snapshot(self.gui.current_segments)
        self.gui.video_summary_controller.result = dict(transcript_digest=digest, summary="Overview")
        with patch.object(QMessageBox, "question", return_value=QMessageBox.Yes), \
                patch("ui.widgets.sequence_trailer._Suggest") as suggest:
            e._suggest()
        rows, overview, _target, duration, _language = suggest.call_args.args[0]
        self.assertEqual([(r["start"], r["end"], r["text"]) for r in rows], [(3.0, 4.0, "Later")])
        self.assertEqual(overview, "Overview")
        self.assertEqual(duration, 10.0)
        e.cancel()

    def test_summary_actual_type_is_normalized(self):
        reply = Mock(return_value=json.dumps({"scenes": [{"first": 1, "last": 1}]}))
        scenes = generate_video_trailer(
            (ROWS, {"summary": "From object", "points": []}, 15, 10, "vi"), reply,
            progress=Mock(), is_canceled=lambda: False,
        )
        self.assertEqual(len(scenes), 1)
        self.assertEqual(json.loads(reply.call_args.kwargs["user_msg"])["summary"], "From object")
        self.gui.video_summary_controller.result = SimpleNamespace(
            transcript_digest=DIGEST, summary={"unexpected": "type"})
        with patch.object(QMessageBox, "question", return_value=QMessageBox.Yes), \
                patch("ui.widgets.sequence_trailer._Suggest") as suggest:
            self.editor._suggest()
        self.assertEqual(suggest.call_args.args[0][1], "")
        self.editor.cancel()

    def test_external_source_switches_preserve_scenes_and_edit_video_fields(self):
        from i18n import current_language
        e = self.editor
        self.assertEqual(e.source_combo.currentData(), "main")
        self.assertEqual([e.source_combo.itemData(i) for i in range(e.source_combo.count())],
                         ["main", "external"])
        self.assertEqual(e.source_label.text(), "Nguồn trailer" if current_language() == "vi" else "Trailer source")
        self.assertEqual(e.source_combo.itemText(1), "Video bên ngoài" if current_language() == "vi" else "External video")
        self.assertFalse(e.main_panel.isHidden())
        self.assertTrue(e.external_source.isHidden())
        e.source_combo.setCurrentIndex(e.source_combo.findData("external"))
        self.assertTrue(e.main_panel.isHidden())
        self.assertFalse(e.external_source.isHidden())
        published = self.changes[-1]
        self.assertEqual(published["source"], "external")
        self.assertEqual(published["scenes"], self.initial["scenes"])
        self.assertEqual(published["transition"], self.initial["transition"])
        e.external_source.fields["start"].setValue(.2)
        e.external_source.fields["end"].setValue(.7)
        e.external_source.fields["volume"].setValue(50)
        e.external_source.scale.setCurrentIndex(1)
        last = self.changes[-1]
        self.assertEqual((last["source"], last["start"], last["end"], last["volume"], last["scale"]),
                         ("external", .2, .7, .5, "fill"))
        self.assertEqual(last["scenes"], self.initial["scenes"])
        e.source_combo.setCurrentIndex(e.source_combo.findData("main"))
        self.assertFalse(e.main_panel.isHidden())
        self.assertTrue(e.external_source.isHidden())
        self.assertEqual(e.preview_value()["scenes"], self.initial["scenes"])
        self.assertEqual(e.preview_value()["start"], .2)
        self.assertEqual((e.preview_value()["volume"], e.preview_value()["scale"]), (.5, "fill"))
        e.source_combo.setCurrentIndex(e.source_combo.findData("external"))
        self.assertEqual(e.external_source.fields["start"].value(), .2)
        self.assertEqual(e.external_source.fields["volume"].value(), 50)
        self.assertEqual(e.external_source.scale.currentIndex(), 1)
        e.source_combo.setCurrentIndex(e.source_combo.findData("main"))
        chosen = []
        e.choose_external.connect(lambda: chosen.append(True))
        e.external_source.pick.click()
        self.assertEqual(chosen, [True])

    def test_manual(self):
        e = self.editor
        for start in (3, 8):
            e.start.setValue(start)
            e.end.setValue(start + 1)
            e._save(False)
        e.up.click()
        self.assertEqual([s["start"] for s in self.changes[-1]["scenes"]], [0, 8, 3])
        e.transition.effect.setCurrentIndex(1)
        e.transition.apply_button.click()
        self.assertEqual(self.changes[-1]["scenes"][0]["transition"]["effect"], "fade")
        self.gui.media_player.position.return_value = 8500
        next(b for b in e.findChildren(QPushButton) if b.text() in ("Mark in", "Đánh dấu đầu")).click()
        e.update_scene.click()
        self.assertEqual(self.changes[-1]["scenes"][1]["start"], 8.5)
        e.audio.setCurrentIndex(1)
        e.subtitles.click()
        snapshot = json.loads(json.dumps(self.changes[-1]))
        e.remove.click()
        self.assertEqual(len(self.changes[-1]["scenes"]), 2)
        e.set_value(snapshot)
        self.assertEqual(e.preview_value(), snapshot)
        self.assertTrue(snapshot["subtitles"])
        self.assertEqual(snapshot["audio"], "dub")
        self.assertEqual(len(self.initial["scenes"]), 1)

    @patch("ui.widgets.sequence_trailer.QThreadPool")
    @patch.object(QMessageBox, "question", return_value=QMessageBox.Yes)
    def test_source_selector_locked_during_ai_job_and_unreviewed_draft(self, question, pool):
        e = self.editor
        self.assertTrue(e.source_combo.isEnabled())
        e._suggest()
        job = e._job
        self.assertFalse(e.source_combo.isEnabled())
        e.source_combo.setCurrentIndex(e.source_combo.findData("external"))
        self.assertEqual(e.source_combo.currentData(), "main")
        self.assertEqual(e.preview_value()["source"], "main")
        e.cancel()
        self.assertTrue(e.source_combo.isEnabled())
        e._suggest()
        e._completed(e._job, None, "offline")
        self.assertTrue(e.source_combo.isEnabled())
        self.assertEqual(e.preview_value()["source"], "main")
        e._suggest()
        e._completed(e._job, [dict(start=1, end=2)], "")
        self.assertFalse(e.source_combo.isEnabled())
        e.source_combo.setCurrentIndex(e.source_combo.findData("external"))
        self.assertEqual(e.source_combo.currentData(), "main")
        self.assertEqual(e.preview_value()["source"], "main")
        self.assertEqual(e.preview_value()["scenes"], [dict(start=1, end=2)])
        e.reject.click()
        self.assertTrue(e.source_combo.isEnabled())
        e._suggest()
        e._completed(e._job, [dict(start=3, end=4)], "")
        self.assertFalse(e.source_combo.isEnabled())
        e.accept.click()
        self.assertTrue(e.source_combo.isEnabled())
        self.assertEqual(e.preview_value()["source"], "main")
        self.assertIsNotNone(job)

    @patch("ui.widgets.sequence_trailer.QThreadPool")
    @patch.object(QMessageBox, "question", return_value=QMessageBox.Yes)
    def test_review(self, question, pool):
        e = self.editor
        e._suggest()
        job = e._job
        self.assertEqual(job.source[1], "Overview")
        e.cancel()
        self.assertTrue(job.stop.is_set())
        scenes = [dict(start=1, end=2), dict(start=5, end=6)]
        e._completed(job, scenes, "")
        self.assertEqual(len(e.preview_value()["scenes"]), 1)
        e._suggest()
        self.gui._current_video_path = "changed.mp4"
        e._completed(e._job, scenes, "")
        self.assertEqual(len(e.preview_value()["scenes"]), 1)
        self.gui._current_video_path = "sample.mp4"
        e._suggest()
        e._completed(e._job, scenes, "")
        e.remove.click()
        e.reject.click()
        self.assertEqual(e.preview_value()["scenes"], self.initial["scenes"])
        e._suggest()
        e._completed(e._job, [dict(start=5, end=6)], "")
        e.end.setValue(7)
        e.update_scene.click()
        self.assertFalse(self.changes)
        e.accept.click()
        self.assertEqual(self.changes[0]["scenes"], [dict(start=5, end=7)])
        self.assertEqual(self.changes[0]["transition"], self.initial["transition"])

    @patch.object(QMessageBox, "question", return_value=QMessageBox.Yes)
    @patch("ui.widgets.sequence_trailer.TranslationOrchestrator")
    def test_worker(self, orchestrator, question):
        run = orchestrator.return_value._run_video_analysis
        run.side_effect = [RuntimeError("offline"), [dict(start=4, end=6)]]
        e = self.editor
        for attempt in range(2):
            e.suggest.click()
            self.assertTrue(QThreadPool.globalInstance().waitForDone(3000))
            self.app.processEvents()
            self.assertIsNone(e._job)
            if not attempt:
                self.assertIn("offline", e.status.text())
        self.assertEqual(e.preview_value()["scenes"], [dict(start=4, end=6)])
        self.assertFalse(self.changes)
