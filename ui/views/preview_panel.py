import os

from PySide6 import QtCore
from PySide6.QtCore import QEvent, QObject, QRectF, QSize, Qt, Signal, QTimer
from PySide6.QtGui import QColor, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QSplitter,
    QStackedWidget,
    QTabWidget,
    QTextEdit,
    QToolButton,
    QVBoxLayout,
    QWidget,
)
from widgets.spin_boxes import ReliableDoubleSpinBox

from app.layers.logo_motion import LOGO_MOTION_MODES
from runtime_paths import asset_path
from widgets import MpvVideoView, VideoView
from utils.icon_utils import load_icon
from utils.media_backend import is_mpv_backend_available
from ui.help import bind_help

try:
    from ui.widgets.subtitle_list_view import SubtitleListView
except ImportError:
    from widgets.subtitle_list_view import SubtitleListView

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

try:
    from i18n import current_source_text, t
except ImportError:
    from ui.i18n import current_source_text, t

try:
    from ui.utils.timeline_toolbar import apply_timeline_toolbar_icons
except ImportError:
    from utils.timeline_toolbar import apply_timeline_toolbar_icons


def _import_editor_timeline():
    import importlib.util, os, sys
    editor_dir = os.path.join(os.path.dirname(__file__), "editor")
    path = os.path.join(editor_dir, "timeline.py")
    project_root = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
    if project_root not in sys.path:
        sys.path.insert(0, project_root)
    spec = importlib.util.spec_from_file_location("editor_timeline", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.EditorTimeline


def _set_preview_icon_button(button: QPushButton, icon_path: str, tooltip: str):
    button.setText("")
    button.setFixedSize(38, 38)
    button.setIcon(load_icon(icon_path, 18))
    button.setIconSize(QSize(18, 18))
    button.setStyleSheet("QPushButton { padding: 0; }")


class _ButtonStateSyncFilter(QtCore.QObject):
    def __init__(self, target_button):
        super().__init__(target_button)
        self._target_button = target_button

    def eventFilter(self, watched, event):
        if event.type() == QtCore.QEvent.EnabledChange:
            try:
                self._target_button.setEnabled(watched.isEnabled())
            except Exception:
                pass
        return False


def _sync_button_state(source_button, target_button):
    if source_button is not None and target_button is not None:
        target_button.setEnabled(source_button.isEnabled())
        flt = _ButtonStateSyncFilter(target_button)
        source_button.installEventFilter(flt)
        target_button._sync_filter = flt


def _make_vertical_layer_btn(text: str, color: str, tooltip: str, checkable: bool = False) -> QPushButton:
    btn = QPushButton(text)
    btn.setFixedSize(36, 30)
    btn.setToolTip(tooltip)
    btn.setCheckable(checkable)
    font_size = "13px" if len(text) <= 2 else "10px"
    btn.setStyleSheet(f"""
        QPushButton {{
            background: #182637;
            color: {color};
            border: 1px solid #283e58;
            border-radius: 6px;
            font-weight: bold;
            font-size: {font_size};
            padding: 0;
        }}
        QPushButton:hover {{
            background: #23374f;
            border-color: #3b5a80;
        }}
        QPushButton:pressed {{
            background: #121c29;
            border-color: #6ee7d6;
        }}
        QPushButton:disabled {{
            background: #101924;
            border-color: #1a2838;
            color: #4b5d73;
        }}
        QPushButton:checked {{
            background: #3b2557;
            border-color: #a855f7;
            color: #ffffff;
        }}
    """)
    return btn


class OcrRegionOverlay(QWidget):
    edited = Signal()
    scan_status = ""
    _HANDLE_SIZE = 10
    _MIN_W = 40
    _MIN_H = 10

    def __init__(self):
        # MPV owns a native child surface. Keep this editor above that
        # surface even when OCR is invoked temporarily from audio mode.
        super().__init__(None, Qt.FramelessWindowHint | Qt.Tool)
        self.setAutoFillBackground(False)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_NoSystemBackground, True)
        self.setAttribute(Qt.WA_OpaquePaintEvent, False)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setWindowFlag(Qt.WindowDoesNotAcceptFocus, True)
        self.setStyleSheet("background: transparent;")
        self.setMouseTracking(True)
        self._norm = QRectF(0.0, 0.75, 1.0, 0.25)
        self._load_rect()
        self._target_view = None
        self._main_window = None
        self._requested_visible = True
        self._editable = False
        self._drag_mode = ""
        self._drag_offset = QRectF()
        self._rect_on_press = QRectF()
        self._press_pos = QRectF()
        self.hide()

    def _load_rect(self):
        v = os.getenv("OCR_SUBTITLE_RECT", "")
        try:
            parts = [float(x) for x in v.split(",")]
            if len(parts) == 4:
                self._norm = QRectF(*parts)
        except Exception:
            pass

    def _save_rect(self):
        r = self._norm
        os.environ["OCR_SUBTITLE_RECT"] = f"{r.x():.4f},{r.y():.4f},{r.width():.4f},{r.height():.4f}"
        os.environ["OCR_CROP_RATIO"] = f"{r.height():.4f}"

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
            self._resolve_main_window()

    def _resolve_main_window(self):
        view = getattr(self, "_target_view", None)
        if view is not None and _is_valid_qobject(view):
            win = view.window()
            if win is not None and win is not self._main_window:
                old = self._main_window
                if old is not None and _is_valid_qobject(old):
                    try:
                        old.removeEventFilter(self)
                    except Exception:
                        pass
                self._main_window = win
                try:
                    win.installEventFilter(self)
                except Exception:
                    pass
        return self._main_window

    def _on_target_view_destroyed(self):
        self._target_view = None
        self.hide()

    def set_editable(self, editable: bool):
        self._editable = editable
        self.setAttribute(Qt.WA_TransparentForMouseEvents, not self._editable)
        if not editable:
            self._drag_mode = ""
            self.setCursor(Qt.ArrowCursor)
            try:
                self.releaseKeyboard()
            except Exception:
                pass
        else:
            self.setCursor(Qt.OpenHandCursor)
            # This is a mouse-only crop editor.  Grabbing the application's
            # keyboard here routes every keypress away from unrelated inputs
            # (API-key fields, subtitle editors, dialogs) while it is open.
            # Escape is intentionally not required to exit the editor.
        self._update_button()
        self.update()

    def _update_button(self):
        w = self._resolve_main_window()
        if w is None:
            return
        btn = getattr(w, "ocr_region_btn", None)
        if btn is None:
            return
        if not bool(getattr(w, "_ocr_overlay_visible", True)):
            btn.setStyleSheet("QPushButton { color: #7a8ea3; font-weight: bold; font-size: 10px; padding: 0; }")
        elif self._editable:
            btn.setStyleSheet("QPushButton { color: #ffb450; font-weight: bold; font-size: 10px; padding: 0; }")
        else:
            btn.setStyleSheet("QPushButton { color: #6ee7d6; font-weight: bold; font-size: 10px; padding: 0; }")

    def set_suppressed(self, suppressed: bool):
        self._suppressed = bool(suppressed)
        if self._suppressed:
            self.hide()

    def _is_suppressed(self) -> bool:
        if getattr(self, "_suppressed", False):
            return True
        w = self._resolve_main_window()
        if w is not None:
            if bool(getattr(w, "_suspend_ocr_overlay", False)):
                return True
            if bool(getattr(w, "_pipeline_active", False)):
                return True
            pc = getattr(w, "pipeline_controller", None)
            if pc is not None and getattr(pc, "progress_dialog", None) is not None:
                if pc.progress_dialog.isVisible():
                    return True
            if hasattr(w, "_active_progress_dialogs"):
                try:
                    if w._active_progress_dialogs():
                        return True
                except Exception:
                    pass
        from PySide6.QtWidgets import QApplication
        app = QApplication.instance()
        if app is not None:
            try:
                modal = app.activeModalWidget()
                if modal is not None and modal.isVisible():
                    return True
            except Exception:
                pass
        return False

    def show(self):
        if self._is_suppressed():
            return
        super().show()

    def _is_requested_visible(self) -> bool:
        if self._is_suppressed():
            return False
        w = self._resolve_main_window()
        if (
            w is not None
            and not bool(getattr(w, "_ocr_overlay_visible", False))
            and not bool(getattr(w, "_alternate_ocr_range_pending", None))
        ):
            return False
        if hasattr(self, "_requested_visible"):
            return bool(self._requested_visible)
        return True

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape and self._editable:
            self.set_editable(False)
            self.releaseKeyboard()
            event.accept()
            return
        super().keyPressEvent(event)

    def hideEvent(self, event):
        # Defensive release for overlays hidden by a mode change, modal, or
        # completed OCR run rather than through set_editable(False).
        try:
            self.releaseKeyboard()
        except Exception:
            pass
        super().hideEvent(event)

    def eventFilter(self, obj, event):
        if not _is_valid_qobject(self):
            return False
        try:
            w = getattr(self, "_main_window", None)
            if w is not None and obj is w:
                if event.type() == QtCore.QEvent.WindowDeactivate:
                    self.hide()
                elif event.type() in (QtCore.QEvent.WindowActivate, QtCore.QEvent.Resize, QtCore.QEvent.Move, QtCore.QEvent.Show):
                    if self._is_requested_visible():
                        self.sync_to_view()
                    else:
                        self.hide()
        except (RuntimeError, ReferenceError, AttributeError):
            return False
        return False

    def sync_to_view(self):
        if not _is_valid_qobject(self):
            return
        if not _is_valid_qobject(self._target_view):
            self.hide()
            return
        app = QApplication.instance()
        if app is not None and (app.activePopupWidget() is not None or app.activeModalWidget() is not None):
            self.hide()
            return
        self._resolve_main_window()
        if self._is_suppressed() or not self._is_requested_visible():
            self.hide()
            return
        self._load_rect()
        if self.isWindow():
            top_left = self._target_view.mapToGlobal(QtCore.QPoint(0, 0))
            self.setGeometry(QtCore.QRect(top_left, self._target_view.size()))
        else:
            # Performance uses an ordinary child over a still image, so its
            # geometry is local to the preview, not desktop coordinates.
            self.setGeometry(self._target_view.rect())
        self.show()
        self.raise_()
        self.update()

    def _content_rect(self):
        if self._target_view and hasattr(self._target_view, "get_video_content_rect"):
            r = self._target_view.get_video_content_rect()
            if r.width() > 0 and r.height() > 0:
                return r
        return QRectF(0, 0, float(self.width()), float(self.height()))

    def _ocr_rect(self):
        c = self._content_rect()
        return QRectF(
            c.x() + self._norm.x() * c.width(),
            c.y() + self._norm.y() * c.height(),
            self._norm.width() * c.width(),
            self._norm.height() * c.height(),
        )

    def _set_ocr_rect(self, rect: QRectF):
        c = self._content_rect()
        w = max(1.0, float(c.width()))
        h = max(1.0, float(c.height()))
        bounded = QRectF(rect)
        bounded.setWidth(max(self._MIN_W, bounded.width()))
        bounded.setHeight(max(self._MIN_H, bounded.height()))
        if bounded.left() < c.left():
            bounded.moveLeft(c.left())
        if bounded.top() < c.top():
            bounded.moveTop(c.top())
        if bounded.right() > c.right():
            bounded.moveRight(c.right())
        if bounded.bottom() > c.bottom():
            bounded.moveBottom(c.bottom())
        self._norm = QRectF(
            max(0.0, (bounded.x() - c.x()) / w),
            max(0.0, (bounded.y() - c.y()) / h),
            min(1.0, bounded.width() / w),
            min(1.0, bounded.height() / h),
        )
        self._save_rect()
        self.update()

    def _handle_rects(self, rect: QRectF):
        s = float(self._HANDLE_SIZE)
        half = s / 2.0
        pts = {
            "top_left": rect.topLeft(),
            "top_right": rect.topRight(),
            "bottom_left": rect.bottomLeft(),
            "bottom_right": rect.bottomRight(),
        }
        return {k: QRectF(p.x() - half, p.y() - half, s, s) for k, p in pts.items()}

    def _hit_test(self, pos):
        r = self._ocr_rect()
        for name, hr in self._handle_rects(r).items():
            if hr.contains(pos):
                return name
        if r.contains(pos):
            return "move"
        return ""

    def mousePressEvent(self, event):
        if not self._editable or event.button() != Qt.LeftButton:
            if not self._editable and event.button() == Qt.LeftButton:
                self.set_editable(True)
                self.setCursor(Qt.OpenHandCursor)
                event.accept()
                return
            event.ignore()
            return
        pos = event.position()
        self._drag_mode = self._hit_test(pos)
        self._rect_on_press = QRectF(self._ocr_rect())
        self._press_pos = pos
        if self._drag_mode == "move":
            self._drag_offset = pos - self._rect_on_press.topLeft()
            self.setCursor(Qt.ClosedHandCursor)
        elif self._drag_mode:
            self.setCursor(Qt.SizeAllCursor)
        event.accept()

    def mouseMoveEvent(self, event):
        pos = event.position()
        if not self._editable:
            event.ignore()
            return
        if not self._drag_mode:
            hit = self._hit_test(pos)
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
        else:
            d = pos - self._press_pos
            if "left" in self._drag_mode:
                rect.setLeft(rect.left() + d.x())
            if "right" in self._drag_mode:
                rect.setRight(rect.right() + d.x())
            if "top" in self._drag_mode:
                rect.setTop(rect.top() + d.y())
            if "bottom" in self._drag_mode:
                rect.setBottom(rect.bottom() + d.y())
            if rect.width() < self._MIN_W:
                if "left" in self._drag_mode:
                    rect.setLeft(rect.right() - self._MIN_W)
                else:
                    rect.setRight(rect.left() + self._MIN_W)
            if rect.height() < self._MIN_H:
                if "top" in self._drag_mode:
                    rect.setTop(rect.bottom() - self._MIN_H)
                else:
                    rect.setBottom(rect.top() + self._MIN_H)
        self._set_ocr_rect(rect)
        event.accept()

    def mouseReleaseEvent(self, event):
        changed = self._drag_mode and self._rect_on_press != self._ocr_rect()
        self._drag_mode = ""
        if changed:
            self.edited.emit()
        if self._editable:
            self.setCursor(Qt.OpenHandCursor)
        event.accept()

    def paintEvent(self, event):
        if self._target_view is None:
            return
        rect = self._ocr_rect()
        if rect.isEmpty():
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        # Only a separate native tool window owns a transparent backing store.
        # A child overlay shares the still preview's backing store: clearing
        # it in Source mode erases the video image and reveals black below.
        if self.isWindow():
            p.setCompositionMode(QPainter.CompositionMode_Source)
            p.fillRect(self.rect(), QColor(0, 0, 0, 0))
        p.setCompositionMode(QPainter.CompositionMode_SourceOver)

        color = QColor(110, 231, 214) if not self._editable else QColor(255, 180, 80)
        a = 120 if not self._editable else 180
        p.setPen(QPen(QColor(color.red(), color.green(), color.blue(), a), 2))
        p.setBrush(QColor(color.red(), color.green(), color.blue(), a // 4))
        p.drawRoundedRect(rect, 8, 8)

        if self._editable:
            p.setBrush(QColor(255, 180, 80, 235))
            p.setPen(QPen(QColor(12, 24, 38, 220), 1))
            for hr in self._handle_rects(rect).values():
                p.drawEllipse(hr)

        p.setPen(QColor(color.red(), color.green(), color.blue(), 200))
        font = p.font()
        font.setPixelSize(11)
        p.setFont(font)
        label = f"OCR {self._norm.height()*100:.0f}%"
        p.drawText(int(rect.right() - 90), int(rect.bottom() - 6), label)
        if self.scan_status:
            width = min(self.width(), p.fontMetrics().horizontalAdvance(self.scan_status) + 16)
            badge = QRectF(max(0, min(rect.left(), self.width()-width)),
                           max(0, rect.top()-24), width, 22)
            p.fillRect(badge, QColor(12, 24, 38, 235))
            p.setPen(QColor("#ffce85"))
            p.drawText(badge, Qt.AlignCenter, self.scan_status)
        p.end()


class OcrTranslatorOverlay(QWidget):
    """Persistent, on-demand visual-text OCR selection over the preview."""
    captureRequested = Signal()
    rectChanged = Signal(tuple)
    _HANDLE_SIZE = 10
    _MIN_W = 48
    _MIN_H = 32

    def __init__(self):
        # mpv owns a native child window, so this must be a separate tool
        # window rather than a child QWidget.  Keep it non-activating so
        # showing it cannot immediately trigger WindowDeactivate and hide it.
        super().__init__(None, Qt.FramelessWindowHint | Qt.Tool)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_NoSystemBackground, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setWindowFlag(Qt.WindowDoesNotAcceptFocus, True)
        self.setStyleSheet("background: transparent;")
        self.setMouseTracking(True)
        self._target_view = None
        self._main_window = None
        self._norm = QRectF(0.2, 0.2, 0.6, 0.25)
        self._drag_mode = ""
        self._rect_on_press = QRectF()
        self._press_pos = QtCore.QPointF()
        self._drag_offset = QtCore.QPointF()
        self._capturing = False
        self.hide()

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
            self._main_window = view.window()
        if self._main_window is not None:
            self._main_window.installEventFilter(self)

    def _on_target_view_destroyed(self):
        self._target_view = None
        self.hide()

    def normalized_rect(self):
        r = self._norm
        return (r.x(), r.y(), r.width(), r.height())

    def set_capturing(self, capturing):
        """Freeze selection input while the one-shot OCR worker is running."""
        self._capturing = bool(capturing)
        self._drag_mode = ""
        self.setCursor(Qt.BusyCursor if self._capturing else Qt.OpenHandCursor)
        self.update()

    def set_normalized_rect(self, values):
        try:
            x, y, w, h = [float(value) for value in values]
            self._norm = QRectF(max(0.0, x), max(0.0, y), max(0.01, w), max(0.01, h))
        except (TypeError, ValueError):
            return
        self._set_rect(self._selection_rect(), emit=False)

    def set_suppressed(self, suppressed: bool):
        self._suppressed = bool(suppressed)
        if self._suppressed:
            self.hide()

    def _is_suppressed(self) -> bool:
        if getattr(self, "_suppressed", False):
            return True
        w = self._main_window
        if w is None and self._target_view is not None:
            w = self._target_view.window()
        if w is not None:
            if bool(getattr(w, "_suspend_ocr_overlay", False)):
                return True
            if bool(getattr(w, "_pipeline_active", False)):
                return True
            pc = getattr(w, "pipeline_controller", None)
            if pc is not None and getattr(pc, "progress_dialog", None) is not None:
                if pc.progress_dialog.isVisible():
                    return True
            if hasattr(w, "_active_progress_dialogs"):
                try:
                    if w._active_progress_dialogs():
                        return True
                except Exception:
                    pass
        from PySide6.QtWidgets import QApplication
        app = QApplication.instance()
        if app is not None:
            try:
                modal = app.activeModalWidget()
                if modal is not None and modal.isVisible():
                    return True
            except Exception:
                pass
        return False

    def show(self):
        if self._is_suppressed():
            return
        super().show()

    def eventFilter(self, obj, event):
        if not _is_valid_qobject(self):
            return False
        try:
            w = getattr(self, "_main_window", None)
            if w is not None and obj is w:
                if event.type() == QtCore.QEvent.WindowDeactivate:
                    self.hide()
                elif event.type() in (QtCore.QEvent.WindowActivate, QtCore.QEvent.Resize, QtCore.QEvent.Move, QtCore.QEvent.Show):
                    if bool(getattr(w, "_ocr_translator_active", False)) and not self._is_suppressed():
                        self.sync_to_view()
        except (RuntimeError, ReferenceError, AttributeError):
            return False
        return False

    def sync_to_view(self):
        if not _is_valid_qobject(self._target_view):
            self.hide()
            return
        app = QApplication.instance()
        if app is not None and (app.activePopupWidget() is not None or app.activeModalWidget() is not None):
            self.hide()
            return
        current_window = self._target_view.window()
        if current_window is not self._main_window:
            if self._main_window is not None:
                self._main_window.removeEventFilter(self)
            self._main_window = current_window
            if self._main_window is not None:
                self._main_window.installEventFilter(self)
        if (
            self._main_window is None
            or self._is_suppressed()
            or not bool(getattr(self._main_window, "_ocr_translator_active", False))
        ):
            self.hide()
            return
        top_left = self._target_view.mapToGlobal(QtCore.QPoint(0, 0))
        self.setGeometry(QtCore.QRect(top_left, self._target_view.size()))
        self.show()
        self.raise_()
        self.update()

    def _content_rect(self):
        if self._target_view and hasattr(self._target_view, "get_video_content_rect"):
            rect = self._target_view.get_video_content_rect()
            if rect.width() > 0 and rect.height() > 0:
                return QRectF(rect)
        return QRectF(0, 0, float(self.width()), float(self.height()))

    def _selection_rect(self):
        content = self._content_rect()
        return QRectF(
            content.x() + self._norm.x() * content.width(),
            content.y() + self._norm.y() * content.height(),
            self._norm.width() * content.width(), self._norm.height() * content.height(),
        )

    def _set_rect(self, rect, emit=True):
        content = self._content_rect()
        if content.width() <= 0 or content.height() <= 0:
            return
        bounded = QRectF(rect)
        bounded.setWidth(max(self._MIN_W, bounded.width()))
        bounded.setHeight(max(self._MIN_H, bounded.height()))
        if bounded.left() < content.left(): bounded.moveLeft(content.left())
        if bounded.top() < content.top(): bounded.moveTop(content.top())
        if bounded.right() > content.right(): bounded.moveRight(content.right())
        if bounded.bottom() > content.bottom(): bounded.moveBottom(content.bottom())
        self._norm = QRectF(
            max(0.0, (bounded.x() - content.x()) / content.width()),
            max(0.0, (bounded.y() - content.y()) / content.height()),
            min(1.0, bounded.width() / content.width()), min(1.0, bounded.height() / content.height()),
        )
        if emit:
            self.rectChanged.emit(self.normalized_rect())
        self.update()

    def _handle_rects(self, rect):
        half = self._HANDLE_SIZE / 2.0
        return {
            name: QRectF(point.x() - half, point.y() - half, self._HANDLE_SIZE, self._HANDLE_SIZE)
            for name, point in {
                "top_left": rect.topLeft(), "top_right": rect.topRight(),
                "bottom_left": rect.bottomLeft(), "bottom_right": rect.bottomRight(),
            }.items()
        }

    def _capture_button_rect(self, rect):
        return QRectF(rect.right() - 100, rect.top() + 8, 92, 25)

    def _hit_test(self, pos):
        rect = self._selection_rect()
        if self._capture_button_rect(rect).contains(pos): return "capture"
        for name, handle in self._handle_rects(rect).items():
            if handle.contains(pos): return name
        return "move" if rect.contains(pos) else ""

    def mousePressEvent(self, event):
        if self._capturing:
            event.accept()
            return
        if event.button() != Qt.LeftButton:
            event.ignore(); return
        self._drag_mode = self._hit_test(event.position())
        self._rect_on_press = QRectF(self._selection_rect())
        self._press_pos = event.position()
        if self._drag_mode == "move":
            self._drag_offset = event.position() - self._rect_on_press.topLeft()
            self.setCursor(Qt.ClosedHandCursor)
        event.accept()

    def mouseMoveEvent(self, event):
        if self._capturing:
            event.accept()
            return
        if not self._drag_mode:
            hit = self._hit_test(event.position())
            self.setCursor(Qt.PointingHandCursor if hit == "capture" else Qt.OpenHandCursor if hit == "move" else Qt.SizeAllCursor if hit else Qt.ArrowCursor)
            event.accept(); return
        if self._drag_mode == "capture":
            event.accept(); return
        rect = QRectF(self._rect_on_press)
        if self._drag_mode == "move":
            rect.moveTopLeft(event.position() - self._drag_offset)
        else:
            delta = event.position() - self._press_pos
            if "left" in self._drag_mode: rect.setLeft(rect.left() + delta.x())
            if "right" in self._drag_mode: rect.setRight(rect.right() + delta.x())
            if "top" in self._drag_mode: rect.setTop(rect.top() + delta.y())
            if "bottom" in self._drag_mode: rect.setBottom(rect.bottom() + delta.y())
        self._set_rect(rect)
        event.accept()

    def mouseReleaseEvent(self, event):
        if self._capturing:
            event.accept()
            return
        mode = self._drag_mode
        self._drag_mode = ""
        self.setCursor(Qt.OpenHandCursor)
        if mode == "capture" and self._capture_button_rect(self._selection_rect()).contains(event.position()):
            self.captureRequested.emit()
        event.accept()

    def paintEvent(self, event):
        rect = self._selection_rect()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setCompositionMode(QPainter.CompositionMode_Source)
        painter.fillRect(self.rect(), QColor(0, 0, 0, 0))
        painter.setCompositionMode(QPainter.CompositionMode_SourceOver)
        color = QColor(168, 85, 247)
        painter.setPen(QPen(color, 2))
        painter.setBrush(QColor(color.red(), color.green(), color.blue(), 30))
        painter.drawRoundedRect(rect, 7, 7)
        capture_color = QColor(94, 70, 121) if self._capturing else QColor(color.red(), color.green(), color.blue(), 230)
        painter.setBrush(capture_color)
        painter.setPen(Qt.NoPen)
        painter.drawRoundedRect(self._capture_button_rect(rect), 5, 5)
        painter.setPen(QColor("#ffffff"))
        font = painter.font(); font.setBold(True); font.setPixelSize(11); painter.setFont(font)
        painter.drawText(self._capture_button_rect(rect), Qt.AlignCenter, "Capturing…" if self._capturing else "Capture")
        painter.setBrush(color); painter.setPen(QPen(QColor("#121826"), 1))
        for handle in self._handle_rects(rect).values(): painter.drawEllipse(handle)
        painter.end()


class FramePreviewWidget(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._pixmap = QPixmap()
        self.video_source_width = 0
        self.video_source_height = 0
        self.preview_aspect_key = "source"
        self.preview_scale_mode = "fit"
        self.preview_fill_focus_x = 0.5
        self.preview_fill_focus_y = 0.5
        self.setMinimumHeight(320)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.hide()

    def set_frame_image(self, image_path: str):
        self._pixmap = QPixmap(image_path)
        self.update()

    def clear_frame_image(self):
        self._pixmap = QPixmap()
        self.update()

    def set_video_dimensions(self, width: int, height: int):
        self.video_source_width = max(0, int(width or 0))
        self.video_source_height = max(0, int(height or 0))
        self.update()

    def set_preview_aspect_ratio(self, aspect_key: str):
        self.preview_aspect_key = str(aspect_key or "source").strip().lower() or "source"
        self.update()

    def set_preview_scale_mode(self, scale_mode: str):
        self.preview_scale_mode = str(scale_mode or "fit").strip().lower() or "fit"
        self.update()

    def set_preview_fill_focus(self, focus_x: float, focus_y: float):
        self.preview_fill_focus_x = max(0.0, min(1.0, float(focus_x)))
        self.preview_fill_focus_y = max(0.0, min(1.0, float(focus_y)))
        self.update()

    def _resolve_canvas_aspect_ratio(self) -> float | None:
        from app.output_geometry import canvas_ratio
        ratio = canvas_ratio(getattr(self, "preview_aspect_key", "source"))
        if ratio:
            return ratio[0] / ratio[1]
        if self.video_source_width and self.video_source_height:
            return self.video_source_width / self.video_source_height
        if not self._pixmap.isNull() and self._pixmap.height() > 0:
            return self._pixmap.width() / self._pixmap.height()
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
        source_w = self.video_source_width or self._pixmap.width()
        source_h = self.video_source_height or self._pixmap.height()
        if not source_w or not source_h:
            return canvas_rect
        source_ratio = source_w / source_h
        canvas_ratio = canvas_rect.width() / canvas_rect.height() if canvas_rect.height() else source_ratio
        if self.preview_scale_mode == "fill":
            if source_ratio > canvas_ratio:
                content_h = canvas_rect.height()
                content_w = content_h * source_ratio
                overflow_w = max(0.0, content_w - canvas_rect.width())
                offset_x = canvas_rect.left() - overflow_w * self.preview_fill_focus_x
                offset_y = canvas_rect.top()
            else:
                content_w = canvas_rect.width()
                content_h = content_w / source_ratio
                offset_x = canvas_rect.left()
                overflow_h = max(0.0, content_h - canvas_rect.height())
                offset_y = canvas_rect.top() - overflow_h * self.preview_fill_focus_y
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

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), Qt.black)
        if self._pixmap.isNull():
            return
        painter.setRenderHint(QPainter.SmoothPixmapTransform, True)
        canvas_rect = self.get_preview_canvas_rect()
        target_rect = self.get_video_content_rect()
        painter.setClipRect(canvas_rect)
        painter.drawPixmap(target_rect, self._pixmap, QRectF(self._pixmap.rect()))


class _TimelineRangeHint(QLabel):
    """Use spare header space without squeezing the toolbar or clipping the hint."""

    def paintEvent(self, event):
        if self.width() >= self.sizeHint().width():
            super().paintEvent(event)


class TimelineTrackLabels(QFrame):
    def __init__(self, timeline, parent=None):
        super().__init__(parent)
        self._timeline = timeline
        self.setObjectName("timelineTrackLabels")
        self.setFixedWidth(112)
        self._rows = {}

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        self.header = QLabel("Tracks")
        self.header.setFixedHeight(28)
        self.header.setAlignment(Qt.AlignVCenter | Qt.AlignLeft)
        self.header.setContentsMargins(14, 0, 0, 0)
        self.header.setObjectName("helperLabel")
        layout.addWidget(self.header)

        for key, title in (("video", "Video"), ("text", "Text"), ("audio", "Audio")):
            row = QFrame()
            row_layout = QVBoxLayout(row)
            row_layout.setContentsMargins(14, 8, 10, 8)
            row_layout.setSpacing(1)
            title_label = QLabel(title)
            title_label.setObjectName("statusHeadline")
            title_label.setStyleSheet("font-size: 12px; font-weight: 700;")
            row_layout.addStretch()
            row_layout.addWidget(title_label)
            row_layout.addStretch()
            layout.addWidget(row)
            self._rows[key] = row
        layout.addStretch()
        self.sync_to_timeline()

    def sync_to_timeline(self):
        for key, row in self._rows.items():
            visible = self._timeline.is_track_visible(key)
            row.setVisible(visible)
            layout = getattr(self._timeline, "_layout", {})
            row_height = int(layout.get(key, {}).get("h", 0)) if visible else 0
            row.setFixedHeight(row_height)


def _build_timeline_track_labels(timeline):
    return TimelineTrackLabels(timeline)


def apply_workspace_layout_mode(gui, mode: str):
    target_mode = "portrait" if str(mode or "").strip().lower() == "portrait" else "landscape"
    prev_mode = getattr(gui, "_applied_workspace_layout_mode", None)
    gui._workspace_layout_mode = target_mode
    gui._applied_workspace_layout_mode = target_mode

    preview_card = getattr(gui, "preview_card", None)
    inspector_shell = getattr(gui, "subtitle_inspector_shell", None)
    timeline_card = getattr(gui, "timeline_card", None)
    workspace_widget = getattr(gui, "preview_workspace_widget", None)
    workspace_row = getattr(gui, "preview_workspace_layout", None)
    preview_timeline_splitter = getattr(gui, "preview_timeline_splitter", None)
    portrait_workspace_splitter = getattr(gui, "portrait_workspace_splitter", None)
    portrait_preview_widget = getattr(gui, "portrait_preview_widget", None)
    portrait_preview_layout = getattr(gui, "portrait_preview_layout", None)
    portrait_top_deck = getattr(gui, "portrait_top_deck", None)
    portrait_top_deck_layout = getattr(gui, "portrait_top_deck_layout", None)
    right_layout = getattr(gui, "right_layout", None)
    vertical_toolbar = getattr(gui, "vertical_layer_toolbar", None)
    blur_group_widget = getattr(gui, "preview_blur_group_widget", None)
    transport_blur_sep = getattr(gui, "preview_transport_blur_sep", None)
    inspector_collapse_tab = getattr(gui, "inspector_collapse_tab", None)

    if (
        preview_card is None
        or inspector_shell is None
        or timeline_card is None
        or workspace_widget is None
        or workspace_row is None
        or preview_timeline_splitter is None
        or portrait_workspace_splitter is None
        or portrait_preview_widget is None
        or portrait_preview_layout is None
        or portrait_top_deck is None
        or portrait_top_deck_layout is None
        or right_layout is None
    ):
        return

    if target_mode == "portrait":
        if vertical_toolbar is not None:
            vertical_toolbar.setVisible(True)
        if blur_group_widget is not None:
            blur_group_widget.setVisible(False)
        if transport_blur_sep is not None:
            transport_blur_sep.setVisible(False)
        if inspector_collapse_tab is not None:
            inspector_collapse_tab.setVisible(False)

        preview_card.setMinimumWidth(380)
        preview_card.setMaximumWidth(520)
        preview_card.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Expanding)

        inspector_shell.setMinimumWidth(200)
        inspector_shell.setMaximumWidth(16777215)
        inspector_shell.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        if hasattr(gui, "inspector_stack") and gui.inspector_stack is not None:
            gui.inspector_stack.setMaximumWidth(16777215)
        for attr in (
            "subtitle_inspector_card",
            "audio_inspector_card",
            "blur_inspector_card",
            "video_inspector_card",
            "default_inspector_card",
            "logo_inspector_card",
            "mask_inspector_card",
            "text_inspector_card",
            "pip_inspector_card",
        ):
            card = getattr(gui, attr, None)
            if card is not None:
                card.setMaximumWidth(16777215)

        if prev_mode != "portrait":
            right_layout.removeWidget(preview_timeline_splitter)
            workspace_row.removeWidget(preview_card)
            workspace_row.removeWidget(inspector_shell)

            # Middle column: inspector above the timeline.
            portrait_top_deck_layout.addWidget(inspector_shell, 1)
            if vertical_toolbar is not None:
                portrait_top_deck_layout.addWidget(vertical_toolbar)
                vertical_toolbar.show()

            preview_timeline_splitter.replaceWidget(0, portrait_top_deck)
            workspace_widget.hide()

            portrait_preview_layout.addWidget(preview_card, 1)

            portrait_workspace_splitter.addWidget(preview_timeline_splitter)
            portrait_workspace_splitter.addWidget(portrait_preview_widget)
            portrait_workspace_splitter.setStretchFactor(0, 1)
            portrait_workspace_splitter.setStretchFactor(1, 0)
            right_layout.addWidget(portrait_workspace_splitter, 1)
            portrait_workspace_splitter.show()

            # Compact action buttons in inspector: move import_btn and regen_btn to actions_row
            actions_row = getattr(gui, "inspector_actions_row", None)
            voice_row = getattr(gui, "inspector_voice_actions_row", None)
            import_btn = getattr(gui, "import_translation_btn", None)
            regen_btn = getattr(gui, "audio_inspector_regenerate_voice_btn", None)
            if actions_row is not None and voice_row is not None and import_btn is not None and regen_btn is not None:
                voice_row.removeWidget(import_btn)
                voice_row.removeWidget(regen_btn)
                # insert before the stretch at the end
                pos = max(0, actions_row.count() - 1)
                actions_row.insertWidget(pos, import_btn)
                actions_row.insertWidget(pos + 1, regen_btn)

        if hasattr(gui, "_set_default_preview_timeline_sizes"):
            gui._set_default_preview_timeline_sizes()

    else:
        if vertical_toolbar is not None:
            vertical_toolbar.setVisible(False)
        if blur_group_widget is not None:
            blur_group_widget.setVisible(True)
        if transport_blur_sep is not None:
            transport_blur_sep.setVisible(True)
        if inspector_collapse_tab is not None:
            inspector_collapse_tab.setVisible(True)

        preview_card.setMinimumWidth(0)
        preview_card.setMaximumWidth(16777215)
        preview_card.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

        if hasattr(gui, "inspector_stack") and gui.inspector_stack is not None:
            gui.inspector_stack.setMaximumWidth(600)
        card_max_widths = {
            "subtitle_inspector_card": 600,
            "audio_inspector_card": 560,
            "blur_inspector_card": 560,
            "video_inspector_card": 560,
            "default_inspector_card": 560,
            "logo_inspector_card": 560,
            "mask_inspector_card": 560,
            "text_inspector_card": 560,
            "pip_inspector_card": 560,
        }
        for attr, max_w in card_max_widths.items():
            card = getattr(gui, attr, None)
            if card is not None:
                card.setMaximumWidth(max_w)

        if prev_mode == "portrait":
            if vertical_toolbar is not None:
                vertical_toolbar.hide()
                portrait_top_deck_layout.removeWidget(vertical_toolbar)
            portrait_top_deck_layout.removeWidget(inspector_shell)
            portrait_preview_layout.removeWidget(preview_card)
            portrait_workspace_splitter.hide()
            right_layout.removeWidget(portrait_workspace_splitter)

            workspace_row.addWidget(preview_card, 2)
            workspace_row.addWidget(inspector_shell, 3)
            preview_timeline_splitter.replaceWidget(0, workspace_widget)
            right_layout.addWidget(preview_timeline_splitter, 1)
            workspace_widget.show()
            preview_timeline_splitter.show()

            # Restore action buttons to voice_row
            actions_row = getattr(gui, "inspector_actions_row", None)
            voice_row = getattr(gui, "inspector_voice_actions_row", None)
            import_btn = getattr(gui, "import_translation_btn", None)
            regen_btn = getattr(gui, "audio_inspector_regenerate_voice_btn", None)
            if actions_row is not None and voice_row is not None and import_btn is not None and regen_btn is not None:
                actions_row.removeWidget(import_btn)
                actions_row.removeWidget(regen_btn)
                if isinstance(voice_row, QGridLayout):
                    voice_row.addWidget(import_btn, 2, 0)
                    voice_row.addWidget(regen_btn, 1, 0)
                else:
                    voice_row.insertWidget(0, import_btn)
                    voice_row.insertWidget(1, regen_btn)

        if hasattr(gui, "_sync_subtitle_inspector_shell_width"):
            try:
                gui._sync_subtitle_inspector_shell_width()
            except Exception:
                pass

        if hasattr(gui, "_set_default_preview_timeline_sizes"):
            gui._set_default_preview_timeline_sizes()

    banner = getattr(gui, "next_step_banner", None)
    if banner is not None and not banner.isHidden() and hasattr(banner, "reposition"):
        banner.reposition()


