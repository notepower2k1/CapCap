"""Auto-ducking UI controls and Subtitle Merge Next tests."""
import copy
import os
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
for directory in (ROOT, ROOT / "app", ROOT / "ui"):
    if str(directory) not in sys.path:
        sys.path.insert(0, str(directory))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

import test_performance_queue as harness
from ui.main_window import VideoTranslatorGUI


class SubtitleMergeAndDuckingUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        harness.PerformanceQueueTests.setUpClass()
        cls.app = QApplication.instance() or QApplication([])

    @classmethod
    def tearDownClass(cls):
        harness.PerformanceQueueTests.tearDownClass()

    def setUp(self):
        self.host = harness.PerformanceQueueTests()
        self.host.setUp()
        self.addCleanup(self.host.tearDown)

    def _editor(self):
        return self.host.editor(self.host.source())

    def test_build_merged_segment_joins_latin_and_cjk_and_marks_tts_dirty(self):
        first = {
            "start": 0.0,
            "end": 1.2,
            "text": "Anh đi đâu",
            "original_text": "Where are you going",
            "tts_text": "Anh đi đâu",
            "_wav_path": "old.wav",
            "_audio_end": 1.4,
            "dubbing_vi": "old-dub",
            "pre_speed_ratio": 1.1,
            "tts_group_id": "group-1",
            "extended_duration": 0.5,
            "time_warp_id": "warp-1",
            "words": [{"word": "Anh", "start": 0.0, "end": 0.3}],
            "manual_highlights": ["Anh"],
            "metadata": {"_wav_path": "old.wav", "_audio_end": 1.4},
        }
        second = {
            "start": 1.2,
            "end": 2.5,
            "text": "mà về muộn thế?",
            "original_text": "and come back late?",
            "words": [{"word": "mà", "start": 1.2, "end": 1.5}],
            "manual_highlights": ["Anh", "muộn"],
        }

        merged = VideoTranslatorGUI._build_merged_segment(first, second)
        self.assertEqual(merged["text"], "Anh đi đâu mà về muộn thế?")
        self.assertEqual(
            merged["original_text"],
            "Where are you going and come back late?",
        )
        self.assertEqual(merged["start"], 0.0)
        self.assertEqual(merged["end"], 2.5)
        self.assertEqual(merged["tts_text"], merged["text"])
        self.assertTrue(merged["_tts_dirty"])
        self.assertFalse(merged["voice_edited"])
        self.assertNotIn("_wav_path", merged)
        self.assertNotIn("_audio_end", merged)
        self.assertNotIn("dubbing_vi", merged)
        self.assertNotIn("pre_speed_ratio", merged)
        self.assertNotIn("tts_group_id", merged)
        self.assertNotIn("extended_duration", merged)
        self.assertNotIn("time_warp_id", merged)
        self.assertNotIn("_wav_path", merged["metadata"])
        self.assertNotIn("_audio_end", merged["metadata"])
        self.assertEqual(len(merged["words"]), 2)
        self.assertEqual(merged["manual_highlights"], ["Anh", "muộn"])

        cjk_merged = VideoTranslatorGUI._build_merged_segment(
            {"start": 0.0, "end": 1.0, "text": "你好"},
            {"start": 1.0, "end": 2.0, "text": "世界"},
        )
        self.assertEqual(cjk_merged["text"], "你好世界")
        self.assertEqual(cjk_merged["start"], 0.0)
        self.assertEqual(cjk_merged["end"], 2.0)
        self.assertTrue(cjk_merged["_tts_dirty"])

    def test_merge_selected_timeline_segment_and_undo_redo(self):
        editor = self._editor()
        editor.current_segments = [
            {"start": 0.0, "end": 1.0, "text": "Anh đi đâu"},
            {"start": 1.0, "end": 2.0, "text": "mà về muộn thế?"},
            {"start": 2.0, "end": 3.0, "text": "Không có gì."},
        ]
        editor.current_translated_segments = [
            {"start": 0.0, "end": 1.0, "text": "Where are you going"},
            {"start": 1.0, "end": 2.0, "text": "and come back late?"},
            {"start": 2.0, "end": 3.0, "text": "Never mind."},
        ]
        editor.current_segment_models = editor._dict_segments_to_models(
            editor.current_segments, translated=False
        )
        editor.current_translated_segment_models = editor._dict_segments_to_models(
            editor.current_translated_segments, translated=True
        )
        editor.apply_segments_to_timeline()
        editor._selected_segment_index = 0
        editor._timeline_timing_undo_stack = []
        editor._timeline_timing_redo_stack = []

        original_current = copy.deepcopy(editor.current_segments)
        original_translated = copy.deepcopy(editor.current_translated_segments)

        editor.merge_selected_timeline_segment()

        self.assertEqual(len(editor.current_segments), 2)
        self.assertEqual(len(editor.current_translated_segments), 2)
        self.assertEqual(
            editor.current_segments[0]["text"],
            "Anh đi đâu mà về muộn thế?",
        )
        self.assertEqual(editor.current_segments[0]["start"], 0.0)
        self.assertEqual(editor.current_segments[0]["end"], 2.0)
        self.assertEqual(editor.current_segments[1]["text"], "Không có gì.")
        self.assertEqual(
            editor.current_translated_segments[0]["text"],
            "Where are you going and come back late?",
        )
        self.assertEqual(editor.current_translated_segments[0]["start"], 0.0)
        self.assertEqual(editor.current_translated_segments[0]["end"], 2.0)
        self.assertEqual(editor.current_translated_segments[1]["text"], "Never mind.")

        merged_current = copy.deepcopy(editor.current_segments)
        merged_translated = copy.deepcopy(editor.current_translated_segments)

        self.assertTrue(editor.undo_last_timeline_timing_edit())
        self.assertEqual(editor.current_segments, original_current)
        self.assertEqual(editor.current_translated_segments, original_translated)

        self.assertTrue(editor.redo_last_timeline_timing_edit())
        self.assertEqual(editor.current_segments, merged_current)
        self.assertEqual(editor.current_translated_segments, merged_translated)

    def test_audio_ducking_ui_controls_enable_label_and_helpers(self):
        editor = self._editor()
        self.assertFalse(editor.audio_ducking_cb.isChecked())
        self.assertFalse(editor._audio_ducking_enabled())
        self.assertFalse(editor.audio_ducking_db_slider.isEnabled())
        self.assertEqual(editor.audio_ducking_db_slider.value(), -10)
        self.assertEqual(editor.audio_ducking_db_label.text(), "-10 dB")
        self.assertEqual(editor._audio_ducking_db(), -10.0)

        editor.audio_ducking_cb.setChecked(True)
        self.assertTrue(editor._audio_ducking_enabled())
        self.assertTrue(editor.audio_ducking_db_slider.isEnabled())
        self.assertEqual(editor.audio_ducking_db_label.text(), "-10 dB")

        editor.audio_ducking_db_slider.setValue(-14)
        self.assertEqual(editor.audio_ducking_db_label.text(), "-14 dB")
        self.assertEqual(editor._audio_ducking_db(), -14.0)
        state = getattr(editor, "current_project_state", None)
        if state is not None:
            self.assertEqual(
                state.settings.get("audio_ducking"),
                {"enabled": True, "amount_db": -14},
            )


if __name__ == "__main__":
    unittest.main()
