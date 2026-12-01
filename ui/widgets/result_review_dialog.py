"""Non-modal result review; the main preview remains available for editing."""
from PySide6.QtCore import QAbstractTableModel, QModelIndex, QSortFilterProxyModel, Qt
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QDialog, QHBoxLayout, QHeaderView,
    QLabel, QPlainTextEdit, QProgressBar, QPushButton, QSplitter, QTableView, QVBoxLayout, QWidget)
from i18n import t

CATEGORIES = {"subtitles": "Subtitles", "voice": "Voice", "layers": "Visual layers", "resources": "Resources"}


def detail_text(issue):
    params = dict(issue.get("params", {}))
    if params.get("name") in {"Source video", "Voice audio", "Layer"}:
        params["name"] = t(params["name"])
    return t(issue["detail"], **params)


def location(issue):
    target = issue.get("target", {})
    if target.get("kind") in {"primary", "secondary"}:
        name = t("Main subtitles" if target["kind"] == "primary" else "Secondary subtitles")
        if "index" in target:
            name += f" #{target['index']+1}"
    else:
        name = target.get("name") or t(CATEGORIES[issue["category"]])
    if "start" in target:
        seconds = max(0, int(target["start"]))
        name += f" · {seconds//60:02d}:{seconds%60:02d}"
    return name


class ReviewModel(QAbstractTableModel):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.issues = []

    def set_issues(self, issues):
        self.beginResetModel()
        self.issues = list(issues)
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.issues)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else 3

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if orientation == Qt.Horizontal and role == Qt.DisplayRole and 0 <= section < 3:
            return t(("Category", "Location", "Observation")[section])

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid() or not 0 <= index.row() < len(self.issues):
            return None
        issue = self.issues[index.row()]
        if role == Qt.UserRole:
            return issue["category"]
        if role == Qt.DisplayRole:
            return (t(CATEGORIES[issue["category"]]), location(issue), t(issue["title"]))[index.column()]
        if role == Qt.ToolTipRole:
            return detail_text(issue)


class ResultReviewDialog(QDialog):
    def __init__(self, controller):
        super().__init__(controller.gui)
        self.controller = controller
        self.setWindowTitle(t("Result assessment"))
        self.setModal(False)
        self.setWindowModality(Qt.NonModal)
        available = self.screen().availableGeometry() if self.screen() else None
        width = min(1100, max(640, available.width()-40)) if available else 1100
        height = min(680, max(400, available.height()-64)) if available else 680
        self.setMinimumSize(min(740, width), min(440, height))
        self.resize(width, height)
        self.setStyleSheet("QDialog { background:#0f1928; color:#d7e3f4; } QTableView,QPlainTextEdit { background:#0b1422; color:#d7e3f4; border:1px solid #30425b; selection-background-color:#294765; } QHeaderView::section { background:#182a40; color:#d7e3f4; padding:7px; border:none; }")
        layout = QVBoxLayout(self)
        self.status = QLabel()
        self.status.setTextFormat(Qt.PlainText)
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        actions = QHBoxLayout()
        self.filter = QComboBox()
        self.filter.addItem(t("All"), "")
        for key, label in CATEGORIES.items():
            self.filter.addItem(t(label), key)
        actions.addWidget(self.filter)
        actions.addStretch()
        self.run_button = QPushButton(t("Assess again"))
        self.run_button.clicked.connect(controller.start)
        actions.addWidget(self.run_button)
        self.cancel_button = QPushButton(t("Cancel"))
        self.cancel_button.clicked.connect(controller.cancel)
        actions.addWidget(self.cancel_button)
        layout.addLayout(actions)
        self.progress = QProgressBar()
        layout.addWidget(self.progress)
        split = QSplitter(Qt.Horizontal)
        self.model = ReviewModel(self)
        self.proxy = QSortFilterProxyModel(self)
        self.proxy.setSourceModel(self.model)
        self.proxy.setFilterRole(Qt.UserRole)
        self.proxy.setFilterKeyColumn(0)
        self.table = QTableView()
        self.table.setModel(self.proxy)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.Stretch)
        self.table.setWordWrap(False)
        split.addWidget(self.table)
        detail = QWidget()
        detail_layout = QVBoxLayout(detail)
        detail_layout.setContentsMargins(8, 0, 0, 0)
        self.detail = QPlainTextEdit()
        self.detail.setReadOnly(True)
        detail_layout.addWidget(self.detail)
        self.go_button = QPushButton(t("Go to position"))
        self.go_button.clicked.connect(self.go_selected)
        detail_layout.addWidget(self.go_button)
        split.addWidget(detail)
        split.setSizes([700, 350])
        layout.addWidget(split, 1)
        note = QLabel(t("These are advisory observations. You can still export your video."))
        note.setWordWrap(True)
        note.setObjectName("helperLabel")
        layout.addWidget(note)
        self.filter.currentIndexChanged.connect(self.filter_changed)
        self.table.selectionModel().currentChanged.connect(self.selection_changed)
        self.table.doubleClicked.connect(self.go_selected)

    def set_report(self, report):
        self.model.set_issues(report.get("issues", []) if report else [])
        self.table.selectRow(0)
        self.selection_changed()

    def filter_changed(self):
        self.proxy.setFilterFixedString(self.filter.currentData() or "")
        self.table.selectRow(0)
        self.selection_changed()

    def selected(self):
        source = self.proxy.mapToSource(self.table.currentIndex())
        return self.model.issues[source.row()] if source.isValid() and 0 <= source.row() < len(self.model.issues) else None

    def selection_changed(self, *_):
        issue = self.selected()
        self.detail.setPlainText("" if issue is None else
            t(issue["title"]) + "\n\n" + location(issue) + "\n\n" + detail_text(issue))
        self.go_button.setEnabled(bool(issue and issue.get("target")))

    def go_selected(self, *_):
        issue = self.selected()
        if issue:
            self.controller.navigate(issue)
