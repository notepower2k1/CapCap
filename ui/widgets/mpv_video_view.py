from __future__ import annotations

import os
import re
import math
import time

from PySide6.QtCore import QEvent, QPoint, QPointF, QRect, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QBitmap, QColor, QFont, QFontMetrics, QPainter, QPainterPath, QPalette, QPen, QPixmap, QRegion
from PySide6.QtWidgets import QApplication, QLabel, QMenu, QWidget

try:
    import shiboken6
except Exception:  # pragma: no cover
    shiboken6 = None


def _is_valid_qobject(obj) -> bool:
    if obj is None:
        return False
    if shiboken6 is not None:
        try:
            return bool(shiboken6.isValid(obj))
        except Exception:
            return False
    return True


def _is_own_overlay_window(target_view, widget) -> bool:
    if widget is None or target_view is None:
        return False
    if getattr(widget, "_target_view", None) is target_view:
        return True
    for attr in ("_overlay_host", "subtitle_item", "blur_overlay", "pip_overlay", "mask_overlay", "logo_overlay", "text_overlay", "crop_overlay"):
        if getattr(target_view, attr, None) is widget:
            return True
    return False


def _is_own_popup_menu(target_view, widget) -> bool:
    if not isinstance(widget, QMenu) or not _is_valid_qobject(target_view):
        return False
    try:
        owner = target_view.window()
        parent = widget.parentWidget()
        while parent is not None:
            if parent is owner:
                return True
            parent = parent.parentWidget()
    except (RuntimeError, ReferenceError):
        pass
    return False


def _should_suppress_overlay(target_view) -> bool:
    if not _is_valid_qobject(target_view):
        return True
    try:
        if not target_view.isVisible():
            return True
        win = target_view.window()
        if win is None or not _is_valid_qobject(win) or not win.isVisible() or win.isMinimized():
            return True
        if getattr(win, "_project_loading_in_progress", False):
            return True
        app = QApplication.instance()
        if app is not None:
            if app.activeModalWidget() is not None:
                return True
            popup = app.activePopupWidget()
            if popup is not None and not _is_own_popup_menu(target_view, popup):
                return True
            active_win = app.activeWindow()
            if (
                active_win is not None
                and _is_valid_qobject(active_win)
                and active_win.isVisible()
                and not active_win.isMinimized()
                and active_win is not win
                and getattr(active_win, "window", lambda: None)() is not win
                and not _is_own_overlay_window(target_view, active_win)
                and not _is_own_popup_menu(target_view, active_win)
            ):
                return True
    except Exception:
        return True
    return False


def _clipped_view_local_rect(target_view: QWidget, local_rect: QRect | QRectF) -> QRect:
    if not _is_valid_qobject(target_view):
        return QRect()
    if isinstance(local_rect, QRectF):
        local_rect = local_rect.toRect()
    clipped = local_rect.intersected(target_view.rect())
    try:
        vis_reg = target_view.visibleRegion()
        if not vis_reg.isEmpty():
            clipped = clipped.intersected(vis_reg.boundingRect())
        win = target_view.window()
        if _is_valid_qobject(win) and win is not target_view:
            win_top_left_in_view = target_view.mapFromGlobal(win.mapToGlobal(QPoint(0, 0)))
            win_rect_in_view = QRect(win_top_left_in_view, win.size())
            clipped = clipped.intersected(win_rect_in_view)
    except Exception:
        pass
    return clipped


class _PreviewOverlayHost(QWidget):
    """Single OS-level overlay container hosting preview overlay children."""

    def __init__(self, target_view):
        super().__init__(None, Qt.FramelessWindowHint | Qt.Tool | Qt.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WA_NoSystemBackground, True)
        self.setAttribute(Qt.WA_StyledBackground, False)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.setFocusPolicy(Qt.NoFocus)
        self._target_view = target_view
        self._main_window = None
        self._embedded = False
        self._suppressed = False
        self._children: list[QWidget] = []
        self._clipped_origin = QPoint(0, 0)
        self._event_filters_installed = False
        self.hide()

    def attach_child(self, child: QWidget):
        if child is not None and not any(c is child for c in self._children):
            self._children.append(child)
            child.installEventFilter(self)

    def set_embedded(self, parent_view: QWidget):
        self._embedded = True
        self._target_view = parent_view
        self.setParent(parent_view, Qt.Widget)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_NoSystemBackground, True)
        self.setFocusPolicy(Qt.NoFocus)
        self.update_visibility_and_input(sync_geometry=True)

    def is_embedded(self) -> bool:
        return bool(self._embedded)

    def clipped_origin(self) -> QPoint:
        return QPoint(self._clipped_origin)

    def set_suppressed(self, suppressed: bool):
        self._suppressed = bool(suppressed)
        if self._suppressed:
            self.hide()
        else:
            self.sync_to_view()

    def has_visible_child(self) -> bool:
        self._children = [c for c in self._children if _is_valid_qobject(c)]
        return any(not c.isHidden() for c in self._children)

    def has_editable_child(self) -> bool:
        return any(
            _is_valid_qobject(c) and not c.isHidden() and bool(getattr(c, "_editable", False))
            for c in self._children
        )

    def _ensure_event_filters(self):
        if not _is_valid_qobject(self._target_view):
            return
        if not self._event_filters_installed:
            self._event_filters_installed = True
            try:
                self._target_view.installEventFilter(self)
            except Exception:
                pass
        win = self._target_view.window()
        if win is not self._main_window:
            if _is_valid_qobject(self._main_window):
                try:
                    self._main_window.removeEventFilter(self)
                except Exception:
                    pass
            self._main_window = win
            if _is_valid_qobject(win):
                try:
                    win.removeEventFilter(self)
                    win.installEventFilter(self)
                except Exception:
                    pass

    def update_visibility_and_input(self, *, sync_geometry: bool = True) -> bool:
        want_transparent = not self.has_editable_child()
        if self.testAttribute(Qt.WA_TransparentForMouseEvents) != want_transparent:
            self.setAttribute(Qt.WA_TransparentForMouseEvents, want_transparent)
        if (
            self._suppressed
            or not _is_valid_qobject(self._target_view)
            or _should_suppress_overlay(self._target_view)
            or not self.has_visible_child()
        ):
            if self.isVisible():
                self.hide()
            return False
        if sync_geometry:
            clipped_rect = _clipped_view_local_rect(self._target_view, self._target_view.rect())
            if clipped_rect.width() <= 2 or clipped_rect.height() <= 2:
                if self.isVisible():
                    self.hide()
                return False
            self._clipped_origin = clipped_rect.topLeft()
            target_geom = (
                clipped_rect
                if self._embedded
                else QRect(self._target_view.mapToGlobal(clipped_rect.topLeft()), clipped_rect.size())
            )
            if self.geometry() != target_geom:
                self.setGeometry(target_geom)
        was_visible = self.isVisible()
        if not was_visible:
            self.show()
        if self._embedded or not was_visible:
            self.raise_()
        return True

    def sync_to_view(self) -> bool:
        if not _is_valid_qobject(self._target_view):
            self.hide()
            return False
        self._ensure_event_filters()
        if self._suppressed or _should_suppress_overlay(self._target_view):
            self.hide()
            return False
        clipped_rect = _clipped_view_local_rect(self._target_view, self._target_view.rect())
        if clipped_rect.width() <= 2 or clipped_rect.height() <= 2:
            self.hide()
            return False
        self._clipped_origin = clipped_rect.topLeft()
        target_geom = (
            clipped_rect
            if self._embedded
            else QRect(self._target_view.mapToGlobal(clipped_rect.topLeft()), clipped_rect.size())
        )
        if self.geometry() != target_geom:
            self.setGeometry(target_geom)
        return self.update_visibility_and_input(sync_geometry=False)

    def _suspend_hosted_children(self):
        text_overlay = (
            getattr(self._target_view, "text_overlay", None)
            if _is_valid_qobject(self._target_view)
            else None
        )
        for child in self._children:
            if not _is_valid_qobject(child):
                continue
            if hasattr(child, "_suspended"):
                child._suspended = True
            if child is text_overlay:
                child._suppressed = True

    def paintEvent(self, event):
        if self._embedded:
            return
        painter = QPainter(self)
        painter.setCompositionMode(QPainter.CompositionMode_Source)
        painter.fillRect(event.rect(), QColor(0, 0, 0, 0))

    def eventFilter(self, watched, event):
        if not _is_valid_qobject(self):
            return False
        try:
            if any(c is watched for c in self._children):
                if event.type() in (QEvent.ShowToParent, QEvent.HideToParent):
                    self.update_visibility_and_input(sync_geometry=True)
                return False
            if not _is_valid_qobject(self._target_view):
                self.hide()
                return False
            event_type = event.type()
            if watched is self._target_view:
                if event_type in (QEvent.Move, QEvent.Resize, QEvent.Show):
                    self.sync_to_view()
                elif event_type == QEvent.Hide:
                    self.hide()
            elif watched is self._main_window:
                if event_type in (QEvent.Move, QEvent.Resize, QEvent.Show):
                    self.sync_to_view()
                elif event_type == QEvent.Hide:
                    self._suspend_hosted_children()
                    self.hide()
                elif event_type == QEvent.WindowStateChange:
                    if bool(self._main_window.windowState() & Qt.WindowMinimized):
                        self._suspend_hosted_children()
                        self.hide()
                    else:
                        QTimer.singleShot(
                            0,
                            lambda: self._target_view._restore_subtitle_overlay()
                            if _is_valid_qobject(self._target_view)
                            else None,
                        )
                elif event_type in (QEvent.WindowDeactivate, getattr(QEvent.Type, "WindowBlocked", None)):
                    active_win = QApplication.activeWindow()
                    if (
                        (event_type == QEvent.WindowDeactivate and active_win is watched)
                        or _is_own_overlay_window(self._target_view, active_win)
                        or _is_own_popup_menu(self._target_view, active_win)
                        or _is_own_popup_menu(self._target_view, QApplication.activePopupWidget())
                    ):
                        return False
                    self._suspend_hosted_children()
                    self.hide()
                elif event_type == QEvent.WindowActivate:
                    QTimer.singleShot(
                        0,
                        lambda: self._target_view._restore_subtitle_overlay()
                        if _is_valid_qobject(self._target_view)
                        else None,
                    )
        except (RuntimeError, ReferenceError):
            return False
        return False


def _overlay_host_for(widget) -> _PreviewOverlayHost | None:
    try:
        parent = widget.parentWidget()
    except (RuntimeError, ReferenceError):
        return None
    return parent if isinstance(parent, _PreviewOverlayHost) else None


def _draw_layer_badge(painter: QPainter, rect: QRectF, label: str, accent_color: QColor, active: bool = False, *, above: bool = False) -> None:
    if not label or rect.width() < 24 or rect.height() < 16:
        return
    painter.save()
    font = QFont("Segoe UI", 8)
    font.setBold(True)
    painter.setFont(font)
    fm = painter.fontMetrics()
    text_w = fm.horizontalAdvance(label) if hasattr(fm, "horizontalAdvance") else fm.boundingRect(label).width()
    badge_h = 16.0
    badge_w = min(float(rect.width() - 4.0), float(text_w + 12.0))
    bx = float(rect.left() + 3.0)
    if above and float(rect.top()) >= 22.0:
        # Place the badge just outside the top edge so it never covers text.
        by = float(rect.top() - badge_h - 3.0)
    else:
        by = float(rect.top() + 3.0)
    badge_rect = QRectF(bx, by, max(16.0, badge_w), badge_h)
    bg = QColor(accent_color.red(), accent_color.green(), accent_color.blue(), 230 if active else 175)
    painter.setPen(Qt.NoPen)
    painter.setBrush(bg)
    painter.drawRoundedRect(badge_rect, 4.0, 4.0)
    painter.setPen(QColor(8, 18, 28, 245))
    painter.drawText(badge_rect, int(Qt.AlignCenter | Qt.TextSingleLine), label)
    painter.restore()


