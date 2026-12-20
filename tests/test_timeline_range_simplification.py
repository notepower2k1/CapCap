"""Behavior tests for the simplified timeline Select Range workflow."""

import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[1]
for folder in (ROOT, ROOT / "app", ROOT / "ui", ROOT / "tests"):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))

from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QContextMenuEvent, QHelpEvent, QKeyEvent, QMouseEvent
from PySide6.QtWidgets import QApplication

from ui import i18n
from ui.views.editor.timeline import EditorTimeline


class _MemorySettings:
    def __init__(self):
        self.values = {}

    def value(self, key, default=None):
        return self.values.get(key, default)

    def setValue(self, key, value):
        self.values[key] = value


class TimelineRangeSimplificationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        i18n.set_language("en", _MemorySettings())
        self.timeline = EditorTimeline()
        self.timeline.resize(900, 320)
        self.timeline.set_duration_ms(10000)
        self.timeline.pixels_per_second = 100
        self.timeline.show()
        self.app.processEvents()

    def tearDown(self):
        i18n.set_language("en", _MemorySettings())
        self.timeline.close()
        self.timeline.deleteLater()
        self.app.processEvents()

    def _x(self, seconds):
        return self.timeline.CONTENT_LEFT_PAD + seconds * self.timeline.pixels_per_second - self.timeline.horizontalScrollBar().value()

    def _press(self, x, y=10, modifiers=Qt.NoModifier):
        pos = QPointF(x, y)
        self.timeline.mousePressEvent(QMouseEvent(
            QEvent.Type.MouseButtonPress, pos, pos,
            Qt.LeftButton, Qt.LeftButton, modifiers,
        ))

    def _move(self, x, y=10, modifiers=Qt.NoModifier):
        pos = QPointF(x, y)
        self.timeline.mouseMoveEvent(QMouseEvent(
            QEvent.Type.MouseMove, pos, pos,
            Qt.NoButton, Qt.LeftButton, modifiers,
        ))

    def _release(self, x, y=10, modifiers=Qt.NoModifier):
        pos = QPointF(x, y)
        self.timeline.mouseReleaseEvent(QMouseEvent(
            QEvent.Type.MouseButtonRelease, pos, pos,
            Qt.LeftButton, Qt.NoButton, modifiers,
        ))

    def _key(self, key, modifiers=Qt.NoModifier):
        self.timeline.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, key, modifiers))

    def _menu_actions(self, menu):
        return {action.text(): action for action in menu.actions() if not action.isSeparator()}

    def test_plain_ruler_click_seeks_without_creating_range(self):
        seeks = []
        self.timeline.seekRequested.connect(seeks.append)
        x = self._x(2.0)
        self._press(x)
        self._release(x)
        self.assertAlmostEqual(self.timeline.playhead, 2.0, places=2)
        self.assertIsNone(self.timeline.selection_range())
        self.assertTrue(seeks)
        self.assertAlmostEqual(seeks[-1], 2.0, places=2)

    def test_shift_drag_creates_range_in_both_directions_without_seeking(self):
        self.timeline.set_playhead(0.5)
        self._press(self._x(4.0), modifiers=Qt.ShiftModifier)
        self._move(self._x(2.5), modifiers=Qt.ShiftModifier)
        self._move(self._x(1.0), modifiers=Qt.ShiftModifier)
        self._release(self._x(1.0), modifiers=Qt.ShiftModifier)
        start, end = self.timeline.selection_range()
        self.assertAlmostEqual(start, 1.0, places=2)
        self.assertAlmostEqual(end, 4.0, places=2)
        self.assertAlmostEqual(self.timeline.playhead, 0.5, places=2)

        self._press(self._x(2.0), modifiers=Qt.ShiftModifier)
        self._move(self._x(5.0), modifiers=Qt.ShiftModifier)
        self._release(self._x(5.0), modifiers=Qt.ShiftModifier)
        start, end = self.timeline.selection_range()
        self.assertAlmostEqual(start, 2.0, places=2)
        self.assertAlmostEqual(end, 5.0, places=2)
        self.assertAlmostEqual(self.timeline.playhead, 0.5, places=2)

    def test_dragging_range_handles_adjusts_each_edge(self):
        self.timeline.set_selection_range(2.0, 5.0)
        self._press(self._x(2.0))
        self._move(self._x(1.0))
        self._release(self._x(1.0))
        start, end = self.timeline.selection_range()
        self.assertAlmostEqual(start, 1.0, places=2)
        self.assertAlmostEqual(end, 5.0, places=2)

        self._press(self._x(5.0))
        self._move(self._x(6.0))
        self._release(self._x(6.0))
        start, end = self.timeline.selection_range()
        self.assertAlmostEqual(start, 1.0, places=2)
        self.assertAlmostEqual(end, 6.0, places=2)

        # A plain ruler click away from the handles still seeks and leaves the range intact.
        self._press(self._x(8.0))
        self._release(self._x(8.0))
        self.assertAlmostEqual(self.timeline.playhead, 8.0, places=2)
        self.assertAlmostEqual(self.timeline.selection_range()[0], 1.0, places=2)
        self.assertAlmostEqual(self.timeline.selection_range()[1], 6.0, places=2)

    def test_escape_and_control_bracket_shortcuts_keep_working(self):
        self.timeline.set_selection_range(1.0, 5.0)
        self.timeline.set_playhead(2.0)
        self._key(Qt.Key_BracketLeft, Qt.ControlModifier)
        self.assertAlmostEqual(self.timeline.selection_range()[0], 2.0, places=2)
        self.assertAlmostEqual(self.timeline.selection_range()[1], 5.0, places=2)

        self.timeline.set_playhead(4.0)
        self._key(Qt.Key_BracketRight, Qt.ControlModifier)
        self.assertAlmostEqual(self.timeline.selection_range()[0], 2.0, places=2)
        self.assertAlmostEqual(self.timeline.selection_range()[1], 4.0, places=2)

        self._key(Qt.Key_Escape)
        self.assertIsNone(self.timeline.selection_range())

    def test_context_menu_enablement_and_actions(self):
        menu = self.timeline._build_range_context_menu()
        actions = self._menu_actions(menu)
        self.assertFalse(actions)
        self.assertFalse(self.timeline._in_range_context_region(QPointF(20, 10), 0))
        self.timeline.set_selection_range(2.0, 4.0)
        self.timeline.split_action_enabled = lambda: False
        actions = self._menu_actions(self.timeline._build_range_context_menu())
        self.assertFalse(actions[i18n.t("Split")].isEnabled())
        self.timeline.split_action_enabled = lambda: True
        actions = self._menu_actions(self.timeline._build_range_context_menu())
        self.assertEqual(list(actions), [i18n.t(k) for k in ("Split", "Retranscribe Range", "Extend Video", "Clear Range")])
        self.assertTrue(actions[i18n.t("Split")].isEnabled())
        self.assertTrue(actions[i18n.t("Clear Range")].isEnabled())
        self.assertTrue(actions[i18n.t("Retranscribe Range")].isEnabled())
        self.assertTrue(actions[i18n.t("Extend Video")].isEnabled())

        self.timeline.set_range_action_busy(True)
        actions = self._menu_actions(self.timeline._build_range_context_menu())
        self.assertFalse(actions[i18n.t("Retranscribe Range")].isEnabled())
        self.assertTrue(actions[i18n.t("Extend Video")].isEnabled())
        self.timeline.set_range_action_busy(False)
        actions = self._menu_actions(self.timeline._build_range_context_menu())

        retranscribe = []
        extend = []
        self.timeline.retranscribeRangeRequested.connect(lambda: retranscribe.append(True))
        self.timeline.extendRangeRequested.connect(lambda: extend.append(True))
        actions[i18n.t("Retranscribe Range")].trigger()
        actions[i18n.t("Extend Video")].trigger()
        self.assertEqual(len(retranscribe), 1)
        self.assertEqual(len(extend), 1)
        actions[i18n.t("Clear Range")].trigger()
        self.assertIsNone(self.timeline.selection_range())

        self.timeline.set_selection_range(2.0, 4.0)
        self.timeline.set_playing(True)
        actions = self._menu_actions(self.timeline._build_range_context_menu())
        for label in ("Split", "Clear Range", "Retranscribe Range", "Extend Video"):
            self.assertFalse(actions[i18n.t(label)].isEnabled(), label)

    def test_context_menu_is_limited_to_ruler_and_selection_region(self):
        self.assertFalse(self.timeline._in_range_context_region(QPointF(self._x(3.0), 100), 0))
        self.timeline.set_selection_range(2.0, 4.0)
        self.assertTrue(self.timeline._in_range_context_region(QPointF(self._x(3.0), 100), 0))
        self.assertTrue(self.timeline._in_range_context_region(QPointF(self._x(8.0), 10), 0))
        self.assertFalse(self.timeline._in_range_context_region(QPointF(self._x(8.0), 100), 0))

        ruler_event = QContextMenuEvent(
            QContextMenuEvent.Mouse, QPoint(int(self._x(3.0)), 10),
            QPoint(int(self._x(3.0)), 10),
        )
        with patch.object(self.timeline, "_build_range_context_menu") as build, \
                patch("ui.views.editor.timeline.QMenu.exec", return_value=None):
            fake_menu = build.return_value
            self.timeline.contextMenuEvent(ruler_event)
            build.assert_called_once_with()
            fake_menu.exec.assert_called_once()
            self.assertTrue(ruler_event.isAccepted())

    def test_review_playback_keeps_seek_and_blocks_range_drag(self):
        self.timeline.set_selection_range(1.0, 2.0)
        self.timeline.set_playing(True)
        self._press(self._x(6.0), modifiers=Qt.ShiftModifier)
        self._move(self._x(3.0), modifiers=Qt.ShiftModifier)
        self._release(self._x(3.0), modifiers=Qt.ShiftModifier)
        self.assertAlmostEqual(self.timeline.playhead, 3.0, places=2)
        self.assertEqual(self.timeline.selection_range(), (1.0, 2.0))

    def test_tooltip_and_menu_are_bilingual(self):
        help_event = QHelpEvent(QEvent.Type.ToolTip, QPoint(20, 10), QPoint(20, 10))
        with patch("ui.views.editor.timeline.QToolTip.showText") as show_tip:
            QApplication.sendEvent(self.timeline.viewport(), help_event)
            show_tip.assert_called_once()
            self.assertIn("Shift+drag", show_tip.call_args.args[1])
            self.assertEqual(show_tip.call_args.args[3].height(), self.timeline.RULER_HEIGHT)
        self.assertTrue(help_event.isAccepted())
        self.timeline.set_selection_range(1.0, 2.0)
        self.assertIn(i18n.t("Retranscribe Range"), self._menu_actions(self.timeline._build_range_context_menu()))

        i18n.set_language("vi", _MemorySettings())
        translated = EditorTimeline()
        try:
            self.assertIn("Giữ Shift", translated.range_tooltip())
            translated.set_selection_range(1.0, 2.0)
            actions = self._menu_actions(translated._build_range_context_menu())
            self.assertIn("Tách đoạn", actions)
            self.assertIn("Bỏ chọn", actions)
            self.assertIn("Chép lời lại đoạn chọn", actions)
            self.assertIn("Kéo dài video", actions)
        finally:
            translated.close()
            translated.deleteLater()


class TimelineToolbarIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import test_performance_queue as harness
        cls.harness = harness
        harness.PerformanceQueueTests.setUpClass()

    @classmethod
    def tearDownClass(cls):
        cls.harness.PerformanceQueueTests.tearDownClass()

    def setUp(self):
        i18n.set_language("en", _MemorySettings())
        self.host = self.harness.PerformanceQueueTests()
        self.host.setUp()

    def tearDown(self):
        self.host.tearDown()

    def test_range_freeze_history_and_revert_in_gap(self):
        from PySide6.QtWidgets import QMessageBox
        gui = self.host.editor(self.host.source())
        gui.current_segments = [dict(start=0.0, end=1.0, text="one"), dict(start=3.0, end=4.0, text="two")]
        gui.current_translated_segments = [dict(row) for row in gui.current_segments]
        original = [dict(row) for row in gui.current_segments]
        gui.video_time_warps = []
        with patch.object(gui, "apply_segments_to_timeline"), patch.object(gui, "persist_current_timeline_project_data"), \
                patch.object(gui, "sync_segment_editor_rows"), patch.object(gui, "_rebuild_voice_track_for_timeline"), \
                patch.object(QMessageBox, "question", return_value=QMessageBox.Yes), \
                patch.object(QMessageBox, "information"), patch.object(gui, "show_error") as error:
            gui.extend_timeline_at_time(2.0, 1.5)
            first_id = gui.video_time_warps[0]["id"]
            self.assertEqual(gui.current_segments[1]["start"], 4.5)
            gui.extend_timeline_at_time(0.5, 0.25)
            self.assertTrue(gui.undo_last_timeline_timing_edit())
            self.assertEqual([w["id"] for w in gui.video_time_warps], [first_id])
            self.assertEqual(gui.current_segments[0], original[0])
            self.assertTrue(gui.undo_last_timeline_timing_edit())
            self.assertEqual(gui.current_segments, original)
            self.assertTrue(gui.redo_last_timeline_timing_edit())
            self.assertTrue(gui.redo_last_timeline_timing_edit())
            self.assertEqual(gui.current_translated_segments[1]["start"], 4.75)
            gui.revert_all_segment_video_extensions()
            error.assert_not_called()
            for rows in (gui.current_segments, gui.current_translated_segments):
                self.assertEqual([{k: row[k] for k in ("start", "end", "text")} for row in rows], original)
                self.assertFalse(any(row.get("extended_duration") for row in rows))
            self.assertEqual(gui.video_time_warps, [])

    def test_range_buttons_removed_and_context_menu_uses_existing_handlers(self):
        gui = self.host.editor(self.host.source())
        for name in (
            "timeline_selection_mode_btn",
            "timeline_clear_selection_btn",
            "timeline_alt_transcribe_btn",
            "timeline_extend_range_btn",
        ):
            self.assertFalse(hasattr(gui, name), name)
        self.assertIsNotNone(gui.timeline_layers_btn.menu())
        self.assertTrue(hasattr(gui, "_layer_menu"))

        gui.timeline.set_selection_range(0.1, 0.8)
        self.assertIsNotNone(gui.timeline.selection_range())
        with patch.object(gui, "transcribe_selected_range_alternate") as transcribe, \
                patch.object(gui, "prompt_extend_range") as extend:
            actions = {
                action.text(): action
                for action in gui.timeline._build_range_context_menu().actions()
                if not action.isSeparator()
            }
            actions[i18n.t("Retranscribe Range")].trigger()
            actions[i18n.t("Extend Video")].trigger()
            transcribe.assert_called_once_with()
            extend.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
