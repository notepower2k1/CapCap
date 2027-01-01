"""Compact, toggleable next-step guidance bar for the CapCap editor."""

from __future__ import annotations

from PySide6.QtCore import QEvent, QTimer, Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QFrame,
    QGraphicsDropShadowEffect,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

try:
    from i18n import t
except ImportError:
    from ui.i18n import t


NEXT_STEP_SETTINGS_KEY = "next_step_hints_enabled"


def parse_bool_setting(value, default: bool = True) -> bool:
    """Parse a loosely-typed setting value into a bool with a safe default."""
    if value is None:
        return bool(default)
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    text = str(value).strip().lower()
    if text in {"0", "false", "no", "off", ""}:
        return False if text else bool(default)
    if text in {"1", "true", "yes", "on"}:
        return True
    return bool(default)


def compute_next_step_hint(state: dict) -> dict:
    """Return the next-step guidance message for the current workflow state.

    The resolver is pure and defensive so lightweight UI/test state objects can
    call it without a fully initialized editor.
    """
    state = state or {}
    is_busy = bool(state.get("is_busy"))
    has_video = bool(state.get("has_video"))
    try:
        transcript_count = max(0, int(state.get("transcript_count") or 0))
    except (TypeError, ValueError):
        transcript_count = 0
    is_translated = bool(state.get("is_translated"))
    needs_voice = bool(state.get("needs_voice", True))
    has_voice = bool(state.get("has_voice"))
    try:
        dirty_tts_count = max(0, int(state.get("dirty_tts_count") or 0))
    except (TypeError, ValueError):
        dirty_tts_count = 0
    has_context = bool(state.get("has_context"))
    transcription_label = str(state.get("transcription_label") or "").strip()
    translator_label = str(state.get("translator_label") or "").strip()
    voice_label = str(state.get("voice_label") or "").strip()

    if is_busy:
        return {"stage": "busy", "visible": False, "message": ""}

    if not has_video:
        return {
            "stage": "select_video",
            "visible": True,
            "message": t("Open the Media tab to select a video and start your project."),
        }

    if transcript_count == 0:
        cfg = " · ".join(x for x in (transcription_label, translator_label) if x)
        if cfg:
            message = t(
                "Click Generate to create subtitles ({config}), or adjust the source/AI in More → Settings.",
                config=cfg,
            )
        else:
            message = t("Click Generate to create subtitles, or adjust the source/AI in More → Settings.")
        return {
            "stage": "create_transcript",
            "visible": True,
            "message": message,
        }

    if not is_translated:
        if has_context:
            message = t(
                "{count} source cues ready (context saved) — check transcript in Language if needed, then translate via Generate ▾.",
                count=transcript_count,
            )
        else:
            message = t(
                "{count} source cues ready — optionally run Check transcript (AI) in Language or analyze Context before translating.",
                count=transcript_count,
            )
        return {
            "stage": "review_or_translate",
            "visible": True,
            "message": message,
        }

    if needs_voice and not has_voice:
        if voice_label:
            message = t(
                "Translation ready — review with AI content check (Result assessment) or generate voice ({voice}) in Voice / Generate ▾.",
                voice=voice_label,
            )
        else:
            message = t(
                "Translation ready — review with AI content check (Result assessment) or generate voice in Voice / Generate ▾."
            )
        return {
            "stage": "generate_voice",
            "visible": True,
            "message": message,
        }

    if needs_voice and has_voice and dirty_tts_count > 0:
        return {
            "stage": "regenerate_dirty_voice",
            "visible": True,
            "message": t(
                "{count} edited subtitle cue(s) need updated voiceover — regenerate TTS for edited lines before exporting.",
                count=dirty_tts_count,
            ),
        }

    return {
        "stage": "ready_to_export",
        "visible": True,
        "message": t("Ready! Try Fast Preview (5s), check Result assessment, or click Export to render MP4."),
    }


