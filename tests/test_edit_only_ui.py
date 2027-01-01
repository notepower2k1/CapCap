"""Edit-only UI gating and preflight checks in the real desktop editor (Qt offscreen)."""
import os
import sys
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).parent))

from PySide6.QtGui import QAction
from PySide6.QtWidgets import QMessageBox

import test_performance_queue as harness
from i18n import t
from main_window import VideoTranslatorGUI
from performance_editor import PerformanceEditor
from services import processing_queue as queue


class EditOnlyUiTests(unittest.TestCase):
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
        self.video = self.host.source("input.mp4")

    def desktop_editor(self, video=None):
        return self.host.editor(video or self.video, cls=VideoTranslatorGUI)

    def _clear_transcript_and_voice(self, gui):
        gui.transcript_text.clear()
        gui.translated_text.clear()
        gui.current_segments = []
        gui.current_translated_segments = []
        gui.last_translated_srt_path = ""
        gui.last_voice_vi_path = ""
        gui.last_mixed_vi_path = ""
        gui.refresh_ui_state()

    def test_untouched_loaded_video_enables_export_and_5s_preview_and_keeps_ai_prereqs(self):
        gui = self.desktop_editor()
        self._clear_transcript_and_voice(gui)

        self.assertTrue(gui.export_btn.isEnabled())
        self.assertTrue(gui.preview_5s_btn.isEnabled())
        self.assertTrue(gui.preview_frame_btn.isEnabled())
        label = gui.export_btn.text().lower()
        self.assertIn(t("Export").lower(), label)
        for forbidden in ("tts", "voice", "lồng tiếng", "subtitle", "phụ đề"):
            self.assertNotIn(forbidden, label)
        self.assertEqual(
            gui.preview_5s_btn.toolTip(),
            t("Render five seconds with current edits, framing, layers, audio, and optional subtitles"),
        )
        self.assertEqual(gui.workflow_stage_badges["export"].text(), t("Ready to export"))

        # Separate AI and subtitle-dependent actions keep their prerequisites.
        self.assertFalse(gui.translate_btn.isEnabled())
        self.assertFalse(gui.apply_translated_btn.isEnabled())
        self.assertFalse(gui.hybrid_compare_btn.isEnabled())
        if hasattr(gui, "voiceover_btn"):
            self.assertFalse(gui.voiceover_btn.isEnabled())
        if hasattr(gui, "_generate_translate_action"):
            self.assertFalse(gui._generate_translate_action.isEnabled())
        if hasattr(gui, "_generate_tts_action"):
            self.assertFalse(gui._generate_tts_action.isEnabled())

    def test_invalid_missing_and_directory_paths_block_ui_and_wrappers(self):
        gui = self.desktop_editor()
        self._clear_transcript_and_voice(gui)
        missing = str(self.host.root / "missing.mp4")
        directory = str(self.host.root)

        for bad_path in ("", missing, directory):
            gui.video_path_edit.setText(bad_path)
            gui.refresh_ui_state()
            self.assertFalse(gui.export_btn.isEnabled(), bad_path)
            self.assertFalse(gui.preview_5s_btn.isEnabled(), bad_path)
            self.assertFalse(gui.preview_frame_btn.isEnabled(), bad_path)
            self.assertNotEqual(gui.workflow_stage_badges["export"].text(), t("Ready to export"))
            self.assertFalse(gui.workflow_tab_buttons["layout"].isEnabled(), bad_path)

            with patch.object(QMessageBox, "warning") as warn, \
                    patch.object(gui, "_flush_pending_timeline_persist") as flush, \
                    patch.object(gui.preview_controller, "export_final_video") as export_call, \
                    patch.object(gui.preview_controller, "preview_five_seconds") as preview_call, \
                    patch.object(gui.preview_controller, "start_exact_frame_preview") as frame_call:
                gui.export_final_video()
                gui.preview_five_seconds()
                gui.preview_exact_frame()
                self.assertEqual(warn.call_count, 3)
                flush.assert_not_called()
                export_call.assert_not_called()
                preview_call.assert_not_called()
                frame_call.assert_not_called()

    def test_ratio_transform_overlay_music_and_intro_without_transcript_or_tts(self):
        gui = self.desktop_editor()
        self._clear_transcript_and_voice(gui)

        # Ratio / transform only
        if hasattr(gui, "output_ratio_combo"):
            idx = gui.output_ratio_combo.findData("9:16")
            if idx >= 0:
                gui.output_ratio_combo.setCurrentIndex(idx)
        gui._update_video_transform(scale=1.15, offset_x=0.05)
        gui.refresh_ui_state()
        self.assertTrue(gui.export_btn.isEnabled())
        self.assertTrue(gui.preview_5s_btn.isEnabled())

        # Overlay only
        with patch.object(gui, "has_active_overlay_layers", return_value=True):
            gui.refresh_ui_state()
            self.assertTrue(gui.export_btn.isEnabled())
            self.assertTrue(gui.preview_5s_btn.isEnabled())

        # Music track only (no transcript/subtitles/TTS)
        music_track = {"path": str(self.video), "volume": 100, "muted": False}
        with patch.object(gui, "_music_audio_tracks", return_value=[music_track]):
            gui.refresh_ui_state()
            self.assertTrue(gui.export_btn.isEnabled())
            self.assertTrue(gui.preview_5s_btn.isEnabled())

        # Intro sequence only
        c = gui.sequence_controller
        c._set_path("intro", str(self.video))
        c.checks["intro"].setChecked(True)
        gui.refresh_ui_state()
        self.assertTrue(c.enabled())
        self.assertTrue(gui.export_btn.isEnabled())
        self.assertTrue(gui.preview_5s_btn.isEnabled())

    def test_active_workflows_and_review_protections(self):
        gui = self.desktop_editor()
        self._clear_transcript_and_voice(gui)
        gui.preview_5s_action = QAction("Fast Preview", gui)

        running = SimpleNamespace(isRunning=lambda: True)
        idle = SimpleNamespace(isRunning=lambda: False)

        # Export thread running blocks export button + wrapper
        gui.export_thread = running
        gui.refresh_ui_state()
        self.assertFalse(gui.export_btn.isEnabled())
        self.assertNotEqual(gui.workflow_stage_badges["export"].text(), t("Ready to export"))
        with patch.object(gui.preview_controller, "export_final_video") as export_call:
            gui.export_final_video()
            export_call.assert_not_called()
        # Simulate on_export_finished clearing worker and returning error
        def _fake_export_finish(_out, _err):
            gui.export_thread = None
            gui.current_project_state.steps["export"] = "failed"
        with patch.object(gui.preview_controller, "on_export_finished", side_effect=_fake_export_finish):
            gui.on_export_finished("", "boom")
        self.assertTrue(gui.export_btn.isEnabled())
        self.assertEqual(gui.workflow_stage_badges["export"].text(), t("Ready to export"))

        # Quick preview thread running blocks preview button/action + wrapper
        gui.quick_preview_thread = running
        gui.refresh_ui_state()
        self.assertFalse(gui.preview_5s_btn.isEnabled())
        self.assertFalse(gui.preview_5s_action.isEnabled())
        with patch.object(gui.preview_controller, "preview_five_seconds") as preview_call:
            gui.preview_five_seconds()
            preview_call.assert_not_called()
        def _fake_preview_finish(_out, _err):
            gui.quick_preview_thread = None
        with patch.object(gui.preview_controller, "on_quick_preview_ready", side_effect=_fake_preview_finish):
            gui.on_quick_preview_ready("", "boom")
        self.assertTrue(gui.preview_5s_btn.isEnabled())
        self.assertTrue(gui.preview_5s_action.isEnabled())

        # Frame preview running flag/thread blocks frame preview button + wrapper
        gui._frame_preview_running = True
        gui.refresh_ui_state()
        self.assertFalse(gui.preview_frame_btn.isEnabled())
        with patch.object(gui.preview_controller, "start_exact_frame_preview") as frame_call:
            gui.preview_exact_frame()
            frame_call.assert_not_called()
        def _fake_frame_finish(_out, _err):
            gui._frame_preview_running = False
            gui.frame_preview_thread = None
        with patch.object(gui.preview_controller, "on_exact_frame_ready", side_effect=_fake_frame_finish):
            gui.on_exact_frame_ready("", "boom")
        self.assertTrue(gui.preview_frame_btn.isEnabled())

        gui.frame_preview_thread = running
        gui.refresh_ui_state()
        self.assertFalse(gui.preview_frame_btn.isEnabled())
        gui.frame_preview_thread = idle
        gui.refresh_ui_state()
        self.assertTrue(gui.preview_frame_btn.isEnabled())

        # Stale saved step=running after reopen (no live voice_thread) must NOT permanently block
        for step_name in ("generate_tts", "mix_audio"):
            gui.current_project_state.steps[step_name] = "running"
            gui.voice_thread = None
            gui.refresh_ui_state()
            self.assertTrue(gui.export_btn.isEnabled(), step_name)
            self.assertTrue(gui.preview_5s_btn.isEnabled(), step_name)
            self.assertTrue(gui.preview_5s_action.isEnabled(), step_name)
            self.assertTrue(gui.preview_frame_btn.isEnabled(), step_name)
            self.assertEqual(gui.workflow_stage_badges["export"].text(), t("Ready to export"))
            gui.current_project_state.steps[step_name] = "done"

        # Live voice_thread running blocks export, 5s preview, and frame preview
        gui.voice_thread = running
        gui.refresh_ui_state()
        self.assertFalse(gui.export_btn.isEnabled())
        self.assertFalse(gui.preview_5s_btn.isEnabled())
        self.assertFalse(gui.preview_5s_action.isEnabled())
        self.assertFalse(gui.preview_frame_btn.isEnabled())
        self.assertNotEqual(gui.workflow_stage_badges["export"].text(), t("Ready to export"))
        with patch.object(gui.preview_controller, "export_final_video") as export_call, \
                patch.object(gui.preview_controller, "preview_five_seconds") as preview_call, \
                patch.object(gui.preview_controller, "start_exact_frame_preview") as frame_call:
            gui.export_final_video()
            gui.preview_five_seconds()
            gui.preview_exact_frame()
            export_call.assert_not_called()
            preview_call.assert_not_called()
            frame_call.assert_not_called()
        gui.voice_thread = idle

        # Active pipeline blocks all three + generate
        gui._pipeline_active = True
        gui.refresh_ui_state()
        self.assertFalse(gui.export_btn.isEnabled())
        self.assertFalse(gui.preview_5s_btn.isEnabled())
        self.assertFalse(gui.preview_frame_btn.isEnabled())
        self.assertFalse(gui.run_all_btn.isEnabled())
        self.assertNotEqual(gui.workflow_stage_badges["export"].text(), t("Ready to export"))
        gui._pipeline_active = False

        # Processing queue busy blocks both
        self.assertTrue(queue.acquire("test"))
        try:
            gui.refresh_ui_state()
            self.assertFalse(gui.export_btn.isEnabled())
            self.assertFalse(gui.preview_5s_btn.isEnabled())
            self.assertNotEqual(gui.workflow_stage_badges["export"].text(), t("Ready to export"))
            with patch.object(gui.preview_controller, "export_final_video") as export_call, \
                    patch.object(gui.preview_controller, "preview_five_seconds") as preview_call:
                gui.export_final_video()
                gui.preview_five_seconds()
                export_call.assert_not_called()
                preview_call.assert_not_called()
        finally:
            queue.release("test")

        # Idle workers restore enabled state
        gui.export_thread = idle
        gui.quick_preview_thread = idle
        gui.refresh_ui_state()
        self.assertTrue(gui.export_btn.isEnabled())
        self.assertTrue(gui.preview_5s_btn.isEnabled())

        # Playback review_mode keeps existing edit locks intact
        with patch.object(gui, "_preview_is_playing", return_value=True):
            gui.refresh_ui_state()
            self.assertFalse(gui.inspector_stack.isEnabled())
            self.assertFalse(gui.blur_area_btn.isEnabled())
            self.assertFalse(gui.add_music_layer_btn.isEnabled())
            self.assertFalse(gui.timeline_undo_btn.isEnabled())
            self.assertFalse(gui.timeline_redo_btn.isEnabled())

    def test_valid_wrappers_delegate_and_flush_on_export(self):
        gui = self.desktop_editor()
        self._clear_transcript_and_voice(gui)

        with patch.object(gui, "_flush_pending_timeline_persist") as flush, \
                patch.object(gui.preview_controller, "export_final_video") as export_call, \
                patch.object(gui.preview_controller, "preview_five_seconds") as preview_call, \
                patch.object(gui.preview_controller, "start_exact_frame_preview") as frame_call:
            gui.export_final_video()
            gui.preview_five_seconds()
            gui.preview_exact_frame()
            flush.assert_called_once()
            export_call.assert_called_once()
            preview_call.assert_called_once()
            frame_call.assert_called_once()

    def test_edit_only_vietnamese_translations(self):
        import i18n
        prev = i18n.get_language()
        try:
            i18n.set_language("vi")
            keys = (
                "Render five seconds with current edits, framing, layers, audio, and optional subtitles",
                "Original video (Edit only)",
                "Original + Music",
                "Music only",
                "Original + Dubbed + Music",
                "Dubbed + Music",
                "Original + Dubbed",
                "Dubbed",
                "Music",
                "Exporting video...",
                "Muxing audio into the video...",
                "Muxing audio with the source video...",
                "Failed to render the output video.",
            )
            for key in keys:
                self.assertNotEqual(i18n.t(key), key, key)
        finally:
            i18n.set_language(prev)

    def test_performance_editor_keeps_hidden_actions_and_legacy_gating(self):
        editor = self.host.editor(self.video, cls=PerformanceEditor)
        self._clear_transcript_and_voice(editor)
        self.assertTrue(editor.export_btn.isHidden())
        self.assertTrue(editor.preview_5s_btn.isHidden())
        self.assertFalse(editor.export_btn.isEnabled())
        self.assertNotEqual(editor.workflow_stage_badges["export"].text(), t("Ready to export"))


if __name__ == "__main__":
    unittest.main()
