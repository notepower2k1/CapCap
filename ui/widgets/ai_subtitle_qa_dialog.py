"""Review and apply optional AI content-QA suggestions for subtitles."""
from PySide6.QtCore import (QAbstractTableModel, QModelIndex, QSortFilterProxyModel,
    Qt)
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDialog,
    QHBoxLayout, QHeaderView, QLabel, QPlainTextEdit, QProgressBar, QPushButton,
    QSplitter, QTableView, QVBoxLayout, QWidget)

from app.translation.ai_subtitle_qa import QA_ISSUE_TYPES
from i18n import t
from ui.widgets.translation_progress_dialog import provider_label

ISSUE_TYPE_LABELS = dict(QA_ISSUE_TYPES)
QA_HEADERS = ("Apply", "Location", "Severity", "Issue type", "Reason")


class AiQaTableModel(QAbstractTableModel):
    def __init__(self, cues=(), parent=None):
        super().__init__(parent)
        self.findings = []
        self.cues_by_id = {cue["id"]: cue for cue in (cues or [])}
        self.edited_suggestions = {}
        self.checked = set()
        self.busy = False
        self.transcript_only = False

    def set_transcript_only(self, enabled: bool) -> None:
        self.transcript_only = bool(enabled)
        if self.findings:
            self.dataChanged.emit(
                self.index(0, 0), self.index(len(self.findings) - 1, len(QA_HEADERS) - 1)
            )

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.findings)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(QA_HEADERS)

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if orientation == Qt.Horizontal and role == Qt.DisplayRole and 0 <= section < len(QA_HEADERS):
            return t(QA_HEADERS[section])

    def current_text(self, cue_id):
        cue = self.cues_by_id.get(cue_id) or {}
        if self.transcript_only:
            return str(cue.get("original") or cue.get("translated") or cue.get("text") or "")
        text = cue.get("translated")
        if text is None:
            text = cue.get("text", "")
        return str(text or "")

    def effective_suggestion(self, finding):
        cue_id = finding.get("id")
        if cue_id in self.edited_suggestions:
            return self.edited_suggestions[cue_id]
        return str(finding.get("suggested_text") or "")

    def is_applicable(self, finding):
        suggestion = self.effective_suggestion(finding).strip()
        return bool(suggestion) and suggestion != self.current_text(finding.get("id")).strip()

    def _row_for(self, cue_id):
        for row, finding in enumerate(self.findings):
            if finding.get("id") == cue_id:
                return row
        return -1

    def flags(self, index):
        flags = Qt.ItemIsEnabled | Qt.ItemIsSelectable
        if (index.isValid() and index.column() == 0 and not self.busy
                and 0 <= index.row() < len(self.findings)
                and self.is_applicable(self.findings[index.row()])):
            flags |= Qt.ItemIsUserCheckable
        return flags

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid() or not 0 <= index.row() < len(self.findings):
            return None
        finding = self.findings[index.row()]
        cue_id = finding.get("id")
        if role == Qt.UserRole:
            return finding.get("issue_type", "")
        if role == Qt.UserRole + 1:
            return finding.get("severity", "")
        if role == Qt.CheckStateRole and index.column() == 0:
            return Qt.Checked if cue_id in self.checked else Qt.Unchecked
        if role == Qt.DisplayRole:
            if index.column() == 0:
                return ""
            if index.column() == 1:
                cue = self.cues_by_id.get(cue_id) or {}
                try:
                    seconds = max(0, int(float(cue.get("start", 0))))
                except (TypeError, ValueError):
                    seconds = 0
                return f"{t('Main subtitles')} #{int(finding.get('index', 0)) + 1} · {seconds // 60:02d}:{seconds % 60:02d}"
            if index.column() == 2:
                severity = finding.get("severity", "medium")
                return t("High" if severity == "high" else "Medium")
            if index.column() == 3:
                issue_type = finding.get("issue_type", "")
                return t(ISSUE_TYPE_LABELS.get(issue_type, issue_type))
            if index.column() == 4:
                return str(finding.get("reason") or "")
        if role == Qt.ForegroundRole and index.column() == 2:
            return QColor("#fbbf24" if finding.get("severity") == "high" else "#92b4d7")
        if role == Qt.ToolTipRole:
            return str(finding.get("reason") or "")
        return None

    def setData(self, index, value, role=Qt.EditRole):
        if role != Qt.CheckStateRole or not self.flags(index) & Qt.ItemIsUserCheckable:
            return False
        cue_id = self.findings[index.row()].get("id")
        if value in (Qt.Checked, Qt.Checked.value):
            self.checked.add(cue_id)
        else:
            self.checked.discard(cue_id)
        self.dataChanged.emit(index, index, [Qt.CheckStateRole])
        return True

    def set_findings(self, findings):
        self.beginResetModel()
        rows = [finding for finding in (findings or []) if isinstance(finding, dict)]
        ids = {finding.get("id") for finding in rows}
        self.edited_suggestions = {key: value for key, value in self.edited_suggestions.items() if key in ids}
        self.findings = rows
        self.checked = set()
        for finding in self.findings:
            cue_id = finding.get("id")
            if cue_id and finding.get("severity") == "high" and self.is_applicable(finding):
                self.checked.add(cue_id)
        self.endResetModel()

    def set_edited_suggestion(self, cue_id, text):
        text = str(text or "")
        self.edited_suggestions[cue_id] = text
        row = self._row_for(cue_id)
        finding = self.findings[row] if row >= 0 else None
        if finding is not None and self.is_applicable(finding):
            self.checked.add(cue_id)
        else:
            self.checked.discard(cue_id)
        if row >= 0:
            self.dataChanged.emit(self.index(row, 0), self.index(row, len(QA_HEADERS) - 1),
                                  [Qt.CheckStateRole, Qt.DisplayRole])

    def select_all_applicable(self, checked):
        if self.busy:
            return
        for finding in self.findings:
            if not self.is_applicable(finding):
                continue
            cue_id = finding.get("id")
            if checked:
                self.checked.add(cue_id)
            else:
                self.checked.discard(cue_id)
        if self.findings:
            self.dataChanged.emit(self.index(0, 0), self.index(len(self.findings) - 1, len(QA_HEADERS) - 1),
                                  [Qt.CheckStateRole])

    def set_busy(self, busy):
        self.busy = bool(busy)
        if self.findings:
            self.dataChanged.emit(self.index(0, 0), self.index(len(self.findings) - 1, len(QA_HEADERS) - 1))


