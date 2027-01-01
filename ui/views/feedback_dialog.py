import os

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout

from ui.i18n import t

ISSUES_URL = "https://github.com/notepower2k1/CapCap/issues"
COMMUNITY_URL = "https://capcap-3al.pages.dev/vi/community/"


def _checkmark_svg_url() -> str:
    try:
        from ui.views.editor_stylesheet import CHECKMARK_SVG_URL
    except Exception:
        try:
            from views.editor_stylesheet import CHECKMARK_SVG_URL
        except Exception:
            CHECKMARK_SVG_URL = ""
    if CHECKMARK_SVG_URL:
        return CHECKMARK_SVG_URL
    candidate = os.path.join(
        os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
        "assets",
        "icons",
        "checkbox_check.svg",
    )
    return candidate.replace("\\", "/")


def _feedback_stylesheet() -> str:
    return """
            QDialog {
                background-color: #0f1724;
            }
            QLabel {
                color: #d7e3f4;
                background: transparent;
            }
            QLabel#statusHeadline {
                color: #f8fbff;
                font-size: 16px;
                font-weight: 700;
            }
            QLabel#sectionTitle {
                color: #60a5fa;
                font-size: 14px;
                font-weight: 600;
            }
            QLabel#helperLabel {
                color: #9fb3ca;
                font-size: 12px;
                line-height: 1.5;
            }
            QFrame[frameClass="feedbackCard"] {
                background-color: #132033;
                border: 1px solid #243b55;
                border-radius: 10px;
            }
            QPushButton {
                background-color: #22344d;
                color: #f8fbff;
                border: 1px solid #34506f;
                border-radius: 8px;
                padding: 8px 14px;
                font-weight: 600;
            }
            QPushButton:hover {
                background-color: #2a4160;
                border-color: #4a729e;
            }
            QPushButton:pressed {
                background-color: #1b2a3d;
            }
            QPushButton#primaryActionBtn {
                background-color: #2563eb;
                border-color: #3b82f6;
            }
            QPushButton#primaryActionBtn:hover {
                background-color: #1d4ed8;
            }
            QLineEdit, QPlainTextEdit, QTextEdit, QComboBox {
                background-color: #0c121c;
                color: #eef4fc;
                border: 1px solid #3c5678;
                border-radius: 6px;
                padding: 6px 8px;
                selection-background-color: #325173;
            }
            QLineEdit:focus, QPlainTextEdit:focus, QTextEdit:focus, QComboBox:focus {
                border: 1px solid #8ad7ff;
            }
            QCheckBox, QRadioButton {
                background: transparent;
                color: #dbe5f3;
                spacing: 7px;
            }
            QCheckBox::indicator {
                width: 15px;
                height: 15px;
                border-radius: 4px;
                border: 1.5px solid #3c5678;
                background-color: #0f1826;
            }
            QCheckBox::indicator:hover {
                border-color: #6ee7d6;
                background-color: #162436;
            }
            QCheckBox::indicator:checked {
                background-color: #1e8f7f;
                border-color: #4ed0b3;
                image: url(__CHECK_SVG_URL__);
            }
            QCheckBox::indicator:disabled {
                border-color: #2b3b50;
                background-color: #0d1420;
            }
            QRadioButton::indicator {
                width: 15px;
                height: 15px;
                border-radius: 8px;
                border: 1.5px solid #3c5678;
                background-color: #0f1826;
            }
            QRadioButton::indicator:checked {
                border: 1.5px solid #4ed0b3;
                background-color: qradialgradient(cx:0.5, cy:0.5, radius:0.44, fx:0.5, fy:0.5, stop:0 #6ee7d6, stop:0.62 #6ee7d6, stop:0.72 #0f1826, stop:1 #0f1826);
            }
            """.replace("__CHECK_SVG_URL__", _checkmark_svg_url())


def _link_label(url, parent):
    label = QLabel(f'<a style="color: #60a5fa; text-decoration: underline;" href="{url}">{url}</a>', parent)
    label.setOpenExternalLinks(True)
    return label


