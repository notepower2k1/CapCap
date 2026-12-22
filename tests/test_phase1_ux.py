import os
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
for folder in (ROOT, ROOT / "app", ROOT / "ui"):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))

from PySide6.QtCore import Qt
from PySide6.QtGui import QAction, QTextCursor
from PySide6.QtWidgets import QApplication, QCheckBox, QLabel, QLineEdit, QTextEdit, QVBoxLayout, QWidget

from app.layers.base import LayerType
from app.layers.blur import BlurLayer
from app.layers.dub_subtitle import DubSubtitleLayer
from app.layers.image import ImageLayer
from app.layers.mask import MaskLayer
from app.layers.sync_bridge import sync_layers_to_segments, sync_segments_to_dub_subtitle_layers
from app.layers.text import TextLayer
from app.layers.timeline import Timeline, Track
from app.layers.transform import Transform
from ui.controllers.character_controller import CharacterController
from ui.controllers.subtitle_controller import SubtitleController
from ui.main_window import VideoTranslatorGUI
from ui.utils.layer_style_clipboard import (
    apply_layer_style,
    apply_style_to_track,
    attach_layer_style_actions,
    copy_layer_style,
    sync_layer_style_buttons,
)
from ui.widgets.subtitle_editor_dialog import SubtitleEditorDialog


class _DummyTimeline:
    SEGMENT_GAP = 0.03
    MIN_DUR = 0.1
    MIN_SEGMENT_DURATION = 0.1
    duration = 10_000

    def __init__(self, tracks=()):
        self._timeline = Timeline(tracks=list(tracks), duration=10.0)
        self._selected_layer_id = ""
        self._selected_layer_ids = set()

    def _find_layer_by_id(self, layer_id):
        for tr in self._timeline.tracks:
            for layer in tr.layers:
                if layer.id == layer_id:
                    return tr, layer
        return None, None

    def get_segment_row_index(self, _index):
        return 0

    def set_active_segment_index(self, _index):
        pass

    def _redraw(self):
        pass

    def select_layer(self, layer_id):
        self._selected_layer_id = layer_id


