from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

try:
    from i18n import qt_label, t
except ImportError:
    from ui.i18n import qt_label, t


@dataclass
class OnboardingStep:
    step_id: str
    title_key: str
    description_key: str
    help_id: str = ""
    tab_key: str = ""
    action_label_key: str = ""
    completed: bool = False
    skipped: bool = False
    interactive: bool = True


def build_launcher_onboarding_steps() -> list[OnboardingStep]:
    return [
        OnboardingStep(
            "device_language",
            "Step 1: Processing Mode (CPU Ready)",
            "CPU mode is pre-selected for first-time setup so you can run right away without the GPU pack. Later, if you have an NVIDIA GPU, install the GPU Acceleration Pack in Manage Resources to switch to GPU mode.",
            help_id="launcher.device_mode",
            action_label_key="Next →",
            interactive=False,
        ),
        OnboardingStep(
            "core_resources",
            "Step 2: Core Resources",
            "Bundled ASR, OCR, and default voice are checked here. Click Manage Resources if anything is missing.",
            help_id="launcher.resources",
            action_label_key="Next →",
        ),
        OnboardingStep(
            "open_sample",
            "Step 3: Try Sample Video",
            "Launch the bundled 29s sample project to walk through the editor workflow.",
            help_id="launcher.new_project",
            action_label_key="Open Sample Project",
            interactive=False,
        ),
    ]


def build_editor_onboarding_steps() -> list[OnboardingStep]:
    return [
        OnboardingStep(
            "intro_sidebar",
            "Workspace 1/3: Left Control Panel",
            "All processing controls live here by tab: Language, Transcription/OCR, Translation, Voice, and Subtitle Styling.",
            help_id="editor.left_panel",
            tab_key="",
            action_label_key="Next →",
            interactive=False,
        ),
        OnboardingStep(
            "intro_preview",
            "Workspace 2/3: Video Preview & Tools",
            "Watch your video live with subtitles, Blur, Mask, Logo, and Text layers. You can drag layers directly on this preview.",
            help_id="editor.preview_tools",
            tab_key="",
            action_label_key="Next →",
            interactive=False,
        ),
        OnboardingStep(
            "intro_timeline",
            "Workspace 3/3: Timeline & Layers",
            "Manage subtitle, audio, and effect tracks over time. Scroll or click +/- to zoom and drag clips to adjust timing.",
            help_id="editor.timeline",
            tab_key="",
            action_label_key="Next →",
            interactive=False,
        ),
        OnboardingStep(
            "try_playback",
            "Try Preview: Play & Pause",
            "Click the highlighted Play button to watch the sample video, then click Pause when you're ready to start the workflow.",
            help_id="editor.play_pause",
            tab_key="",
            action_label_key="Next →",
        ),
        OnboardingStep(
            "setup_language",
            "Workflow 1/5: Choose Languages",
            "Set your source video language and target subtitle/dubbing language here.",
            help_id="editor.tab_language",
            tab_key="language",
            action_label_key="Next →",
        ),
        OnboardingStep(
            "setup_voice",
            "Workflow 2/5: Pick Dubbing Voice",
            "Select a dubbing voice (default bundled voice is ready) and adjust voice speed if needed.",
            help_id="editor.tab_voice",
            tab_key="voice",
            action_label_key="Next →",
        ),
        OnboardingStep(
            "run_pipeline",
            "Workflow 3/5: Run Full Pipeline",
            "Click Run All at the top to transcribe, translate, and generate dubbing automatically.",
            help_id="editor.run_all",
            tab_key="",
            action_label_key="",
        ),
        OnboardingStep(
            "preview_edit",
            "Workflow 4/5: Preview & Quick Adjust",
            "Drag subtitles or Blur/Mask directly on the preview and press Play to check timing.",
            help_id="editor.preview_tools",
            tab_key="",
            action_label_key="Next →",
        ),
        OnboardingStep(
            "export",
            "Workflow 5/5: Export Video",
            "Click Export at the top-right to render your finished localized video.",
            help_id="editor.export",
            tab_key="",
            action_label_key="",
        ),
    ]