class _SubtitleOverlayWidget(QWidget):
    """A real-time overlay widget for MpvVideoView."""
    positionDragStarted = Signal()
    positionDragFinished = Signal(int, int)

    # Match the ASS export row spacing in app.video_processor.
    LINE_HEIGHT_FACTOR = 1.40
    # Space for glyph ascenders/descenders and the subtitle outline. The
    # positioning code lets this invisible safety margin extend past the
    # canvas edge, so visible text can still sit flush with the video.
    VERTICAL_PADDING = 6

    def __init__(self, parent=None):
        window_flags = Qt.Widget if parent is not None else (
            Qt.FramelessWindowHint | Qt.Tool | Qt.WindowDoesNotAcceptFocus
        )
        super().__init__(parent, window_flags)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_NoSystemBackground, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setMouseTracking(False)
        self.current_text = ""
        self.current_lines: list[str] = []
        self.render_text = True
        self.font_name = "Segoe UI"
        self.font_size = 20
        self.font_color = QColor(255, 255, 255)
        self.outline_width = 2
        self.outline_color = QColor(0, 0, 0, 220)
        self.shadow_color = QColor(0, 0, 0, 180)
        self.shadow_depth = 0.0
        self.bold = True
        self.highlight_color = QColor("#FFD400")
        self.highlight_phrases: list[str] = []
        self.karaoke_word_index = -1
        self.animation_style = "static"
        self.animation_progress = 1.0
        self.alignment = "Bottom Center"
        self.background_box = False
        self.background_color = QColor(0, 0, 0, 170)
        self.single_line = False
        self.x_offset = 0
        self.bottom_offset = 30
        self.custom_position_enabled = False
        self.custom_x_percent = 50
        self.custom_y_percent = 86
        self.W, self.H = 640, 48
        self._offset_x = 0.0
        self._offset_y = 0.0
        self._snap_x = False
        self._snap_y = False
        self._canvas_size = QSize(0, 0)
        self._drag_active = False
        self._drag_x_pct: float | None = None
        self._drag_y_pct: float | None = None
        self._editable = False
        self._suppressed = False
        self._drag_grab_offset = QPointF()
        self._target_view = None if isinstance(parent, _PreviewOverlayHost) else parent
        self.setMouseTracking(True)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.setCursor(Qt.ArrowCursor)
        self.hide()

    def attach_to_view(self, view: QWidget):
        if self._target_view is not None and _is_valid_qobject(self._target_view):
            try:
                self._target_view.destroyed.disconnect(self._on_target_view_destroyed)
            except Exception:
                pass
        self._target_view = view
        if view and hasattr(view, "destroyed"):
            try:
                view.destroyed.connect(self._on_target_view_destroyed)
            except Exception:
                pass

    def _on_target_view_destroyed(self):
        self._target_view = None
        self.hide()

    def set_editable(self, editable: bool):
        """Allow moving this subtitle layer only for a selected TS segment."""
        self._editable = bool(editable)
        if not self._editable:
            self._drag_active = False
        self.setAttribute(Qt.WA_TransparentForMouseEvents, not self._editable)
        self.setCursor(Qt.OpenHandCursor if self._editable else Qt.ArrowCursor)
        if self._target_view is not None and hasattr(self._target_view, "_sync_overlay_stack_order"):
            self._target_view._sync_overlay_stack_order()
        host = _overlay_host_for(self)
        if host is not None:
            host.update_visibility_and_input(sync_geometry=False)

    def set_suppressed(self, suppressed: bool):
        """Temporarily keep this top-level overlay below modal dialogs."""
        self._suppressed = bool(suppressed)
        if self._suppressed:
            super().hide()

    def hideEvent(self, event):
        try:
            if self.mouseGrabber() is self:
                self.releaseMouse()
        except Exception:
            pass
        self._drag_active = False
        self._drag_x_pct = None
        self._drag_y_pct = None
        self._snap_x = False
        self._snap_y = False
        super().hideEvent(event)

    def show(self):
        # This is a top-level tool window so it can cover MPV's native
        # surface. Never let it be shown above an active modal dialog.
        modal = QApplication.activeModalWidget()
        if self._suppressed or (modal is not None and modal.isVisible()):
            return
        super().show()

    def is_top_level_overlay(self) -> bool:
        return self.parentWidget() is None

    def mousePressEvent(self, event):
        if not self._editable or event.button() != Qt.LeftButton:
            event.ignore()
            return
        self._drag_active = True
        self._drag_grab_offset = QPointF(event.position()) - QPointF(getattr(self, "_offset_x", 0.0), getattr(self, "_offset_y", 0.0))
        try:
            self.grabMouse()
        except Exception:
            pass
        self.setCursor(Qt.ClosedHandCursor)
        self.positionDragStarted.emit()
        event.accept()

    def mouseMoveEvent(self, event):
        if not self._drag_active:
            event.ignore()
            return
        view = self._target_view or self.parentWidget()
        if view is None or not hasattr(view, "get_preview_canvas_rect"):
            event.ignore()
            return
        from ui.utils.video_geometry import layer_bounds_rect as visible_video_rect
        canvas = visible_video_rect(view)
        if canvas.width() <= 0 or canvas.height() <= 0:
            event.ignore()
            return
        # The subtitle is a top-level overlay above MPV, not a child of the
        # preview widget. Convert through global coordinates to avoid Qt's
        # parent-hierarchy warning and get the correct canvas-relative point.
        pointer = view.mapFromGlobal(self.mapToGlobal(event.position().toPoint()))
        center_x = pointer.x() - self._drag_grab_offset.x() + float(self.W) / 2.0
        center_y = pointer.y() - self._drag_grab_offset.y() + float(self.H) / 2.0
        # The drag position represents the subtitle's anchor/centre, not the
        # outer edge of its (often wide) wrapping widget.  Constraining by
        # half the widget width limited wide subtitles to a narrow strip in
        # the middle of portrait previews.  Keep the anchor anywhere on the
        # full video canvas and let positioning use that same normalized
        # centre for preview and export.
        center_x = max(canvas.left(), min(center_x, canvas.right()))
        center_y = max(canvas.top(), min(center_y, canvas.bottom()))
        x_pct = (center_x - canvas.left()) * 100.0 / canvas.width()
        y_pct = (center_y - canvas.top()) * 100.0 / canvas.height()
        if abs(x_pct - 50.0) <= 1.8:
            x_pct = 50.0
            self._snap_x = True
        else:
            self._snap_x = False
        if abs(y_pct - 50.0) <= 1.8:
            y_pct = 50.0
            self._snap_y = True
        else:
            self._snap_y = False
        self._drag_x_pct = max(0.0, min(100.0, float(x_pct)))
        self._drag_y_pct = max(0.0, min(100.0, float(y_pct)))
        x_percent = int(round(self._drag_x_pct))
        y_percent = int(round(self._drag_y_pct))
        self.custom_position_enabled = True
        self.custom_x_percent = x_percent
        self.custom_y_percent = y_percent
        view.reposition_subtitle()
        event.accept()

    def mouseReleaseEvent(self, event):
        if self._drag_active and event.button() == Qt.LeftButton:
            try:
                if self.mouseGrabber() is self:
                    self.releaseMouse()
            except Exception:
                pass
            self._drag_active = False
            self._drag_x_pct = None
            self._drag_y_pct = None
            self._snap_x = False
            self._snap_y = False
            self.setCursor(Qt.OpenHandCursor)
            self.update()
            self.positionDragFinished.emit(self.custom_x_percent, self.custom_y_percent)
            event.accept()
            return
        event.ignore()

    def sync_to_view(self):
        host = _overlay_host_for(self)
        if host is not None:
            if not _is_valid_qobject(self._target_view):
                self.hide()
                return
            if _should_suppress_overlay(self._target_view):
                self.hide()
                host.sync_to_view()
                return
            host.sync_to_view()
            return
        if not self.is_top_level_overlay() or self._target_view is None:
            return
        # Position is set by MpvVideoView.reposition_subtitle(). This keeps
        # a top-level overlay above MPV's native child window.
        self.raise_()

    def set_text(self, text):
        # Keep explicit subtitle line breaks as individual rows. ASS renders
        # each row independently, including its background box.
        new_lines = [line for line in str(text or "").splitlines() if line] or ([] if not text else [str(text)])
        if self.current_lines != new_lines or self.current_text != text:
            self.current_text = text
            self.current_lines = new_lines
            self._update_height()
            self.update()

    def set_lines(self, lines):
        """Set multiple subtitle lines (e.g. when two segments overlap).
        Each line is drawn on its own row, stacked vertically.
        """
        cleaned = [str(line or "").strip() for line in (lines or []) if str(line or "").strip()]
        joined = "\n".join(cleaned)
        if self.current_lines != cleaned or self.current_text != joined:
            self.current_lines = cleaned
            self.current_text = joined
            self._update_height()
            self.update()

    def _update_height(self):
        new_h = max(24, sum(self._line_layout_heights()) + self.VERTICAL_PADDING * 2)
        if new_h != self.H:
            self.H = new_h
            self.update()

    def set_text_rendering(self, enabled: bool):
        """Keep this widget as a draggable hit target without painting text."""
        enabled = bool(enabled)
        # Rendering updates happen continuously during playback. They must
        # not change whether the layer captures input; that is controlled
        # solely by the selected timeline segment.
        self.setAttribute(Qt.WA_TransparentForMouseEvents, not self._editable)
        if self.render_text != enabled:
            self.render_text = enabled
            self.update()

    def _line_layout_heights(self) -> list[int]:
        """Return the rendered height of each subtitle entry after wrapping."""
        font = QFont(self.font_name)
        font.setPixelSize(max(1, int(self.font_size)))
        font.setBold(self.bold)
        metrics = QFontMetrics(font)
        fallback = max(24, int(self.font_size * self.LINE_HEIGHT_FACTOR))
        flags = int(Qt.AlignCenter | Qt.TextWordWrap)
        width = max(1, int(self.W))
        entries = self.current_lines or [""]
        heights = []
        for text in entries:
            bounds = metrics.boundingRect(QRect(0, 0, width, 100000), flags, text)
            heights.append(max(fallback, int(bounds.height())))
        return heights

    def set_style(self, font_name, font_size, font_color, outline_width=2, outline_color=None,
                  background_box=None, background_color=None, single_line=None, bold=None,
                  shadow_color=None, shadow_depth=None):
        self.font_name = font_name
        self.font_size = font_size
        self.font_color = font_color
        self.outline_width = max(0, float(outline_width))
        self.outline_color = outline_color or QColor(0, 0, 0, 220)
        if bold is not None:
            self.bold = bool(bold)
        if shadow_color is not None:
            self.shadow_color = QColor(shadow_color)
        if shadow_depth is not None:
            self.shadow_depth = max(0.0, float(shadow_depth))
        if background_box is not None:
            self.background_box = bool(background_box)
        if background_color is not None:
            self.background_color = background_color
        if single_line is not None:
            self.single_line = bool(single_line)
        self.H = max(24, sum(self._line_layout_heights()) + self.VERTICAL_PADDING * 2)
        self.update()

    def set_effects(self, *, highlight_color=None, highlight_phrases=None,
                    karaoke_word_index=-1,
                    animation_style="Static", animation_progress=1.0, animation_opacity=None):
        """Apply cue-specific TikTok/highlight effects to the live layer."""
        next_color = QColor(highlight_color or "#FFD400")
        next_phrases = [str(value).strip() for value in (highlight_phrases or []) if str(value).strip()]
        next_word_index = int(karaoke_word_index)
        next_animation = str(animation_style or "Static").strip().lower()
        next_progress = max(0.0, min(1.0, float(animation_progress)))
        changed = (
            self.highlight_color != next_color
            or self.highlight_phrases != next_phrases
            or self.karaoke_word_index != next_word_index
            or self.animation_style != next_animation
            or abs(self.animation_progress - next_progress) > 0.0001
            or getattr(self, "animation_opacity", None) != animation_opacity
        )
        if not changed:
            return
        self.highlight_color = next_color
        self.highlight_phrases = next_phrases
        self.karaoke_word_index = next_word_index
        self.animation_style = next_animation
        self.animation_progress = next_progress
        self.animation_opacity = animation_opacity
        self.update()

    def _visible_lines(self) -> list[str]:
        if self.animation_style != "typewriter":
            return self.current_lines
        remaining = int(math.ceil(sum(len(line) for line in self.current_lines) * self.animation_progress))
        visible = []
        for line in self.current_lines:
            visible.append(line[:max(0, remaining)])
            remaining -= len(line)
        return visible

    def _highlight_spans(self, text: str) -> list[tuple[int, int]]:
        spans: list[tuple[int, int]] = []
        lowered = text.lower()
        for phrase in self.highlight_phrases:
            needle = phrase.lower()
            start = 0
            while needle:
                index = lowered.find(needle, start)
                if index < 0:
                    break
                spans.append((index, index + len(needle)))
                start = index + len(needle)
        words = list(re.finditer(r"\S+", text))
        if self.karaoke_word_index >= 0 and words:
            word = words[min(self.karaoke_word_index, len(words) - 1)]
            spans.append((word.start(), word.end()))
        return spans

    def _draw_colored_text(self, painter, text: str, line_rect: QRectF, spans):
        """Draw wrapped tokens with TikTok keyword/karaoke colours."""
        metrics = QFontMetrics(painter.font())
        tokens = list(re.finditer(r"\S+\s*", text))
        rows, row_widths = [[]], [0.0]
        for token in tokens:
            token_width = float(metrics.horizontalAdvance(token.group()))
            if rows[-1] and row_widths[-1] + token_width > line_rect.width():
                rows.append([])
                row_widths.append(0.0)
            rows[-1].append((token, token_width))
            row_widths[-1] += token_width
        line_height = max(metrics.height(), int(self.font_size * self.LINE_HEIGHT_FACTOR))
        baseline = line_rect.y() + max(metrics.ascent(), (line_rect.height() - len(rows) * line_height) / 2.0 + metrics.ascent())
        for row, row_width in zip(rows, row_widths):
            x = line_rect.x() + (line_rect.width() - row_width) / 2.0
            for token, token_width in row:
                token_text = token.group()
                highlighted = any(start < token.end() and end > token.start() for start, end in spans)
                if self.shadow_depth > 0:
                    painter.setPen(self.shadow_color)
                    painter.drawText(QPointF(x + self.shadow_depth, baseline + self.shadow_depth), token_text)
                if self.outline_width > 0:
                    w = max(1.0, self.outline_width)
                    painter.setPen(self.outline_color)
                    for dx, dy in ((-w, 0), (w, 0), (0, -w), (0, w), (-w*.7, -w*.7), (w*.7, -w*.7), (-w*.7, w*.7), (w*.7, w*.7)):
                        painter.drawText(QPointF(x + dx, baseline + dy), token_text)
                painter.setPen(self.highlight_color if highlighted else self.font_color)
                painter.drawText(QPointF(x, baseline), token_text)
                x += token_width
            baseline += line_height

    def set_alignment(self, alignment: str):
        self.alignment = alignment or "Bottom Center"
        self.update()

    def set_positioning(self, *, x_offset=None, bottom_offset=None, custom_position_enabled=None, custom_x_percent=None, custom_y_percent=None):
        if x_offset is not None:
            self.x_offset = x_offset
        if bottom_offset is not None:
            self.bottom_offset = bottom_offset
        if custom_position_enabled is not None:
            self.custom_position_enabled = bool(custom_position_enabled)
        if custom_x_percent is not None:
            self.custom_x_percent = int(custom_x_percent)
        if custom_y_percent is not None:
            self.custom_y_percent = int(custom_y_percent)
        self.update()

    def set_layout_width(self, width: int):
        width = max(160, int(width))
        if width != self.W:
            self.W = width
            self._update_height()
            self.update()

    def paintEvent(self, event):
        if not self.render_text:
            # A fully transparent layered window can become click-through on
            # Windows. Paint an imperceptible alpha pixel across the target so
            # the subtitle remains draggable above MPV's native surface.
            painter = QPainter(self)
            painter.fillRect(self.rect(), QColor(0, 0, 0, 1))
            painter.end()
            return
        if not self.current_text and not self.current_lines and not self.isVisible():
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        if getattr(self, "_offset_x", 0.0) != 0.0 or getattr(self, "_offset_y", 0.0) != 0.0:
            painter.translate(self._offset_x, self._offset_y)
        rect = QRectF(0, 0, float(self.W), float(self.H))
        if self._editable:
            painter.fillRect(rect, QColor(255, 255, 255, 2))

        if not self.current_lines:
            return

        visible_lines = self._visible_lines()
        progress = self.animation_progress
        if self.animation_style == "fade in":
            painter.setOpacity(progress)
        elif self.animation_style == "fade out":
            painter.setOpacity(1.0 - progress)
        elif self.animation_style == "pop in":
            scale = 1.18 - 0.18 * progress
            painter.translate(rect.center())
            painter.scale(scale, scale)
            painter.translate(-rect.center())
        elif self.animation_style == "pulse":
            scale = 1.0 + 0.05 * math.sin(progress * math.pi)
            painter.translate(rect.center())
            painter.scale(scale, scale)
            painter.translate(-rect.center())
        elif self.animation_style == "slide up":
            painter.translate(0, (1.0 - progress) * max(8.0, self.font_size * 0.8))
        if getattr(self, "animation_opacity", None) is not None:
            painter.setOpacity(self.animation_opacity)

        painter.setPen(self.font_color)
        font = QFont(self.font_name)
        font.setPixelSize(max(1, int(self.font_size)))
        font.setBold(self.bold)
        painter.setFont(font)
        wrap_flags = Qt.AlignCenter | Qt.TextWordWrap
        line_heights = self._line_layout_heights()
        has_colored_effects = any(self._highlight_spans(line) for line in visible_lines)

        line_rects: list[QRectF] = []
        if len(visible_lines) == 1:
            line_rects = [QRectF(
                rect.x(), self.VERTICAL_PADDING, rect.width(), line_heights[0],
            )]
        else:
            y = float(self.VERTICAL_PADDING)
            for line_height in line_heights:
                line_rects.append(QRectF(rect.x(), y, rect.width(), line_height))
                y += line_height

        if self.background_box:
            painter.setPen(Qt.NoPen)
            box_color = QColor(self.background_color)
            if self.animation_style == "background appear" and getattr(self, "animation_opacity", None) is None:
                box_color.setAlpha(int(round(box_color.alpha() * progress)))
            painter.setBrush(box_color)
            metrics = painter.fontMetrics()
            # libass uses the BorderStyle=3 outline size as the box padding.
            # The old fixed 18px padding made the live box much wider than
            # the exported result.
            box_pad_x = max(2, int(round(max(2.0, self.outline_width))))
            box_pad_y = max(1, int(round(max(1.0, self.outline_width * 0.5))))
            max_width = max((metrics.boundingRect(line).width() for line in visible_lines), default=0)
            if max_width and line_rects:
                block_top = line_rects[0].top()
                block_bottom = line_rects[-1].bottom()
                text_rect = QRect(
                    int(round(rect.center().x() - max_width / 2.0)),
                    int(round(block_top)),
                    max_width,
                    max(1, int(round(block_bottom - block_top))),
                ).adjusted(-box_pad_x, -box_pad_y, box_pad_x, box_pad_y)
                painter.drawRect(QRectF(text_rect))

        if self.shadow_depth > 0 and not has_colored_effects:
            painter.setPen(self.shadow_color)
            for line_text, line_rect in zip(visible_lines, line_rects):
                painter.drawText(line_rect.translated(self.shadow_depth, self.shadow_depth), int(wrap_flags), line_text)

        if self.outline_width > 0 and not has_colored_effects:
            w = max(1.0, self.outline_width)
            offsets = [
                (-w, 0), (w, 0), (0, -w), (0, w),
                (-w*0.7, -w*0.7), (w*0.7, -w*0.7),
                (-w*0.7, w*0.7), (w*0.7, w*0.7)
            ]
            painter.setPen(self.outline_color)
            for line_text, line_rect in zip(visible_lines, line_rects):
                for dx, dy in offsets:
                    painter.drawText(line_rect.translated(dx, dy), int(wrap_flags), line_text)

        for line_text, line_rect in zip(visible_lines, line_rects):
            spans = self._highlight_spans(line_text)
            if spans:
                self._draw_colored_text(painter, line_text, line_rect, spans)
            else:
                painter.setPen(self.font_color)
                painter.drawText(line_rect, int(wrap_flags), line_text)

        if self._editable and visible_lines:
            painter.save()
            painter.setPen(QPen(QColor("#6ee7d6"), 1, Qt.DashLine))
            painter.setBrush(Qt.NoBrush)
            if line_rects:
                fm = painter.fontMetrics()
                get_adv = getattr(fm, "horizontalAdvance", None)
                if callable(get_adv):
                    max_line_w = max((get_adv(line) for line in visible_lines), default=0)
                else:
                    max_line_w = max((fm.boundingRect(line).width() for line in visible_lines), default=0)
                cx = rect.center().x()
                block_top = line_rects[0].top()
                block_bottom = line_rects[-1].bottom()
                text_rect = QRectF(
                    cx - max_line_w / 2.0,
                    block_top,
                    float(max_line_w),
                    max(1.0, block_bottom - block_top),
                ).adjusted(-8, -4, 8, 4).intersected(rect)
                painter.drawRect(text_rect)
                target_box_rect = text_rect
            else:
                target_box_rect = rect.adjusted(1, 1, -1, -1)
                painter.drawRect(target_box_rect)
            _draw_layer_badge(painter, target_box_rect, "Subtitle", QColor("#6ee7d6"), active=True)
            painter.restore()

        if self._drag_active and (self._snap_x or self._snap_y):
            painter.save()
            painter.setPen(QPen(QColor("#6ee7d6"), 1, Qt.DashLine))
            if self._snap_x:
                cx = rect.center().x()
                painter.drawLine(QPointF(cx, -10000), QPointF(cx, 10000))
            if self._snap_y:
                cy = rect.center().y()
                painter.drawLine(QPointF(-10000, cy), QPointF(10000, cy))
            painter.restore()




