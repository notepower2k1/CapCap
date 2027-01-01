"""Unit and offscreen Qt tests for the compact toggleable next-step guidance bar."""

from __future__ import annotations

import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[1]
for directory in (ROOT, ROOT / "app", ROOT / "ui"):
    if str(directory) not in sys.path:
        sys.path.insert(0, str(directory))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QCheckBox, QLabel, QPushButton, QVBoxLayout, QWidget

from ui.i18n import set_language
from ui.widgets.next_step_banner import (
    NEXT_STEP_SETTINGS_KEY,
    NextStepBanner,
    compute_next_step_hint,
    parse_bool_setting,
)


class _MemorySettings:
    def __init__(self, values=None):
        self.values = dict(values or {})
        self.synced = 0

    def value(self, key, default=None):
        return self.values.get(key, default)

    def setValue(self, key, value):
        self.values[key] = value

    def sync(self):
        self.synced += 1


class ParseBoolSettingTests(unittest.TestCase):
    def test_defaults_true_for_none_unknown_and_empty(self):
        self.assertTrue(parse_bool_setting(None))
        self.assertTrue(parse_bool_setting(None, default=False) is False)
        self.assertTrue(parse_bool_setting(""))
        self.assertFalse(parse_bool_setting("", default=False))
        self.assertTrue(parse_bool_setting("maybe"))
        self.assertFalse(parse_bool_setting("maybe", default=False))

    def test_common_true_false_values(self):
        for value in (True, 1, 2.5, "true", "TRUE", "1", "yes", "on", " On "):
            with self.subTest(value=value):
                self.assertTrue(parse_bool_setting(value, default=False))
        for value in (False, 0, 0.0, "false", "FALSE", "0", "no", "off", " Off "):
            with self.subTest(value=value):
                self.assertFalse(parse_bool_setting(value, default=True))


class ComputeNextStepHintTests(unittest.TestCase):
    def setUp(self):
        set_language("en", _MemorySettings())

    def _assert_text_only(self, hint):
        self.assertEqual(set(hint), {"stage", "visible", "message"})

    def test_busy_hides_banner(self):
        hint = compute_next_step_hint({"is_busy": True, "has_video": True})
        self._assert_text_only(hint)
        self.assertEqual(hint, {"stage": "busy", "visible": False, "message": ""})

    def test_select_video_stage(self):
        hint = compute_next_step_hint({})
        self._assert_text_only(hint)
        self.assertEqual(hint["stage"], "select_video")
        self.assertTrue(hint["visible"])
        self.assertEqual(
            hint["message"],
            "Open the Media tab to select a video and start your project.",
        )

    def test_create_transcript_stage_with_and_without_config(self):
        without_cfg = compute_next_step_hint({"has_video": True})
        self._assert_text_only(without_cfg)
        self.assertEqual(without_cfg["stage"], "create_transcript")
        self.assertEqual(
            without_cfg["message"],
            "Click Generate to create subtitles, or adjust the source/AI in More → Settings.",
        )

        with_cfg = compute_next_step_hint(
            {
                "has_video": True,
                "transcription_label": "SenseVoice",
                "translator_label": "Gemini",
            }
        )
        self._assert_text_only(with_cfg)
        self.assertEqual(with_cfg["stage"], "create_transcript")
        self.assertEqual(
            with_cfg["message"],
            "Click Generate to create subtitles (SenseVoice · Gemini), or adjust the source/AI in More → Settings.",
        )

    def test_review_or_translate_stage_with_and_without_saved_context(self):
        no_context = compute_next_step_hint({"has_video": True, "transcript_count": 12})
        self._assert_text_only(no_context)
        self.assertEqual(no_context["stage"], "review_or_translate")
        self.assertEqual(
            no_context["message"],
            "12 source cues ready — optionally run Check transcript (AI) in Language or analyze Context before translating.",
        )

        with_context = compute_next_step_hint(
            {"has_video": True, "transcript_count": 7, "has_context": True}
        )
        self._assert_text_only(with_context)
        self.assertEqual(with_context["stage"], "review_or_translate")
        self.assertEqual(
            with_context["message"],
            "7 source cues ready (context saved) — check transcript in Language if needed, then translate via Generate ▾.",
        )

    def test_generate_voice_stage(self):
        base = {
            "has_video": True,
            "transcript_count": 3,
            "is_translated": True,
            "needs_voice": True,
            "has_voice": False,
        }
        generic = compute_next_step_hint(base)
        self._assert_text_only(generic)
        self.assertEqual(generic["stage"], "generate_voice")
        self.assertEqual(
            generic["message"],
            "Translation ready — review with AI content check (Result assessment) or generate voice in Voice / Generate ▾.",
        )

        labelled = compute_next_step_hint({**base, "voice_label": "Piper Voice"})
        self._assert_text_only(labelled)
        self.assertEqual(
            labelled["message"],
            "Translation ready — review with AI content check (Result assessment) or generate voice (Piper Voice) in Voice / Generate ▾.",
        )

    def test_regenerate_dirty_voice_stage(self):
        hint = compute_next_step_hint(
            {
                "has_video": True,
                "transcript_count": 3,
                "is_translated": True,
                "needs_voice": True,
                "has_voice": True,
                "dirty_tts_count": 4,
            }
        )
        self._assert_text_only(hint)
        self.assertEqual(hint["stage"], "regenerate_dirty_voice")
        self.assertEqual(
            hint["message"],
            "4 edited subtitle cue(s) need updated voiceover — regenerate TTS for edited lines before exporting.",
        )

    def test_ready_to_export_and_subtitles_only_skips_voice(self):
        ready = compute_next_step_hint(
            {
                "has_video": True,
                "transcript_count": 3,
                "is_translated": True,
                "needs_voice": True,
                "has_voice": True,
            }
        )
        self._assert_text_only(ready)
        self.assertEqual(ready["stage"], "ready_to_export")
        self.assertEqual(
            ready["message"],
            "Ready! Try Fast Preview (5s), check Result assessment, or click Export to render MP4.",
        )

        subtitles_only = compute_next_step_hint(
            {
                "has_video": True,
                "transcript_count": 3,
                "is_translated": True,
                "needs_voice": False,
                "has_voice": False,
            }
        )
        self._assert_text_only(subtitles_only)
        self.assertEqual(subtitles_only["stage"], "ready_to_export")


class NextStepBannerWidgetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app._capcap_test_mode = True

    def setUp(self):
        set_language("en", _MemorySettings())

    def test_renders_only_badge_message_and_dismiss_button(self):
        banner = NextStepBanner()
        hint = compute_next_step_hint({"has_video": True, "transcript_count": 5})
        banner.apply_hint(hint, enabled=True)

        badge = banner.findChild(QLabel, "nextStepBadge")
        message = banner.findChild(QLabel, "nextStepMessage")
        buttons = banner.findChildren(QPushButton)

        self.assertEqual(badge.text(), "Next step")
        self.assertEqual(message.text(), hint["message"])
        self.assertEqual(message.toolTip(), hint["message"])
        self.assertTrue(message.wordWrap())
        self.assertEqual(buttons, [banner.dismiss_btn])
        self.assertEqual(banner.dismiss_btn.objectName(), "nextStepDismissBtn")
        self.assertEqual(banner.dismiss_btn.text(), "✕")
        self.assertIsNotNone(banner.card_frame)
        self.assertLessEqual(banner.width(), banner.CARD_MAX_WIDTH)
        self.assertGreaterEqual(banner.height(), 72)
        self.assertFalse(banner.isHidden())

        banner.deleteLater()

    def test_floating_overlay_anchors_top_left_and_follows_parent_resize(self):
        parent = QWidget()
        layout = QVBoxLayout(parent)
        parent.resize(1200, 800)

        banner = NextStepBanner(parent)
        banner.apply_hint(
            compute_next_step_hint({"has_video": True, "transcript_count": 5}),
            enabled=True,
        )
        parent.show()
        QApplication.instance().processEvents()

        self.assertEqual(layout.indexOf(banner), -1)
        self.assertFalse(banner.isHidden())
        self.assertEqual(banner.x(), banner.EDGE_INSET)
        self.assertEqual(banner.y(), banner.EDGE_INSET)
        self.assertLessEqual(banner.geometry().right(), parent.rect().right())
        self.assertLessEqual(banner.geometry().bottom(), parent.rect().bottom())

        banner._manually_moved = True
        banner.move(800, 500)
        parent.resize(600, 400)
        QApplication.instance().processEvents()

        self.assertLessEqual(banner.geometry().right(), parent.rect().right())
        self.assertLessEqual(banner.geometry().bottom(), parent.rect().bottom())

        banner.deleteLater()
        parent.deleteLater()

    def test_mouse_click_on_dismiss_btn_hides_immediately_and_emits(self):
        parent = QWidget()
        parent.resize(1000, 700)

        banner = NextStepBanner(parent)
        banner.apply_hint(
            compute_next_step_hint({"has_video": True, "transcript_count": 5}),
            enabled=True,
        )
        parent.show()
        QApplication.instance().processEvents()

        self.assertFalse(banner.testAttribute(Qt.WA_TranslucentBackground))

        dismissed = []
        banner.dismiss_requested.connect(lambda: dismissed.append(True))

        QTest.mouseClick(banner.dismiss_btn, Qt.LeftButton)

        self.assertTrue(banner.isHidden())
        self.assertEqual(dismissed, [True])

        banner.deleteLater()
        parent.deleteLater()

    def test_emits_dismiss(self):
        banner = NextStepBanner()
        dismissed: list[bool] = []
        banner.dismiss_requested.connect(lambda: dismissed.append(True))

        banner.dismiss_btn.click()
        self.assertEqual(dismissed, [True])
        banner.deleteLater()

    def test_hides_when_disabled_or_hint_invisible(self):
        banner = NextStepBanner()
        banner.apply_hint(compute_next_step_hint({"has_video": True}), enabled=False)
        self.assertTrue(banner.isHidden())

        banner.apply_hint(compute_next_step_hint({"is_busy": True}), enabled=True)
        self.assertTrue(banner.isHidden())

        banner.apply_hint(compute_next_step_hint({"has_video": True}), enabled=True)
        self.assertFalse(banner.isHidden())
        banner.deleteLater()

    def test_identical_apply_hint_does_not_repeat_widget_updates(self):
        class _CountingBanner(NextStepBanner):
            def __init__(self):
                self.visible_calls = []
                super().__init__()

            def setVisible(self, visible):  # noqa: N802 - Qt API
                self.visible_calls.append(bool(visible))
                super().setVisible(visible)

        class _LabelSpy:
            def __init__(self):
                self.text_calls = []
                self.tooltip_calls = []

            def setText(self, text):  # noqa: N802 - Qt API
                self.text_calls.append(text)

            def setToolTip(self, text):  # noqa: N802 - Qt API
                self.tooltip_calls.append(text)

        banner = _CountingBanner()
        spy = _LabelSpy()
        banner.message_label = spy
        hint = compute_next_step_hint({"has_video": True, "transcript_count": 5})

        banner.apply_hint(hint, enabled=True)
        self.assertEqual(len(spy.text_calls), 1)
        self.assertEqual(len(spy.tooltip_calls), 1)
        self.assertEqual(banner.visible_calls, [True])

        banner.apply_hint(hint, enabled=True)
        banner.apply_hint(hint, enabled=True)
        self.assertEqual(len(spy.text_calls), 1)
        self.assertEqual(len(spy.tooltip_calls), 1)
        self.assertEqual(banner.visible_calls, [True])

        changed = {**hint, "message": "Different guidance"}
        banner.apply_hint(changed, enabled=True)
        self.assertEqual(len(spy.text_calls), 2)
        self.assertEqual(len(spy.tooltip_calls), 2)
        self.assertEqual(banner.visible_calls, [True])
        banner.deleteLater()


class MainWindowNextStepMethodsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app._capcap_test_mode = True

    def setUp(self):
        set_language("en", _MemorySettings())

    def _light_gui(self):
        from ui.main_window import VideoTranslatorGUI

        gui = VideoTranslatorGUI.__new__(VideoTranslatorGUI)
        gui.settings = _MemorySettings()
        gui.next_step_banner = NextStepBanner()
        gui.next_step_hints_cb = QCheckBox()
        gui.next_step_hints_cb.setChecked(True)
        gui.video_path_edit = SimpleNamespace(text=lambda: "")
        gui.current_segments = []
        gui.current_translated_segments = []
        gui._translation_phase_complete = lambda: False
        gui.get_output_mode_key = lambda: "both"
        gui.using_existing_audio_source = lambda: False
        gui.resolve_selected_audio_path = lambda: ""
        gui.current_project_state = None
        gui.voice_engine_combo = SimpleNamespace(currentText=lambda: "")
        gui.workflow_tab_buttons = {}
        gui._refresh_next_step_banner()
        return gui

    def test_defaults_true_persists_and_toggles_banner_and_checkbox(self):
        gui = self._light_gui()
        self.assertTrue(gui.is_next_step_hints_enabled())
        self.assertFalse(gui.next_step_banner.isHidden())

        gui.set_next_step_hints_enabled(False)
        self.assertFalse(gui.is_next_step_hints_enabled())
        self.assertFalse(gui.settings.value(NEXT_STEP_SETTINGS_KEY))
        self.assertEqual(gui.settings.synced, 1)
        self.assertFalse(gui.next_step_hints_cb.isChecked())
        self.assertTrue(gui.next_step_banner.isHidden())

        gui.set_next_step_hints_enabled(True)
        self.assertTrue(gui.is_next_step_hints_enabled())
        self.assertTrue(gui.settings.value(NEXT_STEP_SETTINGS_KEY))
        self.assertTrue(gui.next_step_hints_cb.isChecked())
        self.assertFalse(gui.next_step_banner.isHidden())
        gui.next_step_banner.deleteLater()
        gui.next_step_hints_cb.deleteLater()

    def test_collect_state_is_defensive_for_lightweight_objects(self):
        gui = self._light_gui()
        state = gui._collect_next_step_state()
        self.assertFalse(state["is_busy"])
        self.assertFalse(state["has_video"])
        self.assertEqual(state["transcript_count"], 0)
        self.assertFalse(state["is_translated"])
        self.assertEqual(state["transcription_label"], "Whisper")

    def test_dismiss_signal_turns_off_and_syncs_checkbox(self):
        gui = self._light_gui()
        gui.next_step_banner.dismiss_requested.connect(
            lambda: gui.set_next_step_hints_enabled(False)
        )
        gui.next_step_banner.dismiss_btn.click()
        self.assertFalse(gui.is_next_step_hints_enabled())
        self.assertFalse(gui.next_step_hints_cb.isChecked())
        self.assertTrue(gui.next_step_banner.isHidden())
        gui.next_step_banner.deleteLater()
        gui.next_step_hints_cb.deleteLater()

    def test_collect_next_step_state_caches_dialogue_context_by_mtime(self):
        gui = self._light_gui()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            analysis = root / "analysis"
            analysis.mkdir()
            context_path = analysis / "dialogue_context.json"
            context_path.write_text('{"text": "first context"}', encoding="utf-8")
            gui.current_project_state = SimpleNamespace(project_root=str(root))

            with patch(
                "ui.main_window.ProjectService.load_dialogue_context",
                return_value="first context",
            ) as load:
                first = gui._collect_next_step_state()
                second = gui._collect_next_step_state()
                self.assertTrue(first["has_context"])
                self.assertTrue(second["has_context"])
                self.assertEqual(load.call_count, 1)

                context_path.write_text('{"text": "updated context"}', encoding="utf-8")
                current_ns = context_path.stat().st_mtime_ns
                os.utime(context_path, ns=(current_ns + 1_000_000_000, current_ns + 1_000_000_000))

                third = gui._collect_next_step_state()
                self.assertTrue(third["has_context"])
                self.assertEqual(load.call_count, 2)

            missing_root = root / "missing"
            missing_root.mkdir()
            gui.current_project_state = SimpleNamespace(project_root=str(missing_root))
            with patch(
                "ui.main_window.ProjectService.load_dialogue_context",
                return_value="should not load",
            ) as load_missing:
                state = gui._collect_next_step_state()
                self.assertFalse(state["has_context"])
                self.assertEqual(load_missing.call_count, 0)

    def test_refresh_ui_state_uses_live_voice_worker_not_stale_project_steps(self):
        from ui.main_window import VideoTranslatorGUI

        gui = MagicMock()
        gui.video_path_edit.text.return_value = str(Path(__file__).resolve())
        gui.audio_source_edit.text.return_value = ""
        gui.transcript_text.toPlainText.return_value = ""
        gui.translated_text.toPlainText.return_value = ""
        gui.current_project_state = SimpleNamespace(
            project_root="",
            steps={"generate_tts": "running", "mix_audio": "running"},
            settings={},
            artifacts={},
        )
        gui.current_segments = []
        gui.current_translated_segments = []
        gui.video_time_warps = []
        gui._preview_is_playing.return_value = False
        gui._translation_phase_complete.return_value = False
        gui.resolve_selected_audio_path.return_value = ""
        gui.last_translated_srt_path = ""
        gui.get_output_mode_key.return_value = "both"
        gui.get_output_scale_mode_key.return_value = "fit"
        gui.get_output_fill_focus.return_value = (0.5, 0.5)
        gui.get_active_segments.return_value = []
        gui.voice_catalog_entries_all = []
        gui.timeline = None
        gui.has_active_overlay_layers.return_value = False
        gui._selected_logo_layer.return_value = (None, None)
        gui.using_existing_audio_source.return_value = False
        gui._pipeline_active = False
        gui._styled_preview_running = False
        gui.voice_thread = None
        gui.voiceover_thread = None
        gui.export_thread = None
        gui.quick_preview_thread = None
        gui.frame_preview_thread = None
        gui.play_btn = QPushButton()
        gui.stop_btn = QPushButton()
        gui.performance_mode = False
        gui.settings = _MemorySettings()
        gui.next_step_banner = None
        gui.next_step_hints_cb = None

        VideoTranslatorGUI.refresh_ui_state(gui)
        self.assertTrue(gui.play_btn.isEnabled())
        self.assertTrue(gui.stop_btn.isEnabled())

        gui.voice_thread = SimpleNamespace(isRunning=lambda: True)
        VideoTranslatorGUI.refresh_ui_state(gui)
        self.assertFalse(gui.play_btn.isEnabled())
        self.assertFalse(gui.stop_btn.isEnabled())


if __name__ == "__main__":
    unittest.main()
