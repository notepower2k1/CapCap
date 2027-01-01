"""Interactive bilingual CapCap Guide dialog with Quick Start diagram, search, and details."""

from __future__ import annotations

from PySide6.QtCore import QPoint, QRect, QSize, Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLayout,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSplitter,
    QStackedWidget,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

try:
    from ui.i18n import current_language, t
except ImportError:
    from i18n import current_language, t

from .catalog import (
    CATEGORY_ORDER,
    HELP_SCENARIOS,
    QUICK_START_STEPS,
    SCENARIO_CATEGORY_ORDER,
    category_label,
    get_entry,
    get_scenario,
    localized_copy,
    localized_scenario,
    scenario_category_label,
    search_entries,
    search_scenarios,
)
from .spotlight import _tr, is_valid_qt

VIDEO_TUTORIALS_URL = "https://www.tiktok.com/@nguyenthach617"


class _FlowLayout(QLayout):
    """Simple wrapping layout for related-control and locate chip buttons."""

    def __init__(self, parent: QWidget | None = None, margin: int = 0, spacing: int = 6):
        super().__init__(parent)
        self.setContentsMargins(margin, margin, margin, margin)
        self._spacing = spacing
        self._items = []

    def addItem(self, item) -> None:
        self._items.append(item)

    def count(self) -> int:
        return len(self._items)

    def itemAt(self, index: int):
        if 0 <= index < len(self._items):
            return self._items[index]
        return None

    def takeAt(self, index: int):
        if 0 <= index < len(self._items):
            return self._items.pop(index)
        return None

    def expandingDirections(self):
        return Qt.Orientations(0)

    def hasHeightForWidth(self) -> bool:
        return True

    def heightForWidth(self, width: int) -> int:
        return self._do_layout(QRect(0, 0, width, 0), test_only=True)

    def setGeometry(self, rect: QRect) -> None:
        super().setGeometry(rect)
        self._do_layout(rect, test_only=False)

    def sizeHint(self) -> QSize:
        return self.minimumSize()

    def minimumSize(self) -> QSize:
        size = QSize()
        for item in self._items:
            size = size.expandedTo(item.minimumSize())
        m = self.contentsMargins()
        return size + QSize(m.left() + m.right(), m.top() + m.bottom())

    def _do_layout(self, rect: QRect, *, test_only: bool) -> int:
        m = self.contentsMargins()
        effective = rect.adjusted(m.left(), m.top(), -m.right(), -m.bottom())
        x = effective.x()
        y = effective.y()
        line_height = 0

        for item in self._items:
            sz = item.sizeHint()
            next_x = x + sz.width() + self._spacing
            if next_x - self._spacing > effective.right() and line_height > 0:
                x = effective.x()
                y = y + line_height + self._spacing
                next_x = x + sz.width() + self._spacing
                line_height = 0
            if not test_only:
                item.setGeometry(QRect(QPoint(x, y), sz))
            x = next_x
            line_height = max(line_height, sz.height())

        return y + line_height - rect.y() + m.bottom()


class _FlowContainer(QWidget):
    """Widget wrapper around _FlowLayout that propagates height-for-width in scroll areas."""

    def __init__(self, parent: QWidget | None = None, *, margin: int = 0, spacing: int = 6):
        super().__init__(parent)
        self._flow = _FlowLayout(self, margin=margin, spacing=spacing)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)

    def flow_layout(self) -> _FlowLayout:
        return self._flow

    def hasHeightForWidth(self) -> bool:
        return True

    def heightForWidth(self, width: int) -> int:
        return self._flow.heightForWidth(width)

    def sizeHint(self) -> QSize:
        w = max(240, self.width())
        return QSize(w, self._flow.heightForWidth(w))

    def minimumSizeHint(self) -> QSize:
        w = max(240, self.width())
        return QSize(0, self._flow.heightForWidth(w))

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self.updateGeometry()


def _clear_layout(layout: QLayout) -> None:
    while layout.count():
        item = layout.takeAt(0)
        if item is None:
            continue
        w = item.widget()
        if w is not None:
            w.setParent(None)
            w.deleteLater()
        elif item.layout() is not None:
            _clear_layout(item.layout())


