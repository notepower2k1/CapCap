"""Visual spotlight, hover highlight, and inspect popover widgets for CapCap help."""

from __future__ import annotations

import math

from PySide6.QtCore import QEvent, QPoint, QRect, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPen
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

try:
    from shiboken6 import isValid as _shiboken_is_valid
except ImportError:

    def _shiboken_is_valid(obj) -> bool:
        return obj is not None


try:
    from ui.i18n import current_language, t
except ImportError:
    from i18n import current_language, t

from .catalog import HelpEntry, localized_copy


def is_valid_qt(obj) -> bool:
    """Return True if *obj* is non-None and still alive in C++/Shiboken."""
    return obj is not None and _shiboken_is_valid(obj)


def _tr(en_text: str, vi_text: str, lang: str | None = None) -> str:
    """Translate using ui.i18n when available, falling back to explicit VI copy."""
    active_lang = lang or current_language()
    if str(active_lang).lower().startswith("vi"):
        translated = t(en_text)
        return translated if translated != en_text else vi_text
    return en_text


def _resolve_paint_target(target: QWidget) -> QWidget:
    """Guard against native MPV HWND surfaces by redirecting to an enclosing Qt container."""
    if not is_valid_qt(target):
        return target

    win = target.window()
    preview_card = getattr(win, "preview_card", None) if is_valid_qt(win) else None

    is_mpv_surface = (
        type(target).__name__ == "MpvVideoView"
        or hasattr(target, "mpv")
        or hasattr(target, "video_surface")
        or target.objectName() == "videoSurface"
    )
    if not is_mpv_surface:
        cur = target.parentWidget()
        while is_valid_qt(cur):
            if (
                type(cur).__name__ == "MpvVideoView"
                or hasattr(cur, "mpv")
                or hasattr(cur, "video_surface")
                or cur.objectName() == "videoSurface"
            ):
                is_mpv_surface = True
                break
            cur = cur.parentWidget()

    if is_mpv_surface:
        if is_valid_qt(preview_card) and (
            preview_card is target or preview_card.isAncestorOf(target)
        ):
            return preview_card
        return target.parentWidget() or target

    return target


def _clamp_rect(rect: QRect, bounds: QRect, margin: int = 6) -> QRect:
    """Clamp *rect* inside *bounds* with *margin* while preserving size."""
    w = rect.width()
    h = rect.height()
    min_x = bounds.left() + margin
    min_y = bounds.top() + margin
    max_x = max(min_x, bounds.right() - margin - w + 1)
    max_y = max(min_y, bounds.bottom() - margin - h + 1)
    x = max(min_x, min(rect.x(), max_x))
    y = max(min_y, min(rect.y(), max_y))
    return QRect(x, y, w, h)


def _draw_pill_label(
    painter: QPainter,
    text: str,
    anchor_rect: QRect,
    bounds: QRect,
    *,
    bg_color: QColor,
    border_color: QColor,
    text_color: QColor,
) -> None:
    """Draw a compact rounded dark pill label above (or below) *anchor_rect*."""
    if not text:
        return
    font = QFont(painter.font())
    font.setPointSize(9)
    font.setWeight(QFont.Bold)
    painter.setFont(font)
    fm = QFontMetrics(font)

    pad_x = 10
    pad_y = 5
    pill_w = min(max(60, fm.horizontalAdvance(text) + pad_x * 2), max(80, bounds.width() - 16))
    pill_h = fm.height() + pad_y * 2

    if anchor_rect.top() >= pill_h + 10:
        y = anchor_rect.top() - pill_h - 6
    else:
        y = anchor_rect.bottom() + 6
    x = anchor_rect.left()

    pill_rect = _clamp_rect(QRect(x, y, pill_w, pill_h), bounds, margin=6)
    painter.setPen(QPen(border_color, 1.5))
    painter.setBrush(bg_color)
    painter.drawRoundedRect(pill_rect, 8, 8)

    painter.setPen(text_color)
    elided = fm.elidedText(text, Qt.ElideRight, pill_rect.width() - pad_x * 2)
    painter.drawText(
        pill_rect.adjusted(pad_x, 0, -pad_x, 0),
        Qt.AlignVCenter | Qt.AlignLeft,
        elided,
    )


