"""Quick-reference dialog listing active CapCap keyboard shortcuts."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog,
    QHeaderView,
    QHBoxLayout,
    QLabel,
    QLineEdit,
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
    ("Shift + Drag ruler", "Select a timeline range (re-transcribe or extend)"),
    ("Right-click V1 / A1 clip", "Add/insert clips, speed, volume, transform, freeze frame, transitions"),
    ("Right-click selected range", "Actions on the selected timeline range"),
    ("Ctrl + Mouse wheel (Timeline)", "Zoom timeline in / out at cursor"),
    ("Drag clip edges", "Trim clip start or end"),
    ("Drag ≡ handle on track label", "Reorder overlay layer stacking (Logo, Mask, Text, PiP)"),
    ("Click link icon (V1–A1)", "Link or unlink source video and original audio"),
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
        "QLineEdit { background: #131b29; color: #dde6f4; border: 1px solid #243247; border-radius: 6px; padding: 8px 10px; font-size: 13px; selection-background-color: #285578; }"
        "QLineEdit:focus { border-color: #4ed0b3; }"
        "QLineEdit:disabled { background: #0f1826; color: #647b96; border-color: #1d293b; }"
        "QPushButton { background: #22344d; color: #f8fbff; border: 1px solid #34506f; border-radius: 8px; padding: 6px 16px; font-weight: 600; }"
        "QPushButton:hover { background: #29405d; }"
        "QPushButton:pressed { background: #1d2d42; }"
        "QPushButton:disabled { background: #182233; color: #647b96; border-color: #243247; }"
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

    search_edit = QLineEdit(dialog)
    search_edit.setObjectName("shortcutsSearchEdit")
    search_edit.setClearButtonEnabled(True)
    search_edit.setPlaceholderText(t("Search shortcuts..."))
    layout.addWidget(search_edit)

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
        key_item = QTableWidgetItem(t(keys))
        key_font = key_item.font()
        key_font.setBold(True)
        key_item.setFont(key_font)
        key_item.setForeground(Qt.cyan)
        desc_item = QTableWidgetItem(t(desc))
        table.setItem(row_idx, 0, key_item)
        table.setItem(row_idx, 1, desc_item)

    def _filter_shortcuts(query: str) -> None:
        needle = str(query or "").strip().casefold()
        for row in range(table.rowCount()):
            key_item = table.item(row, 0)
            desc_item = table.item(row, 1)
            key_text = key_item.text().casefold() if key_item is not None else ""
            desc_text = desc_item.text().casefold() if desc_item is not None else ""
            matches = not needle or needle in key_text or needle in desc_text
            table.setRowHidden(row, not matches)

    search_edit.textChanged.connect(_filter_shortcuts)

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
