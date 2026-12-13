import os

import sys

from PySide6.QtCore import QUrl
from PySide6.QtWidgets import QLabel, QMessageBox, QDialog, QScrollArea, QVBoxLayout

try:
    from i18n import t
except ImportError:
    from ui.i18n import t


def log_message(gui, message: str):
    if not message:
        return
    text = str(message)
    # PyInstaller's windowed bootloader sets both __stdout__ and stdout to
    # None. Logging must never interrupt media/timeline initialization just
    # because there is no attached console.
    # Prefer the active stream. ``ui.gui`` replaces it with a tee that writes
    # the packaged application's persistent CapCap\temp\capcap_runtime.log.
    # Writing to ``__stdout__`` first bypassed that file entirely.
    stream = getattr(sys, "stdout", None) or getattr(sys, "__stdout__", None)
    if stream is not None:
        try:
            stream.write(text + "\n")
            stream.flush()
            # The runtime tee already forwards this line to the same window.
            if getattr(getattr(stream, "_collector", None), "_window", None) is gui:
                return
        except (AttributeError, OSError, ValueError):
            pass
    if hasattr(gui, "runtime_log_received"):
        gui.runtime_log_received.emit(text)


def clear_log(gui):
    gui._runtime_logs = []
    gui._pending_runtime_log_entries = []
    gui._runtime_log_view_entry_count = 0
    timer = getattr(gui, "_runtime_log_flush_timer", None)
    if timer is not None:
        timer.stop()
    view = getattr(gui, "runtime_log_view", None)
    if view is not None:
        view.clear()


def show_error(gui, title: str, short_msg: str, details: str = ""):
    if details:
        print(f"[{title}] {details}")
    parent = gui
    if hasattr(gui, "pipeline_controller") and getattr(gui.pipeline_controller, "progress_dialog", None) is not None:
        dlg = gui.pipeline_controller.progress_dialog
        if dlg.isVisible():
            parent = dlg
    elif hasattr(gui, "_active_progress_dialogs"):
        try:
            active = gui._active_progress_dialogs()
            if active:
                parent = active[-1]
        except Exception:
            pass
    QMessageBox.critical(parent, t(title), t(short_msg))


def show_frame_preview_dialog(gui, image_path: str, qpixmap_cls, qt):
    dialog = QDialog(gui)
    if hasattr(gui, "light_window_icon") and gui.light_window_icon and not gui.light_window_icon.isNull():
        dialog.setWindowIcon(gui.light_window_icon)
    dialog.setWindowTitle(t("Large Frame Preview"))
    dialog.resize(720, 820)

    layout = QVBoxLayout(dialog)
    scroll = QScrollArea()
    scroll.setWidgetResizable(True)
    label = QLabel()
    label.setAlignment(qt.AlignCenter)
    pixmap = qpixmap_cls(image_path)
    if not pixmap.isNull():
        scaled = pixmap.scaled(660, 720, qt.KeepAspectRatio, qt.SmoothTransformation)
        label.setPixmap(scaled)
    scroll.setWidget(label)
    layout.addWidget(scroll)

    path_label = QLabel(image_path)
    path_label.setWordWrap(True)
    layout.addWidget(path_label)
    dialog.exec()


def show_processed_files(gui):
    def fmt(label, path):
        if not path:
            return f"- {t(label)}: ({t('None')})"
        status = t("OK") if os.path.exists(path) else t("MISSING")
        return f"- {t(label)}: [{status}]\n  {path}"

    lines = []
    lines.append(t("Generated / Selected Files:\n"))
    lines.append(fmt("Video", gui.video_path_edit.text()))
    lines.append(fmt("Extracted Audio", gui.processed_artifacts.get("audio_extracted") or gui.last_extracted_audio))
    lines.append(fmt("Vocals", gui.processed_artifacts.get("vocals") or gui.last_vocals_path))
    lines.append(fmt("Music (no_vocals)", gui.processed_artifacts.get("music") or gui.last_music_path))
    lines.append(fmt("Original SRT", gui.processed_artifacts.get("srt_original") or gui.last_original_srt_path))
    lines.append(fmt("Translated SRT", gui.processed_artifacts.get("srt_translated") or gui.last_translated_srt_path))
    lines.append(fmt("Vietnamese Voice (TTS)", gui.processed_artifacts.get("voice_vi") or gui.last_voice_vi_path))
    lines.append(fmt("Mixed Audio (BG + VI Voice)", gui.processed_artifacts.get("mixed_vi") or gui.last_mixed_vi_path))
    lines.append(fmt("Preview Video (temp)", gui.processed_artifacts.get("preview_video") or gui.last_preview_video_path))
    lines.append(fmt("Final Exported Video", gui.processed_artifacts.get("final_video") or gui.last_exported_video_path))

    QMessageBox.information(gui, t("Processed Files"), "\n\n".join(lines))