class SpotlightOverlay(QWidget):
    """Non-interactive pulsing highlight overlay drawn as a child of the target window."""

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WA_NoSystemBackground, True)

        self._parent_window: QWidget | None = parent
        self._target: QWidget | None = None
        self._title: str = ""
        self._duration_ms: int = 2500
        self._elapsed_ms: int = 0
        self._active: bool = False

        self._timer = QTimer(self)
        self._timer.setInterval(40)
        self._timer.timeout.connect(self._tick)

    def start(self, target: QWidget, title: str, duration_ms: int = 2500) -> None:
        if not is_valid_qt(target):
            return
        paint_target = _resolve_paint_target(target)
        parent_window = paint_target.window() if is_valid_qt(paint_target) else self.parentWidget()
        if not is_valid_qt(parent_window):
            return

        if is_valid_qt(self._parent_window) and self._parent_window is not parent_window:
            try:
                self._parent_window.removeEventFilter(self)
            except Exception:
                pass

        if self.parentWidget() is not parent_window:
            self.setParent(parent_window)

        self._parent_window = parent_window
        self._target = paint_target
        self._title = str(title or "")
        self._duration_ms = max(200, int(duration_ms))
        self._elapsed_ms = 0
        self._active = True

        parent_window.installEventFilter(self)
        self.setGeometry(parent_window.rect())
        self.show()
        self.raise_()
        self._timer.start()
        self.update()

    def is_active(self) -> bool:
        return bool(self._active)

    def stop(self) -> None:
        self._timer.stop()
        self._active = False
        if is_valid_qt(self._parent_window):
            try:
                self._parent_window.removeEventFilter(self)
            except Exception:
                pass
        self._target = None
        self.hide()
        self.deleteLater()

    def eventFilter(self, watched, event):
        if (
            self._active
            and watched is self._parent_window
            and event.type() == QEvent.Resize
            and is_valid_qt(self._parent_window)
        ):
            self.setGeometry(self._parent_window.rect())
        return super().eventFilter(watched, event)

    def _tick(self) -> None:
        self._elapsed_ms += 40
        if (
            self._elapsed_ms >= self._duration_ms
            or not is_valid_qt(self._target)
            or not is_valid_qt(self._parent_window)
        ):
            self.stop()
            return
        self.update()

    def paintEvent(self, event) -> None:
        if (
            not self._active
            or not is_valid_qt(self._target)
            or not is_valid_qt(self._parent_window)
        ):
            return

        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)

        top_left = self._target.mapTo(self._parent_window, QPoint(0, 0))
        target_rect = QRect(top_left, self._target.size()).adjusted(-3, -3, 3, 3)

        # Fade out gently during final 350ms
        fade = 1.0
        remaining = self._duration_ms - self._elapsed_ms
        if remaining < 350:
            fade = max(0.0, remaining / 350.0)

        pulse = 0.5 + 0.5 * math.sin(self._elapsed_ms / 160.0)

        # Subtle halo rings
        for spread, alpha_base in ((9, 45), (5, 85)):
            halo_color = QColor("#4ecdc4")
            halo_color.setAlpha(int(alpha_base * (0.65 + 0.35 * pulse) * fade))
            painter.setPen(QPen(halo_color, 2.0))
            painter.setBrush(Qt.NoBrush)
            painter.drawRoundedRect(target_rect.adjusted(-spread, -spread, spread, spread), 10, 10)

        # Subtle inner fill tint
        fill_color = QColor("#4ecdc4")
        fill_color.setAlpha(int((14 + 14 * pulse) * fade))
        border_color = QColor("#8ad7ff" if pulse > 0.5 else "#4ecdc4")
        border_color.setAlpha(int((200 + 55 * pulse) * fade))

        painter.setPen(QPen(border_color, 3.0))
        painter.setBrush(fill_color)
        painter.drawRoundedRect(target_rect, 8, 8)

        if self._title:
            bg = QColor("#0f2438")
            bg.setAlpha(int(238 * fade))
            bdr = QColor("#4ecdc4")
            bdr.setAlpha(int(240 * fade))
            txt = QColor("#eef6ff")
            txt.setAlpha(int(255 * fade))
            _draw_pill_label(
                painter,
                self._title,
                target_rect,
                self.rect(),
                bg_color=bg,
                border_color=bdr,
                text_color=txt,
            )