class AiQaFilterProxy(QSortFilterProxyModel):
    issue_type = ""

    def filterAcceptsRow(self, row, parent):
        if not self.issue_type:
            return True
        index = self.sourceModel().index(row, 0, parent)
        return index.data(Qt.UserRole) == self.issue_type

    def set_filter(self, issue_type):
        self.beginFilterChange()
        self.issue_type = issue_type or ""
        self.endFilterChange(QSortFilterProxyModel.Direction.Rows)

    set_issue_type = set_filter


class AiSubtitleQaDialog(QDialog):
    def __init__(self, owner, cues, provider="", *, transcript_only=False):
        super().__init__(owner.gui)
        self.owner = owner
        self.cues = list(cues or [])
        self._updating_detail = False
        self._last_transcript_only = bool(transcript_only)
        self.setWindowTitle(t("AI content check"))
        self.setModal(False)
        available = self.screen().availableGeometry() if self.screen() else None
        width = min(1100, max(760, available.width() - 40)) if available else 1100
        height = min(680, max(460, available.height() - 64)) if available else 680
        self.resize(width, height)
        self.setMinimumSize(min(740, width), min(440, height))
        self.setStyleSheet(
            "QDialog {background:#0f1928;color:#d7e3f4;} "
            "QTableView,QPlainTextEdit {background:#0b1422;color:#d7e3f4;border:1px solid #30425b;"
            "selection-background-color:#294765;} "
            "QHeaderView::section {background:#182a40;color:#d7e3f4;padding:6px;border:none;}"
        )
        layout = QVBoxLayout(self)
        top = QHBoxLayout()
        self.check_translation_cb = QCheckBox(t("Check translation & pronouns"))
        self.check_translation_cb.setChecked(True)
        top.addWidget(self.check_translation_cb)
        self.check_transcript_cb = QCheckBox(t("Detect suspected transcript errors"))
        self.check_transcript_cb.setChecked(True)
        top.addWidget(self.check_transcript_cb)
        self.type_filter = QComboBox()
        self.type_filter.addItem(t("All"), "")
        for key, label in QA_ISSUE_TYPES:
            self.type_filter.addItem(t(label), key)
        top.addWidget(self.type_filter)
        self.select_all_btn = QPushButton(t("Select All"))
        top.addWidget(self.select_all_btn)
        self.deselect_all_btn = QPushButton(t("Deselect all"))
        top.addWidget(self.deselect_all_btn)
        top.addStretch()
        layout.addLayout(top)
        self.note = QLabel()
        self.note.setWordWrap(True)
        layout.addWidget(self.note)
        self.set_provider(provider)
        context_row = QHBoxLayout()
        self.context_status_label = QLabel()
        self.context_status_label.setWordWrap(True)
        self.context_status_label.setTextFormat(Qt.PlainText)
        self.analyze_context_cb = QCheckBox(t("Analyze context & addressing rules first"))
        context_row.addWidget(self.context_status_label, 1)
        context_row.addWidget(self.analyze_context_cb)
        layout.addLayout(context_row)
        self.set_context_status(False)
        self.status = QLabel(t("Click Run AI check to audit subtitles using saved context, characters, and addressing rules."))
        self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.PlainText)
        layout.addWidget(self.status)
        self.progress = QProgressBar()
        self.progress.hide()
        layout.addWidget(self.progress)

        split = QSplitter(Qt.Horizontal)
        self.model = AiQaTableModel(self.cues, self)
        self.proxy = AiQaFilterProxy(self)
        self.proxy.setSourceModel(self.model)
        self.table = QTableView()
        self.table.setModel(self.proxy)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(4, QHeaderView.Stretch)
        self.table.setMinimumWidth(320)
        split.addWidget(self.table)

        detail = QWidget()
        detail_layout = QVBoxLayout(detail)
        detail_layout.setContentsMargins(8, 0, 0, 0)
        self.original_view = self._add_detail_pane(detail_layout, "Original transcript", 76, read_only=True)
        self.current_view = self._add_detail_pane(detail_layout, "Current subtitle", 76, read_only=True)
        self.reason_view = self._add_detail_pane(detail_layout, "AI reason", 84, read_only=True)
        self.suggested_edit = self._add_detail_pane(
            detail_layout, "Suggested fix", 88, read_only=False, label_attr="suggested_label"
        )
        split.addWidget(detail)
        split.setSizes([560, 540])
        layout.addWidget(split, 1)

        actions = QHBoxLayout()
        self.run_btn = QPushButton(t("Run AI check"))
        self.run_btn.clicked.connect(owner.run_check)
        actions.addWidget(self.run_btn)
        self.cancel_btn = QPushButton(t("Cancel"))
        self.cancel_btn.clicked.connect(owner.cancel)
        self.cancel_btn.hide()
        actions.addWidget(self.cancel_btn)
        self.go_btn = QPushButton(t("Go to position"))
        self.go_btn.clicked.connect(self.go_selected)
        actions.addWidget(self.go_btn)
        actions.addStretch()
        self.apply_btn = QPushButton(t("Apply selected fixes"))
        self.apply_btn.clicked.connect(owner.apply)
        self.apply_btn.setEnabled(False)
        actions.addWidget(self.apply_btn)
        close_btn = QPushButton(t("Close"))
        close_btn.clicked.connect(self.close)
        actions.addWidget(close_btn)
        layout.addLayout(actions)

        self.check_translation_cb.toggled.connect(self._on_mode_checkbox_toggled)
        self.check_transcript_cb.toggled.connect(self._on_mode_checkbox_toggled)
        self.type_filter.currentIndexChanged.connect(self.filter_changed)
        self.select_all_btn.clicked.connect(lambda: self.model.select_all_applicable(True))
        self.deselect_all_btn.clicked.connect(lambda: self.model.select_all_applicable(False))
        self.table.selectionModel().currentChanged.connect(self.selection_changed)
        self.table.doubleClicked.connect(self.go_selected)
        self.model.modelReset.connect(self._model_reset)
        self.model.dataChanged.connect(self._model_data_changed)
        self.suggested_edit.textChanged.connect(self._suggested_changed)
        self.finished.connect(lambda _: owner.cancel())
        self.model.set_findings([])
        self.selection_changed()
        self.update_actions()
        if transcript_only:
            self.set_transcript_only_mode(True)

    def _add_detail_pane(self, layout, title, max_height, *, read_only, label_attr=None):
        label = QLabel(t(title))
        layout.addWidget(label)
        if label_attr:
            setattr(self, label_attr, label)
        editor = QPlainTextEdit()
        editor.setReadOnly(read_only)
        editor.setMaximumHeight(max_height)
        layout.addWidget(editor)
        return editor

    def is_transcript_only_mode(self) -> bool:
        return bool(self.check_transcript_cb.isChecked() and not self.check_translation_cb.isChecked())

    def _sync_mode_ui(self) -> None:
        transcript_only = self.is_transcript_only_mode()
        self.model.set_transcript_only(transcript_only)
        self.suggested_label.setText(
            t("Suggested original transcript") if transcript_only else t("Suggested fix")
        )
        if not self.model.findings and not self.model.busy:
            self.status.setText(
                t("Click Run AI check to audit OCR/ASR errors in the original transcript before translating.")
                if transcript_only
                else t("Click Run AI check to audit subtitles using saved context, characters, and addressing rules.")
            )
        self._last_transcript_only = transcript_only

    def set_transcript_only_mode(self, enabled: bool) -> None:
        enabled = bool(enabled)
        blocked = [(widget, widget.blockSignals(True))
                   for widget in (self.check_translation_cb, self.check_transcript_cb)]
        try:
            self.check_translation_cb.setChecked(not enabled)
            self.check_transcript_cb.setChecked(True)
        finally:
            for widget, was_blocked in blocked:
                widget.blockSignals(was_blocked)
        if enabled:
            self.analyze_context_cb.setChecked(False)
        self._sync_mode_ui()

    def _on_mode_checkbox_toggled(self, *_):
        transcript_only = self.is_transcript_only_mode()
        if transcript_only and not self._last_transcript_only:
            self.analyze_context_cb.setChecked(False)
        self._sync_mode_ui()

    def set_provider(self, provider):
        self.provider = str(provider or "")
        label = provider_label(self.provider) if self.provider else ""
        self.note.setText(f"{t('AI Provider (Configured in Settings):')} {label}" if label else "")

    def set_context_status(self, has_context):
        if has_context:
            self.context_status_label.setText(
                f"✓ {t('Saved dialogue context & addressing rules will be used.')}"
            )
            self.context_status_label.setStyleSheet("color:#3ddc97; font-size:12px;")
            self.analyze_context_cb.setChecked(False)
            self.analyze_context_cb.hide()
        else:
            self.context_status_label.setText(
                f"⚠ {t('No saved dialogue context yet — analyzing first improves pronoun & character checks.')}"
            )
            self.context_status_label.setStyleSheet("color:#fbbf24; font-size:12px;")
            self.analyze_context_cb.setChecked(True)
            self.analyze_context_cb.show()

    def selected_finding(self):
        index = self.table.currentIndex()
        if not index.isValid():
            return None
        source = self.proxy.mapToSource(index)
        if not source.isValid() or not 0 <= source.row() < len(self.model.findings):
            return None
        return self.model.findings[source.row()]

    def selection_changed(self, *_):
        finding = self.selected_finding()
        cue = self.model.cues_by_id.get(finding.get("id")) if finding else None
        self._updating_detail = True
        try:
            self.original_view.setPlainText(str((cue or {}).get("original") or ""))
            self.current_view.setPlainText(str((cue or {}).get("translated") or ""))
            self.reason_view.setPlainText(str((finding or {}).get("reason") or ""))
            self.suggested_edit.setPlainText(self.model.effective_suggestion(finding) if finding else "")
        finally:
            self._updating_detail = False
        self.go_btn.setEnabled(finding is not None)
        self.update_actions()

    def _model_reset(self):
        if self.proxy.rowCount() > 0:
            self.table.selectRow(0)
        self.selection_changed()

    def _model_data_changed(self, *_):
        self.update_actions()

    def _suggested_changed(self):
        if self._updating_detail:
            return
        finding = self.selected_finding()
        if finding is None:
            return
        self.model.set_edited_suggestion(finding.get("id"), self.suggested_edit.toPlainText())

    def filter_changed(self, *_):
        self.proxy.set_filter(self.type_filter.currentData() or "")
        if self.proxy.rowCount() > 0:
            self.table.selectRow(0)
        self.selection_changed()

    def update_actions(self):
        busy = bool(self.model.busy)
        self.apply_btn.setEnabled(bool(self.model.checked) and not busy)
        self.select_all_btn.setEnabled(not busy)
        self.deselect_all_btn.setEnabled(not busy)

    def go_selected(self, *_):
        finding = self.selected_finding()
        if finding is not None:
            self.owner.navigate_to_finding(finding)

    def set_busy(self, busy):
        self.model.set_busy(busy)
        self.run_btn.setEnabled(not busy)
        self.cancel_btn.setVisible(busy)
        self.cancel_btn.setEnabled(busy)
        self.progress.setVisible(busy)
        for widget in (self.check_translation_cb, self.check_transcript_cb, self.type_filter,
                       self.select_all_btn, self.deselect_all_btn, self.analyze_context_cb):
            widget.setEnabled(not busy)
        self.update_actions()

    def closeEvent(self, event):
        self.owner.cancel()
        super().closeEvent(event)