def cleanup_temp_preview_files(gui):
    try:
        if getattr(gui, "media_player", None):
            gui.media_player.stop()
            gui.media_player.setSource(QUrl())
    except Exception:
        pass

    preview_temp_root = ""
    if hasattr(gui, "get_project_temp_path"):
        preview_temp_root = gui.get_project_temp_path("preview")

    paths = [
        gui.last_preview_video_path,
        gui.last_exact_preview_5s_path,
        gui.last_exact_preview_frame_path,
        os.path.join(preview_temp_root, "preview_subtitle_5s.srt") if preview_temp_root else "",
        os.path.join(preview_temp_root, "preview_subtitle_full.srt") if preview_temp_root else "",
    ]
    for path in paths:
        gui.cleanup_file_if_exists(path)

    # Prune old styled preview renders to avoid temp folder bloat.
    try:
        temp_root = preview_temp_root
        if os.path.isdir(temp_root):
            candidates = []
            for name in os.listdir(temp_root):
                lower = name.lower()
                if name.startswith("preview_vi_voice_") and lower.endswith(".mp4"):
                    full = os.path.join(temp_root, name)
                    if os.path.isfile(full):
                        candidates.append(full)
            candidates.sort(key=lambda p: os.path.getmtime(p), reverse=True)
            for old_path in candidates[2:]:
                gui.cleanup_file_if_exists(old_path)
    except Exception:
        pass

    gui.last_preview_video_path = ""
    gui.last_exact_preview_5s_path = ""
    gui.last_exact_preview_frame_path = ""
    gui.processed_artifacts.pop("preview_video", None)
    gui.processed_artifacts.pop("preview_video_5s", None)
    gui.processed_artifacts.pop("preview_frame", None)


def apply_windows_dark_title_bar(widget) -> bool:
    """Enable immersive dark title bar on Windows 10/11 using DWM API."""
    if widget is not None:
        try:
            widget._has_dark_title_bar = True
        except Exception:
            pass
    if sys.platform != "win32":
        return False
    try:
        import ctypes
        hwnd = int(widget.winId())
        # DWMWA_USE_IMMERSIVE_DARK_MODE = 20 (Windows 10 build 18985+ and Windows 11)
        # Attribute 19 was used in Windows 10 builds 17763 to 18363
        value = ctypes.c_int(1)
        dwm = ctypes.windll.dwmapi
        res = dwm.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(value), ctypes.sizeof(value))
        if res != 0:
            res = dwm.DwmSetWindowAttribute(hwnd, 19, ctypes.byref(value), ctypes.sizeof(value))
        return res == 0
    except Exception:
        return False


def is_windows_system_dark_theme() -> bool:
    """Check whether Windows system/taskbar theme is currently in dark mode."""
    if sys.platform != "win32":
        return True
    try:
        import winreg

        key = winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize",
        )
        val, _ = winreg.QueryValueEx(key, "SystemUsesLightTheme")
        return val == 0
    except Exception:
        return True