class _LockGuiStub:
    _is_segment_locked = VideoTranslatorGUI._is_segment_locked
    _preserve_locked_segments = VideoTranslatorGUI._preserve_locked_segments
    toggle_selected_subtitle_lock = VideoTranslatorGUI.toggle_selected_subtitle_lock
    replace_all_subtitle_text = VideoTranslatorGUI.replace_all_subtitle_text
    on_timeline_segment_timing_changed = VideoTranslatorGUI.on_timeline_segment_timing_changed
    on_timeline_segment_ripple_move = VideoTranslatorGUI.on_timeline_segment_ripple_move
    can_restore_subtitle_timing = VideoTranslatorGUI.can_restore_subtitle_timing
    _can_merge_selected_subtitle = VideoTranslatorGUI._can_merge_selected_subtitle
    merge_selected_timeline_segment = VideoTranslatorGUI.merge_selected_timeline_segment
    split_selected_timeline_segment = VideoTranslatorGUI.split_selected_timeline_segment
    delete_selected_timeline_segment = VideoTranslatorGUI.delete_selected_timeline_segment
    ripple_nudge_selected_timeline_segment = VideoTranslatorGUI.ripple_nudge_selected_timeline_segment
    _is_text_input_focused = VideoTranslatorGUI._is_text_input_focused
    on_segment_translation_edited = VideoTranslatorGUI.on_segment_translation_edited
    on_segment_spoken_text_edited = VideoTranslatorGUI.on_segment_spoken_text_edited
    use_spoken_text_for_subtitle = VideoTranslatorGUI.use_spoken_text_for_subtitle
    on_segment_voice_speed_changed = VideoTranslatorGUI.on_segment_voice_speed_changed
    add_segment_manual_highlight = VideoTranslatorGUI.add_segment_manual_highlight
    remove_segment_manual_highlight = VideoTranslatorGUI.remove_segment_manual_highlight
    _update_segment_highlight_button_state = VideoTranslatorGUI._update_segment_highlight_button_state
    _apply_subtitle_editor_changes = VideoTranslatorGUI._apply_subtitle_editor_changes

    def __init__(self, segs):
        self.current_segments = [dict(s) for s in segs]
        self.current_translated_segments = [dict(s) for s in segs]
        self.current_segment_models = []
        self.current_translated_segment_models = []
        self._selected_segment_index = 0
        self.video_time_warps = []
        self.timeline = _DummyTimeline()
        sync_segments_to_dub_subtitle_layers(self.timeline._timeline, self.current_translated_segments)
        self.media_player = SimpleNamespace(position=lambda: 500)
        self.subtitle_find_edit = QLineEdit("hello")
        self.subtitle_replace_edit = QLineEdit("bye")
        self.subtitle_replace_case_cb = QCheckBox()
        self.subtitle_replace_status_label = QLabel()
        self.undo_stack = []
        self._voiceover_force_refresh = False
        self._single_line_split_cache = None
        self.processed_artifacts = {}
        self.video_path_edit = SimpleNamespace(text=lambda: "")
        self.logs = []

    def _preview_is_playing(self):
        return False

    def get_active_segments(self):
        return self.current_translated_segments

    def _dict_segments_to_models(self, rows, translated=False):
        return list(rows)

    def _sync_hidden_transcript_text_from_segments(self):
        pass

    def _sync_hidden_translated_text_from_segments(self):
        pass

    def sync_segment_editor_rows(self):
        pass

    def _reconcile_manual_highlights(self, segment):
        pass

    def _normalize_manual_highlight(self, text):
        return " ".join((text or "").split())

    def _sync_segment_highlight_chip_row(self, _index):
        pass

    def _invalidate_dubbed_output_after_subtitle_edit(self):
        pass

    def _regenerate_translated_srt_from_segments(self):
        pass

    def schedule_auto_frame_preview(self):
        pass

    def persist_translation_project_data(self, *_args, **_kwargs):
        pass

    def log(self, message):
        self.logs.append(str(message))

    def apply_segment_to_timeline(self, *_args, **_kwargs):
        pass

    def apply_segments_to_timeline(self):
        sync_segments_to_dub_subtitle_layers(self.timeline._timeline, self.current_translated_segments)

    def schedule_live_subtitle_preview_refresh(self):
        pass

    def persist_current_timeline_project_data(self, **_kw):
        pass

    def refresh_ui_state(self):
        pass

    def _update_subtitle_inspector_summary(self):
        pass

    def _apply_segment_timing(self, seg, start, end):
        seg["start"] = float(start)
        seg["end"] = float(end)

    def _push_timeline_undo_entry(self, entry):
        self.undo_stack.append(entry)

    def _split_selected_overlay_layer(self, _selection=None):
        return False