class _BlurRegionOverlayWindow(QWidget):
    BADGE_LABEL = "Blur"
    HANDLE_SIZE = 12
    MIN_WIDTH = HANDLE_SIZE * 2
    MIN_HEIGHT = HANDLE_SIZE * 2
    BLUR_COLOR = QColor(110, 231, 214)
    # Kept as a compatibility alias for region-placement code. Blur is a
    # single effect, so every entry deliberately resolves to one colour.
    COLORS = [BLUR_COLOR] * 5

    def __init__(self, on_region_changed=None, on_edit_finished=None, parent=None, on_edit_started=None):
        window_flags = Qt.Widget if parent is not None else (
            Qt.FramelessWindowHint | Qt.Tool | Qt.WindowDoesNotAcceptFocus
        )
        super().__init__(parent, window_flags)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_NoSystemBackground, True)
        if parent is None:
            self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setFocusPolicy(Qt.NoFocus)
        self.setMouseTracking(True)
        self._regions: list[QRectF] = []
        self._active_index = -1
        self._drag_index = -1
        self._drag_mode = ""
        self._drag_offset = QPointF()
        self._rect_on_press = QRectF()
        self._press_pos = QPointF()
        self._snap_x = False
        self._snap_y = False
        self._offset_x = 0.0
        self._offset_y = 0.0
        self._editable = False
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self._logical_visible = True
        self._in_review_mode = False
        self._target_view = None
        self._main_window = None
        self._suspended = False
        self._on_region_changed = on_region_changed
        self._on_edit_finished = on_edit_finished
        self._on_edit_started = on_edit_started
        self.hide()

    def set_logical_visible(self, visible: bool):
        self._logical_visible = bool(visible)
        self.sync_to_view()
        self.update()

    def set_review_mode(self, in_review: bool):
        self._in_review_mode = bool(in_review)
        self.sync_to_view()
        self.update()

    def _should_show_overlay(self) -> bool:
        return bool(
            self._logical_visible
            and not self._in_review_mode
            and self._regions
        )

    def attach_to_view(self, view: QWidget):
        if self._target_view is not None and _is_valid_qobject(self._target_view):
            try:
                self._target_view.destroyed.disconnect(self._on_target_view_destroyed)
            except Exception:
                pass
        self._target_view = view
        if view:
            if hasattr(view, "destroyed"):
                try:
                    view.destroyed.connect(self._on_target_view_destroyed)
                except Exception:
                    pass
            if _overlay_host_for(self) is None and view.window():
                new_win = view.window()
                if self._main_window is not None and self._main_window is not new_win:
                    try:
                        self._main_window.removeEventFilter(self)
                    except Exception:
                        pass
                self._main_window = new_win
                try:
                    self._main_window.removeEventFilter(self)
                    self._main_window.installEventFilter(self)
                except Exception:
                    pass
        self.sync_to_view()

    def _on_target_view_destroyed(self):
        self._target_view = None
        self.hide()

    def set_editable(self, editable: bool):
        self._editable = bool(editable)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, not self._editable)
        self.setCursor(Qt.OpenHandCursor if self._editable else Qt.ArrowCursor)
        if self._should_show_overlay():
            self.sync_to_view()
        else:
            self.hide()
        self.update()
        host = _overlay_host_for(self)
        if host is not None:
            host.update_visibility_and_input(sync_geometry=False)
        if self._target_view is not None and hasattr(self._target_view, "_sync_overlay_stack_order"):
            self._target_view._sync_overlay_stack_order()

    def clear_region(self):
        self._drag_mode = ""
        self._drag_index = -1
        self._active_index = -1
        self._regions = []
        self._target_view = None
        if self._main_window is not None:
            try:
                self._main_window.removeEventFilter(self)
            except Exception:
                pass
            self._main_window = None
        self._suspended = False
        self.hide()
        self.update()

    def closeEvent(self, event):
        if self._main_window is not None:
            try:
                self._main_window.removeEventFilter(self)
            except Exception:
                pass
            self._main_window = None
        super().closeEvent(event)

    def has_region(self) -> bool:
        return bool(self._regions)

    def add_region(self, emit_change: bool = True):
        index = len(self._regions)
        offset = (index % len(self.COLORS)) * 0.055
        rect = QRectF(
            min(0.72, 0.25 + offset),
            min(0.72, 0.2 + offset),
            0.32,
            0.18,
        )
        self._regions.append(rect)
        self._active_index = len(self._regions) - 1
        if emit_change and callable(self._on_region_changed):
            self._on_region_changed()
        self.sync_to_view()
        self.update()

    def set_regions(self, regions):
        previous_active = self._active_index
        next_regions = []
        raw_regions = regions
        if isinstance(raw_regions, dict):
            raw_regions = [raw_regions]
        if isinstance(raw_regions, list):
            for region in raw_regions:
                if not isinstance(region, dict):
                    continue
                try:
                    x = max(0.0, min(1.0, float(region.get("x", 0.0))))
                    y = max(0.0, min(1.0, float(region.get("y", 0.0))))
                    width = max(0.0, min(1.0 - x, float(region.get("width", 0.0))))
                    height = max(0.0, min(1.0 - y, float(region.get("height", 0.0))))
                except (TypeError, ValueError):
                    continue
                if width > 0.0 and height > 0.0:
                    next_regions.append(QRectF(x, y, width, height))
        self._regions = next_regions
        self._active_index = (
            min(previous_active, len(self._regions) - 1)
            if previous_active >= 0 else len(self._regions) - 1
        )
        self._drag_index = -1
        self._drag_mode = ""
        self.sync_to_view()
        self.update()

    def sync_to_view(self):
        if not _is_valid_qobject(self._target_view):
            self.hide()
            return
        host = _overlay_host_for(self)
        if host is not None:
            if _should_suppress_overlay(self._target_view):
                self._suspended = True
                self.hide()
                host.sync_to_view()
                return
            self._suspended = False
            if not self._should_show_overlay():
                self.hide()
                return
            host.sync_to_view()
            target_rect = self._target_view.rect()
            clipped_rect = _clipped_view_local_rect(self._target_view, target_rect)
            if clipped_rect.width() <= 2 or clipped_rect.height() <= 2:
                self.hide()
                return
            self._offset_x = float(target_rect.left() - clipped_rect.left())
            self._offset_y = float(target_rect.top() - clipped_rect.top())
            local_geom = clipped_rect.translated(-host.clipped_origin())
            if self.geometry() != local_geom:
                self.setGeometry(local_geom)
            self.show()
            host.update_visibility_and_input(sync_geometry=False)
            self.update()
            return
        if _should_suppress_overlay(self._target_view):
            self.hide()
            return
        if (
            self._suspended
            or not self._target_view.isVisible()
            or not self._should_show_overlay()
        ):
            self.hide()
            return
        target_rect = self._target_view.rect()
        clipped_rect = _clipped_view_local_rect(self._target_view, target_rect)
        if clipped_rect.width() <= 2 or clipped_rect.height() <= 2:
            self.hide()
            return
        self._offset_x = float(target_rect.left() - clipped_rect.left())
        self._offset_y = float(target_rect.top() - clipped_rect.top())
        top_left = self._target_view.mapToGlobal(clipped_rect.topLeft())
        geometry = QRect(top_left, clipped_rect.size())
        if self.geometry() != geometry:
            self.setGeometry(geometry)
        self.show()
        if hasattr(self._target_view, "_sync_overlay_stack_order"):
            self._target_view._sync_overlay_stack_order()
        else:
            self.raise_()
        self.update()

    def _queue_sync_to_view(self):
        if not (self._should_show_overlay() and self._target_view and self._target_view.isVisible()):
            return
        QTimer.singleShot(0, lambda: self.sync_to_view() if _is_valid_qobject(self) else None)
        QTimer.singleShot(120, lambda: self.sync_to_view() if _is_valid_qobject(self) else None)

    def hideEvent(self, event):
        if not _is_valid_qobject(self):
            return
        if getattr(self, "mouseGrabber", None) and self.mouseGrabber() is self:
            try:
                self.releaseMouse()
            except Exception:
                pass
        try:
            super().hideEvent(event)
        except (RuntimeError, ReferenceError):
            pass

    def eventFilter(self, watched, event):
        if not _is_valid_qobject(self):
            return False
        try:
            if self._main_window is not None and watched is self._main_window:
                event_type = event.type()
                if event_type == QEvent.WindowDeactivate:
                    if (_is_own_overlay_window(self._target_view, QApplication.activeWindow())
                            or _is_own_popup_menu(self._target_view, QApplication.activeWindow())
                            or _is_own_popup_menu(self._target_view, QApplication.activePopupWidget())):
                        return False
                    self._suspended = True
                    if self.isVisible():
                        self.hide()
                elif event_type in (QEvent.WindowActivate, QEvent.WindowStateChange, getattr(QEvent, "ApplicationStateChange", None)):
                    self._suspended = False
                    if self._should_show_overlay() and not self._has_active_popup():
                        self._queue_sync_to_view()
        except (RuntimeError, ReferenceError):
            return False
        return False

    def _has_active_popup(self):
        from PySide6.QtWidgets import QApplication
        for widget in QApplication.topLevelWidgets():
            if widget.isModal() and widget.isVisible():
                return True
        return False

    def _source_display_rect(self) -> QRectF:
        """Preview-space rectangle occupied by the uncropped source video."""
        if self._target_view is not None:
            rect = self._target_view.get_video_content_rect()
            if rect.width() > 0 and rect.height() > 0:
                return QRectF(rect)
        return QRectF(0, 0, float(self.width()), float(self.height()))

    def _visible_canvas_rect(self) -> QRectF:
        """The selected output canvas actually visible in the preview."""
        if self._target_view is not None:
            if getattr(self._target_view, 'video_layout', None):
                from app.video_layout import geometry
                view = self._target_view
                canvas = view.get_preview_canvas_rect()
                getter = getattr(view, "_effective_display_dimensions", None)
                if callable(getter):
                    display_w, display_h = getter()
                else:
                    display_w = getattr(view, "video_source_width", 0)
                    display_h = getattr(view, "video_source_height", 0)
                slot, displayed = geometry(view.video_layout, canvas.width(), canvas.height(),
                    display_w, display_h, view.preview_scale_mode, view.get_preview_fill_focus())
                return QRectF(canvas.left()+slot[0], canvas.top()+slot[1], slot[2], slot[3])
            rect = self._target_view.get_preview_canvas_rect()
            if rect.width() > 0 and rect.height() > 0:
                return QRectF(rect)
        return QRectF(0, 0, float(self.width()), float(self.height()))

    def region_rect(self, index: int | None = None, *, clip=True) -> QRectF:
        """Map a source-normalized region into the visible output canvas.

        The source rect can extend beyond the canvas in Fill mode.  Preview
        interaction must use only the visible portion, matching the export
        source-to-canvas transform and the Text layer's canvas bounds.
        """
        if index is None:
            index = self._active_index
        if index < 0 or index >= len(self._regions):
            return QRectF()
        content_rect = self._source_display_rect()
        width = max(1.0, float(content_rect.width()))
        height = max(1.0, float(content_rect.height()))
        normalized_rect = self._regions[index]
        mapped = QRectF(
            content_rect.x() + normalized_rect.x() * width,
            content_rect.y() + normalized_rect.y() * height,
            normalized_rect.width() * width,
            normalized_rect.height() * height,
        )
        return mapped.intersected(self._visible_canvas_rect()) if clip else mapped

    def _set_region_rect(self, rect: QRectF, index: int | None = None):
        if index is None:
            index = self._active_index
        if index < 0 or index >= len(self._regions):
            return
        content_rect = self._source_display_rect()
        visible_rect = self._visible_canvas_rect()
        width = max(1.0, float(content_rect.width()))
        height = max(1.0, float(content_rect.height()))
        outside_source = getattr(self, "allow_outside_source", False)
        # Stored geometry remains source-normalized, but editing is bounded
        # by the output canvas. Blur and Mask also stay inside the visible
        # portion of the source (letterboxed/pillarboxed matte is excluded).
        if not outside_source:
            if visible_rect.width() > 0 and visible_rect.height() > 0:
                inter = content_rect.intersected(visible_rect)
                bounds = inter if inter.width() > 0 and inter.height() > 0 else content_rect
            else:
                bounds = content_rect
        else:
            bounds = visible_rect if visible_rect.width() > 0 and visible_rect.height() > 0 else content_rect
        bounded = QRectF(rect)
        min_width = min(float(self.MIN_WIDTH), max(1.0, bounds.width()))
        min_height = min(float(self.MIN_HEIGHT), max(1.0, bounds.height()))
        bounded.setWidth(max(min_width, bounded.width()))
        bounded.setHeight(max(min_height, bounded.height()))
        if bounded.width() > bounds.width():
            bounded.setWidth(bounds.width())
        if bounded.height() > bounds.height():
            bounded.setHeight(bounds.height())
        if bounded.left() < bounds.left():
            bounded.moveLeft(bounds.left())
        if bounded.top() < bounds.top():
            bounded.moveTop(bounds.top())
        if bounded.right() > bounds.right():
            bounded.moveRight(bounds.right())
        if bounded.bottom() > bounds.bottom():
            bounded.moveBottom(bounds.bottom())

        nx, ny = (bounded.x() - content_rect.x()) / width, (bounded.y() - content_rect.y()) / height
        nw, nh = bounded.width() / width, bounded.height() / height
        if not outside_source:
            nx = max(0.0, min(1.0, nx))
            ny = max(0.0, min(1.0, ny))
            nw = max(0.0, min(1.0 - nx, nw))
            nh = max(0.0, min(1.0 - ny, nh))
        self._regions[index] = QRectF(nx, ny, nw, nh)
        if callable(self._on_region_changed):
            self._on_region_changed()
        self.update()

    def _handle_rects(self, rect: QRectF) -> dict[str, QRectF]:
        s = float(self.HANDLE_SIZE)
        half = s / 2.0
        points = {
            "top_left": rect.topLeft(),
            "top_right": rect.topRight(),
            "bottom_left": rect.bottomLeft(),
            "bottom_right": rect.bottomRight(),
        }
        return {
            key: QRectF(point.x() - half, point.y() - half, s, s)
            for key, point in points.items()
        }

    def _hit_test(self, pos: QPointF) -> tuple[int, str]:
        index = self._active_index
        if index < 0 or index >= len(self._regions):
            return -1, ""
        rect = self.region_rect(index)
        if rect.width() <= 0 or rect.height() <= 0:
            return -1, ""
        for handle_name, handle_rect in self._handle_rects(rect).items():
            if handle_rect.contains(pos):
                return index, handle_name
        if rect.contains(pos):
            return index, "move"
        return -1, ""

    def set_active_index(self, index: int):
        if self._regions:
            self._active_index = max(0, min(int(index), len(self._regions) - 1))
            self.update()

    def mousePressEvent(self, event):
        if not self._editable or event.button() != Qt.LeftButton:
            event.ignore()
            return
        pos = QPointF(event.position()) - QPointF(getattr(self, "_offset_x", 0.0), getattr(self, "_offset_y", 0.0))
        hit_index, hit_mode = self._hit_test(pos)
        self._drag_index = hit_index
        self._active_index = hit_index
        self._drag_mode = hit_mode
        self._rect_on_press = QRectF(self.region_rect(hit_index))
        self._press_pos = QPointF(pos)
        if self._drag_mode == "move":
            self._drag_offset = pos - self._rect_on_press.topLeft()
            self.setCursor(Qt.ClosedHandCursor)
        elif self._drag_mode:
            self.setCursor(Qt.SizeAllCursor)
        if self._drag_mode:
            # Keep receiving the drag even when the pointer crosses a
            # narrow region edge or a native MPV child window boundary.
            self.grabMouse()
            if callable(self._on_edit_started):
                self._on_edit_started()
        event.accept()

    def mouseMoveEvent(self, event):
        pos = QPointF(event.position()) - QPointF(getattr(self, "_offset_x", 0.0), getattr(self, "_offset_y", 0.0))
        if not self._editable:
            event.ignore()
            return

        if not self._drag_mode:
            hit_index, hit = self._hit_test(pos)
            if hit_index >= 0:
                self._active_index = hit_index
            if hit == "move":
                self.setCursor(Qt.OpenHandCursor)
            elif hit:
                self.setCursor(Qt.SizeAllCursor)
            else:
                self.setCursor(Qt.ArrowCursor)
            event.accept()
            return

        rect = QRectF(self._rect_on_press)
        if self._drag_mode == "move":
            rect.moveTopLeft(pos - self._drag_offset)
            visible_rect = self._visible_canvas_rect()
            if visible_rect.width() > 0 and visible_rect.height() > 0:
                cx = (rect.center().x() - visible_rect.left()) / visible_rect.width()
                cy = (rect.center().y() - visible_rect.top()) / visible_rect.height()
                if abs(cx - 0.5) <= 0.02:
                    desired_center_x = visible_rect.left() + 0.5 * visible_rect.width()
                    rect.moveLeft(desired_center_x - rect.width() / 2.0)
                    self._snap_x = True
                else:
                    self._snap_x = False
                if abs(cy - 0.5) <= 0.02:
                    desired_center_y = visible_rect.top() + 0.5 * visible_rect.height()
                    rect.moveTop(desired_center_y - rect.height() / 2.0)
                    self._snap_y = True
                else:
                    self._snap_y = False
        else:
            self._snap_x = False
            self._snap_y = False
            delta = pos - self._press_pos
            if "left" in self._drag_mode:
                rect.setLeft(rect.left() + delta.x())
            if "right" in self._drag_mode:
                rect.setRight(rect.right() + delta.x())
            if "top" in self._drag_mode:
                rect.setTop(rect.top() + delta.y())
            if "bottom" in self._drag_mode:
                rect.setBottom(rect.bottom() + delta.y())
            if rect.width() < self.MIN_WIDTH:
                if "left" in self._drag_mode:
                    rect.setLeft(rect.right() - self.MIN_WIDTH)
                else:
                    rect.setRight(rect.left() + self.MIN_WIDTH)
            if rect.height() < self.MIN_HEIGHT:
                if "top" in self._drag_mode:
                    rect.setTop(rect.bottom() - self.MIN_HEIGHT)
                else:
                    rect.setBottom(rect.top() + self.MIN_HEIGHT)
        self._set_region_rect(rect, self._drag_index)
        event.accept()

    def mouseReleaseEvent(self, event):
        finished_drag = bool(self._drag_mode)
        self._drag_mode = ""
        self._drag_index = -1
        self._snap_x = False
        self._snap_y = False
        if self.mouseGrabber() is self:
            self.releaseMouse()
        if self._editable:
            self.setCursor(Qt.OpenHandCursor)
        self.update()
        if finished_drag and callable(self._on_edit_finished):
            self._on_edit_finished()
        event.accept()

    def paintEvent(self, event):
        if not self.isVisible():
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        if getattr(self, "_offset_x", 0.0) != 0.0 or getattr(self, "_offset_y", 0.0) != 0.0:
            painter.translate(self._offset_x, self._offset_y)
        if self._target_view is not None:
            # Match the native MPV surface: Fill crops to the selected
            # canvas, so editable overlay chrome must not paint into the
            # surrounding matte/frame.
            painter.setClipRect(self._target_view.get_preview_canvas_rect())
        # This is a translucent top-level overlay. Explicitly clear its
        # backing surface before repainting; otherwise stale pixels from a
        # prior active region can remain as dark rectangles in inactive
        # regions after the timeline selection changes.
        if self.parentWidget() is None:
            painter.setCompositionMode(QPainter.CompositionMode_Source)
            painter.fillRect(self.rect(), QColor(0, 0, 0, 0))
            painter.setCompositionMode(QPainter.CompositionMode_SourceOver)
        for index, _region in enumerate(self._regions):
            rect = self.region_rect(index)
            if rect.width() <= 0 or rect.height() <= 0:
                continue
            color = self.BLUR_COLOR
            is_active = bool(self._editable and index == self._active_index)
            if is_active:
                painter.setBrush(QColor(color.red(), color.green(), color.blue(), 24))
                painter.setPen(QPen(QColor(color.red(), color.green(), color.blue(), 235), 2, Qt.DashLine))
                painter.drawRect(rect)
                _draw_layer_badge(painter, rect, self.BADGE_LABEL, color, active=True)
                painter.setBrush(QColor(color.red(), color.green(), color.blue(), 235))
                painter.setPen(QPen(QColor(12, 24, 38, 220), 1))
                for handle_rect in self._handle_rects(rect).values():
                    painter.drawEllipse(handle_rect)

        if self._drag_mode == "move" and (getattr(self, "_snap_x", False) or getattr(self, "_snap_y", False)):
            visible_rect = self._visible_canvas_rect()
            painter.save()
            painter.setPen(QPen(QColor("#6ee7d6"), 1, Qt.DashLine))
            if self._snap_x:
                cx = visible_rect.left() + 0.5 * visible_rect.width()
                painter.drawLine(QPointF(cx, visible_rect.top()), QPointF(cx, visible_rect.bottom()))
            if self._snap_y:
                cy = visible_rect.top() + 0.5 * visible_rect.height()
                painter.drawLine(QPointF(visible_rect.left(), cy), QPointF(visible_rect.right(), cy))
            painter.restore()