class InspectHoverOverlay(QWidget):
    """Child overlay displaying the Inspect Mode banner and dashed hover outline."""

    def __init__(self, host_window: QWidget):
        super().__init__(host_window)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WA_NoSystemBackground, True)

        self._host_window: QWidget | None = host_window
        self._target: QWidget | None = None
        self._title: str = ""
        self._banner_text: str = ""
        self.retranslate()

        if is_valid_qt(host_window):
            host_window.installEventFilter(self)
            self.setGeometry(host_window.rect())

    def set_hover(self, target: QWidget | None, title: str = "") -> None:
        if is_valid_qt(target):
            self._target = _resolve_paint_target(target)
        else:
            self._target = None
        self._title = str(title or "")
        self.update()

    def set_banner_text(self, text: str) -> None:
        self._banner_text = str(text or "")
        self.update()

    def retranslate(self, lang: str | None = None) -> None:
        self._banner_text = _tr(
            "Inspect Mode: Click any highlighted item for help · Esc to exit",
            "Chế độ soi giao diện: Bấm vào mục được tô sáng để xem hướng dẫn · Esc để thoát",
            lang=lang,
        )
        self.update()

    def cleanup(self) -> None:
        if is_valid_qt(self._host_window):
            try:
                self._host_window.removeEventFilter(self)
            except Exception:
                pass
        self._target = None
        self.hide()
        self.deleteLater()

    def eventFilter(self, watched, event):
        if (
            watched is self._host_window
            and event.type() == QEvent.Resize
            and is_valid_qt(self._host_window)
        ):
            self.setGeometry(self._host_window.rect())
        return super().eventFilter(watched, event)

    def paintEvent(self, event) -> None:
        if not is_valid_qt(self._host_window):
            return

        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)

        # Draw hovered control outline
        if (
            is_valid_qt(self._target)
            and self._target.isVisible()
            and self._target.window() is self._host_window
        ):
            top_left = self._target.mapTo(self._host_window, QPoint(0, 0))
            target_rect = QRect(top_left, self._target.size()).adjusted(-2, -2, 2, 2)

            glow = QColor("#4ecdc4")
            glow.setAlpha(60)
            painter.setPen(QPen(glow, 5.0))
            painter.setBrush(Qt.NoBrush)
            painter.drawRoundedRect(target_rect.adjusted(-2, -2, 2, 2), 8, 8)

            dash_pen = QPen(QColor("#4ecdc4"), 2.0, Qt.DashLine)
            fill = QColor(78, 205, 196, 28)
            painter.setPen(dash_pen)
            painter.setBrush(fill)
            painter.drawRoundedRect(target_rect, 7, 7)

            if self._title:
                _draw_pill_label(
                    painter,
                    self._title,
                    target_rect,
                    self.rect(),
                    bg_color=QColor(15, 36, 56, 240),
                    border_color=QColor("#4ecdc4"),
                    text_color=QColor("#eef6ff"),
                )

        # Draw top center banner
        if self._banner_text:
            font = QFont(painter.font())
            font.setPointSize(9)
            font.setWeight(QFont.DemiBold)
            painter.setFont(font)
            fm = QFontMetrics(font)

            pad_x = 14
            banner_w = min(max(220, fm.horizontalAdvance(self._banner_text) + pad_x * 2), max(240, self.width() - 24))
            banner_h = fm.height() + 12
            bx = max(12, (self.width() - banner_w) // 2)
            by = 10
            banner_rect = QRect(bx, by, banner_w, banner_h)

            painter.setPen(QPen(QColor("#4ecdc4"), 1.5))
            painter.setBrush(QColor(15, 36, 56, 242))
            painter.drawRoundedRect(banner_rect, 10, 10)

            painter.setPen(QColor("#d9f8ff"))
            elided = fm.elidedText(self._banner_text, Qt.ElideRight, banner_rect.width() - pad_x * 2)
            painter.drawText(banner_rect.adjusted(pad_x, 0, -pad_x, 0), Qt.AlignCenter, elided)


class InspectPopoverCard(QFrame):
    """Child popover card shown after clicking a control in Inspect Mode."""

    open_full_requested = Signal(str)
    closed = Signal()

    def __init__(self, host_window: QWidget):
        super().__init__(host_window)
        self._host_window = host_window
        self._entry: HelpEntry | None = None
        self._help_id: str = ""
        self._target_widget: QWidget | None = None
        self._lang: str = current_language()

        self.setObjectName("inspectPopoverCard")
        self.setMinimumWidth(340)
        self.setMaximumWidth(440)
        self.setStyleSheet(
            """
            QFrame#inspectPopoverCard {
                background-color: #0d1828;
                border: 2px solid #4ecdc4;
                border-radius: 12px;
            }
            QLabel {
                color: #dbe5f3;
                background: transparent;
                border: none;
            }
            QLabel#popoverTitle {
                color: #ffffff;
                font-size: 13px;
                font-weight: 700;
            }
            QLabel#popoverSectionHeader {
                color: #8ad7ff;
                font-size: 11px;
                font-weight: 700;
            }
            QLabel#popoverNotes {
                color: #ffd699;
                background-color: rgba(255, 193, 7, 0.10);
                border: 1px solid rgba(255, 193, 7, 0.35);
                border-radius: 6px;
                padding: 6px 8px;
                font-size: 11px;
            }
            QPushButton#popoverFullBtn {
                background-color: #18344e;
                color: #8ad7ff;
                border: 1px solid #4ecdc4;
                border-radius: 6px;
                min-height: 28px;
                padding: 5px 14px;
                font-weight: 700;
                font-size: 11px;
            }
            QPushButton#popoverFullBtn:hover {
                background-color: #214668;
                color: #ffffff;
            }
            QPushButton#popoverCloseBtn {
                background-color: #142234;
                color: #9cb4cf;
                border: 1px solid #2b425c;
                border-radius: 6px;
                padding: 2px 8px;
                font-weight: 700;
                font-size: 12px;
            }
            QPushButton#popoverCloseBtn:hover {
                background-color: #24384f;
                color: #ffffff;
            }
            """
        )

        root = QVBoxLayout(self)
        root.setContentsMargins(14, 12, 14, 12)
        root.setSpacing(6)

        header = QHBoxLayout()
        header.setSpacing(8)
        self.title_label = QLabel("")
        self.title_label.setObjectName("popoverTitle")
        self.title_label.setWordWrap(True)
        header.addWidget(self.title_label, 1)

        self.close_btn = QPushButton("×")
        self.close_btn.setObjectName("popoverCloseBtn")
        self.close_btn.setFixedSize(26, 24)
        self.close_btn.clicked.connect(self._on_close)
        header.addWidget(self.close_btn, 0, Qt.AlignTop)
        root.addLayout(header)

        self.role_header = QLabel("")
        self.role_header.setObjectName("popoverSectionHeader")
        root.addWidget(self.role_header)

        self.role_label = QLabel("")
        self.role_label.setWordWrap(True)
        root.addWidget(self.role_label)

        self.when_header = QLabel("")
        self.when_header.setObjectName("popoverSectionHeader")
        root.addWidget(self.when_header)

        self.when_label = QLabel("")
        self.when_label.setWordWrap(True)
        root.addWidget(self.when_label)

        self.notes_label = QLabel("")
        self.notes_label.setObjectName("popoverNotes")
        self.notes_label.setWordWrap(True)
        self.notes_label.hide()
        root.addWidget(self.notes_label)

        footer = QHBoxLayout()
        footer.addStretch(1)
        self.full_guide_btn = QPushButton("")
        self.full_guide_btn.setObjectName("popoverFullBtn")
        self.full_guide_btn.setSizePolicy(QSizePolicy(QSizePolicy.Minimum, QSizePolicy.Fixed))
        self.full_guide_btn.clicked.connect(self._on_open_full)
        footer.addWidget(self.full_guide_btn)
        root.addLayout(footer)

    def _on_open_full(self) -> None:
        if self._help_id:
            self.open_full_requested.emit(self._help_id)

    def _on_close(self) -> None:
        self.hide()
        self.closed.emit()

    def show_for_entry(
        self,
        entry: HelpEntry,
        target_widget: QWidget | None,
        lang: str,
    ) -> None:
        self._entry = entry
        self._help_id = entry.id
        self._target_widget = target_widget
        self.retranslate(lang)

        self.adjustSize()
        self._position_card()
        self.show()
        self.raise_()

    def retranslate(self, lang: str) -> None:
        self._lang = lang
        if self._entry is None:
            return
        copy = localized_copy(self._entry, lang)
        self.title_label.setText(copy.title)
        self.role_header.setText(_tr("Role", "Vai trò", lang=lang))
        self.role_label.setText(copy.role)
        self.when_header.setText(_tr("When to use", "Khi nào nên dùng", lang=lang))
        self.when_label.setText(copy.when_to_use)

        if copy.notes:
            snippet = "\n".join(f"• {note}" for note in copy.notes[:2])
            self.notes_label.setText(snippet)
            self.notes_label.show()
        else:
            self.notes_label.clear()
            self.notes_label.hide()

        self.full_guide_btn.setText(_tr("Full Guide →", "Hướng dẫn đầy đủ →", lang=lang))
        self.close_btn.setToolTip(_tr("Close", "Đóng", lang=lang))
        self.adjustSize()

    def _position_card(self) -> None:
        if not is_valid_qt(self._host_window):
            return
        host_rect = self._host_window.rect()
        card_w = min(max(340, self.sizeHint().width()), min(440, max(340, host_rect.width() - 24)))
        self.setFixedWidth(card_w)
        self.adjustSize()
        card_h = self.sizeHint().height()

        if (
            is_valid_qt(self._target_widget)
            and self._target_widget.window() is self._host_window
        ):
            paint_target = _resolve_paint_target(self._target_widget)
            top_left = paint_target.mapTo(self._host_window, QPoint(0, 0))
            trect = QRect(top_left, paint_target.size())
            gap = 10

            # Prefer below, then above, then right, then left
            if trect.bottom() + gap + card_h <= host_rect.bottom() - 12:
                x, y = trect.left(), trect.bottom() + gap
            elif trect.top() - gap - card_h >= host_rect.top() + 12:
                x, y = trect.left(), trect.top() - gap - card_h
            elif trect.right() + gap + card_w <= host_rect.right() - 12:
                x, y = trect.right() + gap, trect.top()
            else:
                x, y = trect.left() - gap - card_w, trect.top()
        else:
            x = (host_rect.width() - card_w) // 2
            y = 48

        placed = _clamp_rect(QRect(x, y, card_w, card_h), host_rect, margin=12)
        self.move(placed.topLeft())
