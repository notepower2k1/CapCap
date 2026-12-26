import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

PROJECT_ROOT = Path(__file__).resolve().parents[1]
for folder in (PROJECT_ROOT, PROJECT_ROOT / "app", PROJECT_ROOT / "ui"):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QColor, QWheelEvent
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QPushButton,
    QToolButton,
    QWidget,
)

from ui import i18n
from ui.main_window import VideoTranslatorGUI
from ui.views.launcher import LauncherWindow
from ui.widgets.horizontal_scroll_strip import HorizontalScrollStrip

app = QApplication.instance() or QApplication([])

_CONTROL_TYPES = (QPushButton, QToolButton, QComboBox)


def _find_sibling_overlaps(root: QWidget):
    """Return list of overlapping visible sibling control pairs under root."""
    overlaps = []
    seen_parents = set()
    widgets = [root, *root.findChildren(QWidget)]
    for widget in widgets:
        if not widget.isVisible():
            continue
        parent = widget.parentWidget()
        if parent is None or id(parent) in seen_parents:
            continue
        seen_parents.add(id(parent))
        siblings = [
            child
            for child in parent.children()
            if isinstance(child, _CONTROL_TYPES) and child.isVisible()
        ]
        if len(siblings) < 2:
            continue
        for i in range(len(siblings)):
            a = siblings[i]
            ra = a.geometry()
            if ra.isEmpty():
                continue
            for j in range(i + 1, len(siblings)):
                b = siblings[j]
                rb = b.geometry()
                if rb.isEmpty():
                    continue
                inter = ra.intersected(rb)
                if inter.width() > 1 and inter.height() > 1:
                    label_a = a.objectName() or (a.text() if hasattr(a, "text") else type(a).__name__)
                    label_b = b.objectName() or (b.text() if hasattr(b, "text") else type(b).__name__)
                    overlaps.append(
                        (
                            parent.objectName() or type(parent).__name__,
                            label_a,
                            (ra.x(), ra.y(), ra.width(), ra.height()),
                            label_b,
                            (rb.x(), rb.y(), rb.width(), rb.height()),
                        )
                    )
    return overlaps


