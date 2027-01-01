"""Modal dialog for size- and age-based cache cleanup."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QDialog,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from app.services.cache_cleanup import cleanup_cache, scan_storage_breakdown

try:
    from i18n import t
except ImportError:
    from ui.i18n import t


def _fmt_size(num_bytes: int) -> str:
    value = max(0, int(num_bytes))
    if value >= 1024 ** 3:
        return f"{value / (1024 ** 3):.2f} GB"
    if value >= 1024 ** 2:
        return f"{value / (1024 ** 2):.1f} MB"
    return f"{value / 1024:.0f} KB"


_fmt_mb = _fmt_size


def build_cache_cleanup_dialog(workspace_root: str, *, active_project_id: str = "", parent=None) -> QDialog:
    """Create the cache cleanup dialog with live dry-run preview and storage breakdown."""
    dialog = QDialog(parent)
    dialog.setWindowTitle(t("Cache Cleanup"))
    dialog.setMinimumSize(620, 480)
    dialog.resize(700, 520)
    dialog.setStyleSheet(
        "QDialog { background: #0b0f17; color: #dde6f4; }"
        "QLabel#cacheTitle { font-size: 16px; font-weight: 700; color: #f1f5fb; }"
        "QLabel#cacheSection { font-size: 13px; font-weight: 600; color: #dde6f4; }"
        "QLabel#cacheInfo { color: #9bb1cb; font-size: 12px; }"
        "QTableWidget { background: #131b29; color: #dde6f4; border: 1px solid #243247; border-radius: 6px; gridline-color: #1d293b; font-size: 13px; }"
        "QHeaderView::section { background: #182233; color: #b7c9e0; padding: 6px 8px; border: none; border-bottom: 1px solid #243247; font-weight: 600; }"
        "QTableWidget::item { padding: 6px 8px; }"
        "QPushButton { background: #22344d; color: #f8fbff; border: 1px solid #34506f; border-radius: 8px; padding: 6px 16px; font-weight: 600; }"
        "QPushButton:hover { background: #29405d; }"
        "QPushButton:pressed { background: #1d2d42; }"
        "QPushButton:disabled { background: #182233; color: #647b96; border-color: #243247; }"
    )

    layout = QVBoxLayout(dialog)
    layout.setContentsMargins(16, 16, 16, 16)
    layout.setSpacing(10)

    title = QLabel(t("Cache Cleanup"), dialog)
    title.setObjectName("cacheTitle")
    layout.addWidget(title)

    hint = QLabel(
        t("Removes expired or over-budget temporary caches while keeping the open project safe."),
        dialog,
    )
    hint.setObjectName("cacheInfo")
    hint.setWordWrap(True)
    layout.addWidget(hint)

    scope = QLabel(
        t("Scope: cleans temporary caches across all projects; source videos and exported files are never deleted."),
        dialog,
    )
    scope.setObjectName("cacheInfo")
    scope.setWordWrap(True)
    layout.addWidget(scope)

    form = QFormLayout()
    max_mb_spin = QSpinBox(dialog)
    max_mb_spin.setObjectName("cacheMaxMbSpin")
    max_mb_spin.setRange(0, 100_000)
    max_mb_spin.setSingleStep(100)
    max_mb_spin.setValue(500)
    max_mb_spin.setSuffix(" MB")

    max_days_spin = QSpinBox(dialog)
    max_days_spin.setObjectName("cacheMaxDaysSpin")
    max_days_spin.setRange(0, 365)
    max_days_spin.setValue(14)
    max_days_spin.setSuffix(" " + t("days"))

    form.addRow(t("Maximum cache size"), max_mb_spin)
    form.addRow(t("Delete caches older than"), max_days_spin)
    layout.addLayout(form)

    stats_label = QLabel("", dialog)
    stats_label.setObjectName("cacheStatsLabel")
    stats_label.setWordWrap(True)
    layout.addWidget(stats_label)

    breakdown_title = QLabel(t("Storage Breakdown (largest first)"), dialog)
    breakdown_title.setObjectName("cacheSection")
    layout.addWidget(breakdown_title)

    storage_table = QTableWidget(0, 4, dialog)
    storage_table.setObjectName("storageTable")
    storage_table.setHorizontalHeaderLabels([t("Item"), t("Type"), t("Size"), t("Status")])
    storage_table.verticalHeader().setVisible(False)
    storage_table.setEditTriggers(QTableWidget.NoEditTriggers)
    storage_table.setSelectionMode(QTableWidget.NoSelection)
    storage_table.setFocusPolicy(Qt.NoFocus)
    header = storage_table.horizontalHeader()
    header.setSectionResizeMode(0, QHeaderView.Stretch)
    header.setSectionResizeMode(1, QHeaderView.ResizeToContents)
    header.setSectionResizeMode(2, QHeaderView.ResizeToContents)
    header.setSectionResizeMode(3, QHeaderView.ResizeToContents)
    layout.addWidget(storage_table, 1)

    clean_btn = QPushButton(t("Clean Cache"), dialog)

    def _refresh_breakdown():
        items = scan_storage_breakdown(workspace_root, active_project_id=active_project_id)
        storage_table.setRowCount(len(items))
        for row_idx, item in enumerate(items):
            name_item = QTableWidgetItem(item.label)
            name_item.setToolTip(str(item.path))
            type_item = QTableWidgetItem(t("Project") if item.group == "project" else t("Cache"))
            size_item = QTableWidgetItem(_fmt_size(item.size_bytes))
            size_item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
            if item.protected:
                status_text = t("Protected")
                status_color = QColor("#5eead4")
            elif item.group == "project":
                status_text = t("Saved project")
                status_color = QColor("#9bb1cb")
            else:
                status_text = t("Temporary cache")
                status_color = QColor("#fbbf24")
            status_item = QTableWidgetItem(status_text)
            status_item.setForeground(status_color)
            storage_table.setItem(row_idx, 0, name_item)
            storage_table.setItem(row_idx, 1, type_item)
            storage_table.setItem(row_idx, 2, size_item)
            storage_table.setItem(row_idx, 3, status_item)
        storage_table.resizeRowsToContents()

    def _preview():
        report = cleanup_cache(
            workspace_root,
            active_project_id=active_project_id,
            max_size_mb=float(max_mb_spin.value()),
            max_age_days=float(max_days_spin.value()),
            dry_run=True,
        )
        proj_bytes = sum(
            i.size_bytes
            for i in scan_storage_breakdown(workspace_root, active_project_id=active_project_id)
            if i.group == "project"
        )
        stats_label.setText(
            t(
                "Projects: {projects} · Total cache: {total} · Protected: {protected}\n"
                "Reclaimable cache: {reclaim} ({count} item(s))",
                projects=_fmt_size(proj_bytes),
                total=_fmt_size(report.total_bytes_before),
                protected=_fmt_size(report.protected_bytes),
                reclaim=_fmt_size(report.removed_bytes),
                count=len(report.removed_paths),
            )
        )
        clean_btn.setEnabled(bool(report.removed_paths))

    def _clean():
        preview = cleanup_cache(
            workspace_root,
            active_project_id=active_project_id,
            max_size_mb=float(max_mb_spin.value()),
            max_age_days=float(max_days_spin.value()),
            dry_run=True,
        )
        if not preview.removed_paths:
            return
        reply = QMessageBox.question(
            dialog,
            t("Cache Cleanup"),
            t(
                "Delete {count} cache item(s) ({size})?\n\nActive project files and logs will be kept.",
                count=len(preview.removed_paths),
                size=_fmt_mb(preview.removed_bytes),
            ),
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if reply != QMessageBox.Yes:
            return
        result = cleanup_cache(
            workspace_root,
            active_project_id=active_project_id,
            max_size_mb=float(max_mb_spin.value()),
            max_age_days=float(max_days_spin.value()),
            dry_run=False,
        )
        QMessageBox.information(
            dialog,
            t("Cache Cleanup"),
            t(
                "Freed {size} ({count} item(s) removed).",
                size=_fmt_mb(result.removed_bytes),
                count=len(result.removed_paths),
            ),
        )
        _preview()
        _refresh_breakdown()

    max_mb_spin.valueChanged.connect(_preview)
    max_days_spin.valueChanged.connect(_preview)
    clean_btn.clicked.connect(_clean)
    _preview()
    _refresh_breakdown()

    btn_row = QHBoxLayout()
    btn_row.addWidget(clean_btn)
    btn_row.addStretch(1)
    close_btn = QPushButton(t("Close"), dialog)
    close_btn.clicked.connect(dialog.accept)
    btn_row.addWidget(close_btn)
    layout.addLayout(btn_row)
    return dialog


def show_cache_cleanup_dialog(workspace_root: str, *, active_project_id: str = "", parent=None) -> QDialog:
    dialog = build_cache_cleanup_dialog(workspace_root, active_project_id=active_project_id, parent=parent)
    dialog.exec()
    return dialog