def build_contrasting_window_icon(image_path: str, is_dark_bg: bool = None):
    """Generate a multi-resolution QIcon that contrasts with the title bar and taskbar background.

    When the background is dark (default on Windows dark mode / dark title bar),
    tints the dark silhouette logo to crisp white (#FFFFFF) so it stands out clearly
    on the window title bar, Windows taskbar, and Alt-Tab switcher.

    When the background is light (standard Windows dialog / popup title bars),
    tints the silhouette logo to solid black (#000000) so it stands out clearly
    on the light/white window header without blending into the background.
    """
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap

    if not image_path or not os.path.exists(image_path):
        return QIcon()

    if is_dark_bg is None:
        is_dark_bg = is_windows_system_dark_theme()

    # Prefer PNG sibling if available for clean vector/raster downscaling
    png_candidate = os.path.splitext(image_path)[0] + ".png"
    if os.path.exists(png_candidate):
        master_pixmap = QPixmap(png_candidate)
    elif str(image_path).lower().endswith(".ico"):
        master_pixmap = QIcon(image_path).pixmap(256, 256)
    else:
        master_pixmap = QPixmap(image_path)

    if master_pixmap.isNull():
        return QIcon(image_path)

    tint_color = QColor(255, 255, 255) if is_dark_bg else QColor(0, 0, 0)
    tinted = QPixmap(master_pixmap.size())
    tinted.fill(Qt.transparent)
    painter = QPainter(tinted)
    painter.drawPixmap(0, 0, master_pixmap)
    painter.setCompositionMode(QPainter.CompositionMode_SourceIn)
    painter.fillRect(tinted.rect(), tint_color)
    painter.end()
    base_pixmap = tinted

    icon = QIcon()
    for size in (16, 20, 24, 32, 48, 64, 128, 256):
        canvas = QPixmap(size, size)
        canvas.fill(Qt.transparent)
        scaled = base_pixmap.scaled(size, size, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        x = (size - scaled.width()) // 2
        y = (size - scaled.height()) // 2
        painter = QPainter(canvas)
        painter.drawPixmap(x, y, scaled)
        painter.end()
        icon.addPixmap(canvas)
    return icon


class DialogContrastingIconFilter:
    """Event filter that ensures popup windows and dialogs display a black contrasting icon."""

    def __init__(self, black_icon, parent=None):
        from PySide6.QtCore import QObject
        self._qobject = QObject(parent)
        self.black_icon = black_icon

    def eventFilter(self, watched, event):
        try:
            from PySide6.QtCore import QEvent
            from PySide6.QtWidgets import QDialog
            if event.type() in (QEvent.Show, QEvent.Polish):
                if isinstance(watched, QDialog):
                    if not getattr(watched, "_has_dark_title_bar", False) and type(watched).__name__ != "LauncherWindow":
                        if not getattr(watched, "_has_contrasting_popup_icon", False):
                            watched.setWindowIcon(self.black_icon)
                            watched._has_contrasting_popup_icon = True
        except Exception:
            pass
        return False


def install_dialog_icon_filter(app, icon_path: str = None):
    """Install an application-wide event filter that applies a black icon to popups and dialogs."""
    from PySide6.QtCore import QObject, QEvent
    from PySide6.QtWidgets import QDialog

    if app is None or not icon_path or not os.path.exists(icon_path):
        return None
    black_icon = build_contrasting_window_icon(icon_path, is_dark_bg=False)
    if black_icon.isNull():
        return None

    class _Filter(QObject):
        def eventFilter(self, watched, event):
            try:
                if event.type() in (QEvent.Show, QEvent.Polish):
                    if isinstance(watched, QDialog):
                        if not getattr(watched, "_has_dark_title_bar", False) and type(watched).__name__ != "LauncherWindow":
                            if not getattr(watched, "_has_contrasting_popup_icon", False):
                                watched.setWindowIcon(black_icon)
                                watched._has_contrasting_popup_icon = True
            except Exception:
                pass
            return super().eventFilter(watched, event)

    filter_obj = _Filter(parent=app)
    app.installEventFilter(filter_obj)
    app._dialog_contrasting_icon_filter = filter_obj
    return filter_obj


def set_windows_normal_geometry(widget, x: int, y: int, width: int, height: int) -> bool:
    """Configure the restored (normal) position for a maximized window on Windows via Win32 API.

    This ensures that when a window starts maximized, Windows knows the exact centered,
    safe coordinates to restore down to, preventing the title bar from ever being pushed off-screen.
    """
    if sys.platform != "win32":
        return False
    try:
        import ctypes
        from ctypes import wintypes

        class POINT(ctypes.Structure):
            _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]

        class RECT(ctypes.Structure):
            _fields_ = [("left", wintypes.LONG), ("top", wintypes.LONG), ("right", wintypes.LONG), ("bottom", wintypes.LONG)]

        class WINDOWPLACEMENT(ctypes.Structure):
            _fields_ = [
                ("length", wintypes.UINT),
                ("flags", wintypes.UINT),
                ("showCmd", wintypes.UINT),
                ("ptMinPosition", POINT),
                ("ptMaxPosition", POINT),
                ("rcNormalPosition", RECT),
            ]

        hwnd = int(widget.winId())
        wp = WINDOWPLACEMENT()
        wp.length = ctypes.sizeof(WINDOWPLACEMENT)
        if ctypes.windll.user32.GetWindowPlacement(hwnd, ctypes.byref(wp)):
            wp.rcNormalPosition.left = int(x)
            wp.rcNormalPosition.top = int(y)
            wp.rcNormalPosition.right = int(x + width)
            wp.rcNormalPosition.bottom = int(y + height)
            if not widget.isVisible():
                wp.showCmd = 0  # SW_HIDE: layout preparation must not show the window.
            return bool(ctypes.windll.user32.SetWindowPlacement(hwnd, ctypes.byref(wp)))
    except Exception:
        pass
    return False


