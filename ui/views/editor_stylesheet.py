"""Qt stylesheet for the main video editor."""

import os


def _resolve_checkmark_svg() -> str:
    """Locate the bundled white checkmark SVG and return a QSS-friendly path."""
    path = ""
    try:
        from runtime_paths import asset_path as _asset_path
    except ImportError:
        try:
            from app.runtime_paths import asset_path as _asset_path
        except ImportError:
            _asset_path = None
    if _asset_path is not None:
        try:
            path = str(_asset_path("icons", "checkbox_check.svg") or "")
        except Exception:
            path = ""
    if not path or not os.path.exists(path):
        path = os.path.join(
            os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
            "assets",
            "icons",
            "checkbox_check.svg",
        )
    return path.replace("\\", "/")


CHECKMARK_SVG_URL = _resolve_checkmark_svg()

EDITOR_STYLESHEET = """
            QMainWindow {
                background-color: #0b0f17;
            }
            QWidget {
                color: #dde6f4;
                font-family: 'Segoe UI', Arial, sans-serif;
            }
            #centralWidget {
                background-color: #0b0f17;
            }
            #leftPanelArea {
                background-color: #0f1520;
                border-right: 1px solid #202c3f;
            }
            #leftPanelContainer {
                background-color: #0f1520;
            }
            #rightPanel {
                background-color: #0b0f17;
            }
            QGroupBox {
                border: none;
                border-radius: 0px;
                margin-top: 0px;
                font-weight: bold;
                color: #f3f7fb;
                background-color: transparent;
            }
            QGroupBox::title {
                subcontrol-origin: margin;
                left: 12px;
                padding: 0 6px;
                color: #8ad7ff;
            }
            QFrame#heroCard, QFrame#statusCard, QFrame#sideInfoCard {
                background-color: #131b29;
                border: 1px solid #243247;
                border-radius: 8px;
            }
            QFrame#audioSourcePanel {
                background-color: #101a28;
                border: 1px solid #293d56;
                border-radius: 7px;
            }
            QFrame#workflowStageBox {
                background-color: #192438;
                border: 1px solid #314866;
                border-radius: 7px;
            }
            QLabel#audioSourceTitle {
                color: #edf7ff;
                font-weight: 700;
            }
            QFrame#subtitleInspectorHandle {
                background-color: #0d1624;
                border: 1px solid #24384f;
                border-left: none;
                border-top-right-radius: 14px;
                border-bottom-right-radius: 14px;
            }
            QPushButton#subtitleInspectorHandleBtn {
                background-color: #162638;
                color: #8ad7ff;
                border: 1px solid #31506d;
                border-right: none;
                border-top-left-radius: 999px;
                border-bottom-left-radius: 999px;
                border-top-right-radius: 0px;
                border-bottom-right-radius: 0px;
                font-size: 20px;
                font-weight: 900;
                padding: 0px;
            }
            QPushButton#subtitleInspectorHandleBtn:hover {
                background-color: #1d3047;
                border-color: #4d82b5;
            }
            QPushButton#sidebarCollapseTab {
                background-color: #193149;
                color: #6ee7d6;
                border: 1px solid #32577a;
                border-radius: 5px;
                font-size: 13px;
                font-weight: 900;
                padding: 0px;
                min-width: 20px;
                max-width: 20px;
            }
            QPushButton#sidebarCollapseTab:hover {
                background-color: #214563;
                color: #ffffff;
                border-color: #4ed0b3;
            }
            QPushButton#sidebarCollapseTab:!checked {
                background-color: #1b3d4f;
                color: #6ee7d6;
                border: 1px solid #4ed0b3;
            }
            QPushButton#inspectorCollapseTab {
                background-color: #162638;
                color: #8ad7ff;
                border: 1px solid #24384f;
                border-radius: 3px;
                font-size: 10px;
                font-weight: 900;
                padding: 0px;
                min-width: 16px;
                max-width: 16px;
            }
            QPushButton#inspectorCollapseTab:hover {
                background-color: #1d3047;
                border-color: #4d82b5;
            }
            QLabel#heroTitle {
                font-size: 18px;
                font-weight: 700;
                color: #f8fbff;
            }
            QLabel#heroBody, QLabel#statusBody, QLabel#helperLabel, QLabel#previewContextLabel {
                color: #a9b8cb;
                line-height: 1.35em;
            }
            QLabel#helperLabel[filterModified="true"] {
                color: #8ad7ff;
                font-weight: 700;
            }
            QLabel#sectionTitle {
                font-size: 12px;
                font-weight: 700;
                color: #8ad7ff;
            }
            QLabel#timingChip {
                background-color: #173049;
                color: #9fe5ff;
                border: 1px solid #356081;
                border-radius: 999px;
                padding: 2px 8px;
                font-size: 11px;
                font-weight: 700;
            }
            QLabel#statusHeadline {
                font-size: 14px;
                font-weight: 700;
                color: #f8fbff;
            }
            QLabel#statusPill {
                background-color: #1d3a52;
                color: #9fe5ff;
                border: 1px solid #336180;
                border-radius: 999px;
                padding: 2px 8px;
                font-size: 11px;
                font-weight: 700;
            }
            QLabel#subtitleSummaryBadge {
                background-color: #142e47;
                color: #6ee7d6;
                border: 1px solid #2e597d;
                border-radius: 999px;
                padding: 2px 10px;
                font-size: 11px;
                font-weight: 700;
            }
            QLabel#ttsStatusBadge {
                background-color: #3b2505;
                color: #fbbf24;
                border: 1px solid #f59e0b;
                border-radius: 999px;
                padding: 2px 8px;
                font-size: 11px;
                font-weight: 700;
            }
            QLabel#statusChip {
                background-color: #152537;
                color: #dbe5f3;
                border: 1px solid #2e4764;
                border-radius: 999px;
                padding: 2px 8px;
                font-size: 11px;
                font-weight: 600;
            }
            QLabel#statusChip[state="ok"] {
                background-color: #153528;
                color: #c8f7df;
                border: 1px solid #2f7a55;
            }
            QLabel#statusChip[state="running"] {
                background-color: #3a2d12;
                color: #ffe29a;
                border: 1px solid #9b7530;
            }
            QLabel#statusChip[state="na"] {
                background-color: #1c2430;
                color: #9fb3ca;
                border: 1px solid #3a4a5f;
            }
            QLabel#statusChip[state="pending"] {
                background-color: #152537;
                color: #dbe5f3;
                border: 1px solid #2e4764;
            }
            QPushButton {
                background-color: #1a2536;
                color: #eef4fc;
                border: 1px solid #2c3e57;
                border-radius: 7px;
                padding: 5px 11px;
                font-weight: 600;
                font-size: 11px;
            }
            QPushButton:hover {
                background-color: #24354d;
                border-color: #466e99;
            }
            QPushButton:disabled {
                background-color: #121a27;
                color: #647b96;
                border-color: #1e2c40;
            }
            QPushButton#mainActionBtn, QToolButton#mainActionBtn {
                background-color: #4ed0b3;
                color: #0b1620;
                border: none;
                border-radius: 8px;
                font-size: 12px;
                font-weight: bold;
                border-bottom: 2px solid #258971;
                padding: 6px 12px;
            }
            QPushButton#mainActionBtn:hover, QToolButton#mainActionBtn:hover {
                background-color: #66ddc2;
            }
            QToolButton#mainActionBtn::menu-indicator {
                image: none;
                width: 0px;
            }
            QPushButton#secondaryActionBtn {
                background-color: #18314a;
                color: #dff4ff;
                border: 1px solid #4f88b4;
                font-size: 12px;
                font-weight: 700;
                padding: 6px 12px;
            }
            QPushButton#secondaryActionBtn:hover {
                background-color: #21405f;
                border-color: #69a9dc;
            }
            QPushButton#secondaryActionBtn::menu-indicator {
                width: 0px;
                image: none;
            }
            QMenu#headerMoreMenu, QMenu#generateMenu, QMenu#generateStepMenu {
                background-color: #0f1724;
                color: #e6eef9;
                border: 1px solid #30425b;
                padding: 6px;
            }
            QMenu#headerMoreMenu::item, QMenu#generateMenu::item, QMenu#generateStepMenu::item {
                background-color: transparent;
                color: #e6eef9;
                padding: 6px 12px;
                border-radius: 6px;
            }
            QMenu#generateStepMenu::item:enabled {
                background-color: #17324a;
                color: #e8f7ff;
                border: 1px solid #39749e;
                font-weight: 700;
            }
            QMenu#generateStepMenu::item:disabled {
                background-color: #111b29;
                color: rgba(151, 169, 190, 110);
                border: 1px solid #1d2a3a;
                font-weight: 400;
            }
            QMenu#headerMoreMenu::item:selected, QMenu#generateMenu::item:selected, QMenu#generateStepMenu::item:selected {
                background-color: #213248;
                color: #ffffff;
            }
            QMenu#generateStepMenu::item:disabled:selected {
                background-color: #111b29;
                color: rgba(151, 169, 190, 110);
            }
            QMenu#headerMoreMenu::separator, QMenu#generateMenu::separator, QMenu#generateStepMenu::separator {
                height: 1px;
                background: #2b425c;
                margin: 6px 8px;
            }
            QPushButton#workflowTabBtn {
                background-color: #192436;
                color: #b4c6dc;
                border: 1px solid #2d405a;
                border-radius: 9px;
                padding: 5px 8px;
                font-size: 10px;
                font-weight: 700;
                text-align: left;
            }
            QPushButton#workflowTabBtn:hover {
                background-color: #1b2a40;
                border-color: #3a5778;
                color: #e6effb;
            }
            QPushButton#workflowTabBtn:checked {
                background-color: #1d2f47;
                color: #f8fbff;
                border-color: #5fb9ff;
            }
            QPushButton#workflowTabBtn[tab_group="media"]:checked {
                border-color: #3b6ea5;
                border-left: 3px solid #60a5fa;
                background-color: #162840;
            }
            QPushButton#workflowTabBtn[tab_group="localize"]:checked {
                border-color: #2a7e6e;
                border-left: 3px solid #4ed0b3;
                background-color: #122d2d;
            }
            QPushButton#workflowTabBtn[tab_group="style"]:checked {
                border-color: #6550a8;
                border-left: 3px solid #a78bfa;
                background-color: #211c3a;
            }
            QPushButton#workflowTabBtn[tab_group="review"]:checked {
                border-color: #9a6e1f;
                border-left: 3px solid #fbbf24;
                background-color: #2d2312;
            }
            QPushButton#workflowTabBtn[tab_group="system"]:checked {
                border-color: #526680;
                border-left: 3px solid #94a3b8;
                background-color: #1c2635;
            }
            QStackedWidget#leftPanelStack {
                background: transparent;
            }
            QLineEdit, QTextEdit, QComboBox, QSpinBox, QDoubleSpinBox {
                background-color: #0c121c;
                border: 1px solid #28384e;
                border-radius: 6px;
                color: #eef4fc;
                padding: 5px 7px;
            }
            QScrollArea#segmentEditorScroll {
                background-color: transparent;
                border: none;
            }
            QWidget#segmentEditorContainer {
                background-color: transparent;
            }
            QFrame#segmentInspectorCard {
                background-color: #121a28;
                border: 1px solid #243247;
                border-left: 3px solid #4ed0b3;
                border-radius: 0px;
            }
            QPushButton#subtitleLockCueBtn:checked {
                background-color: #2f2412;
                color: #fcd34d;
                border: 1px solid #b47b1e;
            }
            QPushButton#subtitleLockCueBtn:checked:hover {
                background-color: #3a2c15;
                border-color: #f59e0b;
            }
            QTextEdit#segmentInspectorEditor {
                background-color: #111b2b;
                border: 1px solid #35506f;
                border-radius: 7px;
                padding: 7px 9px;
            }
            QTextEdit#segmentInspectorEditor:focus {
                border: 1px solid #5fb9ff;
                background-color: #122033;
            }
            QLineEdit:focus, QTextEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus {
                border: 1px solid #8ad7ff;
            }
            QLineEdit:disabled, QTextEdit:disabled, QComboBox:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled {
                background-color: #0d1420;
                color: #8b9bb0;
                border: 1px solid #243447;
            }
            QLineEdit::placeholder, QTextEdit {
                selection-background-color: #325173;
            }
            QProgressBar {
                border: 1px solid #2a3a50;
                border-radius: 10px;
                text-align: center;
                background-color: #111927;
                color: white;
            }
            QProgressBar::chunk {
                background-color: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #5ed5c9, stop:1 #2b9f96);
                border-radius: 10px;
            }
            QLabel {
                background: transparent;
                color: #dbe5f3;
                font-size: 12px;
            }
            QCheckBox {
                background: transparent;
                color: #dbe5f3;
                spacing: 7px;
            }
            QCheckBox::indicator {
                width: 15px;
                height: 15px;
                border-radius: 4px;
                border: 1.5px solid #537396;
                background-color: #0f1826;
            }
            QCheckBox::indicator:hover {
                border-color: #6ee7d6;
                background-color: #162436;
            }
            QCheckBox::indicator:checked {
                background-color: #1e8f7f;
                border-color: #4ed0b3;
                image: url(__CHECKMARK_SVG_URL__);
            }
            QCheckBox::indicator:disabled {
                border-color: #2b3b50;
                background-color: #0d1420;
            }
            QRadioButton {
                background: transparent;
                color: #dbe5f3;
                spacing: 7px;
            }
            QRadioButton::indicator {
                width: 15px;
                height: 15px;
                border-radius: 8px;
                border: 1.5px solid #537396;
                background-color: #0f1826;
            }
            QRadioButton::indicator:hover {
                border-color: #6ee7d6;
            }
            QRadioButton::indicator:checked {
                border: 1.5px solid #4ed0b3;
                background-color: qradialgradient(cx:0.5, cy:0.5, radius:0.44, fx:0.5, fy:0.5, stop:0 #6ee7d6, stop:0.62 #6ee7d6, stop:0.72 #0f1826, stop:1 #0f1826);
            }
            QScrollArea {
                border: none;
                background-color: #0f1520;
            }
            QScrollBar:vertical {
                border: none;
                background: #142030;
                width: 8px;
                margin: 0px;
            }
            QScrollBar::handle:vertical {
                background: #35506f;
                min-height: 20px;
                border-radius: 4px;
            }
            QScrollBar::handle:vertical:hover {
                background: #416287;
            }
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
                height: 0px;
            }
            /* Fix ComboBox Dropdown colors */
            QComboBox QAbstractItemView {
                background-color: #111927;
                color: #ffffff;
                selection-background-color: #325173;
                border: 1px solid #31445d;
                outline: none;
            }
            QMessageBox {
                background-color: #101826;
            }
            QMessageBox QLabel {
                color: #e6eef9;
                background: transparent;
            }
            QMessageBox QPushButton {
                min-width: 96px;
            }
            QTabWidget::pane {
                border: 1px solid #30425b;
                border-radius: 12px;
                background: #111927;
                top: -1px;
            }
            QTabBar::tab {
                background: #1d2c40;
                color: #a8bad2;
                padding: 9px 14px;
                border: 1px solid #30425b;
                border-bottom: none;
                border-top-left-radius: 10px;
                border-top-right-radius: 10px;
                min-width: 110px;
            }
            QTabBar::tab:selected {
                background: #111927;
                color: #8ad7ff;
            }
        """.replace("__CHECKMARK_SVG_URL__", CHECKMARK_SVG_URL)
