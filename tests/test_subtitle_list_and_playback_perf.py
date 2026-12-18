import os
import sys
import unittest
from pathlib import Path
from types import MethodType, SimpleNamespace
from unittest.mock import MagicMock

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "ui"), str(ROOT / "app"), str(ROOT)]
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QApplication,
    QLabel,
    QPushButton,
    QStyleOptionViewItem,
    QTabWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from ui.i18n import VI_TRANSLATIONS

from ui.main_window import VideoTranslatorGUI
from ui.widgets.subtitle_list_view import (
    ROLE_IS_ACTIVE,
    ROLE_IS_SELECTED,
    ROLE_ROW,
    SubtitleListView,
)


def _make_sample_rows(count: int) -> list[dict]:
    rows = []
    for i in range(count):
        rows.append(
            {
                "segment_index": i,
                "start": float(i) * 1.5,
                "end": float(i) * 1.5 + 1.2,
                "original": f"Original line {i}",
                "translated": f"Translated line {i}",
                "speaker": f"SPEAKER_{i % 2:02d}",
                "extended_duration": 1.2 if i == 1 else 0.0,
                "warp_type": "slow" if i == 1 else "",
                "warp_speed": 0.75 if i == 1 else 1.0,
                "_tts_dirty": bool(i % 5 == 0),
                "_audio_end": float(i) * 1.5 + 1.1,
            }
        )
    return rows


class SubtitleListAndPlaybackPerfTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def tearDown(self):
        QApplication.processEvents()

    def test_subtitle_list_model_and_view_virtualized_500_rows_and_signals(self):
        rows = _make_sample_rows(500)
        view = SubtitleListView()
        view.resize(360, 220)
        view.show()
        QApplication.processEvents()

        try:
            self.assertTrue(view.uniformItemSizes())
            self.assertTrue(view.set_rows(rows))
            self.assertEqual(view.row_count(), 500)
            # Identical rows must short-circuit without resetting the model
            self.assertFalse(view.set_rows(list(rows)))

            data_changes = []
            resets = []
            model = view.model()
            model.dataChanged.connect(
                lambda tl, br, roles: data_changes.append((tl.row(), br.row(), list(roles)))
            )
            model.modelAboutToBeReset.connect(lambda: resets.append("reset"))

            view.set_active_index(10, auto_scroll=True)
            self.assertEqual(len(data_changes), 1)
            self.assertEqual(data_changes[0][0], 10)
            self.assertEqual(data_changes[0][1], 10)
            self.assertIn(ROLE_IS_ACTIVE, data_changes[0][2])

            data_changes.clear()
            view.set_active_index(10, auto_scroll=True)
            self.assertEqual(len(data_changes), 0)

            view.set_active_index(11, auto_scroll=True)
            self.assertEqual([(c[0], c[1]) for c in data_changes], [(10, 10), (11, 11)])

            view.set_selected_index(25)
            self.assertTrue(bool(model.index(25, 0).data(ROLE_IS_SELECTED)))
            for r in range(500):
                if r != 25:
                    self.assertFalse(bool(model.index(r, 0).data(ROLE_IS_SELECTED)))

            data_changes.clear()
            resets.clear()
            updated = view.update_row(
                10,
                {**rows[10], "translated": "Updated line 10", "_tts_dirty": True},
            )
            self.assertTrue(updated)
            self.assertEqual(resets, [])
            self.assertEqual(len(data_changes), 1)
            self.assertEqual(data_changes[0][0], 10)
            row10_data = model.index(10, 0).data(ROLE_ROW)
            self.assertEqual(row10_data["translated"], "Updated line 10")
            self.assertTrue(row10_data["_tts_dirty"])

            clicked = []
            view.segmentClicked.connect(clicked.append)
            idx5 = model.index(5, 0)
            view.scrollTo(idx5)
            QApplication.processEvents()
            rect5 = view.visualRect(idx5)
            self.assertTrue(rect5.isValid())
            QTest.mouseClick(view.viewport(), Qt.LeftButton, pos=rect5.center())
            self.assertEqual(clicked, [5])
            clicked.clear()
            view._on_index_clicked(idx5)
            self.assertEqual(clicked, [5])

            option = QStyleOptionViewItem()
            option.rect = view.viewport().rect()
            view.set_compact(True)
            self.assertEqual(view.itemDelegate().sizeHint(option, idx5).height(), 58)
            view.set_compact(False)
            self.assertEqual(view.itemDelegate().sizeHint(option, idx5).height(), 76)
        finally:
            view.close()
            view.deleteLater()

    def test_persistent_segment_card_reuses_widgets_without_rebuilding_across_cues(self):
        rows = [
            {
                "segment_index": 0,
                "start": 0.0,
                "end": 1.2,
                "original": "Orig 0",
                "translated": "Trans 0",
                "speaker": "SPEAKER_00",
                "extended_duration": 0.0,
                "warp_type": "",
                "warp_speed": 1.0,
                "_tts_dirty": False,
                "_audio_end": 1.0,
            },
            {
                "segment_index": 1,
                "start": 1.5,
                "end": 2.7,
                "original": "Orig 1",
                "translated": "Trans 1",
                "speaker": "SPEAKER_01",
                "extended_duration": 1.2,
                "warp_type": "slow",
                "warp_speed": 0.65,
                "_tts_dirty": False,
                "_audio_end": 2.4,
            },
            {
                "segment_index": 2,
                "start": 3.0,
                "end": 4.2,
                "original": "Orig 2",
                "translated": "Trans 2",
                "speaker": "SPEAKER_00",
                "extended_duration": 0.0,
                "warp_type": "",
                "warp_speed": 1.0,
                "_tts_dirty": True,
                "_audio_end": 3.8,
            },
        ]

        host = QWidget()
        host_layout = QVBoxLayout(host)
        subtitle_list_view = SubtitleListView(host)
        segment_editor_container = QWidget(host)
        segment_editor_layout = QVBoxLayout(segment_editor_container)
        host_layout.addWidget(subtitle_list_view)
        host_layout.addWidget(segment_editor_container)
        host.show()

        class _GuiStub(SimpleNamespace):
            pass

        try:
            gui = _GuiStub(
                segment_editor_container=segment_editor_container,
                segment_editor_layout=segment_editor_layout,
                subtitle_list_view=subtitle_list_view,
                _persistent_segment_card=None,
                _segment_editor_rows=[],
                _last_segment_editor_highlight_state=None,
                _syncing_segment_editor=False,
                _selected_segment_index=0,
                _workspace_layout_mode="landscape",
                current_translated_segments=[
                    {
                        "start": r["start"],
                        "end": r["end"],
                        "text": r["translated"],
                        "speaker": r["speaker"],
                        "manual_highlights": [],
                        "_tts_dirty": r["_tts_dirty"],
                    }
                    for r in rows
                ],
                current_segments=[],
                live_preview_segments=None,
                media_player=SimpleNamespace(position=lambda: 0),
                _is_subtitle_inspector_details_visible=lambda: True,
                _segment_editor_display_rows=lambda: rows,
                _detected_speaker_ids=lambda: ["SPEAKER_00", "SPEAKER_01"],
                is_speaker_diarization_enabled=lambda: True,
                _speaker_display_name=lambda sid, pos: f"Speaker {pos + 1}",
                _speaker_timeline_color_hex=lambda sid: "#4ecdc4",
                _translation_phase_complete=lambda: True,
                _preview_is_playing=lambda: True,
                _get_segment_audio_end=MagicMock(return_value=1.0),
                on_segment_translation_edited=MagicMock(),
                on_segment_speaker_changed=MagicMock(),
                on_segment_voice_speed_changed=MagicMock(),
                add_segment_manual_highlight=MagicMock(),
                revert_segment_video_extension=MagicMock(),
                extend_segment_video=MagicMock(),
                format_timestamp=lambda s: f"{float(s):.2f}s",
                get_active_segments=lambda: [],
                _find_active_segment_index=lambda pos, segs: 0,
                _normalize_manual_highlight=lambda text: VideoTranslatorGUI._normalize_manual_highlight(None, text),
            )
            for name in (
                "sync_segment_editor_rows",
                "_build_persistent_segment_card",
                "_bind_persistent_segment_card",
                "_clear_segment_editor_rows",
                "set_selected_segment_index",
                "_find_segment_editor_row",
                "_update_segment_highlight_button_state",
                "_sync_segment_highlight_chip_row",
                "_update_segment_spoken_status",
                "_set_segment_editor_highlight",
                "_update_subtitle_inspector_summary",
                "_get_effective_selected_segment_index",
            ):
                setattr(gui, name, MethodType(getattr(VideoTranslatorGUI, name), gui))

            gui.sync_segment_editor_rows()
            card_widget = gui._segment_editor_rows[0]["frame"]
            editor_widget = gui._segment_editor_rows[0]["translated_editor"]
            handle = gui._persistent_segment_card

            # Cue 0 (normal, not extended)
            self.assertEqual(editor_widget.toPlainText(), "Trans 0")
            self.assertFalse(handle["badge_lbl"].isVisibleTo(card_widget))
            self.assertFalse(handle["revert_btn"].isVisibleTo(card_widget))
            self.assertTrue(handle["extend_slow_btn"].isVisibleTo(card_widget))
            self.assertTrue(handle["extend_btn"].isVisibleTo(card_widget))

            # Switch 0 -> 1 -> 2 -> 0 while playing
            for target_idx in (1, 2, 0):
                gui.set_selected_segment_index(target_idx, sync_ui=True)
                self.assertIs(gui._segment_editor_rows[0]["frame"], card_widget)
                self.assertIs(gui._segment_editor_rows[0]["translated_editor"], editor_widget)
                self.assertEqual(editor_widget.toPlainText(), f"Trans {target_idx}")
                is_ext = target_idx == 1
                self.assertEqual(handle["badge_lbl"].isVisibleTo(card_widget), is_ext)
                self.assertEqual(handle["revert_btn"].isVisibleTo(card_widget), is_ext)
                self.assertEqual(handle["extend_slow_btn"].isVisibleTo(card_widget), not is_ext)
                self.assertEqual(handle["extend_btn"].isVisibleTo(card_widget), not is_ext)

            gui._get_segment_audio_end.assert_not_called()
            gui.on_segment_translation_edited.assert_not_called()

            # Switch layout mode to portrait -> compact card & compact list view
            gui._workspace_layout_mode = "portrait"
            gui.sync_segment_editor_rows()
            compact_editor = gui._segment_editor_rows[0]["translated_editor"]
            self.assertGreaterEqual(compact_editor.minimumHeight(), 64)
            self.assertLessEqual(compact_editor.maximumHeight(), 72)
            self.assertTrue(subtitle_list_view._delegate._compact)
        finally:
            host.close()
            host.deleteLater()

    def test_playback_subtitle_transition_skips_layer_selection_and_redundant_reposition(self):
        rows = _make_sample_rows(3)
        list_view = SubtitleListView()
        list_view.set_rows(rows)

        class _FakeSubtitleItem:
            def __init__(self):
                self._visible = False
                self.current_text = ""

            def isVisible(self):
                return self._visible

            def set_text(self, text):
                self.current_text = text

            def set_lines(self, lines):
                self.current_text = "\n".join(lines)

            def show(self):
                self._visible = True

            def hide(self):
                self._visible = False

        segments = [
            {"start": 0.0, "end": 0.9, "text": "Cue 0"},
            {"start": 1.0, "end": 2.0, "text": "Cue 1"},
            {"start": 2.5, "end": 3.5, "text": "Cue 2"},
        ]

        translated_edit = QTextEdit()
        translated_edit.hide()
        transcript_edit = QTextEdit()
        transcript_edit.hide()

        gui = SimpleNamespace(
            _preview_is_playing=lambda: True,
            _selected_segment_index=0,
            _timed_layer_preview_signature=("sig", 1),
            timeline=SimpleNamespace(
                _segment_indices={"sub_0": 0, "sub_1": 1, "sub_2": 2},
                _selected_layer_id="sub_0",
                set_active_segment_index=MagicMock(),
            ),
            subtitle_list_view=list_view,
            set_selected_segment_index=MagicMock(),
            on_timeline_layer_selected=MagicMock(),
            refresh_timed_layer_preview=MagicMock(),
            live_preview_segments=segments,
            live_preview_editor_name="translated",
            current_translated_segments=segments,
            current_segments=[],
            translated_text=translated_edit,
            transcript_text=transcript_edit,
            media_player=SimpleNamespace(is_playing=lambda: True),
            video_view=SimpleNamespace(
                subtitle_item=_FakeSubtitleItem(),
                reposition_subtitle=MagicMock(),
            ),
            subtitle_animation_combo=None,
            _subtitle_track_preview_visible=True,
            _preview_video_has_burned_subtitles=False,
            _last_live_subtitle_highlight_key=None,
            _playback_subtitle_activity_cache=None,
            _is_subtitle_inspector_details_visible=lambda: True,
            _set_segment_editor_highlight=MagicMock(),
            _set_editor_highlight=MagicMock(),
            _apply_live_subtitle_segment_color=MagicMock(),
            _set_live_subtitle_effects=MagicMock(),
            get_active_segments=lambda: segments,
            log=MagicMock(),
        )
        gui._find_active_segment_index = MethodType(VideoTranslatorGUI._find_active_segment_index, gui)
        gui._find_active_segment_indices = MethodType(VideoTranslatorGUI._find_active_segment_indices, gui)

        try:
            VideoTranslatorGUI._follow_playback_subtitle_selection(gui, 1)
            self.assertEqual(gui.timeline._selected_layer_id, "sub_1")
            self.assertTrue(bool(list_view.model().index(1, 0).data(ROLE_IS_ACTIVE)))
            self.assertFalse(bool(list_view.model().index(0, 0).data(ROLE_IS_ACTIVE)))
            gui.set_selected_segment_index.assert_called_once_with(1, sync_ui=True)
            gui.on_timeline_layer_selected.assert_not_called()
            self.assertEqual(gui._timed_layer_preview_signature, ("sig", 1))
            gui.refresh_timed_layer_preview.assert_not_called()

            gui._follow_playback_subtitle_selection = MethodType(
                VideoTranslatorGUI._follow_playback_subtitle_selection, gui
            )
            VideoTranslatorGUI.update_playback_subtitle_highlight(gui, 1200)
            VideoTranslatorGUI.update_playback_subtitle_highlight(gui, 1300)
            VideoTranslatorGUI.update_playback_subtitle_highlight(gui, 1400)

            gui.video_view.reposition_subtitle.assert_called_once()
            self.assertFalse(translated_edit.isVisible())
            self.assertFalse(transcript_edit.isVisible())
            gui._set_editor_highlight.assert_not_called()
        finally:
            list_view.close()
            list_view.deleteLater()
            translated_edit.deleteLater()
            transcript_edit.deleteLater()

    def test_subtitle_list_click_when_paused_selects_and_seeks_to_cue_start(self):
        rows = [
            {"segment_index": 0, "start": 0.0, "end": 1.2, "translated": "Cue 0"},
            {"segment_index": 1, "start": 1.5, "end": 3.0, "translated": "Cue 1"},
            {"segment_index": 2, "start": 4.25, "end": 6.0, "translated": "Cue 2"},
        ]

        gui = SimpleNamespace(
            _preview_is_playing=lambda: False,
            _segment_editor_display_rows=lambda: rows,
            set_selected_segment_index=MagicMock(),
            timeline=SimpleNamespace(
                _segment_indices={"sub_0": 0, "sub_1": 1, "sub_2": 2},
                _selected_layer_id="sub_0",
                set_active_segment_index=MagicMock(),
                set_position=MagicMock(),
                update=MagicMock(),
            ),
            media_player=SimpleNamespace(setPosition=MagicMock()),
            refresh_timed_layer_preview=MagicMock(),
            update_playback_subtitle_highlight=MagicMock(),
            schedule_seek_frame_preview=MagicMock(),
        )
        gui.on_timeline_segment_selected = MagicMock(
            side_effect=MethodType(VideoTranslatorGUI.on_timeline_segment_selected, gui)
        )

        VideoTranslatorGUI.on_subtitle_list_segment_clicked(gui, 2)

        gui.on_timeline_segment_selected.assert_called_once_with(2)
        gui.set_selected_segment_index.assert_called_once_with(2, sync_ui=True)
        gui.timeline.set_active_segment_index.assert_called_once_with(2)
        self.assertEqual(gui.timeline._selected_layer_id, "sub_2")
        gui.media_player.setPosition.assert_called_once_with(4250)
        gui.timeline.set_position.assert_called_once_with(4250)
        gui.refresh_timed_layer_preview.assert_called_once_with(4250)
        gui.update_playback_subtitle_highlight.assert_called_once_with(4250)
        gui.schedule_seek_frame_preview.assert_called_once_with()

    def test_subtitle_list_view_double_click_signal_and_unbounded_height(self):
        rows = _make_sample_rows(10)
        view = SubtitleListView()
        view.resize(360, 220)
        view.show()
        QApplication.processEvents()

        try:
            self.assertGreaterEqual(view.maximumHeight(), 10000)
            view.set_compact(True)
            self.assertGreaterEqual(view.maximumHeight(), 10000)
            view.set_compact(False)
            self.assertGreaterEqual(view.maximumHeight(), 10000)

            view.set_rows(rows)
            QApplication.processEvents()
            model = view.model()
            double_clicked = []
            view.segmentDoubleClicked.connect(double_clicked.append)

            view._on_index_double_clicked(model.index(4, 0))
            idx3 = model.index(3, 0)
            view.scrollTo(idx3)
            QApplication.processEvents()
            rect3 = view.visualRect(idx3)
            self.assertTrue(rect3.isValid())
            QTest.mouseClick(view.viewport(), Qt.LeftButton, pos=rect3.center())
            QTest.mouseDClick(view.viewport(), Qt.LeftButton, pos=rect3.center())

            self.assertEqual(double_clicked, [4, 3])
        finally:
            view.close()
            view.deleteLater()

    def test_subtitle_inspector_three_tabs_double_click_and_lazy_playback_sync(self):
        rows = [
            {
                "segment_index": 0,
                "start": 0.0,
                "end": 1.2,
                "original": "Orig 0",
                "translated": "Trans 0",
                "speaker": "SPEAKER_00",
                "extended_duration": 0.0,
                "warp_type": "",
                "warp_speed": 1.0,
                "_tts_dirty": False,
                "_audio_end": 1.0,
            },
            {
                "segment_index": 1,
                "start": 1.5,
                "end": 2.7,
                "original": "Orig 1",
                "translated": "Trans 1",
                "speaker": "SPEAKER_01",
                "extended_duration": 0.0,
                "warp_type": "",
                "warp_speed": 1.0,
                "_tts_dirty": False,
                "_audio_end": 2.4,
            },
            {
                "segment_index": 2,
                "start": 3.0,
                "end": 4.2,
                "original": "Orig 2",
                "translated": "Trans 2",
                "speaker": "SPEAKER_00",
                "extended_duration": 0.0,
                "warp_type": "",
                "warp_speed": 1.0,
                "_tts_dirty": True,
                "_audio_end": 3.8,
            },
        ]

        host = QWidget()
        host_layout = QVBoxLayout(host)

        nav_row = QWidget(host)
        nav_layout = QVBoxLayout(nav_row)
        subtitle_prev_cue_btn = QPushButton("<", nav_row)
        subtitle_next_cue_btn = QPushButton(">", nav_row)
        nav_layout.addWidget(subtitle_prev_cue_btn)
        nav_layout.addWidget(subtitle_next_cue_btn)
        host_layout.addWidget(nav_row)

        tabs = QTabWidget(host)
        list_tab = QWidget(tabs)
        list_tab_layout = QVBoxLayout(list_tab)
        subtitle_list_view = SubtitleListView(list_tab)
        subtitle_list_empty_label = QLabel("empty", list_tab)
        list_tab_layout.addWidget(subtitle_list_view)
        list_tab_layout.addWidget(subtitle_list_empty_label)

        edit_tab = QWidget(tabs)
        edit_tab_layout = QVBoxLayout(edit_tab)
        segment_editor_container = QWidget(edit_tab)
        segment_editor_layout = QVBoxLayout(segment_editor_container)
        edit_tab_layout.addWidget(segment_editor_container)

        tools_tab = QWidget(tabs)

        tabs.addTab(list_tab, "List")
        tabs.addTab(edit_tab, "Edit")
        tabs.addTab(tools_tab, "Tools")
        host_layout.addWidget(tabs)
        host.show()
        QApplication.processEvents()

        class _GuiStub(SimpleNamespace):
            pass

        try:
            gui = _GuiStub(
                subtitle_inspector_tabs=tabs,
                subtitle_list_view=subtitle_list_view,
                subtitle_list_empty_label=subtitle_list_empty_label,
                segment_editor_container=segment_editor_container,
                segment_editor_layout=segment_editor_layout,
                subtitle_prev_cue_btn=subtitle_prev_cue_btn,
                subtitle_next_cue_btn=subtitle_next_cue_btn,
                _persistent_segment_card=None,
                _segment_editor_card_dirty=False,
                _segment_editor_rows=[],
                _last_segment_editor_highlight_state=None,
                _syncing_segment_editor=False,
                _selected_segment_index=0,
                _workspace_layout_mode="landscape",
                current_translated_segments=[
                    {
                        "start": r["start"],
                        "end": r["end"],
                        "text": r["translated"],
                        "speaker": r["speaker"],
                        "manual_highlights": [],
                        "_tts_dirty": r["_tts_dirty"],
                    }
                    for r in rows
                ],
                current_segments=[],
                live_preview_segments=None,
                media_player=SimpleNamespace(position=lambda: 0, setPosition=MagicMock()),
                timeline=SimpleNamespace(
                    _segment_indices={"sub_0": 0, "sub_1": 1, "sub_2": 2},
                    _selected_layer_id="",
                    set_active_segment_index=MagicMock(),
                    set_position=MagicMock(),
                    update=MagicMock(),
                ),
                _is_subtitle_inspector_details_visible=lambda: True,
                _segment_editor_display_rows=lambda: rows,
                _detected_speaker_ids=lambda: ["SPEAKER_00", "SPEAKER_01"],
                is_speaker_diarization_enabled=lambda: True,
                _speaker_display_name=lambda sid, pos: f"Speaker {pos + 1}",
                _speaker_timeline_color_hex=lambda sid: "#4ecdc4",
                _translation_phase_complete=lambda: True,
                _preview_is_playing=lambda: True,
                _get_segment_audio_end=MagicMock(return_value=1.0),
                can_restore_subtitle_timing=lambda idx=None: False,
                on_segment_translation_edited=MagicMock(),
                on_segment_speaker_changed=MagicMock(),
                on_segment_voice_speed_changed=MagicMock(),
                add_segment_manual_highlight=MagicMock(),
                revert_segment_video_extension=MagicMock(),
                extend_segment_video=MagicMock(),
                format_timestamp=lambda s: f"{float(s):.2f}s",
                get_active_segments=lambda: [],
                _find_active_segment_index=lambda pos, segs: 0,
                _normalize_manual_highlight=lambda text: VideoTranslatorGUI._normalize_manual_highlight(None, text),
            )
            for name in (
                "on_subtitle_list_segment_clicked",
                "on_subtitle_list_segment_double_clicked",
                "on_subtitle_inspector_tab_changed",
                "on_timeline_segment_selected",
                "step_selected_segment",
                "sync_segment_editor_rows",
                "_build_persistent_segment_card",
                "_bind_persistent_segment_card",
                "_clear_segment_editor_rows",
                "set_selected_segment_index",
                "_find_segment_editor_row",
                "_update_segment_highlight_button_state",
                "_sync_segment_highlight_chip_row",
                "_update_segment_spoken_status",
                "_set_segment_editor_highlight",
                "_update_subtitle_inspector_summary",
                "_get_effective_selected_segment_index",
            ):
                setattr(gui, name, MethodType(getattr(VideoTranslatorGUI, name), gui))

            subtitle_prev_cue_btn.clicked.connect(lambda: gui.step_selected_segment(-1))
            subtitle_next_cue_btn.clicked.connect(lambda: gui.step_selected_segment(1))
            tabs.currentChanged.connect(gui.on_subtitle_inspector_tab_changed)
            subtitle_list_view.segmentDoubleClicked.connect(gui.on_subtitle_list_segment_double_clicked)

            # Tab 0 active while playing -> Edit card build is deferred
            tabs.setCurrentIndex(0)
            gui.sync_segment_editor_rows()
            self.assertTrue(gui._segment_editor_card_dirty)
            self.assertIsNone(gui._persistent_segment_card)
            self.assertTrue(subtitle_list_empty_label.isHidden())

            # Double-click cue 2 -> switches to Edit tab and binds cue 2 immediately
            subtitle_list_view.segmentDoubleClicked.emit(2)
            QApplication.processEvents()
            self.assertEqual(tabs.currentIndex(), 1)
            self.assertEqual(gui._selected_segment_index, 2)
            gui.timeline.set_active_segment_index.assert_called_with(2)
            self.assertEqual(gui.timeline._selected_layer_id, "sub_2")
            self.assertFalse(gui._segment_editor_card_dirty)
            self.assertIsNotNone(gui._persistent_segment_card)
            self.assertEqual(gui._segment_editor_rows[0]["translated_editor"].toPlainText(), "Trans 2")

            self.assertTrue(subtitle_prev_cue_btn.isEnabled())
            self.assertFalse(subtitle_next_cue_btn.isEnabled())

            # Step backward through cues 2 -> 1 -> 0 (syncing timeline active segment)
            subtitle_prev_cue_btn.click()
            self.assertEqual(gui._selected_segment_index, 1)
            gui.timeline.set_active_segment_index.assert_called_with(1)
            self.assertEqual(gui.timeline._selected_layer_id, "sub_1")
            self.assertTrue(subtitle_prev_cue_btn.isEnabled())
            self.assertTrue(subtitle_next_cue_btn.isEnabled())

            subtitle_prev_cue_btn.click()
            self.assertEqual(gui._selected_segment_index, 0)
            gui.timeline.set_active_segment_index.assert_called_with(0)
            self.assertEqual(gui.timeline._selected_layer_id, "sub_0")
            self.assertFalse(subtitle_prev_cue_btn.isEnabled())
            self.assertTrue(subtitle_next_cue_btn.isEnabled())
            self.assertEqual(gui._segment_editor_rows[0]["translated_editor"].toPlainText(), "Trans 0")

            # Step forward cue 0 -> 1 via next button (syncing timeline active segment)
            subtitle_next_cue_btn.click()
            self.assertEqual(gui._selected_segment_index, 1)
            gui.timeline.set_active_segment_index.assert_called_with(1)
            self.assertEqual(gui.timeline._selected_layer_id, "sub_1")
            self.assertEqual(gui._segment_editor_rows[0]["translated_editor"].toPlainText(), "Trans 1")

            # Switch back to List tab while playing, select cue 2 -> Edit card remains stale until Edit tab selected
            tabs.setCurrentIndex(0)
            gui.set_selected_segment_index(2, sync_ui=True)
            self.assertEqual(gui._segment_editor_rows[0]["translated_editor"].toPlainText(), "Trans 1")
            self.assertTrue(gui._segment_editor_card_dirty)

            tabs.setCurrentIndex(1)
            QApplication.processEvents()
            self.assertEqual(gui._segment_editor_rows[0]["translated_editor"].toPlainText(), "Trans 2")
            self.assertFalse(gui._segment_editor_card_dirty)
        finally:
            host.close()
            host.deleteLater()

    def test_subtitle_inspector_tab_labels_translate_to_vietnamese(self):
        self.assertEqual(VI_TRANSLATIONS["List"], "Danh sách")
        self.assertEqual(VI_TRANSLATIONS["Edit"], "Chỉnh sửa")
        self.assertEqual(VI_TRANSLATIONS["Tools"], "Công cụ")


if __name__ == "__main__":
    unittest.main()
