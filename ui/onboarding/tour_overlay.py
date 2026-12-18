from __future__ import annotations

import os
from typing import Callable

from PySide6.QtCore import QEvent, QObject, QPoint, QRect, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen, QRegion
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

try:
    from shiboken6 import isValid as _shiboken_is_valid
except ImportError:

    def _shiboken_is_valid(obj) -> bool:
        return obj is not None


try:
    from i18n import qt_label, t
except ImportError:
    from ui.i18n import qt_label, t

from .guide_card import OnboardingStep


def _is_valid_qobject(obj) -> bool:
    """Return True when *obj* is non-None and still alive in Shiboken/Qt."""
    if obj is None:
        return False
    try:
        return bool(_shiboken_is_valid(obj))
    except Exception:
        return False


def _is_offscreen() -> bool:
    if os.environ.get("QT_QPA_PLATFORM", "").strip().lower() == "offscreen":
        return True
    app = QApplication.instance()
    if app is not None:
        try:
            return str(app.platformName() or "").strip().lower() == "offscreen"
        except Exception:
            pass
    return False


class _TourBackdropWindow(QWidget):
    """Frameless translucent scrim with a click-through cutout over the target control."""

    def __init__(self, parent: QWidget | None = None):
        super().__init__(
            parent,
            Qt.FramelessWindowHint | Qt.Tool | Qt.WindowDoesNotAcceptFocus,
        )
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WA_NoSystemBackground, True)
        self.setAttribute(Qt.WA_StyledBackground, False)
        self.setFocusPolicy(Qt.NoFocus)
        self._cutout: QRect | None = None
        self._interactive: bool = True

    def set_cutout(self, rect: QRect | None, *, interactive: bool = True) -> None:
        hole = rect.intersected(self.rect()) if (rect is not None and not rect.isEmpty()) else QRect()
        self._cutout = hole if (hole.width() > 0 and hole.height() > 0) else None
        self._interactive = bool(interactive)
        if self._cutout is not None and self._interactive:
            self.setMask(QRegion(self.rect()) - QRegion(self._cutout))
        else:
            self.clearMask()
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802 - Qt override
        del event
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setCompositionMode(QPainter.CompositionMode_Source)
        painter.fillRect(self.rect(), QColor(0, 0, 0, 0))
        painter.setCompositionMode(QPainter.CompositionMode_SourceOver)
        if self._cutout is not None and not self._interactive:
            outer = QPainterPath()
            outer.addRect(QRectF(self.rect()))
            hole = QPainterPath()
            hole.addRoundedRect(QRectF(self._cutout), 6, 6)
            painter.fillPath(outer.subtracted(hole), QColor(6, 12, 22, 185))
            # Alpha=1 keeps the overview spotlight visually clear while blocking click-through on Windows layered windows.
            painter.fillPath(hole, QColor(0, 0, 0, 1))
        else:
            painter.fillRect(self.rect(), QColor(6, 12, 22, 185))

        if self._cutout is not None:
            painter.setBrush(Qt.NoBrush)
            halo_rect = QRectF(self._cutout.adjusted(-4, -4, 4, 4))
            painter.setPen(QPen(QColor(78, 205, 196, 85), 3))
            painter.drawRoundedRect(halo_rect, 8, 8)

            ring_rect = QRectF(self._cutout.adjusted(-2, -2, 2, 2))
            painter.setPen(QPen(QColor("#4ecdc4"), 2.5))
            painter.drawRoundedRect(ring_rect, 6, 6)


