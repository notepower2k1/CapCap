"""Quick-reference dialog listing active CapCap keyboard shortcuts."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog,
    QHeaderView,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

try:
    from i18n import t
except ImportError:
    from ui.i18n import t


SHORTCUT_ITEMS: tuple[tuple[str, str], ...] = (
    ("Alt + ← / Alt + →", "Select previous / next subtitle cue"),
    ("F2", "Edit selected subtitle cue text"),
    ("Space", "Play / Pause (ignored while typing)"),
    ("Ctrl + B", "Split selected clip or subtitle"),
    ("Alt + M", "Merge selected clip or subtitle with next"),
    ("Delete", "Delete selected layer or cue (ignored while typing)"),
    ("Alt + R", "Toggle Ripple Move"),
    ("Alt + H", "Open edit history popup"),
    ("Ctrl + Z / Ctrl + Y", "Undo / Redo timeline edit"),
    ("Esc", "Clear timeline selection range"),
    ("F1", "Open Help Guide"),
    ("Shift + F1", "Inspect UI controls"),
)


def build_shortcuts_dialog(parent=None) -> QDialog:
    """Create the read-only keyboard shortcuts reference dialog."""
    dialog = QDialog(parent)
    dialog.setWindowTitle(t("Keyboard Shortcuts"))
    dialog.setMinimumSize(580, 440)
    dialog.resize(680, 520)
    dialog.setStyleSheet(
        "QDialog { background: #0b0f17; color: #dde6f4; }"
        "QLabel#shortcutsTitle { font-size: 16px; font-weight: 700; color: #f1f5fb; }"
        "QLabel#shortcutsHint { color: #9bb1cb; font-size: 12px; }"
        "QTableWidget { background: #131b29; color: #dde6f4; border: 1px solid #243247; border-radius: 6px; gridline-color: #1d293b; font-size: 13px; }"
        "QHeaderView::section { background: #182233; color: #b7c9e0; padding: 8px 12px; border: none; border-bottom: 1px solid #243247; font-weight: 600; font-size: 13px; }"
        "QTableWidget::item { padding: 8px 12px; }"
    )

    layout = QVBoxLayout(dialog)
    layout.setContentsMargins(14, 14, 14, 14)
    layout.setSpacing(10)

    title = QLabel(t("Keyboard Shortcuts"), dialog)
    title.setObjectName("shortcutsTitle")
    layout.addWidget(title)

    hint = QLabel(
        t("Single-key shortcuts are paused while editing text fields."),
        dialog,
    )
    hint.setObjectName("shortcutsHint")
    hint.setWordWrap(True)
    layout.addWidget(hint)

    table = QTableWidget(len(SHORTCUT_ITEMS), 2, dialog)
    table.setObjectName("shortcutsTable")
    table.setHorizontalHeaderLabels([t("Shortcut"), t("Action")])
    table.verticalHeader().setVisible(False)
    table.setEditTriggers(QTableWidget.NoEditTriggers)
    table.setSelectionMode(QTableWidget.NoSelection)
    table.setFocusPolicy(Qt.NoFocus)
    header = table.horizontalHeader()
    header.setSectionResizeMode(0, QHeaderView.ResizeToContents)
    header.setSectionResizeMode(1, QHeaderView.Stretch)

    for row_idx, (keys, desc) in enumerate(SHORTCUT_ITEMS):
        key_item = QTableWidgetItem(keys)
        key_font = key_item.font()
        key_font.setBold(True)
        key_item.setFont(key_font)
        key_item.setForeground(Qt.cyan)
        desc_item = QTableWidgetItem(t(desc))
        table.setItem(row_idx, 0, key_item)
        table.setItem(row_idx, 1, desc_item)

    table.resizeRowsToContents()
    layout.addWidget(table, 1)

    btn_row = QHBoxLayout()
    btn_row.addStretch(1)
    close_btn = QPushButton(t("Close"), dialog)
    close_btn.clicked.connect(dialog.accept)
    btn_row.addWidget(close_btn)
    layout.addLayout(btn_row)
    return dialog


def show_shortcuts_dialog(parent=None) -> QDialog:
    """Open the keyboard shortcuts dialog modally."""
    dialog = build_shortcuts_dialog(parent)
    dialog.exec()
    return dialog