class NextStepBanner(QFrame):
    """Floating text-only guidance card shown over the top-left of the editor."""

    dismiss_requested = Signal()

    CARD_MAX_WIDTH = 380
    CARD_MIN_WIDTH = 240
    SHADOW_MARGIN = 10
    EDGE_INSET = 8

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("nextStepBanner")

        outer_layout = QVBoxLayout(self)
        outer_layout.setContentsMargins(
            self.SHADOW_MARGIN,
            self.SHADOW_MARGIN,
            self.SHADOW_MARGIN,
            self.SHADOW_MARGIN,
        )
        outer_layout.setSpacing(0)

        self.card_frame = QFrame(self)
        self.card_frame.setObjectName("nextStepCard")
        shadow = QGraphicsDropShadowEffect(self)
        shadow.setBlurRadius(22)
        shadow.setXOffset(0)
        shadow.setYOffset(5)
        shadow.setColor(QColor(0, 0, 0, 165))
        self.card_frame.setGraphicsEffect(shadow)
        outer_layout.addWidget(self.card_frame)

        card_layout = QVBoxLayout(self.card_frame)
        card_layout.setContentsMargins(12, 9, 10, 10)
        card_layout.setSpacing(6)

        header_layout = QHBoxLayout()
        header_layout.setContentsMargins(0, 0, 0, 0)
        header_layout.setSpacing(8)

        self.accent_dot = QWidget(self.card_frame)
        self.accent_dot.setFixedSize(8, 8)
        self.accent_dot.setStyleSheet(
            "background-color: #2dd4bf; border-radius: 4px; border: none;"
        )
        header_layout.addWidget(self.accent_dot)

        self.badge_label = QLabel(t("Next step"), self.card_frame)
        self.badge_label.setObjectName("nextStepBadge")
        self.badge_label.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        header_layout.addWidget(self.badge_label)

        header_layout.addStretch(1)

        self.dismiss_btn = QPushButton("✕", self.card_frame)
        self.dismiss_btn.setObjectName("nextStepDismissBtn")
        self.dismiss_btn.setFixedSize(24, 24)
        self.dismiss_btn.setFocusPolicy(Qt.NoFocus)
        self.dismiss_btn.setCursor(Qt.PointingHandCursor)
        self.dismiss_btn.setToolTip(t("Hide next-step suggestions (re-enable in Help tab)"))
        self.dismiss_btn.clicked.connect(self._on_dismiss_clicked)
        header_layout.addWidget(self.dismiss_btn)

        card_layout.addLayout(header_layout)

        self.message_label = QLabel("", self.card_frame)
        self.message_label.setObjectName("nextStepMessage")
        self.message_label.setTextFormat(Qt.PlainText)
        self.message_label.setWordWrap(True)
        self.message_label.setAlignment(Qt.AlignLeft | Qt.AlignTop)
        self.message_label.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Minimum)
        card_layout.addWidget(self.message_label)

        self._last_message = None
        self._drag_offset = None
        self._manually_moved = False

        self.setStyleSheet(
            "QFrame#nextStepBanner {"
            " background: transparent;"
            " border: none;"
            " }"
            "QFrame#nextStepCard {"
            " background-color: rgba(15, 23, 36, 244);"
            " border: 1px solid #2a3e59;"
            " border-radius: 12px;"
            " }"
            "QLabel#nextStepBadge {"
            " background: #13383b;"
            " color: #5eead4;"
            " border: 1px solid #1f6b66;"
            " border-radius: 9px;"
            " padding: 1px 8px;"
            " font-size: 11px;"
            " font-weight: 700;"
            " }"
            "QLabel#nextStepMessage {"
            " color: #dbeafe;"
            " font-size: 12px;"
            " border: none;"
            " background: transparent;"
            " }"
            "QPushButton#nextStepDismissBtn {"
            " background-color: rgba(255, 255, 255, 14);"
            " color: #cbd5e1;"
            " border: none;"
            " border-radius: 6px;"
            " padding: 0;"
            " font-size: 13px;"
            " font-weight: 700;"
            " }"
            "QPushButton#nextStepDismissBtn:hover {"
            " background-color: #253a54;"
            " color: #ffffff;"
            " }"
        )

        if parent is not None:
            parent.installEventFilter(self)

        self.apply_hint({}, enabled=False)

    def _on_dismiss_clicked(self, _checked: bool = False) -> None:
        self.hide()
        self.dismiss_requested.emit()

    def eventFilter(self, obj, event):  # noqa: N802 - Qt API
        if (
            obj is self.parentWidget()
            and event.type() == QEvent.Resize
            and not self.isHidden()
        ):
            self.reposition()
        return super().eventFilter(obj, event)

    def reposition(self) -> None:
        parent = self.parentWidget()
        if parent is not None and parent.width() > 0:
            target_w = min(self.CARD_MAX_WIDTH, max(self.CARD_MIN_WIDTH, parent.width() - 24))
        else:
            target_w = self.CARD_MAX_WIDTH
        if (
            self.width() != target_w
            or self.minimumWidth() != target_w
            or self.maximumWidth() != target_w
        ):
            self.setFixedWidth(target_w)

        card_layout = self.card_frame.layout()
        if card_layout is not None:
            card_layout.activate()
        outer_layout = self.layout()
        if outer_layout is not None:
            outer_layout.activate()

        target_h = max(72, self.sizeHint().height())
        self.resize(target_w, target_h)

        if parent is not None and parent.width() > 0 and parent.height() > 0:
            max_x = max(0, parent.width() - target_w)
            max_y = max(0, parent.height() - target_h)
            if not self._manually_moved:
                x = min(self.EDGE_INSET, max_x)
                y = min(self.EDGE_INSET, max_y)
            else:
                x = max(0, min(self.x(), max_x))
                y = max(0, min(self.y(), max_y))
            if int(x) != self.x() or int(y) != self.y():
                self.move(int(x), int(y))
            self.raise_()

    def showEvent(self, event):  # noqa: N802 - Qt API
        super().showEvent(event)
        self.reposition()
        QTimer.singleShot(0, self, self.reposition)

    def mousePressEvent(self, event):  # noqa: N802 - Qt API
        if event.button() == Qt.LeftButton:
            child = self.childAt(event.position().toPoint())
            if child is self.dismiss_btn:
                super().mousePressEvent(event)
                return
            self._drag_offset = event.position().toPoint()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):  # noqa: N802 - Qt API
        if event.buttons() == Qt.LeftButton and self._drag_offset is not None:
            self._manually_moved = True
            new_pos = self.mapToParent(event.position().toPoint() - self._drag_offset)
            parent = self.parentWidget()
            if parent is not None and parent.width() > 0 and parent.height() > 0:
                max_x = max(0, parent.width() - self.width())
                max_y = max(0, parent.height() - self.height())
                new_pos.setX(max(0, min(new_pos.x(), max_x)))
                new_pos.setY(max(0, min(new_pos.y(), max_y)))
            self.move(new_pos)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):  # noqa: N802 - Qt API
        self._drag_offset = None
        super().mouseReleaseEvent(event)

    def apply_hint(self, hint: dict, *, enabled: bool = True) -> None:
        hint = hint or {}
        message = str(hint.get("message") or "")
        message_changed = message != self._last_message
        if message_changed:
            self.message_label.setText(message)
            self.message_label.setToolTip(message)
            self._last_message = message
        want_visible = bool(enabled and hint and hint.get("visible", True))
        visibility_changed = self.isHidden() == want_visible
        if visibility_changed:
            self.setVisible(want_visible)
        if want_visible and (message_changed or visibility_changed):
            self.reposition()