class _TourCoachmarkWindow(QFrame):
    """Floating dark coachmark card anchored near the active tour cutout."""

    primary_action_clicked = Signal()
    skip_clicked = Signal()
    exit_clicked = Signal()
    step_selected = Signal(str)

    def __init__(self, parent: QWidget | None = None):
        super().__init__(
            parent,
            Qt.FramelessWindowHint | Qt.Tool | Qt.WindowDoesNotAcceptFocus,
        )
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setFocusPolicy(Qt.NoFocus)
        self.setObjectName("onboardingCoachmark")
        self.setMinimumWidth(350)
        self.setMaximumWidth(420)
        self.step_buttons: dict[str, QPushButton] = {}

        self.setStyleSheet(
            """
            QFrame#onboardingCoachmark {
                background-color: #0d1828;
                border: 2px solid #4ecdc4;
                border-radius: 12px;
            }
            QLabel {
                background: transparent;
                border: none;
            }
            QLabel#tourBadgeLabel {
                color: #6ee7d6;
                background-color: #163348;
                border: 1px solid #2e6d73;
                border-radius: 6px;
                padding: 3px 8px;
                font-size: 11px;
                font-weight: 700;
            }
            QLabel#tourTitleLabel {
                color: #ffffff;
                font-size: 14px;
                font-weight: 700;
            }
            QLabel#tourDescLabel {
                color: #cfe6ff;
                font-size: 12px;
            }
            QPushButton#tourCloseBtn {
                background-color: #142234;
                color: #9cb4cf;
                border: 1px solid #2b425c;
                border-radius: 6px;
                padding: 0px;
                font-weight: 700;
                font-size: 13px;
            }
            QPushButton#tourCloseBtn:hover {
                background-color: #241c2a;
                color: #f4a3a3;
                border-color: #6b3b4a;
            }
            QPushButton#tourSkipBtn {
                background-color: transparent;
                color: #93abc4;
                border: 1px solid #2c4766;
                border-radius: 6px;
                padding: 6px 10px;
                font-size: 12px;
                font-weight: 600;
            }
            QPushButton#tourSkipBtn:hover {
                background-color: #16263a;
                color: #cfe6ff;
            }
            QPushButton#tourPrimaryBtn {
                background-color: #4ecdc4;
                color: #0a101e;
                border: none;
                border-radius: 6px;
                padding: 6px 14px;
                font-size: 12px;
                font-weight: 700;
            }
            QPushButton#tourPrimaryBtn:hover {
                background-color: #6ee7d6;
            }
            """
        )
        self._build_ui()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(10)

        header = QHBoxLayout()
        header.setSpacing(8)

        self.badge_label = QLabel("")
        self.badge_label.setObjectName("tourBadgeLabel")
        header.addWidget(self.badge_label)

        header.addStretch(1)

        self.close_btn = QPushButton("×")
        self.close_btn.setObjectName("tourCloseBtn")
        self.close_btn.setFixedSize(24, 24)
        self.close_btn.setCursor(Qt.PointingHandCursor)
        self.close_btn.setFocusPolicy(Qt.NoFocus)
        self.close_btn.clicked.connect(self.exit_clicked.emit)
        header.addWidget(self.close_btn)
        root.addLayout(header)

        self._pills_layout = QHBoxLayout()
        self._pills_layout.setSpacing(4)
        pills_row = QHBoxLayout()
        pills_row.setSpacing(4)
        pills_row.addLayout(self._pills_layout)
        pills_row.addStretch(1)
        root.addLayout(pills_row)

        self.title_label = QLabel("")
        self.title_label.setObjectName("tourTitleLabel")
        self.title_label.setWordWrap(True)
        root.addWidget(self.title_label)

        self.desc_label = QLabel("")
        self.desc_label.setObjectName("tourDescLabel")
        self.desc_label.setWordWrap(True)
        root.addWidget(self.desc_label)

        self.status_hint_label = QLabel("")
        self.status_hint_label.setWordWrap(True)
        self.status_hint_label.hide()
        root.addWidget(self.status_hint_label)

        footer = QHBoxLayout()
        footer.setSpacing(8)

        self.skip_btn = QPushButton("")
        self.skip_btn.setObjectName("tourSkipBtn")
        self.skip_btn.setCursor(Qt.PointingHandCursor)
        self.skip_btn.setFocusPolicy(Qt.NoFocus)
        self.skip_btn.clicked.connect(self.skip_clicked.emit)
        footer.addWidget(self.skip_btn)

        footer.addStretch(1)

        self.primary_btn = QPushButton("")
        self.primary_btn.setObjectName("tourPrimaryBtn")
        self.primary_btn.setCursor(Qt.PointingHandCursor)
        self.primary_btn.setFocusPolicy(Qt.NoFocus)
        self.primary_btn.clicked.connect(self.primary_action_clicked.emit)
        footer.addWidget(self.primary_btn)
        root.addLayout(footer)

    def _clear_step_pills(self) -> None:
        for btn in self.step_buttons.values():
            self._pills_layout.removeWidget(btn)
            btn.setParent(None)
            btn.deleteLater()
        self.step_buttons.clear()

    def set_steps(self, steps: list[OnboardingStep]) -> None:
        self._clear_step_pills()
        for index, step in enumerate(steps, start=1):
            btn = QPushButton(str(index))
            btn.setFixedSize(22, 22)
            btn.setCursor(Qt.PointingHandCursor)
            btn.setFocusPolicy(Qt.NoFocus)
            btn.clicked.connect(
                lambda _checked=False, sid=step.step_id: self.step_selected.emit(sid)
            )
            self._pills_layout.addWidget(btn)
            self.step_buttons[step.step_id] = btn

    def _style_step_pill(
        self, btn: QPushButton, step: OnboardingStep, *, is_active: bool, all_done: bool
    ) -> None:
        if step.completed:
            bg, fg, border = "#153d3a", "#6ee7d6", "#4ecdc4"
        elif step.skipped:
            bg, fg, border = "#182433", "#7e95ae", "#2c4159"
        elif is_active and not all_done:
            bg, fg, border = "#4ecdc4", "#0a101e", "#6ee7d6"
        else:
            bg, fg, border = "#142235", "#9fb8d4", "#2c4766"
        if is_active and not all_done and (step.completed or step.skipped):
            border = "#8ad7ff"
        btn.setStyleSheet(
            f"""
            QPushButton {{
                background-color: {bg};
                color: {fg};
                border: 1px solid {border};
                border-radius: 11px;
                font-size: 11px;
                font-weight: 700;
            }}
            QPushButton:hover {{
                border-color: #6ee7d6;
            }}
            """
        )

    def _apply_status_hint(self, text: str) -> None:
        hint = str(text or "").strip()
        if not hint:
            self.status_hint_label.clear()
            self.status_hint_label.hide()
            return
        lower = hint.lower()
        is_warning = any(
            token in lower
            for token in ("missing", "not found", "error", "thiếu", "không tìm thấy")
        )
        if is_warning:
            self.status_hint_label.setStyleSheet(
                "color: #ffd699; background-color: rgba(255, 193, 7, 0.12);"
                " border: 1px solid rgba(255, 193, 7, 0.40);"
                " border-radius: 6px; padding: 5px 8px; font-size: 11px; font-weight: 600;"
            )
        else:
            self.status_hint_label.setStyleSheet(
                "color: #6ee7d6; background-color: rgba(78, 205, 196, 0.12);"
                " border: 1px solid rgba(78, 205, 196, 0.40);"
                " border-radius: 6px; padding: 5px 8px; font-size: 11px; font-weight: 600;"
            )
        self.status_hint_label.setText(hint)
        self.status_hint_label.show()

    def update_state(
        self,
        steps: list[OnboardingStep],
        active_step: OnboardingStep | None,
        status_hints: dict[str, str],
        *,
        all_done: bool,
    ) -> None:
        total = len(steps)
        done = sum(1 for step in steps if step.completed or step.skipped)
        self.badge_label.setText(t("Quick Start · {done}/{total}", done=done, total=total))
        self.close_btn.setToolTip(qt_label("Close"))
        self.skip_btn.setText(qt_label("Skip step"))

        active_id = active_step.step_id if active_step is not None else ""
        for step in steps:
            btn = self.step_buttons.get(step.step_id)
            if btn is not None:
                btn.setToolTip(t(step.title_key))
                self._style_step_pill(
                    btn,
                    step,
                    is_active=(step.step_id == active_id),
                    all_done=all_done,
                )

        if all_done:
            self.title_label.setText(t("Quick Start Complete!"))
            self.desc_label.setText(
                t(
                    "All steps finished. You can reopen Quick Start anytime from Help or the Launcher."
                )
            )
            self._apply_status_hint("")
            self.skip_btn.hide()
            self.primary_btn.setText(qt_label("Finish"))
            self.primary_btn.show()
            return

        if active_step is None:
            self.title_label.setText(t("Quick Start"))
            self.desc_label.setText("")
            self._apply_status_hint("")
            self.skip_btn.hide()
            self.primary_btn.hide()
            return

        self.title_label.setText(t(active_step.title_key))
        self.desc_label.setText(t(active_step.description_key))
        self._apply_status_hint(status_hints.get(active_step.step_id, ""))
        self.skip_btn.show()

        if active_step.action_label_key:
            self.primary_btn.setText(qt_label(active_step.action_label_key))
            self.primary_btn.show()
        else:
            self.primary_btn.hide()

    def position_near(
        self, host_global_rect: QRect, cutout_global_rect: QRect | None
    ) -> None:
        if host_global_rect.isEmpty():
            return
        card_w = min(410, max(340, host_global_rect.width() - 28))
        self.setFixedWidth(card_w)
        self.adjustSize()
        card_h = max(120, self.sizeHint().height())

        margin = 14
        gap = 14
        if cutout_global_rect is not None and not cutout_global_rect.isEmpty():
            if cutout_global_rect.bottom() + gap + card_h <= host_global_rect.bottom() - margin:
                x = cutout_global_rect.left()
                y = cutout_global_rect.bottom() + gap
            elif cutout_global_rect.top() - gap - card_h >= host_global_rect.top() + margin:
                x = cutout_global_rect.left()
                y = cutout_global_rect.top() - gap - card_h
            elif cutout_global_rect.right() + gap + card_w <= host_global_rect.right() - margin:
                x = cutout_global_rect.right() + gap
                y = cutout_global_rect.top()
            elif cutout_global_rect.left() - gap - card_w >= host_global_rect.left() + margin:
                x = cutout_global_rect.left() - gap - card_w
                y = cutout_global_rect.top()
            else:
                space_below = host_global_rect.bottom() - cutout_global_rect.bottom()
                space_above = cutout_global_rect.top() - host_global_rect.top()
                x = cutout_global_rect.left()
                y = (
                    cutout_global_rect.bottom() + gap
                    if space_below >= space_above
                    else cutout_global_rect.top() - gap - card_h
                )
        else:
            x = host_global_rect.left() + (host_global_rect.width() - card_w) // 2
            y = host_global_rect.top() + (host_global_rect.height() - card_h) // 2

        min_x = host_global_rect.left() + margin
        min_y = host_global_rect.top() + margin
        max_x = max(min_x, host_global_rect.right() - margin - card_w + 1)
        max_y = max(min_y, host_global_rect.bottom() - margin - card_h + 1)
        x = max(min_x, min(x, max_x))
        y = max(min_y, min(y, max_y))
        self.move(x, y)