def _assert_button_bg_color(test_case: unittest.TestCase, btn: QWidget, expected_hex: str, label: str):
    image = btn.grab().toImage()
    self_w = image.width()
    self_h = image.height()
    test_case.assertGreater(self_w, 12, f"{label} width too small to sample")
    test_case.assertGreater(self_h, 12, f"{label} height too small to sample")
    sample_points = [
        (8, 8),
        (10, self_h // 2),
        (self_w - 10, self_h // 2),
        (8, self_h - 8),
    ]
    expected = QColor(expected_hex)
    sampled = [image.pixelColor(x, y) for x, y in sample_points]
    matched = any(
        abs(c.red() - expected.red()) <= 6
        and abs(c.green() - expected.green()) <= 6
        and abs(c.blue() - expected.blue()) <= 6
        for c in sampled
    )
    test_case.assertTrue(
        matched,
        f"{label} did not render expected background {expected_hex}; sampled={[c.name() for c in sampled]}",
    )


def _pump(rounds: int = 3):
    for _ in range(rounds):
        app.processEvents()


class TestHorizontalScrollStrip(unittest.TestCase):
    def test_wide_and_narrow_behavior(self):
        strip = HorizontalScrollStrip(min_viewport_width=100, spacing=6)
        buttons = []
        for idx in range(6):
            btn = QPushButton(f"Action {idx}")
            btn.setFixedSize(90, 32)
            strip.addWidget(btn)
            buttons.append(btn)

        # Wide: no scrollbar, height matches content height (no +8 padding).
        strip.resize(800, 40)
        strip.show()
        _pump()
        self.assertEqual(strip.horizontalScrollBar().maximum(), 0)
        self.assertEqual(strip.height(), strip.content_widget.sizeHint().height())

        # Narrow: scrollbar active, height expanded, wheel scrolls horizontally, 0 overlaps.
        strip.resize(240, 40)
        strip.sync_height()
        _pump()
        self.assertGreater(strip.horizontalScrollBar().maximum(), 0)
        self.assertGreater(strip.height(), strip.content_widget.sizeHint().height())
        self.assertEqual(_find_sibling_overlaps(strip), [])

        before = strip.horizontalScrollBar().value()
        wheel = QWheelEvent(
            QPointF(50, 16),
            QPointF(50, 16),
            QPoint(0, 0),
            QPoint(0, -120),
            Qt.NoButton,
            Qt.NoModifier,
            Qt.ScrollUpdate,
            False,
        )
        strip.wheelEvent(wheel)
        _pump()
        self.assertGreater(strip.horizontalScrollBar().value(), before)

        strip.close()
        strip.deleteLater()
        _pump()


class _MemSettings:
    def __init__(self):
        self._data = {}

    def value(self, key, default=None):
        return self._data.get(key, default)

    def setValue(self, key, value):
        self._data[key] = value


class TestSmallScreenLayout(unittest.TestCase):
    def setUp(self):
        self._orig_language = i18n._current_language
        i18n.set_language("vi", settings=_MemSettings())

    def tearDown(self):
        if self._orig_language is None:
            i18n._current_language = None
        else:
            i18n.set_language(self._orig_language, settings=_MemSettings())

    def test_main_window_no_button_overlaps_across_sizes_and_modes(self):
        with (
            patch("ui.main_window.QTimer.singleShot"),
            patch("ui.main_window.apply_windows_dark_title_bar_impl"),
        ):
            gui = VideoTranslatorGUI()
            try:
                self.assertIsInstance(gui.preview_transport_scroll, HorizontalScrollStrip)
                self.assertIsInstance(gui.timeline_toolbar_scroll, HorizontalScrollStrip)
                self.assertIsInstance(gui.header_actions_scroll, HorizontalScrollStrip)

                gui._initial_layout_finalized = True
                gui.setWindowState(Qt.WindowNoState)
                gui.show()
                _pump()

                cases = [
                    (1366, 768, "landscape"),
                    (1280, 720, "landscape"),
                    (1280, 720, "portrait"),
                    (1024, 640, "landscape"),
                ]
                for width, height, mode in cases:
                    with self.subTest(width=width, height=height, mode=mode):
                        gui.set_workspace_layout_mode(mode)
                        gui.resize(width, height)
                        gui.apply_responsive_layout(width, height)
                        _pump()
                        overlaps = _find_sibling_overlaps(gui)
                        self.assertEqual(overlaps, [], f"Overlaps at {width}x{height} ({mode}): {overlaps}")
            finally:
                gui.hide()
                gui._terminate_workers()
                gui.deleteLater()
                _pump()

    def test_scroll_strip_does_not_override_child_button_styles(self):
        with (
            patch("ui.main_window.QTimer.singleShot"),
            patch("ui.main_window.apply_windows_dark_title_bar_impl"),
        ):
            gui = VideoTranslatorGUI()
            try:
                gui._initial_layout_finalized = True
                gui.show()
                _pump()
                for name in (
                    "header_actions_scroll",
                    "preview_transport_scroll",
                    "timeline_toolbar_scroll",
                ):
                    strip = getattr(gui, name)
                    self.assertEqual(
                        strip.viewport().objectName(),
                        "horizontalScrollStripViewport",
                    )
                    self.assertEqual(
                        strip.viewport().styleSheet(),
                        "",
                        f"{name}.viewport() should not carry an unscoped stylesheet",
                    )
                _assert_button_bg_color(self, gui.run_all_btn, "#4ed0b3", "gui.run_all_btn")
                _assert_button_bg_color(self, gui.export_btn, "#18314a", "gui.export_btn")
            finally:
                gui.hide()
                gui._terminate_workers()
                gui.deleteLater()
                _pump()

        with (
            patch("ui.views.launcher.QTimer.singleShot"),
            patch.object(LauncherWindow, "_detect_gpu_with_cuda", return_value=(False, "", False)),
        ):
            launcher = LauncherWindow()
            try:
                launcher.show()
                _pump()
                self.assertEqual(
                    launcher.header_actions_scroll.viewport().styleSheet(),
                    "",
                )
                _assert_button_bg_color(self, launcher.new_btn, "#4ecdc4", "launcher.new_btn")
            finally:
                launcher.hide()
                launcher.deleteLater()
                _pump()

    def test_launcher_no_button_overlaps_across_sizes(self):
        with (
            patch("ui.views.launcher.QTimer.singleShot"),
            patch.object(LauncherWindow, "_detect_gpu_with_cuda", return_value=(False, "", False)),
        ):
            launcher = LauncherWindow()
            try:
                self.assertIsInstance(launcher.header_actions_scroll, HorizontalScrollStrip)
                launcher.show()
                _pump()
                for width, height in ((1280, 720), (960, 600)):
                    with self.subTest(width=width, height=height):
                        launcher.setMinimumSize(0, 0)
                        launcher.resize(width, height)
                        _pump()
                        overlaps = _find_sibling_overlaps(launcher)
                        self.assertEqual(overlaps, [], f"Launcher overlaps at {width}x{height}: {overlaps}")
            finally:
                launcher.hide()
                launcher.deleteLater()
                _pump()


if __name__ == "__main__":
    unittest.main()