def apply_application_dark_theme(target):
    """Apply CapCap's deep dark palette to the QApplication or window.

    This ensures that Windows Win32 window creation and Qt canvas painting
    use a dark navy erase brush (#101826) instead of the OS default white (#FFFFFF),
    preventing any white background flash during window show and layout transitions.
    """
    try:
        from PySide6.QtCore import Qt
        from PySide6.QtGui import QColor, QPalette

        dark_palette = QPalette()
        dark_palette.setColor(QPalette.Window, QColor("#101826"))
        dark_palette.setColor(QPalette.WindowText, QColor("#dbe5f3"))
        dark_palette.setColor(QPalette.Base, QColor("#101826"))
        dark_palette.setColor(QPalette.AlternateBase, QColor("#121b2b"))
        dark_palette.setColor(QPalette.ToolTipBase, QColor("#101826"))
        dark_palette.setColor(QPalette.ToolTipText, QColor("#dbe5f3"))
        dark_palette.setColor(QPalette.Text, QColor("#dbe5f3"))
        dark_palette.setColor(QPalette.Button, QColor("#121b2b"))
        dark_palette.setColor(QPalette.ButtonText, QColor("#dbe5f3"))
        dark_palette.setColor(QPalette.BrightText, Qt.red)
        dark_palette.setColor(QPalette.Link, QColor("#38bdf8"))
        dark_palette.setColor(QPalette.Highlight, QColor("#0ea5e9"))
        dark_palette.setColor(QPalette.HighlightedText, Qt.white)
        target.setPalette(dark_palette)
    except Exception:
        pass


def install_selection_wheel_guard(app):
    """Disable accidental wheel selection changes on combo boxes and tab bars.

    Forwards wheel events to the nearest enclosing QAbstractScrollArea within
    the same window while leaving spin boxes, sliders, scrollbars, and open
    dropdown popups untouched.
    """
    if app is None:
        return None
    existing = getattr(app, "_capcap_selection_wheel_guard", None)
    if existing is not None:
        return existing

    from PySide6.QtCore import QEvent, QObject
    from PySide6.QtWidgets import (
        QAbstractScrollArea,
        QApplication,
        QComboBox,
        QLineEdit,
        QTabBar,
    )

    class _SelectionWheelGuard(QObject):
        def eventFilter(self, watched, event):
            try:
                if event is None or event.type() != QEvent.Type.Wheel:
                    return False

                blocked_widget = None
                if isinstance(watched, (QComboBox, QTabBar)):
                    blocked_widget = watched
                elif isinstance(watched, QLineEdit):
                    parent_widget = watched.parentWidget()
                    if isinstance(parent_widget, QComboBox) and watched is parent_widget.lineEdit():
                        blocked_widget = parent_widget

                if blocked_widget is None:
                    return False

                event.ignore()

                first_scroll_area = None
                scrollable_match = None
                if not blocked_widget.isWindow():
                    parent = blocked_widget.parentWidget()
                    while parent is not None:
                        if isinstance(parent, QAbstractScrollArea):
                            if first_scroll_area is None:
                                first_scroll_area = parent
                            vbar = parent.verticalScrollBar()
                            hbar = parent.horizontalScrollBar()
                            can_vscroll = vbar is not None and vbar.maximum() > vbar.minimum()
                            can_hscroll = hbar is not None and hbar.maximum() > hbar.minimum()
                            if can_vscroll or can_hscroll:
                                scrollable_match = parent
                                break
                        if parent.isWindow():
                            break
                        parent = parent.parentWidget()

                target_scroll = scrollable_match or first_scroll_area
                if target_scroll is not None:
                    viewport = target_scroll.viewport()
                    if viewport is not None:
                        QApplication.sendEvent(viewport, event)

                return True
            except RuntimeError:
                return False

    guard = _SelectionWheelGuard(parent=app)
    app.installEventFilter(guard)
    app._capcap_selection_wheel_guard = guard
    return guard