class OnboardingTourOverlay(QObject):
    """Spotlight-cutout + floating coachmark tour anchored to a host window."""

    step_action_requested = Signal(str)
    dismissed = Signal()
    all_steps_completed = Signal()

    def __init__(self, host_window: QWidget):
        super().__init__(host_window if isinstance(host_window, QObject) else None)
        self._host_window = host_window
        self._backdrop = _TourBackdropWindow(host_window)
        self._card = _TourCoachmarkWindow(host_window)
        self._steps: list[OnboardingStep] = []
        self._active_step_id: str = ""
        self._status_hints: dict[str, str] = {}
        self._target_resolver: Callable[[OnboardingStep], QWidget | QRect | None] | None = None
        self._active: bool = False
        self._all_done_emitted: bool = False
        self._host_filter_installed: bool = False
        self._app_filter_installed: bool = False
        self._last_scrolled_step_id: str = ""

        self._sync_timer = QTimer(self)
        self._sync_timer.setInterval(200)
        self._sync_timer.timeout.connect(self.sync)

        self._card.primary_action_clicked.connect(self._on_primary_action)
        self._card.skip_clicked.connect(lambda: self.skip_step())
        self._card.exit_clicked.connect(lambda: self.stop(emit_dismissed=True))
        self._card.step_selected.connect(self.set_active_step)

    @property
    def backdrop(self) -> _TourBackdropWindow:
        return self._backdrop

    @property
    def card(self) -> _TourCoachmarkWindow:
        return self._card

    def start(
        self,
        steps: list[OnboardingStep],
        *,
        target_resolver: Callable[[OnboardingStep], QWidget | QRect | None] | None = None,
    ) -> None:
        self._steps = list(steps or [])
        self._status_hints = {}
        self._target_resolver = target_resolver
        self._all_done_emitted = False
        self._last_scrolled_step_id = ""
        self._card.set_steps(self._steps)

        next_step = self._first_pending_step()
        if next_step is not None:
            self._active_step_id = next_step.step_id
        elif self._steps:
            self._active_step_id = self._steps[0].step_id
        else:
            self._active_step_id = ""

        self._active = True
        self._install_event_filters()
        self.sync()
        if self._active and not _is_offscreen():
            self._sync_timer.start()

    def stop(self, *, emit_dismissed: bool = False) -> None:
        was_active = self._active
        self._active = False
        self._sync_timer.stop()
        self._remove_event_filters()
        if _is_valid_qobject(self._card):
            self._card.hide()
        if _is_valid_qobject(self._backdrop):
            self._backdrop.hide()
        if emit_dismissed and was_active:
            self.dismissed.emit()

    def cleanup(self) -> None:
        self.stop(emit_dismissed=False)
        if _is_valid_qobject(self._card):
            self._card.close()
            self._card.deleteLater()
        if _is_valid_qobject(self._backdrop):
            self._backdrop.close()
            self._backdrop.deleteLater()

    def is_active(self) -> bool:
        return bool(self._active)

    def _find_step(self, step_id: str) -> OnboardingStep | None:
        for step in self._steps:
            if step.step_id == step_id:
                return step
        return None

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

    def active_step(self) -> OnboardingStep | None:
        return self._find_step(self._active_step_id)

    def set_active_step(self, step_id: str) -> bool:
        step = self._find_step(step_id)
        if step is None:
            return False
        self._active_step_id = step_id
        self._last_scrolled_step_id = ""
        if self._active:
            self.sync()
        else:
            self._refresh_card_only()
        return True

    def mark_step_completed(self, step_id: str) -> bool:
        step = self._find_step(step_id)
        if step is None:
            return False
        was_active = step_id == self._active_step_id
        step.completed = True
        step.skipped = False
        if was_active:
            next_step = self._first_pending_step(after_step_id=step_id)
            if next_step is not None:
                self._active_step_id = next_step.step_id
                self._last_scrolled_step_id = ""
        if self._active:
            self.sync()
        else:
            self._refresh_card_only()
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
            self._last_scrolled_step_id = ""
        if self._active:
            self.sync()
        else:
            self._refresh_card_only()
        self._maybe_emit_all_done()
        return True

    def set_step_status_hint(self, step_id: str, text: str) -> None:
        self._status_hints[step_id] = str(text or "")
        if self._active:
            self.sync()
        else:
            self._refresh_card_only()

    def set_step_action_label(self, step_id: str, label_key: str) -> None:
        step = self._find_step(step_id)
        if step is None:
            return
        step.action_label_key = str(label_key or "")
        if self._active:
            self.sync()
        else:
            self._refresh_card_only()

    def is_all_done(self) -> bool:
        return bool(self._steps) and all(
            step.completed or step.skipped for step in self._steps
        )

    def retranslate(self) -> None:
        if self._active:
            self.sync()
        else:
            self._refresh_card_only()

    def _on_primary_action(self) -> None:
        if self.is_all_done():
            self.stop(emit_dismissed=False)
            return
        step = self.active_step()
        if step is not None:
            self.step_action_requested.emit(step.step_id)

    def _maybe_emit_all_done(self) -> None:
        if self.is_all_done() and not self._all_done_emitted:
            self._all_done_emitted = True
            self.all_steps_completed.emit()

    def _refresh_card_only(self) -> None:
        if not _is_valid_qobject(self._card):
            return
        self._card.update_state(
            self._steps,
            self.active_step(),
            self._status_hints,
            all_done=self.is_all_done(),
        )

    def _install_event_filters(self) -> None:
        if not self._host_filter_installed and _is_valid_qobject(self._host_window):
            self._host_window.installEventFilter(self)
            self._host_filter_installed = True
        app = QApplication.instance()
        if not self._app_filter_installed and app is not None:
            app.installEventFilter(self)
            self._app_filter_installed = True

    def _remove_event_filters(self) -> None:
        if self._host_filter_installed and _is_valid_qobject(self._host_window):
            try:
                self._host_window.removeEventFilter(self)
            except Exception:
                pass
        self._host_filter_installed = False
        app = QApplication.instance()
        if self._app_filter_installed and app is not None:
            try:
                app.removeEventFilter(self)
            except Exception:
                pass
        self._app_filter_installed = False

    def _should_hide(self) -> bool:
        if not self._active or not _is_valid_qobject(self._host_window):
            return True
        host = self._host_window
        if not host.isVisible() or host.isMinimized():
            return True
        if host.width() <= 0 or host.height() <= 0:
            return True

        app = QApplication.instance()
        if app is not None:
            modal = app.activeModalWidget()
            if _is_valid_qobject(modal) and modal is not host:
                return True
            if not _is_offscreen():
                active_win = app.activeWindow()
                if active_win not in (host, self._backdrop, self._card):
                    return True
        return False

    def _ensure_editor_tab_visible(self, tab_key: str) -> None:
        host = self._host_window
        if not tab_key or not _is_valid_qobject(host):
            return

        scroll = getattr(host, "left_panel_scroll_area", None)
        sidebar_btn = getattr(host, "sidebar_collapse_tab", None)
        sidebar_collapsed = False
        if _is_valid_qobject(scroll) and not scroll.isVisible():
            sidebar_collapsed = True
        elif _is_valid_qobject(sidebar_btn) and not sidebar_btn.isChecked():
            sidebar_collapsed = True
        if sidebar_collapsed and callable(getattr(host, "toggle_sidebar_panel", None)):
            host.toggle_sidebar_panel()

        tab_buttons = getattr(host, "workflow_tab_buttons", None)
        if isinstance(tab_buttons, dict):
            tab_btn = tab_buttons.get(tab_key)
            if _is_valid_qobject(tab_btn) and tab_btn.isEnabled():
                if not tab_btn.isChecked():
                    tab_btn.setChecked(True)
                stack = getattr(host, "left_panel_stack", None)
                page_idx = tab_btn.property("page_index")
                if (
                    _is_valid_qobject(stack)
                    and isinstance(page_idx, int)
                    and not isinstance(page_idx, bool)
                    and stack.currentIndex() != page_idx
                ):
                    stack.setCurrentIndex(page_idx)

    def _resolve_target_widget(self, step: OnboardingStep) -> QWidget | QRect | None:
        host = self._host_window
        if self._target_resolver is not None:
            resolved = self._target_resolver(step)
            if resolved is not None:
                return resolved

        if step.tab_key and step.help_id == f"editor.tab_{step.tab_key}":
            containers = getattr(host, "workflow_page_containers", None)
            if isinstance(containers, dict):
                container = containers.get(step.tab_key)
                if _is_valid_qobject(container):
                    return container

        if step.help_id:
            get_ctrl = None
            try:
                from help import get_help_controller as get_ctrl
            except ImportError:
                try:
                    from ui.help import get_help_controller as get_ctrl
                except ImportError:
                    get_ctrl = None
            if get_ctrl is not None:
                widget = get_ctrl().find_live_widget(step.help_id, preferred_window=host)
                if _is_valid_qobject(widget):
                    return widget

        if step.tab_key:
            containers = getattr(host, "workflow_page_containers", None)
            if isinstance(containers, dict):
                container = containers.get(step.tab_key)
                if _is_valid_qobject(container):
                    return container
            tab_buttons = getattr(host, "workflow_tab_buttons", None)
            if isinstance(tab_buttons, dict):
                tab_btn = tab_buttons.get(step.tab_key)
                if _is_valid_qobject(tab_btn):
                    return tab_btn
        return None

    def _scroll_target_into_view_once(self, step: OnboardingStep, target: QWidget) -> None:
        if self._last_scrolled_step_id == step.step_id:
            return
        self._last_scrolled_step_id = step.step_id
        host = self._host_window
        left_scroll = getattr(host, "left_panel_scroll_area", None)
        left_container = getattr(host, "left_panel_container", None)
        if (
            _is_valid_qobject(left_scroll)
            and _is_valid_qobject(left_container)
            and left_container.isAncestorOf(target)
        ):
            left_scroll.ensureWidgetVisible(target, 16, 24)
            return
        cur = target.parentWidget()
        while _is_valid_qobject(cur):
            if isinstance(cur, QScrollArea):
                cur.ensureWidgetVisible(target, 16, 24)
                break
            cur = cur.parentWidget()

    def _resolve_target_rect(self, step: OnboardingStep | None) -> QRect | None:
        if step is None or not _is_valid_qobject(self._host_window):
            return None
        host = self._host_window
        if step.tab_key:
            self._ensure_editor_tab_visible(step.tab_key)

        resolved = self._resolve_target_widget(step)
        if resolved is None:
            return None

        if isinstance(resolved, QRect):
            if resolved.isEmpty():
                return None
            rect = resolved.adjusted(-6, -6, 6, 6).intersected(host.rect())
            return rect if (rect.width() > 0 and rect.height() > 0) else None

        if not isinstance(resolved, QWidget) or not _is_valid_qobject(resolved):
            return None

        self._scroll_target_into_view_once(step, resolved)
        if not resolved.isVisible() or resolved.width() <= 0 or resolved.height() <= 0:
            return None

        if resolved is host or host.isAncestorOf(resolved):
            top_left = resolved.mapTo(host, QPoint(0, 0))
        else:
            top_left = host.mapFromGlobal(resolved.mapToGlobal(QPoint(0, 0)))

        rect = QRect(top_left, resolved.size()).adjusted(-6, -6, 6, 6).intersected(host.rect())
        return rect if (rect.width() > 0 and rect.height() > 0) else None

    def sync(self) -> None:
        if self._should_hide():
            if _is_valid_qobject(self._card):
                self._card.hide()
            if _is_valid_qobject(self._backdrop):
                self._backdrop.hide()
            return

        host = self._host_window
        host_global = QRect(host.mapToGlobal(QPoint(0, 0)), host.size())
        if self._backdrop.geometry() != host_global:
            self._backdrop.setGeometry(host_global)

        all_done = self.is_all_done()
        step = self.active_step()
        cutout_local = None if all_done else self._resolve_target_rect(step)
        interactive = True if (all_done or step is None) else bool(getattr(step, "interactive", True))
        self._backdrop.set_cutout(cutout_local, interactive=interactive)

        backdrop_shown_now = not self._backdrop.isVisible()
        if backdrop_shown_now:
            self._backdrop.show()
            self._backdrop.raise_()

        self._card.update_state(
            self._steps,
            step,
            self._status_hints,
            all_done=all_done,
        )
        cutout_global = (
            QRect(host.mapToGlobal(cutout_local.topLeft()), cutout_local.size())
            if cutout_local is not None
            else None
        )
        self._card.position_near(host_global, cutout_global)
        card_shown_now = not self._card.isVisible()
        if card_shown_now:
            self._card.show()
        if self._card.isVisible():
            self._card.raise_()

    def _deferred_sync(self) -> None:
        if _is_valid_qobject(self) and self._active:
            self.sync()

    def eventFilter(self, watched, event) -> bool:  # noqa: N802 - Qt override
        if not self._active:
            return False
        etype = event.type()
        if etype == QEvent.KeyPress and event.key() == Qt.Key_Escape:
            self.stop(emit_dismissed=True)
            return True

        if watched is self._host_window:
            if etype in (QEvent.Move, QEvent.Resize, QEvent.Show):
                self.sync()
            elif etype == QEvent.Hide:
                if _is_valid_qobject(self._card):
                    self._card.hide()
                if _is_valid_qobject(self._backdrop):
                    self._backdrop.hide()
            elif etype == QEvent.Close:
                self.stop(emit_dismissed=False)
            elif etype in (
                QEvent.WindowDeactivate,
                QEvent.WindowActivate,
                QEvent.WindowStateChange,
            ):
                QTimer.singleShot(0, self._deferred_sync)
        return False
