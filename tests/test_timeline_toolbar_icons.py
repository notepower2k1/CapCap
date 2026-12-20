"""Offscreen-style Qt tests for ui/utils/timeline_toolbar.py.

Verifies that ``apply_timeline_toolbar_icons`` turns the ten timeline
toolbar buttons into 32x32 icon buttons with crisp embedded SVG icons,
hover/focus/disabled QSS (danger-red hover on the delete button), keeps the
attached menus intact, and applies bilingual tooltips/accessible names
through the i18n ``t`` translation function.
"""

from __future__ import annotations

import os
import sys
import types
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
for _folder in (PROJECT_ROOT, PROJECT_ROOT / "app", PROJECT_ROOT / "ui"):
    if str(_folder) not in sys.path:
        sys.path.insert(0, str(_folder))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt, QSize
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication, QFrame, QLabel, QMenu, QPushButton

from ui.utils.timeline_toolbar import (
    ICON_PATHS,
    apply_timeline_toolbar_icons,
    make_icon,
)

ALL_BUTTONS = [
    "timeline_undo_btn",
    "timeline_redo_btn",
    "timeline_split_btn",
    "timeline_merge_btn",
    "timeline_delete_btn",
    "timeline_layers_btn",
    "add_layer_btn",
    "timeline_zoom_out_btn",
    "timeline_zoom_in_btn",
    "timeline_zoom_reset_btn",
]

MENU_BUTTONS = {"timeline_layers_btn", "add_layer_btn"}
DANGER_BUTTONS = {"timeline_delete_btn"}

IDENTITY_T = lambda source: str(source)  # noqa: E731


class _MemorySettings:
    """In-memory QSettings stand-in so set_language stays hermetic."""

    def __init__(self):
        self.values = {}

    def value(self, key, default=None):
        return self.values.get(key, default)

    def setValue(self, key, value):
        self.values[key] = value


def build_fake_gui():
    """Build a minimal gui object mirroring the preview_panel toolbar."""
    gui = types.SimpleNamespace()

    for name in ALL_BUTTONS:
        button = QPushButton("btn")
        button.setFixedWidth(58)
        setattr(gui, name, button)

    # Menus attached just like preview_panel does.
    gui.timeline_layers_menu = QMenu(gui.timeline_layers_btn)
    gui.timeline_layers_btn.setMenu(gui.timeline_layers_menu)
    gui._layer_menu = QMenu(gui.add_layer_btn)
    gui.add_layer_btn.setMenu(gui._layer_menu)

    # Zoom % label and an inline separator that must remain untouched.
    gui.timeline_zoom_label = QLabel("75%")
    gui.timeline_zoom_label.setObjectName("helperLabel")
    separator = QFrame()
    separator.setFrameShape(QFrame.VLine)
    separator.setFixedWidth(2)
    gui._separator = separator

    return gui


def count_alpha_pixels(image) -> int:
    count = 0
    for y in range(image.height()):
        for x in range(image.width()):
            if image.pixelColor(x, y).alpha() > 0:
                count += 1
    return count


