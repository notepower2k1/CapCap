from __future__ import annotations

import os

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
)

try:
    from i18n import get_language, language_items, qt_label, set_language, t
except ImportError:
    from ui.i18n import get_language, language_items, qt_label, set_language, t

from .state import (
    mark_experienced_user,
    should_show_welcome_onboarding,
    start_beginner_onboarding,
)


class WelcomeOnboardingDialog(QDialog):
    """First-run welcome dialog offering beginner Quick Start or standard workspace."""

    choice_selected = Signal(str)
    language_changed = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.selected_choice = ""
        self.setModal(True)
        self.setMinimumWidth(680)
        self.setStyleSheet(
            """
            QDialog {
                background-color: #0a101e;
                color: #cfe6ff;
            }
            QFrame#welcomeOptionCard {
                background-color: #0f1928;
                border: 1px solid #1e3045;
                border-radius: 12px;
            }
            QFrame#welcomeOptionCard:hover {
                border: 1px solid #4ecdc4;
            }
            QComboBox#welcomeLanguageCombo {
                background-color: #14243a;
                color: #cfe6ff;
                border: 1px solid #34506f;
                border-radius: 6px;
                padding: 5px 10px;
                min-width: 125px;
            }
            QComboBox#welcomeLanguageCombo QAbstractItemView {
                background-color: #14243a;
                color: #cfe6ff;
                selection-background-color: #284969;
            }
            """
        )
        try:
            from utils.display_utils import apply_windows_dark_title_bar

            apply_windows_dark_title_bar(self)
        except Exception:
            pass

        self._build_ui()
        self.retranslate()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(28, 24, 28, 24)
        root.setSpacing(16)

        header = QHBoxLayout()
        header.setSpacing(12)

        self.title_label = QLabel()
        self.title_label.setStyleSheet("font-size: 24px; font-weight: 800; color: #ffffff;")
        header.addWidget(self.title_label)
        header.addStretch(1)

        self.language_label = QLabel()
        self.language_label.setStyleSheet("color: #8ad7ff; font-size: 12px; font-weight: 700;")
        header.addWidget(self.language_label)

        self.language_combo = QComboBox()
        self.language_combo.setObjectName("welcomeLanguageCombo")
        for label, code in language_items():
            self.language_combo.addItem(label, code)
        current_idx = max(0, self.language_combo.findData(get_language()))
        self.language_combo.setCurrentIndex(current_idx)
        self.language_combo.currentIndexChanged.connect(self._on_language_changed)
        header.addWidget(self.language_combo)
        root.addLayout(header)

        self.subtitle_label = QLabel()
        self.subtitle_label.setWordWrap(True)
        self.subtitle_label.setStyleSheet("font-size: 13px; color: #9fb8d4;")
        root.addWidget(self.subtitle_label)

        cards_row = QHBoxLayout()
        cards_row.setSpacing(16)

        # Beginner card
        self.beginner_card = QFrame()
        self.beginner_card.setObjectName("welcomeOptionCard")
        beginner_layout = QVBoxLayout(self.beginner_card)
        beginner_layout.setContentsMargins(20, 20, 20, 20)
        beginner_layout.setSpacing(10)

        self.beginner_badge_label = QLabel()
        self.beginner_badge_label.setStyleSheet(
            "color: #6ee7d6; font-size: 11px; font-weight: 700; text-transform: uppercase;"
        )
        beginner_layout.addWidget(self.beginner_badge_label)

        self.beginner_title_label = QLabel()
        self.beginner_title_label.setWordWrap(True)
        self.beginner_title_label.setStyleSheet("color: #ffffff; font-size: 17px; font-weight: 700;")
        beginner_layout.addWidget(self.beginner_title_label)

        self.beginner_desc_label = QLabel()
        self.beginner_desc_label.setWordWrap(True)
        self.beginner_desc_label.setStyleSheet("color: #cfe6ff; font-size: 12px; line-height: 1.4;")
        beginner_layout.addWidget(self.beginner_desc_label, 1)

        self.beginner_btn = QPushButton()
        self.beginner_btn.setCursor(Qt.PointingHandCursor)
        self.beginner_btn.setMinimumHeight(40)
        self.beginner_btn.setStyleSheet(
            """
            QPushButton {
                background-color: #4ecdc4;
                color: #0a101e;
                font-weight: 700;
                font-size: 13px;
                border-radius: 8px;
                border: none;
                padding: 8px 14px;
            }
            QPushButton:hover {
                background-color: #6ee7d6;
            }
            """
        )
        self.beginner_btn.clicked.connect(self._on_beginner_clicked)
        beginner_layout.addWidget(self.beginner_btn)
        cards_row.addWidget(self.beginner_card, 1)

        # Experienced card
        self.experienced_card = QFrame()
        self.experienced_card.setObjectName("welcomeOptionCard")
        exp_layout = QVBoxLayout(self.experienced_card)
        exp_layout.setContentsMargins(20, 20, 20, 20)
        exp_layout.setSpacing(10)

        self.experienced_badge_label = QLabel()
        self.experienced_badge_label.setStyleSheet(
            "color: #8ad7ff; font-size: 11px; font-weight: 700; text-transform: uppercase;"
        )
        exp_layout.addWidget(self.experienced_badge_label)

        self.experienced_title_label = QLabel()
        self.experienced_title_label.setWordWrap(True)
        self.experienced_title_label.setStyleSheet("color: #ffffff; font-size: 17px; font-weight: 700;")
        exp_layout.addWidget(self.experienced_title_label)

        self.experienced_desc_label = QLabel()
        self.experienced_desc_label.setWordWrap(True)
        self.experienced_desc_label.setStyleSheet("color: #cfe6ff; font-size: 12px; line-height: 1.4;")
        exp_layout.addWidget(self.experienced_desc_label, 1)

        self.experienced_btn = QPushButton()
        self.experienced_btn.setCursor(Qt.PointingHandCursor)
        self.experienced_btn.setMinimumHeight(40)
        self.experienced_btn.setStyleSheet(
            """
            QPushButton {
                background-color: #22344d;
                color: #8ad7ff;
                font-weight: 600;
                font-size: 13px;
                border-radius: 8px;
                border: 1px solid #34506f;
                padding: 8px 14px;
            }
            QPushButton:hover {
                background-color: #29405d;
            }
            """
        )
        self.experienced_btn.clicked.connect(self._on_experienced_clicked)
        exp_layout.addWidget(self.experienced_btn)
        cards_row.addWidget(self.experienced_card, 1)

        root.addLayout(cards_row)

    def _on_language_changed(self, index: int) -> None:
        code = self.language_combo.itemData(index)
        if not code:
            return
        set_language(code)
        self.retranslate()
        self.language_changed.emit(str(code))

    def _on_beginner_clicked(self) -> None:
        self.selected_choice = "beginner"
        self.choice_selected.emit("beginner")
        self.accept()

    def _on_experienced_clicked(self) -> None:
        self.selected_choice = "experienced"
        self.choice_selected.emit("experienced")
        self.accept()

    def retranslate(self) -> None:
        self.setWindowTitle(t("Welcome to CapCap"))
        self.title_label.setText(t("Welcome to CapCap"))
        self.language_label.setText(t("Language"))
        self.subtitle_label.setText(
            t("Choose how you want to get started. You can always open the Quick Start Guide later.")
        )

        self.beginner_badge_label.setText(t("Guided Setup"))
        self.beginner_title_label.setText(t("I'm new to CapCap"))
        self.beginner_desc_label.setText(
            t(
                "Check bundled resources (SenseVoice, OCR, and default voice) and follow a 5-step guided walkthrough on the bundled sample video."
            )
        )
        self.beginner_btn.setText(qt_label("I'm new to CapCap"))

        self.experienced_badge_label.setText(t("Standard Workspace"))
        self.experienced_title_label.setText(t("I already know CapCap"))
        self.experienced_desc_label.setText(
            t("Skip the walkthrough and jump straight into the standard workspace.")
        )
        self.experienced_btn.setText(qt_label("I already know CapCap"))


def run_first_run_welcome_if_needed(
    settings=None,
    *,
    has_recent_projects: bool = False,
    parent=None,
) -> str:
    force_welcome = str(os.environ.get("CAPCAP_FORCE_WELCOME", "")).strip().lower() in {"1", "true", "yes"}
    if not force_welcome and not should_show_welcome_onboarding(
        settings, has_recent_projects=has_recent_projects
    ):
        return ""

    dlg = WelcomeOnboardingDialog(parent)
    try:
        dlg.setWindowModality(Qt.ApplicationModal)
        dlg.exec()
        if dlg.selected_choice == "beginner":
            start_beginner_onboarding(settings)
            return "beginner"
        if dlg.selected_choice == "experienced":
            mark_experienced_user(settings)
            return "experienced"
        mark_experienced_user(settings)
        return "dismissed"
    finally:
        dlg.deleteLater()