def show_feedback_dialog(gui):
    """Open the Feedback & Bug Report dialog."""
    from PySide6.QtGui import QDesktopServices
    from PySide6.QtCore import QUrl
    from runtime_paths import workspace_root

    try:
        dialog = QDialog(gui)
    except (RuntimeError, TypeError):
        dialog = QDialog()
    if hasattr(gui, "light_window_icon") and gui.light_window_icon and not gui.light_window_icon.isNull():
        dialog.setWindowIcon(gui.light_window_icon)
    dialog.setWindowTitle(t("Feedback & Bug Report"))
    dialog.setModal(True)
    dialog.setMinimumWidth(580)
    dialog.setStyleSheet(_feedback_stylesheet())
    layout = QVBoxLayout(dialog)
    layout.setContentsMargins(20, 20, 20, 20)
    layout.setSpacing(14)

    # Header title
    title_label = QLabel(t("💬 Feedback & Support"), dialog)
    title_label.setObjectName("statusHeadline")
    layout.addWidget(title_label)

    # Card 1: Báo lỗi & Gửi log (Bug Report)
    bug_card = QFrame(dialog)
    bug_card.setProperty("frameClass", "feedbackCard")
    bug_card_layout = QVBoxLayout(bug_card)
    bug_card_layout.setContentsMargins(14, 14, 14, 14)
    bug_card_layout.setSpacing(10)

    bug_title = QLabel(t("🐛 Bug reports and feature requests"), bug_card)
    bug_title.setObjectName("sectionTitle")
    bug_card_layout.addWidget(bug_title)

    log_dir = os.path.join(workspace_root(), "temp")

    bug_text = QLabel(
        t("Report bugs or suggest features on GitHub Issues. For bugs, describe the steps to reproduce "
          "and attach a screenshot or log if helpful. Remove private information before posting."),
        bug_card,
    )
    bug_text.setTextFormat(Qt.RichText)
    bug_text.setObjectName("helperLabel")
    bug_text.setWordWrap(True)
    bug_card_layout.addWidget(bug_text)

    bug_card_layout.addWidget(_link_label(ISSUES_URL, bug_card))

    bug_btn_row = QHBoxLayout()
    bug_btn_row.setSpacing(10)
    export_log_btn = QPushButton(t("💾 Export Log File"), bug_card)
    open_log_btn = QPushButton(t("📂 Open Log Folder (temp)"), bug_card)
    open_issues_btn = QPushButton(t("🚀 Open GitHub Issues"), bug_card)
    open_issues_btn.setObjectName("primaryActionBtn")

    def _open_log_folder():
        target_dir = log_dir
        if hasattr(gui, "workspace_root") and os.path.exists(os.path.join(gui.workspace_root, "temp", "capcap_runtime.log")):
            target_dir = os.path.join(gui.workspace_root, "temp")
        os.makedirs(target_dir, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(target_dir))

    export_log_btn.clicked.connect(gui.export_runtime_logs)
    open_log_btn.clicked.connect(_open_log_folder)
    open_issues_btn.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(ISSUES_URL)))
    bug_btn_row.addWidget(export_log_btn)
    bug_btn_row.addWidget(open_log_btn)
    bug_btn_row.addWidget(open_issues_btn)
    bug_btn_row.addStretch()
    bug_card_layout.addLayout(bug_btn_row)

    layout.addWidget(bug_card)

    from ui.views.support_report_dialog import SupportReportButton
    priority_button = SupportReportButton(dialog, log_source=gui)
    layout.addWidget(priority_button)

    community_card = QFrame(dialog)
    community_card.setProperty("frameClass", "feedbackCard")
    community_layout = QVBoxLayout(community_card)
    community_layout.setContentsMargins(14, 14, 14, 14)
    community_layout.setSpacing(10)
    community_title = QLabel(t("🌐 CapCap Community"), community_card)
    community_title.setObjectName("sectionTitle")
    community_layout.addWidget(community_title)
    community_layout.addWidget(_link_label(COMMUNITY_URL, community_card))
    community_btn = QPushButton(t("Open community page"), community_card)
    community_btn.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(COMMUNITY_URL)))
    community_layout.addWidget(community_btn, 0, Qt.AlignLeft)
    layout.addWidget(community_card)

    # Bottom close button
    bottom_row = QHBoxLayout()
    bottom_row.addStretch()
    close_btn = QPushButton(t("Close"), dialog)
    close_btn.clicked.connect(dialog.accept)
    bottom_row.addWidget(close_btn)
    layout.addLayout(bottom_row)

    dialog.exec()
