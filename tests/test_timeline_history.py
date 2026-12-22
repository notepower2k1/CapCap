import os
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
for folder in (ROOT, ROOT / "app", ROOT / "ui"):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))

from PySide6.QtWidgets import QApplication

from ui.utils.timeline_history import build_history_menu, describe_history_entry


class _FakeGui:
    def __init__(self, undo=(), redo=(), playing=False):
        self._timeline_timing_undo_stack = list(undo)
        self._timeline_timing_redo_stack = list(redo)
        self._playing = playing

    def _preview_is_playing(self):
        return self._playing

    def undo_last_timeline_timing_edit(self):
        if not self._timeline_timing_undo_stack:
            return False
        self._timeline_timing_redo_stack.append(self._timeline_timing_undo_stack.pop())
        return True

    def redo_last_timeline_timing_edit(self):
        if not self._timeline_timing_redo_stack:
            return False
        self._timeline_timing_undo_stack.append(self._timeline_timing_redo_stack.pop())
        return True


class TimelineHistoryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_describe_history_entry_variants(self):
        from unittest.mock import patch

        with patch("ui.utils.timeline_history.t", side_effect=lambda s, **kw: s.format(**kw) if kw else s):
            self.assertEqual(describe_history_entry({"type": "source_edit", "op": "split"}), "Split source clips")
            self.assertEqual(describe_history_entry({"type": "source_edit", "op": "merge"}), "Merge source clips")
            # Legacy source_edit entries without "op" still infer correctly.
            self.assertEqual(
                describe_history_entry({"type": "source_edit", "before": {"V1": [1]}, "after": {"V1": [1, 2]}}),
                "Split source clips",
            )
            self.assertEqual(
                describe_history_entry({"type": "multi_delete", "entries": [{}, {}]}),
                "Delete 2 layers",
            )
            self.assertEqual(
                describe_history_entry({"type": "overlay_split", "before_layers": [1, 2], "after_layers": [1, 2]}),
                "Move overlay / music layer",
            )
            self.assertEqual(describe_history_entry({"type": "range_freeze"}), "Freeze frame")

    def test_build_history_menu_jump_back_and_forward(self):
        e1 = {"type": "source_edit", "op": "split"}
        e2 = {"type": "source_edit", "op": "move"}
        e3 = {"type": "merge"}
        gui = _FakeGui(undo=[e1, e2], redo=[e3])
        menu = build_history_menu(gui)
        actions = [a for a in menu.actions() if not a.isSeparator()]
        # [Initial state, 1. e1, 2. e2 (current disabled), 3. e3 (redo)]
        self.assertEqual(len(actions), 4)
        self.assertTrue(actions[0].isEnabled())
        self.assertTrue(actions[1].isEnabled())
        self.assertFalse(actions[2].isEnabled())
        self.assertTrue(actions[3].isEnabled())

        # Jump back to Initial state (2 undos).
        actions[0].trigger()
        self.assertEqual(len(gui._timeline_timing_undo_stack), 0)
        self.assertEqual(len(gui._timeline_timing_redo_stack), 3)

        # Rebuild and jump forward to e3 (3 redos).
        menu2 = build_history_menu(gui)
        actions2 = [a for a in menu2.actions() if not a.isSeparator()]
        actions2[3].trigger()
        self.assertEqual(len(gui._timeline_timing_undo_stack), 3)
        self.assertEqual(len(gui._timeline_timing_redo_stack), 0)

    def test_history_menu_disables_jumps_while_playing_and_handles_empty(self):
        empty_menu = build_history_menu(_FakeGui())
        self.assertEqual(len(empty_menu.actions()), 1)
        self.assertFalse(empty_menu.actions()[0].isEnabled())

        playing_menu = build_history_menu(_FakeGui(undo=[{"type": "split"}], redo=[{"type": "merge"}], playing=True))
        for action in playing_menu.actions():
            if not action.isSeparator():
                self.assertFalse(action.isEnabled())


if __name__ == "__main__":
    unittest.main()
