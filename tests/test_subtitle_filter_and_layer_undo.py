"""Sprint 9.5 subtitle search/replace, visual-layer undo, and cold-load tests."""
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
for directory in (ROOT, ROOT / "app", ROOT / "ui"):
    if str(directory) not in sys.path:
        sys.path.insert(0, str(directory))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QCheckBox, QLabel, QLineEdit

from app.layers.base import LayerType
from app.layers.blur import BlurLayer
from app.layers.image import ImageLayer
from app.layers.mask import MaskLayer
from app.layers.text import TextLayer
from app.layers.timeline import Track
from app.layers.transform import Transform
from app.layers.video import VideoLayer
from ui.main_window import VideoTranslatorGUI
from ui.widgets.subtitle_list_view import SubtitleListView


class _ReplaceStub:
    """Minimal host object for binding VideoTranslatorGUI.replace_all_subtitle_text."""

    def __init__(self, translated_segments):
        self.current_translated_segments = translated_segments
        self.current_segments = []
        self.current_translated_segment_models = []
        self.subtitle_find_edit = QLineEdit()
        self.subtitle_replace_edit = QLineEdit()
        self.subtitle_replace_case_cb = QCheckBox()
        self.subtitle_replace_status_label = QLabel()
        self._voiceover_force_refresh = False
        self._dict_segments_to_models = Mock(return_value=["models"])
        self._sync_hidden_translated_text_from_segments = Mock()
        self._sync_hidden_transcript_text_from_segments = Mock()
        self._reconcile_manual_highlights = Mock()
        self.sync_segment_editor_rows = Mock()
        self.apply_segments_to_timeline = Mock()
        self.schedule_live_subtitle_preview_refresh = Mock()
        self.persist_current_timeline_project_data = Mock()
        self.refresh_ui_state = Mock()


class SubtitleFilterAndLayerUndoTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import test_performance_queue as harness
        cls.harness = harness
        harness.PerformanceQueueTests.setUpClass()
        cls.app = QApplication.instance() or QApplication([])

    @classmethod
    def tearDownClass(cls):
        cls.harness.PerformanceQueueTests.tearDownClass()

    def _make_editor(self):
        host = self.harness.PerformanceQueueTests()
        host.setUp()
        self.addCleanup(host.tearDown)
        return host.editor(host.source())

    @staticmethod
    def _rows():
        return [
            {
                "segment_index": 0, "start": 0.0, "end": 1.0,
                "original": "Hello there", "translated": "Xin chào HERO",
                "speaker": "Alice", "extended_duration": 0.0, "_tts_dirty": True,
            },
            {
                "segment_index": 1, "start": 1.0, "end": 2.0,
                "original": "Second HERO cue", "translated": "Câu hai",
                "speaker": "Bob", "extended_duration": 1.2, "_tts_dirty": False,
            },
            {
                "segment_index": 2, "start": 2.0, "end": 3.0,
                "original": "Third", "translated": "Ba",
                "speaker": "Hero", "extended_duration": 0.0, "_tts_dirty": False,
            },
            {
                "segment_index": 3, "start": 3.0, "end": 4.0,
                "original": "Fourth", "translated": "Bốn",
                "speaker": "Dana", "extended_duration": 0.0, "_tts_dirty": True,
            },
            {
                "segment_index": 4, "start": 4.0, "end": 5.0,
                "original": "Fifth", "translated": "Năm",
                "speaker": "Eve", "extended_duration": 1.2, "_tts_dirty": False,
            },
        ]

    def test_subtitle_list_view_search_and_filter_modes(self):
        view = SubtitleListView()
        rows = self._rows()
        self.assertTrue(view.set_rows(rows))
        self.assertEqual(view.total_count(), 5)
        self.assertEqual(view.visible_count(), 5)

        def visible_indexes():
            model = view.model_obj()
            return [model.segment_index_for_row(i) for i in range(view.visible_count())]

        self.assertTrue(view.set_filter("", "needs_tts"))
        self.assertEqual(visible_indexes(), [0, 3])
        self.assertEqual(view.visible_count(), 2)
        self.assertEqual(view.total_count(), 5)

        self.assertTrue(view.set_filter("", "extended"))
        self.assertEqual(visible_indexes(), [1, 4])

        self.assertTrue(view.set_filter("HeRo", "all"))
        self.assertEqual(visible_indexes(), [0, 1, 2])
        self.assertEqual(view.visible_count(), 3)
        self.assertEqual(view.total_count(), 5)

        self.assertTrue(view.set_filter("#4", "all"))
        self.assertEqual(visible_indexes(), [3])

        # Membership refreshes dynamically as cue state changes.
        self.assertTrue(view.set_filter("", "needs_tts"))
        self.assertEqual(visible_indexes(), [0, 3])
        self.assertTrue(view.update_row(2, dict(rows[2], _tts_dirty=True)))
        self.assertEqual(visible_indexes(), [0, 2, 3])
        self.assertEqual(view.visible_count(), 3)
        self.assertTrue(view.update_row(0, dict(rows[0], _tts_dirty=False)))
        self.assertEqual(visible_indexes(), [2, 3])
        self.assertEqual(view.total_count(), 5)

    def test_replace_all_subtitle_text_marks_dirty_and_handles_case(self):
        replacement = r"C:\new\voice"
        segments = [
            {
                "start": 0.0, "end": 1.0, "text": "Hello world",
                "tts_text": "hello old", "_wav_path": "a.wav", "voice_edited": True,
            },
            {
                "start": 1.0, "end": 2.0, "text": "HELLO World hello",
                "tts_text": "old", "_wav_path": "b.wav",
            },
            {
                "start": 2.0, "end": 3.0, "text": "Nothing here",
                "tts_text": "safe", "_wav_path": "c.wav",
            },
        ]
        stub = _ReplaceStub(segments)
        stub.subtitle_find_edit.setText("hello")
        stub.subtitle_replace_edit.setText(replacement)

        replaced = VideoTranslatorGUI.replace_all_subtitle_text(stub)
        self.assertEqual(replaced, 2)
        self.assertEqual(segments[0]["text"], replacement + " world")
        self.assertEqual(segments[1]["text"], replacement + " World " + replacement)
        self.assertEqual(segments[2]["text"], "Nothing here")
        for index in (0, 1):
            self.assertTrue(segments[index]["_tts_dirty"])
            self.assertFalse(segments[index]["voice_edited"])
            self.assertNotIn("tts_text", segments[index])
            self.assertNotIn("_wav_path", segments[index])
            self.assertIn("\\", segments[index]["text"])
        self.assertIn("tts_text", segments[2])
        self.assertIn("_wav_path", segments[2])
        self.assertNotIn("_tts_dirty", segments[2])
        self.assertIn("2", stub.subtitle_replace_status_label.text())
        stub.sync_segment_editor_rows.assert_called_once()
        stub.apply_segments_to_timeline.assert_called_once()
        stub._sync_hidden_translated_text_from_segments.assert_called_once()
        self.assertEqual(stub._reconcile_manual_highlights.call_count, 2)

        case_segments = [
            {"start": 0.0, "end": 1.0, "text": "Hello hello", "tts_text": "x", "_wav_path": "d.wav"},
            {"start": 1.0, "end": 2.0, "text": "HELLO", "tts_text": "y", "_wav_path": "e.wav"},
            {"start": 2.0, "end": 3.0, "text": "hello", "tts_text": "z", "_wav_path": "f.wav"},
        ]
        case_stub = _ReplaceStub(case_segments)
        case_stub.subtitle_find_edit.setText("hello")
        case_stub.subtitle_replace_edit.setText("X")
        case_stub.subtitle_replace_case_cb.setChecked(True)

        replaced = VideoTranslatorGUI.replace_all_subtitle_text(case_stub)
        self.assertEqual(replaced, 2)
        self.assertEqual(case_segments[0]["text"], "Hello X")
        self.assertEqual(case_segments[1]["text"], "HELLO")
        self.assertEqual(case_segments[2]["text"], "X")
        self.assertNotIn("_tts_dirty", case_segments[1])
        self.assertTrue(case_segments[0]["_tts_dirty"])
        self.assertTrue(case_segments[2]["_tts_dirty"])
        self.assertIn("2", case_stub.subtitle_replace_status_label.text())

    @staticmethod
    def _install_visual_tracks(editor):
        model = editor.timeline._timeline
        video_layer = VideoLayer(name="Video", source="source.mp4", start=0.0, end=2.0)
        logo_layer = ImageLayer(
            name="Logo", source=str(ROOT / "assets" / "capcap.png"),
            start=0.0, end=2.0, transform=Transform(x=25.0, y=25.0),
        )
        text_layer = TextLayer(
            name="Caption", text="Hello", start=0.0, end=2.0,
            transform=Transform(x=50.0, y=50.0),
        )
        mask_layer = MaskLayer(name="Mask", start=0.0, end=2.0)
        blur_layer = BlurLayer(name="Blur", start=0.0, end=2.0)
        v1 = Track(name="V1 Video", type=LayerType.VIDEO, layers=[video_layer])
        l1 = Track(name="L1 Logo", type=LayerType.IMAGE, layers=[logo_layer])
        t1 = Track(name="T1 Text", type=LayerType.TEXT, layers=[text_layer])
        m1 = Track(name="M1", type=LayerType.MASK, layers=[mask_layer])
        b1 = Track(name="B1", type=LayerType.BLUR, layers=[blur_layer])
        model.tracks[:] = [v1, l1, t1, m1, b1]
        editor._timeline_timing_undo_stack = []
        editor._timeline_timing_redo_stack = []
        editor._visual_layer_drag_before = None
        editor.timeline._selected_layer_id = logo_layer.id
        return {
            "model": model, "v1": v1, "video": video_layer,
            "l1": l1, "logo": logo_layer, "t1": t1, "text": text_layer,
        }

    def test_visual_layer_undo_redo_for_delete_and_drag(self):
        editor = self._make_editor()
        with patch.object(editor, "persist_current_timeline_project_data"), \
                patch.object(editor, "schedule_timeline_project_persist"), \
                patch.object(editor, "refresh_timed_layer_preview"), \
                patch.object(editor, "refresh_ui_state"), \
                patch.object(editor, "apply_preview_blur_region", create=True), \
                patch.object(editor, "_apply_mask_to_preview", create=True), \
                patch.object(editor, "_show_default_inspector", create=True), \
                patch.object(editor, "on_timeline_layer_selected", create=True), \
                patch.object(editor, "_preview_is_playing", return_value=False), \
                patch.object(editor.timeline, "_redraw", create=True):
            state = self._install_visual_tracks(editor)
            model, v1, video_layer, logo_layer = (
                state["model"], state["v1"], state["video"], state["logo"],
            )

            editor._delete_logo_layer(logo_layer)
            self.assertEqual(editor._timeline_timing_undo_stack[-1]["type"], "visual_layers")
            self.assertFalse(any(track.name == "L1 Logo" for track in model.tracks))
            self.assertTrue(any(track is v1 for track in model.tracks))

            self.assertTrue(editor.undo_last_timeline_timing_edit())
            restored = next(track for track in model.tracks if track.name == "L1 Logo")
            self.assertEqual(len(restored.layers), 1)
            self.assertEqual(restored.layers[0].id, logo_layer.id)
            self.assertEqual(restored.layers[0].source, logo_layer.source)
            self.assertAlmostEqual(restored.layers[0].transform.x, 25.0)
            self.assertAlmostEqual(restored.layers[0].transform.y, 25.0)
            self.assertTrue(any(track is v1 for track in model.tracks))
            self.assertIs(v1.layers[0], video_layer)

            self.assertTrue(editor.redo_last_timeline_timing_edit())
            self.assertFalse(any(track.name == "L1 Logo" for track in model.tracks))
            self.assertTrue(any(track is v1 for track in model.tracks))
            self.assertIs(v1.layers[0], video_layer)

            # Drag scenario: undo restores the pre-drag transform, redo reapplies it.
            state = self._install_visual_tracks(editor)
            model, v1, video_layer, logo_layer = (
                state["model"], state["v1"], state["video"], state["logo"],
            )
            editor._on_logo_moved(logo_layer, 0.4, 0.3, 0.2, 0.2)
            self.assertAlmostEqual(logo_layer.transform.x, 40.0)
            self.assertAlmostEqual(logo_layer.transform.y, 30.0)
            editor._on_visual_layer_edit_finished()
            self.assertEqual(editor._timeline_timing_undo_stack[-1]["type"], "visual_layers")

            self.assertTrue(editor.undo_last_timeline_timing_edit())
            restored = next(track for track in model.tracks if track.name == "L1 Logo")
            self.assertEqual(restored.layers[0].id, logo_layer.id)
            self.assertAlmostEqual(restored.layers[0].transform.x, 25.0)
            self.assertAlmostEqual(restored.layers[0].transform.y, 25.0)
            self.assertTrue(any(track is v1 for track in model.tracks))
            self.assertIs(v1.layers[0], video_layer)

            self.assertTrue(editor.redo_last_timeline_timing_edit())
            redone = next(track for track in model.tracks if track.name == "L1 Logo")
            self.assertAlmostEqual(redone.layers[0].transform.x, 40.0)
            self.assertAlmostEqual(redone.layers[0].transform.y, 30.0)
            self.assertIs(v1.layers[0], video_layer)

    def test_cold_project_load_suppresses_hidden_editor_reparse_and_syncs_once(self):
        hidden_calls = []
        original_hidden_sync = VideoTranslatorGUI.sync_segment_editor_from_hidden_text

        def tracked_hidden_sync(gui):
            hidden_calls.append(1)
            return original_hidden_sync(gui)

        with patch.object(
            VideoTranslatorGUI,
            "sync_segment_editor_from_hidden_text",
            tracked_hidden_sync,
        ):
            host = self.harness.PerformanceQueueTests()
            host.setUp()
            self.addCleanup(host.tearDown)
            video = host.source()
            editor = host.editor(video)
            hidden_calls.clear()

            state = getattr(editor, "current_project_state", None)
            if state is None:
                state = host.service.ensure_project(str(video))

            segments = [
                {"start": 0.0, "end": 1.0, "text": "Hello world"},
                {"start": 1.0, "end": 2.5, "text": "Second cue"},
            ]
            translated_segments = [
                {"start": 0.0, "end": 1.0, "text": "Xin chào"},
                {"start": 1.0, "end": 2.5, "text": "Câu hai"},
            ]
            context = {
                "artifacts": {},
                "last_original_srt_path": "",
                "last_translated_srt_path": "",
                "last_extracted_audio": "",
                "last_vocals_path": "",
                "last_music_path": "",
                "last_voice_vi_path": "",
                "last_mixed_vi_path": "",
                "current_segments": [dict(seg) for seg in segments],
                "current_translated_segments": [dict(seg) for seg in translated_segments],
                "current_segment_models": editor._dict_segments_to_models(
                    segments, translated=False,
                ),
                "current_translated_segment_models": editor._dict_segments_to_models(
                    translated_segments, translated=True,
                ),
            }

            rows_calls = []
            original_sync_rows = editor.sync_segment_editor_rows

            def tracked_sync_rows():
                rows_calls.append(1)
                return original_sync_rows()

            editor.sync_segment_editor_rows = tracked_sync_rows
            with patch.object(
                type(editor.project_bridge), "load_context", return_value=context,
            ):
                editor.load_project_context(state)

            self.assertEqual(hidden_calls, [])
            self.assertLessEqual(len(rows_calls), 1)
            self.assertIn("Hello world", editor.transcript_text.toPlainText())
            self.assertIn("Xin chào", editor.translated_text.toPlainText())
            self.assertFalse(getattr(editor, "_syncing_hidden_editor_text", False))
            self.assertEqual(len(editor.current_segments), 2)
            self.assertEqual(len(editor.current_translated_segments), 2)


if __name__ == "__main__":
    unittest.main()
