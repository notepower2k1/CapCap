"""Non-modal result review; the main preview remains available for editing."""
from PySide6.QtCore import QAbstractTableModel, QModelIndex, QSortFilterProxyModel, Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QDialog, QHBoxLayout, QHeaderView,
    QLabel, QPlainTextEdit, QProgressBar, QPushButton, QSplitter, QTableView, QVBoxLayout, QWidget)
from i18n import t
from ui.controllers.subtitle_shortening_controller import can_shorten
from ui.help import bind_help, create_help_button

CATEGORIES = {"subtitles": "Subtitles", "voice": "Voice", "layers": "Visual layers", "resources": "Resources"}
LEVELS = {"attention": "Needs review", "suggestion": "Suggestion"}


def detail_text(issue):
    params = dict(issue.get("params", {}))
    if params.get("name") in {"Source video", "Voice audio", "Layer"}:
        params["name"] = t(params["name"])
    return t(issue["detail"], **params)


def item_details(item):
    return "\n\n".join(f"{t(LEVELS[issue['severity']])} · {t(issue['title'])}\n{detail_text(issue)}"
                         for issue in item["findings"])


def location(issue):
    target = issue.get("target", {})
    def _mmss(val):
        sec = max(0, int(round(float(val or 0))))
        return f"{sec // 60:02d}:{sec % 60:02d}"
    if target.get("kind") == "missed_speech":
        return f"{t('Missed speech')} · {_mmss(target.get('start', 0))}–{_mmss(target.get('end', 0))}"
    if target.get("kind") in {"primary", "secondary"}:
        name = t("Main subtitles" if target["kind"] == "primary" else "Secondary subtitles")
        if "index" in target:
            name += f" #{target['index']+1}"
    elif target.get("kind") == "transcript":
        name = t("Transcript")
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
        return 0 if parent.isValid() else 4

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if orientation == Qt.Horizontal and role == Qt.DisplayRole and 0 <= section < 4:
            return t(("Priority", "Location", "Category", "Observation")[section])

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid() or not 0 <= index.row() < len(self.issues):
            return None
        issue = self.issues[index.row()]
        if role == Qt.UserRole:
            return issue["categories"]
        if role == Qt.UserRole + 1:
            return issue["severity"]
        if role == Qt.DisplayRole:
            return (t(LEVELS[issue["severity"]]), location(issue),
                    " / ".join(t(CATEGORIES[key]) for key in issue["categories"]),
                    " · ".join(dict.fromkeys(t(finding["title"]) for finding in issue["findings"])))[index.column()]
        if role == Qt.ForegroundRole and index.column() == 0:
            return QColor("#fbbf24" if issue["severity"] == "attention" else "#92b4d7")
        if role == Qt.ToolTipRole:
            return item_details(issue)


class ReviewFilter(QSortFilterProxyModel):
    category = ""
    severity = ""

    def filterAcceptsRow(self, row, parent):
        index = self.sourceModel().index(row, 0, parent)
        return ((not self.category or self.category in index.data(Qt.UserRole)) and
                (not self.severity or self.severity == index.data(Qt.UserRole + 1)))

    def set_filters(self, category, severity):
        self.beginFilterChange()
        self.category, self.severity = category, severity
        self.endFilterChange(QSortFilterProxyModel.Direction.Rows)


class ResultReviewDialog(QDialog):
    def __init__(self, controller):
        super().__init__(controller.gui)
        self.controller = controller
        bind_help(self, "result_review.dialog")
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
        self.level_filter = QComboBox()
        self.level_filter.addItem(t("Needs review first"), "")
        self.level_filter.addItem(t("Needs review"), "attention")
        self.level_filter.addItem(t("Suggestions"), "suggestion")
        actions.addWidget(self.level_filter)
        actions.addStretch()
        self.run_button = QPushButton(t("Assess again"))
        self.run_button.clicked.connect(controller.start)
        actions.addWidget(self.run_button)
        self.cancel_button = QPushButton(t("Cancel"))
        self.cancel_button.clicked.connect(controller.cancel)
        actions.addWidget(self.cancel_button)
        actions.addWidget(create_help_button(self, "result_review.dialog"))
        layout.addLayout(actions)
        self.progress = QProgressBar()
        layout.addWidget(self.progress)
        split = QSplitter(Qt.Horizontal)
        self.model = ReviewModel(self)
        self.proxy = ReviewFilter(self)
        self.proxy.setSourceModel(self.model)
        self.table = QTableView()
        self.table.setModel(self.proxy)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.table.setToolTip(t("Hold Ctrl or Shift to select multiple subtitle rows."))
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(3, QHeaderView.Stretch)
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
        self.shorten_button = QPushButton(t("Shorten with AI"))
        bind_help(self.shorten_button, "subtitle_shortening.dialog")
        self.shorten_button.clicked.connect(lambda: controller.shortening.open(self.selected_items()))
        detail_layout.addWidget(self.shorten_button)
        self.ai_qa_button = QPushButton(t("AI content check"))
        if hasattr(controller, "ai_qa") and controller.ai_qa is not None:
            self.ai_qa_button.clicked.connect(controller.ai_qa.open)
        detail_layout.addWidget(self.ai_qa_button)
        split.addWidget(detail)
        split.setSizes([700, 350])
        layout.addWidget(split, 1)
        note = QLabel(t("These are advisory observations. You can still export your video."))
        note.setWordWrap(True)
        note.setObjectName("helperLabel")
        layout.addWidget(note)
        self.filter.currentIndexChanged.connect(self.filter_changed)
        self.level_filter.currentIndexChanged.connect(self.filter_changed)
        self.table.selectionModel().currentChanged.connect(self.selection_changed)
        self.table.selectionModel().selectionChanged.connect(self.selection_changed)
        self.table.doubleClicked.connect(self.go_selected)

    def set_report(self, report):
        self.model.set_issues(report.get("items", []) if report else [])
        self.table.selectRow(0)
        self.selection_changed()

    def filter_changed(self):
        self.proxy.set_filters(self.filter.currentData() or "", self.level_filter.currentData() or "")
        self.table.selectRow(0)
        self.selection_changed()

    def selected(self):
        source = self.proxy.mapToSource(self.table.currentIndex())
        return self.model.issues[source.row()] if source.isValid() and 0 <= source.row() < len(self.model.issues) else None

    def selected_items(self):
        return [self.model.issues[self.proxy.mapToSource(index).row()]
                for index in self.table.selectionModel().selectedRows()]

    def selection_changed(self, *_):
        issue = self.selected()
        self.detail.setPlainText("" if issue is None else
            location(issue) + "\n\n" + item_details(issue))
        self.go_button.setEnabled(bool(issue and issue.get("target")))
        count = sum(can_shorten(item) for item in self.selected_items())
        self.shorten_button.setText(t("Shorten with AI ({count})", count=count))
        self.shorten_button.setEnabled(count > 0)

    def go_selected(self, *_):
        issue = self.selected()
        if issue:
            self.controller.navigate(issue)
