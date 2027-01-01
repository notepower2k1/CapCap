"""Modal dialog displaying CapCap System Doctor diagnostics."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QHeaderView,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from app.services.system_doctor import format_doctor_report, run_system_doctor

try:
    from i18n import t
except ImportError:
    from ui.i18n import t


_STATUS_COLORS = {
    "ok": QColor("#5eead4"),
    "warn": QColor("#fbbf24"),
    "error": QColor("#f87171"),
}

_STATUS_LABELS = {
    "ok": "OK",
    "warn": "WARN",
    "error": "ERROR",
}


class _SystemDoctorDialog(QDialog):
    """Dialog that re-measures wrapped table rows whenever it is resized."""

    def resizeEvent(self, event):
        super().resizeEvent(event)
        table = getattr(self, "_doctor_table", None)
        if table is not None:
            table.resizeRowsToContents()


def build_system_doctor_dialog(workspace_root: str, parent=None) -> QDialog:
    """Create the System Doctor dialog populated with live diagnostic checks."""
    dialog = _SystemDoctorDialog(parent)
    dialog.setWindowTitle(t("System Doctor"))
    dialog.setMinimumSize(760, 460)
    dialog.resize(900, 520)
    dialog.setStyleSheet(
        "QDialog { background: #0b0f17; color: #dde6f4; }"
        "QLabel#doctorTitle { font-size: 16px; font-weight: 700; color: #f1f5fb; }"
        "QLabel#doctorSummary { color: #9bb1cb; font-size: 12px; }"
        "QTableWidget { background: #131b29; color: #dde6f4; border: 1px solid #243247; border-radius: 6px; gridline-color: #1d293b; font-size: 12px; }"
        "QHeaderView::section { background: #182233; color: #b7c9e0; padding: 7px 10px; border: none; border-bottom: 1px solid #243247; font-weight: 600; }"
        "QTableWidget::item { padding: 6px 8px; }"
        "QPushButton { background-color: #1a2536; color: #eef4fc; border: 1px solid #2c3e57; border-radius: 7px; padding: 5px 11px; font-weight: 600; font-size: 11px; }"
        "QPushButton:hover { background-color: #24354d; border-color: #466e99; }"
        "QPushButton:disabled { background-color: #121a27; color: #647b96; border-color: #1e2c40; }"
    )

    layout = QVBoxLayout(dialog)
    layout.setContentsMargins(14, 14, 14, 14)
    layout.setSpacing(10)

    title = QLabel(t("System Doctor"), dialog)
    title.setObjectName("doctorTitle")
    layout.addWidget(title)

    summary = QLabel("", dialog)
    summary.setObjectName("doctorSummary")
    summary.setWordWrap(True)
    layout.addWidget(summary)

    table = QTableWidget(0, 4, dialog)
    table.setObjectName("doctorTable")
    dialog._doctor_table = table
    table.setHorizontalHeaderLabels([t("Check"), t("Status"), t("Detail"), t("Suggestion")])
    table.verticalHeader().setVisible(False)
    table.setEditTriggers(QTableWidget.NoEditTriggers)
    table.setSelectionMode(QTableWidget.NoSelection)
    table.setFocusPolicy(Qt.NoFocus)
    table.setWordWrap(True)
    table.setTextElideMode(Qt.ElideNone)
    header = table.horizontalHeader()
    header.setStretchLastSection(False)
    header.setSectionResizeMode(0, QHeaderView.ResizeToContents)
    header.setSectionResizeMode(1, QHeaderView.ResizeToContents)
    header.setSectionResizeMode(2, QHeaderView.Stretch)
    header.setSectionResizeMode(3, QHeaderView.Stretch)
    layout.addWidget(table, 1)

    state = {"checks": []}

    def _refresh():
        checks = run_system_doctor(workspace_root)
        state["checks"] = checks
        table.setRowCount(len(checks))
        ok_n = sum(1 for c in checks if c.status == "ok")
        warn_n = sum(1 for c in checks if c.status == "warn")
        err_n = sum(1 for c in checks if c.status == "error")
        summary.setText(
            t("Checks: {ok} OK · {warn} warnings · {error} errors", ok=ok_n, warn=warn_n, error=err_n)
        )
        for row_idx, item in enumerate(checks):
            lbl_item = QTableWidgetItem(item.label)
            status_item = QTableWidgetItem(_STATUS_LABELS.get(item.status, item.status.upper()))
            font = status_item.font()
            font.setBold(True)
            status_item.setFont(font)
            status_item.setForeground(_STATUS_COLORS.get(item.status, QColor("#dbe5f3")))
            detail_item = QTableWidgetItem(item.detail)
            detail_item.setToolTip(item.detail)
            hint_item = QTableWidgetItem(item.hint)
            hint_item.setToolTip(item.hint)
            table.setItem(row_idx, 0, lbl_item)
            table.setItem(row_idx, 1, status_item)
            table.setItem(row_idx, 2, detail_item)
            table.setItem(row_idx, 3, hint_item)
        table.resizeRowsToContents()

    _refresh()

    btn_row = QHBoxLayout()
    recheck_btn = QPushButton(t("Re-check"), dialog)
    recheck_btn.clicked.connect(_refresh)
    copy_btn = QPushButton(t("Copy Report"), dialog)

    def _copy():
        app = QApplication.instance()
        if app is not None and app.clipboard() is not None:
            app.clipboard().setText(format_doctor_report(state["checks"]))
            summary.setText(t("Diagnostic report copied to clipboard."))

    copy_btn.clicked.connect(_copy)
    close_btn = QPushButton(t("Close"), dialog)
    close_btn.clicked.connect(dialog.accept)

    btn_row.addWidget(recheck_btn)
    btn_row.addWidget(copy_btn)
    btn_row.addStretch(1)
    btn_row.addWidget(close_btn)
    layout.addLayout(btn_row)
    return dialog


def show_system_doctor_dialog(workspace_root: str, parent=None) -> QDialog:
    dialog = build_system_doctor_dialog(workspace_root, parent)
    dialog.exec()
    return dialog