class _LogoRegionOverlayWindow(_BlurRegionOverlayWindow):
    """Logo overlay that reuses the blur overlay's full structure.

    Inherits move, resize, and corner-handle dragging. Renders the logo
    image inside the rect; deletion is handled by the shared timeline
    Delete button.
    """

    BADGE_LABEL = "Logo"
    allow_outside_source = True

    def _visible_canvas_rect(self):
        if self._target_view is not None:
            from ui.utils.video_geometry import layer_bounds_rect
            return layer_bounds_rect(self._target_view)
        return super()._visible_canvas_rect()
    logoMoved = Signal(float, float, float, float)
    logoDeleted = Signal()
    logoEditFinished = Signal()

    def __init__(self, on_region_changed=None, on_edit_finished=None, parent=None, on_edit_started=None):
        super().__init__(
            on_region_changed=on_region_changed,
            on_edit_finished=on_edit_finished,
            parent=parent,
            on_edit_started=on_edit_started,
        )
        self._pixmap = None
        self._pixmap_cache: dict[tuple[str, int, int], QPixmap] = {}
        self._logo_items: list[dict] = []
        self._sync_timer = None
        self._opacity: float = 1.0
        self._rotation: float = 0.0
        self._logical_visible = True

    def set_logical_visible(self, visible: bool):
        self._logical_visible = bool(visible)
        if not self._logical_visible:
            self.hide()
        elif self._regions:
            self.sync_to_view()

    def set_editable(self, editable: bool):
        """Keep the logo image visible while hiding edit chrome when idle."""
        self._editable = bool(editable)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, not self._editable)
        self.setCursor(Qt.OpenHandCursor if self._editable else Qt.ArrowCursor)
        if self._regions and self._target_view and self._target_view.isVisible():
            self.sync_to_view()
            self.show()
        elif not self._regions:
            self.hide()
        self.update()
        host = _overlay_host_for(self)
        if host is not None:
            host.update_visibility_and_input(sync_geometry=False)
        if self._target_view is not None and hasattr(self._target_view, "_sync_overlay_stack_order"):
            self._target_view._sync_overlay_stack_order()

    def clear_region(self):
        if hasattr(self, "_sync_timer") and self._sync_timer is not None:
            try:
                self._sync_timer.stop()
            except Exception:
                pass
        if self._target_view is not None:
            try:
                self._target_view.removeEventFilter(self)
            except Exception:
                pass
        self._pixmap = None
        self._logo_items = []
        self._opacity = 1.0
        self._rotation = 0.0
        super().clear_region()

    def sync_to_view(self):
        """Keep the logo image positioned even when edit handles are hidden."""
        if not _is_valid_qobject(self._target_view):
            self.hide()
            return
        host = _overlay_host_for(self)
        if host is not None:
            if _should_suppress_overlay(self._target_view):
                self._suspended = True
                self.hide()
                host.sync_to_view()
                return
            self._suspended = False
            if not self._logical_visible or not self._regions:
                self.hide()
                return
            host.sync_to_view()
            target_rect = self._target_view.rect()
            clipped_rect = _clipped_view_local_rect(self._target_view, target_rect)
            if clipped_rect.width() <= 2 or clipped_rect.height() <= 2:
                self.hide()
                return
            self._offset_x = float(target_rect.left() - clipped_rect.left())
            self._offset_y = float(target_rect.top() - clipped_rect.top())
            local_geom = clipped_rect.translated(-host.clipped_origin())
            if self.geometry() != local_geom:
                self.setGeometry(local_geom)
            self.show()
            host.update_visibility_and_input(sync_geometry=False)
            self.update()
            return
        if _should_suppress_overlay(self._target_view):
            self.hide()
            return
        if (not self._logical_visible or self._suspended or not self._target_view.isVisible()
                or not self._regions):
            self.hide()
            return
        target_rect = self._target_view.rect()
        clipped_rect = _clipped_view_local_rect(self._target_view, target_rect)
        if clipped_rect.width() <= 2 or clipped_rect.height() <= 2:
            self.hide()
            return
        self._offset_x = float(target_rect.left() - clipped_rect.left())
        self._offset_y = float(target_rect.top() - clipped_rect.top())
        top_left = self._target_view.mapToGlobal(clipped_rect.topLeft())
        geometry = QRect(top_left, clipped_rect.size())
        if self.geometry() != geometry:
            self.setGeometry(geometry)
        self.show()
        if hasattr(self._target_view, "_sync_overlay_stack_order"):
            self._target_view._sync_overlay_stack_order()
        else:
            self.raise_()
        self.update()

    def attach_to_view(self, view: QWidget):
        super().attach_to_view(view)
        if _overlay_host_for(self) is not None:
            return
        if view is not None:
            try:
                view.installEventFilter(self)
            except Exception:
                pass
        if self._sync_timer is None:
            self._sync_timer = QTimer(self)
            self._sync_timer.setInterval(300)
            self._sync_timer.timeout.connect(self._on_sync_timer)
        if self.isVisible() and not self._sync_timer.isActive():
            self._sync_timer.start()

    def showEvent(self, event):
        if getattr(self, "_sync_timer", None) is not None and not self._sync_timer.isActive():
            self._sync_timer.start()
        super().showEvent(event)

    def hideEvent(self, event):
        if getattr(self, "_sync_timer", None) is not None and self._sync_timer.isActive():
            self._sync_timer.stop()
        super().hideEvent(event)

    def _on_sync_timer(self):
        if not _is_valid_qobject(self._target_view) or not self._target_view.isVisible():
            return
        if _should_suppress_overlay(self._target_view):
            self.hide()
            return
        target_rect = self._target_view.rect()
        clipped_rect = _clipped_view_local_rect(self._target_view, target_rect)
        if clipped_rect.width() <= 2 or clipped_rect.height() <= 2:
            self.hide()
            return
        self._offset_x = float(target_rect.left() - clipped_rect.left())
        self._offset_y = float(target_rect.top() - clipped_rect.top())
        top_left = self._target_view.mapToGlobal(clipped_rect.topLeft())
        new_geom = QRect(top_left, clipped_rect.size())
        if self.geometry() != new_geom:
            self.setGeometry(new_geom)

    def eventFilter(self, watched, event):
        try:
            import shiboken6
            if not shiboken6.isValid(self):
                return False
        except Exception:
            pass
        try:
            if self._target_view is not None and watched is self._target_view and event.type() in (
                QEvent.Resize, QEvent.Move,
            ):
                QTimer.singleShot(0, self, self.sync_to_view)
        except (RuntimeError, ReferenceError):
            return False
        return super().eventFilter(watched, event)

    def _load_cached_pixmap(self, path: str) -> QPixmap | None:
        if not path or not os.path.exists(path):
            return None
        try:
            st = os.stat(path)
            sig = (
                os.path.abspath(path),
                int(getattr(st, "st_mtime_ns", int(st.st_mtime * 1e9))),
                int(st.st_size),
            )
        except OSError:
            return None
        cached = self._pixmap_cache.get(sig)
        if cached is not None and not cached.isNull():
            return cached
        pix = QPixmap(path)
        if len(self._pixmap_cache) >= 32:
            self._pixmap_cache.pop(next(iter(self._pixmap_cache)))
        self._pixmap_cache[sig] = pix
        return pix

    def set_pixmap(self, path):
        self._pixmap = self._load_cached_pixmap(path)
        if 0 <= self._active_index < len(self._logo_items):
            self._logo_items[self._active_index]["pixmap"] = self._pixmap
        self.update()

    def set_opacity(self, opacity: float):
        self._opacity = max(0.0, min(1.0, float(opacity)))
        if 0 <= self._active_index < len(self._logo_items):
            self._logo_items[self._active_index]["opacity"] = self._opacity
        self.update()

    def get_opacity(self) -> float:
        return float(self._opacity)

    def set_rotation(self, rotation: float):
        self._rotation = float(rotation) % 360.0
        if 0 <= self._active_index < len(self._logo_items):
            self._logo_items[self._active_index]["rotation"] = self._rotation
        self.update()

    def get_rotation(self) -> float:
        return float(self._rotation)

    def set_logo_rect(self, x, y, w, h):
        if not self._regions:
            self._regions.append(QRectF(0.0, 0.0, 1.0, 1.0))
            self._active_index = 0
        self._regions[self._active_index] = QRectF(
            float(x), float(y), max(0.01, float(w)), max(0.01, float(h)),
        )
        self.update()

    def get_logo_rect(self):
        if not self._regions:
            return QRectF(0.0, 0.0, 0.0, 0.0)
        return QRectF(self._regions[self._active_index])

    def set_logo_positions(self, rects):
        if not rects or len(rects) != len(self._regions):
            return False
        changed = False
        for i, (x, y, w, h) in enumerate(rects):
            nx = float(x)
            ny = float(y)
            nw = max(0.01, float(w))
            nh = max(0.01, float(h))
            old = self._regions[i]
            if (
                abs(old.x() - nx) > 1e-5
                or abs(old.y() - ny) > 1e-5
                or abs(old.width() - nw) > 1e-5
                or abs(old.height() - nh) > 1e-5
            ):
                self._regions[i] = QRectF(nx, ny, nw, nh)
                changed = True
        if changed:
            self.update()
            return True
        return False

    def add_logo(self, x=0.1, y=0.1, w=0.2, h=0.2):
        self._regions = [QRectF(x, y, w, h)]
        self._active_index = 0

    def set_logos(self, logos, active_index: int = 0):
        """Display every L1 logo while making one layer editable."""
        regions, items = [], []
        for logo in logos or []:
            try:
                x = float(logo.get("x", 0.1))
                y = float(logo.get("y", 0.1))
                w = max(0.01, float(logo.get("width", 0.2)))
                h = max(0.01, float(logo.get("height", 0.2)))
                opacity = max(0.0, min(1.0, float(logo.get("opacity", 1.0))))
                rotation = float(logo.get("rotation", 0.0)) % 360.0
            except (AttributeError, TypeError, ValueError):
                continue
            path = str(logo.get("source", "") or "")
            regions.append({"x": x, "y": y, "width": w, "height": h})
            items.append({"pixmap": self._load_cached_pixmap(path),
                          "opacity": opacity, "rotation": rotation})
        super().set_regions(regions)
        self._regions = [QRectF(r["x"], r["y"], r["width"], r["height"]) for r in regions]
        self._logo_items = items
        if self._regions:
            self._active_index = max(0, min(int(active_index), len(self._regions) - 1))
            item = self._logo_items[self._active_index]
            self._pixmap = item["pixmap"]
            self._opacity = item["opacity"]
            self._rotation = item["rotation"]

    def _hit_test(self, pos: QPointF) -> tuple[int, str]:
        index = self._active_index
        if index < 0 or index >= len(self._regions):
            return -1, ""
        rect = self.region_rect(index)
        for handle_name, handle_rect in self._handle_rects(rect).items():
            if handle_rect.contains(pos):
                return index, handle_name
        return (index, "move") if rect.contains(pos) else (-1, "")

    def paintEvent(self, event):
        if not self.isVisible():
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        if getattr(self, "_offset_x", 0.0) != 0.0 or getattr(self, "_offset_y", 0.0) != 0.0:
            painter.translate(self._offset_x, self._offset_y)
        if self.parentWidget() is None:
            painter.setCompositionMode(QPainter.CompositionMode_Source)
            painter.fillRect(self.rect(), QColor(0, 0, 0, 0))
            painter.setCompositionMode(QPainter.CompositionMode_SourceOver)
        if self._target_view is not None:
            painter.setClipRect(self._target_view.get_preview_canvas_rect())
        for index, _region in enumerate(self._regions):
            # Use the unclipped rect so moving/rotated logos keep their true
            # aspect ratio while painter.setClipRect() cleanly crops overflow.
            draw_rect = self.region_rect(index, clip=False)
            if draw_rect.width() <= 0 or draw_rect.height() <= 0:
                continue
            # Apply opacity and rotation around the center of the logo.
            painter.save()
            item = self._logo_items[index] if index < len(self._logo_items) else {}
            opacity = float(item.get("opacity", self._opacity))
            rotation = float(item.get("rotation", self._rotation))
            pixmap = item.get("pixmap", self._pixmap)
            painter.setOpacity(opacity)
            cx = draw_rect.center().x()
            cy = draw_rect.center().y()
            painter.translate(cx, cy)
            painter.rotate(rotation)
            painter.translate(-cx, -cy)
            if pixmap is not None and not pixmap.isNull():
                painter.setRenderHint(QPainter.SmoothPixmapTransform, True)
                painter.drawPixmap(draw_rect, pixmap, pixmap.rect())
            # Reset transform/opacity before drawing chrome (handles and
            # border) so they remain axis-aligned and
            # fully opaque even when the logo is rotated or faded.
            painter.restore()
            is_active = bool(self._editable and index == self._active_index)
            if is_active:
                rect = self.region_rect(index)
                pen = QPen(QColor(110, 231, 214), 2, Qt.DashLine)
                painter.setPen(pen)
                painter.setBrush(Qt.NoBrush)
                painter.drawRect(rect)
                _draw_layer_badge(painter, rect, self.BADGE_LABEL, QColor(110, 231, 214), active=True)
                painter.setBrush(QColor(110, 231, 214))
                painter.setPen(QPen(QColor(12, 24, 38, 220), 1))
                for handle_rect in self._handle_rects(rect).values():
                    painter.drawEllipse(handle_rect)

        if self._drag_mode == "move" and (getattr(self, "_snap_x", False) or getattr(self, "_snap_y", False)):
            visible_rect = self._visible_canvas_rect()
            painter.save()
            painter.setPen(QPen(QColor("#6ee7d6"), 1, Qt.DashLine))
            if self._snap_x:
                cx = visible_rect.left() + 0.5 * visible_rect.width()
                painter.drawLine(QPointF(cx, visible_rect.top()), QPointF(cx, visible_rect.bottom()))
            if self._snap_y:
                cy = visible_rect.top() + 0.5 * visible_rect.height()
                painter.drawLine(QPointF(visible_rect.left(), cy), QPointF(visible_rect.right(), cy))
            painter.restore()
class _CropRegionOverlayWindow(_BlurRegionOverlayWindow):
    """Interactive crop box with dimmed outer scrim and rule-of-thirds guides."""

    BADGE_LABEL = "Crop"
    BLUR_COLOR = QColor(125, 211, 252)

    def paintEvent(self, event):
        if not self.isVisible() or not self._regions:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        if getattr(self, "_offset_x", 0.0) != 0.0 or getattr(self, "_offset_y", 0.0) != 0.0:
            painter.translate(self._offset_x, self._offset_y)
        canvas = self._target_view.get_preview_canvas_rect() if self._target_view is not None else QRectF(self.rect())
        if self._target_view is not None:
            painter.setClipRect(canvas)
        if self.parentWidget() is None:
            painter.setCompositionMode(QPainter.CompositionMode_Source)
            painter.fillRect(self.rect(), QColor(0, 0, 0, 0))
            painter.setCompositionMode(QPainter.CompositionMode_SourceOver)
        rect = self.region_rect(0)
        if rect.width() <= 0 or rect.height() <= 0:
            return
        from PySide6.QtGui import QPainterPath
        scrim = QPainterPath()
        scrim.setFillRule(Qt.OddEvenFill)
        scrim.addRect(QRectF(canvas))
        scrim.addRect(rect)
        painter.fillPath(scrim, QColor(0, 0, 0, 145))
        # Rule-of-thirds grid inside active crop rect.
        painter.setPen(QPen(QColor(255, 255, 255, 75), 1))
        for k in (1, 2):
            gx = rect.left() + rect.width() * (k / 3.0)
            gy = rect.top() + rect.height() * (k / 3.0)
            painter.drawLine(QPointF(gx, rect.top()), QPointF(gx, rect.bottom()))
            painter.drawLine(QPointF(rect.left(), gy), QPointF(rect.right(), gy))
        color = self.BLUR_COLOR
        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(color, 2))
        painter.drawRect(rect)
        _draw_layer_badge(painter, rect, self.BADGE_LABEL, color, active=True)
        painter.setBrush(QColor(255, 255, 255, 240))
        painter.setPen(QPen(QColor(12, 24, 38, 220), 1))
        for handle_rect in self._handle_rects(rect).values():
            painter.drawEllipse(handle_rect)


class _MaskRegionOverlayWindow(_BlurRegionOverlayWindow):
    """Mask overlay that reuses the blur overlay's full structure.

    Inherits move (drag the middle) and corner-resize. Deletion is handled
    by the shared timeline Delete button, matching the other layer types.
    Renders a single rectangular region with the active mask colour so the
    user can see what they are editing.

    The mask mpv filter itself never applies a blur between solid and
    pixelate modes — it draws a coloured rectangle (solid) or
    pixelates the cropped region (pixelate). The overlay here is only
    a UI affordance for the user to position the region.
    """

    BADGE_LABEL = "Mask"
    maskMoved = Signal(float, float, float, float)
    maskDeleted = Signal()
    maskEditFinished = Signal()

    # Mask overlay accent colour (used for the border + handles).
    ACCENT = QColor(201, 140, 90)  # M1 mask colour

    def __init__(self, on_region_changed=None, on_edit_finished=None, parent=None, on_edit_started=None):
        super().__init__(
            on_region_changed=on_region_changed,
            on_edit_finished=on_edit_finished,
            parent=parent,
            on_edit_started=on_edit_started,
        )
        self._fill_color = QColor(201, 140, 90)
        self._sync_timer = None
        self._mask_images = {}
        self._mask_fills = {}

    def _should_show_overlay(self):
        return super()._should_show_overlay() or bool(
            self._logical_visible and self._regions and (self._mask_images or self._mask_fills)
        )

    def clear_region(self):
        self._mask_images.clear()
        self._mask_fills.clear()
        super().clear_region()

    def set_fill_color(self, color: str | QColor):
        """Set the fill colour used to draw the overlay rectangle."""
        if isinstance(color, QColor):
            self._fill_color = QColor(color)
        else:
            try:
                self._fill_color = QColor(str(color))
            except Exception:
                self._fill_color = QColor(201, 140, 90)
        self.update()

    def get_mask_rect(self) -> QRectF:
        if not self._regions or self._active_index < 0:
            return QRectF(0.0, 0.0, 0.0, 0.0)
        return QRectF(self._regions[self._active_index])

    def add_mask(self, x: float = 0.3, y: float = 0.3, w: float = 0.4, h: float = 0.2):
        self._regions = [QRectF(x, y, w, h)]
        self._active_index = 0

    def set_mask_rect(self, x: float, y: float, w: float, h: float):
        self._regions = [QRectF(
            max(0.0, min(1.0, x)),
            max(0.0, min(1.0, y)),
            max(0.01, min(1.0, w)),
            max(0.01, min(1.0, h)),
        )]
        self.update()

    def set_mask_regions(self, regions, active_index: int = 0):
        """Display every M1 region while making one layer editable."""
        pixmaps = {path: pixmap for path, pixmap, _ in self._mask_images.values()}
        self._mask_images = {}
        self._mask_fills = {}
        ordered = bool(getattr(self._target_view, "overlay_order", ()))
        for index, region in enumerate(regions):
            path = region.get("source", "") if region.get("mode") == "image" else ""
            if path:
                if path not in pixmaps:
                    pixmaps[path] = QPixmap(path)
                self._mask_images[index] = (path, pixmaps[path], region.get("opacity", 1.0))
            elif ordered and region.get("mode", "solid") == "solid":
                color = QColor(region.get("color", "#000000"))
                color.setAlphaF(max(0., min(1., region.get("opacity", 1.0))))
                self._mask_fills[index] = color
        super().set_regions(regions)
        if self._regions:
            self._active_index = max(0, min(int(active_index), len(self._regions) - 1))

    def _hit_test(self, pos: QPointF) -> tuple[int, str]:
        """Only the selected mask can be edited from the preview.

        Other M1 regions remain visible as context, while timeline selection
        determines the active layer and avoids accidentally updating a
        different layer through the single-layer inspector binding.
        """
        index = self._active_index
        if index < 0 or index >= len(self._regions):
            return -1, ""
        rect = self.region_rect(index)
        for handle_name, handle_rect in self._handle_rects(rect).items():
            if handle_rect.contains(pos):
                return index, handle_name
        return (index, "move") if rect.contains(pos) else (-1, "")

    def attach_to_view(self, view: QWidget):
        super().attach_to_view(view)
        if _overlay_host_for(self) is not None:
            return
        # Re-sync on view resize/move (the blur overlay already filters
        # the main window; we additionally filter the target view so
        # the mask follows when only the view is resized).
        if view is not None:
            try:
                view.installEventFilter(self)
            except Exception:
                pass
        if self._sync_timer is None:
            self._sync_timer = QTimer(self)
            self._sync_timer.setInterval(300)
            self._sync_timer.timeout.connect(self._on_sync_timer)
        if self.isVisible() and not self._sync_timer.isActive():
            self._sync_timer.start()

    def showEvent(self, event):
        if getattr(self, "_sync_timer", None) is not None and not self._sync_timer.isActive():
            self._sync_timer.start()
        super().showEvent(event)

    def hideEvent(self, event):
        if getattr(self, "_sync_timer", None) is not None and self._sync_timer.isActive():
            self._sync_timer.stop()
        super().hideEvent(event)

    def _on_sync_timer(self):
        if not _is_valid_qobject(self._target_view) or not self._target_view.isVisible():
            return
        if _should_suppress_overlay(self._target_view):
            self.hide()
            return
        target_rect = self._target_view.rect()
        clipped_rect = _clipped_view_local_rect(self._target_view, target_rect)
        if clipped_rect.width() <= 2 or clipped_rect.height() <= 2:
            self.hide()
            return
        self._offset_x = float(target_rect.left() - clipped_rect.left())
        self._offset_y = float(target_rect.top() - clipped_rect.top())
        top_left = self._target_view.mapToGlobal(clipped_rect.topLeft())
        new_geom = QRect(top_left, clipped_rect.size())
        if self.geometry() != new_geom:
            self.setGeometry(new_geom)

    def eventFilter(self, watched, event):
        if not _is_valid_qobject(self):
            return False
        try:
            if self._target_view is not None and watched is self._target_view and event.type() in (
                QEvent.Resize, QEvent.Move,
            ):
                QTimer.singleShot(0, self, self.sync_to_view)
        except (RuntimeError, ReferenceError):
            return False
        return super().eventFilter(watched, event)

    def paintEvent(self, event):
        if not self.isVisible():
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        if getattr(self, "_offset_x", 0.0) != 0.0 or getattr(self, "_offset_y", 0.0) != 0.0:
            painter.translate(self._offset_x, self._offset_y)
        if self.parentWidget() is None:
            painter.setCompositionMode(QPainter.CompositionMode_Source)
            painter.fillRect(self.rect(), QColor(0, 0, 0, 0))
            painter.setCompositionMode(QPainter.CompositionMode_SourceOver)
        if self._target_view is not None:
            painter.setClipRect(self._target_view.get_preview_canvas_rect())
        for index, _region in enumerate(self._regions):
            rect = self.region_rect(index)
            if rect.width() <= 0 or rect.height() <= 0:
                continue
            image = self._mask_images.get(index)
            solid = self._mask_fills.get(index)
            if solid is not None:
                painter.fillRect(rect, solid)
            if image:
                _, pixmap, opacity = image
                painter.save()
                painter.setOpacity(max(0., min(1., opacity)))
                painter.setRenderHint(QPainter.SmoothPixmapTransform)
                painter.setClipRect(rect, Qt.IntersectClip)
                painter.drawPixmap(self.region_rect(index, clip=False), pixmap, QRectF(pixmap.rect()))
                painter.restore()
            if self._in_review_mode:
                continue
            is_active = bool(self._editable and index == self._active_index)
            if not is_active:
                continue
            accent = QColor(self.ACCENT)
            fill = QColor(self._fill_color.red(), self._fill_color.green(), self._fill_color.blue(),
                          0 if image or solid is not None else 36)
            painter.setPen(QPen(accent, 2, Qt.DashLine))
            painter.setBrush(fill)
            painter.drawRect(rect)
            _draw_layer_badge(painter, rect, self.BADGE_LABEL, accent, active=True)
            painter.setBrush(accent)
            painter.setPen(QPen(QColor(12, 24, 38, 220), 1))
            for handle_rect in self._handle_rects(rect).values():
                painter.drawEllipse(handle_rect)

        if self._drag_mode == "move" and (getattr(self, "_snap_x", False) or getattr(self, "_snap_y", False)):
            visible_rect = self._visible_canvas_rect()
            painter.save()
            painter.setPen(QPen(QColor("#6ee7d6"), 1, Qt.DashLine))
            if self._snap_x:
                cx = visible_rect.left() + 0.5 * visible_rect.width()
                painter.drawLine(QPointF(cx, visible_rect.top()), QPointF(cx, visible_rect.bottom()))
            if self._snap_y:
                cy = visible_rect.top() + 0.5 * visible_rect.height()
                painter.drawLine(QPointF(visible_rect.left(), cy), QPointF(visible_rect.right(), cy))
            painter.restore()