class TestTimelineToolbarIcons(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app._capcap_test_mode = True

    # ------------------------------------------------------------------
    # Core application
    # ------------------------------------------------------------------

    def test_applies_icon_layout_to_all_ten_buttons(self):
        gui = build_fake_gui()
        apply_timeline_toolbar_icons(gui, IDENTITY_T)

        for name in ALL_BUTTONS:
            button = getattr(gui, name)
            with self.subTest(name=name):
                self.assertIsInstance(button, QPushButton)
                self.assertEqual(button.text(), "")
                self.assertEqual(
                    (button.width(), button.height()),
                    (32, 32),
                    f"{name} should be a 32x32 icon button",
                )
                self.assertEqual(button.iconSize(), QSize(18, 18))
                self.assertFalse(button.icon().isNull(), f"{name} should have an icon")

    def test_icons_render_non_empty_at_multiple_sizes(self):
        for icon_key in ICON_PATHS:
            icon = make_icon(icon_key)
            with self.subTest(icon=icon_key):
                self.assertIsInstance(icon, QIcon)
                for size in (18, 32, 54):
                    pixmap = icon.pixmap(size, size)
                    image = pixmap.toImage()
                    self.assertGreater(
                        count_alpha_pixels(image),
                        0,
                        f"{icon_key} should draw actual pixels at {size}px",
                    )

    def test_disabled_mode_still_renders(self):
        icon = make_icon("delete")
        pixmap = icon.pixmap(18, 18, QIcon.Mode.Disabled, QIcon.State.Off)
        self.assertGreater(count_alpha_pixels(pixmap.toImage()), 0)

    # ------------------------------------------------------------------
    # Styles
    # ------------------------------------------------------------------

    def test_stylesheets_include_hover_focus_disabled(self):
        gui = build_fake_gui()
        apply_timeline_toolbar_icons(gui, IDENTITY_T)

        for name in ALL_BUTTONS:
            qss = getattr(gui, name).styleSheet()
            with self.subTest(name=name):
                self.assertIn(":hover", qss)
                self.assertIn(":focus", qss)
                self.assertIn(":disabled", qss)
                self.assertIn(":pressed", qss)

    def test_delete_button_is_danger_red_on_hover(self):
        gui = build_fake_gui()
        apply_timeline_toolbar_icons(gui, IDENTITY_T)

        for name in ALL_BUTTONS:
            qss = getattr(gui, name).styleSheet()
            with self.subTest(name=name):
                if name in DANGER_BUTTONS:
                    self.assertIn("#ff6b6b", qss)
                    # Hover in danger QSS lists a red-tinted background.
                    self.assertIn("#5d2231", qss)
                else:
                    self.assertNotIn("#5d2231", qss, f"{name} should not use danger hover")

    def test_delete_icon_available(self):
        self.assertIn("delete", ICON_PATHS)

    # ------------------------------------------------------------------
    # Menus / behavior preservation
    # ------------------------------------------------------------------

    def test_menu_arrows_are_hidden(self):
        gui = build_fake_gui()
        apply_timeline_toolbar_icons(gui, IDENTITY_T)
        for name in MENU_BUTTONS:
            button = getattr(gui, name)
            self.assertIsNotNone(button.menu())
            with_menu = button.grab().toImage()
            button.setMenu(None)
            self.assertEqual(with_menu, button.grab().toImage(), name)

    def test_menus_are_kept(self):
        gui = build_fake_gui()
        apply_timeline_toolbar_icons(gui, IDENTITY_T)

        for name in MENU_BUTTONS:
            button = getattr(gui, name)
            with self.subTest(name=name):
                self.assertIsNotNone(button.menu(), f"{name} must keep its QMenu")
        self.assertIsNotNone(gui.add_layer_btn.menu())

    def test_behavior_and_idempotency_preserved(self):
        gui = build_fake_gui()
        # Wire a click like preview_panel does; the helper must not break it.
        clicked = []
        gui.timeline_undo_btn.clicked.connect(lambda: clicked.append("undo"))
        gui.timeline_delete_btn.clicked.connect(lambda: clicked.append("delete"))

        apply_timeline_toolbar_icons(gui, IDENTITY_T)
        first = {name: getattr(gui, name).styleSheet() for name in ALL_BUTTONS}

        # Calling it twice is idempotent: same stylesheets, menus intact.
        apply_timeline_toolbar_icons(gui, IDENTITY_T)
        second = {name: getattr(gui, name).styleSheet() for name in ALL_BUTTONS}
        self.assertEqual(second, first)

        # Clicking still emits the original actions.
        gui.timeline_undo_btn.click()
        gui.timeline_delete_btn.click()
        self.assertEqual(clicked, ["undo", "delete"])

        # Non-menu buttons have no menu attached; menu buttons keep theirs.
        for name in ALL_BUTTONS:
            if name not in MENU_BUTTONS:
                self.assertIsNone(getattr(gui, name).menu())
        self.assertIs(gui.timeline_layers_btn.menu(), gui.timeline_layers_menu)
        self.assertIs(gui.add_layer_btn.menu(), gui._layer_menu)

    def test_zoom_label_and_separator_untouched(self):
        gui = build_fake_gui()
        label = gui.timeline_zoom_label
        separator = gui._separator
        apply_timeline_toolbar_icons(gui, IDENTITY_T)
        self.assertEqual(gui.timeline_zoom_label.text(), "75%")
        self.assertIs(gui.timeline_zoom_label, label)
        self.assertIs(gui._separator, separator)
        self.assertEqual(separator.width(), 2)

    def test_missing_buttons_are_ignored(self):
        gui = build_fake_gui()
        delattr(gui, "timeline_redo_btn")
        delattr(gui, "timeline_zoom_reset_btn")
        # Should not raise.
        apply_timeline_toolbar_icons(gui, IDENTITY_T)
        self.assertFalse(hasattr(gui, "timeline_redo_btn"))

    # ------------------------------------------------------------------
    # i18n tooltips / accessible names / shortcuts
    # ------------------------------------------------------------------

    def test_tooltips_and_accessible_names_use_t(self):
        calls = {}

        def fake_t(source):
            calls[source] = calls.get(source, 0) + 1
            return f"VI_{source}"

        gui = build_fake_gui()
        apply_timeline_toolbar_icons(gui, fake_t)

        self.assertGreater(len(calls), 0)
        for name in ALL_BUTTONS:
            button = getattr(gui, name)
            with self.subTest(name=name):
                self.assertTrue(button.toolTip().startswith("VI_"), name)
                self.assertTrue(button.accessibleName().startswith("VI_"), name)

    def test_only_real_shortcuts_are_advertised(self):
        gui = build_fake_gui()
        apply_timeline_toolbar_icons(gui, IDENTITY_T)

        shortcuts = {
            "timeline_undo_btn": "Ctrl+Z",
            "timeline_redo_btn": "Ctrl+Y",
        }
        for name, hint in shortcuts.items():
            with self.subTest(name=name):
                self.assertIn(hint, getattr(gui, name).toolTip())
        # Other buttons must not mention shortcuts that do not exist.
        for name in ALL_BUTTONS:
            if name in shortcuts:
                continue
            with self.subTest(name=name):
                self.assertNotIn("Ctrl", getattr(gui, name).toolTip(), name)

    def test_real_i18n_translation_flow(self):
        from ui import i18n

        i18n.set_language("vi", _MemorySettings())
        gui = build_fake_gui()
        apply_timeline_toolbar_icons(gui, i18n.t)

        # Catalogued tooltip strings should come back translated in vi mode.
        self.assertEqual(
            gui.timeline_merge_btn.toolTip(),
            "Gộp câu phụ đề đang chọn với câu kế tiếp",
        )
        self.assertEqual(gui.timeline_layers_btn.toolTip(), "Chỉ hiện hoặc ẩn layer trên Timeline")
        self.assertEqual(gui.add_layer_btn.toolTip(), "Thêm layer mới")
        self.assertEqual(gui.timeline_zoom_in_btn.toolTip(), "Phóng to Timeline")
        self.assertEqual(gui.timeline_zoom_out_btn.toolTip(), "Thu nhỏ Timeline")

        # Accessible names are localized through t as well.
        self.assertEqual(gui.add_layer_btn.accessibleName(), "Thêm layer mới")

        # The i18n widget-tree localizer should keep these strings stable
        # (round-trips through the English source).
        i18n.localize_widget_tree(gui)
        self.assertEqual(gui.timeline_merge_btn.toolTip(), "Gộp câu phụ đề đang chọn với câu kế tiếp")

        # Restore English for other tests.
        i18n.set_language("en", _MemorySettings())

    def test_english_tooltips_pass_through(self):
        from ui import i18n

        i18n.set_language("en", _MemorySettings())
        gui = build_fake_gui()
        apply_timeline_toolbar_icons(gui, i18n.t)
        self.assertEqual(gui.timeline_undo_btn.toolTip(), "Undo last timeline edit (Ctrl+Z)")
        self.assertEqual(gui.timeline_zoom_reset_btn.toolTip(), "Fit Timeline to Window / Toggle 100%")
        i18n.set_language("en", _MemorySettings())


if __name__ == "__main__":
    unittest.main()