class OnboardingGuideCard(QFrame):
    """Compact horizontal Quick Start checklist banner for Launcher and Editor."""

    step_action_requested = Signal(str)
    locate_requested = Signal(str)
    dismissed = Signal()
    all_steps_completed = Signal()

    def __init__(self, steps: list[OnboardingStep] | None = None, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("onboardingGuideCard")
        self._steps: list[OnboardingStep] = []
        self._active_step_id: str = ""
        self._status_hints: dict[str, str] = {}
        self._collapsed: bool = False
        self._all_done_emitted: bool = False
        self.step_buttons: dict[str, QPushButton] = {}

        self.setStyleSheet(
            """
            QFrame#onboardingGuideCard {
                background-color: #0f1928;
                border: 1px solid #26415e;
                border-radius: 10px;
            }
            """
        )
        self._build_ui()
        if steps:
            self.set_steps(steps)
        else:
            self.retranslate()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(14, 10, 14, 10)
        root.setSpacing(8)

        # Header row
        header = QHBoxLayout()
        header.setSpacing(8)

        self.badge_label = QLabel()
        self.badge_label.setStyleSheet(
            "background-color: #163348; color: #6ee7d6; border: 1px solid #2e6d73;"
            " border-radius: 6px; padding: 3px 8px; font-size: 11px; font-weight: 700;"
        )
        header.addWidget(self.badge_label)

        self.step_title_label = QLabel()
        self.step_title_label.setStyleSheet("color: #ffffff; font-size: 13px; font-weight: 700;")
        header.addWidget(self.step_title_label, 1)

        self._pills_layout = QHBoxLayout()
        self._pills_layout.setSpacing(4)
        header.addLayout(self._pills_layout)

        self.collapse_btn = QPushButton()
        self.collapse_btn.setCursor(Qt.PointingHandCursor)
        self.collapse_btn.setStyleSheet(
            """
            QPushButton {
                background-color: #16263a;
                color: #8ad7ff;
                border: 1px solid #2c4766;
                border-radius: 6px;
                padding: 3px 9px;
                font-size: 11px;
                font-weight: 600;
            }
            QPushButton:hover { background-color: #203650; }
            """
        )
        self.collapse_btn.clicked.connect(lambda: self.set_collapsed(not self._collapsed))
        header.addWidget(self.collapse_btn)

        self.close_btn = QPushButton()
        self.close_btn.setCursor(Qt.PointingHandCursor)
        self.close_btn.setStyleSheet(
            """
            QPushButton {
                background-color: transparent;
                color: #93abc4;
                border: 1px solid #2c4766;
                border-radius: 6px;
                padding: 3px 9px;
                font-size: 11px;
                font-weight: 600;
            }
            QPushButton:hover { background-color: #241c2a; color: #f4a3a3; border-color: #6b3b4a; }
            """
        )
        self.close_btn.clicked.connect(self.dismissed.emit)
        header.addWidget(self.close_btn)
        root.addLayout(header)

        # Collapsible body
        self.body_widget = QWidget()
        body_layout = QHBoxLayout(self.body_widget)
        body_layout.setContentsMargins(0, 0, 0, 0)
        body_layout.setSpacing(12)

        text_col = QVBoxLayout()
        text_col.setSpacing(4)

        self.step_desc_label = QLabel()
        self.step_desc_label.setWordWrap(True)
        self.step_desc_label.setStyleSheet("color: #cfe6ff; font-size: 12px;")
        text_col.addWidget(self.step_desc_label)

        self.status_hint_label = QLabel()
        self.status_hint_label.setWordWrap(True)
        self.status_hint_label.setStyleSheet("color: #6ee7d6; font-size: 11px; font-weight: 600;")
        self.status_hint_label.hide()
        text_col.addWidget(self.status_hint_label)
        body_layout.addLayout(text_col, 1)

        actions_row = QHBoxLayout()
        actions_row.setSpacing(6)

        self.primary_action_btn = QPushButton()
        self.primary_action_btn.setCursor(Qt.PointingHandCursor)
        self.primary_action_btn.setStyleSheet(
            """
            QPushButton {
                background-color: #4ecdc4;
                color: #0a101e;
                border: none;
                border-radius: 6px;
                padding: 6px 12px;
                font-size: 12px;
                font-weight: 700;
            }
            QPushButton:hover { background-color: #6ee7d6; }
            """
        )
        self.primary_action_btn.clicked.connect(self._on_primary_action_clicked)
        actions_row.addWidget(self.primary_action_btn)

        self.locate_btn = QPushButton()
        self.locate_btn.setCursor(Qt.PointingHandCursor)
        self.locate_btn.setStyleSheet(
            """
            QPushButton {
                background-color: #22344d;
                color: #8ad7ff;
                border: 1px solid #34506f;
                border-radius: 6px;
                padding: 6px 11px;
                font-size: 12px;
                font-weight: 600;
            }
            QPushButton:hover { background-color: #29405d; }
            """
        )
        self.locate_btn.clicked.connect(self._on_locate_clicked)
        actions_row.addWidget(self.locate_btn)

        self.skip_btn = QPushButton()
        self.skip_btn.setCursor(Qt.PointingHandCursor)
        self.skip_btn.setStyleSheet(
            """
            QPushButton {
                background-color: transparent;
                color: #93abc4;
                border: 1px solid #2c4766;
                border-radius: 6px;
                padding: 6px 10px;
                font-size: 12px;
                font-weight: 600;
            }
            QPushButton:hover { background-color: #16263a; color: #cfe6ff; }
            """
        )
        self.skip_btn.clicked.connect(lambda: self.skip_step())
        actions_row.addWidget(self.skip_btn)

        body_layout.addLayout(actions_row)
        root.addWidget(self.body_widget)

    def _clear_step_pills(self) -> None:
        for btn in self.step_buttons.values():
            self._pills_layout.removeWidget(btn)
            btn.setParent(None)
            btn.deleteLater()
        self.step_buttons.clear()

    def set_steps(self, steps: list[OnboardingStep]) -> None:
        self._clear_step_pills()
        self._steps = list(steps or [])
        self._status_hints = {}
        self._all_done_emitted = False

        for index, step in enumerate(self._steps, start=1):
            btn = QPushButton(str(index))
            btn.setCursor(Qt.PointingHandCursor)
            btn.setFixedSize(24, 24)
            btn.clicked.connect(lambda _checked=False, sid=step.step_id: self._on_pill_clicked(sid))
            self._pills_layout.addWidget(btn)
            self.step_buttons[step.step_id] = btn

        next_step = self._first_pending_step()
        if next_step is not None:
            self._active_step_id = next_step.step_id
        elif self._steps:
            self._active_step_id = self._steps[0].step_id
        else:
            self._active_step_id = ""
        self._refresh_ui()

    def _first_pending_step(self, *, after_step_id: str = "") -> OnboardingStep | None:
        if not self._steps:
            return None
        start_idx = 0
        if after_step_id:
            for idx, step in enumerate(self._steps):
                if step.step_id == after_step_id:
                    start_idx = idx + 1
                    break
        ordered = self._steps[start_idx:] + self._steps[:start_idx]
        for step in ordered:
            if not step.completed and not step.skipped:
                return step
        return None

    def _find_step(self, step_id: str) -> OnboardingStep | None:
        for step in self._steps:
            if step.step_id == step_id:
                return step
        return None

    def active_step(self) -> OnboardingStep | None:
        return self._find_step(self._active_step_id)

    def set_active_step(self, step_id: str) -> bool:
        step = self._find_step(step_id)
        if step is None:
            return False
        self._active_step_id = step_id
        self._refresh_ui()
        return True

    def mark_step_completed(self, step_id: str) -> bool:
        step = self._find_step(step_id)
        if step is None:
            return False
        step.completed = True
        step.skipped = False
        next_step = self._first_pending_step(after_step_id=step_id)
        if next_step is not None:
            self._active_step_id = next_step.step_id
        self._refresh_ui()
        self._maybe_emit_all_done()
        return True

    def skip_step(self, step_id: str | None = None) -> bool:
        target_id = step_id if step_id is not None else self._active_step_id
        step = self._find_step(target_id)
        if step is None:
            return False
        if not step.completed:
            step.skipped = True
        next_step = self._first_pending_step(after_step_id=target_id)
        if next_step is not None:
            self._active_step_id = next_step.step_id
        self._refresh_ui()
        self._maybe_emit_all_done()
        return True

    def set_step_status_hint(self, step_id: str, text: str) -> None:
        self._status_hints[step_id] = str(text or "")
        self._refresh_ui()

    def set_step_action_label(self, step_id: str, label_key: str) -> None:
        step = self._find_step(step_id)
        if step is None:
            return
        step.action_label_key = str(label_key or "")
        self._refresh_ui()

    def set_collapsed(self, collapsed: bool) -> None:
        self._collapsed = bool(collapsed)
        self.body_widget.setVisible(not self._collapsed)
        self._refresh_collapse_button()

    def is_all_done(self) -> bool:
        return bool(self._steps) and all(step.completed or step.skipped for step in self._steps)

    def retranslate(self) -> None:
        self._refresh_ui()

    def _on_pill_clicked(self, step_id: str) -> None:
        if self._collapsed:
            self.set_collapsed(False)
        self.set_active_step(step_id)

    def _on_primary_action_clicked(self) -> None:
        step = self.active_step()
        if step is not None:
            self.step_action_requested.emit(step.step_id)

    def _on_locate_clicked(self) -> None:
        step = self.active_step()
        if step is not None and step.help_id:
            self.locate_requested.emit(step.help_id)

    def _maybe_emit_all_done(self) -> None:
        if self.is_all_done() and not self._all_done_emitted:
            self._all_done_emitted = True
            self.all_steps_completed.emit()

    def _refresh_collapse_button(self) -> None:
        self.collapse_btn.setText(qt_label("Expand") if self._collapsed else qt_label("Collapse"))

    def _style_step_pill(self, btn: QPushButton, step: OnboardingStep, *, is_active: bool) -> None:
        if step.completed:
            bg, fg, border = "#153d3a", "#6ee7d6", "#4ecdc4"
        elif step.skipped:
            bg, fg, border = "#182433", "#7e95ae", "#2c4159"
        elif is_active and not self.is_all_done():
            bg, fg, border = "#4ecdc4", "#0a101e", "#6ee7d6"
        else:
            bg, fg, border = "#142235", "#9fb8d4", "#2c4766"
        if is_active and not self.is_all_done() and (step.completed or step.skipped):
            border = "#8ad7ff"
        btn.setStyleSheet(
            f"""
            QPushButton {{
                background-color: {bg};
                color: {fg};
                border: 1px solid {border};
                border-radius: 12px;
                font-size: 11px;
                font-weight: 700;
            }}
            QPushButton:hover {{
                border-color: #6ee7d6;
            }}
            """
        )

    def _refresh_ui(self) -> None:
        total = len(self._steps)
        done = sum(1 for step in self._steps if step.completed or step.skipped)
        self.badge_label.setText(t("Quick Start · {done}/{total}", done=done, total=total))
        self._refresh_collapse_button()
        self.close_btn.setText(qt_label("Close"))
        self.locate_btn.setText(qt_label("Show Button"))
        self.skip_btn.setText(qt_label("Skip"))

        for step in self._steps:
            btn = self.step_buttons.get(step.step_id)
            if btn is not None:
                btn.setToolTip(t(step.title_key))
                self._style_step_pill(btn, step, is_active=(step.step_id == self._active_step_id))

        if self.is_all_done():
            self.step_title_label.setText(t("Quick Start Complete!"))
            self.step_desc_label.setText(
                t("All steps finished. You can reopen Quick Start anytime from Help or the Launcher.")
            )
            self.status_hint_label.hide()
            self.primary_action_btn.hide()
            self.locate_btn.hide()
            self.skip_btn.hide()
            return

        step = self.active_step()
        if step is None:
            self.step_title_label.setText(t("Quick Start"))
            self.step_desc_label.setText("")
            self.status_hint_label.hide()
            self.primary_action_btn.hide()
            self.locate_btn.hide()
            self.skip_btn.hide()
            return

        self.step_title_label.setText(t(step.title_key))
        self.step_desc_label.setText(t(step.description_key))

        hint = self._status_hints.get(step.step_id, "")
        self.status_hint_label.setText(hint)
        self.status_hint_label.setVisible(bool(hint))

        if step.action_label_key:
            self.primary_action_btn.setText(qt_label(step.action_label_key))
            self.primary_action_btn.show()
        else:
            self.primary_action_btn.hide()

        self.locate_btn.setVisible(bool(step.help_id))
        self.skip_btn.show()