class _TextLayerOverlayWindow(QWidget):
    """Top-level, editable overlay for ordinary text layers."""
    layerSelected = Signal(str)
    layerMoved = Signal(str, float, float)

    def __init__(self, parent=None):
        window_flags = Qt.Widget if parent is not None else (
            Qt.FramelessWindowHint | Qt.Tool | Qt.WindowDoesNotAcceptFocus
        )
        super().__init__(parent, window_flags)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_NoSystemBackground, True)
        if parent is None:
            self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setFocusPolicy(Qt.NoFocus)
        self._target_view, self._items, self._active_id = None, [], ""
        self._drag_id, self._drag_offset, self._suppressed = "", QPointF(), False
        self._editable = False
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self._in_review_mode = False
        self._snap_x, self._snap_y = False, False
        self._offset_x, self._offset_y = 0.0, 0.0
        self._last_emit_ts = 0.0
        self._main_window = None
        self._canvas_width, self._canvas_height = 0.0, 0.0
        self._playback_time_seconds = 0.0
        self.hide()

    def set_review_mode(self, in_review: bool):
        self._in_review_mode = bool(in_review)
        self.update()

    def attach_to_view(self, view):
        if self._target_view is not None and _is_valid_qobject(self._target_view):
            try:
                self._target_view.destroyed.disconnect(self._on_target_view_destroyed)
            except Exception:
                pass
        self._target_view = view
        if view:
            if hasattr(view, "destroyed"):
                try:
                    view.destroyed.connect(self._on_target_view_destroyed)
                except Exception:
                    pass
            if _overlay_host_for(self) is None and view.window():
                new_win = view.window()
                if self._main_window is not None and self._main_window is not new_win:
                    try:
                        self._main_window.removeEventFilter(self)
                    except Exception:
                        pass
                self._main_window = new_win
                try:
                    self._main_window.removeEventFilter(self)
                    self._main_window.installEventFilter(self)
                except Exception:
                    pass

    def _on_target_view_destroyed(self):
        self._target_view = None
        self.hide()

    def eventFilter(self, watched, event):
        if not _is_valid_qobject(self):
            return False
        try:
            if self._main_window is not None and watched is self._main_window:
                event_type = event.type()
                if event_type == QEvent.WindowDeactivate:
                    if (_is_own_overlay_window(self._target_view, QApplication.activeWindow())
                            or _is_own_popup_menu(self._target_view, QApplication.activeWindow())
                            or _is_own_popup_menu(self._target_view, QApplication.activePopupWidget())):
                        return False
                    self._suppressed = True
                    if self.isVisible():
                        self.hide()
                elif event_type in (QEvent.WindowActivate, QEvent.WindowStateChange, getattr(QEvent, "ApplicationStateChange", None)):
                    self._suppressed = False
                    if self._items and _is_valid_qobject(self._target_view) and self._target_view.isVisible():
                        self.sync_to_view()
                        self.show()
                        if hasattr(self._target_view, "_sync_overlay_stack_order"):
                            self._target_view._sync_overlay_stack_order()
                        else:
                            self.raise_()
        except (RuntimeError, ReferenceError):
            return False
        return False

    def set_suppressed(self, suppressed):
        self._suppressed = bool(suppressed)
        if _should_suppress_overlay(self._target_view):
            super().hide()
        elif self._items and _is_valid_qobject(self._target_view) and self._target_view.isVisible():
            self.sync_to_view()
            super().show()
            if hasattr(self._target_view, "_sync_overlay_stack_order"):
                self._target_view._sync_overlay_stack_order()
            else:
                self.raise_()
        else:
            super().hide()

    def set_editable(self, editable):
        """Make the tool overlay interactive only in paused Edit Mode."""
        self._editable = bool(editable)
        if not self._editable:
            self._drag_id = ""
            self.setCursor(Qt.ArrowCursor)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, not self._editable)
        self._update_input_mask()
        self.update()
        host = _overlay_host_for(self)
        if host is not None:
            host.update_visibility_and_input(sync_geometry=False)
        if self._target_view is not None and hasattr(self._target_view, "_sync_overlay_stack_order"):
            self._target_view._sync_overlay_stack_order()

    def set_items(self, items, active_id=""):
        self._items, self._active_id = list(items or []), str(active_id or "")
        self.sync_to_view()
        self.update()
        if self._items and not self._suppressed and not _should_suppress_overlay(self._target_view):
            self.show()
            if hasattr(self._target_view, "_sync_overlay_stack_order"):
                self._target_view._sync_overlay_stack_order()
            else:
                self.raise_()
        else:
            self.hide()

    def sync_to_view(self):
        if not _is_valid_qobject(self._target_view):
            self.hide()
            return
        host = _overlay_host_for(self)
        if host is not None:
            if self._suppressed or _should_suppress_overlay(self._target_view):
                self.hide()
                host.sync_to_view()
                return
            if not self._items:
                self.hide()
                return
            host.sync_to_view()
            canvas = self._target_view.get_preview_canvas_rect()
            if canvas.width() <= 0 or canvas.height() <= 0:
                self.hide()
                return
            canvas_rect = canvas.toRect() if hasattr(canvas, "toRect") else canvas
            clipped_rect = _clipped_view_local_rect(self._target_view, canvas_rect)
            if clipped_rect.width() <= 2 or clipped_rect.height() <= 2:
                self.hide()
                return
            self._canvas_width = float(max(1, canvas_rect.width()))
            self._canvas_height = float(max(1, canvas_rect.height()))
            self._offset_x = float(canvas_rect.left() - clipped_rect.left())
            self._offset_y = float(canvas_rect.top() - clipped_rect.top())
            local_geom = clipped_rect.translated(-host.clipped_origin())
            if self.geometry() != local_geom:
                self.setGeometry(local_geom)
            self._update_input_mask()
            self.show()
            host.update_visibility_and_input(sync_geometry=True)
            self.update()
            return
        if _should_suppress_overlay(self._target_view):
            self.hide()
            return
        canvas = self._target_view.get_preview_canvas_rect()
        if canvas.width() <= 0 or canvas.height() <= 0:
            self.hide()
            return
        canvas_rect = canvas.toRect() if hasattr(canvas, "toRect") else canvas
        clipped_rect = _clipped_view_local_rect(self._target_view, canvas_rect)
        if clipped_rect.width() <= 2 or clipped_rect.height() <= 2:
            self.hide()
            return
        self._offset_x = float(canvas_rect.left() - clipped_rect.left())
        self._offset_y = float(canvas_rect.top() - clipped_rect.top())
        self._canvas_width = float(canvas_rect.width())
        self._canvas_height = float(canvas_rect.height())
        top_left = self._target_view.mapToGlobal(clipped_rect.topLeft())
        self.setGeometry(QRect(top_left, clipped_rect.size()))
        self._update_input_mask()

    def _update_input_mask(self):
        """Let clicks pass through unused parts of this full-canvas tool window."""
        if not self._editable:
            self.clearMask()
            return
        region = QRegion()
        ox = getattr(self, "_offset_x", 0.0)
        oy = getattr(self, "_offset_y", 0.0)
        for item in self._items:
            rect, *_ = self._rect_for(item)
            region |= QRegion(rect.translated(ox, oy).adjusted(-4, -24, 4, 4).toAlignedRect())
        self.setMask(region)

    def _update_mask(self):
        self._update_input_mask()

    def _has_animated_items(self) -> bool:
        from app.layers.logo_motion import is_logo_motion_active
        return any(is_logo_motion_active(item.get("motion")) for item in (self._items or []))

    def set_playback_time(self, time_seconds: float) -> bool:
        t = max(0.0, float(time_seconds or 0.0))
        if not self._has_animated_items():
            self._playback_time_seconds = t
            return False
        if abs(t - getattr(self, "_playback_time_seconds", 0.0)) < 1e-4:
            return False
        self._playback_time_seconds = t
        self.update()
        return True

    def _evaluated_layout(self, item, canvas_w: float, canvas_h: float):
        from app.layers.logo_motion import evaluate_logo_motion, is_logo_motion_active
        from app.layers.text_renderer import TextLayerLayout, layout_text_layer
        layout = layout_text_layer(item, int(round(canvas_w)), int(round(canvas_h)))
        motion = item.get("motion")
        if is_logo_motion_active(motion) and canvas_w > 0 and canvas_h > 0:
            rect = layout.rect
            start = max(0.0, float(item.get("start", 0.0) or 0.0))
            ex, ey = evaluate_logo_motion(
                rect.left() / canvas_w,
                rect.top() / canvas_h,
                rect.width() / canvas_w,
                rect.height() / canvas_h,
                getattr(self, "_playback_time_seconds", 0.0),
                start,
                motion,
            )
            dx = int(round(ex * canvas_w)) - rect.left()
            dy = int(round(ey * canvas_h)) - rect.top()
            return TextLayerLayout(
                rect=rect.translated(dx, dy),
                font=layout.font,
                metrics=layout.metrics,
                lines=layout.lines,
                padding_x=layout.padding_x,
                padding_y=layout.padding_y,
            )
        return layout

    def _rect_for(self, item):
        w = getattr(self, "_canvas_width", 0.0) or float(self.width())
        h = getattr(self, "_canvas_height", 0.0) or float(self.height())
        layout = self._evaluated_layout(item, w, h)
        return layout.rect, layout.font, layout.metrics, layout.lines

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.TextAntialiasing)
        if getattr(self, "_offset_x", 0.0) != 0.0 or getattr(self, "_offset_y", 0.0) != 0.0:
            painter.translate(self._offset_x, self._offset_y)
        w = getattr(self, "_canvas_width", 0.0) or float(self.width())
        h = getattr(self, "_canvas_height", 0.0) or float(self.height())
        painter.setClipRect(QRectF(0.0, 0.0, w, h))
        for item in self._items:
            from app.layers.text_renderer import paint_text_layer
            layout = self._evaluated_layout(item, w, h)
            rect = layout.rect
            if self._editable:
                painter.fillRect(rect, QColor(255, 255, 255, 2))
            paint_text_layer(painter, item, layout)
            is_active = bool(
                self._editable
                and str(item.get("id", "")) == self._active_id
                and not getattr(self, "_in_review_mode", False)
            )
            if is_active:
                painter.setPen(QPen(QColor("#6ee7d6"), 1.5, Qt.DashLine))
                painter.setBrush(Qt.NoBrush)
                painter.drawRect(rect)
                _draw_layer_badge(
                    painter, rect, "Text", QColor("#6ee7d6"), active=True, above=True
                )
        if self._drag_id and (getattr(self, "_snap_x", False) or getattr(self, "_snap_y", False)):
            painter.save()
            painter.setPen(QPen(QColor("#6ee7d6"), 1, Qt.DashLine))
            if self._snap_x:
                cx = w * 0.5
                painter.drawLine(QPointF(cx, 0), QPointF(cx, h))
            if self._snap_y:
                cy = h * 0.5
                painter.drawLine(QPointF(0, cy), QPointF(w, cy))
            painter.restore()

    def mousePressEvent(self, event):
        if not self._editable:
            event.ignore()
            return
        if event.button() == Qt.LeftButton:
            pos = QPointF(event.position()) - QPointF(getattr(self, "_offset_x", 0.0), getattr(self, "_offset_y", 0.0))
            for item in reversed(self._items):
                rect, *_ = self._rect_for(item)
                if rect.contains(pos):
                    self._active_id = self._drag_id = str(item.get("id", ""))
                    self._drag_offset = pos - rect.center()
                    self.layerSelected.emit(self._active_id)
                    self.setMask(QRegion(self.rect()))
                    try:
                        self.grabMouse()
                    except Exception:
                        pass
                    self.setCursor(Qt.ClosedHandCursor)
                    self.update()
                    event.accept()
                    return
        event.ignore()

    def mouseMoveEvent(self, event):
        if not self._editable:
            event.ignore()
            return
        w = getattr(self, "_canvas_width", 0.0) or float(self.width())
        h = getattr(self, "_canvas_height", 0.0) or float(self.height())
        if not self._drag_id or w <= 0 or h <= 0:
            return
        pos = QPointF(event.position()) - QPointF(getattr(self, "_offset_x", 0.0), getattr(self, "_offset_y", 0.0))
        point = pos - self._drag_offset
        item = next((candidate for candidate in self._items
                     if str(candidate.get("id", "")) == self._drag_id), None)
        if item is None:
            return
        rect, *_ = self._rect_for(item)
        half_w = max(0.0, float(rect.width()) / (2.0 * w))
        half_h = max(0.0, float(rect.height()) / (2.0 * h))
        from ui.utils.video_geometry import layer_bounds_rect as visible_video_rect
        view = getattr(self, "_target_view", None)
        canvas = view.get_preview_canvas_rect() if view is not None else QRectF(0, 0, w, h)
        bounds = visible_video_rect(view) if view is not None else canvas
        left, right = (bounds.left() - canvas.left()) / w, (bounds.right() - canvas.left()) / w
        top, bottom = (bounds.top() - canvas.top()) / h, (bounds.bottom() - canvas.top()) / h
        if half_w * 2 >= right - left:
            x = (left + right) / 2
        else:
            x = max(left + half_w, min(right - half_w, point.x() / w))
        if half_h * 2 >= bottom - top:
            y = (top + bottom) / 2
        else:
            y = max(top + half_h, min(bottom - half_h, point.y() / h))

        if abs(x - 0.5) <= 0.02:
            x = 0.5
            self._snap_x = True
        else:
            self._snap_x = False
        if abs(y - 0.5) <= 0.02:
            y = 0.5
            self._snap_y = True
        else:
            self._snap_y = False
        item["x"], item["y"] = x, y

        now = time.monotonic()
        if now - getattr(self, "_last_emit_ts", 0.0) >= 0.016:
            self._last_emit_ts = now
            self.layerMoved.emit(self._drag_id, x, y)
        self.update()
        event.accept()

    def mouseReleaseEvent(self, event):
        if self._drag_id:
            try:
                if self.mouseGrabber() is self:
                    self.releaseMouse()
            except Exception:
                pass
            item = next((candidate for candidate in self._items
                         if str(candidate.get("id", "")) == self._drag_id), None)
            if item is not None and "x" in item and "y" in item:
                self.layerMoved.emit(self._drag_id, item["x"], item["y"])
            self._drag_id = ""
            self._snap_x = False
            self._snap_y = False
            self._update_input_mask()
            self.setCursor(Qt.OpenHandCursor)
            self.update()
            event.accept()

    def hideEvent(self, event):
        try:
            if self.mouseGrabber() is self:
                self.releaseMouse()
        except Exception:
            pass
        self._drag_id = ""
        self._snap_x = False
        self._snap_y = False
        super().hideEvent(event)