def build_preview_panel(gui):
    right_panel = QWidget()
    right_panel.setObjectName("rightPanel")
    right_layout = QVBoxLayout(right_panel)
    right_layout.setContentsMargins(0, 0, 0, 0)
    right_layout.setSpacing(10)
    gui.right_layout = right_layout

    gui.preview_context_label = QLabel("Choose a video to start previewing. Subtitle and voice status will appear here as you work.")
    gui.preview_context_label.setWordWrap(True)
    gui.preview_context_label.setObjectName("previewContextLabel")
    gui.preview_context_label.hide()
    gui.frame_preview_badge_label = QLabel("Frame Preview")
    gui.frame_preview_badge_label.setObjectName("helperLabel")
    gui.frame_preview_badge_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
    gui.frame_preview_badge_label.setStyleSheet(
        "QLabel { background: rgba(8, 14, 24, 0.86); border: 1px solid #35506d; "
        "border-radius: 10px; padding: 4px 10px; color: #cfe6ff; font-weight: 700; }"
    )
    gui.frame_preview_badge_label.hide()
    gui.frame_preview_status_label = QLabel("Exact frame preview updates here when available.")
    gui.frame_preview_status_label.setWordWrap(True)
    gui.frame_preview_status_label.setObjectName("helperLabel")
    gui.frame_preview_status_label.hide()
    gui.frame_preview_image_label = FramePreviewWidget()
    gui.frame_preview_image_label.hide()

    if getattr(gui, "performance_mode", False):
        from widgets.performance_preview import StaticVideoView
        gui.video_view = StaticVideoView()
    else:
        gui.video_view = MpvVideoView() if is_mpv_backend_available() else VideoView()
    # The vertical workspace is splitter-resizable.  Keep a practical but
    # compact minimum so the transport row always has its own space when the
    # user gives more room to the timeline.
    gui.video_view.setMinimumHeight(270)
    gui.video_view.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
    gui.timeline = _import_editor_timeline()(data_only=True) if getattr(gui, "performance_mode", False) else _import_editor_timeline()()
    # The outer Timeline card owns the usable minimum height.  Do not give
    # the nested QGraphicsView the same large minimum: the card also contains
    # its title, toolbar, margins and progress strip, which otherwise causes
    # Qt to squeeze/clip the view (including its horizontal scrollbar) when
    # the Preview is enlarged with the splitter.
    gui.timeline.setMinimumHeight(0)
    gui.timeline.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
    if hasattr(gui, "voice_timing_sync_combo"):
        gui.timeline.set_voice_sync_mode(current_source_text(gui.voice_timing_sync_combo))

    gui._scrub_pending_pos_ms = None
    gui._scrub_was_playing = False
    gui._scrub_throttle_timer = QTimer(gui)
    gui._scrub_throttle_timer.setSingleShot(True)
    gui._scrub_throttle_timer.setInterval(16)

    def _flush_scrub_seek():
        if getattr(gui, "_scrub_pending_pos_ms", None) is not None:
            pos = gui._scrub_pending_pos_ms
            gui._scrub_pending_pos_ms = None
            gui.set_position(pos, exact=False)

    gui._scrub_throttle_timer.timeout.connect(_flush_scrub_seek)

    def _on_scrub_started():
        gui._is_scrubbing = True
        gui._scrub_was_playing = False
        try:
            if hasattr(gui, "media_player"):
                gui._scrub_was_playing = bool(gui.media_player.is_playing())
        except Exception:
            pass
        if hasattr(gui, "media_player") and getattr(gui.media_player, "_native_audio_active", False):
            if hasattr(gui.media_player, "_native_audio_engine") and gui.media_player._native_audio_engine:
                gui.media_player._native_audio_engine.pause()

    def _on_scrub_seek(pos_ms):
        gui._scrub_pending_pos_ms = pos_ms
        if not gui._scrub_throttle_timer.isActive():
            gui._scrub_throttle_timer.start()

    def _on_scrub_finished(final_pos_ms):
        gui._is_scrubbing = False
        if gui._scrub_throttle_timer.isActive():
            gui._scrub_throttle_timer.stop()
        gui._scrub_pending_pos_ms = None
        gui.set_position(final_pos_ms, exact=True)
        if getattr(gui, "_scrub_was_playing", False):
            gui._scrub_was_playing = False
            try:
                if hasattr(gui, "media_player"):
                    gui.media_player.play()
            except Exception:
                pass

    gui.timeline.scrubStarted.connect(_on_scrub_started)
    gui.timeline.scrubFinished.connect(_on_scrub_finished)
    gui.timeline.seekRequestedMs.connect(_on_scrub_seek)
    gui.timeline.segmentSelected.connect(gui.on_timeline_segment_selected)
    gui.timeline.segmentTimingEditStarted.connect(gui.on_timeline_segment_timing_edit_started)
    gui.timeline.segmentTimingChanged.connect(gui.on_timeline_segment_timing_changed)
    gui.timeline.layerTimingChanged.connect(gui.on_timeline_layer_timing_changed)
    gui.timeline.zoomChanged.connect(lambda value: gui.timeline_zoom_label.setText(f"{value}%"))
    if hasattr(gui, "schedule_viewport_thumbnail_refresh"):
        gui.timeline.zoomChanged.connect(lambda _value: gui.schedule_viewport_thumbnail_refresh())
        try:
            gui.timeline.horizontalScrollBar().valueChanged.connect(
                lambda _value: gui.schedule_viewport_thumbnail_refresh()
            )
        except Exception:
            pass
    if hasattr(gui, "schedule_viewport_waveform_refresh"):
        gui.timeline.zoomChanged.connect(lambda _value: gui.schedule_viewport_waveform_refresh())
        try:
            gui.timeline.horizontalScrollBar().valueChanged.connect(
                lambda _value: gui.schedule_viewport_waveform_refresh()
            )
        except Exception:
            pass
    gui.timeline.layerSelected.connect(gui.on_timeline_layer_selected)
    gui.timeline.sourceMoveRequested.connect(
        lambda layer_id, start: gui.source_edits.move(layer_id, start) if hasattr(gui, "source_edits") else None
    )
    gui.timeline.sourceTrimRequested.connect(
        lambda layer_id, edge, new_time: gui.source_edits.trim(layer_id, edge, new_time) if hasattr(gui, "source_edits") else None
    )
    gui.timeline.segmentRippleMoveRequested.connect(gui.on_timeline_segment_ripple_move)
    gui.timeline.overlayRippleMoveRequested.connect(gui.on_timeline_overlay_ripple_move)
    gui.timeline.retranscribeRangeRequested.connect(
        lambda: gui.transcribe_selected_range_alternate()
        if hasattr(gui, "transcribe_selected_range_alternate") else None
    )
    gui.timeline.extendRangeRequested.connect(
        lambda: gui.prompt_extend_range()
        if hasattr(gui, "prompt_extend_range") else None
    )
    gui.timeline.layoutChanged.connect(lambda: getattr(gui, '_sync_track_labels', lambda: None)())
    gui.time_label = QLabel("00:00 / 00:00")
    gui.time_label.setStyleSheet("font-weight: bold; min-width: 100px; color: #6ee7d6;")

    preview_card = QFrame()
    preview_card.setObjectName("statusCard")
    preview_card.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
    gui.preview_card = preview_card
    preview_card_layout = QVBoxLayout(preview_card)
    preview_card_layout.setContentsMargins(8, 6, 8, 6)
    preview_card_layout.setSpacing(4)
    preview_card_layout.addWidget(gui.preview_context_label)
    preview_card_layout.addWidget(gui.frame_preview_status_label)
    preview_card_layout.addWidget(gui.frame_preview_image_label, 1)
    preview_card_layout.addWidget(gui.video_view, 1)
    preview_card_layout.setStretchFactor(gui.frame_preview_image_label, 1)
    preview_card_layout.setStretchFactor(gui.video_view, 1)
    gui.sequence_controller.attach_preview(preview_card_layout)

    icons_dir = asset_path("icons")

    def _make_sep():
        sep = QFrame()
        sep.setFrameShape(QFrame.VLine)
        sep.setFrameShadow(QFrame.Sunken)
        sep.setFixedWidth(2)
        sep.setStyleSheet("QFrame { color: #444; }")
        return sep

    gui.play_btn = QPushButton()
    gui.stop_btn = QPushButton()
    gui.preview_btn = QPushButton()
    gui.blur_area_btn = QPushButton()
    gui.blur_area_btn.setCheckable(True)
    gui.blur_area_btn.setChecked(True)
    gui.blur_add_btn = QPushButton()
    gui.ocr_region_btn = QPushButton()
    gui.ocr_region_btn.setCheckable(True)
    gui.ocr_region_btn.setChecked(False)
    gui.ocr_translator_btn = QPushButton("OCR Translate")
    gui.ocr_translator_btn.setCheckable(True)
    _set_preview_icon_button(gui.play_btn, os.path.join(icons_dir, "play.svg"), "Play or pause preview")
    _set_preview_icon_button(gui.stop_btn, os.path.join(icons_dir, "reset.svg"), "Reset preview to the beginning")
    _set_preview_icon_button(gui.preview_btn, os.path.join(icons_dir, "preview.svg"), "Render a fresh preview using current subtitle and audio")
    _set_preview_icon_button(gui.blur_area_btn, os.path.join(icons_dir, "blur.svg"), "Turn blur effect on or off")
    gui.blur_add_btn.setText("Blur")
    gui.blur_add_btn.setToolTip("Add a blur region")
    gui.blur_add_btn.setFixedSize(50, 34)
    gui.blur_add_btn.setEnabled(False)
    gui.blur_add_btn.setStyleSheet(
        "QPushButton { color: #ffc15e; font-weight: bold; font-size: 13px; padding: 0; }"
    )
    gui.ocr_region_btn.setText("OCR")
    gui.ocr_region_btn.setContextMenuPolicy(Qt.CustomContextMenu)
    gui.ocr_region_btn.setToolTip(t("Show or hide OCR region. Right-click to detect again."))
    gui.ocr_region_btn.setFixedSize(38, 34)
    gui.ocr_region_btn.setStyleSheet("QPushButton { color: #6ee7d6; font-weight: bold; font-size: 10px; padding: 0; }")
    gui.ocr_detect_btn = QPushButton(t("Find region"))
    gui.ocr_detect_btn.setFixedHeight(34)
    gui.ocr_detect_btn.setMinimumWidth(68)
    gui.ocr_detect_btn.setToolTip(t("Detect subtitle regions automatically (supports multiple regions)"))
    gui.ocr_detect_btn.setStyleSheet("QPushButton { color: #93c5fd; font-weight: bold; font-size: 10px; padding: 0 6px; }")
    gui.ocr_detect_btn.setVisible(False)
    gui.ocr_translator_btn.setFixedSize(92, 34)
    gui.ocr_translator_btn.setToolTip("Capture and translate visual text from the current video frame")
    gui.ocr_translator_btn.setStyleSheet(
        "QPushButton { color: #d8b4fe; font-weight: bold; font-size: 11px; padding: 0 6px; }"
        "QPushButton:checked { background: #3b2557; border-color: #a855f7; color: #ffffff; }"
    )

    gui.preview_speed_combo = QComboBox()
    gui.preview_speed_combo.addItem("0.75x", 0.75)
    gui.preview_speed_combo.addItem("1.0x", 1.0)
    gui.preview_speed_combo.addItem("1.25x", 1.25)
    gui.preview_speed_combo.addItem("1.5x", 1.5)
    gui.preview_speed_combo.addItem("2.0x", 2.0)
    gui.preview_speed_combo.setCurrentIndex(1)

    play_group = QHBoxLayout()
    play_group.setSpacing(6)
    play_group.addWidget(gui.play_btn)
    play_group.addWidget(gui.stop_btn)
    play_group.addWidget(gui.preview_btn)

    gui.preview_blur_group_widget = QWidget()
    gui.preview_blur_group_widget.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
    blur_group = QHBoxLayout(gui.preview_blur_group_widget)
    blur_group.setSizeConstraint(QHBoxLayout.SetMinimumSize)
    blur_group.setContentsMargins(0, 0, 0, 0)
    blur_group.setSpacing(6)
    # The blur ON/OFF toggle is controlled by clicking the B1
    # track label in the timeline's left strip (like audio mute).
    gui.blur_area_btn.setVisible(False)
    # Dedicated Logo / Watermark button (beside the Blur button)
    gui.add_logo_btn = QPushButton("Logo")
    gui.add_logo_btn.setFixedSize(50, 34)
    gui.add_logo_btn.setEnabled(False)
    gui.add_logo_btn.setStyleSheet(
        "QPushButton { color: #6ee7d6; font-weight: bold; font-size: 13px; padding: 0; }"
    )
    gui.add_logo_btn.setToolTip("Add a logo or watermark image to the video")
    gui.add_logo_btn.clicked.connect(
        lambda: gui.on_add_timeline_layer("logo") if hasattr(gui, "on_add_timeline_layer") else None
    )
    gui.add_pip_btn = QPushButton("PiP")
    gui.add_pip_btn.setFixedSize(50, 34)
    gui.add_pip_btn.setEnabled(False)
    gui.add_pip_btn.setStyleSheet(
        "QPushButton { color: #38bdf8; font-weight: bold; font-size: 13px; padding: 0; }"
    )
    gui.add_pip_btn.setToolTip(t("Add a video overlay (PiP) on top of the video"))
    gui.add_pip_btn.clicked.connect(
        lambda: gui.on_add_timeline_layer("pip") if hasattr(gui, "on_add_timeline_layer") else None
    )
    # Dedicated Mask button (beside the Logo button). Adds a new
    # rectangular mask to the M1 track.
    gui.add_mask_btn = QPushButton("Mask")
    gui.add_mask_btn.setFixedSize(50, 34)
    gui.add_mask_btn.setEnabled(False)
    gui.add_mask_btn.setStyleSheet(
        "QPushButton { color: #c98c5a; font-weight: bold; font-size: 13px; padding: 0; }"
    )
    gui.add_mask_btn.setToolTip("Add a rectangular mask to the video")
    gui.add_mask_btn.clicked.connect(
        lambda: gui.on_add_timeline_layer("mask") if hasattr(gui, "on_add_timeline_layer") else None
    )
    gui.add_text_btn = QPushButton("Text")
    gui.add_text_btn.setFixedSize(50, 34)
    gui.add_text_btn.setEnabled(False)
    gui.add_text_btn.setStyleSheet(
        "QPushButton { color: #c084fc; font-weight: bold; font-size: 13px; padding: 0; }"
    )
    gui.add_text_btn.setToolTip("Add editable text to the video")
    gui.add_text_btn.clicked.connect(
        lambda: gui.on_add_timeline_layer("text") if hasattr(gui, "on_add_timeline_layer") else None
    )
    gui.add_background_btn = QPushButton(t('Background'))
    gui.add_background_btn.setFixedSize(84, 34)
    gui.add_background_btn.setEnabled(False)
    gui.add_background_btn.setStyleSheet('QPushButton { color: #9ec9ef; font-weight: bold; font-size: 11px; padding: 0; }')
    gui.add_background_btn.setToolTip(t('Add a background behind the video'))
    gui.add_background_btn.clicked.connect(lambda: gui.on_add_timeline_layer('background'))
    blur_group.addWidget(gui.blur_add_btn)
    blur_group.addWidget(gui.add_logo_btn)
    blur_group.addWidget(gui.add_pip_btn)
    blur_group.addWidget(gui.add_mask_btn)
    blur_group.addWidget(gui.add_text_btn)
    blur_group.addWidget(gui.add_background_btn)
    blur_group.addWidget(gui.ocr_region_btn)
    blur_group.addWidget(gui.ocr_detect_btn)
    blur_group.addWidget(gui.ocr_translator_btn)

    # Vertical Layer Toolbar (beside the inspector in portrait mode)
    vertical_toolbar = QFrame(right_panel)
    vertical_toolbar.setObjectName("verticalLayerToolbar")
    vertical_toolbar.setFixedWidth(46)
    vertical_toolbar.setMinimumHeight(204)
    vertical_toolbar.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Expanding)
    vertical_toolbar.setStyleSheet(
        "QFrame#verticalLayerToolbar { background: #131f2f; border: 1px solid #1e3148; border-radius: 8px; }"
    )
    v_toolbar_layout = QVBoxLayout(vertical_toolbar)
    v_toolbar_layout.setContentsMargins(5, 8, 5, 8)
    v_toolbar_layout.setSpacing(8)
    v_toolbar_layout.setAlignment(Qt.AlignTop | Qt.AlignHCenter)

    gui.vertical_text_btn = _make_vertical_layer_btn("T", "#c084fc", "Add editable text to the video")
    gui.vertical_logo_btn = _make_vertical_layer_btn("Logo", "#6ee7d6", "Add a logo or watermark image to the video")
    gui.vertical_pip_btn = _make_vertical_layer_btn("PiP", "#38bdf8", t("Add a video overlay (PiP) on top of the video"))
    gui.vertical_pip_btn.clicked.connect(lambda: gui.add_pip_btn.click() if hasattr(gui, "add_pip_btn") else None)
    gui.vertical_blur_btn = _make_vertical_layer_btn("Blur", "#ffc15e", "Add a blur region")
    gui.vertical_mask_btn = _make_vertical_layer_btn("Mask", "#c98c5a", "Add a rectangular mask to the video")
    gui.vertical_background_btn = _make_vertical_layer_btn('BG','#9ec9ef',t('Add a background behind the video'))
    gui.vertical_background_btn.clicked.connect(lambda: gui.add_background_btn.click())
    gui.vertical_ocr_btn = _make_vertical_layer_btn("OCR", "#d8b4fe", "Capture and translate visual text from the current video frame", checkable=True)

    gui.vertical_text_btn.clicked.connect(lambda: gui.add_text_btn.click() if hasattr(gui, "add_text_btn") else None)
    gui.vertical_logo_btn.clicked.connect(lambda: gui.add_logo_btn.click() if hasattr(gui, "add_logo_btn") else None)
    gui.vertical_blur_btn.clicked.connect(lambda: gui.blur_add_btn.click() if hasattr(gui, "blur_add_btn") else None)
    gui.vertical_mask_btn.clicked.connect(lambda: gui.add_mask_btn.click() if hasattr(gui, "add_mask_btn") else None)
    gui.vertical_ocr_btn.clicked.connect(lambda: gui.ocr_translator_btn.click() if hasattr(gui, "ocr_translator_btn") else None)

    _sync_button_state(gui.add_text_btn, gui.vertical_text_btn)
    _sync_button_state(gui.add_logo_btn, gui.vertical_logo_btn)
    _sync_button_state(gui.add_pip_btn, gui.vertical_pip_btn)
    _sync_button_state(gui.blur_add_btn, gui.vertical_blur_btn)
    _sync_button_state(gui.add_mask_btn, gui.vertical_mask_btn)
    _sync_button_state(gui.add_background_btn, gui.vertical_background_btn)
    _sync_button_state(gui.ocr_translator_btn, gui.vertical_ocr_btn)

    if hasattr(gui, "ocr_translator_btn"):
        gui.ocr_translator_btn.toggled.connect(gui.vertical_ocr_btn.setChecked)

    v_toolbar_layout.addWidget(gui.vertical_text_btn)
    v_toolbar_layout.addWidget(gui.vertical_logo_btn)
    v_toolbar_layout.addWidget(gui.vertical_pip_btn)
    v_toolbar_layout.addWidget(gui.vertical_blur_btn)
    v_toolbar_layout.addWidget(gui.vertical_mask_btn)
    v_toolbar_layout.addWidget(gui.vertical_background_btn)
    v_toolbar_layout.addWidget(gui.vertical_ocr_btn)
    v_toolbar_layout.addStretch(1)

    vertical_toolbar.hide()
    gui.vertical_layer_toolbar = vertical_toolbar

    speed_group = QHBoxLayout()
    speed_group.setSpacing(6)
    speed_group.addStretch(0)
    speed_group.addWidget(QLabel("Speed"))
    speed_group.addWidget(gui.preview_speed_combo)

    transport_sep1 = _make_sep()
    transport_sep2 = _make_sep()
    gui.preview_transport_blur_sep = transport_sep2

    from ui.widgets.horizontal_scroll_strip import HorizontalScrollStrip

    gui.preview_transport_scroll = HorizontalScrollStrip(
        preview_card,
        min_viewport_width=120,
        spacing=10,
    )
    gui.preview_transport_scroll.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
    transport_row = gui.preview_transport_scroll.content_layout
    transport_row.addLayout(play_group)
    transport_row.addWidget(transport_sep1)
    transport_row.addWidget(gui.preview_blur_group_widget)
    transport_row.addWidget(transport_sep2)
    transport_row.addLayout(speed_group, 1)
    transport_row.addWidget(gui.time_label)
    gui.preview_transport_scroll.sync_height()
    preview_card_layout.addWidget(gui.preview_transport_scroll)
    gui.frame_preview_badge_label.setParent(preview_card)
    gui.frame_preview_badge_label.raise_()

    gui.ocr_region_overlay = OcrRegionOverlay()
    gui.ocr_region_overlay.attach_to_view(gui.video_view)
    gui.ocr_translator_overlay = OcrTranslatorOverlay()
    gui.ocr_translator_overlay.attach_to_view(gui.video_view)

    def _sync_ocr_overlay():
        overlay = getattr(gui, "ocr_region_overlay", None)
        if overlay is None:
            pass
        else:
            overlay.sync_to_view()
        translator_overlay = getattr(gui, "ocr_translator_overlay", None)
        if translator_overlay is not None:
            translator_overlay.sync_to_view()

    gui._sync_ocr_overlay = _sync_ocr_overlay
    gui._preview_text_resize_refresh_pending = False

    def _flush_preview_text_resize():
        gui._preview_text_resize_refresh_pending = False
        refresh_text = getattr(gui, "_refresh_text_layer_preview", None)
        timeline = getattr(gui, "timeline", None)
        if callable(refresh_text):
            try:
                refresh_text(str(getattr(timeline, "_selected_layer_id", "") or ""))
            except (AttributeError, RuntimeError):
                # The application may still be constructing its preview state
                # or already be closing. A normal project refresh handles the
                # former; neither case should interrupt a resize.
                pass

    def _sync_canvas_bound_overlays():
        """Refresh overlays whose pixel layout depends on preview geometry.

        ``MpvVideoView`` can reposition the top-level Text overlay itself,
        but the text item's font size and padding are calculated from the
        current preview-canvas height in the main window.  A splitter resize
        therefore needs to rebuild that small payload immediately; waiting
        for the next playback tick left Text at the old scale.
        """
        _sync_ocr_overlay()
        # Preserve immediate-looking feedback (one update within a frame)
        # without rebuilding the Text payload for every mouse-move emitted by
        # a splitter drag.
        if not getattr(gui, "_preview_text_resize_refresh_pending", False):
            gui._preview_text_resize_refresh_pending = True
            QtCore.QTimer.singleShot(16, _flush_preview_text_resize)

    _ocr_video = gui.video_view
    _ocr_orig_resize = _ocr_video.resizeEvent
    def _ocr_resize_handler(event):
        _ocr_orig_resize(event)
        _sync_canvas_bound_overlays()
    _ocr_video.resizeEvent = _ocr_resize_handler
    _ocr_orig_move = _ocr_video.moveEvent
    def _ocr_move_handler(event):
        _ocr_orig_move(event)
        _sync_ocr_overlay()
    _ocr_video.moveEvent = _ocr_move_handler
    _ocr_orig_show = _ocr_video.showEvent
    def _ocr_show_handler(event):
        _ocr_orig_show(event)
        _sync_ocr_overlay()
    _ocr_video.showEvent = _ocr_show_handler
    QtCore.QTimer.singleShot(0, gui, _sync_ocr_overlay)

    timeline_card = QFrame()
    timeline_card.setObjectName("statusCard")
    timeline_layout = QVBoxLayout(timeline_card)
    timeline_layout.setContentsMargins(8, 6, 8, 6)
    timeline_layout.setSpacing(4)

    timeline_header_layout = QHBoxLayout()
    timeline_header_layout.setSpacing(6)
    timeline_copy_layout = QVBoxLayout()
    timeline_copy_layout.setSpacing(1)
    timeline_title = QLabel("Timeline")
    timeline_title.setObjectName("statusHeadline")
    range_selection_hint = _TimelineRangeHint(t("Shift + drag ruler: select range · Right-click V1 clip: clips/speed/transitions · Ctrl + wheel: zoom"))
    range_selection_hint.setObjectName("helperLabel")
    range_selection_hint.setToolTip(gui.timeline.range_tooltip())
    range_selection_hint.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
    range_selection_hint.setStyleSheet("color: #a0aec0; font-size: 11px;")
    timeline_title.setToolTip(gui.timeline.range_tooltip())
    timeline_copy_layout.addWidget(timeline_title)
    timeline_header_layout.addLayout(timeline_copy_layout, 0)
    timeline_header_layout.addWidget(range_selection_hint, 1)
    gui.timeline_undo_btn = QPushButton("Undo")
    gui.timeline_undo_btn.setEnabled(False)
    gui.timeline_redo_btn = QPushButton("Redo")
    gui.timeline_redo_btn.setEnabled(False)
    gui.timeline_history_btn = QPushButton(t("History"))
    gui.timeline_history_btn.setEnabled(False)
    from ui.utils.timeline_history import show_history_popup
    gui.timeline_history_btn.clicked.connect(lambda: show_history_popup(gui, gui.timeline_history_btn))
    gui.timeline_split_btn = QPushButton("Split")
    gui.timeline_split_btn.setEnabled(False)
    gui.timeline_merge_btn = QPushButton(t("Merge"))
    gui.timeline_merge_btn.setEnabled(False)
    gui.timeline_merge_btn.setToolTip(t("Merge selected subtitle with the next cue"))
    gui.timeline_delete_btn = QPushButton("Delete")
    gui.timeline_delete_btn.setEnabled(False)
    gui.timeline_ripple_btn = QPushButton(t("Ripple"))
    gui.timeline_ripple_btn.setCheckable(True)
    gui.timeline_ripple_btn.setChecked(False)
    gui.timeline_ripple_btn.toggled.connect(
        lambda checked: gui.source_edits.set_ripple(checked) if hasattr(gui, "source_edits") else None
    )
    gui.timeline_undo_btn.clicked.connect(gui.undo_last_timeline_timing_edit)
    gui.timeline_redo_btn.clicked.connect(gui.redo_last_timeline_timing_edit)
    gui.timeline_split_btn.clicked.connect(gui.split_selected_timeline_segment)
    gui.timeline.splitRequested.connect(gui.timeline_split_btn.click)
    gui.timeline.split_action_enabled = gui.timeline_split_btn.isEnabled
    gui.timeline_merge_btn.clicked.connect(gui.merge_selected_timeline_segment)
    gui.timeline_delete_btn.clicked.connect(gui.delete_selected_timeline_segment)
    gui.timeline_layers_btn = QPushButton("Layers")
    gui.timeline_layers_btn.setToolTip("Show or hide layers on the timeline only")
    gui.timeline_layers_menu = QMenu(gui.timeline_layers_btn)
    gui.timeline_layers_menu.setStyleSheet(
        "QMenu { background: #142030; color: #dbe5f3; border: 1px solid #2f4868; padding: 5px; }"
        "QMenu::item { padding: 7px 24px 7px 10px; border-radius: 4px; }"
        "QMenu::item:selected { background: #203a56; color: #ffffff; }"
        "QMenu::item:disabled { color: #71839a; }"
        "QMenu::indicator { width: 14px; height: 14px; }"
        "QMenu::indicator:unchecked { border: 1px solid #61758e; background: #0d1220; }"
        "QMenu::indicator:checked { border: 1px solid #6ee7d6; background: #1f8d83; }"
    )
    gui.timeline_layers_menu.aboutToShow.connect(
        lambda: gui.populate_timeline_layers_menu() if hasattr(gui, "populate_timeline_layers_menu") else None
    )
    gui.timeline_layers_btn.setMenu(gui.timeline_layers_menu)
    gui.timeline_zoom_out_btn = QPushButton("-")
    gui.timeline_zoom_out_btn.setToolTip("Zoom Out Timeline")

    gui.timeline_zoom_label = QLabel(f"{gui.timeline.zoom_percent()}%")
    gui.timeline_zoom_label.setObjectName("helperLabel")
    gui.timeline_zoom_label.setAlignment(Qt.AlignCenter)
    gui.timeline_zoom_label.setFixedWidth(44)
    gui.timeline_zoom_label.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
    gui.timeline_zoom_label.setStyleSheet("color: #a0aec0; font-size: 11px; font-weight: 600;")

    gui.timeline_zoom_in_btn = QPushButton("+")
    gui.timeline_zoom_in_btn.setToolTip("Zoom In Timeline")

    gui.timeline_zoom_reset_btn = QPushButton("Fit")
    gui.timeline_zoom_reset_btn.setToolTip("Fit Timeline to Window / Toggle 100%")

    gui.timeline_zoom_out_btn.clicked.connect(gui.timeline.zoom_out)
    gui.timeline_zoom_in_btn.clicked.connect(gui.timeline.zoom_in)
    gui.timeline_zoom_reset_btn.clicked.connect(gui.timeline.toggle_fit_or_reset_zoom)

    gui.timeline_toolbar_scroll = HorizontalScrollStrip(
        timeline_card,
        align_right=True,
        min_viewport_width=120,
        spacing=4,
    )
    edit_group = gui.timeline_toolbar_scroll.content_layout
    edit_group.addWidget(gui.timeline_undo_btn)
    edit_group.addWidget(gui.timeline_redo_btn)
    edit_group.addWidget(gui.timeline_history_btn)
    edit_group.addWidget(_make_sep())
    edit_group.addWidget(gui.timeline_split_btn)
    edit_group.addWidget(gui.timeline_merge_btn)
    edit_group.addWidget(gui.timeline_delete_btn)
    edit_group.addWidget(gui.timeline_ripple_btn)
    edit_group.addWidget(_make_sep())
    edit_group.addWidget(gui.timeline_layers_btn)

    gui.add_layer_btn = QPushButton("+ Layer")
    gui.add_layer_btn.setToolTip("Add a new layer")
    gui.add_layer_btn.setEnabled(False)
    gui._layer_menu = QMenu(gui.add_layer_btn)
    gui._layer_menu.setStyleSheet(
        "QMenu { background: #142030; color: #dbe5f3; border: 1px solid #2f4868; padding: 5px; }"
        "QMenu::item { padding: 7px 24px 7px 10px; border-radius: 4px; }"
        "QMenu::item:selected { background: #203a56; color: #ffffff; }"
        "QMenu::item:disabled { color: #71839a; }"
    )
    gui.add_subtitle_segment_action = gui._layer_menu.addAction(
        t("Subtitle Segment"), lambda: gui.on_add_timeline_layer("subtitle")
    )
    gui._layer_menu.addAction(t("Text"), lambda: gui.on_add_timeline_layer("text"))
    gui._layer_menu.addAction(t("Logo / Watermark"), lambda: gui.on_add_timeline_layer("logo"))
    gui._layer_menu.addAction(
        t("Video Overlay (PiP)"), lambda: gui.on_add_timeline_layer("pip")
    )
    gui._layer_menu.addAction(t("Blur"), lambda: gui.on_add_timeline_layer("blur"))
    gui._layer_menu.addAction(t("Mask"), lambda: gui.on_add_timeline_layer("mask"))
    gui._layer_menu.addAction(t('Background'),lambda:gui.on_add_timeline_layer('background'))
    gui.add_layer_btn.setMenu(gui._layer_menu)
    edit_group.addWidget(_make_sep())
    edit_group.addWidget(gui.add_layer_btn)
    edit_group.addWidget(_make_sep())
    edit_group.addWidget(gui.timeline_zoom_out_btn)
    edit_group.addWidget(gui.timeline_zoom_label)
    edit_group.addWidget(gui.timeline_zoom_in_btn)
    edit_group.addWidget(gui.timeline_zoom_reset_btn)
    apply_timeline_toolbar_icons(gui, t)

    gui.timeline_toolbar_scroll.sync_height()
    timeline_header_layout.addWidget(gui.timeline_toolbar_scroll, 0)
    timeline_layout.addLayout(timeline_header_layout)

    timeline_body_layout = QHBoxLayout()
    timeline_body_layout.setContentsMargins(0, 0, 0, 0)
    timeline_body_layout.setSpacing(0)

    from views.editor.track_labels import TrackLabelBar
    gui.track_label_bar = TrackLabelBar()
    gui.source_link_bar = gui.track_label_bar
    gui.track_label_bar.sourceLinkToggled.connect(
        lambda linked: gui.source_edits.set_linked(linked) if hasattr(gui, "source_edits") else None
    )
    if hasattr(gui, "timeline"):
        gui.track_label_bar.set_timeline(gui.timeline)
    gui.track_label_bar.muteToggled.connect(gui.on_track_mute_toggled)
    gui.track_label_bar.blurToggled.connect(gui.on_track_blur_toggled)
    gui.track_label_bar.logoToggled.connect(gui.on_track_logo_toggled)
    gui.track_label_bar.maskToggled.connect(gui.on_track_mask_toggled)
    gui.track_label_bar.textToggled.connect(gui.on_track_text_toggled)
    gui.track_label_bar.subtitleToggled.connect(gui.on_track_subtitle_toggled)
    gui.track_label_bar.trackSelected.connect(gui.on_track_label_selected)
    gui.track_label_bar.lockToggled.connect(gui.on_timeline_track_lock_toggled)
    gui.track_label_bar.stackMoved.connect(gui.move_overlay_track)

    def _sync_labels():
        if hasattr(gui, "timeline") and gui.timeline._timeline:
            tracks = [t for t in gui.timeline._timeline.tracks if gui.timeline.is_track_shown_on_timeline(t)]
            names = [t.name for t in tracks]
            heights = [
                gui.timeline._track_heights.get(t.id, gui.timeline.TRACK_DEFAULT_H)
                for t in tracks
            ]
            locked = [t.locked for t in tracks]
            muted = [t.muted for t in tracks]
            gui.track_label_bar.set_tracks(names, heights, locked, muted)
            gui.track_label_bar.set_text_shown(
                "T1 Text", bool(getattr(gui, "_text_track_preview_visible", True))
            )
            gui.track_label_bar.set_logo_shown(
                "L1 Logo", bool(getattr(gui, "_logo_track_preview_visible", True))
            )
            gui.track_label_bar.set_mask_shown(
                "M1", bool(getattr(gui, "_mask_track_preview_visible", True))
            )
            gui.track_label_bar.set_blur_on(
                "B1", bool(getattr(gui, "_blur_effect_enabled", lambda: True)())
            )
            gui.track_label_bar.set_subtitle_shown(
                "TS1", bool(getattr(gui, "_subtitle_track_preview_visible", True))
            )
    gui._sync_track_labels = _sync_labels
    _sync_labels()

    timeline_body_layout.addWidget(gui.track_label_bar)
    timeline_body_layout.addWidget(gui.timeline, 1)
    # Give the scrollable timeline body all remaining card space.  The title,
    # toolbar and progress strip keep their compact fixed height above/below.
    timeline_layout.addLayout(timeline_body_layout, 1)

    gui.progress_bar = QProgressBar()
    gui.progress_bar.setFixedHeight(8)
    gui.progress_bar.setTextVisible(False)
    timeline_layout.addWidget(gui.progress_bar)

    gui.translated_text = QTextEdit()
    gui.translated_text.setPlaceholderText("Vietnamese subtitle text will appear here. You can edit it before export.")
    gui.translated_text.hide()
    gui.transcript_text = QTextEdit()
    gui.transcript_text.setPlaceholderText("The original subtitle transcript will appear here...")
    gui.transcript_text.hide()

    inspector_shell = QWidget()
    inspector_shell.setObjectName("subtitleInspectorShell")
    inspector_shell.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Expanding)
    inspector_shell_layout = QHBoxLayout(inspector_shell)
    inspector_shell_layout.setContentsMargins(0, 0, 0, 0)
    inspector_shell_layout.setSpacing(0)

    # Stacked container: index 0 = subtitle inspector, 1 = audio track
    # inspector, 2 = default/empty inspector. The active card is shown
    # when the user clicks a layer on the matching track type.
    inspector_stack = QStackedWidget()
    inspector_stack.setMinimumWidth(400)
    inspector_stack.setMaximumWidth(600)
    gui.inspector_stack = inspector_stack

    inspector_card = QFrame()
    inspector_card.setObjectName("statusCard")
    inspector_card.setMinimumWidth(450)
    inspector_card.setMaximumWidth(600)
    inspector_layout = QVBoxLayout(inspector_card)
    inspector_layout.setContentsMargins(8, 6, 8, 6)
    inspector_layout.setSpacing(6)

    inspector_tabs_qss = """
        QTabWidget#%(name)s::pane {
            border: 1px solid #243247;
            border-radius: 7px;
            background: #101724;
            top: -1px;
        }
        QTabWidget#%(name)s QTabBar::tab {
            background: #141e2e;
            color: #9fb3ca;
            padding: 4px 10px;
            border: 1px solid #243247;
            border-bottom: none;
            border-top-left-radius: 6px;
            border-top-right-radius: 6px;
            min-width: 64px;
            font-size: 11px;
            font-weight: 600;
            margin-right: 2px;
        }
        QTabWidget#%(name)s QTabBar::tab:selected {
            background: #101724;
            color: #4ed0b3;
            border-color: #2e4563;
        }
        QTabWidget#%(name)s QTabBar::tab:hover:!selected {
            background: #1b293e;
            color: #e6effb;
        }
    """

    def _new_inspector_tabs(parent, name: str):
        tabs = QTabWidget(parent)
        tabs.setObjectName(name)
        tabs.setDocumentMode(True)
        tabs.setUsesScrollButtons(False)
        tabs.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        tabs.setStyleSheet(inspector_tabs_qss % {"name": name})
        return tabs

    def _new_tab_page(tabs):
        page = QWidget(tabs)
        page_layout = QVBoxLayout(page)
        page_layout.setContentsMargins(8, 6, 8, 6)
        page_layout.setSpacing(6)
        return page, page_layout

    gui.subtitle_inspector_tabs = _new_inspector_tabs(inspector_card, "subtitleInspectorTabs")

    # --- Tab 0: List ---
    list_tab = QWidget(gui.subtitle_inspector_tabs)
    gui.subtitle_list_tab = list_tab
    list_tab_layout = QVBoxLayout(list_tab)
    list_tab_layout.setContentsMargins(6, 6, 6, 6)
    list_tab_layout.setSpacing(4)
    subtitle_list_filter_row = QHBoxLayout()
    subtitle_list_filter_row.setSpacing(6)
    subtitle_list_filter_row.setContentsMargins(0, 0, 0, 0)
    gui.subtitle_list_search_edit = QLineEdit(list_tab)
    gui.subtitle_list_search_edit.setPlaceholderText(t("Search subtitles..."))
    gui.subtitle_list_search_edit.setClearButtonEnabled(True)
    gui.subtitle_list_search_edit.setMinimumHeight(28)
    subtitle_list_filter_row.addWidget(gui.subtitle_list_search_edit, 1)
    gui.subtitle_list_filter_combo = QComboBox(list_tab)
    gui.subtitle_list_filter_combo.setMinimumHeight(28)
    gui.subtitle_list_filter_combo.setMinimumWidth(112)
    gui.subtitle_list_filter_combo.addItem(t("All"), "all")
    gui.subtitle_list_filter_combo.addItem("⚡ " + t("Needs TTS"), "needs_tts")
    gui.subtitle_list_filter_combo.addItem(t("Extended"), "extended")
    subtitle_list_filter_row.addWidget(gui.subtitle_list_filter_combo)
    if hasattr(gui, "on_subtitle_list_filter_changed"):
        gui.subtitle_list_search_edit.textChanged.connect(gui.on_subtitle_list_filter_changed)
        gui.subtitle_list_filter_combo.currentIndexChanged.connect(gui.on_subtitle_list_filter_changed)
    list_tab_layout.addLayout(subtitle_list_filter_row)
    gui.subtitle_list_view = SubtitleListView(list_tab)
    gui.subtitle_list_view.setObjectName("subtitleListView")
    gui.subtitle_list_view.hide()
    if hasattr(gui, "on_subtitle_list_segment_clicked"):
        gui.subtitle_list_view.segmentClicked.connect(gui.on_subtitle_list_segment_clicked)
    if hasattr(gui, "on_subtitle_list_segment_double_clicked"):
        gui.subtitle_list_view.segmentDoubleClicked.connect(gui.on_subtitle_list_segment_double_clicked)
    list_tab_layout.addWidget(gui.subtitle_list_view, 1)
    gui.subtitle_list_empty_label = QLabel(
        t("Subtitle editor will appear here once transcript or translation is ready."),
        list_tab,
    )
    gui.subtitle_list_empty_label.setObjectName("helperLabel")
    gui.subtitle_list_empty_label.setWordWrap(True)
    gui.subtitle_list_empty_label.setAlignment(Qt.AlignCenter)
    list_tab_layout.addWidget(gui.subtitle_list_empty_label, 1)

    # --- Tab 1: Edit ---
    edit_scroll = QScrollArea(gui.subtitle_inspector_tabs)
    edit_scroll.setWidgetResizable(True)
    edit_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    edit_scroll.setFrameShape(QFrame.NoFrame)
    edit_scroll.setMinimumHeight(140)
    edit_scroll.setStyleSheet("QScrollArea { background: transparent; border: none; }")
    gui.subtitle_edit_tab = edit_scroll
    edit_page_content = QWidget()
    edit_page_layout = QVBoxLayout(edit_page_content)
    edit_page_layout.setContentsMargins(6, 6, 6, 6)
    edit_page_layout.setSpacing(6)

    inspector_header = QHBoxLayout()
    inspector_header.setSpacing(6)
    inspector_header.setContentsMargins(0, 0, 0, 0)
    _nav_btn_style = """
        QPushButton#subtitleCueNavBtn {
            background-color: #1b2d43;
            color: #e6f2ff;
            border: 1px solid #304b69;
            border-radius: 6px;
            padding: 0px;
            font-size: 11px;
            font-weight: 700;
        }
        QPushButton#subtitleCueNavBtn:hover:enabled {
            background-color: #27405d;
            border-color: #4ecdc4;
            color: #ffffff;
        }
        QPushButton#subtitleCueNavBtn:pressed:enabled {
            background-color: #152437;
        }
        QPushButton#subtitleCueNavBtn:disabled {
            background-color: #121d2c;
            color: rgba(155, 177, 203, 95);
            border-color: #1d2f44;
        }
    """
    gui.subtitle_prev_cue_btn = QPushButton("◀", edit_page_content)
    gui.subtitle_prev_cue_btn.setObjectName("subtitleCueNavBtn")
    gui.subtitle_prev_cue_btn.setFixedSize(28, 26)
    gui.subtitle_prev_cue_btn.setCursor(Qt.PointingHandCursor)
    gui.subtitle_prev_cue_btn.setStyleSheet(_nav_btn_style)
    gui.subtitle_prev_cue_btn.setToolTip(t("Previous"))
    gui.subtitle_prev_cue_btn.setEnabled(False)
    if hasattr(gui, "step_selected_segment"):
        gui.subtitle_prev_cue_btn.clicked.connect(lambda: gui.step_selected_segment(-1))
    inspector_header.addWidget(gui.subtitle_prev_cue_btn)
    gui.subtitle_next_cue_btn = QPushButton("▶", edit_page_content)
    gui.subtitle_next_cue_btn.setObjectName("subtitleCueNavBtn")
    gui.subtitle_next_cue_btn.setFixedSize(28, 26)
    gui.subtitle_next_cue_btn.setCursor(Qt.PointingHandCursor)
    gui.subtitle_next_cue_btn.setStyleSheet(_nav_btn_style)
    gui.subtitle_next_cue_btn.setToolTip(t("Next"))
    gui.subtitle_next_cue_btn.setEnabled(False)
    if hasattr(gui, "step_selected_segment"):
        gui.subtitle_next_cue_btn.clicked.connect(lambda: gui.step_selected_segment(1))
    inspector_header.addWidget(gui.subtitle_next_cue_btn)
    gui.subtitle_inspector_summary_label = QLabel("")
    gui.subtitle_inspector_summary_label.setObjectName("subtitleSummaryBadge")
    gui.subtitle_inspector_summary_label.setAlignment(Qt.AlignCenter)
    gui.subtitle_inspector_summary_label.setVisible(False)
    inspector_header.addWidget(gui.subtitle_inspector_summary_label)
    gui.subtitle_inspector_duration_label = QLabel("")
    gui.subtitle_inspector_duration_label.setObjectName("timingChip")
    gui.subtitle_inspector_duration_label.setVisible(False)
    inspector_header.addWidget(gui.subtitle_inspector_duration_label)
    gui.subtitle_inspector_tts_status_label = QLabel("")
    gui.subtitle_inspector_tts_status_label.setObjectName("ttsStatusBadge")
    gui.subtitle_inspector_tts_status_label.setAlignment(Qt.AlignCenter)
    gui.subtitle_inspector_tts_status_label.setVisible(False)
    inspector_header.addWidget(gui.subtitle_inspector_tts_status_label)
    inspector_header.addStretch(1)
    edit_page_layout.addLayout(inspector_header)

    inspector_voice_actions_row = QGridLayout()
    inspector_voice_actions_row.setContentsMargins(0, 0, 0, 0)
    inspector_voice_actions_row.setHorizontalSpacing(6)
    inspector_voice_actions_row.setVerticalSpacing(4)
    gui.restore_subtitle_timing_btn = QPushButton(t("Restore timing"), edit_page_content)
    gui.restore_subtitle_timing_btn.setToolTip(t("Restore start and end from the last completed processing run."))
    gui.restore_subtitle_timing_btn.setEnabled(False)
    gui.restore_subtitle_timing_btn.clicked.connect(lambda: gui.restore_subtitle_timing())
    gui.subtitle_merge_next_btn = QPushButton(t("Merge with next"), edit_page_content)
    gui.subtitle_merge_next_btn.setToolTip(t("Merge this subtitle with the next cue"))
    gui.subtitle_merge_next_btn.setEnabled(False)
    gui.subtitle_merge_next_btn.clicked.connect(gui.merge_selected_timeline_segment)
    gui.audio_inspector_regenerate_voice_btn = QPushButton(t("Regenerate voice"), edit_page_content)
    gui.audio_inspector_regenerate_voice_btn.setToolTip(
        t("Re-generate the dubbed voice for this segment and patch audio in-place")
    )
    gui.audio_inspector_regenerate_voice_btn.setEnabled(False)
    gui.audio_inspector_regenerate_voice_btn.setVisible(True)
    gui.subtitle_lock_cue_btn = QPushButton(t("Lock Cue"), edit_page_content)
    gui.subtitle_lock_cue_btn.setObjectName("subtitleLockCueBtn")
    gui.subtitle_lock_cue_btn.setCheckable(True)
    try:
        from ui.utils.workflow_icons import make_lock_toggle_icon
    except ImportError:
        from utils.workflow_icons import make_lock_toggle_icon
    gui.subtitle_lock_cue_btn.setIcon(make_lock_toggle_icon())
    gui.subtitle_lock_cue_btn.setIconSize(QSize(14, 14))
    gui.subtitle_lock_cue_btn.setToolTip(t("Lock Cue"))
    gui.subtitle_lock_cue_btn.setEnabled(False)
    if hasattr(gui, "toggle_selected_subtitle_lock"):
        gui.subtitle_lock_cue_btn.clicked.connect(
            lambda checked=False: gui.toggle_selected_subtitle_lock(bool(checked))
        )
    inspector_voice_actions_row.addWidget(gui.restore_subtitle_timing_btn, 0, 0)
    inspector_voice_actions_row.addWidget(gui.subtitle_merge_next_btn, 0, 1)
    inspector_voice_actions_row.addWidget(gui.audio_inspector_regenerate_voice_btn, 1, 0)
    inspector_voice_actions_row.addWidget(gui.subtitle_lock_cue_btn, 1, 1)
    inspector_voice_actions_row.setColumnStretch(0, 1)
    inspector_voice_actions_row.setColumnStretch(1, 1)
    gui.inspector_voice_actions_row = inspector_voice_actions_row
    edit_page_layout.addLayout(inspector_voice_actions_row)

    gui.segment_editor_container = QWidget(edit_page_content)
    gui.segment_editor_container.setObjectName("segmentEditorContainer")
    gui.segment_editor_layout = QVBoxLayout(gui.segment_editor_container)
    gui.segment_editor_layout.setContentsMargins(0, 0, 0, 0)
    gui.segment_editor_layout.setSpacing(10)
    edit_page_layout.addWidget(gui.segment_editor_container, 0)
    edit_page_layout.addStretch(1)
    edit_scroll.setWidget(edit_page_content)

    # --- Tab 2: Tools ---
    tools_scroll = QScrollArea(gui.subtitle_inspector_tabs)
    tools_scroll.setWidgetResizable(True)
    tools_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    tools_scroll.setFrameShape(QFrame.NoFrame)
    tools_scroll.setMinimumHeight(140)
    tools_scroll.setStyleSheet("QScrollArea { background: transparent; border: none; }")
    gui.subtitle_tools_tab = tools_scroll
    tools_page_content = QWidget()
    tools_page_layout = QVBoxLayout(tools_page_content)
    tools_page_layout.setContentsMargins(8, 6, 8, 6)
    tools_page_layout.setSpacing(6)

    find_replace_frame = QFrame(tools_page_content)
    find_replace_frame.setObjectName("statusCard")
    find_replace_layout = QVBoxLayout(find_replace_frame)
    find_replace_layout.setContentsMargins(8, 6, 8, 6)
    find_replace_layout.setSpacing(6)
    find_replace_title = QLabel(t("Find & Replace"), find_replace_frame)
    find_replace_title.setObjectName("sectionTitle")
    find_replace_layout.addWidget(find_replace_title)
    gui.subtitle_find_edit = QLineEdit(tools_page_content)
    gui.subtitle_find_edit.setPlaceholderText(t("Find text..."))
    gui.subtitle_find_edit.setClearButtonEnabled(True)
    find_replace_layout.addWidget(gui.subtitle_find_edit)
    gui.subtitle_replace_edit = QLineEdit(tools_page_content)
    gui.subtitle_replace_edit.setPlaceholderText(t("Replace with..."))
    gui.subtitle_replace_edit.setClearButtonEnabled(True)
    find_replace_layout.addWidget(gui.subtitle_replace_edit)
    subtitle_replace_actions_row = QHBoxLayout()
    subtitle_replace_actions_row.setSpacing(8)
    gui.subtitle_replace_case_cb = QCheckBox(t("Match case"), tools_page_content)
    subtitle_replace_actions_row.addWidget(gui.subtitle_replace_case_cb)
    subtitle_replace_actions_row.addStretch(1)
    gui.subtitle_replace_all_btn = QPushButton(t("Replace All"), tools_page_content)
    if hasattr(gui, "replace_all_subtitle_text"):
        gui.subtitle_replace_all_btn.clicked.connect(gui.replace_all_subtitle_text)
    subtitle_replace_actions_row.addWidget(gui.subtitle_replace_all_btn)
    find_replace_layout.addLayout(subtitle_replace_actions_row)
    gui.subtitle_replace_status_label = QLabel("", tools_page_content)
    gui.subtitle_replace_status_label.setObjectName("helperLabel")
    gui.subtitle_replace_status_label.setWordWrap(True)
    gui.subtitle_replace_status_label.setVisible(False)
    find_replace_layout.addWidget(gui.subtitle_replace_status_label)
    tools_page_layout.addWidget(find_replace_frame)

    gui.import_translation_btn = QPushButton("Import SRT", tools_page_content)
    tools_page_layout.addWidget(gui.import_translation_btn)
    gui.export_bilingual_script_btn = QPushButton(t("Export Bilingual Script"), tools_page_content)
    gui.export_bilingual_script_btn.setToolTip(t("Export source and translated subtitles with speaker names (.txt/.csv/.md)."))
    if hasattr(gui, "download_bilingual_script"):
        gui.export_bilingual_script_btn.clicked.connect(gui.download_bilingual_script)
    tools_page_layout.addWidget(gui.export_bilingual_script_btn)
    gui.tools_check_transcript_btn = QPushButton(t("Check transcript (AI)"), tools_page_content)
    gui.tools_check_transcript_btn.setToolTip(
        t("Inspect and fix suspected OCR/ASR errors in the original transcript with AI before translating.")
    )
    if hasattr(gui, "open_ai_transcript_check"):
        gui.tools_check_transcript_btn.clicked.connect(lambda _checked=False: gui.open_ai_transcript_check())
    tools_page_layout.addWidget(gui.tools_check_transcript_btn)
    import_helper_label = QLabel(
        t("Import external translated SRT subtitles into this project."),
        tools_page_content,
    )
    import_helper_label.setObjectName("helperLabel")
    import_helper_label.setWordWrap(True)
    tools_page_layout.addWidget(import_helper_label)

    inspector_warp_actions_row = QHBoxLayout()
    inspector_warp_actions_row.setSpacing(8)
    gui.batch_fit_voice_btn = QPushButton("⚡ Auto-Fit All Voice", tools_page_content)
    gui.batch_fit_voice_btn.setToolTip(
        "Automatically freeze frame at all segments where voiceover exceeds video duration (+0.15s buffer)"
    )
    gui.batch_fit_voice_btn.setEnabled(False)
    gui.revert_all_freezes_btn = QPushButton("↺ Revert All Freezes", tools_page_content)
    gui.revert_all_freezes_btn.setToolTip(
        "Revert all freeze frames and restore video and subtitles to original media timing"
    )
    gui.revert_all_freezes_btn.setEnabled(False)
    if hasattr(gui, "auto_fit_all_voice_overflows"):
        gui.batch_fit_voice_btn.clicked.connect(lambda _checked=False: gui.auto_fit_all_voice_overflows())
    if hasattr(gui, "revert_all_segment_video_extensions"):
        gui.revert_all_freezes_btn.clicked.connect(gui.revert_all_segment_video_extensions)
    inspector_warp_actions_row.addWidget(gui.batch_fit_voice_btn)
    inspector_warp_actions_row.addWidget(gui.revert_all_freezes_btn)
    inspector_warp_actions_row.addStretch(1)
    tools_page_layout.addLayout(inspector_warp_actions_row)
    gui.inspector_warp_actions_row = inspector_warp_actions_row

    batch_fit_helper_label = QLabel(
        t("Automatically freeze video frames on all cues where dubbed voice exceeds clip duration."),
        tools_page_content,
    )
    batch_fit_helper_label.setObjectName("helperLabel")
    batch_fit_helper_label.setWordWrap(True)
    tools_page_layout.addWidget(batch_fit_helper_label)

    revert_freezes_helper_label = QLabel(
        t("Revert all freeze frames and restore video and subtitles to original timing."),
        tools_page_content,
    )
    revert_freezes_helper_label.setObjectName("helperLabel")
    revert_freezes_helper_label.setWordWrap(True)
    tools_page_layout.addWidget(revert_freezes_helper_label)

    inspector_actions_row = QHBoxLayout()
    inspector_actions_row.setSpacing(8)
    gui.rewrite_translation_btn = QPushButton("Rewrite", tools_page_content)
    gui.subtitle_editor_btn = QPushButton("Subtitle Editor", tools_page_content)
    gui.normalizer_dict_btn = QPushButton("Normalizer Dictionary", tools_page_content)
    gui.normalizer_dict_btn.setToolTip(
        t("Project pronunciation dictionary applied to all TTS engines (translated subtitles stay unchanged).")
    )
    gui.rewrite_translation_btn.setEnabled(False)
    gui.subtitle_editor_btn.setEnabled(False)
    gui.normalizer_dict_btn.setEnabled(False)
    gui.rewrite_translation_btn.setVisible(False)
    gui.subtitle_editor_btn.setVisible(False)
    gui.normalizer_dict_btn.setVisible(False)
    gui.subtitle_editor_btn.clicked.connect(gui.open_subtitle_editor)
    inspector_actions_row.addWidget(gui.rewrite_translation_btn)
    inspector_actions_row.addWidget(gui.subtitle_editor_btn)
    inspector_actions_row.addWidget(gui.normalizer_dict_btn)
    inspector_actions_row.addStretch(1)
    tools_page_layout.addLayout(inspector_actions_row)
    gui.inspector_actions_row = inspector_actions_row

    tools_page_layout.addStretch(1)
    tools_scroll.setWidget(tools_page_content)

    gui.subtitle_inspector_tabs.addTab(list_tab, "List")
    gui.subtitle_inspector_tabs.addTab(edit_scroll, "Edit")
    gui.subtitle_inspector_tabs.addTab(tools_scroll, "Tools")
    gui.subtitle_inspector_tabs.setCurrentIndex(0)
    if hasattr(gui, "on_subtitle_inspector_tab_changed"):
        gui.subtitle_inspector_tabs.currentChanged.connect(gui.on_subtitle_inspector_tab_changed)
    inspector_layout.addWidget(gui.subtitle_inspector_tabs, 1)

    # The original transcript is shown immediately above the editable
    # "Text shown on screen" field inside the selected subtitle card.  Do
    # not add a second shared copy below the toolbar.
    gui.inspector_shared_original_label = None
    gui.inspector_original_text_label = None

    # --- Audio Track Inspector ---
    # Compact card: header + volume slider + mute/solo + gain/speed. The
    # surrounding tool UI should not reflow when the user switches
    # between subtitle and audio inspectors.
    audio_inspector_card = QFrame()
    audio_inspector_card.setObjectName("statusCard")
    audio_inspector_card.setMinimumWidth(400)
    audio_inspector_card.setMaximumWidth(560)
    gui.audio_inspector_card = audio_inspector_card
    audio_layout = QVBoxLayout(audio_inspector_card)
    audio_layout.setContentsMargins(8, 6, 8, 6)
    audio_layout.setSpacing(6)

    audio_header = QHBoxLayout()
    audio_header.setSpacing(6)
    audio_header.setContentsMargins(0, 0, 0, 0)
    audio_copy = QVBoxLayout()
    audio_copy.setSpacing(0)
    audio_copy.setContentsMargins(0, 0, 0, 0)
    # Information labels (track name, layer count) are kept for
    # internal use (e.g. _current_audio_track_for_inspector reads
    # the track name) but hidden from the user.
    gui.audio_inspector_track_name_label = QLabel("-")
    gui.audio_inspector_track_name_label.setObjectName("helperLabel")
    gui.audio_inspector_track_name_label.setWordWrap(False)
    gui.audio_inspector_track_name_label.setVisible(False)
    audio_copy.addWidget(gui.audio_inspector_track_name_label)
    gui.audio_inspector_layer_count_label = QLabel("-")
    gui.audio_inspector_layer_count_label.setObjectName("helperLabel")
    gui.audio_inspector_layer_count_label.setWordWrap(False)
    gui.audio_inspector_layer_count_label.setVisible(False)
    audio_copy.addWidget(gui.audio_inspector_layer_count_label)
    audio_header.addLayout(audio_copy, 1)
    audio_layout.addLayout(audio_header)

    gui.audio_inspector_summary_label = QLabel("Select an audio track to view its settings.")
    gui.audio_inspector_summary_label.setObjectName("helperLabel")
    gui.audio_inspector_summary_label.setWordWrap(True)
    audio_layout.addWidget(gui.audio_inspector_summary_label)

    # Fade-in / Fade-out row
    fade_row = QHBoxLayout()
    fade_row.setSpacing(6)
    fade_row.setContentsMargins(0, 0, 0, 0)
    fade_in_label = QLabel("Fade In")
    fade_in_label.setMinimumWidth(50)
    fade_row.addWidget(fade_in_label)
    gui.audio_inspector_fade_in_spin = ReliableDoubleSpinBox()
    gui.audio_inspector_fade_in_spin.setRange(0.0, 30.0)
    gui.audio_inspector_fade_in_spin.setSingleStep(0.1)
    gui.audio_inspector_fade_in_spin.setValue(0.0)
    gui.audio_inspector_fade_in_spin.setSuffix(" s")
    gui.audio_inspector_fade_in_spin.setMaximumWidth(80)
    fade_row.addWidget(gui.audio_inspector_fade_in_spin)
    fade_out_label = QLabel("Fade Out")
    fade_out_label.setMinimumWidth(60)
    fade_row.addWidget(fade_out_label)
    gui.audio_inspector_fade_out_spin = ReliableDoubleSpinBox()
    gui.audio_inspector_fade_out_spin.setRange(0.0, 30.0)
    gui.audio_inspector_fade_out_spin.setSingleStep(0.1)
    gui.audio_inspector_fade_out_spin.setValue(0.0)
    gui.audio_inspector_fade_out_spin.setSuffix(" s")
    gui.audio_inspector_fade_out_spin.setMaximumWidth(80)
    fade_row.addWidget(gui.audio_inspector_fade_out_spin)
    fade_row.addStretch(1)
    audio_layout.addLayout(fade_row)

    # (dB gain and Speed sections were removed - too much clutter)
    # (Mute/Solo buttons removed - mute now toggled by clicking the
    # track label in the timeline's left strip)

    # Helpful tip
    gui.audio_inspector_tip_label = QLabel(
        "Volume and gain affect this audio track during preview. "
        "Mute toggles the track's audio output. Speed changes playback rate."
    )
    gui.audio_inspector_tip_label.setObjectName("helperLabel")
    gui.audio_inspector_tip_label.setWordWrap(True)
    audio_layout.addWidget(gui.audio_inspector_tip_label)

    # Dub voice widgets are now in the inspector's Dub tab.
    # audio_inspector_card only has volume/fade controls for A1 Audio.
    gui.audio_inspector_dub_section = QWidget()
    gui.audio_inspector_dub_section.setVisible(False)
    audio_layout.addWidget(gui.audio_inspector_dub_section)
    audio_layout.addStretch(1)

    def _add_layer_timing_controls(layout, prefix):
        """Add common start/end controls for timeline-backed overlay layers."""
        timing_row = QHBoxLayout()
        timing_row.setSpacing(6)
        timing_row.addWidget(QLabel("Start"))
        start_spin = ReliableDoubleSpinBox()
        start_spin.setRange(0.0, 86400.0)
        start_spin.setDecimals(2)
        start_spin.setSingleStep(0.1)
        start_spin.setSuffix(" s")
        start_spin.setMinimumWidth(104)
        setattr(gui, f"{prefix}_inspector_start_spin", start_spin)
        timing_row.addWidget(start_spin, 1)
        timing_row.addWidget(QLabel("End"))
        end_spin = ReliableDoubleSpinBox()
        end_spin.setRange(0.1, 86400.0)
        end_spin.setDecimals(2)
        end_spin.setSingleStep(0.1)
        end_spin.setSuffix(" s")
        end_spin.setMinimumWidth(104)
        setattr(gui, f"{prefix}_inspector_end_spin", end_spin)
        timing_row.addWidget(end_spin, 1)
        layout.addLayout(timing_row)

    # --- Blur Track Inspector ---
    blur_inspector_card = QFrame()
    blur_inspector_card.setObjectName("statusCard")
    blur_inspector_card.setMinimumWidth(400)
    blur_inspector_card.setMaximumWidth(560)
    gui.blur_inspector_card = blur_inspector_card
    blur_layout = QVBoxLayout(blur_inspector_card)
    blur_layout.setContentsMargins(8, 6, 8, 6)
    blur_layout.setSpacing(6)

    gui.blur_inspector_track_name_label = QLabel("-")
    gui.blur_inspector_track_name_label.setObjectName("helperLabel")
    gui.blur_inspector_track_name_label.setVisible(False)
    blur_layout.addWidget(gui.blur_inspector_track_name_label)
    gui.blur_inspector_layer_count_label = QLabel("-")
    gui.blur_inspector_layer_count_label.setObjectName("helperLabel")
    gui.blur_inspector_layer_count_label.setVisible(False)
    blur_layout.addWidget(gui.blur_inspector_layer_count_label)

    gui.blur_inspector_tabs = _new_inspector_tabs(blur_inspector_card, "blurInspectorTabs")
    blur_effect_page, blur_effect_layout = _new_tab_page(gui.blur_inspector_tabs)
    blur_region_page, blur_region_layout = _new_tab_page(gui.blur_inspector_tabs)

    gui.blur_inspector_summary_label = QLabel(
        "Blur regions in this track. Use the B1 layer visibility control "
        "in the timeline to show or hide the effect."
    )
    gui.blur_inspector_summary_label.setObjectName("helperLabel")
    gui.blur_inspector_summary_label.setWordWrap(True)
    blur_region_layout.addWidget(gui.blur_inspector_summary_label)
    gui.blur_find_btn = QPushButton(t("Find subtitle region"))
    blur_region_layout.addWidget(gui.blur_find_btn)
    gui.blur_follow_subtitles_btn = QPushButton(t("Blur follows subtitles"))
    gui.blur_follow_subtitles_btn.setToolTip(t("Create blur layers only while the main subtitle is visible"))
    blur_region_layout.addWidget(gui.blur_follow_subtitles_btn)
    gui.blur_restore_original_btn = QPushButton(t("Restore original blur"))
    blur_region_layout.addWidget(gui.blur_restore_original_btn)
    from controllers.subtitle_region_controller import SubtitleRegionController
    try:
        from ui.utils.layer_style_clipboard import attach_layer_style_actions
    except ImportError:
        from utils.layer_style_clipboard import attach_layer_style_actions
    gui.subtitle_region_controller = SubtitleRegionController(gui)
    _add_layer_timing_controls(blur_region_layout, "blur")
    attach_layer_style_actions(gui, blur_region_layout, "blur")
    blur_region_layout.addStretch(1)

    # --- Blur mode selector ---
    blur_mode_row = QHBoxLayout()
    blur_mode_row.setSpacing(10)
    blur_mode_label = QLabel(t("Blur mode"))
    blur_mode_label.setObjectName("sectionTitle")
    blur_mode_row.addWidget(blur_mode_label)
    gui.blur_inspector_mode_combo = QComboBox()
    gui.blur_inspector_mode_combo.addItem(t("Smooth Blur (Gaussian + Feather)"), "blur")
    gui.blur_inspector_mode_combo.addItem(t("Mosaic (Pixelate)"), "pixelate")
    gui.blur_inspector_mode_combo.addItem(t("Blend Background (Delogo)"), "delogo")
    gui.blur_inspector_mode_combo.setToolTip(
        t("Choose between soft Gaussian blur, mosaic pixelation, or border interpolation (delogo).")
    )
    blur_mode_row.addWidget(gui.blur_inspector_mode_combo, 1)
    blur_effect_layout.addLayout(blur_mode_row)

    # Kept hidden for legacy callers; synced with blur_inspector_mode_combo.
    gui.blur_inspector_pixelate_cb = QCheckBox("Enable pixelate (mosaic)")
    gui.blur_inspector_pixelate_cb.setChecked(False)
    gui.blur_inspector_pixelate_cb.hide()

    # --- Blur Radius ---
    radius_header = QHBoxLayout()
    radius_label = QLabel("Blur radius")
    radius_label.setObjectName("sectionTitle")
    radius_header.addWidget(radius_label)
    radius_header.addStretch(1)
    gui.blur_inspector_radius_value_label = QLabel("20")
    gui.blur_inspector_radius_value_label.setMinimumWidth(40)
    gui.blur_inspector_radius_value_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
    radius_header.addWidget(gui.blur_inspector_radius_value_label)
    blur_effect_layout.addLayout(radius_header)

    gui.blur_inspector_radius_slider = QSlider(Qt.Horizontal)
    gui.blur_inspector_radius_slider.setRange(1, 20)
    gui.blur_inspector_radius_slider.setValue(20)
    gui.blur_inspector_radius_slider.setToolTip(
        "How strong the blur is (1 = light, 20 = heavy)."
    )
    blur_effect_layout.addWidget(gui.blur_inspector_radius_slider)

    # --- Blur Opacity ---
    blur_opacity_header = QHBoxLayout()
    blur_opacity_label = QLabel("Opacity")
    blur_opacity_label.setObjectName("sectionTitle")
    blur_opacity_header.addWidget(blur_opacity_label)
    blur_opacity_header.addStretch(1)
    gui.blur_inspector_opacity_value_label = QLabel("100%")
    gui.blur_inspector_opacity_value_label.setMinimumWidth(44)
    gui.blur_inspector_opacity_value_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
    blur_opacity_header.addWidget(gui.blur_inspector_opacity_value_label)
    blur_effect_layout.addLayout(blur_opacity_header)

    gui.blur_inspector_opacity_slider = QSlider(Qt.Horizontal)
    gui.blur_inspector_opacity_slider.setRange(0, 100)
    gui.blur_inspector_opacity_slider.setValue(100)
    gui.blur_inspector_opacity_slider.setToolTip(
        "Transparency of the blurred region (0% fully transparent, "
        "100% fully visible)."
    )
    blur_effect_layout.addWidget(gui.blur_inspector_opacity_slider)

    # --- Pixelate size ---
    pixel_size_header = QHBoxLayout()
    pixel_size_label = QLabel("Pixel size")
    pixel_size_label.setObjectName("sectionTitle")
    pixel_size_header.addWidget(pixel_size_label)
    pixel_size_header.addStretch(1)
    gui.blur_inspector_pixel_size_value_label = QLabel("12")
    gui.blur_inspector_pixel_size_value_label.setMinimumWidth(40)
    gui.blur_inspector_pixel_size_value_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
    pixel_size_header.addWidget(gui.blur_inspector_pixel_size_value_label)
    blur_effect_layout.addLayout(pixel_size_header)

    gui.blur_inspector_pixel_size_slider = QSlider(Qt.Horizontal)
    gui.blur_inspector_pixel_size_slider.setRange(2, 60)
    gui.blur_inspector_pixel_size_slider.setValue(12)
    gui.blur_inspector_pixel_size_slider.setToolTip(
        "Mosaic cell size in pixels (larger = chunkier pixels)."
    )
    blur_effect_layout.addWidget(gui.blur_inspector_pixel_size_slider)

    gui.blur_inspector_tip_label = QLabel(
        "Each click of the 'Blur' button adds a new blur region to this "
        "track. Toggle 'Show on preview' to hide the visual blur while "
        "keeping the layers."
    )
    gui.blur_inspector_tip_label.setObjectName("helperLabel")
    gui.blur_inspector_tip_label.setWordWrap(True)
    blur_effect_layout.addWidget(gui.blur_inspector_tip_label)
    blur_effect_layout.addStretch(1)

    gui.blur_inspector_tabs.addTab(blur_effect_page, t("Effect"))
    gui.blur_inspector_tabs.addTab(blur_region_page, t("Region & Timing"))
    blur_layout.addWidget(gui.blur_inspector_tabs, 1)

    # --- Logo Track Inspector ---
    logo_inspector_card = QFrame()
    logo_inspector_card.setObjectName("statusCard")
    logo_inspector_card.setMinimumWidth(400)
    logo_inspector_card.setMaximumWidth(560)
    gui.logo_inspector_card = logo_inspector_card
    logo_layout = QVBoxLayout(logo_inspector_card)
    logo_layout.setContentsMargins(8, 6, 8, 6)
    logo_layout.setSpacing(6)

    gui.logo_inspector_summary_label = QLabel(
        "Adjust the watermark image on the video. Drag the logo on the "
        "preview to reposition; use the controls below for opacity and "
        "rotation."
    )
    gui.logo_inspector_summary_label.setObjectName("helperLabel")
    gui.logo_inspector_summary_label.setWordWrap(True)
    logo_layout.addWidget(gui.logo_inspector_summary_label)
    _add_layer_timing_controls(logo_layout, "logo")
    attach_layer_style_actions(gui, logo_layout, "logo")

    image_label = QLabel(t('Image'))
    image_label.setObjectName('sectionTitle')
    logo_layout.addWidget(image_label)
    image_row = QHBoxLayout()
    gui.logo_inspector_image_edit = QLineEdit()
    gui.logo_inspector_image_edit.setReadOnly(True)
    image_row.addWidget(gui.logo_inspector_image_edit, 1)
    gui.logo_inspector_change_image_btn = QPushButton(t('Change image'))
    gui.logo_inspector_change_image_btn.clicked.connect(gui.change_logo_image)
    image_row.addWidget(gui.logo_inspector_change_image_btn)
    logo_layout.addLayout(image_row)

    # --- Opacity ---
    opacity_header = QHBoxLayout()
    opacity_label = QLabel("Opacity")
    opacity_label.setObjectName("sectionTitle")
    opacity_header.addWidget(opacity_label)
    opacity_header.addStretch(1)
    gui.logo_inspector_opacity_value_label = QLabel("100%")
    gui.logo_inspector_opacity_value_label.setMinimumWidth(44)
    gui.logo_inspector_opacity_value_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
    opacity_header.addWidget(gui.logo_inspector_opacity_value_label)
    logo_layout.addLayout(opacity_header)

    gui.logo_inspector_opacity_slider = QSlider(Qt.Horizontal)
    gui.logo_inspector_opacity_slider.setRange(0, 100)
    gui.logo_inspector_opacity_slider.setValue(100)
    gui.logo_inspector_opacity_slider.setToolTip(
        "Set the transparency of the logo (0% invisible, 100% fully visible)."
    )
    logo_layout.addWidget(gui.logo_inspector_opacity_slider)

    # --- Rotation ---
    rotation_header = QHBoxLayout()
    rotation_label = QLabel("Rotation")
    rotation_label.setObjectName("sectionTitle")
    rotation_header.addWidget(rotation_label)
    rotation_header.addStretch(1)
    gui.logo_inspector_rotation_value_label = QLabel("0°")
    gui.logo_inspector_rotation_value_label.setMinimumWidth(40)
    gui.logo_inspector_rotation_value_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
    rotation_header.addWidget(gui.logo_inspector_rotation_value_label)
    logo_layout.addLayout(rotation_header)

    gui.logo_inspector_rotation_slider = QSlider(Qt.Horizontal)
    gui.logo_inspector_rotation_slider.setRange(-180, 180)
    gui.logo_inspector_rotation_slider.setValue(0)
    gui.logo_inspector_rotation_slider.setToolTip(
        "Rotate the logo in degrees (-180 to 180)."
    )
    logo_layout.addWidget(gui.logo_inspector_rotation_slider)

    # --- Motion ---
    motion_label = QLabel("Motion")
    motion_label.setObjectName("sectionTitle")
    logo_layout.addWidget(motion_label)

    gui.logo_inspector_motion_combo = QComboBox()
    for mode_key, mode_label in LOGO_MOTION_MODES:
        gui.logo_inspector_motion_combo.addItem(t(mode_label), mode_key)
    gui.logo_inspector_motion_combo.setToolTip(
        "Choose a continuous watermark motion direction for the logo."
    )
    logo_layout.addWidget(gui.logo_inspector_motion_combo)

    # --- Motion speed ---
    motion_speed_header = QHBoxLayout()
    motion_speed_label = QLabel("Motion speed")
    motion_speed_label.setObjectName("sectionTitle")
    motion_speed_header.addWidget(motion_speed_label)
    motion_speed_header.addStretch(1)
    gui.logo_inspector_motion_speed_value_label = QLabel("15%")
    gui.logo_inspector_motion_speed_value_label.setMinimumWidth(44)
    gui.logo_inspector_motion_speed_value_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
    motion_speed_header.addWidget(gui.logo_inspector_motion_speed_value_label)
    logo_layout.addLayout(motion_speed_header)

    gui.logo_inspector_motion_speed_slider = QSlider(Qt.Horizontal)
    gui.logo_inspector_motion_speed_slider.setRange(5, 100)
    gui.logo_inspector_motion_speed_slider.setValue(15)
    gui.logo_inspector_motion_speed_slider.setEnabled(False)
    gui.logo_inspector_motion_speed_slider.setToolTip(
        "Movement speed across the video frame (% of frame per second)."
    )
    logo_layout.addWidget(gui.logo_inspector_motion_speed_slider)

    gui.logo_inspector_tip_label = QLabel(
        "Tip: drag the logo on the video preview to reposition it; "
        "use the corner handles to resize. The X button deletes the logo."
    )
    gui.logo_inspector_tip_label.setObjectName("helperLabel")
    gui.logo_inspector_tip_label.setWordWrap(True)
    logo_layout.addWidget(gui.logo_inspector_tip_label)
    logo_layout.addStretch(1)

    # --- Mask Track Inspector ---
    # The mask is a rectangular region that changes the colour of the
    # underlying video. The user positions / resizes the region via
    # the draggable overlay (move = drag middle, resize = drag
    # corners, delete = X button). The inspector only exposes the
    # colour + opacity; position, size, and mode are not configurable
    # here. The mask is only applied to the video while the player
    # is playing (it is cleared on pause / stop).
    mask_inspector_card = QFrame()
    mask_inspector_card.setObjectName("statusCard")
    mask_inspector_card.setMinimumWidth(400)
    mask_inspector_card.setMaximumWidth(560)
    gui.mask_inspector_card = mask_inspector_card
    mask_layout = QVBoxLayout(mask_inspector_card)
    mask_layout.setContentsMargins(8, 6, 8, 6)
    mask_layout.setSpacing(6)

    mask_inspector_title = QLabel(t("Mask"))
    mask_inspector_title.setObjectName("sectionTitle")
    mask_layout.addWidget(mask_inspector_title)

    gui.mask_inspector_summary_label = QLabel(
        "Drag the mask on the video to move it. Drag a corner to "
        "resize. The X button deletes the mask. The mask is applied "
        "while the video is playing."
    )
    gui.mask_inspector_summary_label.setObjectName("helperLabel")
    gui.mask_inspector_summary_label.setWordWrap(True)
    mask_layout.addWidget(gui.mask_inspector_summary_label)
    mask_image_row = QHBoxLayout()
    gui.mask_image_name = QLineEdit()
    gui.mask_image_name.setReadOnly(True)
    gui.mask_image_name.setPlaceholderText(t("Mask overlay image"))
    gui.mask_choose_image = QPushButton(t("Choose image"))
    gui.mask_remove_image = QPushButton(t("Remove overlay image"))
    mask_image_row.addWidget(gui.mask_image_name, 1)
    mask_image_row.addWidget(gui.mask_choose_image)
    mask_layout.addLayout(mask_image_row)
    mask_layout.addWidget(gui.mask_remove_image)
    _add_layer_timing_controls(mask_layout, "mask")
    attach_layer_style_actions(gui, mask_layout, "mask")

    # --- Colour ---
    color_row = QHBoxLayout()
    color_label = QLabel("Colour")
    color_label.setObjectName("sectionTitle")
    color_row.addWidget(color_label)
    gui.mask_inspector_color_btn = QPushButton("#000000")
    gui.mask_inspector_color_btn.setFixedWidth(110)
    gui.mask_inspector_color_btn.setToolTip(
        "Pick the colour that the mask will paint over the selected "
        "region while the video is playing."
    )
    color_row.addWidget(gui.mask_inspector_color_btn)
    color_row.addStretch(1)
    mask_layout.addLayout(color_row)

    # --- Opacity ---
    m_opacity_header = QHBoxLayout()
    m_opacity_label = QLabel("Opacity")
    m_opacity_label.setObjectName("sectionTitle")
    m_opacity_header.addWidget(m_opacity_label)
    m_opacity_header.addStretch(1)
    gui.mask_inspector_opacity_value_label = QLabel("100%")
    gui.mask_inspector_opacity_value_label.setMinimumWidth(44)
    gui.mask_inspector_opacity_value_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
    m_opacity_header.addWidget(gui.mask_inspector_opacity_value_label)
    mask_layout.addLayout(m_opacity_header)

    gui.mask_inspector_opacity_slider = QSlider(Qt.Horizontal)
    gui.mask_inspector_opacity_slider.setRange(0, 100)
    gui.mask_inspector_opacity_slider.setValue(100)
    gui.mask_inspector_opacity_slider.setToolTip(
        "Mask transparency (0% invisible, 100% fully visible)."
    )
    mask_layout.addWidget(gui.mask_inspector_opacity_slider)

    gui.mask_inspector_tip_label = QLabel(
        "Tip: position and resize the mask on the video preview. The "
        "mask effect is only applied while the player is playing; it "
        "is cleared on pause / stop."
    )
    gui.mask_inspector_tip_label.setObjectName("helperLabel")
    gui.mask_inspector_tip_label.setWordWrap(True)
    mask_layout.addWidget(gui.mask_inspector_tip_label)
    mask_layout.addStretch(1)

    # --- Text Layer Inspector ---
    text_inspector_card = QFrame()
    text_inspector_card.setObjectName("statusCard")
    text_inspector_card.setMinimumWidth(400)
    text_inspector_card.setMaximumWidth(560)
    gui.text_inspector_card = text_inspector_card
    text_layout = QVBoxLayout(text_inspector_card)
    text_layout.setContentsMargins(8, 6, 8, 6)
    text_layout.setSpacing(6)
    gui.text_inspector_tabs = _new_inspector_tabs(text_inspector_card, "textInspectorTabs")
    text_style_page, text_style_layout = _new_tab_page(gui.text_inspector_tabs)
    text_motion_page, text_motion_layout = _new_tab_page(gui.text_inspector_tabs)

    gui.text_inspector_content = QTextEdit()
    gui.text_inspector_content.setPlaceholderText("Enter text")
    gui.text_inspector_content.setFixedHeight(82)
    text_style_layout.addWidget(gui.text_inspector_content)
    font_row = QHBoxLayout()
    font_row.addWidget(QLabel("Font"))
    gui.text_inspector_font_combo = QComboBox()
    gui.text_inspector_font_combo.setEditable(True)
    gui.text_inspector_font_combo.addItems(["Montserrat", "Roboto", "Inter", "Poppins", "Arial", "Segoe UI", "Tahoma", "Verdana", "Times New Roman"])
    font_row.addWidget(gui.text_inspector_font_combo, 1)
    text_style_layout.addLayout(font_row)
    size_row = QHBoxLayout()
    size_row.addWidget(QLabel("Font size"))
    from widgets.font_controls import font_scale_input
    gui.text_inspector_size_spin = font_scale_input()
    size_row.addWidget(gui.text_inspector_size_spin, 1)
    text_style_layout.addLayout(size_row)
    color_row = QHBoxLayout()
    color_row.addWidget(QLabel("Text color"))
    gui.text_inspector_color_btn = QPushButton("#FFFFFF")
    gui.text_inspector_color_btn.setFixedWidth(110)
    color_row.addWidget(gui.text_inspector_color_btn)
    color_row.addStretch(1)
    text_style_layout.addLayout(color_row)
    opacity_row = QHBoxLayout()
    opacity_row.addWidget(QLabel("Opacity"))
    gui.text_inspector_opacity_slider = QSlider(Qt.Horizontal)
    gui.text_inspector_opacity_slider.setRange(0, 100)
    gui.text_inspector_opacity_slider.setValue(100)
    opacity_row.addWidget(gui.text_inspector_opacity_slider, 1)
    gui.text_inspector_opacity_value = QLabel("100%")
    gui.text_inspector_opacity_value.setMinimumWidth(42)
    gui.text_inspector_opacity_value.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
    opacity_row.addWidget(gui.text_inspector_opacity_value)
    text_style_layout.addLayout(opacity_row)
    background_row = QHBoxLayout()
    background_row.addWidget(QLabel("Background"))
    gui.text_inspector_background_btn = QPushButton("None")
    gui.text_inspector_background_btn.setFixedWidth(110)
    background_row.addWidget(gui.text_inspector_background_btn)
    background_row.addStretch(1)
    text_style_layout.addLayout(background_row)
    background_opacity_row = QHBoxLayout()
    background_opacity_row.addWidget(QLabel("Background opacity"))
    gui.text_inspector_background_opacity_slider = QSlider(Qt.Horizontal)
    gui.text_inspector_background_opacity_slider.setRange(0, 100)
    gui.text_inspector_background_opacity_slider.setValue(50)
    gui.text_inspector_background_opacity_slider.setToolTip("Adjust the Text layer background transparency.")
    background_opacity_row.addWidget(gui.text_inspector_background_opacity_slider, 1)
    gui.text_inspector_background_opacity_value = QLabel("50%")
    gui.text_inspector_background_opacity_value.setMinimumWidth(42)
    gui.text_inspector_background_opacity_value.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
    background_opacity_row.addWidget(gui.text_inspector_background_opacity_value)
    text_style_layout.addLayout(background_opacity_row)
    text_style_layout.addStretch(1)

    _add_layer_timing_controls(text_motion_layout, "text")
    attach_layer_style_actions(gui, text_motion_layout, "text")
    motion_row = QHBoxLayout()
    motion_label = QLabel(t("Motion"))
    motion_label.setObjectName("sectionTitle")
    motion_row.addWidget(motion_label)
    gui.text_inspector_motion_combo = QComboBox()
    for mode_key, mode_label in LOGO_MOTION_MODES:
        gui.text_inspector_motion_combo.addItem(t(mode_label), mode_key)
    gui.text_inspector_motion_combo.setToolTip(
        t("Choose a continuous watermark motion direction for the text.")
    )
    motion_row.addWidget(gui.text_inspector_motion_combo, 1)
    text_motion_layout.addLayout(motion_row)
    motion_speed_header = QHBoxLayout()
    motion_speed_label = QLabel(t("Motion speed"))
    motion_speed_label.setObjectName("sectionTitle")
    motion_speed_header.addWidget(motion_speed_label)
    motion_speed_header.addStretch(1)
    gui.text_inspector_motion_speed_value_label = QLabel("15%")
    gui.text_inspector_motion_speed_value_label.setMinimumWidth(44)
    gui.text_inspector_motion_speed_value_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
    motion_speed_header.addWidget(gui.text_inspector_motion_speed_value_label)
    text_motion_layout.addLayout(motion_speed_header)
    gui.text_inspector_motion_speed_slider = QSlider(Qt.Horizontal)
    gui.text_inspector_motion_speed_slider.setRange(5, 100)
    gui.text_inspector_motion_speed_slider.setValue(15)
    gui.text_inspector_motion_speed_slider.setEnabled(False)
    gui.text_inspector_motion_speed_slider.setToolTip(
        t("Movement speed across the video frame (% of frame per second).")
    )
    text_motion_layout.addWidget(gui.text_inspector_motion_speed_slider)
    gui.text_inspector_summary_label = QLabel("Click or drag the selected text on the video preview to position it.")
    gui.text_inspector_summary_label.setObjectName("helperLabel")
    gui.text_inspector_summary_label.setWordWrap(True)
    text_motion_layout.addWidget(gui.text_inspector_summary_label)
    text_motion_layout.addStretch(1)

    gui.text_inspector_tabs.addTab(text_style_page, t("Text & Style"))
    gui.text_inspector_tabs.addTab(text_motion_page, t("Motion & Timing"))
    text_layout.addWidget(gui.text_inspector_tabs, 1)

    # --- Default / empty inspector ---
    default_inspector_card = QFrame()
    default_inspector_card.setObjectName("statusCard")
    default_inspector_card.setMinimumWidth(400)
    default_inspector_card.setMaximumWidth(560)
    gui.default_inspector_card = default_inspector_card
    default_layout = QVBoxLayout(default_inspector_card)
    default_layout.setContentsMargins(8, 6, 8, 6)
    default_layout.setSpacing(6)
    default_inspector_title = QLabel(t("No layer selected"))
    default_inspector_title.setObjectName("sectionTitle")
    default_layout.addWidget(default_inspector_title)
    gui.default_inspector_summary_label = QLabel(
        t("Click a layer on a track to view its settings.")
    )
    gui.default_inspector_summary_label.setObjectName("helperLabel")
    gui.default_inspector_summary_label.setWordWrap(True)
    default_layout.addWidget(gui.default_inspector_summary_label)
    default_layout.addStretch(1)

    # --- Video inspector (V1 Video track) ---
    video_inspector_card = QFrame()
    video_inspector_card.setObjectName("statusCard")
    video_inspector_card.setMinimumWidth(400)
    video_inspector_card.setMaximumWidth(560)
    gui.video_inspector_card = video_inspector_card
    video_layout = QVBoxLayout(video_inspector_card)
    video_layout.setContentsMargins(8, 6, 8, 6)
    video_layout.setSpacing(6)
    gui.video_inspector_tabs = _new_inspector_tabs(video_inspector_card, "videoInspectorTabs")
    video_layout_page, video_frame_layout = _new_tab_page(gui.video_inspector_tabs)
    video_transform_page, video_transform_layout = _new_tab_page(gui.video_inspector_tabs)
    video_color_page, video_color_layout = _new_tab_page(gui.video_inspector_tabs)

    gui.video_inspector_summary_label = QLabel(
        t(
            "Adjust the look of the original video. The filter is applied to the "
            "export and the live preview."
        )
    )
    gui.video_inspector_summary_label.setObjectName("helperLabel")
    gui.video_inspector_summary_label.setWordWrap(True)
    video_frame_layout.addWidget(gui.video_inspector_summary_label)
    gui.video_layout_controller.build_video_inspector(video_frame_layout)
    video_frame_layout.addStretch(1)

    gui.video_inspector_mirror_cb = QCheckBox(t("Mirror horizontally"))
    gui.video_inspector_mirror_cb.setObjectName("videoInspectorMirrorCheckBox")
    gui.video_inspector_mirror_cb.setToolTip(
        t("Flip the source video left to right. Added subtitles, text and logos keep their direction.")
    )
    video_transform_layout.addWidget(gui.video_inspector_mirror_cb)

    # --- Crop, Zoom & Rotate (Framing) ---
    transform_box = QFrame()
    transform_box.setObjectName("statusCard")
    transform_layout = QVBoxLayout(transform_box)
    transform_layout.setContentsMargins(8, 6, 8, 6)
    transform_layout.setSpacing(6)

    tx_title = QLabel(t("Crop & framing"))
    tx_title.setObjectName("sectionTitle")
    transform_layout.addWidget(tx_title)

    tx_crop_row = QHBoxLayout()
    tx_crop_row.setSpacing(6)
    gui.video_transform_crop_btn = QPushButton(t("Crop frame"))
    gui.video_transform_crop_btn.setCheckable(True)
    gui.video_transform_crop_btn.setToolTip(t("Drag the crop box on the video preview. Uncheck to apply the crop."))
    tx_crop_row.addWidget(gui.video_transform_crop_btn, 1)
    gui.video_transform_reset_crop_btn = QPushButton(t("Reset crop"))
    tx_crop_row.addWidget(gui.video_transform_reset_crop_btn)
    transform_layout.addLayout(tx_crop_row)

    tx_rotate_row = QHBoxLayout()
    tx_rotate_row.setSpacing(6)
    gui.video_transform_rotate90_btn = QPushButton(t("Rotate 90°"))
    tx_rotate_row.addWidget(gui.video_transform_rotate90_btn)
    gui.video_transform_rotate_label = QLabel("0°")
    gui.video_transform_rotate_label.setMinimumWidth(34)
    tx_rotate_row.addWidget(gui.video_transform_rotate_label)
    gui.video_transform_flip_v_cb = QCheckBox(t("Flip vertically"))
    tx_rotate_row.addWidget(gui.video_transform_flip_v_cb, 1)
    transform_layout.addLayout(tx_rotate_row)

    tx_tilt_header = QHBoxLayout()
    tx_tilt_header.addWidget(QLabel(t("Tilt angle")))
    tx_tilt_header.addStretch(1)
    gui.video_transform_tilt_value_label = QLabel("0.0°")
    tx_tilt_header.addWidget(gui.video_transform_tilt_value_label)
    transform_layout.addLayout(tx_tilt_header)
    gui.video_transform_tilt_slider = QSlider(Qt.Horizontal)
    gui.video_transform_tilt_slider.setRange(-90, 90)  # steps of 0.5 deg
    gui.video_transform_tilt_slider.setValue(0)
    transform_layout.addWidget(gui.video_transform_tilt_slider)
    gui.video_transform_auto_zoom_tilt_cb = QCheckBox(t("Auto-fill corners"))
    gui.video_transform_auto_zoom_tilt_cb.setChecked(True)
    transform_layout.addWidget(gui.video_transform_auto_zoom_tilt_cb)

    tx_zoom_header = QHBoxLayout()
    tx_zoom_header.addWidget(QLabel(t("Zoom")))
    tx_zoom_header.addStretch(1)
    gui.video_transform_zoom_value_label = QLabel("1.00x")
    tx_zoom_header.addWidget(gui.video_transform_zoom_value_label)
    transform_layout.addLayout(tx_zoom_header)
    gui.video_transform_zoom_slider = QSlider(Qt.Horizontal)
    gui.video_transform_zoom_slider.setRange(100, 300)
    gui.video_transform_zoom_slider.setValue(100)
    transform_layout.addWidget(gui.video_transform_zoom_slider)

    tx_panx_header = QHBoxLayout()
    tx_panx_header.addWidget(QLabel(t("Pan X")))
    tx_panx_header.addStretch(1)
    gui.video_transform_panx_value_label = QLabel("0%")
    tx_panx_header.addWidget(gui.video_transform_panx_value_label)
    transform_layout.addLayout(tx_panx_header)
    gui.video_transform_panx_slider = QSlider(Qt.Horizontal)
    gui.video_transform_panx_slider.setRange(-100, 100)
    gui.video_transform_panx_slider.setValue(0)
    gui.video_transform_panx_slider.setEnabled(False)
    transform_layout.addWidget(gui.video_transform_panx_slider)

    tx_pany_header = QHBoxLayout()
    tx_pany_header.addWidget(QLabel(t("Pan Y")))
    tx_pany_header.addStretch(1)
    gui.video_transform_pany_value_label = QLabel("0%")
    tx_pany_header.addWidget(gui.video_transform_pany_value_label)
    transform_layout.addLayout(tx_pany_header)
    gui.video_transform_pany_slider = QSlider(Qt.Horizontal)
    gui.video_transform_pany_slider.setRange(-100, 100)
    gui.video_transform_pany_slider.setValue(0)
    gui.video_transform_pany_slider.setEnabled(False)
    transform_layout.addWidget(gui.video_transform_pany_slider)

    gui.video_transform_reset_btn = QPushButton(t("Reset framing"))
    transform_layout.addWidget(gui.video_transform_reset_btn)
    video_transform_layout.addWidget(transform_box)
    video_transform_layout.addStretch(1)

    # --- Preset ---
    preset_row = QHBoxLayout()
    preset_label = QLabel(t("Preset"))
    preset_label.setObjectName("sectionTitle")
    preset_row.addWidget(preset_label)
    gui.video_inspector_preset_combo = QComboBox()
    gui.video_inspector_preset_combo.setToolTip(t("Choose a video filter preset."))
    preset_row.addWidget(gui.video_inspector_preset_combo, 1)
    video_color_layout.addLayout(preset_row)

    # --- Intensity ---
    intensity_row = QHBoxLayout()
    intensity_label = QLabel(t("Intensity"))
    intensity_label.setObjectName("sectionTitle")
    intensity_row.addWidget(intensity_label)
    gui.video_inspector_intensity_slider = QSlider(Qt.Horizontal)
    gui.video_inspector_intensity_slider.setRange(0, 100)
    gui.video_inspector_intensity_slider.setToolTip(
        t("How strongly the preset is applied (0 = off, 100 = full).")
    )
    intensity_row.addWidget(gui.video_inspector_intensity_slider, 1)
    gui.video_inspector_intensity_value_label = QLabel("0")
    gui.video_inspector_intensity_value_label.setFixedWidth(28)
    intensity_row.addWidget(gui.video_inspector_intensity_value_label)
    video_color_layout.addLayout(intensity_row)

    # --- Adjust sliders (brightness/contrast/saturation/...) ---
    gui.video_inspector_adjust_sliders = {}
    adjust_fields = [
        ("brightness", "Brightness"),
        ("contrast", "Contrast"),
        ("saturation", "Saturation"),
        ("temperature", "Temperature"),
        ("gamma", "Gamma"),
        ("hue", "Hue"),
    ]
    for field_key, field_label in adjust_fields:
        row = QHBoxLayout()
        lbl = QLabel(t(field_label))
        lbl.setObjectName("sectionTitle")
        lbl.setMinimumWidth(115)
        row.addWidget(lbl)
        slider = QSlider(Qt.Horizontal)
        slider.setRange(-100, 100)
        slider.setValue(0)
        row.addWidget(slider, 1)
        value_lbl = QLabel("0")
        value_lbl.setFixedWidth(28)
        row.addWidget(value_lbl)
        gui.video_inspector_adjust_sliders[field_key] = (slider, value_lbl)
        video_color_layout.addLayout(row)

    # --- Status + Reset ---
    gui.video_inspector_status_label = QLabel("")
    gui.video_inspector_status_label.setObjectName("helperLabel")
    gui.video_inspector_status_label.setWordWrap(True)
    video_color_layout.addWidget(gui.video_inspector_status_label)
    action_row = QHBoxLayout()
    gui.video_inspector_reset_btn = QPushButton(t("Reset"))
    gui.video_inspector_reset_btn.setToolTip(t("Reset all video filters to their defaults."))
    action_row.addWidget(gui.video_inspector_reset_btn)
    action_row.addStretch(1)
    video_color_layout.addLayout(action_row)
    video_color_layout.addStretch(1)

    gui.video_inspector_tabs.addTab(video_layout_page, t("Layout"))
    gui.video_inspector_tabs.addTab(video_transform_page, t("Crop & Rotate"))
    gui.video_inspector_tabs.addTab(video_color_page, t("Color"))
    video_layout.addWidget(gui.video_inspector_tabs, 1)

    # Wire the stack. Each card is wrapped in a QScrollArea so tall
    # content (audio sliders, blur settings, etc.) can scroll instead
    # of being clipped by the fixed shell width.
    def _wrap_in_scroll(card_widget):
        # Wrap each card in a QScrollArea so the inspector content
        # is scrollable when it exceeds the available height. The
        # subtitle card's own internal scroll area is flattened
        # (see below) to avoid nested scroll layers.
        scroll = QScrollArea()
        scroll.setObjectName("inspectorCardScroll")
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setWidget(card_widget)
        return scroll

    gui.inspector_stack.addWidget(_wrap_in_scroll(inspector_card))        # 0: subtitle
    gui.inspector_stack.addWidget(_wrap_in_scroll(audio_inspector_card))  # 1: audio
    gui.inspector_stack.addWidget(_wrap_in_scroll(blur_inspector_card))   # 2: blur
    gui.inspector_stack.addWidget(_wrap_in_scroll(video_inspector_card))  # 3: video (V1)
    gui.inspector_stack.addWidget(_wrap_in_scroll(default_inspector_card))  # 4: default
    gui.inspector_stack.addWidget(_wrap_in_scroll(logo_inspector_card))   # 5: logo (L1)
    gui.inspector_stack.addWidget(_wrap_in_scroll(mask_inspector_card))   # 6: mask (M1)
    gui.inspector_stack.addWidget(_wrap_in_scroll(text_inspector_card))   # 7: text (T1)
    gui.sequence_controller.attach_inspector(_wrap_in_scroll)
    gui.subtitle_inspector_card = inspector_card
    gui.inspector_stack.setCurrentIndex(4)

    # Style the scroll bar so it matches the dark theme
    gui.inspector_stack.setStyleSheet(
        "QScrollArea#inspectorCardScroll { background: transparent; border: none; }"
        "QScrollBar:vertical { border: none; background: #142030; width: 10px; margin: 0; }"
        "QScrollBar::handle:vertical { background: #35506f; min-height: 30px; border-radius: 5px; }"
        "QScrollBar::handle:vertical:hover { background: #416287; }"
        "QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }"
    )

    # Collapse tab: a narrow vertical strip on the left edge of the inspector.
    gui.inspector_collapse_tab = QPushButton("\u25b6")
    gui.inspector_collapse_tab.setObjectName("inspectorCollapseTab")
    gui.inspector_collapse_tab.setFixedWidth(16)
    gui.inspector_collapse_tab.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Expanding)
    gui.inspector_collapse_tab.setToolTip("Hide/show inspector panel")
    gui.inspector_collapse_tab.setCheckable(True)
    gui.inspector_collapse_tab.setChecked(True)  # expanded by default
    gui.inspector_collapse_tab.clicked.connect(gui.toggle_inspector_panel)
    inspector_shell_layout.addWidget(gui.inspector_collapse_tab)
    inspector_shell_layout.addWidget(gui.inspector_stack, 1)
    # Assign as the subtitle_inspector_toggle_btn so existing set_inspector_collapsed
    # logic can still sync its text
    gui.subtitle_inspector_toggle_btn = gui.inspector_collapse_tab

    gui.subtitle_inspector_shell = inspector_shell
    # Initial width; the actual value is recomputed by
    # `_sync_subtitle_inspector_shell_width` based on the active card.
    inspector_shell.setMinimumWidth(34)
    inspector_shell.setMaximumWidth(800)

    workspace_row = QHBoxLayout()
    workspace_row.setSpacing(6)
    # Inspector takes more horizontal space than the preview so the
    # audio/subtitle controls and segment editor are comfortable.
    workspace_row.addWidget(preview_card, 2)
    workspace_row.addWidget(inspector_shell, 3)

    # Keep Preview + Inspector and Timeline independently resizable.  The
    # previous 3:5 layout gave a 16:9 source only enough height to occupy a
    # small central portion of a wide preview panel.  A 45:55 default gives
    # the preview about 20% more vertical room while leaving the timeline
    # comfortably usable.  MpvVideoView recalculates its canvas and overlays
    # on every resize, so this does not alter any source/canvas coordinates.
    workspace_widget = QWidget()
    workspace_widget.setObjectName("previewWorkspace")
    workspace_widget.setLayout(workspace_row)
    gui.preview_workspace_widget = workspace_widget
    gui.preview_workspace_layout = workspace_row
    gui.timeline_card = timeline_card
    # 270 px preview + transport row + card margins/spacing.  This prevents
    # the native MPV surface from extending over the transport controls when
    # the splitter is dragged upward on a smaller window.
    workspace_widget.setMinimumHeight(280)
    # Keep a compact practical minimum for the editor timeline.
    timeline_card.setMinimumHeight(280)
    gui._responsive_workspace_minimum_height = 280
    gui._responsive_timeline_minimum_height = 280

    gui.preview_timeline_splitter = QSplitter(Qt.Vertical)
    gui.preview_timeline_splitter.setObjectName("previewTimelineSplitter")
    gui.preview_timeline_splitter.setChildrenCollapsible(False)
    gui.preview_timeline_splitter.setOpaqueResize(True)
    gui.preview_timeline_splitter.setHandleWidth(5)
    gui.preview_timeline_splitter.setStyleSheet(
        "QSplitter::handle { background: #1b2a3d; margin: 2px 0; }"
        "QSplitter::handle:hover { background: #3a6289; }"
    )
    gui.preview_timeline_splitter.addWidget(workspace_widget)
    gui.preview_timeline_splitter.addWidget(timeline_card)
    gui.preview_timeline_splitter.handle(1).setEnabled(True)
    gui.preview_timeline_splitter.handle(1).setCursor(Qt.SplitVCursor)
    gui.preview_timeline_splitter.setStretchFactor(0, 52)
    gui.preview_timeline_splitter.setStretchFactor(1, 48)

    # Do not permit an extreme Preview expansion to clip the Timeline card
    # below a usable viewport.
    gui._constraining_preview_timeline_splitter = False

    def _keep_timeline_accessible(_pos, _index):
        splitter = gui.preview_timeline_splitter
        if getattr(gui, "_constraining_preview_timeline_splitter", False):
            return
        sizes = splitter.sizes()
        if len(sizes) != 2:
            return
        min_timeline_height = int(
            getattr(gui, "_responsive_timeline_minimum_height", 280) or 280
        )
        if sizes[1] >= min_timeline_height:
            return
        available = sum(sizes)
        if available <= min_timeline_height:
            return
        gui._constraining_preview_timeline_splitter = True
        try:
            splitter.setSizes([max(1, available - min_timeline_height), min_timeline_height])
        finally:
            gui._constraining_preview_timeline_splitter = False

    gui.preview_timeline_splitter.splitterMoved.connect(_keep_timeline_accessible)

    portrait_top_deck = QWidget()
    portrait_top_deck.setObjectName("portraitTopDeck")
    portrait_top_deck_layout = QHBoxLayout(portrait_top_deck)
    portrait_top_deck_layout.setContentsMargins(0, 0, 0, 0)
    portrait_top_deck_layout.setSpacing(6)
    gui.portrait_top_deck = portrait_top_deck
    gui.portrait_top_deck_layout = portrait_top_deck_layout

    portrait_preview_widget = QWidget()
    portrait_preview_widget.setObjectName("portraitPreviewWidget")
    portrait_preview_layout = QHBoxLayout(portrait_preview_widget)
    portrait_preview_layout.setContentsMargins(0, 0, 0, 0)
    portrait_preview_layout.setSpacing(8)
    gui.portrait_preview_widget = portrait_preview_widget
    gui.portrait_preview_layout = portrait_preview_layout

    portrait_workspace_splitter = QSplitter(Qt.Horizontal)
    portrait_workspace_splitter.setObjectName("portraitWorkspaceSplitter")
    portrait_workspace_splitter.setChildrenCollapsible(False)
    portrait_workspace_splitter.setOpaqueResize(True)
    portrait_workspace_splitter.setHandleWidth(7)
    portrait_workspace_splitter.setStyleSheet(
        "QSplitter::handle { background: #1b2a3d; margin: 0 2px; }"
        "QSplitter::handle:hover { background: #3a6289; }"
    )
    portrait_workspace_splitter.hide()
    gui.portrait_workspace_splitter = portrait_workspace_splitter

    right_layout.addWidget(gui.preview_timeline_splitter, 1)

    _orig_sync_inspector_width = getattr(gui, "_sync_subtitle_inspector_shell_width", None)

    def _adaptive_sync_inspector_shell_width(visible=None):
        if getattr(gui, "_workspace_layout_mode", "landscape") == "portrait":
            shell = getattr(gui, "subtitle_inspector_shell", None)
            if shell is not None:
                shell.setMinimumWidth(200)
                shell.setMaximumWidth(16777215)
                shell.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
            return
        if callable(_orig_sync_inspector_width):
            _orig_sync_inspector_width(visible)

    gui._sync_subtitle_inspector_shell_width = _adaptive_sync_inspector_shell_width

    def _set_default_preview_timeline_sizes():
        mode = getattr(gui, "_workspace_layout_mode", "landscape")
        splitter = gui.preview_timeline_splitter
        parent = splitter.parent()
        if parent is not None and parent.layout() is not None:
            parent.layout().activate()
        min_timeline = int(
            getattr(gui, "_responsive_timeline_minimum_height", 280) or 280
        )
        if mode == "portrait":
            port_splitter = getattr(gui, "portrait_workspace_splitter", None)
            if port_splitter is not None:
                p_parent = port_splitter.parent()
                if p_parent is not None and p_parent.layout() is not None:
                    p_parent.layout().activate()
                avail_w = sum(port_splitter.sizes()) or port_splitter.width()
                if avail_w > 0:
                    preview_col_w = min(520, max(440, int(round(avail_w * 0.38))))
                    middle_col_w = max(300, avail_w - preview_col_w)
                    port_splitter.setSizes([middle_col_w, preview_col_w])

            available = sum(splitter.sizes()) or splitter.height()
            if available > 0:
                inspector_height = min(400, max(1, available - min_timeline))
                timeline_height = max(min_timeline, available - inspector_height)
                splitter.setSizes([inspector_height, timeline_height])
                w0 = splitter.widget(0)
                if w0 is not None:
                    w0.resize(splitter.width(), inspector_height)
                    if w0.layout() is not None:
                        w0.layout().activate()
        else:
            available = sum(splitter.sizes()) or splitter.height()
            if available > 0:
                timeline_height = max(min_timeline, int(round(available * 0.48)))
                preview_height = max(1, available - timeline_height)
                splitter.setSizes([preview_height, timeline_height])
                w0 = splitter.widget(0)
                if w0 is not None:
                    w0.resize(splitter.width(), preview_height)
                    if w0.layout() is not None:
                        w0.layout().activate()
                    for idx in range(w0.layout().count() if w0.layout() else 0):
                        item = w0.layout().itemAt(idx)
                        child_w = item.widget() if item else None
                        if child_w and child_w.layout():
                            child_w.layout().activate()

        if hasattr(gui, "_sync_canvas_bound_overlays"):
            try:
                gui._sync_canvas_bound_overlays()
            except Exception:
                pass

    # MainWindow calls this from its first show event, when the splitter has
    # real dimensions but before the editor's first visible paint.
    gui._set_default_preview_timeline_sizes = _set_default_preview_timeline_sizes
    gui._apply_workspace_layout_mode = lambda mode: apply_workspace_layout_mode(gui, mode)
    orig_set_mode = getattr(gui, "set_workspace_layout_mode", None)

    def _set_mode(mode: str):
        if callable(orig_set_mode):
            orig_set_mode(mode)
        else:
            apply_workspace_layout_mode(gui, mode)

    gui.set_workspace_layout_mode = _set_mode
    gui._workspace_layout_mode = "landscape"
    gui._applied_workspace_layout_mode = "landscape"

    initial_mode = getattr(gui, "_workspace_layout_mode", "landscape")
    if initial_mode == "portrait":
        apply_workspace_layout_mode(gui, "portrait")

    bind_help(gui.preview_card, "editor.preview_tools")
    bind_help(gui.preview_blur_group_widget, "editor.preview_tools")
    bind_help(gui.blur_add_btn, "editor.preview_tools")
    bind_help(gui.add_logo_btn, "editor.preview_tools")
    bind_help(gui.add_pip_btn, "editor.preview_tools")
    bind_help(gui.add_mask_btn, "editor.preview_tools")
    bind_help(gui.add_text_btn, "editor.preview_tools")
    bind_help(gui.add_background_btn, "editor.preview_tools")
    bind_help(gui.ocr_region_btn, "editor.preview_tools")
    bind_help(gui.ocr_translator_btn, "editor.preview_tools")
    bind_help(gui.timeline, "editor.timeline")
    bind_help(gui.inspector_stack, "editor.inspector")

    return right_panel
