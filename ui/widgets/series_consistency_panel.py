"""Consistency check and cross-episode Find & Replace panel for Series Memory."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from i18n import qt_label, t
from services.series_consistency import (
    apply_series_replace,
    check_series_consistency,
    list_replace_backups,
    preview_series_replace,
    restore_replace_backup,
)


def _format_time(seconds: float) -> str:
    total_ms = max(0, int(round(float(seconds or 0.0) * 1000)))
    secs, _ms = divmod(total_ms, 1000)
    mins, secs = divmod(secs, 60)
    hours, mins = divmod(mins, 60)
    if hours:
        return f"{hours:02d}:{mins:02d}:{secs:02d}"
    return f"{mins:02d}:{secs:02d}"


class SeriesConsistencyPanel(QWidget):
    """Tab widget for cross-episode name consistency checks and Find & Replace."""

    def __init__(self, dialog):
        super().__init__(dialog)
        self.dialog = dialog
        self.series = None
        self.findings: list[dict] = []
        self.preview_data: dict | None = None
        self._updating_tree = False
        self.setObjectName("seriesPane")

        root_layout = QVBoxLayout(self)
        root_layout.setContentsMargins(8, 8, 8, 8)
        root_layout.setSpacing(10)

        # 1. Consistency section
        consistency_box = QGroupBox(qt_label("Name & terminology consistency"))
        consistency_layout = QVBoxLayout(consistency_box)

        top_bar = QHBoxLayout()
        self.check_btn = QPushButton(t("Check name consistency"))
        self.check_btn.clicked.connect(self.check_consistency)
        top_bar.addWidget(self.check_btn)

        self.use_in_replace_btn = QPushButton(qt_label("Load into Find & Replace"))
        self.use_in_replace_btn.setEnabled(False)
        self.use_in_replace_btn.clicked.connect(self.load_selected_into_replace)
        top_bar.addWidget(self.use_in_replace_btn)

        self.accept_variant_btn = QPushButton(t("Accept as variant"))
        self.accept_variant_btn.setEnabled(False)
        self.accept_variant_btn.clicked.connect(self.accept_selected_variant)
        top_bar.addWidget(self.accept_variant_btn)
        top_bar.addStretch()
        consistency_layout.addLayout(top_bar)

        advisory = QLabel(
            t(
                "Review suspicious name or term variants across linked episodes. "
                "Different nicknames or addressing can be intentional."
            )
        )
        advisory.setWordWrap(True)
        advisory.setObjectName("helperLabel")
        consistency_layout.addWidget(advisory)

        self.consistency_status = QLabel()
        self.consistency_status.setTextFormat(Qt.PlainText)
        self.consistency_status.setWordWrap(True)
        consistency_layout.addWidget(self.consistency_status)

        self.consistency_table = QTableWidget(0, 5)
        self.consistency_table.setHorizontalHeaderLabels(
            [
                t("Episode"),
                t("Cue / Time"),
                t("Standard name / term"),
                t("Subtitle"),
                t("Note"),
            ]
        )
        self.consistency_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.consistency_table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.consistency_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.consistency_table.verticalHeader().setVisible(False)
        cons_header = self.consistency_table.horizontalHeader()
        cons_header.setSectionResizeMode(0, QHeaderView.Interactive)
        cons_header.setSectionResizeMode(1, QHeaderView.Interactive)
        cons_header.setSectionResizeMode(2, QHeaderView.Interactive)
        cons_header.setSectionResizeMode(3, QHeaderView.Stretch)
        cons_header.setSectionResizeMode(4, QHeaderView.Stretch)
        self.consistency_table.setColumnWidth(0, 140)
        self.consistency_table.setColumnWidth(1, 105)
        self.consistency_table.setColumnWidth(2, 150)
        self.consistency_table.setMinimumHeight(130)
        self.consistency_table.itemSelectionChanged.connect(self._update_consistency_buttons)
        consistency_layout.addWidget(self.consistency_table, 1)

        root_layout.addWidget(consistency_box, 1)

        # 2. Find & Replace section
        replace_box = QGroupBox(qt_label("Find & Replace across series"))
        replace_layout = QVBoxLayout(replace_box)

        scope_label = QLabel(
            t(
                "Searches and replaces only in translated subtitles of episodes linked to this series. "
                "Source videos are never changed. Updating shared rules does not rewrite existing episodes."
            )
        )
        scope_label.setWordWrap(True)
        scope_label.setObjectName("helperLabel")
        replace_layout.addWidget(scope_label)

        row1 = QHBoxLayout()
        row1.addWidget(QLabel(t("Find:")))
        self.find_input = QLineEdit()
        row1.addWidget(self.find_input, 1)
        row1.addWidget(QLabel(t("Replace with:")))
        self.replace_input = QLineEdit()
        row1.addWidget(self.replace_input, 1)
        replace_layout.addLayout(row1)

        row2 = QHBoxLayout()
        self.whole_word_cb = QCheckBox(t("Whole word / phrase"))
        self.whole_word_cb.setChecked(True)
        row2.addWidget(self.whole_word_cb)
        self.match_case_cb = QCheckBox(t("Match case"))
        self.match_case_cb.setChecked(False)
        row2.addWidget(self.match_case_cb)
        row2.addStretch()
        self.preview_btn = QPushButton(t("Preview matches"))
        self.preview_btn.clicked.connect(self.preview_replace)
        row2.addWidget(self.preview_btn)
        replace_layout.addLayout(row2)

        self.replace_status = QLabel()
        self.replace_status.setTextFormat(Qt.PlainText)
        self.replace_status.setWordWrap(True)
        replace_layout.addWidget(self.replace_status)

        self.replace_tree = QTreeWidget()
        self.replace_tree.setColumnCount(5)
        self.replace_tree.setHeaderLabels(
            [
                t("Episode / Cue"),
                t("Time"),
                t("Before"),
                t("After"),
                t("Status"),
            ]
        )
        tree_header = self.replace_tree.header()
        tree_header.setSectionResizeMode(0, QHeaderView.Interactive)
        tree_header.setSectionResizeMode(1, QHeaderView.Interactive)
        tree_header.setSectionResizeMode(2, QHeaderView.Stretch)
        tree_header.setSectionResizeMode(3, QHeaderView.Stretch)
        tree_header.setSectionResizeMode(4, QHeaderView.Interactive)
        self.replace_tree.setColumnWidth(0, 190)
        self.replace_tree.setColumnWidth(1, 100)
        self.replace_tree.setColumnWidth(4, 110)
        self.replace_tree.setMinimumHeight(150)
        self.replace_tree.itemChanged.connect(self._on_tree_item_changed)
        replace_layout.addWidget(self.replace_tree, 1)

        actions_row = QHBoxLayout()
        self.apply_replace_btn = QPushButton(t("Apply selected replacements"))
        self.apply_replace_btn.setEnabled(False)
        self.apply_replace_btn.clicked.connect(self.apply_replace)
        actions_row.addWidget(self.apply_replace_btn)
        actions_row.addStretch()
        actions_row.addWidget(QLabel(t("Backups:")))
        self.backup_combo = QComboBox()
        self.backup_combo.setMinimumWidth(240)
        actions_row.addWidget(self.backup_combo)
        self.restore_backup_btn = QPushButton(t("Restore backup"))
        self.restore_backup_btn.setEnabled(False)
        self.restore_backup_btn.clicked.connect(self.restore_selected_backup)
        actions_row.addWidget(self.restore_backup_btn)
        replace_layout.addLayout(actions_row)

        root_layout.addWidget(replace_box, 1)

    def set_series(self, series: dict | None) -> None:
        self.series = series
        self.findings = []
        self.preview_data = None
        self.consistency_table.setRowCount(0)
        self.replace_tree.clear()
        self.consistency_status.clear()
        self.replace_status.clear()
        has_series = series is not None
        self.check_btn.setEnabled(has_series)
        self.preview_btn.setEnabled(has_series)
        self._update_consistency_buttons()
        self._update_apply_button_state()
        self.refresh_backups()

    def _selected_finding(self) -> dict | None:
        row = self.consistency_table.currentRow()
        if row < 0:
            return None
        item = self.consistency_table.item(row, 0)
        data = item.data(Qt.UserRole) if item is not None else None
        return data if isinstance(data, dict) else None

    def _update_consistency_buttons(self) -> None:
        has_selection = self._selected_finding() is not None
        self.use_in_replace_btn.setEnabled(has_selection)
        self.accept_variant_btn.setEnabled(has_selection)

    def check_consistency(self) -> None:
        if not self.series:
            return
        series_data = self.series
        if hasattr(self.dialog, "draft"):
            try:
                series_data = self.dialog.draft()
            except (ValueError, TypeError):
                series_data = self.series
        try:
            result = check_series_consistency(
                self.dialog.gui.workspace_root,
                series_data,
                open_project_root=self.dialog.controller.root(),
                open_segments=getattr(self.dialog.gui, "current_segments", None),
                open_translated_segments=getattr(self.dialog.gui, "current_translated_segments", None),
                busy_project_roots=self.dialog.controller.busy_project_roots(),
            )
        except (OSError, ValueError, TypeError) as exc:
            self.consistency_status.setText(t(str(exc)))
            return

        self.findings = list(result.get("findings") or [])
        self.consistency_table.setRowCount(len(self.findings))
        for row, finding in enumerate(self.findings):
            ep_item = QTableWidgetItem(str(finding.get("episode_name") or ""))
            ep_item.setData(Qt.UserRole, finding)
            self.consistency_table.setItem(row, 0, ep_item)

            cue_text = f'#{int(finding.get("cue_index", 0)) + 1} ({_format_time(finding.get("start", 0.0))})'
            self.consistency_table.setItem(row, 1, QTableWidgetItem(cue_text))

            rule_text = str(finding.get("rule_label") or finding.get("canonical") or "")
            self.consistency_table.setItem(row, 2, QTableWidgetItem(rule_text))

            sub_text = str(finding.get("subtitle_text") or "")
            sub_item = QTableWidgetItem(sub_text)
            sub_item.setToolTip(sub_text)
            self.consistency_table.setItem(row, 3, sub_item)

            reason = t(str(finding.get("reason") or ""))
            found = str(finding.get("found_text") or "").strip()
            note = f"{found}: {reason}" if found else reason
            note_item = QTableWidgetItem(note)
            note_item.setToolTip(note)
            self.consistency_table.setItem(row, 4, note_item)

        self.consistency_status.setText(
            t(
                "Checked {checked}/{linked} linked episode(s): {count} item(s) to review.",
                checked=result.get("checked_episodes", 0),
                linked=result.get("linked_episodes", 0),
                count=len(self.findings),
            )
        )
        self._update_consistency_buttons()

    def load_selected_into_replace(self) -> None:
        finding = self._selected_finding()
        if not finding:
            return
        found = str(finding.get("found_text") or "").strip()
        canonical = str(finding.get("canonical") or "").strip()
        if found:
            self.find_input.setText(found)
        else:
            self.find_input.clear()
        self.replace_input.setText(canonical)
        self.find_input.setFocus()

    def accept_selected_variant(self) -> None:
        finding = self._selected_finding()
        if not finding:
            return
        found = str(finding.get("found_text") or "").strip()
        if found:
            variant = found
        else:
            raw_variant, ok = QInputDialog.getText(
                self,
                t("Accept as variant"),
                t("Enter accepted variant for {rule}:", rule=finding.get("rule_label", "")),
            )
            variant = str(raw_variant or "").strip()
            if not ok or not variant:
                return
        added = self.dialog.add_accepted_variant(
            finding.get("target_type"),
            finding.get("target_key"),
            variant,
        )
        if added:
            self.consistency_table.setRowCount(0)
            self.findings = []
            self._update_consistency_buttons()
            self.consistency_status.setText(
                t(
                    'Added "{variant}" to the series draft. Click Update series memory to save the shared rule (existing episodes are not modified).',
                    variant=variant,
                )
            )
        else:
            self.consistency_status.setText(
                t(
                    '"{variant}" is already accepted or its rule was not found in the series draft.',
                    variant=variant,
                )
            )

    def preview_replace(self) -> None:
        if not self.series:
            return
        self.replace_tree.clear()
        self.preview_data = None
        self._update_apply_button_state()
        try:
            preview = preview_series_replace(
                self.dialog.gui.workspace_root,
                self.series["id"],
                self.find_input.text(),
                self.replace_input.text(),
                match_case=self.match_case_cb.isChecked(),
                whole_word=self.whole_word_cb.isChecked(),
                open_project_root=self.dialog.controller.root(),
                open_segments=getattr(self.dialog.gui, "current_segments", None),
                open_translated_segments=getattr(self.dialog.gui, "current_translated_segments", None),
                busy_project_roots=self.dialog.controller.busy_project_roots(),
            )
        except ValueError as exc:
            self.replace_status.setText(t(str(exc)))
            return

        if preview.get("total_cues", 0) == 0:
            self.replace_status.setText(t("No matches found in translated subtitles of linked episodes."))
            return

        self.preview_data = preview
        self._updating_tree = True
        try:
            for ep in preview.get("episodes", []):
                matches = ep.get("matches") or []
                is_open = bool(ep.get("is_open"))
                is_running = bool(ep.get("is_running"))
                ep_label = f'{ep["episode_name"]} ({len(matches)})'
                if is_open:
                    ep_label += " · " + t("Open")
                if is_running:
                    ep_label += " · " + t("Running (skipped)")
                    ep_status = t("Running (skipped)")
                elif is_open:
                    ep_status = t("Open")
                else:
                    ep_status = t("Ready")

                ep_item = QTreeWidgetItem([ep_label, "", "", "", ep_status])
                ep_item.setData(0, Qt.UserRole, ep["project_root"])
                if is_running:
                    ep_item.setFlags((ep_item.flags() | Qt.ItemIsUserCheckable) & ~Qt.ItemIsEnabled)
                    ep_item.setCheckState(0, Qt.Unchecked)
                else:
                    ep_item.setFlags(ep_item.flags() | Qt.ItemIsUserCheckable | Qt.ItemIsEnabled)
                    ep_item.setCheckState(0, Qt.Checked)

                for match in matches:
                    cue_label = f'#{int(match["cue_index"]) + 1}'
                    time_label = f'{_format_time(match["start"])} - {_format_time(match["end"])}'
                    child_status = t("Running (skipped)") if is_running else t("Pending")
                    child = QTreeWidgetItem(
                        [cue_label, time_label, match["before"], match["after"], child_status]
                    )
                    child.setData(0, Qt.UserRole, int(match["cue_index"]))
                    child.setToolTip(2, str(match["before"]))
                    child.setToolTip(3, str(match["after"]))
                    if is_running:
                        child.setFlags((child.flags() | Qt.ItemIsUserCheckable) & ~Qt.ItemIsEnabled)
                        child.setCheckState(0, Qt.Unchecked)
                    else:
                        child.setFlags(child.flags() | Qt.ItemIsUserCheckable | Qt.ItemIsEnabled)
                        child.setCheckState(0, Qt.Checked)
                    ep_item.addChild(child)

                self.replace_tree.addTopLevelItem(ep_item)
        finally:
            self._updating_tree = False

        self.replace_tree.expandAll()
        self.replace_status.setText(
            t(
                "Found {matches} match(es) across {cues} cue(s) in {episodes} episode(s).",
                matches=preview["total_matches"],
                cues=preview["total_cues"],
                episodes=preview["total_episodes"],
            )
        )
        self._update_apply_button_state()

    def _on_tree_item_changed(self, item: QTreeWidgetItem, column: int) -> None:
        if self._updating_tree or column != 0:
            return
        self._updating_tree = True
        try:
            if item.parent() is None:
                state = item.checkState(0)
                for idx in range(item.childCount()):
                    child = item.child(idx)
                    if child.flags() & Qt.ItemIsEnabled:
                        child.setCheckState(0, state)
            else:
                parent = item.parent()
                enabled_children = [
                    parent.child(idx)
                    for idx in range(parent.childCount())
                    if parent.child(idx).flags() & Qt.ItemIsEnabled
                ]
                if enabled_children:
                    checked_count = sum(
                        1 for child in enabled_children if child.checkState(0) == Qt.Checked
                    )
                    if checked_count == 0:
                        parent.setCheckState(0, Qt.Unchecked)
                    elif checked_count == len(enabled_children):
                        parent.setCheckState(0, Qt.Checked)
                    else:
                        parent.setCheckState(0, Qt.PartiallyChecked)
        finally:
            self._updating_tree = False
        self._update_apply_button_state()

    def selected_cues_by_project(self) -> dict[str, list[int]]:
        selected: dict[str, list[int]] = {}
        for idx in range(self.replace_tree.topLevelItemCount()):
            ep_item = self.replace_tree.topLevelItem(idx)
            if not (ep_item.flags() & Qt.ItemIsEnabled):
                continue
            project_root = ep_item.data(0, Qt.UserRole)
            cues: list[int] = []
            for j in range(ep_item.childCount()):
                child = ep_item.child(j)
                if (child.flags() & Qt.ItemIsEnabled) and child.checkState(0) == Qt.Checked:
                    cues.append(int(child.data(0, Qt.UserRole)))
            if cues and project_root:
                selected[str(project_root)] = cues
        return selected

    def _update_apply_button_state(self) -> None:
        has_selected = bool(self.preview_data and self.selected_cues_by_project())
        self.apply_replace_btn.setEnabled(has_selected)

    def apply_replace(self) -> None:
        if not self.series or not self.preview_data:
            return
        selected = self.selected_cues_by_project()
        if not selected:
            return
        total_cues = sum(len(cues) for cues in selected.values())
        answer = QMessageBox.question(
            self,
            t("Confirm series replace"),
            t(
                "Replace {cues} cue(s) in {episodes} linked episode(s)? A backup will be created first and changed cues will be marked to regenerate TTS.",
                cues=total_cues,
                episodes=len(selected),
            ),
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if answer != QMessageBox.Yes:
            return
        try:
            result = apply_series_replace(
                self.dialog.gui.workspace_root,
                self.preview_data,
                selected_cues_by_project=selected,
                open_project_root=self.dialog.controller.root(),
                open_translated_segments=getattr(self.dialog.gui, "current_translated_segments", None),
                open_apply_callback=self.dialog.controller.apply_open_episode_translations,
                busy_project_roots=self.dialog.controller.busy_project_roots(),
            )
        except (OSError, ValueError, TypeError) as exc:
            self.dialog.show_error(exc)
            return

        self.refresh_backups()
        self.preview_data = None
        self.replace_tree.clear()
        self._update_apply_button_state()

        updated_projects = result.get("updated_projects", 0)
        updated_cues = result.get("updated_cues", 0)
        backup_id = result.get("backup_id", "")
        skipped = result.get("skipped") or []
        parts: list[str] = []
        if updated_projects:
            parts.append(
                t(
                    "Updated {cues} cue(s) in {episodes} episode(s). Backup: {backup_id}.",
                    cues=updated_cues,
                    episodes=updated_projects,
                    backup_id=backup_id,
                )
            )
        else:
            parts.append(t("No episodes were updated."))
        if skipped:
            reasons = "; ".join(
                f'{item.get("episode_name", "")}: {t(str(item.get("reason") or ""))}'
                for item in skipped
            )
            parts.append(t("Skipped {count} episode(s): {reasons}", count=len(skipped), reasons=reasons))
        self.replace_status.setText(" ".join(parts))

    def refresh_backups(self) -> None:
        self.backup_combo.clear()
        if not self.series:
            self.restore_backup_btn.setEnabled(False)
            return
        backups = list_replace_backups(self.dialog.gui.workspace_root, self.series["id"])
        for backup in backups:
            backup_id = str(backup.get("backup_id") or "")
            created_at = str(backup.get("created_at") or "")
            cues_count = sum(len(ep.get("matches") or []) for ep in (backup.get("episodes") or []))
            label = f'{backup_id} · {created_at} · {cues_count} {t("cues")}'
            if backup.get("restored_at"):
                label += f' [{t("restored")}]'
            self.backup_combo.addItem(label, backup_id)
        self.restore_backup_btn.setEnabled(self.backup_combo.count() > 0)

    def restore_selected_backup(self) -> None:
        if not self.series:
            return
        backup_id = self.backup_combo.currentData()
        if not backup_id:
            return
        answer = QMessageBox.question(
            self,
            t("Restore backup"),
            t(
                "Restore translated subtitles from backup {backup_id}? Episodes edited after this replacement will be skipped.",
                backup_id=backup_id,
            ),
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if answer != QMessageBox.Yes:
            return
        try:
            result = restore_replace_backup(
                self.dialog.gui.workspace_root,
                self.series["id"],
                backup_id,
                open_project_root=self.dialog.controller.root(),
                open_translated_segments=getattr(self.dialog.gui, "current_translated_segments", None),
                open_restore_callback=self.dialog.controller.restore_open_episode_translations,
                busy_project_roots=self.dialog.controller.busy_project_roots(),
            )
        except (OSError, ValueError, FileNotFoundError) as exc:
            self.dialog.show_error(exc)
            return

        self.refresh_backups()
        self.preview_data = None
        self.replace_tree.clear()
        self._update_apply_button_state()

        restored_projects = result.get("restored_projects", 0)
        skipped = result.get("skipped") or []
        parts = [
            t(
                "Restored {episodes} episode(s) from backup {backup_id}.",
                episodes=restored_projects,
                backup_id=backup_id,
            )
        ]
        if skipped:
            reasons = "; ".join(
                f'{item.get("episode_name", "")}: {t(str(item.get("reason") or ""))}'
                for item in skipped
            )
            parts.append(t("Skipped {count} episode(s): {reasons}", count=len(skipped), reasons=reasons))
        self.replace_status.setText(" ".join(parts))