class _PipLayerOverlayWindow(QWidget):
    """Read-only translucent overlay that paints live PiP frames."""

    pipRectChanged = Signal(str, float, float, float, float)
    pipEditFinished = Signal(str)

    def __init__(self, parent=None):
        window_flags = Qt.Widget if parent is not None else (
            Qt.FramelessWindowHint | Qt.Tool | Qt.WindowDoesNotAcceptFocus
        )
        super().__init__(parent, window_flags)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_NoSystemBackground, True)
        if parent is None:
            self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setFocusPolicy(Qt.NoFocus)
        self._items: list[dict] = []
        self._target_view = None
        self._offset_x = 0.0
        self._offset_y = 0.0
        self._logical_visible = True
        self._suspended = False
        self._main_window = None
        self._active_id = ""
        self._editable = False
        self._drag_mode = None
        self._drag_start_pos = None
        self._drag_start_rect = None
        self._drag_start_values = None
        self._last_bounds = QRectF()
        self.hide()

    def attach_to_view(self, view):
        if self._target_view is not None and _is_valid_qobject(self._target_view):
            try:
                self._target_view.destroyed.disconnect(self._on_target_view_destroyed)
            except Exception:
                pass
            try:
                self._target_view.removeEventFilter(self)
            except Exception:
                pass
        self._target_view = view
        if view is None:
            return
        if hasattr(view, "destroyed"):
            try:
                view.destroyed.connect(self._on_target_view_destroyed)
            except Exception:
                pass
        if _overlay_host_for(self) is None:
            try:
                view.installEventFilter(self)
            except Exception:
                pass
            try:
                win = view.window()
            except Exception:
                win = None
            if win is not None:
                if self._main_window is not None and self._main_window is not win:
                    try:
                        self._main_window.removeEventFilter(self)
                    except Exception:
                        pass
                self._main_window = win
                try:
                    self._main_window.removeEventFilter(self)
                    self._main_window.installEventFilter(self)
                except Exception:
                    pass

    def _on_target_view_destroyed(self):
        self._target_view = None
        self.hide()

    def set_suppressed(self, suppressed: bool):
        self._suspended = bool(suppressed)
        if self._suspended:
            self.hide()
        else:
            self.sync_to_view()

    def set_items(self, items: list[dict], *, active_id: str = "", editable: bool = False):
        self._items = [dict(item) for item in (items or []) if isinstance(item, dict)]
        self._active_id = str(active_id or "")
        self._editable = bool(editable and self._active_id)
        self._drag_mode = None
        self._drag_start_pos = None
        self._drag_start_rect = None
        self._drag_start_values = None
        self.setAttribute(Qt.WA_TransparentForMouseEvents, not self._editable)
        self.setCursor(Qt.OpenHandCursor if self._editable else Qt.ArrowCursor)
        if not self._items:
            self.hide()
            self.update()
        else:
            self.sync_to_view()
            self.update()
        host = _overlay_host_for(self)
        if host is not None:
            host.update_visibility_and_input(sync_geometry=False)

    def clear_items(self):
        self._items = []
        self._drag_mode = None
        self._drag_start_pos = None
        self._drag_start_rect = None
        self._drag_start_values = None
        self._editable = False
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.hide()
        self.update()
        host = _overlay_host_for(self)
        if host is not None:
            host.update_visibility_and_input(sync_geometry=False)

    def _on_sync_timer(self):
        self.sync_to_view()

    def eventFilter(self, watched, event):
        if not _is_valid_qobject(self):
            return False
        try:
            if self._target_view is not None and watched is self._target_view:
                if event.type() in (QEvent.Resize, QEvent.Move, QEvent.Show):
                    self.sync_to_view()
            elif self._main_window is not None and watched is self._main_window:
                if event.type() in (QEvent.Resize, QEvent.Move, QEvent.Show):
                    self.sync_to_view()
                elif event.type() == QEvent.Hide:
                    self.hide()
        except (RuntimeError, ReferenceError):
            return False
        return False

    def sync_to_view(self):
        if not _is_valid_qobject(self._target_view):
            self.hide()
            return
        host = _overlay_host_for(self)
        if host is not None:
            if _should_suppress_overlay(self._target_view):
                self._suspended = True
                self.hide()
                host.sync_to_view()
                return
            self._suspended = False
            if not self._logical_visible or not self._items:
                self.hide()
                return
            host.sync_to_view()
            target_rect = self._target_view.rect()
            clipped_rect = _clipped_view_local_rect(self._target_view, target_rect)
            if clipped_rect.width() <= 2 or clipped_rect.height() <= 2:
                self.hide()
                return
            self._offset_x = float(target_rect.left() - clipped_rect.left())
            self._offset_y = float(target_rect.top() - clipped_rect.top())
            local_geom = clipped_rect.translated(-host.clipped_origin())
            if self.geometry() != local_geom:
                self.setGeometry(local_geom)
            self.show()
            host.update_visibility_and_input(sync_geometry=False)
            self.update()
            return
        if _should_suppress_overlay(self._target_view):
            self._suspended = True
            self.hide()
            return
        self._suspended = False
        if (not self._logical_visible or not self._items
                or not self._target_view.isVisible()):
            self.hide()
            return
        target_rect = self._target_view.rect()
        clipped_rect = _clipped_view_local_rect(self._target_view, target_rect)
        if clipped_rect.width() <= 2 or clipped_rect.height() <= 2:
            self.hide()
            return
        self._offset_x = float(target_rect.left() - clipped_rect.left())
        self._offset_y = float(target_rect.top() - clipped_rect.top())
        top_left = self._target_view.mapToGlobal(clipped_rect.topLeft())
        geometry = QRect(top_left, clipped_rect.size())
        if self.geometry() != geometry:
            self.setGeometry(geometry)
        self.show()
        if hasattr(self._target_view, "_sync_overlay_stack_order"):
            self._target_view._sync_overlay_stack_order()
        else:
            self.raise_()
        self.update()

    def _item_target_rect(self, item: dict, bounds: QRectF) -> QRectF:
        try:
            x = float(item.get("x", 0.0))
            y = float(item.get("y", 0.0))
            scale_x = float(item.get("scale_x", 0.3))
            scale_y = float(item.get("scale_y", 0.3))
        except (TypeError, ValueError):
            return None
        if item.get("normalized", True):
            rx = bounds.x() + x * bounds.width()
            ry = bounds.y() + y * bounds.height()
            rw = scale_x * bounds.width()
            rh = scale_y * bounds.height()
        else:
            try:
                source_w = float(getattr(self._target_view, "video_source_width", 0.0) or 0.0)
                source_h = float(getattr(self._target_view, "video_source_height", 0.0) or 0.0)
            except (TypeError, ValueError):
                source_w = source_h = 0.0
            if source_w > 0.0 and source_h > 0.0:
                factor_x = bounds.width() / source_w
                factor_y = bounds.height() / source_h
                rx = bounds.x() + x * factor_x
                ry = bounds.y() + y * factor_y
                rw = scale_x * factor_x
                rh = scale_y * factor_y
            else:
                rx = bounds.x() + x
                ry = bounds.y() + y
                rw = scale_x
                rh = scale_y
        return QRectF(rx, ry, max(1.0, rw), max(1.0, rh))

    def _active_item(self) -> dict | None:
        if not self._active_id:
            return None
        for item in self._items:
            if str(item.get("id", "") or "") == self._active_id:
                return item
        return None

    def _draw_pip_edit_frame(self, painter: QPainter, target_rect: QRectF) -> None:
        painter.save()
        painter.setOpacity(1.0)
        pen = QPen(QColor("#38bdf8"), 1.5, Qt.DashLine)
        painter.setPen(pen)
        painter.setBrush(Qt.NoBrush)
        painter.drawRect(target_rect)
        corners = (
            target_rect.topLeft(),
            target_rect.topRight(),
            target_rect.bottomLeft(),
            target_rect.bottomRight(),
        )
        painter.setPen(QPen(QColor("#0f172a"), 1))
        painter.setBrush(QColor("#38bdf8"))
        for point in corners:
            handle_rect = QRectF(point.x() - 5.0, point.y() - 5.0, 10.0, 10.0)
            painter.drawRect(handle_rect)
        _draw_layer_badge(painter, target_rect, "PiP", QColor("#38bdf8"), active=True)
        painter.restore()

    def mousePressEvent(self, event):
        if not self._editable or event.button() != Qt.LeftButton:
            event.ignore()
            return
        item = self._active_item()
        if item is None:
            event.ignore()
            return
        target_rect = self._item_target_rect(item, self._last_bounds)
        if target_rect is None:
            event.ignore()
            return
        pos = QPointF(event.position())
        corners = (
            ("tl", target_rect.topLeft()),
            ("tr", target_rect.topRight()),
            ("bl", target_rect.bottomLeft()),
            ("br", target_rect.bottomRight()),
        )
        mode = None
        for name, point in corners:
            if abs(pos.x() - point.x()) <= 14.0 and abs(pos.y() - point.y()) <= 14.0:
                mode = name
                break
        if mode is None and target_rect.adjusted(-4.0, -4.0, 4.0, 4.0).contains(pos):
            mode = "move"
        if mode is None:
            event.ignore()
            return
        self._drag_mode = mode
        self._drag_start_pos = pos
        self._drag_start_rect = QRectF(target_rect)
        self._drag_start_values = (
            float(item.get("x", 0.0)),
            float(item.get("y", 0.0)),
            float(item.get("scale_x", 0.3)),
            float(item.get("scale_y", 0.3)),
        )
        try:
            self.grabMouse()
        except Exception:
            pass
        self.setCursor(Qt.ClosedHandCursor)
        event.accept()

    def mouseMoveEvent(self, event):
        if not self._editable or self._drag_mode is None:
            event.ignore()
            return
        item = self._active_item()
        if item is None or self._drag_start_pos is None or self._drag_start_values is None:
            event.ignore()
            return
        bounds = self._last_bounds
        bw = float(bounds.width())
        bh = float(bounds.height())
        if bw <= 1e-6 or bh <= 1e-6:
            event.ignore()
            return
        pos = QPointF(event.position())
        dx = (pos.x() - self._drag_start_pos.x()) / bw
        dy = (pos.y() - self._drag_start_pos.y()) / bh
        x0, y0, sx0, sy0 = self._drag_start_values
        x, y, sx, sy = x0, y0, sx0, sy0
        mode = self._drag_mode
        if mode == "move":
            x = x0 + dx
            y = y0 + dy
        elif mode == "tl":
            x = x0 + dx
            y = y0 + dy
            sx = sx0 - dx
            sy = sy0 - dy
        elif mode == "tr":
            y = y0 + dy
            sx = sx0 + dx
            sy = sy0 - dy
        elif mode == "bl":
            x = x0 + dx
            sx = sx0 - dx
            sy = sy0 + dy
        elif mode == "br":
            sx = sx0 + dx
            sy = sy0 + dy
        sx = max(0.05, min(1.0, sx))
        sy = max(0.05, min(1.0, sy))
        x = max(-0.5, min(0.95, x))
        y = max(-0.5, min(0.95, y))
        item["x"] = x
        item["y"] = y
        item["scale_x"] = sx
        item["scale_y"] = sy
        self.update()
        self.pipRectChanged.emit(self._active_id, x, y, sx, sy)
        event.accept()

    def mouseReleaseEvent(self, event):
        if self._drag_mode is None or event.button() != Qt.LeftButton:
            event.ignore()
            return
        try:
            if self.mouseGrabber() is self:
                self.releaseMouse()
        except Exception:
            pass
        self._drag_mode = None
        self._drag_start_pos = None
        self._drag_start_rect = None
        self._drag_start_values = None
        self.setCursor(Qt.OpenHandCursor if self._editable else Qt.ArrowCursor)
        self.update()
        if self._active_id:
            self.pipEditFinished.emit(self._active_id)
        event.accept()

    def paintEvent(self, event):
        if not _is_valid_qobject(self._target_view):
            return
        try:
            from ui.utils.video_geometry import layer_bounds_rect
            bounds = layer_bounds_rect(self._target_view)
        except Exception:
            bounds = QRectF(self._target_view.rect())
        if bounds is None:
            bounds = QRectF(self._target_view.rect())
        elif not isinstance(bounds, QRectF):
            bounds = QRectF(bounds)
        bounds = bounds.translated(self._offset_x, self._offset_y)
        self._last_bounds = QRectF(bounds)
        painter = QPainter(self)
        if self.parentWidget() is None:
            painter.setCompositionMode(QPainter.CompositionMode_Source)
            painter.fillRect(self.rect(), QColor(0, 0, 0, 0))
            painter.setCompositionMode(QPainter.CompositionMode_SourceOver)
        painter.setRenderHint(QPainter.SmoothPixmapTransform, True)
        for item in sorted(self._items, key=lambda it: int(it.get("z_index", 0))):
            target_rect = self._item_target_rect(item, bounds)
            if target_rect is None:
                continue
            painter.save()
            try:
                opacity = float(item.get("opacity", 1.0))
            except (TypeError, ValueError):
                opacity = 1.0
            painter.setOpacity(max(0.0, min(1.0, opacity)))
            pixmap = item.get("pixmap")
            if isinstance(pixmap, QPixmap) and not pixmap.isNull():
                src_rect = QRectF(pixmap.rect())
                crop = item.get("crop")
                if isinstance(crop, dict) and "w" in crop and "h" in crop:
                    try:
                        cx = float(crop.get("x", 0.0))
                        cy = float(crop.get("y", 0.0))
                        cw = float(crop.get("w", 0.0))
                        ch = float(crop.get("h", 0.0))
                    except (TypeError, ValueError):
                        cx = cy = cw = ch = 0.0
                    if cw > 0.0 and ch > 0.0:
                        pw = float(pixmap.width())
                        ph = float(pixmap.height())
                        if all(value <= 1.01 for value in (cx, cy, cw, ch)):
                            src_rect = QRectF(cx * pw, cy * ph, cw * pw, ch * ph)
                        else:
                            src_rect = QRectF(cx, cy, cw, ch)
                        src_rect = src_rect.intersected(QRectF(pixmap.rect()))
                        if src_rect.isEmpty():
                            src_rect = QRectF(pixmap.rect())
                painter.drawPixmap(target_rect, pixmap, src_rect)
            else:
                painter.fillRect(target_rect, QColor(15, 23, 42, 160))
                painter.setPen(QPen(QColor("#38bdf8"), 1))
                painter.setBrush(Qt.NoBrush)
                painter.drawRect(target_rect)
            painter.restore()
            if self._editable and str(item.get("id", "") or "") == self._active_id:
                self._draw_pip_edit_frame(painter, target_rect)


