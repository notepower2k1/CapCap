"""Exercise the real editor without using any user projects or AI providers."""
from pathlib import Path
import time
import unittest
from unittest.mock import patch

import test_performance_queue as harness
from app.video_sequence import KEY
from PySide6.QtWidgets import QMessageBox


class SequenceEditorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        harness.PerformanceQueueTests.setUpClass()

    @classmethod
    def tearDownClass(cls):
        harness.PerformanceQueueTests.tearDownClass()

    def setUp(self):
        self.host = harness.PerformanceQueueTests()
        self.host.setUp()
        self.addCleanup(self.host.tearDown)
        self.source = self.host.source()
        self.gui = self.host.editor(self.source, cls=harness.main_window.VideoTranslatorGUI)
        self.controller = self.gui.sequence_controller
        self.enterContext(patch.object(QMessageBox, "warning", side_effect=AssertionError("unexpected dialog")))
        self.gui.workflow_tab_buttons["sequence"].click()

    def wait_job(self):
        controller = self.controller
        deadline = time.monotonic() + 25
        while controller.player.job and time.monotonic() < deadline:
            self.host.app.processEvents()
            time.sleep(.01)
        self.assertIsNone(controller.player.job)
        self.assertFalse(controller.status.text(), controller.status.text())

    def test_sources_order_transitions_enabled_and_reopened(self):
        c = self.controller
        self.assertFalse(c.enabled())
        self.assertTrue(c.strip.isHidden())
        for role in ("intro", "outro"):
            c._set_path(role, str(self.source))
            c.checks[role].click()
            self.assertTrue(c.checks[role].isChecked())
            self.assertIs(c.scroll, self.gui.inspector_stack.currentWidget())
            c.source.fields["start"].setValue(.2)
            c.source.fields["end"].setValue(.8)
            c.source.fields["volume"].setValue(52)
            c.source.scale.setCurrentIndex(1)
        self.assertTrue(self.gui.export_btn.isEnabled())
        c.strip.joins["intro"].click()
        c.transition.effect.setCurrentIndex(1)
        c.transition.duration.setValue(.2)
        c.transition.apply_button.click()
        self.assertEqual(c.cfg["main"]["transition"]["duration"], .2)
        saved = c.capture_preset()
        c.checks["intro"].click()
        c.apply_preset(saved)
        reopened = self.host.editor(self.source).sequence_controller
        self.assertEqual(reopened.parts(), c.parts())
        self.assertEqual(reopened.cfg["intro"]["volume"], .52)
        self.assertEqual(reopened.cfg["outro"]["scale"], "fill")
        self.assertFalse(self.host.editor(self.host.source("other.mp4")).sequence_controller.enabled())

    def test_opening_row_arrows_reorder_disabled_rows_and_sync_sources(self):
        from i18n import t
        c = self.controller

        def row_order(controller):
            return [next(role for role, row in controller.rows.items()
                         if row is controller.rows_layout.itemAt(i).widget())
                    for i in range(controller.rows_layout.count())]

        self.assertEqual(row_order(c), ["cover", "trailer", "intro", "outro"])
        self.assertEqual(c.up_buttons["cover"].toolTip(), t("Move up"))
        self.assertEqual(c.down_buttons["cover"].toolTip(), t("Move down"))
        self.assertEqual(c.up_buttons["trailer"].toolTip(), t("Move up"))
        self.assertEqual(c.down_buttons["trailer"].toolTip(), t("Move down"))
        self.assertEqual(c.up_buttons["intro"].toolTip(), t("Move up"))
        self.assertEqual(c.down_buttons["intro"].toolTip(), t("Move down"))
        self.assertFalse(c.up_buttons["cover"].isEnabled())
        self.assertTrue(c.down_buttons["cover"].isEnabled())
        self.assertTrue(c.up_buttons["intro"].isEnabled())
        self.assertFalse(c.down_buttons["intro"].isEnabled())
        self.assertNotIn("outro", c.up_buttons)
        self.assertNotIn("outro", c.down_buttons)

        with patch.object(c, "select") as select, \
                patch("ui.controllers.video_sequence_controller.QFileDialog.getOpenFileName") as choose:
            c.up_buttons["intro"].click()
            self.assertEqual(row_order(c), ["cover", "intro", "trailer", "outro"])
            self.assertFalse(c.checks["intro"].isChecked())
            self.assertFalse(c.checks["trailer"].isChecked())
            self.assertFalse(c.checks["cover"].isChecked())
            self.assertEqual(c.role, "intro")
            self.assertFalse(select.called)
            self.assertFalse(choose.called)
            self.assertTrue(c.up_buttons["intro"].isEnabled())
            self.assertTrue(c.down_buttons["intro"].isEnabled())
            self.assertFalse(c.down_buttons["trailer"].isEnabled())
            self.assertTrue(c.up_buttons["trailer"].isEnabled())
            c.up_buttons["intro"].click()
            self.assertEqual(row_order(c), ["intro", "cover", "trailer", "outro"])
            self.assertFalse(c.up_buttons["intro"].isEnabled())
            self.assertTrue(c.down_buttons["intro"].isEnabled())
            self.assertTrue(c.up_buttons["cover"].isEnabled())
            self.assertTrue(c.down_buttons["cover"].isEnabled())
            self.assertFalse(c.down_buttons["trailer"].isEnabled())

        for role in ("intro", "trailer"):
            c._set_path(role, str(self.source))
            c.checks[role].click()
        c.reorder("trailer", "intro")
        self.assertEqual(row_order(c), ["trailer", "intro", "cover", "outro"])
        self.assertFalse(c.up_buttons["trailer"].isEnabled())
        self.assertFalse(c.down_buttons["cover"].isEnabled())

        preset = c.capture_preset()
        preset["order"] = ["cover", "trailer", "intro"]
        c.apply_preset(preset)
        self.assertEqual(row_order(c), ["cover", "trailer", "intro", "outro"])
        self.assertFalse(c.up_buttons["cover"].isEnabled())
        self.assertFalse(c.down_buttons["intro"].isEnabled())
        reopened = self.host.editor(self.source).sequence_controller
        self.assertEqual(row_order(reopened), ["cover", "trailer", "intro", "outro"])

    def test_preview_added_clips_without_subtitles_and_project_isolation(self):
        from video_processor import get_video_duration
        c = self.controller
        c.select("cover")
        c.source.capture_button.click()
        self.wait_job()
        image = Path(c.cfg["cover"]["path"])
        self.assertTrue(image.is_file())
        self.assertFalse(c.enabled())
        c.checks["cover"].click()
        c.source.fields["duration"].setValue(.4)
        c._set_path("intro", str(self.source))
        c.checks["intro"].click()
        c.reorder("intro", "cover")
        self.assertEqual([p["role"] for p in c.parts()], ["intro", "cover", "main"])
        with patch.object(c.player, "show") as show:
            c.preview_added_clips()
            self.wait_job()
            self.assertTrue(show.called)
            output = Path(show.call_args.args[0])
            self.assertGreater(output.stat().st_size, 100)
            self.assertAlmostEqual(get_video_duration(str(output)), 1.4, delta=.15)
            self.assertNotIn("final_video", self.gui.current_project_state.artifacts)
            self.assertEqual(self.gui.current_project_state.steps["export"], "pending")

    def test_preview_added_clips_validation_and_export_validation(self):
        c = self.controller
        c._set_path("intro", str(self.source))
        c.checks["intro"].click()
        c.cfg["intro"].update(start=.8, end=.2)
        c._save()
        with patch.object(c.player, "start") as start:
            c.preview_added_clips()
            self.assertFalse(start.called)
        self.assertTrue(c.status.text())
        c.cfg["intro"].update(path=str(self.host.root / "missing.mp4"), start=0.0, end=0.5)
        c._save()
        with patch("ui.controllers.video_sequence_controller.QFileDialog.getSaveFileName") as save_dialog:
            self.gui.preview_controller.export_final_video()
        save_dialog.assert_not_called()
        self.assertIsNone(getattr(self.gui, "export_thread", None))
        self.assertTrue(c.status.text())

    def test_preview_added_clips_order_straight_cut_and_single_extra(self):
        from i18n import t
        c = self.controller
        self.assertEqual(c.preview_added.text(), t("Preview added clips"))
        c._set_path("intro", str(self.source))
        c.checks["intro"].click()
        c._set_path("outro", str(self.source))
        c.checks["outro"].click()
        c.cfg["intro"]["transition"] = dict(effect="fade", duration=.2)
        c.cfg["main"] = dict(transition=dict(effect="fade", duration=.3))
        self.assertEqual([p["role"] for p in c.added_parts()], ["intro", "outro"])
        self.assertNotIn("transition", c.added_parts()[0])
        with patch("app.services.video_sequence_render.render_sequence") as render, \
                patch.object(c.player, "start") as start:
            c.preview_added_clips()
            action = start.call_args.args[0]
            action("preview.mp4", lambda: False, lambda *_: None)
        self.assertEqual([p["role"] for p in render.call_args.args[2]], ["intro", "outro"])
        self.assertTrue(render.call_args.kwargs["preview"])
        c.checks["outro"].click()
        self.assertEqual([p["role"] for p in c.added_parts()], ["intro"])
        self.assertTrue(c.preview_added.isEnabled())
        c.checks["intro"].click()
        self.assertEqual(c.added_parts(), [])
        self.assertFalse(c.preview_added.isEnabled())

    def test_preset_load_preserves_project_trailer_scenes_and_strip_state(self):
        c = self.controller
        for role in ("intro", "outro"):
            c._set_path(role, str(self.source))
            c.checks[role].click()
        c.checks["trailer"].click()
        self.gui._audio_total_duration_ms = lambda: 1000
        c.trailer.start.setValue(.1)
        c.trailer.end.setValue(.5)
        c.trailer._save(False)
        scenes = c.cfg["trailer"]["scenes"]
        self.assertEqual(len(scenes), 1)
        c.checks["outro"].click()
        self.assertTrue(c.strip.buttons["outro"].isHidden())
        c.strip.joins["intro"].click()
        c.transition.effect.setCurrentIndex(1)
        c.transition.duration.setValue(.2)
        self.assertEqual(c.strip.joins["intro"].text(), "◆")
        self.assertTrue(c.strip.joins["intro"].isChecked())
        preset = c.capture_preset()
        self.assertNotIn("scenes", preset["trailer"])
        preset["trailer"]["transition"] = dict(effect="fade", duration=.3)
        preset["trailer"]["scenes"] = [dict(start=9, end=9.5)]
        c.apply_preset(preset)
        self.assertEqual(c.cfg["trailer"]["scenes"], scenes)
        self.assertEqual(c.cfg["trailer"]["transition"]["duration"], .3)
        self.assertTrue(c.strip.buttons["trailer"].isChecked())
        self.assertTrue(c.strip.buttons["outro"].isHidden())

    def test_clip_vs_added_clips_preview_labels_and_canceled_capture_cleanup(self):
        c = self.controller
        c._set_path("intro", str(self.source))
        c.checks["intro"].click()
        from i18n import t
        with patch.object(c.player, "start") as start:
            c.preview_clip()
            self.assertIn(t("Source-only clip preview"), start.call_args.args[1])
            c.preview_added_clips()
            self.assertEqual(start.call_args.args[1], t("Preview added clips"))
        from pathlib import Path
        def fake_save(source, output, seconds=None, *, is_canceled=None):
            self.assertTrue(callable(is_canceled))
            Path(output).write_bytes(b"fake image")
            return str(output)
        with patch("app.services.sequence_thumbnail.save_thumbnail", side_effect=fake_save):
            c.select("cover")
            c.source.capture_button.click()
            job = c.player.job
            self.assertIsNotNone(job)
            output = Path(job.output)
            c.player.cancel()
            self.assertTrue(job.finished.wait(3))
            deadline = time.monotonic() + 3
            while job in c.player.jobs and time.monotonic() < deadline:
                self.host.app.processEvents()
                time.sleep(.01)
            self.assertFalse(output.exists())
            self.assertIsNone(c.player.job)

    def test_preview_worker_ignores_stale_result_and_shutdown_cleans_temp(self):
        from threading import Event
        from pathlib import Path
        player = self.controller.player
        stale_release = Event()
        def stale(path, cancel, progress):
            Path(path).write_bytes(b"stale")
            stale_release.wait(3)
        player.start(stale, "Stale")
        stale_job = player.job
        stale_output = Path(stale_job.output)
        fresh_release = Event()
        completed = []
        def fresh(path, cancel, progress):
            Path(path).write_bytes(b"fresh")
            fresh_release.wait(3)
        player.start(fresh, "Fresh", complete=completed.append)
        fresh_job = player.job
        fresh_output = Path(fresh_job.output)
        stale_release.set()
        self.assertTrue(stale_job.finished.wait(3))
        deadline = time.monotonic() + 3
        while stale_job in player.jobs and time.monotonic() < deadline:
            self.host.app.processEvents()
            time.sleep(.01)
        self.assertFalse(stale_output.exists())
        self.assertEqual(completed, [])
        self.assertIs(player.job, fresh_job)
        fresh_release.set()
        deadline = time.monotonic() + 3
        while player.job is fresh_job and time.monotonic() < deadline:
            self.host.app.processEvents()
            time.sleep(.01)
        self.assertEqual([Path(path) for path in completed], [fresh_output])
        fresh_output.unlink(missing_ok=True)
        def held(path, cancel, progress):
            Path(path).write_bytes(b"hold")
            while not cancel():
                time.sleep(.01)
        player.start(held, "Hold")
        held_output = Path(player.job.output)
        player.shutdown()
        self.assertIsNone(player.job)
        self.assertFalse(player.jobs)
        self.assertFalse(held_output.exists())

    def test_export_progress_cancel_button_and_canceled_project_state(self):
        from PySide6.QtWidgets import QPushButton
        from i18n import t
        gui = self.gui
        dialog = gui._ensure_export_progress_dialog()
        buttons = {button.text(): button for button in dialog.findChildren(QPushButton)}
        self.assertIn(t("Run in background"), buttons)
        self.assertIn(t("Cancel export"), buttons)

        class Worker:
            interrupted = False
            was_canceled = True

            def isRunning(self):
                return True

            def requestInterruption(self):
                self.interrupted = True

        worker = Worker()
        gui.export_thread = worker
        buttons[t("Run in background")].click()
        self.assertFalse(dialog.isVisible())
        self.assertFalse(worker.interrupted)
        dialog.show()
        state = gui.current_project_state
        state.set_step_status("export", "done")
        gui.project_service.save_project(state)
        state.set_step_status("export", "running")
        gui._export_cancel_requested = False
        buttons[t("Cancel export")].click()
        self.assertTrue(worker.interrupted)
        self.assertTrue(gui._export_cancel_requested)
        self.assertIn(t("Canceling export..."), dialog.labelText())
        with patch.object(gui, "show_error") as show_error:
            gui.preview_controller.on_export_finished("", "Export canceled")
            show_error.assert_not_called()
        self.assertIsNone(gui.export_thread)
        self.assertEqual(gui.current_project_state.steps["export"], "done")
        self.assertIsNone(gui.export_progress_dialog)

    def test_three_scene_trailer_and_project_isolation(self):
        c = self.controller
        c.checks["trailer"].click()
        self.gui._audio_total_duration_ms = lambda: 1000
        for start in (.6, .3, 0):
            c.trailer.start.setValue(start)
            c.trailer.end.setValue(start + .25)
            c.trailer._save(False)
        c.trailer._move(-1)
        scenes = c.cfg["trailer"]["scenes"]
        self.assertEqual([s["start"] for s in scenes], [.6, 0, .3])
        self.assertNotIn("scenes", c.capture_preset()["trailer"])
        with patch.object(c.player, "show") as show:
            c.trailer.whole.click()
            self.wait_job()
            self.assertTrue(show.called)
        reopened = self.host.editor(self.source).sequence_controller
        self.assertEqual(reopened.cfg["trailer"]["scenes"], scenes)
        self.assertTrue(reopened.cfg["trailer"]["enabled"])
        self.assertEqual(self.gui.current_segments, [])
