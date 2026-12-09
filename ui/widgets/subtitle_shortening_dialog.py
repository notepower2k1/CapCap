"""Explicit generation and before/after approval of subtitle shortening."""
from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt
from PySide6.QtWidgets import (QAbstractItemView, QDialog, QHBoxLayout, QHeaderView,
    QLabel, QPlainTextEdit, QProgressBar, QPushButton, QSplitter, QTableView, QVBoxLayout, QWidget)
from i18n import t
from ui.help import bind_help, create_help_button
from ui.widgets.translation_progress_dialog import provider_label


class ProposalModel(QAbstractTableModel):
    def __init__(self, cues, parent=None):
        super().__init__(parent)
        self.cues = cues
        self.proposals = {}
        self.checked = set()
        self.busy = False

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.cues)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else 3

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if orientation == Qt.Horizontal and role == Qt.DisplayRole:
            return t(("Apply", "Location", "Proposal")[section])

    def changed(self, cue):
        return cue["id"] in self.proposals and self.proposals[cue["id"]] != cue["text"]

    def flags(self, index):
        flags = Qt.ItemIsEnabled | Qt.ItemIsSelectable
        if index.isValid() and index.column() == 0 and not self.busy and self.changed(self.cues[index.row()]):
            flags |= Qt.ItemIsUserCheckable
        return flags

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        cue = self.cues[index.row()]
        if role == Qt.CheckStateRole and index.column() == 0:
            return Qt.Checked if cue["id"] in self.checked else Qt.Unchecked
        if role == Qt.DisplayRole:
            name = t("Main subtitles" if cue["role"] == "primary" else "Secondary subtitles")
            seconds = int(cue["start"])
            state = "Not generated yet" if cue["id"] not in self.proposals else "Shortened" if self.changed(cue) else "Unchanged"
            return ("", f"{name} #{cue['index']+1} · {seconds//60:02d}:{seconds%60:02d}", t(state))[index.column()]

    def setData(self, index, value, role=Qt.EditRole):
        if role != Qt.CheckStateRole or not self.flags(index) & Qt.ItemIsUserCheckable:
            return False
        key = self.cues[index.row()]["id"]
        if value in (Qt.Checked, Qt.Checked.value):
            self.checked.add(key)
        else:
            self.checked.discard(key)
        self.dataChanged.emit(index, index, [Qt.CheckStateRole])
        return True

    def set_proposals(self, proposals):
        self.beginResetModel()
        self.proposals = dict(proposals)
        self.checked = {cue["id"] for cue in self.cues if self.changed(cue)}
        self.endResetModel()


class SubtitleShorteningDialog(QDialog):
    def __init__(self, owner, cues, provider):
        super().__init__(owner.gui)
        self.owner = owner
        bind_help(self, "subtitle_shortening.dialog")
        self.setWindowTitle(t("Shorten subtitles with AI"))
        self.setModal(False)
        available = self.screen().availableGeometry()
        self.resize(min(1100, available.width()-40), min(680, available.height()-64))
        self.setMinimumSize(min(740, self.width()), min(440, self.height()))
        self.setStyleSheet("QDialog {background:#0f1928;color:#d7e3f4;} QTableView,QPlainTextEdit {background:#0b1422;color:#d7e3f4;border:1px solid #30425b;selection-background-color:#294765;} QHeaderView::section {background:#182a40;color:#d7e3f4;padding:6px;border:none;}")
        layout = QVBoxLayout(self)
        self.note = QLabel()
        self.note.setWordWrap(True)
        layout.addWidget(self.note)
        self.set_provider(provider)
        self.status = QLabel(t("Click Generate proposals to send the selected cues to AI."))
        self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.PlainText)
        layout.addWidget(self.status)
        self.progress = QProgressBar()
        self.progress.hide()
        layout.addWidget(self.progress)
        split = QSplitter(Qt.Horizontal)
        self.model = ProposalModel(cues, self)
        self.table = QTableView()
        self.table.setModel(self.model)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.table.setMinimumWidth(300)
        split.addWidget(self.table)
        comparison = QWidget()
        box = QVBoxLayout(comparison)
        box.setContentsMargins(8, 0, 0, 0)
        self.stats = QLabel()
        self.stats.setWordWrap(True)
        box.addWidget(self.stats)
        panes = QSplitter(Qt.Horizontal)
        self.before, self.after = QPlainTextEdit(), QPlainTextEdit()
        for title, editor in (("Current subtitle", self.before), ("AI proposal", self.after)):
            panel = QWidget()
            column = QVBoxLayout(panel)
            column.setContentsMargins(0, 0, 0, 0)
            column.addWidget(QLabel(t(title)))
            editor.setReadOnly(True)
            column.addWidget(editor)
            panes.addWidget(panel)
        box.addWidget(panes, 1)
        split.addWidget(comparison)
        split.setSizes([330, 710])
        layout.addWidget(split, 1)
        hint = QLabel(t("Applying changes to the main subtitles marks their voice audio for regeneration. Undo/Redo is available on the timeline."))
        hint.setWordWrap(True)
        layout.addWidget(hint)
        actions = QHBoxLayout()
        self.generate = QPushButton(t("Generate proposals"))
        self.generate.clicked.connect(owner.generate)
        actions.addWidget(self.generate)
        self.cancel = QPushButton(t("Cancel"))
        self.cancel.clicked.connect(owner.cancel)
        self.cancel.hide()
        actions.addWidget(self.cancel)
        actions.addStretch()
        self.apply = QPushButton(t("Apply selected proposals"))
        self.apply.clicked.connect(owner.apply)
        self.apply.setEnabled(False)
        actions.addWidget(self.apply)
        close = QPushButton(t("Close"))
        close.clicked.connect(self.close)
        actions.addWidget(close)
        actions.addWidget(create_help_button(self, "subtitle_shortening.dialog"))
        layout.addLayout(actions)
        self.table.selectionModel().currentChanged.connect(self.selection_changed)
        self.model.dataChanged.connect(self.selection_changed)
        self.table.selectRow(0)
        self.selection_changed()
        self.finished.connect(lambda _: owner.cancel())

    def selection_changed(self, *_):
        index = self.table.currentIndex().row()
        if 0 <= index < len(self.model.cues):
            cue = self.model.cues[index]
            proposed = self.model.proposals.get(cue["id"], "")
            self.before.setPlainText(cue["text"])
            self.after.setPlainText(proposed)
            self.stats.setText(t("Duration {seconds:.2f}s · Characters: {before} → {after}",
                seconds=cue["end"]-cue["start"], before=len("".join(cue["text"].split())),
                after=len("".join(proposed.split())) if proposed else "—"))
        self.apply.setEnabled(bool(self.model.checked) and not self.model.busy)

    def set_provider(self, provider):
        self.note.setText(t("Send {count} selected cues to {provider}. Review each proposal before applying; timing stays unchanged.",
                           count=len(self.owner.cues), provider=provider_label(provider) or provider))

    def set_busy(self, busy):
        self.model.busy = busy
        self.generate.setEnabled(not busy)
        self.cancel.setVisible(busy)
        self.cancel.setEnabled(busy)
        self.progress.setVisible(busy)
        self.selection_changed()

    def closeEvent(self, event):
        self.owner.cancel()
        super().closeEvent(event)