class MpvVideoView(QWidget):
    """Hosts an MPV video surface and overlays."""
    blurRegionChanged = Signal()
    blurEditStarted = Signal()
    blurEditFinished = Signal()
    subtitlePositionChanged = Signal(int, int)  # x_percent, y_percent
    subtitleDragStarted = Signal()
    framingChanged = Signal(float, float)
    logoMoved = Signal(float, float, float, float)  # x, y, w, h
    logoDeleted = Signal()
    logoEditFinished = Signal()
    maskRegionChanged = Signal()
    maskMoved = Signal(float, float, float, float)  # x, y, w, h
    maskDeleted = Signal()
    maskEditStarted = Signal()
    maskEditFinished = Signal()
    cropRegionChanged = Signal()
    cropEditFinished = Signal()
    textLayerSelected = Signal(str)
    textLayerMoved = Signal(str, float, float)
    pipRectChanged = Signal(str, float, float, float, float)
    pipEditFinished = Signal(str)

    def __init__(self, parent=None, *, native_surface=True):
        super().__init__(parent)
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setStyleSheet("background-color: black; border-radius: 10px;")
        self.setMinimumSize(320, 180)
        self.video_source_width = 0
        self.video_source_height = 0
        self.video_display_width = 0
        self.video_display_height = 0
        # Subtitle layout follows the final export canvas, which can differ
        # from the input media when an output quality or ratio is selected.
        self.subtitle_render_width = 0
        self.subtitle_render_height = 0
        self.preview_aspect_key = "source"
        self.preview_scale_mode = "fit"
        self.preview_fill_focus_x = 0.5
        self.preview_fill_focus_y = 0.5
        # Fill framing is a project/output setting. It must not change from
        # ordinary mouse drags over the preview; a future explicit framing
        # tool can opt in through set_preview_framing_edit_enabled().
        self._preview_framing_edit_enabled = False
        self._framing_drag_active = False
        self._framing_drag_start = QPointF()
        self._framing_drag_focus = (0.5, 0.5)
        self._subtitle_event_filter_installed = False
        # Logical TS1 visibility is owned by the project/timeline.  Native
        # top-level overlays may be hidden by Windows during Alt-Tab or a
        # modal dialog, but restoring the window must never override this.
        self._subtitle_track_visible = True
        self._logo_track_visible = True
        self._last_subtitle_reposition_state = None
        # A single top-level overlay host covers MPV's native child window
        # and avoids per-layer OS window thrashing.
        self._overlay_host = _PreviewOverlayHost(self)
        self.subtitle_item = _SubtitleOverlayWidget(parent=self._overlay_host)
        self._overlay_host.attach_child(self.subtitle_item)
        self.subtitle_item.attach_to_view(self)
        self.subtitle_item.positionDragStarted.connect(self.subtitleDragStarted.emit)
        self.subtitle_item.positionDragFinished.connect(self.subtitlePositionChanged.emit)
        # Create the additional top-level overlay only when the project has
        # a text layer. This keeps ordinary video opening identical to the
        # established preview path.
        self.text_overlay = None
        self.video_surface = QWidget(self)
        self.video_surface.setAttribute(Qt.WA_NativeWindow, native_surface)
        self.video_surface.setAttribute(Qt.WA_NoSystemBackground, True)
        self.video_surface.setAutoFillBackground(True)
        surface_pal = self.video_surface.palette()
        surface_pal.setColor(QPalette.Window, QColor(0, 0, 0))
        self.video_surface.setPalette(surface_pal)
        self.video_surface.setStyleSheet("background-color: black;")
        self.blur_overlay = _BlurRegionOverlayWindow(
            on_region_changed=self.blurRegionChanged.emit,
            on_edit_finished=self.blurEditFinished.emit,
            parent=self._overlay_host,
            on_edit_started=self.blurEditStarted.emit,
        )
        self._overlay_host.attach_child(self.blur_overlay)
        self._blur_event_filter_installed = False
        self.mask_overlay = _MaskRegionOverlayWindow(
            on_region_changed=self.maskRegionChanged.emit,
            on_edit_finished=self.maskEditFinished.emit,
            parent=self._overlay_host,
            on_edit_started=self.maskEditStarted.emit,
        )
        self._overlay_host.attach_child(self.mask_overlay)
        # Forward the overlay's internal delete signal to the public
        # MpvVideoView.maskDeleted signal so the main window can react
        # to X-button clicks on the mask overlay. Without this the
        # maskDeleted signal is emitted but nothing listens, so the
        # layer is never removed from the timeline.
        self.mask_overlay.maskDeleted.connect(self.maskDeleted.emit)
        self.crop_overlay = _CropRegionOverlayWindow(
            on_region_changed=self.cropRegionChanged.emit,
            on_edit_finished=self.cropEditFinished.emit,
            parent=self._overlay_host,
        )
        self.crop_overlay.set_logical_visible(False)
        self.crop_overlay.set_editable(False)
        self._overlay_host.attach_child(self.crop_overlay)
        self._blur_overlay = self.blur_overlay
        self._mask_overlay = self.mask_overlay
        self._logo_overlay = getattr(self, "logo_overlay", None)
        self._text_overlay = self.text_overlay
        self.ratio_badge = QLabel(self)
        self.ratio_badge.setObjectName("previewRatioBadge")
        self.ratio_badge.setAlignment(Qt.AlignCenter)
        self.ratio_badge.setStyleSheet(
            "QLabel#previewRatioBadge {"
            "background-color: rgba(12, 24, 38, 210);"
            "color: rgb(183, 227, 255);"
            "padding: 4px 9px;"
            "border-radius: 9px;"
            "font-weight: 600;"
            "}"
        )
        self.ratio_badge.hide()
        # Do not call self.video_surface.show() or winId() here. It will be shown naturally in
        # showEvent() once the main window is displayed, avoiding an orphan native surface.
        self._sync_preview_stack()

    def _sync_aux_overlays(self):
        if hasattr(self, "blur_overlay") and self.blur_overlay is not None:
            self.blur_overlay.sync_to_view()
        if hasattr(self, "mask_overlay") and self.mask_overlay is not None:
            self.mask_overlay.sync_to_view()
        if hasattr(self, "crop_overlay") and self.crop_overlay is not None:
            self.crop_overlay.sync_to_view()
        if getattr(self, "logo_overlay", None) is not None:
            self.logo_overlay.sync_to_view()
        if getattr(self, "text_overlay", None) is not None:
            self.text_overlay.sync_to_view()
        if getattr(self, "pip_overlay", None) is not None:
            self.pip_overlay.sync_to_view()
        self._sync_overlay_stack_order()

    def _sync_overlay_stack_order(self):
        explicit_order = getattr(self, "overlay_order", ())
        order = explicit_order or ("mask", "logo", "text")
        overlays = [getattr(self, "blur_overlay", None), getattr(self, "pip_overlay", None)]
        overlays.extend(getattr(self, group + "_overlay", None) for group in order)
        valid_overlays = [o for o in overlays if o is not None and _is_valid_qobject(o)]
        subtitle = getattr(self, "subtitle_item", None)
        if subtitle is not None and _is_valid_qobject(subtitle):
            valid_overlays.append(subtitle)
        host = getattr(self, "_overlay_host", None)
        if _should_suppress_overlay(self):
            self._applied_overlay_stack = None
            if host is not None and _is_valid_qobject(host):
                try:
                    host.hide()
                except Exception:
                    pass
            for o in valid_overlays:
                try:
                    o.hide()
                except Exception:
                    pass
            return

        if host is not None and _is_valid_qobject(host):
            host.update_visibility_and_input(sync_geometry=True)

        visible = [o for o in valid_overlays if o.isVisible()]
        if host is not None and _is_valid_qobject(host) and host.isVisible() and not host.is_embedded() and visible:
            try:
                host.raise_()
            except Exception:
                pass
        if explicit_order:
            # Subtitles can show, hide or move at each cue. Raising every
            # native overlay in response briefly exposes an obscured logo
            # before the mask window is raised again.
            decorations = tuple(o for o in visible if o is not subtitle)
            if decorations != getattr(self, "_applied_overlay_stack", None):
                for overlay in decorations:
                    overlay.installEventFilter(self)
                    overlay.raise_()
                self._applied_overlay_stack = decorations
            if subtitle in visible:
                subtitle.raise_()
        else:
            self._applied_overlay_stack = None
            editable = next((o for o in reversed(visible) if getattr(o, "_editable", False)), None)
            for overlay in visible:
                overlay.raise_()
            if editable is not None:
                editable.raise_()

        popup = QApplication.activePopupWidget()
        if _is_own_popup_menu(self, popup):
            popup.raise_()

    def set_blur_region_editable(self, editable: bool):
        self.set_blur_edit_enabled(editable)

    def set_logo_editable(self, editable: bool):
        if getattr(self, "logo_overlay", None) is not None:
            self.logo_overlay.set_editable(editable)
        self._sync_overlay_stack_order()

    def set_mask_editable(self, editable: bool):
        if getattr(self, "mask_overlay", None) is not None:
            self.mask_overlay.set_editable(editable)
        self._sync_overlay_stack_order()

    def set_subtitle_editable(self, editable: bool):
        if getattr(self, "subtitle_item", None) is not None:
            self.subtitle_item.set_editable(editable)
        self._sync_overlay_stack_order()

    def set_text_layer_editable(self, editable: bool):
        if getattr(self, "text_overlay", None) is not None:
            self.text_overlay.set_editable(editable)
        self._sync_overlay_stack_order()

    def _sync_preview_stack(self):
        self._update_preview_clip_mask()
        self._update_video_surface_mask()
        self.video_surface.lower()
        self._sync_overlay_stack_order()
        host = getattr(self, "_overlay_host", None)
        if host is not None and _is_valid_qobject(host) and host.is_embedded():
            host.raise_()
        self.ratio_badge.raise_()

    def _update_preview_clip_mask(self):
        """Clip native MPV content to the rounded preview frame on Windows."""
        size = self.size()
        if size.width() <= 0 or size.height() <= 0:
            return
        if getattr(self, "_last_preview_clip_mask_size", None) == size:
            return
        try:
            bitmap = QBitmap(size)
            bitmap.fill(Qt.color0)
            painter = QPainter(bitmap)
            painter.setRenderHint(QPainter.Antialiasing, True)
            painter.setBrush(Qt.color1)
            painter.setPen(Qt.NoPen)
            painter.drawRoundedRect(self.rect().adjusted(1, 1, -1, -1), 10, 10)
            painter.end()
            self.setMask(bitmap)
            self._last_preview_clip_mask_size = QSize(size)
        except Exception:
            # Masking is cosmetic; never prevent video playback if a native
            # window platform does not support it.
            pass

    def _update_video_surface_mask(self):
        """Round the native MPV child so it follows the device-frame corners."""
        size = self.video_surface.size()
        if size.width() <= 0 or size.height() <= 0:
            return
        if getattr(self, "_last_video_surface_mask_size", None) == size:
            return
        try:
            bitmap = QBitmap(size)
            bitmap.fill(Qt.color0)
            painter = QPainter(bitmap)
            painter.setRenderHint(QPainter.Antialiasing, True)
            painter.setBrush(Qt.color1)
            painter.setPen(Qt.NoPen)
            painter.drawRoundedRect(self.video_surface.rect().adjusted(1, 1, -1, -1), 8, 8)
            painter.end()
            self.video_surface.setMask(bitmap)
            self._last_video_surface_mask_size = QSize(size)
        except Exception:
            pass

    def set_text_layers(self, layers, active_id=""):
        """Update every ordinary text layer visible above the MPV surface."""
        if self.text_overlay is None:
            host = getattr(self, "_overlay_host", None)
            self.text_overlay = _TextLayerOverlayWindow(parent=host)
            if host is not None:
                host.attach_child(self.text_overlay)
            self._text_overlay = self.text_overlay
            self.text_overlay.attach_to_view(self)
            self.text_overlay.layerSelected.connect(self.textLayerSelected.emit)
            self.text_overlay.layerMoved.connect(self.textLayerMoved.emit)
        self.text_overlay.set_items(layers, active_id)
        self._sync_overlay_stack_order()

    def set_pip_items(self, items: list[dict], *, active_id: str = "", editable: bool = False):
        """Show live PiP frames; create the overlay only when needed."""
        if not items:
            self.clear_pip()
            return
        overlay = getattr(self, "pip_overlay", None)
        if overlay is None or not _is_valid_qobject(overlay):
            host = getattr(self, "_overlay_host", None)
            overlay = _PipLayerOverlayWindow(parent=host)
            if host is not None and _is_valid_qobject(host):
                host.attach_child(overlay)
            self.pip_overlay = overlay
            overlay.attach_to_view(self)
            overlay.pipRectChanged.connect(self.pipRectChanged.emit)
            overlay.pipEditFinished.connect(self.pipEditFinished.emit)
        overlay.set_items(items, active_id=active_id, editable=editable)
        self._sync_overlay_stack_order()

    def clear_pip(self):
        overlay = getattr(self, "pip_overlay", None)
        if overlay is not None and _is_valid_qobject(overlay):
            overlay.clear_items()

    def set_video_dimensions(
        self,
        width: int,
        height: int,
        *,
        display_width: int | None = None,
        display_height: int | None = None,
    ):
        self.video_source_width = max(0, int(width or 0))
        self.video_source_height = max(0, int(height or 0))
        self.video_display_width = max(0, int(display_width or width or 0))
        self.video_display_height = max(0, int(display_height or height or 0))
        self.video_surface.setGeometry(self._video_surface_rect())
        self._sync_preview_stack()
        self._update_ratio_badge()
        self._last_subtitle_reposition_state = None
        self.reposition_subtitle()
        if getattr(self, "blur_overlay", None) is not None:
            self.blur_overlay.sync_to_view()
        if getattr(self, "mask_overlay", None) is not None:
            self.mask_overlay.sync_to_view()
        if getattr(self, "logo_overlay", None) is not None:
            self.logo_overlay.sync_to_view()
        if getattr(self, "text_overlay", None) is not None:
            self.text_overlay.sync_to_view()
        if getattr(self, "crop_overlay", None) is not None:
            self.crop_overlay.sync_to_view()

    def _effective_display_dimensions(self) -> tuple[int, int]:
        return (
            int(getattr(self, "video_display_width", 0) or getattr(self, "video_source_width", 0) or 0),
            int(getattr(self, "video_display_height", 0) or getattr(self, "video_source_height", 0) or 0),
        )

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.video_surface.setGeometry(self._video_surface_rect())
        self._sync_preview_stack()
        self._last_subtitle_reposition_state = None
        host = getattr(self, "_overlay_host", None)
        if host is not None and _is_valid_qobject(host):
            host.sync_to_view()
        self.reposition_subtitle()
        self._update_ratio_badge()
        self.blur_overlay.sync_to_view()
        self.mask_overlay.sync_to_view()
        if self.text_overlay is not None:
            self.text_overlay.sync_to_view()
            win = self.window()
            is_loading = getattr(win, "_project_loading_in_progress", False)
            if self.text_overlay._items and not self.text_overlay._suppressed and not is_loading:
                self.text_overlay.show()
                self._sync_overlay_stack_order()
        self.update()

    def moveEvent(self, event):
        super().moveEvent(event)
        host = getattr(self, "_overlay_host", None)
        if host is not None and _is_valid_qobject(host):
            host.sync_to_view()
        if _overlay_host_for(self.subtitle_item) is None:
            self.reposition_subtitle()
        if _overlay_host_for(self.blur_overlay) is None:
            self.blur_overlay.sync_to_view()
        if _overlay_host_for(self.mask_overlay) is None:
            self.mask_overlay.sync_to_view()

    def showEvent(self, event):
        super().showEvent(event)
        self._applied_overlay_stack = None
        if not self._blur_event_filter_installed and _overlay_host_for(self.blur_overlay) is None:
            self._blur_event_filter_installed = True
            _win = self.window()
            if _win:
                _win.installEventFilter(self.blur_overlay)
        if not self._subtitle_event_filter_installed:
            self._subtitle_event_filter_installed = True
            _win = self.window()
            if _win:
                _win.installEventFilter(self)
        win = self.window()
        is_loading = getattr(win, "_project_loading_in_progress", False)
        self.video_surface.setGeometry(self._video_surface_rect())
        self.video_surface.setVisible(not is_loading)
        host = getattr(self, "_overlay_host", None)
        if host is not None and _is_valid_qobject(host):
            host.sync_to_view()
        self._sync_preview_stack()
        self._update_ratio_badge()
        self.reposition_subtitle()
        # Optional overlays may be restored before the native video surface
        # receives its final geometry. Reconnect their visible content now;
        # selection continues to control only edit chrome.
        if not is_loading:
            if self.text_overlay is not None and self.text_overlay._items and not self.text_overlay._suppressed:
                self.text_overlay.sync_to_view()
                self.text_overlay.show()
            if (self._logo_track_visible
                    and getattr(self, "logo_overlay", None) is not None
                    and getattr(self.logo_overlay, "_regions", None)):
                self.logo_overlay.sync_to_view()
                self.logo_overlay.show()
            if self._subtitle_track_visible and self.subtitle_item.current_text:
                self.subtitle_item.show()
        self.blur_overlay.sync_to_view()
        self.mask_overlay.sync_to_view()
        self._sync_overlay_stack_order()

    def eventFilter(self, watched, event):
        try:
            import shiboken6
            if not shiboken6.isValid(self):
                return False
        except Exception:
            pass
        try:
            if event.type() == QEvent.Hide and watched in (getattr(self, "_applied_overlay_stack", None) or ()):
                self._applied_overlay_stack = None
            if watched is self.window():
                event_type = event.type()
                if event_type == QEvent.WindowActivate:
                    self._applied_overlay_stack = None
                    QTimer.singleShot(0, lambda: self._restore_subtitle_overlay() if _is_valid_qobject(self) else None)
                    QTimer.singleShot(60, lambda: self._restore_subtitle_overlay() if _is_valid_qobject(self) else None)
                else:
                    blocked_type = getattr(QEvent.Type, "WindowBlocked", None)
                    if event_type != QEvent.WindowDeactivate and event_type != blocked_type:
                        return False
                    active_win = QApplication.activeWindow()
                    if (
                        (event_type == QEvent.WindowDeactivate and active_win is watched)
                        or _is_own_overlay_window(self, active_win)
                        or _is_own_popup_menu(self, active_win)
                        or _is_own_popup_menu(self, QApplication.activePopupWidget())
                    ):
                        return False
                    host = getattr(self, "_overlay_host", None)
                    if host is not None and _is_valid_qobject(host):
                        host.hide()
                    self.subtitle_item.hide()
                    if self.text_overlay is not None:
                        self.text_overlay.hide()
        except (RuntimeError, ReferenceError):
            return False
        return False

    def _restore_subtitle_overlay(self):
        if not _is_valid_qobject(self) or not self.isVisible():
            return
        win = self.window()
        if getattr(win, "_project_loading_in_progress", False):
            return
        modal = QApplication.activeModalWidget()
        if modal is not None and modal.isVisible():
            return

        host = getattr(self, "_overlay_host", None)
        if host is not None and _is_valid_qobject(host):
            host._suppressed = False
            host.sync_to_view()

        for attr in ("blur_overlay", "mask_overlay", "logo_overlay", "crop_overlay"):
            ov = getattr(self, attr, None)
            if ov is not None and _is_valid_qobject(ov):
                ov._suspended = False
                ov.attach_to_view(self)
                ov.sync_to_view()

        if self.text_overlay is not None and _is_valid_qobject(self.text_overlay):
            self.text_overlay._suppressed = False
            if self.text_overlay._items:
                self.text_overlay.sync_to_view()
                self.text_overlay.show()

        if self._subtitle_track_visible and self.subtitle_item.current_text:
            self.reposition_subtitle()
            self.subtitle_item.show()

        self._sync_overlay_stack_order()

    def set_subtitle_track_visible(self, visible: bool):
        """Set logical TS1 visibility independently of native window focus."""
        self._subtitle_track_visible = bool(visible)
        win = self.window()
        if getattr(win, "_project_loading_in_progress", False) or not self._subtitle_track_visible:
            self.subtitle_item.hide()
        elif self.subtitle_item.current_text and self.isVisible():
            self.reposition_subtitle()
            self.subtitle_item.show()
            self.subtitle_item.raise_()
        self._sync_overlay_stack_order()

    def set_logo_track_visible(self, visible: bool):
        """Preserve L1 Hide/Show across native surface show/focus events."""
        self._logo_track_visible = bool(visible)
        overlay = getattr(self, "logo_overlay", None)
        if overlay is None:
            return
        if hasattr(overlay, "set_logical_visible"):
            overlay.set_logical_visible(self._logo_track_visible)

    def set_subtitle_render_dimensions(self, width: int, height: int):
        self.subtitle_render_width = max(0, int(width or 0))
        self.subtitle_render_height = max(0, int(height or 0))
        self.reposition_subtitle()

    def closeEvent(self, event):
        self._hide_all_overlays()
        host = getattr(self, "_overlay_host", None)
        if host is not None and _is_valid_qobject(host) and not host.is_embedded():
            try:
                host.close()
            except Exception:
                pass
        super().closeEvent(event)

    def hideEvent(self, event):
        self._hide_all_overlays()
        super().hideEvent(event)

    def _hide_all_overlays(self):
        host = getattr(self, "_overlay_host", None)
        if host is not None and _is_valid_qobject(host):
            try:
                host.hide()
            except Exception:
                pass
        for attr in ("subtitle_item", "blur_overlay", "mask_overlay", "logo_overlay", "text_overlay", "crop_overlay"):
            overlay = getattr(self, attr, None)
            if overlay is not None and _is_valid_qobject(overlay):
                try:
                    overlay.hide()
                except Exception:
                    pass

    def set_preview_aspect_ratio(self, aspect_key: str):
        self.preview_aspect_key = str(aspect_key or "source").strip().lower() or "source"
        self.video_surface.setGeometry(self._video_surface_rect())
        self._sync_preview_stack()
        self._update_ratio_badge()
        self.reposition_subtitle()
        self.blur_overlay.sync_to_view()
        self.mask_overlay.sync_to_view()
        if getattr(self, "logo_overlay", None) is not None:
            self.logo_overlay.sync_to_view()
        if self.text_overlay is not None:
            self.text_overlay.sync_to_view()
        if getattr(self, "crop_overlay", None) is not None:
            self.crop_overlay.sync_to_view()
        self.update()

    def set_preview_scale_mode(self, scale_mode: str):
        self.preview_scale_mode = str(scale_mode or "fit").strip().lower() or "fit"
        self.video_surface.setGeometry(self._video_surface_rect())
        self._sync_preview_stack()
        self._update_ratio_badge()
        self.reposition_subtitle()
        self.blur_overlay.sync_to_view()
        self.mask_overlay.sync_to_view()
        if getattr(self, "logo_overlay", None) is not None:
            self.logo_overlay.sync_to_view()
        if self.text_overlay is not None:
            self.text_overlay.sync_to_view()
        self.update()
        self.reposition_subtitle()
        self.blur_overlay.sync_to_view()
        self.mask_overlay.sync_to_view()
        if self.text_overlay is not None:
            self.text_overlay.sync_to_view()
        if getattr(self, "crop_overlay", None) is not None:
            self.crop_overlay.sync_to_view()
        self.update()

    def set_preview_fill_focus(self, focus_x: float, focus_y: float):
        self.preview_fill_focus_x = max(0.0, min(1.0, float(focus_x)))
        self.preview_fill_focus_y = max(0.0, min(1.0, float(focus_y)))
        self.video_surface.setGeometry(self._video_surface_rect())
        self._sync_preview_stack()
        self._update_ratio_badge()
        self.reposition_subtitle()
        self.blur_overlay.sync_to_view()
        self.mask_overlay.sync_to_view()
        if getattr(self, "logo_overlay", None) is not None:
            self.logo_overlay.sync_to_view()
        if self.text_overlay is not None:
            self.text_overlay.sync_to_view()
        self.update()

    def _video_surface_rect(self):
        """Keep the native MPV child clipped to the selected output canvas.

        For Fill, the source is zoomed/cropped by MPV inside this canvas. The
        normalized overlay geometry still uses ``get_video_content_rect`` so
        Blur/Mask/Text/Logo remain aligned with the visible source area.
        """
        is_fill = str(getattr(self, "preview_scale_mode", "fit") or "fit").strip().lower() == "fill"
        if is_fill or getattr(self, "video_layout", None):
            rect = self.get_preview_canvas_rect().toRect()
        else:
            rect = self.get_video_content_rect().toRect()
        # Leave the simulated device/frame stroke visible on both sides.
        # Floating canvas coordinates can round asymmetrically on odd pixel
        # widths, so use a symmetric one-pixel inset for the native surface.
        inset = 2 if is_fill else 1
        return rect.adjusted(inset, inset, -inset, -inset) if rect.width() > inset * 2 and rect.height() > inset * 2 else rect

    def reset_preview_fill_focus(self):
        self.set_preview_fill_focus(0.5, 0.5)

    def get_preview_fill_focus(self) -> tuple[float, float]:
        return (float(self.preview_fill_focus_x), float(self.preview_fill_focus_y))

    def _update_ratio_badge(self):
        aspect_key = str(getattr(self, "preview_aspect_key", "source") or "source").strip().lower()
        if aspect_key == "source":
            self.ratio_badge.hide()
            return
        self.ratio_badge.setText(aspect_key.removeprefix("size:").upper())
        self.ratio_badge.adjustSize()
        margin = 10
        canvas_rect = self.get_preview_canvas_rect().toRect()
        x_pos = canvas_rect.right() - self.ratio_badge.width() - margin
        y_pos = canvas_rect.top() + margin
        self.ratio_badge.move(max(margin, x_pos), max(margin, y_pos))
        self.ratio_badge.raise_()
        self.ratio_badge.show()

    def _resolve_canvas_aspect_ratio(self) -> float | None:
        from app.output_geometry import canvas_ratio
        ratio = canvas_ratio(getattr(self, "preview_aspect_key", "source"))
        if ratio:
            return ratio[0] / ratio[1]
        getter = getattr(self, "_effective_display_dimensions", None)
        if callable(getter):
            display_w, display_h = getter()
        else:
            display_w = getattr(self, "video_display_width", 0) or getattr(self, "video_source_width", 0) or 0
            display_h = getattr(self, "video_display_height", 0) or getattr(self, "video_source_height", 0) or 0
        if display_w and display_h:
            return display_w / display_h
        return None

    def get_preview_canvas_rect(self) -> QRectF:
        view_w, view_h = float(self.width()), float(self.height())
        if view_w <= 0 or view_h <= 0:
            return QRectF(0, 0, 0, 0)
        canvas_ratio = self._resolve_canvas_aspect_ratio()
        if not canvas_ratio:
            return QRectF(0, 0, view_w, view_h)

        view_ratio = view_w / view_h if view_h else canvas_ratio
        if canvas_ratio > view_ratio:
            content_w = view_w
            content_h = view_w / canvas_ratio
            offset_x = 0.0
            offset_y = (view_h - content_h) / 2.0
        else:
            content_h = view_h
            content_w = view_h * canvas_ratio
            offset_x = (view_w - content_w) / 2.0
            offset_y = 0.0
        return QRectF(offset_x, offset_y, content_w, content_h)

    def get_video_content_rect(self) -> QRectF:
        canvas_rect = self.get_preview_canvas_rect()
        if canvas_rect.width() <= 0 or canvas_rect.height() <= 0:
            return QRectF(0, 0, 0, 0)
        getter = getattr(self, "_effective_display_dimensions", None)
        if callable(getter):
            display_w, display_h = getter()
        else:
            display_w = int(getattr(self, "video_display_width", 0) or getattr(self, "video_source_width", 0) or 0)
            display_h = int(getattr(self, "video_display_height", 0) or getattr(self, "video_source_height", 0) or 0)
        if not display_w or not display_h:
            return canvas_rect

        if getattr(self, "video_layout", None):
            from app.video_layout import geometry
            _, (x, y, w, h) = geometry(self.video_layout, canvas_rect.width(), canvas_rect.height(),
                display_w, display_h, self.preview_scale_mode, self.get_preview_fill_focus())
            return QRectF(canvas_rect.left()+x, canvas_rect.top()+y, w, h)
        source_ratio = display_w / display_h
        canvas_ratio = canvas_rect.width() / canvas_rect.height() if canvas_rect.height() else source_ratio
        scale_mode = str(getattr(self, "preview_scale_mode", "fit") or "fit").strip().lower()
        if scale_mode == "fill":
            if source_ratio > canvas_ratio:
                content_h = canvas_rect.height()
                content_w = content_h * source_ratio
                overflow_w = max(0.0, content_w - canvas_rect.width())
                offset_x = canvas_rect.left() - overflow_w * float(getattr(self, "preview_fill_focus_x", 0.5))
                offset_y = canvas_rect.top()
            else:
                content_w = canvas_rect.width()
                content_h = content_w / source_ratio
                offset_x = canvas_rect.left()
                overflow_h = max(0.0, content_h - canvas_rect.height())
                offset_y = canvas_rect.top() - overflow_h * float(getattr(self, "preview_fill_focus_y", 0.5))
        else:
            if source_ratio > canvas_ratio:
                content_w = canvas_rect.width()
                content_h = content_w / source_ratio
                offset_x = canvas_rect.left()
                offset_y = canvas_rect.top() + (canvas_rect.height() - content_h) / 2.0
            else:
                content_h = canvas_rect.height()
                content_w = content_h * source_ratio
                offset_x = canvas_rect.left() + (canvas_rect.width() - content_w) / 2.0
                offset_y = canvas_rect.top()
        return QRectF(offset_x, offset_y, content_w, content_h)

    def reposition_subtitle(self):
        item = self.subtitle_item
        if not _is_valid_qobject(self) or not _is_valid_qobject(item):
            return
        if not item.isVisible() and not getattr(item, "current_text", "") and not getattr(item, "_editable", False):
            return
        if _should_suppress_overlay(self):
            self._last_subtitle_reposition_state = None
            item.hide()
            return

        from ui.utils.video_geometry import layer_bounds_rect as visible_video_rect
        rect = visible_video_rect(self)
        if rect.width() <= 0 or rect.height() <= 0:
            return

        # Match the ASS export safe area: its 60px left/right margins live in
        # source-video coordinates, not in the much smaller preview widget.
        # Treating preview pixels as source pixels made the live layer far too
        # narrow on portrait previews and therefore wrapped extra lines.
        source_w = max(1, int(self.subtitle_render_width or self.video_source_width or rect.width()))
        source_h = max(1, int(self.subtitle_render_height or self.video_source_height or rect.height()))
        scale_x = rect.width() / source_w
        scale_y = rect.height() / source_h
        side_margin_px = 60 * scale_x

        desired_width = max(1, min(int(rect.width() - 2 * side_margin_px), int((source_w - 120) * scale_x)))
        item.set_layout_width(desired_width)

        item_w, item_h = item.W, item.H
        left_pad = rect.left() + side_margin_px
        right_limit = rect.right() - item_w - side_margin_px

        if item.custom_position_enabled:
            eff_x_pct = item._drag_x_pct if (getattr(item, "_drag_active", False) and getattr(item, "_drag_x_pct", None) is not None) else float(item.custom_x_percent)
            eff_y_pct = item._drag_y_pct if (getattr(item, "_drag_active", False) and getattr(item, "_drag_y_pct", None) is not None) else float(item.custom_y_percent)
            x_pos = rect.left() + (rect.width() * eff_x_pct / 100.0) - (item_w / 2.0)
            y_pos = rect.top() + (rect.height() * eff_y_pct / 100.0) - (item_h / 2.0)
        else:
            if item.alignment == "Bottom Left":
                x_pos = left_pad
            elif item.alignment == "Bottom Right":
                x_pos = right_limit
            else:
                x_pos = rect.left() + (rect.width() - item_w) / 2

            x_pos += item.x_offset * scale_x
            if item.alignment == "Top Center":
                y_pos = rect.top() + (item.bottom_offset * scale_y)
            elif item.alignment == "Center":
                y_pos = rect.top() + (rect.height() - item_h) / 2 + (item.bottom_offset * scale_y)
            else:
                y_pos = rect.bottom() - item_h - (item.bottom_offset * scale_y)

        if item.custom_position_enabled:
            # Match the drag anchor rule above: a subtitle may be positioned
            # anywhere across the canvas, including flush to an edge.  The
            # wide wrap widget is allowed to extend beyond the canvas so it
            # does not artificially restrict the anchor to the centre.
            x_pos = max(rect.left() - item_w / 2.0, min(x_pos, rect.right() - item_w / 2.0))
            y_pos = max(rect.top() - item_h / 2.0, min(y_pos, rect.bottom() - item_h / 2.0))
        else:
            x_pos = max(left_pad - item_w, min(x_pos, rect.right() + item_w))
            y_min = rect.top() - item_h
            y_max = rect.bottom()
            y_pos = max(y_min, min(y_pos, y_max))

        raw_box = QRect(int(round(x_pos)), int(round(y_pos)), int(round(item_w)), int(round(item_h)))
        # Let a selected caption remain editable beyond the output frame in
        # the preview matte. Playback/export still clip to the output canvas.
        editing_overflow = getattr(item, "_editable", False)
        visible_canvas = _clipped_view_local_rect(self, self.rect() if editing_overflow else rect)
        if visible_canvas.width() <= 2 or visible_canvas.height() <= 2:
            self._last_subtitle_reposition_state = None
            item.hide()
            return

        clipped_box = raw_box.intersected(visible_canvas)
        if clipped_box.width() <= 0 or clipped_box.height() <= 0:
            self._last_subtitle_reposition_state = None
            item.hide()
            return

        item._offset_x = float(raw_box.left() - clipped_box.left())
        item._offset_y = float(raw_box.top() - clipped_box.top())
        item._canvas_size = rect.size().toSize()

        host = _overlay_host_for(item)
        if item.is_top_level_overlay():
            target_position = self.mapToGlobal(clipped_box.topLeft())
        elif host is not None:
            host.sync_to_view()
            target_position = clipped_box.topLeft() - host.clipped_origin()
        else:
            target_position = clipped_box.topLeft()
        target_size = (int(clipped_box.width()), int(clipped_box.height()))
        current_size = (item.width(), item.height())
        if item.pos() != target_position:
            item.move(target_position)
        if current_size != target_size:
            item.setFixedSize(*target_size)
        reposition_state = (
            target_position.x(),
            target_position.y(),
            target_size,
            round(float(item._offset_x), 2),
            round(float(item._offset_y), 2),
            item._canvas_size.width(),
            item._canvas_size.height(),
            bool(item.isVisible()),
            bool(getattr(item, "_editable", False)),
            bool(getattr(item, "render_text", True)),
        )
        if reposition_state == getattr(self, "_last_subtitle_reposition_state", None) and item.isVisible():
            return
        self._last_subtitle_reposition_state = reposition_state
        item.sync_to_view()
        item.update()
        self._sync_overlay_stack_order()

    def _can_drag_framing(self) -> bool:
        if not bool(getattr(self, "_preview_framing_edit_enabled", False)):
            return False
        if str(getattr(self, "preview_scale_mode", "fit") or "fit").strip().lower() != "fill":
            return False
        canvas_rect = self.get_preview_canvas_rect()
        content_rect = self.get_video_content_rect()
        return content_rect.width() > canvas_rect.width() + 0.5 or content_rect.height() > canvas_rect.height() + 0.5

    def set_preview_framing_edit_enabled(self, enabled: bool):
        """Opt in to Fill-focus dragging from a dedicated future tool only."""
        self._preview_framing_edit_enabled = bool(enabled)
        if not self._preview_framing_edit_enabled:
            self._framing_drag_active = False
            self.unsetCursor()

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton and self._can_drag_framing():
            pos = QPointF(event.position())
            if self.get_preview_canvas_rect().contains(pos):
                self._framing_drag_active = True
                self._framing_drag_start = pos
                self._framing_drag_focus = self.get_preview_fill_focus()
                self.setCursor(Qt.ClosedHandCursor)
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._framing_drag_active:
            pos = QPointF(event.position())
            canvas_rect = self.get_preview_canvas_rect()
            content_rect = self.get_video_content_rect()
            dx = pos.x() - self._framing_drag_start.x()
            dy = pos.y() - self._framing_drag_start.y()
            focus_x, focus_y = self._framing_drag_focus
            overflow_w = max(0.0, content_rect.width() - canvas_rect.width())
            overflow_h = max(0.0, content_rect.height() - canvas_rect.height())
            if overflow_w > 0.0:
                focus_x = max(0.0, min(1.0, focus_x - (dx / overflow_w)))
            if overflow_h > 0.0:
                focus_y = max(0.0, min(1.0, focus_y - (dy / overflow_h)))
            self.set_preview_fill_focus(focus_x, focus_y)
            self.framingChanged.emit(focus_x, focus_y)
            event.accept()
            return
        if self._can_drag_framing():
            self.setCursor(Qt.OpenHandCursor)
        else:
            self.unsetCursor()
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if self._framing_drag_active and event.button() == Qt.LeftButton:
            self._framing_drag_active = False
            if self._can_drag_framing():
                self.setCursor(Qt.OpenHandCursor)
            else:
                self.unsetCursor()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def paintEvent(self, event):
        super().paintEvent(event)
        canvas_rect = self.get_preview_canvas_rect()
        if canvas_rect.width() <= 0 or canvas_rect.height() <= 0:
            return

        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)

        outer = QPainterPath()
        outer.addRect(QRectF(self.rect()))
        inner = QPainterPath()
        inner.addRoundedRect(canvas_rect, 12, 12)
        matte = outer.subtracted(inner)
        painter.fillPath(matte, QColor(2, 8, 16, 190))
        painter.setPen(QPen(QColor(78, 117, 158, 180), 1.5))
        painter.drawRoundedRect(canvas_rect, 12, 12)

    def set_blur_edit_enabled(self, enabled: bool):
        self.blur_overlay.attach_to_view(self)
        self.blur_overlay.set_editable(bool(enabled))
        self.blur_overlay.sync_to_view()
        self._sync_overlay_stack_order()

    def add_blur_region(self):
        self.blur_overlay.attach_to_view(self)
        self.blur_overlay.add_region()

    def set_blur_regions_normalized(self, regions):
        self.blur_overlay.attach_to_view(self)
        self.blur_overlay.set_regions(regions)
        self._sync_overlay_stack_order()

    def set_blur_active_index(self, index: int):
        """Choose the sole editable B1 region; all others remain visible."""
        self.blur_overlay.set_active_index(index)

    def set_crop_edit_enabled(self, enabled: bool, rect: dict | None = None):
        self.crop_overlay.attach_to_view(self)
        if enabled:
            r = rect if isinstance(rect, dict) else {"x": 0.0, "y": 0.0, "width": 1.0, "height": 1.0}
            self.crop_overlay.set_regions([r])
            self.crop_overlay.set_active_index(0)
        self.crop_overlay.set_logical_visible(bool(enabled))
        self.crop_overlay.set_editable(bool(enabled))
        self.crop_overlay.sync_to_view()
        self._sync_overlay_stack_order()

    def get_crop_region_normalized(self) -> dict | None:
        overlay = getattr(self, "crop_overlay", None)
        regions = getattr(overlay, "_regions", None) if overlay is not None else None
        if not regions:
            return None
        rect = regions[0]
        return {
            "x": float(rect.x()),
            "y": float(rect.y()),
            "width": float(rect.width()),
            "height": float(rect.height()),
        }

    def set_blur_track_visible(self, visible: bool):
        self.blur_overlay.set_logical_visible(bool(visible))

    def set_mask_track_visible(self, visible: bool):
        self.mask_overlay.set_logical_visible(bool(visible))

    def set_overlays_review_mode(self, in_review: bool):
        for attr in ("blur_overlay", "mask_overlay", "logo_overlay", "text_overlay", "crop_overlay"):
            ov = getattr(self, attr, None)
            if ov is not None and hasattr(ov, "set_review_mode"):
                ov.set_review_mode(bool(in_review))
        host = getattr(self, "_overlay_host", None)
        if host is not None and _is_valid_qobject(host):
            host.update_visibility_and_input(sync_geometry=False)

    def clear_blur_region(self):
        self.blur_overlay.clear_region()
        self.blurRegionChanged.emit()

    # --- Mask / M1 overlay ---
    def add_mask_region(self, *, x: float = 0.3, y: float = 0.3,
                        w: float = 0.4, h: float = 0.2,
                        color: str | QColor = "#c98c5a"):
        self.mask_overlay.attach_to_view(self)
        self.mask_overlay.add_mask(x, y, w, h)
        self.mask_overlay.set_fill_color(color)
        self.mask_overlay.set_editable(True)
        self.mask_overlay.sync_to_view()
        self._sync_overlay_stack_order()

    def set_mask_region(self, *, x: float, y: float, w: float, h: float,
                        color: str | QColor | None = None,
                        editable: bool = True):
        self.mask_overlay.attach_to_view(self)
        self.mask_overlay.set_mask_rect(x, y, w, h)
        if color is not None:
            self.mask_overlay.set_fill_color(color)
        self.mask_overlay.set_editable(bool(editable))
        self.mask_overlay.sync_to_view()
        self._sync_overlay_stack_order()

    def set_mask_regions(self, regions, *, active_index: int = 0,
                         editable: bool = True):
        """Show all mask outlines and make one selected M1 layer editable."""
        self.mask_overlay.attach_to_view(self)
        self.mask_overlay.set_mask_regions(regions, active_index)
        self.mask_overlay.set_editable(bool(editable))
        self.mask_overlay.sync_to_view()
        self._sync_overlay_stack_order()

    def clear_mask_region(self):
        self.mask_overlay.set_editable(False)
        self.mask_overlay.clear_region()

    # --- Logo / Watermark overlay ---
    def set_logo(self, path: str, x: float, y: float, w: float, h: float):
        """Show the logo overlay at the given normalized position/size.

        The overlay reuses the blur overlay structure, so it supports
        drag-to-move and corner-resize. Layer deletion is handled by the
        shared timeline Delete button. Connect to logoMoved to react to
        position changes.
        """
        if not hasattr(self, "logo_overlay") or self.logo_overlay is None:
            def _on_logo_region_changed():
                if not hasattr(self, "logo_overlay") or self.logo_overlay is None:
                    return
                r = self.logo_overlay.get_logo_rect()
                if r.width() > 0 and r.height() > 0:
                    self.logoMoved.emit(r.x(), r.y(), r.width(), r.height())
            host = getattr(self, "_overlay_host", None)
            self.logo_overlay = _LogoRegionOverlayWindow(
                on_region_changed=_on_logo_region_changed,
                on_edit_finished=self.logoEditFinished.emit,
                parent=host,
            )
            if host is not None:
                host.attach_child(self.logo_overlay)
            self.logo_overlay.logoDeleted.connect(self.logoDeleted.emit)
        self.logo_overlay.set_pixmap(path)
        self.logo_overlay.add_logo(x, y, w, h)
        self.logo_overlay.set_editable(True)
        self.logo_overlay.attach_to_view(self)
        self.logo_overlay.sync_to_view()
        self._logo_overlay = self.logo_overlay
        self._sync_overlay_stack_order()
        # Delayed sync in case the view geometry isn't ready yet
        logo_ov = self.logo_overlay
        QTimer.singleShot(50, lambda: logo_ov.sync_to_view() if _is_valid_qobject(logo_ov) else None)

    def set_logos(self, logos, *, active_index: int = 0, editable: bool = True):
        """Render all L1 logos; only the selected layer is editable."""
        if not hasattr(self, "logo_overlay") or self.logo_overlay is None:
            self.set_logo("", 0.1, 0.1, 0.2, 0.2)
        self.logo_overlay.set_logos(logos, active_index)
        # The overlay may have existed while L1 was hidden in a previous
        # project/session. Always apply the current logical track state when
        # replacing its content so a visible L1 reliably becomes visible.
        self.logo_overlay.set_logical_visible(self._logo_track_visible)
        self.logo_overlay.set_editable(bool(editable))
        self.logo_overlay.attach_to_view(self)
        self.logo_overlay.sync_to_view()
        self._logo_overlay = self.logo_overlay
        self._sync_overlay_stack_order()

    def update_logo_rect(self, x: float, y: float, w: float, h: float):
        if hasattr(self, "logo_overlay") and self.logo_overlay is not None:
            self.logo_overlay.set_logo_rect(x, y, w, h)
            self.logo_overlay.sync_to_view()

    def update_logo_positions(self, rects) -> bool:
        if getattr(self, "logo_overlay", None) is not None and hasattr(self.logo_overlay, "set_logo_positions"):
            return bool(self.logo_overlay.set_logo_positions(rects))
        return False

    def update_text_motion_time(self, time_seconds: float) -> bool:
        if getattr(self, "text_overlay", None) is not None and hasattr(self.text_overlay, "set_playback_time"):
            return bool(self.text_overlay.set_playback_time(time_seconds))
        return False

    def set_logo_opacity(self, opacity: float):
        if hasattr(self, "logo_overlay") and self.logo_overlay is not None:
            self.logo_overlay.set_opacity(opacity)

    def set_logo_rotation(self, rotation: float):
        if hasattr(self, "logo_overlay") and self.logo_overlay is not None:
            self.logo_overlay.set_rotation(rotation)

    def clear_logo(self):
        if hasattr(self, "logo_overlay") and self.logo_overlay is not None:
            self.logo_overlay.set_editable(False)
            self.logo_overlay.clear_region()

    def clear_text(self):
        if hasattr(self, "text_overlay") and self.text_overlay is not None:
            self.text_overlay.set_editable(False)
            self.text_overlay.set_items([])
            self.text_overlay.hide()

    def has_blur_region(self) -> bool:
        return self.blur_overlay.has_region()

    def get_mpv_target_winid(self) -> int:
        return int(self.video_surface.winId())

    def get_blur_region_normalized(self) -> dict | list[dict] | None:
        if not self.blur_overlay.has_region():
            return None
        regions = [
            {
                "x": round(float(rect.x()), 6),
                "y": round(float(rect.y()), 6),
                "width": round(float(rect.width()), 6),
                "height": round(float(rect.height()), 6),
            }
            for rect in self.blur_overlay._regions
        ]
        if len(regions) == 1:
            return regions[0]
        return regions