class HelpGuideDialog(QDialog):
    """Bilingual interactive help dialog with Quick Start and feature catalog."""

    def __init__(self, controller, parent: QWidget | None = None, *, modal_mode: bool = False):
        super().__init__(parent)
        self._controller = controller
        self._modal_mode = bool(modal_mode)
        self._current_mode: str = "quickstart"
        self._current_step_index: int = 0
        self._current_entry_id: str | None = None
        self._current_scenario_id: str | None = None
        self._locate_btn_targets: list[tuple[QPushButton, str]] = []

        self.setObjectName("helpGuideDialog")
        self.setWindowFlag(Qt.WindowMaximizeButtonHint, True)

        available = self.screen().availableGeometry() if self.screen() else None
        if available is not None:
            width = min(1240, max(960, available.width() - 48))
            height = min(820, max(640, available.height() - 64))
        else:
            width, height = 1240, 820

        self._default_width = width
        self.setMinimumSize(min(960, width), min(640, height))
        self.resize(width, height)

        self._apply_stylesheet()
        self._build_ui()
        self.retranslate()
        self.show_quickstart(0)

    def _apply_stylesheet(self) -> None:
        self.setStyleSheet(
            """
            QDialog#helpGuideDialog {
                background-color: #0d1624;
                color: #dbe5f3;
            }
            QFrame#helpHeaderBar {
                background-color: #101826;
                border-bottom: 1px solid #24384f;
            }
            QLabel#headerTitleLabel {
                color: #ffffff;
                font-size: 16px;
                font-weight: 800;
            }
            QLineEdit#helpSearchInput {
                background-color: #142234;
                color: #eef6ff;
                border: 1px solid #24384f;
                border-radius: 8px;
                padding: 6px 10px;
                font-size: 12px;
            }
            QLineEdit#helpSearchInput:focus {
                border-color: #4ecdc4;
            }
            QPushButton#headerInspectBtn {
                background-color: #16324a;
                color: #8ad7ff;
                border: 1px solid #4ecdc4;
                border-radius: 8px;
                min-height: 32px;
                padding: 6px 14px;
                font-weight: 700;
                font-size: 12px;
            }
            QPushButton#headerInspectBtn:hover {
                background-color: #1e4260;
                color: #ffffff;
            }
            QPushButton#headerTutorialsBtn {
                background-color: #142234;
                color: #dbe5f3;
                border: 1px solid #24384f;
                border-radius: 8px;
                min-height: 32px;
                padding: 6px 14px;
                font-weight: 600;
                font-size: 12px;
            }
            QPushButton#headerTutorialsBtn:hover {
                border-color: #8ad7ff;
                color: #ffffff;
            }
            QWidget#helpLeftPane {
                background-color: #101826;
            }
            QPushButton#quickstartNavBtn {
                background-color: #142234;
                color: #ffd87a;
                border: 1px solid #2c435f;
                border-radius: 8px;
                min-height: 36px;
                padding: 8px 12px;
                text-align: left;
                font-weight: 700;
                font-size: 12px;
            }
            QPushButton#quickstartNavBtn:checked {
                background-color: #1b3650;
                border-color: #4ecdc4;
                color: #ffffff;
            }
            QPushButton#quickstartNavBtn:hover {
                border-color: #4ecdc4;
            }
            QTreeWidget#helpNavTree {
                background-color: #101826;
                color: #dbe5f3;
                border: 1px solid #24384f;
                border-radius: 8px;
                padding: 4px;
                outline: none;
                font-size: 12px;
            }
            QTreeWidget#helpNavTree::item {
                padding: 5px 6px;
                border-radius: 5px;
            }
            QTreeWidget#helpNavTree::item:hover {
                background-color: #142234;
            }
            QTreeWidget#helpNavTree::item:selected {
                background-color: #1c3a57;
                color: #8ad7ff;
            }
            QScrollArea {
                background-color: transparent;
                border: none;
            }
            QWidget#scrollBody {
                background-color: transparent;
            }
            QFrame#helpCard {
                background-color: #101826;
                border: 1px solid #24384f;
                border-radius: 10px;
            }
            QFrame#helpNotesCard {
                background-color: rgba(255, 193, 7, 0.08);
                border: 1px solid rgba(255, 193, 7, 0.45);
                border-radius: 10px;
            }
            QLabel#cardHeading {
                color: #8ad7ff;
                font-size: 12px;
                font-weight: 700;
            }
            QLabel#notesHeading {
                color: #ffd275;
                font-size: 12px;
                font-weight: 700;
            }
            QLabel#cardBody {
                color: #dbe5f3;
                font-size: 12px;
            }
            QLabel#notesBody {
                color: #ffe3a8;
                font-size: 12px;
            }
            QLabel#locationBadge {
                background-color: #142234;
                color: #8ad7ff;
                border: 1px solid #24384f;
                border-radius: 7px;
                padding: 4px 10px;
                min-height: 20px;
                font-size: 11px;
                font-weight: 600;
            }
            QLabel#detailTitle {
                color: #ffffff;
                font-size: 18px;
                font-weight: 800;
                padding: 2px 0px;
            }
            QPushButton#stepDiagramBtn {
                background-color: #142234;
                color: #b7cadf;
                border: 1px solid #24384f;
                border-radius: 8px;
                min-height: 46px;
                padding: 7px 12px;
                font-size: 11px;
                font-weight: 700;
            }
            QPushButton#stepDiagramBtn:checked {
                background-color: #183b4e;
                border-color: #4ecdc4;
                color: #ffffff;
            }
            QPushButton#stepDiagramBtn:hover {
                border-color: #8ad7ff;
            }
            QPushButton#locateBtn {
                background-color: #163b47;
                color: #7bf0e6;
                border: 1px solid #4ecdc4;
                border-radius: 8px;
                min-height: 32px;
                padding: 6px 14px;
                font-weight: 700;
                font-size: 12px;
            }
            QPushButton#locateBtn:hover:enabled {
                background-color: #1e5262;
                color: #ffffff;
            }
            QPushButton#locateBtn:disabled {
                background-color: #142234;
                color: #607690;
                border-color: #24384f;
            }
            QPushButton#chipBtn {
                background-color: #142234;
                color: #8ad7ff;
                border: 1px solid #2c4663;
                border-radius: 12px;
                min-height: 28px;
                padding: 5px 12px;
                font-size: 11px;
                font-weight: 600;
            }
            QPushButton#chipBtn:hover {
                background-color: #1c324a;
                border-color: #4ecdc4;
                color: #ffffff;
            }
            QPushButton#stepNavBtn {
                background-color: #142234;
                color: #dbe5f3;
                border: 1px solid #24384f;
                border-radius: 8px;
                min-height: 32px;
                padding: 6px 16px;
                font-weight: 600;
                font-size: 12px;
            }
            QPushButton#stepNavBtn:hover:enabled {
                border-color: #4ecdc4;
                color: #ffffff;
            }
            QPushButton#stepNavBtn:disabled {
                color: #556a82;
                border-color: #1c2c40;
            }
            """
        )

    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        # Top Header Bar
        header = QFrame()
        header.setObjectName("helpHeaderBar")
        header_layout = QHBoxLayout(header)
        header_layout.setContentsMargins(16, 10, 16, 10)
        header_layout.setSpacing(10)

        self.header_title_label = QLabel("")
        self.header_title_label.setObjectName("headerTitleLabel")
        header_layout.addWidget(self.header_title_label)

        self.search_input = QLineEdit()
        self.search_input.setObjectName("helpSearchInput")
        self.search_input.setClearButtonEnabled(True)
        self.search_input.textChanged.connect(self._on_search_changed)
        header_layout.addWidget(self.search_input, 1)

        self.inspect_btn = QPushButton("")
        self.inspect_btn.setObjectName("headerInspectBtn")
        self.inspect_btn.setSizePolicy(QSizePolicy(QSizePolicy.Minimum, QSizePolicy.Fixed))
        self.inspect_btn.clicked.connect(self._on_inspect_clicked)
        header_layout.addWidget(self.inspect_btn)

        self.video_tutorials_btn = QPushButton("")
        self.video_tutorials_btn.setObjectName("headerTutorialsBtn")
        self.video_tutorials_btn.setSizePolicy(QSizePolicy(QSizePolicy.Minimum, QSizePolicy.Fixed))
        self.video_tutorials_btn.clicked.connect(
            lambda: QDesktopServices.openUrl(QUrl(VIDEO_TUTORIALS_URL))
        )
        header_layout.addWidget(self.video_tutorials_btn)

        outer.addWidget(header)

        # Body Splitter
        self.splitter = QSplitter(Qt.Horizontal)
        self.splitter.setHandleWidth(1)

        # Left Pane
        left_pane = QWidget()
        left_pane.setObjectName("helpLeftPane")
        left_pane.setMinimumWidth(310)
        left_pane.setMaximumWidth(480)
        self.left_pane = left_pane
        left_layout = QVBoxLayout(left_pane)
        left_layout.setContentsMargins(12, 12, 10, 12)
        left_layout.setSpacing(10)

        self.quickstart_btn = QPushButton("")
        self.quickstart_btn.setObjectName("quickstartNavBtn")
        self.quickstart_btn.setCheckable(True)
        self.quickstart_btn.clicked.connect(lambda: self.show_quickstart(self._current_step_index))
        left_layout.addWidget(self.quickstart_btn)

        self.nav_tree = QTreeWidget()
        self.nav_tree.setObjectName("helpNavTree")
        self.nav_tree.setHeaderHidden(True)
        self.nav_tree.setIndentation(14)
        self.nav_tree.setWordWrap(True)
        self.nav_tree.setTextElideMode(Qt.ElideNone)
        self.nav_tree.setUniformRowHeights(False)
        self.nav_tree.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.nav_tree.header().setStretchLastSection(True)
        self.nav_tree.itemClicked.connect(self._on_tree_item_clicked)
        left_layout.addWidget(self.nav_tree, 1)

        self.splitter.addWidget(left_pane)

        # Right Pane Stack
        self.right_stack = QStackedWidget()
        self._build_quickstart_page()
        self._build_scenario_page()
        self._build_detail_page()
        self.right_stack.addWidget(self.quickstart_page)
        self.right_stack.addWidget(self.scenario_page)
        self.right_stack.addWidget(self.detail_page)

        self.splitter.addWidget(self.right_stack)
        self.splitter.setSizes([360, max(620, self._default_width - 360)])

        outer.addWidget(self.splitter, 1)

    def _build_quickstart_page(self) -> None:
        self.quickstart_page = QWidget()
        layout = QVBoxLayout(self.quickstart_page)
        layout.setContentsMargins(18, 14, 18, 14)
        layout.setSpacing(12)

        # Interactive 5-step diagram bar
        self._step_diagram_container = _FlowContainer(spacing=8)
        diagram_flow = self._step_diagram_container.flow_layout()
        self._step_diagram_buttons: list[QPushButton] = []
        self._step_arrow_labels: list[QLabel] = []
        for idx, _step in enumerate(QUICK_START_STEPS):
            btn = QPushButton("")
            btn.setObjectName("stepDiagramBtn")
            btn.setCheckable(True)
            btn.setSizePolicy(QSizePolicy.Minimum, QSizePolicy.Fixed)
            btn.clicked.connect(lambda _checked=False, i=idx: self.show_quickstart(i))
            self._step_diagram_buttons.append(btn)
            if idx < len(QUICK_START_STEPS) - 1:
                pair = QWidget()
                pair.setSizePolicy(QSizePolicy.Minimum, QSizePolicy.Fixed)
                pair_layout = QHBoxLayout(pair)
                pair_layout.setContentsMargins(0, 0, 0, 0)
                pair_layout.setSpacing(6)
                pair_layout.addWidget(btn)
                arrow = QLabel("→")
                arrow.setAlignment(Qt.AlignCenter)
                arrow.setStyleSheet("color: #4ecdc4; font-weight: 800; font-size: 13px;")
                self._step_arrow_labels.append(arrow)
                pair_layout.addWidget(arrow)
                diagram_flow.addWidget(pair)
            else:
                diagram_flow.addWidget(btn)
        layout.addWidget(self._step_diagram_container)

        # Scroll area for step details
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        body = QWidget()
        body.setObjectName("scrollBody")
        body_layout = QVBoxLayout(body)
        body_layout.setContentsMargins(0, 4, 4, 4)
        body_layout.setSpacing(12)

        self.qs_step_title = QLabel("")
        self.qs_step_title.setObjectName("detailTitle")
        self.qs_step_title.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Minimum)
        self.qs_step_title.setWordWrap(True)
        body_layout.addWidget(self.qs_step_title)

        summary_card = QFrame()
        summary_card.setObjectName("helpCard")
        sum_lay = QVBoxLayout(summary_card)
        sum_lay.setContentsMargins(14, 12, 14, 12)
        self.qs_summary_label = QLabel("")
        self.qs_summary_label.setObjectName("cardBody")
        self.qs_summary_label.setWordWrap(True)
        sum_lay.addWidget(self.qs_summary_label)
        body_layout.addWidget(summary_card)

        bullets_card = QFrame()
        bullets_card.setObjectName("helpCard")
        bullets_outer = QVBoxLayout(bullets_card)
        bullets_outer.setContentsMargins(14, 12, 14, 12)
        bullets_outer.setSpacing(8)
        self.qs_bullets_heading = QLabel("")
        self.qs_bullets_heading.setObjectName("cardHeading")
        bullets_outer.addWidget(self.qs_bullets_heading)
        self.qs_bullets_layout = QVBoxLayout()
        self.qs_bullets_layout.setSpacing(6)
        bullets_outer.addLayout(self.qs_bullets_layout)
        body_layout.addWidget(bullets_card)

        # Locate on screen row
        self.qs_locate_card = QFrame()
        self.qs_locate_card.setObjectName("helpCard")
        loc_outer = QVBoxLayout(self.qs_locate_card)
        loc_outer.setContentsMargins(14, 12, 14, 12)
        loc_outer.setSpacing(8)
        self.qs_locate_heading = QLabel("")
        self.qs_locate_heading.setObjectName("cardHeading")
        loc_outer.addWidget(self.qs_locate_heading)
        self.qs_locate_container = _FlowContainer(spacing=8)
        self.qs_locate_flow = self.qs_locate_container.flow_layout()
        loc_outer.addWidget(self.qs_locate_container)
        body_layout.addWidget(self.qs_locate_card)

        # Related features row
        self.qs_related_card = QFrame()
        self.qs_related_card.setObjectName("helpCard")
        rel_outer = QVBoxLayout(self.qs_related_card)
        rel_outer.setContentsMargins(14, 12, 14, 12)
        rel_outer.setSpacing(8)
        self.qs_related_heading = QLabel("")
        self.qs_related_heading.setObjectName("cardHeading")
        rel_outer.addWidget(self.qs_related_heading)
        self.qs_related_container = _FlowContainer(spacing=6)
        self.qs_related_flow = self.qs_related_container.flow_layout()
        rel_outer.addWidget(self.qs_related_container)
        body_layout.addWidget(self.qs_related_card)

        body_layout.addStretch(1)
        scroll.setWidget(body)
        layout.addWidget(scroll, 1)

        # Bottom prev/next bar
        nav_bar = QHBoxLayout()
        self.qs_prev_btn = QPushButton("")
        self.qs_prev_btn.setObjectName("stepNavBtn")
        self.qs_prev_btn.setSizePolicy(QSizePolicy(QSizePolicy.Minimum, QSizePolicy.Fixed))
        self.qs_prev_btn.clicked.connect(
            lambda: self.show_quickstart(max(0, self._current_step_index - 1))
        )
        nav_bar.addWidget(self.qs_prev_btn)
        nav_bar.addStretch(1)
        self.qs_next_btn = QPushButton("")
        self.qs_next_btn.setObjectName("stepNavBtn")
        self.qs_next_btn.setSizePolicy(QSizePolicy(QSizePolicy.Minimum, QSizePolicy.Fixed))
        self.qs_next_btn.clicked.connect(
            lambda: self.show_quickstart(
                min(len(QUICK_START_STEPS) - 1, self._current_step_index + 1)
            )
        )
        nav_bar.addWidget(self.qs_next_btn)
        layout.addLayout(nav_bar)

    def _build_scenario_page(self) -> None:
        self.scenario_page = QWidget()
        layout = QVBoxLayout(self.scenario_page)
        layout.setContentsMargins(18, 14, 18, 14)
        layout.setSpacing(10)

        # Header area: category badge + scenario title
        title_col = QVBoxLayout()
        title_col.setSpacing(6)
        self.scenario_category_badge = QLabel("")
        self.scenario_category_badge.setObjectName("locationBadge")
        self.scenario_category_badge.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Minimum)
        self.scenario_category_badge.setWordWrap(False)
        badge_row = QHBoxLayout()
        badge_row.setContentsMargins(0, 0, 0, 0)
        badge_row.addWidget(self.scenario_category_badge)
        badge_row.addStretch(1)
        title_col.addLayout(badge_row)

        self.scenario_title = QLabel("")
        self.scenario_title.setObjectName("detailTitle")
        self.scenario_title.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Minimum)
        self.scenario_title.setWordWrap(True)
        title_col.addWidget(self.scenario_title)
        layout.addLayout(title_col)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        body = QWidget()
        body.setObjectName("scrollBody")
        body_layout = QVBoxLayout(body)
        body_layout.setContentsMargins(0, 4, 4, 4)
        body_layout.setSpacing(10)

        # 1. Situation / Symptom Card
        self.scenario_symptom_card = QFrame()
        self.scenario_symptom_card.setObjectName("helpCard")
        sym_lay = QVBoxLayout(self.scenario_symptom_card)
        sym_lay.setContentsMargins(14, 11, 14, 11)
        sym_lay.setSpacing(5)
        self.scenario_symptom_heading = QLabel("")
        self.scenario_symptom_heading.setObjectName("cardHeading")
        self.scenario_symptom_body = QLabel("")
        self.scenario_symptom_body.setObjectName("cardBody")
        self.scenario_symptom_body.setWordWrap(True)
        sym_lay.addWidget(self.scenario_symptom_heading)
        sym_lay.addWidget(self.scenario_symptom_body)
        body_layout.addWidget(self.scenario_symptom_card)

        # 2. How to handle / Solutions Card
        self.scenario_solutions_card = QFrame()
        self.scenario_solutions_card.setObjectName("helpCard")
        sol_lay = QVBoxLayout(self.scenario_solutions_card)
        sol_lay.setContentsMargins(14, 11, 14, 11)
        sol_lay.setSpacing(6)
        self.scenario_solutions_heading = QLabel("")
        self.scenario_solutions_heading.setObjectName("cardHeading")
        sol_lay.addWidget(self.scenario_solutions_heading)
        self.scenario_solutions_layout = QVBoxLayout()
        self.scenario_solutions_layout.setSpacing(5)
        sol_lay.addLayout(self.scenario_solutions_layout)
        body_layout.addWidget(self.scenario_solutions_card)

        # 3. Notes Card
        self.scenario_notes_card = QFrame()
        self.scenario_notes_card.setObjectName("helpNotesCard")
        notes_lay = QVBoxLayout(self.scenario_notes_card)
        notes_lay.setContentsMargins(14, 11, 14, 11)
        notes_lay.setSpacing(6)
        self.scenario_notes_heading = QLabel("")
        self.scenario_notes_heading.setObjectName("notesHeading")
        notes_lay.addWidget(self.scenario_notes_heading)
        self.scenario_notes_layout = QVBoxLayout()
        self.scenario_notes_layout.setSpacing(5)
        notes_lay.addLayout(self.scenario_notes_layout)
        body_layout.addWidget(self.scenario_notes_card)

        # 4. Locate on screen Card
        self.scenario_locate_card = QFrame()
        self.scenario_locate_card.setObjectName("helpCard")
        loc_lay = QVBoxLayout(self.scenario_locate_card)
        loc_lay.setContentsMargins(14, 11, 14, 11)
        loc_lay.setSpacing(8)
        self.scenario_locate_heading = QLabel("")
        self.scenario_locate_heading.setObjectName("cardHeading")
        loc_lay.addWidget(self.scenario_locate_heading)
        self.scenario_locate_container = _FlowContainer(spacing=8)
        self.scenario_locate_flow = self.scenario_locate_container.flow_layout()
        loc_lay.addWidget(self.scenario_locate_container)
        body_layout.addWidget(self.scenario_locate_card)

        # 5. Related situations Card
        self.scenario_related_card = QFrame()
        self.scenario_related_card.setObjectName("helpCard")
        rel_lay = QVBoxLayout(self.scenario_related_card)
        rel_lay.setContentsMargins(14, 11, 14, 11)
        rel_lay.setSpacing(8)
        self.scenario_related_heading = QLabel("")
        self.scenario_related_heading.setObjectName("cardHeading")
        rel_lay.addWidget(self.scenario_related_heading)
        self.scenario_related_container = _FlowContainer(spacing=6)
        self.scenario_related_flow = self.scenario_related_container.flow_layout()
        rel_lay.addWidget(self.scenario_related_container)
        body_layout.addWidget(self.scenario_related_card)

        body_layout.addStretch(1)
        scroll.setWidget(body)
        layout.addWidget(scroll, 1)

    def _build_detail_page(self) -> None:
        self.detail_page = QWidget()
        layout = QVBoxLayout(self.detail_page)
        layout.setContentsMargins(18, 14, 18, 14)
        layout.setSpacing(10)

        # Header area: location pill above title + Locate button
        header_col = QVBoxLayout()
        header_col.setSpacing(6)

        self.location_badge = QLabel("")
        self.location_badge.setObjectName("locationBadge")
        self.location_badge.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Minimum)
        self.location_badge.setWordWrap(False)
        loc_badge_row = QHBoxLayout()
        loc_badge_row.setContentsMargins(0, 0, 0, 0)
        loc_badge_row.addWidget(self.location_badge)
        loc_badge_row.addStretch(1)
        header_col.addLayout(loc_badge_row)

        top_row = QHBoxLayout()
        top_row.setSpacing(10)

        self.detail_title = QLabel("")
        self.detail_title.setObjectName("detailTitle")
        self.detail_title.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Minimum)
        self.detail_title.setWordWrap(True)
        top_row.addWidget(self.detail_title, 1)

        self.locate_btn = QPushButton("")
        self.locate_btn.setObjectName("locateBtn")
        self.locate_btn.setSizePolicy(QSizePolicy(QSizePolicy.Minimum, QSizePolicy.Fixed))
        self.locate_btn.clicked.connect(self._on_detail_locate_clicked)
        top_row.addWidget(self.locate_btn, 0, Qt.AlignTop)

        header_col.addLayout(top_row)
        layout.addLayout(header_col)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        body = QWidget()
        body.setObjectName("scrollBody")
        body_layout = QVBoxLayout(body)
        body_layout.setContentsMargins(0, 4, 4, 4)
        body_layout.setSpacing(10)

        # Role Card
        self.role_card = QFrame()
        self.role_card.setObjectName("helpCard")
        role_lay = QVBoxLayout(self.role_card)
        role_lay.setContentsMargins(14, 11, 14, 11)
        role_lay.setSpacing(5)
        self.role_heading = QLabel("")
        self.role_heading.setObjectName("cardHeading")
        self.role_body = QLabel("")
        self.role_body.setObjectName("cardBody")
        self.role_body.setWordWrap(True)
        role_lay.addWidget(self.role_heading)
        role_lay.addWidget(self.role_body)
        body_layout.addWidget(self.role_card)

        # When to use Card
        self.when_card = QFrame()
        self.when_card.setObjectName("helpCard")
        when_lay = QVBoxLayout(self.when_card)
        when_lay.setContentsMargins(14, 11, 14, 11)
        when_lay.setSpacing(5)
        self.when_heading = QLabel("")
        self.when_heading.setObjectName("cardHeading")
        self.when_body = QLabel("")
        self.when_body.setObjectName("cardBody")
        self.when_body.setWordWrap(True)
        when_lay.addWidget(self.when_heading)
        when_lay.addWidget(self.when_body)
        body_layout.addWidget(self.when_card)

        # Basic steps Card
        self.steps_card = QFrame()
        self.steps_card.setObjectName("helpCard")
        steps_lay = QVBoxLayout(self.steps_card)
        steps_lay.setContentsMargins(14, 11, 14, 11)
        steps_lay.setSpacing(6)
        self.steps_heading = QLabel("")
        self.steps_heading.setObjectName("cardHeading")
        steps_lay.addWidget(self.steps_heading)
        self.steps_list_layout = QVBoxLayout()
        self.steps_list_layout.setSpacing(5)
        steps_lay.addLayout(self.steps_list_layout)
        body_layout.addWidget(self.steps_card)

        # Important notes Card
        self.notes_card = QFrame()
        self.notes_card.setObjectName("helpNotesCard")
        notes_lay = QVBoxLayout(self.notes_card)
        notes_lay.setContentsMargins(14, 11, 14, 11)
        notes_lay.setSpacing(6)
        self.notes_heading = QLabel("")
        self.notes_heading.setObjectName("notesHeading")
        notes_lay.addWidget(self.notes_heading)
        self.notes_list_layout = QVBoxLayout()
        self.notes_list_layout.setSpacing(5)
        notes_lay.addLayout(self.notes_list_layout)
        body_layout.addWidget(self.notes_card)

        # Related controls Card
        self.related_card = QFrame()
        self.related_card.setObjectName("helpCard")
        rel_lay = QVBoxLayout(self.related_card)
        rel_lay.setContentsMargins(14, 11, 14, 11)
        rel_lay.setSpacing(8)
        self.related_heading = QLabel("")
        self.related_heading.setObjectName("cardHeading")
        rel_lay.addWidget(self.related_heading)
        self.related_container = _FlowContainer(spacing=6)
        self.related_flow = self.related_container.flow_layout()
        rel_lay.addWidget(self.related_container)
        body_layout.addWidget(self.related_card)

        body_layout.addStretch(1)
        scroll.setWidget(body)
        layout.addWidget(scroll, 1)

    def _populate_nav_tree(self, query: str = "") -> None:
        lang = current_language()
        self.nav_tree.clear()

        scenarios = search_scenarios(query, lang)
        by_cat: dict[str, list] = {cat: [] for cat in SCENARIO_CATEGORY_ORDER}
        for sc in scenarios:
            by_cat.setdefault(sc.category, []).append(sc)

        selected_item: QTreeWidgetItem | None = None
        for cat in SCENARIO_CATEGORY_ORDER:
            cat_scenarios = by_cat.get(cat, [])
            if not cat_scenarios:
                continue
            cat_item = QTreeWidgetItem([scenario_category_label(cat, lang)])
            cat_item.setToolTip(0, cat_item.text(0))
            cat_item.setFlags(cat_item.flags() & ~Qt.ItemIsSelectable)
            font = cat_item.font(0)
            font.setBold(True)
            cat_item.setFont(0, font)
            for sc in cat_scenarios:
                sc_copy = localized_scenario(sc, lang)
                child = QTreeWidgetItem([sc_copy.title])
                child.setToolTip(0, sc_copy.title)
                child.setData(0, Qt.UserRole, ("scenario", sc.id))
                cat_item.addChild(child)
                if self._current_mode == "scenario" and sc.id == self._current_scenario_id:
                    selected_item = child
            self.nav_tree.addTopLevelItem(cat_item)
            cat_item.setExpanded(True)

        if str(query or "").strip():
            entries = search_entries(query, lang)
            if entries:
                entries_item = QTreeWidgetItem(
                    [_tr("Controls & Popups", "Nút & Hộp thoại", lang=lang)]
                )
                entries_item.setToolTip(0, entries_item.text(0))
                entries_item.setFlags(entries_item.flags() & ~Qt.ItemIsSelectable)
                font = entries_item.font(0)
                font.setBold(True)
                entries_item.setFont(0, font)
                for entry in entries:
                    copy = localized_copy(entry, lang)
                    child = QTreeWidgetItem([copy.title])
                    child.setToolTip(0, copy.title)
                    child.setData(0, Qt.UserRole, ("entry", entry.id))
                    entries_item.addChild(child)
                    if self._current_mode == "detail" and entry.id == self._current_entry_id:
                        selected_item = child
                self.nav_tree.addTopLevelItem(entries_item)
                entries_item.setExpanded(True)

        if selected_item is not None:
            self.nav_tree.setCurrentItem(selected_item)

    def _on_search_changed(self, text: str) -> None:
        self._populate_nav_tree(text)

    def _on_tree_item_clicked(self, item: QTreeWidgetItem, _column: int) -> None:
        payload = item.data(0, Qt.UserRole)
        if isinstance(payload, tuple) and len(payload) == 2:
            kind, item_id = payload
            if kind == "scenario":
                self.show_scenario(item_id)
            else:
                self.show_entry(item_id)
        else:
            item.setExpanded(not item.isExpanded())

    def _on_inspect_clicked(self) -> None:
        if not self._modal_mode and self.isVisible():
            self.lower()
        self._controller.start_inspect_mode(origin_widget=self)

    def _on_detail_locate_clicked(self) -> None:
        if self._current_entry_id:
            self._controller.locate(self._current_entry_id)

    def _make_locate_button(self, help_id: str, lang: str) -> QPushButton:
        entry = get_entry(help_id)
        entry_title = localized_copy(entry, lang).title if entry else help_id
        locate_word = _tr("Locate on screen", "Chỉ vị trí", lang=lang)
        btn = QPushButton(f"{locate_word}: {entry_title}")
        btn.setObjectName("locateBtn")
        btn.setSizePolicy(QSizePolicy(QSizePolicy.Minimum, QSizePolicy.Fixed))
        btn.clicked.connect(lambda _checked=False, hid=help_id: self._controller.locate(hid))
        self._update_locate_button_state(btn, help_id, lang)
        return btn

    def _update_locate_button_state(
        self,
        btn: QPushButton,
        help_id: str,
        lang: str,
        *,
        short_label: bool = False,
    ) -> None:
        if not is_valid_qt(btn):
            return
        can = self._controller.can_locate(help_id)
        btn.setEnabled(can)
        if can:
            btn.setToolTip(
                _tr(
                    "Highlight this control on the active window",
                    "Tô sáng nút hoặc vùng điều khiển này trên màn hình đang mở",
                    lang=lang,
                )
            )
        else:
            btn.setToolTip(
                _tr(
                    "Open the matching window or dialog first to locate this control on screen",
                    "Hãy mở cửa sổ hoặc hộp thoại tương ứng trước để chỉ vị trí trên màn hình",
                    lang=lang,
                )
            )
        if short_label:
            btn.setText(_tr("Locate on screen", "Chỉ vị trí", lang=lang))

    def show_quickstart(self, step_index: int = 0) -> None:
        if not QUICK_START_STEPS:
            return
        idx = max(0, min(int(step_index), len(QUICK_START_STEPS) - 1))
        self._current_mode = "quickstart"
        self._current_step_index = idx
        self.right_stack.setCurrentWidget(self.quickstart_page)

        self.quickstart_btn.setChecked(True)
        self.nav_tree.clearSelection()

        lang = current_language()
        is_vi = str(lang).lower().startswith("vi")
        step = QUICK_START_STEPS[idx]

        step_word = "Bước" if is_vi else "Step"
        for i, btn in enumerate(self._step_diagram_buttons):
            s = QUICK_START_STEPS[i]
            stitle = s.vi_title if is_vi else s.en_title
            btn.setText(f"{step_word} {s.index}\n{stitle}")
            btn.setToolTip(f"{step_word} {s.index}: {stitle}")
            btn.setChecked(i == idx)
            btn.updateGeometry()
            if btn.parentWidget() is not self._step_diagram_container:
                btn.parentWidget().updateGeometry()
        self._step_diagram_container.updateGeometry()

        step_title = step.vi_title if is_vi else step.en_title
        summary = step.vi_summary if is_vi else step.en_summary
        bullets = step.vi_bullets if is_vi else step.en_bullets

        self.qs_step_title.setText(f"{step.index}. {step_title}")
        self.qs_step_title.updateGeometry()
        self.qs_summary_label.setText(summary)

        _clear_layout(self.qs_bullets_layout)
        for line in bullets:
            lbl = QLabel(f"• {line}")
            lbl.setObjectName("cardBody")
            lbl.setWordWrap(True)
            self.qs_bullets_layout.addWidget(lbl)

        _clear_layout(self.qs_locate_flow)
        self._locate_btn_targets = [
            (btn, hid) for btn, hid in self._locate_btn_targets if is_valid_qt(btn)
        ]
        if step.locate_ids:
            for lid in step.locate_ids:
                btn = self._make_locate_button(lid, lang)
                self._locate_btn_targets.append((btn, lid))
                self.qs_locate_flow.addWidget(btn)
            self.qs_locate_card.show()
        else:
            self.qs_locate_card.hide()
        self.qs_locate_container.updateGeometry()

        _clear_layout(self.qs_related_flow)
        if step.related_ids:
            for rel_id in step.related_ids:
                rel_entry = get_entry(rel_id)
                if rel_entry is None:
                    continue
                chip = QPushButton(localized_copy(rel_entry, lang).title)
                chip.setObjectName("chipBtn")
                chip.setSizePolicy(QSizePolicy(QSizePolicy.Minimum, QSizePolicy.Fixed))
                chip.clicked.connect(lambda _c=False, rid=rel_id: self.show_entry(rid))
                self.qs_related_flow.addWidget(chip)
            self.qs_related_card.show()
        else:
            self.qs_related_card.hide()
        self.qs_related_container.updateGeometry()

        self.qs_prev_btn.setEnabled(idx > 0)
        self.qs_next_btn.setEnabled(idx < len(QUICK_START_STEPS) - 1)

    def show_scenario(self, scenario_id: str) -> None:
        scenario = get_scenario(scenario_id)
        if scenario is None:
            self.show_quickstart(0)
            return

        self._current_mode = "scenario"
        self._current_scenario_id = scenario.id
        self.right_stack.setCurrentWidget(self.scenario_page)
        self.quickstart_btn.setChecked(False)

        lang = current_language()
        copy = localized_scenario(scenario, lang)

        self.scenario_category_badge.setText(scenario_category_label(scenario.category, lang))
        self.scenario_title.setText(copy.title)
        self.scenario_category_badge.updateGeometry()
        self.scenario_title.updateGeometry()
        self.scenario_symptom_body.setText(copy.symptom)

        _clear_layout(self.scenario_solutions_layout)
        if copy.solutions:
            for i, sol_text in enumerate(copy.solutions, start=1):
                lbl = QLabel(f"{i}. {sol_text}")
                lbl.setObjectName("cardBody")
                lbl.setWordWrap(True)
                self.scenario_solutions_layout.addWidget(lbl)
            self.scenario_solutions_card.show()
        else:
            self.scenario_solutions_card.hide()

        _clear_layout(self.scenario_notes_layout)
        if copy.notes:
            for note_text in copy.notes:
                lbl = QLabel(f"• {note_text}")
                lbl.setObjectName("notesBody")
                lbl.setWordWrap(True)
                self.scenario_notes_layout.addWidget(lbl)
            self.scenario_notes_card.show()
        else:
            self.scenario_notes_card.hide()

        _clear_layout(self.scenario_locate_flow)
        self._locate_btn_targets = [
            (btn, hid)
            for btn, hid in self._locate_btn_targets
            if is_valid_qt(btn) and btn.parentWidget() is not None
        ]
        if scenario.locate_ids:
            for lid in scenario.locate_ids:
                btn = self._make_locate_button(lid, lang)
                self._locate_btn_targets.append((btn, lid))
                self.scenario_locate_flow.addWidget(btn)
            self.scenario_locate_card.show()
        else:
            self.scenario_locate_card.hide()
        self.scenario_locate_container.updateGeometry()

        _clear_layout(self.scenario_related_flow)
        has_related = False
        for rel_id in scenario.related_scenario_ids:
            rel_sc = get_scenario(rel_id)
            if rel_sc is None:
                continue
            has_related = True
            chip = QPushButton(localized_scenario(rel_sc, lang).title)
            chip.setObjectName("chipBtn")
            chip.setSizePolicy(QSizePolicy(QSizePolicy.Minimum, QSizePolicy.Fixed))
            chip.clicked.connect(lambda _c=False, rid=rel_id: self.show_scenario(rid))
            self.scenario_related_flow.addWidget(chip)
        self.scenario_related_card.setVisible(has_related)
        self.scenario_related_container.updateGeometry()

        self._sync_tree_selection(("scenario", scenario.id))

    def show_entry(self, help_id: str) -> None:
        entry = get_entry(help_id)
        if entry is None:
            self.show_quickstart(0)
            return

        self._current_mode = "detail"
        self._current_entry_id = entry.id
        self.right_stack.setCurrentWidget(self.detail_page)
        self.quickstart_btn.setChecked(False)

        lang = current_language()
        copy = localized_copy(entry, lang)

        self.location_badge.setText(copy.location)
        self.detail_title.setText(copy.title)
        self.location_badge.updateGeometry()
        self.detail_title.updateGeometry()
        self._update_locate_button_state(self.locate_btn, entry.id, lang, short_label=True)

        self.role_body.setText(copy.role)
        self.when_body.setText(copy.when_to_use)

        _clear_layout(self.steps_list_layout)
        if copy.steps:
            for i, step_text in enumerate(copy.steps, start=1):
                lbl = QLabel(f"{i}. {step_text}")
                lbl.setObjectName("cardBody")
                lbl.setWordWrap(True)
                self.steps_list_layout.addWidget(lbl)
            self.steps_card.show()
        else:
            self.steps_card.hide()

        _clear_layout(self.notes_list_layout)
        if copy.notes:
            for note_text in copy.notes:
                lbl = QLabel(f"• {note_text}")
                lbl.setObjectName("notesBody")
                lbl.setWordWrap(True)
                self.notes_list_layout.addWidget(lbl)
            self.notes_card.show()
        else:
            self.notes_card.hide()

        _clear_layout(self.related_flow)
        has_related = False
        for rel_id in entry.related_ids:
            rel_entry = get_entry(rel_id)
            if rel_entry is None:
                continue
            has_related = True
            chip = QPushButton(localized_copy(rel_entry, lang).title)
            chip.setObjectName("chipBtn")
            chip.setSizePolicy(QSizePolicy(QSizePolicy.Minimum, QSizePolicy.Fixed))
            chip.clicked.connect(lambda _c=False, rid=rel_id: self.show_entry(rid))
            self.related_flow.addWidget(chip)
        self.related_card.setVisible(has_related)
        self.related_container.updateGeometry()

        self._sync_tree_selection(("entry", entry.id))

    def _sync_tree_selection(self, target_payload) -> None:
        for i in range(self.nav_tree.topLevelItemCount()):
            cat_item = self.nav_tree.topLevelItem(i)
            for j in range(cat_item.childCount()):
                child = cat_item.child(j)
                if child.data(0, Qt.UserRole) == target_payload:
                    cat_item.setExpanded(True)
                    self.nav_tree.setCurrentItem(child)
                    return
        self.nav_tree.clearSelection()

    def refresh_locate_buttons(self) -> None:
        lang = current_language()
        if self._current_mode == "detail" and self._current_entry_id:
            self._update_locate_button_state(
                self.locate_btn, self._current_entry_id, lang, short_label=True
            )
        alive: list[tuple[QPushButton, str]] = []
        for btn, hid in self._locate_btn_targets:
            if is_valid_qt(btn):
                self._update_locate_button_state(btn, hid, lang)
                alive.append((btn, hid))
        self._locate_btn_targets = alive

    def retranslate(self) -> None:
        lang = current_language()
        self.setWindowTitle(_tr("CapCap Guide", "Hướng dẫn CapCap", lang=lang))
        self.header_title_label.setText(_tr("CapCap Guide", "Hướng dẫn CapCap", lang=lang))
        self.search_input.setPlaceholderText(
            _tr(
                "Search features, buttons, popups...",
                "Tìm tính năng, nút bấm, hộp thoại...",
                lang=lang,
            )
        )
        self.inspect_btn.setText(_tr("Inspect UI (Shift+F1)", "Soi giao diện (Shift+F1)", lang=lang))
        self.video_tutorials_btn.setText(
            _tr("Video Tutorials", "Video hướng dẫn", lang=lang) + " ↗"
        )
        self.quickstart_btn.setText(
            "★ " + _tr("Quick Start (5 Steps)", "Bắt đầu nhanh (5 bước)", lang=lang)
        )

        # QuickStart static labels
        self.qs_bullets_heading.setText(_tr("What to do", "Các việc cần làm", lang=lang))
        self.qs_locate_heading.setText(
            _tr("Locate controls on screen", "Chỉ vị trí trên màn hình", lang=lang)
        )
        self.qs_related_heading.setText(
            _tr("Related features", "Tính năng liên quan", lang=lang)
        )
        self.qs_prev_btn.setText("← " + _tr("Previous", "Trước", lang=lang))
        self.qs_next_btn.setText(_tr("Next", "Tiếp theo", lang=lang) + " →")

        # Scenario static labels
        self.scenario_symptom_heading.setText(_tr("Situation", "Tình huống", lang=lang))
        self.scenario_solutions_heading.setText(_tr("How to handle", "Cách xử lý", lang=lang))
        self.scenario_notes_heading.setText(_tr("Notes", "Lưu ý", lang=lang))
        self.scenario_locate_heading.setText(
            _tr("Locate on screen", "Chỉ vị trí trên màn hình", lang=lang)
        )
        self.scenario_related_heading.setText(
            _tr("Related situations", "Tình huống liên quan", lang=lang)
        )

        # Detail static labels
        self.role_heading.setText(_tr("Role", "Vai trò", lang=lang))
        self.when_heading.setText(_tr("When to use", "Khi nào nên dùng", lang=lang))
        self.steps_heading.setText(_tr("Basic steps", "Các bước cơ bản", lang=lang))
        self.notes_heading.setText(_tr("Important notes", "Lưu ý quan trọng", lang=lang))
        self.related_heading.setText(_tr("Related controls", "Điều khiển liên quan", lang=lang))

        self._populate_nav_tree(self.search_input.text())
        if self._current_mode == "scenario" and self._current_scenario_id:
            self.show_scenario(self._current_scenario_id)
        elif self._current_mode == "detail" and self._current_entry_id:
            self.show_entry(self._current_entry_id)
        else:
            self.show_quickstart(self._current_step_index)
