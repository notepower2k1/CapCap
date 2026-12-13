import os
import sys
from contextlib import contextmanager
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
for folder in (PROJECT_ROOT, PROJECT_ROOT / "app", PROJECT_ROOT / "ui"):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QLabel,
    QScrollArea,
    QSlider,
    QSpinBox,
    QTabBar,
    QVBoxLayout,
    QWidget,
)

from ui.utils.display_utils import install_selection_wheel_guard


def _get_app():
    return QApplication.instance() or QApplication([])


@contextmanager
def _wheel_guard_installed():
    app = _get_app()
    prev_guard = getattr(app, "_capcap_selection_wheel_guard", None)
    if prev_guard is not None:
        app.removeEventFilter(prev_guard)
        delattr(app, "_capcap_selection_wheel_guard")

    guard = install_selection_wheel_guard(app)
    try:
        yield app, guard
    finally:
        if guard is not None:
            app.removeEventFilter(guard)
        if hasattr(app, "_capcap_selection_wheel_guard"):
            delattr(app, "_capcap_selection_wheel_guard")


def _send_wheel(widget, delta_y: int = -120):
    pos = QPointF(widget.rect().center())
    global_pos = QPointF(widget.mapToGlobal(widget.rect().center()))
    event = QWheelEvent(
        pos,
        global_pos,
        QPoint(0, 0),
        QPoint(0, delta_y),
        Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.NoModifier,
        Qt.ScrollPhase.NoScrollPhase,
        False,
    )
    QApplication.sendEvent(widget, event)


def _make_scrollable_host(app):
    scroll = QScrollArea()
    scroll.setWidgetResizable(True)
    scroll.resize(320, 200)

    container = QWidget()
    layout = QVBoxLayout(container)
    spacer_top = QLabel("Top")
    spacer_top.setFixedHeight(20)
    layout.addWidget(spacer_top)

    slot = QWidget()
    slot_layout = QVBoxLayout(slot)
    layout.addWidget(slot)

    spacer_bottom = QLabel("Bottom")
    spacer_bottom.setFixedHeight(600)
    layout.addWidget(spacer_bottom)

    scroll.setWidget(container)
    scroll.show()
    app.processEvents()
    return scroll, slot_layout


def test_wheel_on_combobox_inside_scroll_area_scrolls_parent_without_changing_selection():
    with _wheel_guard_installed() as (app, _guard):
        scroll, slot_layout = _make_scrollable_host(app)
        try:
            combo = QComboBox()
            combo.addItems(["Alpha", "Beta", "Gamma"])
            slot_layout.addWidget(combo)
            app.processEvents()

            assert combo.currentIndex() == 0
            assert scroll.verticalScrollBar().value() == 0
            assert scroll.verticalScrollBar().maximum() > 0

            _send_wheel(combo, delta_y=-120)
            app.processEvents()

            assert combo.currentIndex() == 0
            assert scroll.verticalScrollBar().value() > 0
        finally:
            scroll.close()
            scroll.deleteLater()
            app.processEvents()


def test_wheel_on_editable_combobox_line_edit_scrolls_parent_without_changing_selection():
    with _wheel_guard_installed() as (app, _guard):
        scroll, slot_layout = _make_scrollable_host(app)
        try:
            combo = QComboBox()
            combo.setEditable(True)
            combo.addItems(["First", "Second", "Third"])
            slot_layout.addWidget(combo)
            app.processEvents()

            line_edit = combo.lineEdit()
            assert line_edit is not None
            assert combo.currentIndex() == 0
            assert scroll.verticalScrollBar().value() == 0

            _send_wheel(line_edit, delta_y=-120)
            app.processEvents()

            assert combo.currentIndex() == 0
            assert scroll.verticalScrollBar().value() > 0
        finally:
            scroll.close()
            scroll.deleteLater()
            app.processEvents()


def test_wheel_on_tabbar_inside_scroll_area_scrolls_parent_without_changing_tab():
    with _wheel_guard_installed() as (app, _guard):
        scroll, slot_layout = _make_scrollable_host(app)
        try:
            tab = QTabBar()
            tab.addTab("Tab 1")
            tab.addTab("Tab 2")
            tab.addTab("Tab 3")
            slot_layout.addWidget(tab)
            app.processEvents()

            assert tab.currentIndex() == 0
            assert scroll.verticalScrollBar().value() == 0

            _send_wheel(tab, delta_y=-120)
            app.processEvents()

            assert tab.currentIndex() == 0
            assert scroll.verticalScrollBar().value() > 0
        finally:
            scroll.close()
            scroll.deleteLater()
            app.processEvents()


def test_wheel_on_combobox_inside_child_dialog_does_not_scroll_parent_window():
    with _wheel_guard_installed() as (app, _guard):
        scroll, _slot_layout = _make_scrollable_host(app)
        dialog = QDialog(scroll)
        try:
            dlg_layout = QVBoxLayout(dialog)
            combo = QComboBox(dialog)
            combo.addItems(["One", "Two", "Three"])
            dlg_layout.addWidget(combo)
            dialog.resize(220, 120)
            dialog.show()
            app.processEvents()

            assert combo.currentIndex() == 0
            assert scroll.verticalScrollBar().value() == 0

            _send_wheel(combo, delta_y=-120)
            app.processEvents()

            assert combo.currentIndex() == 0
            assert scroll.verticalScrollBar().value() == 0
        finally:
            dialog.close()
            dialog.deleteLater()
            scroll.close()
            scroll.deleteLater()
            app.processEvents()


def test_wheel_on_spinbox_doublespinbox_and_slider_still_changes_values():
    with _wheel_guard_installed() as (app, _guard):
        host = QWidget()
        layout = QVBoxLayout(host)
        spin = QSpinBox(host)
        spin.setRange(0, 100)
        spin.setValue(10)
        dspin = QDoubleSpinBox(host)
        dspin.setRange(0.0, 100.0)
        dspin.setValue(10.0)
        slider = QSlider(Qt.Orientation.Horizontal, host)
        slider.setRange(0, 100)
        slider.setValue(10)
        layout.addWidget(spin)
        layout.addWidget(dspin)
        layout.addWidget(slider)
        host.resize(240, 180)
        host.show()
        app.processEvents()

        try:
            _send_wheel(spin, delta_y=120)
            _send_wheel(dspin, delta_y=120)
            _send_wheel(slider, delta_y=120)
            app.processEvents()

            assert spin.value() > 10
            assert dspin.value() > 10.0
            assert slider.value() > 10
        finally:
            host.close()
            host.deleteLater()
            app.processEvents()


def test_install_selection_wheel_guard_is_idempotent():
    with _wheel_guard_installed() as (app, guard1):
        guard2 = install_selection_wheel_guard(app)
        assert guard1 is not None
        assert guard1 is guard2
