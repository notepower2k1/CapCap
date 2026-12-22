import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
for folder in (ROOT, ROOT / "app", ROOT / "ui"):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))

from PySide6.QtWidgets import QApplication, QTableWidget

from ui.views.shortcuts_dialog import SHORTCUT_ITEMS, build_shortcuts_dialog


class ShortcutsDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_dialog_lists_all_shortcuts_read_only(self):
        with patch("ui.views.shortcuts_dialog.t", side_effect=lambda s: s):
            dialog = build_shortcuts_dialog()
            table = dialog.findChild(QTableWidget, "shortcutsTable")
            self.assertIsNotNone(table)
            self.assertEqual(table.rowCount(), len(SHORTCUT_ITEMS))
            self.assertEqual(table.columnCount(), 2)
            self.assertEqual(table.item(0, 0).text(), SHORTCUT_ITEMS[0][0])
            self.assertEqual(table.item(0, 1).text(), SHORTCUT_ITEMS[0][1])
            dialog.close()

    def test_shortcuts_include_core_phase1_bindings(self):
        joined = " | ".join(k for k, _ in SHORTCUT_ITEMS)
        for token in ("Alt + ←", "F2", "Space", "Ctrl + B", "Alt + M", "Delete", "Alt + R", "Alt + H", "Ctrl + Z", "Shift + F1"):
            self.assertIn(token, joined)


if __name__ == "__main__":
    unittest.main()