class Phase1UxTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_sync_bridge_propagates_locked_both_ways(self):
        tl = Timeline(duration=10.0)
        segs = [
            {"start": 0.0, "end": 2.0, "text": "a", "locked": True},
            {"start": 2.5, "end": 4.0, "text": "b", "locked": False},
        ]
        layers = sync_segments_to_dub_subtitle_layers(tl, segs)
        self.assertTrue(layers[0].locked)
        self.assertFalse(layers[1].locked)

        # Flip lock on layer 1 and verify round-trip back to segments.
        layers[1].locked = True
        roundtrip = sync_layers_to_segments(tl)
        self.assertTrue(roundtrip[0]["locked"])
        self.assertTrue(roundtrip[1]["locked"])

    def test_cue_lock_toggle_and_overwrite_guards(self):
        segs = [
            {
                "start": 0.0,
                "end": 2.0,
                "text": "hello one",
                "_completed_timing": {"start": 0.1, "end": 1.9},
            },
            {"start": 2.5, "end": 4.5, "text": "hello two"},
        ]
        gui = _LockGuiStub(segs)
        self.assertFalse(gui._is_segment_locked(0))
        self.assertTrue(gui.toggle_selected_subtitle_lock(True))
        self.assertTrue(gui._is_segment_locked(0))
        self.assertTrue(gui.current_segments[0]["locked"])
        self.assertTrue(gui.current_translated_segments[0]["locked"])
        self.assertTrue(gui.timeline._timeline.tracks[0].layers[0].locked)

        # Replace all skips locked cue 0, updates unlocked cue 1.
        count = gui.replace_all_subtitle_text()
        self.assertEqual(count, 1)
        self.assertEqual(gui.current_translated_segments[0]["text"], "hello one")
        self.assertEqual(gui.current_translated_segments[1]["text"], "bye two")

        # Timing, ripple move, restore, merge, split, delete, ripple nudge all respect lock.
        gui.on_timeline_segment_timing_changed(0, 0.5, 2.2)
        self.assertEqual(gui.current_translated_segments[0]["start"], 0.0)
        gui.on_timeline_segment_ripple_move(0, 0.0, 0.5, 2.0, 0.5)
        self.assertEqual(gui.current_translated_segments[0]["start"], 0.0)
        self.assertFalse(gui.can_restore_subtitle_timing(0))
        self.assertFalse(gui._can_merge_selected_subtitle())
        with patch("ui.main_window.QMessageBox.information") as msg:
            gui.merge_selected_timeline_segment()
            gui.split_selected_timeline_segment()
            gui.delete_selected_timeline_segment()
            self.assertEqual(msg.call_count, 3)
        self.assertEqual(len(gui.current_translated_segments), 2)
        gui.ripple_nudge_selected_timeline_segment(0.5)
        self.assertEqual(gui.current_translated_segments[0]["start"], 0.0)

        # Unlocking cue 0 restores normal behavior.
        self.assertFalse(gui.toggle_selected_subtitle_lock(False))
        self.assertFalse(gui._is_segment_locked(0))
        self.assertTrue(gui._can_merge_selected_subtitle())

    def test_text_input_focus_check_blocks_shortcuts_in_qlineedit(self):
        edit = QLineEdit()
        lbl = QLabel()
        self.assertTrue(VideoTranslatorGUI._is_text_input_focused(SimpleNamespace(focusWidget=lambda: edit)))
        self.assertFalse(VideoTranslatorGUI._is_text_input_focused(SimpleNamespace(focusWidget=lambda: lbl)))

    def test_layer_style_copy_paste_excludes_timing_and_respects_lock(self):
        src = TextLayer(
            id="t1", name="Text 1", start=0.0, end=2.0, text="Title A",
            font_name="Montserrat", font_size=72, font_color="#FFAA00",
            background_color="#112233", background_opacity=0.8,
            metadata={"motion": {"mode": "bounce", "speed": 0.4}},
        )
        dst = TextLayer(id="t2", name="Text 2", start=3.0, end=5.0, text="Title B")
        locked = TextLayer(id="t3", name="Text 3", start=6.0, end=8.0, text="Title C", locked=True)

        payload = copy_layer_style(src, "text")
        self.assertTrue(apply_layer_style(dst, payload))
        self.assertEqual(dst.font_name, "Montserrat")
        self.assertEqual(dst.font_size, 72)
        self.assertEqual(dst.font_color, "#FFAA00")
        self.assertEqual(dst.background_color, "#112233")
        self.assertEqual(dst.metadata["motion"], {"mode": "bounce", "speed": 0.4})
        # Timing, identity, and text remain untouched.
        self.assertEqual((dst.id, dst.start, dst.end, dst.text), ("t2", 3.0, 5.0, "Title B"))
        # Locked layer is skipped.
        self.assertFalse(apply_layer_style(locked, payload))
        self.assertNotEqual(locked.font_name, "Montserrat")

        # Mask preserves image mode & source.
        m_src = MaskLayer(color="#00FF00", mode="solid", pixelate_size=24)
        m_img = MaskLayer(mode="image", source="overlay.png", color="#000000")
        apply_layer_style(m_img, copy_layer_style(m_src, "mask"))
        self.assertEqual(m_img.mode, "image")
        self.assertEqual(m_img.source, "overlay.png")
        self.assertEqual(m_img.color, "#00FF00")

        # Batch apply on track updates only unlocked siblings.
        track = Track(name="T1 Text", type=LayerType.TEXT, layers=[src, dst, locked])
        dst.font_name = "Arial"
        self.assertEqual(apply_style_to_track(src, track, "text"), 1)
        self.assertEqual(dst.font_name, "Montserrat")
        self.assertNotEqual(locked.font_name, "Montserrat")

    def test_layer_style_buttons_push_undo_entry(self):
        l1 = BlurLayer(id="b1", start=0.0, end=2.0, blur_strength=15.0, pixelate=True, pixelate_size=20)
        l2 = BlurLayer(id="b2", start=3.0, end=5.0, blur_strength=5.0, pixelate=False, pixelate_size=8)
        tr = Track(id="tb1", name="B1", type=LayerType.BLUR, layers=[l1, l2])
        tl = _DummyTimeline(tracks=[tr])
        tl.select_layer("b1")
        undo = []
        gui = SimpleNamespace(
            timeline=tl,
            _preview_is_playing=lambda: False,
            _push_timeline_undo_entry=lambda entry: undo.append(entry),
            _finish_overlay_timeline_edit=lambda _tr, _id: None,
        )
        host = QWidget()
        layout = QVBoxLayout(host)
        attach_layer_style_actions(gui, layout, "blur")
        gui.blur_copy_style_btn.click()
        gui.blur_apply_all_style_btn.click()
        self.assertEqual(len(undo), 1)
        self.assertEqual(undo[0]["type"], "overlay_split")
        self.assertTrue(l2.pixelate)
        self.assertEqual(l2.pixelate_size, 20)
        self.assertFalse(undo[0]["before_layers"][1].pixelate)

    def test_batch_style_applies_to_selected_compatible_unlocked_layers(self):
        from ui.i18n import t

        src = TextLayer(
            id="t1", name="Text 1", start=0.0, end=2.0, text="A",
            font_name="Montserrat", font_size=64, font_color="#FFAA00",
        )
        sibling = TextLayer(id="t1b", name="Text 1b", start=3.0, end=4.0, text="Sibling")
        target = TextLayer(id="t2", name="Text 2", start=0.0, end=2.0, text="B")
        locked_target = TextLayer(id="t3", name="Text 3", start=0.0, end=2.0, text="C", locked=True)
        track_locked_target = TextLayer(id="t4", name="Text 4", start=0.0, end=2.0, text="D")
        incompatible = BlurLayer(id="b1", start=0.0, end=2.0, blur_strength=12.0)

        source_track = Track(id="tt1", name="T1", type=LayerType.TEXT, layers=[src, sibling])
        target_track = Track(id="tt2", name="T2", type=LayerType.TEXT, layers=[target, locked_target])
        locked_track = Track(id="tt3", name="T3", type=LayerType.TEXT, layers=[track_locked_target], locked=True)
        blur_track = Track(id="tb1", name="B1", type=LayerType.BLUR, layers=[incompatible])
        tl = _DummyTimeline(tracks=[source_track, target_track, locked_track, blur_track])
        tl.select_layer("t1")
        undo = []
        gui = SimpleNamespace(
            timeline=tl,
            _preview_is_playing=lambda: False,
            _push_timeline_undo_entry=lambda entry: undo.append(entry),
            _finish_overlay_timeline_edit=lambda _tr, _id: None,
        )
        host = QWidget()
        layout = QVBoxLayout(host)
        attach_layer_style_actions(gui, layout, "text")
        gui.text_copy_style_btn.click()

        # Single selection falls back to compatible siblings on the source track.
        tl._selected_layer_ids = {"t1"}
        sync_layer_style_buttons(gui, "text")
        self.assertEqual(gui.text_apply_all_style_btn.text(), t("Apply to All on Track"))
        self.assertEqual(gui.text_apply_all_style_btn.isEnabled(), True)
        gui.text_apply_all_style_btn.click()
        self.assertEqual(sibling.font_name, "Montserrat")
        self.assertNotEqual(target.font_name, "Montserrat")  # not on source track

        # Explicit multi-selection applies across tracks, skipping locked and
        # incompatible layers, and keeps the user's selection intact.
        target.font_name = "Arial"
        sibling.font_name = "Arial"
        tl._selected_layer_ids = {"t1", "t1b", "t2", "t3", "t4", "b1"}
        undo.clear()
        sync_layer_style_buttons(gui, "text")
        self.assertEqual(gui.text_apply_all_style_btn.text(), t("Apply to Selected Layers"))
        self.assertTrue(gui.text_apply_all_style_btn.isEnabled())
        gui.text_apply_all_style_btn.click()
        self.assertEqual(target.font_name, "Montserrat")
        self.assertEqual(target.font_size, 64)
        self.assertEqual(sibling.font_name, "Montserrat")
        self.assertEqual(locked_target.font_name, "Arial")
        self.assertEqual(track_locked_target.font_name, "Arial")
        self.assertEqual(incompatible.blur_strength, 12.0)
        self.assertEqual(len(undo), 2)  # source track + target track only
        self.assertEqual({entry["track_id"] for entry in undo}, {"tt1", "tt2"})
        self.assertEqual(tl._selected_layer_id, "t1")
        self.assertEqual(tl._selected_layer_ids, {"t1", "t1b", "t2", "t3", "t4", "b1"})

        # When only an already-matching track is selected alongside an unchanged
        # sibling track, no no-op undo entry is pushed for the unchanged track.
        sibling.font_name = "Arial"
        undo.clear()
        tl._selected_layer_ids = {"t1", "t1b", "t2"}  # t2 already matches src
        gui.text_apply_all_style_btn.click()
        self.assertEqual(len(undo), 1)
        self.assertEqual(undo[0]["track_id"], "tt1")

    def test_editor_shortcuts_disable_while_text_input_focused(self):
        class _ShortcutHost(QWidget):
            _setup_shortcuts = VideoTranslatorGUI._setup_shortcuts
            _run_editor_shortcut = VideoTranslatorGUI._run_editor_shortcut
            _update_editor_shortcut_state = VideoTranslatorGUI._update_editor_shortcut_state

            def __init__(self):
                super().__init__()
                self.input_focused = False
                self.calls = []
                self.help_guide_action = QAction(self)
                self.inspect_ui_action = QAction(self)
                self.help_guide_action.triggered.connect(lambda: self.calls.append("help"))
                self.inspect_ui_action.triggered.connect(lambda: self.calls.append("inspect"))

            def _is_text_input_focused(self):
                return self.input_focused

            def step_selected_segment(self, delta):
                self.calls.append(("step", delta))

            def split_selected_timeline_segment(self):
                self.calls.append("split")

            def merge_selected_timeline_segment(self):
                self.calls.append("merge")

            def focus_selected_segment_editor(self):
                self.calls.append("focus")

            def _delete_selected_via_shortcut(self):
                self.calls.append("delete")

        host = _ShortcutHost()
        self.addCleanup(host.deleteLater)
        try:
            host._setup_shortcuts()
            self.assertEqual(len(host._editor_shortcuts), 10)
            sequences = {sc.key().toString() for sc in host._editor_shortcuts}
            self.assertTrue(
                {"Alt+Left", "Alt+Right", "F2", "Ctrl+B", "Alt+M", "Alt+R", "Alt+H", "Del", "F1", "Shift+F1"}
                <= sequences
            )
            self.assertTrue(all(sc.isEnabled() for sc in host._editor_shortcuts))

            host.input_focused = True
            host._update_editor_shortcut_state()
            self.assertTrue(all(not sc.isEnabled() for sc in host._editor_shortcuts))
            called = []
            host._run_editor_shortcut(lambda: called.append("blocked"))
            self.assertEqual(called, [])

            host.input_focused = False
            host._update_editor_shortcut_state()
            self.assertTrue(all(sc.isEnabled() for sc in host._editor_shortcuts))
            host._run_editor_shortcut(lambda: called.append("allowed"))
            self.assertEqual(called, ["allowed"])
        finally:
            app = QApplication.instance()
            if app is not None:
                try:
                    app.focusChanged.disconnect(host._update_editor_shortcut_state)
                except Exception:
                    pass

    def test_focus_selected_segment_editor_moves_focus(self):
        class _Editor(QTextEdit):
            def __init__(self, text=""):
                super().__init__(text)
                self.focus_calls = 0

            def setFocus(self, *args):
                self.focus_calls += 1
                super().setFocus(*args)

        editor = _Editor("hello")
        locked_editor = _Editor("locked")
        locked_editor.setReadOnly(True)

        class _Host:
            focus_selected_segment_editor = VideoTranslatorGUI.focus_selected_segment_editor

            def _preview_is_playing(self):
                return False

            def _segment_editor_display_rows(self):
                return [{"segment_index": 0}, {"segment_index": 1}]

            def _get_effective_selected_segment_index(self, _rows):
                return self.selected

            def _find_segment_editor_row(self, index):
                return {"segment_index": index, "translated_editor": self.editors[index]}

        host = _Host()
        host.selected = 0
        host.editors = {0: editor, 1: locked_editor}
        self.assertTrue(host.focus_selected_segment_editor())
        self.assertEqual(editor.focus_calls, 1)
        self.assertEqual(editor.textCursor().position(), len("hello"))

        host.selected = 1
        self.assertFalse(host.focus_selected_segment_editor())
        self.assertEqual(locked_editor.focus_calls, 0)

    def test_locked_cue_blocks_inspector_highlight_speed_and_editor_paths(self):
        segs = [
            {
                "start": 0.0, "end": 2.0, "text": "hello one", "tts_text": "spoken one",
                "voice_speed": 1.25, "manual_highlights": ["hello"], "locked": True,
            },
            {"start": 2.5, "end": 4.5, "text": "hello two"},
        ]
        gui = _LockGuiStub(segs)
        locked_before = dict(gui.current_translated_segments[0])

        editor = QTextEdit()
        editor.setPlainText("hacked")
        gui.on_segment_translation_edited(0, editor)
        self.assertEqual(gui.current_translated_segments[0]["text"], "hello one")
        self.assertEqual(editor.toPlainText(), "hello one")

        spoken_editor = QTextEdit()
        spoken_editor.setPlainText("new spoken")
        gui.on_segment_spoken_text_edited(0, spoken_editor)
        self.assertEqual(gui.current_translated_segments[0]["tts_text"], "spoken one")
        self.assertEqual(spoken_editor.toPlainText(), "spoken one")

        gui.use_spoken_text_for_subtitle(0)
        self.assertEqual(gui.current_translated_segments[0]["text"], "hello one")
        gui.on_segment_voice_speed_changed(0, 1.9)
        self.assertEqual(gui.current_translated_segments[0]["voice_speed"], 1.25)

        editor.setPlainText("hello one")
        cursor = editor.textCursor()
        cursor.setPosition(0)
        cursor.setPosition(5, QTextCursor.KeepAnchor)
        editor.setTextCursor(cursor)
        gui.add_segment_manual_highlight(0, editor)
        self.assertEqual(gui.current_translated_segments[0]["manual_highlights"], ["hello"])
        gui.remove_segment_manual_highlight(0, "hello")
        self.assertEqual(gui.current_translated_segments[0]["manual_highlights"], ["hello"])

        # Bullet editor applying mixed locked/unlocked changes preserves locked cue.
        with patch("ui.main_window.QMessageBox.information") as info:
            ok = gui._apply_subtitle_editor_changes([
                {"original_index": 0, "text": "hacked", "deleted": False},
                {"original_index": 1, "text": "hello there", "deleted": False},
            ])
        self.assertTrue(ok)
        self.assertTrue(info.called)
        self.assertEqual(gui.current_translated_segments[0]["text"], "hello one")
        self.assertTrue(gui.current_translated_segments[0]["locked"])
        self.assertEqual(gui.current_translated_segments[1]["text"], "hello there")

        # A call that only tries to change locked cues reports the lock.
        snapshot = [dict(s) for s in gui.current_translated_segments]
        with patch("ui.main_window.QMessageBox.information") as info:
            ok = gui._apply_subtitle_editor_changes([
                {"original_index": 0, "text": "hacked again", "deleted": False},
                {"original_index": 1, "text": "hello there", "deleted": False},
            ])
        self.assertTrue(ok)
        info.assert_called_once()
        self.assertEqual(gui.current_translated_segments, snapshot)
        self.assertEqual(locked_before["text"], "hello one")

    def test_subtitle_editor_dialog_respects_locked_cues(self):
        captured = []
        dialog = SubtitleEditorDialog(
            None,
            [
                {"start": 0.0, "end": 1.0, "text": "locked text", "locked": True},
                {"start": 1.0, "end": 2.0, "text": "hello world"},
            ],
            lambda rows: captured.append(rows) or True,
        )
        self.addCleanup(dialog.deleteLater)
        locked_text_item = dialog.table.item(0, dialog._TEXT_COLUMN)
        delete_item = dialog.table.item(0, dialog._DELETE_COLUMN)
        self.assertFalse(bool(locked_text_item.flags() & Qt.ItemIsEditable))
        self.assertFalse(bool(delete_item.flags() & Qt.ItemIsUserCheckable))
        self.assertTrue(bool(dialog.table.item(1, dialog._TEXT_COLUMN).flags() & Qt.ItemIsEditable))

        dialog.find_edit.setText("hello")
        dialog.replace_edit.setText("hi")
        dialog._replace_all()
        self.assertEqual(dialog.table.item(0, dialog._TEXT_COLUMN).text(), "locked text")
        self.assertEqual(dialog.table.item(1, dialog._TEXT_COLUMN).text(), "hi world")

        # Even if the locked cell is mutated programmatically, _apply keeps original text.
        dialog.table.item(0, dialog._TEXT_COLUMN).setText("bypassed")
        dialog._apply()
        self.assertEqual(len(captured), 1)
        self.assertEqual(captured[0][0]["text"], "locked text")
        self.assertEqual(captured[0][1]["text"], "hi world")

    def test_controllers_preserve_locked_cues(self):
        class _TextStub:
            def __init__(self, text=""):
                self._text = text
                self.set_calls = []

            def toPlainText(self):
                return self._text

            def setText(self, value):
                self._text = value
                self.set_calls.append(value)

        segs = [
            {"start": 0.0, "end": 1.0, "text": "locked one", "tts_text": "locked one", "locked": True},
            {"start": 1.0, "end": 2.0, "text": "unlocked two", "tts_text": "unlocked two"},
        ]
        gui = _LockGuiStub(segs)
        gui.translated_text = _TextStub("input")
        gui.keep_timeline_cb = SimpleNamespace(isChecked=lambda: False)
        gui._last_translation_provider = "google"
        gui._completed_translation_provider_label = lambda: "google"
        gui.validate_srt_text = lambda _text, expected_len=None: (
            True,
            [
                {"start": 0.0, "end": 1.0, "text": "NEW zero"},
                {"start": 1.0, "end": 2.0, "text": "NEW one"},
            ],
            "",
        )
        gui.schedule_auto_frame_preview = lambda: None
        gui.persist_translation_project_data = lambda *_a, **_k: None
        gui.sync_segment_editor_rows = lambda: None
        gui.get_project_temp_dir = lambda _name: ""
        gui.subtitle_single_line_cb = None
        gui._rewrite_dialog = None
        gui.format_to_srt = lambda rows: "SRT\n" + "\n".join(str(r.get("text", "")) for r in rows)

        controller = SimpleNamespace(gui=gui)
        import types
        controller._validate_rewrite_srt = types.MethodType(
            SubtitleController._validate_rewrite_srt, controller
        )
        controller._expand_rewrite_segments_for_current_layout = types.MethodType(
            SubtitleController._expand_rewrite_segments_for_current_layout, controller
        )
        ok = SubtitleController.apply_edited_translation(
            controller, show_message=False, force_apply=False
        )
        self.assertTrue(ok)
        self.assertEqual(gui.current_translated_segments[0]["text"], "locked one")
        self.assertTrue(gui.current_translated_segments[0]["locked"])
        self.assertEqual(gui.current_translated_segments[1]["text"], "NEW one")

        # Rewrite preview path also keeps locked cues intact.
        gui._rewrite_preview_edit = _TextStub("preview srt")
        gui._rewrite_source_segments = [dict(s) for s in segs]
        gui._rewrite_selected_indices = [0, 1]
        gui._rewrite_selected_segment_index = -1
        gui.last_translated_srt_path = ""
        gui.processed_artifacts = {}
        gui.video_path_edit = SimpleNamespace(text=lambda: "")
        with patch("ui.controllers.subtitle_controller.QMessageBox.information") as info:
            SubtitleController.apply_rewrite_preview(controller)
        self.assertTrue(info.called)
        self.assertEqual(gui.current_translated_segments[0]["text"], "locked one")
        self.assertEqual(gui.current_translated_segments[1]["text"], "NEW one")

        # Single-cue rewrite targeting a locked cue notifies and leaves state untouched.
        gui._rewrite_selected_indices = []
        gui._rewrite_selected_segment_index = 0
        gui._rewrite_preview_edit = _TextStub("preview single")
        with patch("ui.controllers.subtitle_controller.QMessageBox.information") as info:
            SubtitleController.apply_rewrite_preview(controller)
        info.assert_called_once()
        self.assertEqual(gui.current_translated_segments[0]["text"], "locked one")

        # Character episode translation apply skips locked cues and shared TTS groups.
        char_segs = [
            {
                "start": 0.0, "end": 1.0, "text": "old0", "tts_text": "old0",
                "tts_group_id": "g1", "locked": True, "metadata": {},
            },
            {
                "start": 1.0, "end": 2.0, "text": "old1", "tts_text": "old1",
                "tts_group_id": "g1", "metadata": {},
            },
        ]
        char_gui = _LockGuiStub(char_segs)
        state = SimpleNamespace(settings={}, mode="both")
        state.set_setting = lambda key, value: state.settings.__setitem__(key, value)
        char_gui.current_project_state = state
        char_controller = SimpleNamespace(
            gui=char_gui,
            _sync_open_episode_translation_ui=lambda rows, after_persist=None: (
                after_persist() if after_persist else None
            ),
            _save_project_state=lambda _state: None,
        )
        digest = CharacterController.apply_open_episode_translations(
            char_controller, {0: "NEW0", 1: "NEW1"}
        )
        self.assertIsInstance(digest, str)
        self.assertEqual(char_gui.current_translated_segments[0]["text"], "old0")
        self.assertNotIn("_tts_dirty", char_gui.current_translated_segments[0])
        self.assertEqual(char_gui.current_translated_segments[1]["text"], "NEW1")
        self.assertTrue(char_gui.current_translated_segments[1]["_tts_dirty"])

        # Restoring an episode translation snapshot also keeps currently locked cues.
        char_controller._restore_episode_settings = lambda *_args: None
        restored = CharacterController.restore_open_episode_translations(
            char_controller,
            {
                "pre_translated": [
                    {"start": 0.0, "end": 1.0, "text": "pre0", "tts_text": "pre0"},
                    {"start": 1.0, "end": 2.0, "text": "pre1", "tts_text": "pre1"},
                ],
                "pre_settings": {},
            },
        )
        self.assertTrue(restored)
        self.assertEqual(char_gui.current_translated_segments[0]["text"], "old0")
        self.assertTrue(char_gui.current_translated_segments[0]["locked"])
        self.assertEqual(char_gui.current_translated_segments[1]["text"], "pre1")


if __name__ == "__main__":
    unittest.main()
