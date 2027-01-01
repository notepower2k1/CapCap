from PySide6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QLabel, 
    QProgressBar, QFrame, QScrollArea, QWidget, 
    QGraphicsDropShadowEffect, QPushButton, QProgressDialog, QApplication, QSizePolicy
)
import time
from PySide6.QtCore import Qt, QTimer, Signal, QEvent
from PySide6.QtGui import QColor, QPixmap

try:
    from i18n import t
except ImportError:
    from ui.i18n import t


class BackgroundableProgressDialog(QProgressDialog):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._background_only = True

    def set_background_only(self, enabled: bool):
        self._background_only = bool(enabled)

    def closeEvent(self, event):
        if self._background_only:
            self.hide()
            event.ignore()
            return
        super().closeEvent(event)


class ExportProgressDialog(QDialog):
    """Export progress dialog with side-by-side Cancel and Run in background buttons."""

    canceled = Signal()

    def __init__(self, label_text: str, background_button_text: str, minimum: int = 0, maximum: int = 100, parent=None):
        super().__init__(parent)
        self._background_only = True
        self._preview_user_hidden = False
        self._has_live_frame = False
        self._hidden_to_background = False
        self._live_preview_pixmap = QPixmap()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 16)
        layout.setSpacing(12)

        self._label = QLabel(label_text, self)
        self._label.setWordWrap(True)
        layout.addWidget(self._label)

        # Live preview section: hidden until the first encoded frame arrives.
        self.live_preview_container = QWidget(self)
        live_layout = QVBoxLayout(self.live_preview_container)
        live_layout.setContentsMargins(0, 0, 0, 0)
        live_layout.setSpacing(6)

        live_header = QHBoxLayout()
        live_header.setContentsMargins(0, 0, 0, 0)
        live_header.setSpacing(8)
        self.live_preview_time_label = QLabel("", self.live_preview_container)
        self.live_preview_time_label.setStyleSheet("color: #9fb7d5; font-size: 12px; font-weight: 600;")
        live_header.addWidget(self.live_preview_time_label)
        live_header.addStretch(1)
        self.toggle_preview_btn = QPushButton(t("Hide preview"), self.live_preview_container)
        self.toggle_preview_btn.setStyleSheet(
            "QPushButton { background-color: #24364f; color: #ffffff; border: 1px solid #335171; "
            "border-radius: 8px; padding: 4px 10px; font-size: 12px; font-weight: 600; }"
            "QPushButton:hover { background-color: #2d4665; border-color: #4575a8; }"
        )
        self.toggle_preview_btn.clicked.connect(self._toggle_live_preview)
        live_header.addWidget(self.toggle_preview_btn)
        live_layout.addLayout(live_header)

        self.live_preview_image_label = QLabel(self.live_preview_container)
        self.live_preview_image_label.setAlignment(Qt.AlignCenter)
        self.live_preview_image_label.setFixedSize(480, 270)
        self.live_preview_image_label.setStyleSheet(
            "background-color: #050a12; border: 1px solid #24364f; border-radius: 8px;"
        )
        self.live_preview_image_label.hide()
        live_layout.addWidget(self.live_preview_image_label, 0, Qt.AlignHCenter)

        self.live_preview_container.hide()
        layout.addWidget(self.live_preview_container)

        self._progress_bar = QProgressBar(self)
        self._progress_bar.setRange(minimum, maximum)
        self._progress_bar.setValue(minimum)
        layout.addWidget(self._progress_bar)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)
        btn_row.addStretch(1)

        self.cancel_button = QPushButton(t("Cancel export"), self)
        self.cancel_button.setObjectName("exportCancelBtn")
        btn_row.addWidget(self.cancel_button)

        self.background_button = QPushButton(background_button_text, self)
        self.background_button.setObjectName("exportBackgroundBtn")
        self.background_button.clicked.connect(self._on_background_clicked)
        btn_row.addWidget(self.background_button)

        layout.addLayout(btn_row)

    def _on_background_clicked(self):
        self._hidden_to_background = True
        self.canceled.emit()

    @staticmethod
    def _format_live_time(seconds: float, force_hours: bool = False) -> str:
        try:
            total = max(0, int(float(seconds or 0.0)))
        except (TypeError, ValueError):
            total = 0
        hours, remainder = divmod(total, 3600)
        minutes, secs = divmod(remainder, 60)
        if force_hours or hours > 0:
            return f"{hours:02d}:{minutes:02d}:{secs:02d}"
        return f"{minutes:02d}:{secs:02d}"

    def _recenter_on_parent_or_screen(self) -> None:
        self.adjustSize()
        parent = self.parentWidget()
        if parent is not None:
            anchor = parent.window() or parent
            center = anchor.frameGeometry().center()
            screen = anchor.screen() or self.screen() or QApplication.primaryScreen()
        else:
            screen = self.screen() or QApplication.primaryScreen()
            center = (
                screen.availableGeometry().center()
                if screen is not None
                else self.frameGeometry().center()
            )
        avail = screen.availableGeometry() if screen is not None else None
        w = max(self.width(), self.sizeHint().width())
        h = max(self.height(), self.sizeHint().height())
        x = center.x() - w // 2
        y = center.y() - h // 2
        if avail is not None and avail.isValid():
            x = max(avail.left(), min(x, max(avail.left(), avail.right() - w + 1)))
            y = max(avail.top(), min(y, max(avail.top(), avail.bottom() - h + 1)))
        self.move(int(x), int(y))

    def _toggle_live_preview(self):
        was_visible = bool(
            self.live_preview_container.isVisible() and self.live_preview_image_label.isVisible()
        )
        self._preview_user_hidden = not self._preview_user_hidden
        if self._preview_user_hidden:
            self.live_preview_image_label.hide()
            self.toggle_preview_btn.setText(t("Show preview"))
        else:
            if self._has_live_frame:
                self.live_preview_image_label.show()
            self.toggle_preview_btn.setText(t("Hide preview"))
        if bool(
            self.live_preview_container.isVisible() and self.live_preview_image_label.isVisible()
        ) != was_visible:
            self._recenter_on_parent_or_screen()

    def set_live_preview_frame(self, jpg_bytes: bytes, current_sec: float = 0.0, total_sec: float = 0.0) -> bool:
        if not jpg_bytes:
            return False
        pixmap = QPixmap()
        try:
            loaded = pixmap.loadFromData(bytes(jpg_bytes))
        except Exception:
            loaded = False
        if not loaded or pixmap.isNull():
            return False

        was_preview_visible = bool(
            self.live_preview_container.isVisible() and self.live_preview_image_label.isVisible()
        )
        self._live_preview_pixmap = pixmap
        self._has_live_frame = True
        self.live_preview_container.show()

        try:
            current_value = float(current_sec or 0.0)
        except (TypeError, ValueError):
            current_value = 0.0
        try:
            total_value = float(total_sec or 0.0)
        except (TypeError, ValueError):
            total_value = 0.0
        use_hours = max(current_value, total_value) >= 3600.0
        current_text = self._format_live_time(current_value, force_hours=use_hours)
        if total_value > 0.0:
            self.live_preview_time_label.setText(
                f"{current_text} / {self._format_live_time(total_value, force_hours=use_hours)}"
            )
        else:
            self.live_preview_time_label.setText(current_text)

        if not self._preview_user_hidden:
            self.live_preview_image_label.show()
            scaled = pixmap.scaled(
                480,
                270,
                Qt.KeepAspectRatio,
                Qt.SmoothTransformation,
            )
            self.live_preview_image_label.setPixmap(scaled)
        else:
            self.live_preview_image_label.hide()
        now_preview_visible = bool(
            self.live_preview_container.isVisible() and self.live_preview_image_label.isVisible()
        )
        if now_preview_visible != was_preview_visible:
            self._recenter_on_parent_or_screen()
        return True

    def is_hidden_to_background(self) -> bool:
        return bool(self._hidden_to_background)

    def reset_background_hidden(self) -> None:
        self._hidden_to_background = False

    def set_background_only(self, enabled: bool):
        self._background_only = bool(enabled)

    def setLabelText(self, text: str):
        self._label.setText(text)
        if self.sizeHint().height() > self.height():
            self.adjustSize()

    def labelText(self) -> str:
        return self._label.text()

    def setValue(self, value: int):
        self._progress_bar.setValue(value)

    def value(self) -> int:
        return self._progress_bar.value()

    def setRange(self, minimum: int, maximum: int):
        self._progress_bar.setRange(minimum, maximum)

    def maximum(self) -> int:
        return self._progress_bar.maximum()

    def setCancelButtonText(self, text: str):
        self.background_button.setText(text)

    def setMinimumDuration(self, _ms: int):
        return None

    def setAutoReset(self, _enabled: bool):
        return None

    def setAutoClose(self, _enabled: bool):
        return None

    def closeEvent(self, event):
        if self._background_only:
            self._hidden_to_background = True
            self.hide()
            event.ignore()
            return
        self._hidden_to_background = True
        super().closeEvent(event)

class StepWidget(QFrame):
    def __init__(self, name, parent=None):
        super().__init__(parent)
        self.setObjectName("stepWidget")
        self.status = "pending"
        self.setStyleSheet("""
            #stepWidget {
                background-color: rgba(30, 30, 30, 180);
                border: 1px solid rgba(255, 255, 255, 10);
                border-radius: 12px;
                padding: 10px;
                margin-bottom: 6px;
            }
            QLabel {
                color: #e0e0e0;
                font-family: 'Segoe UI', system-ui, sans-serif;
            }
            #stepName {
                font-size: 14px;
                font-weight: 600;
            }
            #stepStatus {
                font-size: 12px;
                font-weight: 500;
            }
        """)
        
        layout = QHBoxLayout(self)
        layout.setContentsMargins(15, 12, 15, 12)
        
        self.indicator = QWidget()
        self.indicator.setFixedSize(10, 10)
        self.indicator.setStyleSheet("background-color: #444; border-radius: 5px;")
        layout.addWidget(self.indicator)
        layout.addSpacing(10)
        
        self.name_label = QLabel(name)
        self.name_label.setObjectName("stepName")
        layout.addWidget(self.name_label)
        
        layout.addStretch()
        
        self.status_label = QLabel("Pending")
        self.status_label.setObjectName("stepStatus")
        self.status_label.setFixedWidth(90)
        self.status_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        layout.addWidget(self.status_label)
        
        # Pulse animation for running state
        self.pulse_timer = QTimer(self)
        self.pulse_timer.setInterval(800)
        self.pulse_timer.timeout.connect(self._toggle_pulse)
        self._pulse_state = False

    def set_status(self, status):
        self.status = status
        if status == "running":
            self.status_label.setText(t("Processing"))
            self.status_label.setStyleSheet("color: #00E5FF;")
            self.indicator.setStyleSheet("background-color: #00E5FF; border: 2px solid rgba(0, 229, 255, 50);")
            self.setStyleSheet(self.styleSheet() + "#stepWidget { border: 1px solid rgba(0, 229, 255, 80); background-color: rgba(0, 229, 255, 15); }")
            self.pulse_timer.start()
        elif status == "done":
            self.status_label.setText(t("Completed"))
            self.status_label.setStyleSheet("color: #00FF88;")
            self.indicator.setStyleSheet("background-color: #00FF88;")
            self.setStyleSheet(self.styleSheet().replace("rgba(0, 229, 255, 80)", "rgba(0, 255, 136, 40)").replace("rgba(0, 229, 255, 15)", "rgba(0, 0, 0, 180)"))
            self.pulse_timer.stop()
        elif status == "failed":
            self.status_label.setText(t("Failed"))
            self.status_label.setStyleSheet("color: #FF4444;")
            self.indicator.setStyleSheet("background-color: #FF4444;")
            self.setStyleSheet(self.styleSheet() + "#stepWidget { border: 1px solid rgba(255, 68, 68, 80); background-color: rgba(255, 68, 68, 15); }")
            self.pulse_timer.stop()
        elif status == "skipped":
            self.status_label.setText(t("Skipped"))
            self.status_label.setStyleSheet("color: #f5c86a;")
            self.indicator.setStyleSheet("background-color: #f5c86a;")
            self.pulse_timer.stop()
        else:
            self.status_label.setText(t("Pending"))
            self.status_label.setStyleSheet("color: #666;")
            self.indicator.setStyleSheet("background-color: #444; border-radius: 5px;")
        
    def _toggle_pulse(self):
        self._pulse_state = not self._pulse_state
        alpha = 255 if self._pulse_state else 150
        self.indicator.setStyleSheet(f"background-color: rgba(0, 229, 255, {alpha}); border-radius: 5px;")

class PipelineProgressDialog(QDialog):
    stop_requested = Signal()
    listen_ready_requested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._stopped = False
        self._drag_pos = None
        self._manually_moved = False
        self._syncing_geometry = False
        self._dot_pulse_state = False
        self._dot_base_rgb = (110, 130, 150)
        self._dot_pulsing = False
        self.setWindowTitle(t("CapCap AI Pipeline"))
        self.setFixedWidth(410)
        self.setMinimumHeight(150)
        self.setMaximumHeight(260)
        # Do not force the progress dialog above QMessageBox/other dialogs.
        self.setWindowFlags(self.windowFlags() | Qt.FramelessWindowHint)
        self.setWindowModality(Qt.NonModal)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.workflow_start_time = None
        self.total_timer = QTimer(self)
        self.total_timer.setInterval(1000)
        self.total_timer.timeout.connect(self._update_total_time)

        self._dot_pulse_timer = QTimer(self)
        self._dot_pulse_timer.setInterval(550)
        self._dot_pulse_timer.timeout.connect(self._toggle_status_dot_pulse)

        outer_layout = QVBoxLayout(self)
        outer_layout.setContentsMargins(10, 10, 10, 10)
        outer_layout.setSpacing(0)

        self.main_frame = QFrame(self)
        self.main_frame.setObjectName("mainFrame")
        self.main_frame.setStyleSheet("""
            #mainFrame {
                background-color: #0f1724;
                border: 1px solid #28364c;
                border-radius: 14px;
            }
        """)
        outer_layout.addWidget(self.main_frame)

        shadow = QGraphicsDropShadowEffect(self)
        shadow.setBlurRadius(24)
        shadow.setXOffset(0)
        shadow.setYOffset(6)
        shadow.setColor(QColor(0, 0, 0, 170))
        self.main_frame.setGraphicsEffect(shadow)

        layout = QVBoxLayout(self.main_frame)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(6)

        header_layout = QHBoxLayout()
        header_layout.setContentsMargins(0, 0, 0, 0)
        header_layout.setSpacing(8)

        self.status_dot = QWidget(self.main_frame)
        self.status_dot.setFixedSize(10, 10)
        self._apply_dot_style((110, 130, 150), 255)
        header_layout.addWidget(self.status_dot, 0, Qt.AlignTop)

        self.current_step_label = QLabel(t("AI Production Pipeline"), self.main_frame)
        self.current_step_label.setStyleSheet("font-size: 13px; font-weight: 700; color: #f1f5f9;")
        self.current_step_label.setWordWrap(True)
        self.current_step_label.setMinimumWidth(0)
        self.current_step_label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Minimum)
        header_layout.addWidget(self.current_step_label, 1)
        # Backward-compatible alias for callers that still reference title_label.
        self.title_label = self.current_step_label

        self.close_btn = QPushButton("✕", self.main_frame)
        self.close_btn.setFixedSize(24, 24)
        self.close_btn.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self.close_btn.setCursor(Qt.PointingHandCursor)
        self.close_btn.setStyleSheet("""
            QPushButton {
                background: none;
                color: #7f91a8;
                font-size: 15px;
                border: none;
            }
            QPushButton:hover {
                color: white;
            }
        """)
        self.close_btn.clicked.connect(self.hide)
        header_layout.addWidget(self.close_btn, 0, Qt.AlignTop)
        layout.addLayout(header_layout)

        meta_layout = QHBoxLayout()
        meta_layout.setContentsMargins(18, 0, 0, 0)
        meta_layout.setSpacing(6)
        self.total_time_label = QLabel(t("Total time: 00:00"), self.main_frame)
        self.total_time_label.setStyleSheet("color: #9fb7d5; font-size: 11px; font-weight: 500;")
        self.total_time_label.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        meta_layout.addWidget(self.total_time_label)
        layout.addLayout(meta_layout)

        self.overall_progress = QProgressBar(self.main_frame)
        self.overall_progress.setFixedHeight(8)
        self.overall_progress.setRange(0, 100)
        self.overall_progress.setValue(0)
        self.overall_progress.setTextVisible(False)
        self.overall_progress.setStyleSheet("""
            QProgressBar {
                background: #1b2638;
                border: none;
                border-radius: 4px;
            }
            QProgressBar::chunk {
                background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #00E5FF, stop:1 #00FF88);
                border-radius: 4px;
            }
        """)
        layout.addWidget(self.overall_progress)

        self.steps = {}
        self.step_order = []
        # Kept for backward compatibility; step widgets stay off-screen so the
        # floating card only displays the active stage.
        self.scroll = None
        self.scroll_content = None
        self.scroll_layout = None

        self.footer = QLabel(t("Initializing workflow engine..."), self.main_frame)
        self.footer.setWordWrap(True)
        self.footer.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Minimum)
        self.footer.setStyleSheet("color: #9fb7d5; font-size: 12px;")
        layout.addWidget(self.footer)

        self.listen_ready_btn = QPushButton(t("Listen ready (0)"), self.main_frame)
        self.listen_ready_btn.setFixedHeight(30)
        self.listen_ready_btn.setStyleSheet("""
            QPushButton {
                background-color: #123b3a;
                color: #7ef7dc;
                border: 1px solid #1f6b66;
                border-radius: 8px;
                font-weight: 700;
                padding: 4px 10px;
                font-size: 12px;
            }
            QPushButton:hover {
                background-color: #18504e;
            }
        """)
        self.listen_ready_btn.clicked.connect(self.listen_ready_requested.emit)
        self.listen_ready_btn.hide()

        self.dismiss_btn = QPushButton(t("Hide"), self.main_frame)
        self.dismiss_btn.setFixedHeight(30)
        self.dismiss_btn.setStyleSheet("""
            QPushButton {
                background-color: #162133;
                color: #dbe5f3;
                border: 1px solid #31445d;
                border-radius: 8px;
                font-weight: 700;
                padding: 4px 12px;
                font-size: 12px;
            }
            QPushButton:hover {
                background-color: #1f2b3d;
            }
        """)
        self.dismiss_btn.clicked.connect(self.hide)

        self.stop_btn = QPushButton(t("Stop"), self.main_frame)
        self.stop_btn.setFixedHeight(30)
        self.stop_btn.setStyleSheet("""
            QPushButton {
                background-color: #5a1a1a;
                color: #ff6b6b;
                border: 1px solid #8b2a2a;
                border-radius: 8px;
                font-weight: 700;
                padding: 4px 12px;
                font-size: 12px;
            }
            QPushButton:hover {
                background-color: #7a2828;
                color: #ff8888;
            }
        """)
        self.stop_btn.clicked.connect(self._on_stop)

        btn_row = QHBoxLayout()
        btn_row.setContentsMargins(0, 0, 0, 0)
        btn_row.setSpacing(6)
        btn_row.addWidget(self.listen_ready_btn)
        btn_row.addStretch(1)
        btn_row.addWidget(self.stop_btn)
        btn_row.addWidget(self.dismiss_btn)
        layout.addLayout(btn_row)
        self.adjustSize()

    def _apply_dot_style(self, rgb, alpha: int = 255):
        r, g, b = rgb
        self.status_dot.setStyleSheet(
            f"background-color: rgba({r}, {g}, {b}, {int(alpha)}); border-radius: 5px;"
        )

    def _start_dot_pulse(self, rgb):
        self._dot_base_rgb = rgb
        self._dot_pulsing = True
        self._dot_pulse_state = True
        self._apply_dot_style(rgb, 255)
        if not self._dot_pulse_timer.isActive():
            self._dot_pulse_timer.start()

    def _stop_dot_pulse(self, rgb):
        self._dot_base_rgb = rgb
        self._dot_pulsing = False
        if self._dot_pulse_timer.isActive():
            self._dot_pulse_timer.stop()
        self._apply_dot_style(rgb, 255)

    def _toggle_status_dot_pulse(self):
        if not self._dot_pulsing:
            return
        self._dot_pulse_state = not self._dot_pulse_state
        self._apply_dot_style(self._dot_base_rgb, 255 if self._dot_pulse_state else 120)

    def set_voice_ready_count(self, ready_count: int, total_count: int = 0):
        try:
            ready = int(ready_count)
        except (TypeError, ValueError):
            ready = 0
        if ready > 0:
            try:
                total = int(total_count)
            except (TypeError, ValueError):
                total = 0
            if total > 0:
                text = t("Listen ready ({ready}/{total})", ready=ready, total=total)
            else:
                text = t("Listen ready ({ready})", ready=ready)
            self.listen_ready_btn.setText(text)
            self.listen_ready_btn.show()
        else:
            self.listen_ready_btn.hide()
        self._sync_compact_geometry()

    def closeEvent(self, event):
        self.hide()
        event.ignore()

    def _set_preview_overlays_suppressed(self, suppressed: bool):
        """Keep top-level video overlays below this non-modal pipeline window."""
        parent = self.parentWidget()
        if parent is None:
            return
        video_view = getattr(parent, "video_view", None)
        if video_view is not None:
            overlay_host = getattr(video_view, "_overlay_host", None)
            if overlay_host is not None and hasattr(overlay_host, "set_suppressed"):
                overlay_host.set_suppressed(suppressed)
            subtitle = getattr(video_view, "subtitle_item", None)
            text_overlay = getattr(video_view, "text_overlay", None)
            blur_overlay = getattr(video_view, "blur_overlay", None)
            mask_overlay = getattr(video_view, "mask_overlay", None)
            logo_overlay = getattr(video_view, "logo_overlay", None)
            if subtitle is not None:
                subtitle.set_suppressed(suppressed)
            if text_overlay is not None:
                text_overlay.set_suppressed(suppressed)
            if blur_overlay is not None and hasattr(blur_overlay, "hide"):
                if suppressed:
                    blur_overlay.hide()
            if mask_overlay is not None and hasattr(mask_overlay, "hide"):
                if suppressed:
                    mask_overlay.hide()
            if logo_overlay is not None and hasattr(logo_overlay, "hide"):
                if suppressed:
                    logo_overlay.hide()
            if not suppressed and hasattr(video_view, "_restore_subtitle_overlay"):
                QTimer.singleShot(0, video_view._restore_subtitle_overlay)

        ocr_overlay = getattr(parent, "ocr_region_overlay", None)
        if ocr_overlay is not None:
            if hasattr(ocr_overlay, "set_suppressed"):
                ocr_overlay.set_suppressed(suppressed)
            elif suppressed:
                ocr_overlay.hide()

        ocr_translator = getattr(parent, "ocr_translator_overlay", None)
        if ocr_translator is not None:
            if hasattr(ocr_translator, "set_suppressed"):
                ocr_translator.set_suppressed(suppressed)
            elif suppressed:
                ocr_translator.hide()

    def _sync_compact_geometry(self) -> None:
        if self._syncing_geometry:
            return
        self._syncing_geometry = True
        try:
            inner_layout = self.main_frame.layout()
            if inner_layout is not None:
                inner_layout.activate()
            outer_layout = self.layout()
            if outer_layout is not None:
                outer_layout.activate()

            target_w = self.width() or 410
            target_h = max(self.minimumHeight(), min(self.maximumHeight(), self.sizeHint().height()))
            if self.height() != target_h or self.width() != target_w:
                self.resize(target_w, target_h)

            parent = self.parentWidget()
            screen = (
                (parent.screen() if parent is not None else None)
                or self.screen()
                or QApplication.primaryScreen()
            )
            avail = screen.availableGeometry() if screen is not None else None
            avail_valid = avail is not None and avail.isValid()

            if not self._manually_moved:
                if parent is not None:
                    rect = parent.frameGeometry() if hasattr(parent, "frameGeometry") else parent.geometry()
                    if rect is not None and rect.width() > 0 and rect.height() > 0:
                        anchor = rect.intersected(avail) if (avail_valid and rect.intersects(avail)) else rect
                        x = anchor.left() + max(0, anchor.width() - target_w - 18)
                        y = anchor.top() + max(0, anchor.height() - target_h - 18)
                    elif avail_valid:
                        x = avail.right() - target_w - 18
                        y = avail.bottom() - target_h - 18
                    else:
                        x, y = self.x(), self.y()
                elif avail_valid:
                    x = avail.right() - target_w - 18
                    y = avail.bottom() - target_h - 18
                else:
                    x, y = self.x(), self.y()

                if avail_valid:
                    x = max(avail.left(), min(x, max(avail.left(), avail.right() - target_w + 1)))
                    y = max(avail.top(), min(y, max(avail.top(), avail.bottom() - target_h + 1)))
                if self.x() != int(x) or self.y() != int(y):
                    self.move(int(x), int(y))
            elif avail_valid and self.y() + target_h - 1 > avail.bottom():
                new_y = max(avail.top(), avail.bottom() - target_h + 1)
                if self.y() != int(new_y):
                    self.move(self.x(), int(new_y))
            self.update()
        except Exception:
            pass
        finally:
            self._syncing_geometry = False

    def event(self, event):
        result = super().event(event)
        if event.type() == QEvent.LayoutRequest and not self._syncing_geometry:
            self._sync_compact_geometry()
        return result

    def showEvent(self, event):
        self._set_preview_overlays_suppressed(True)
        super().showEvent(event)
        self._sync_compact_geometry()
        QTimer.singleShot(0, self, self._sync_compact_geometry)

    def add_step(self, step_id, name):
        widget = StepWidget(name, self)
        widget.hide()
        self.steps[step_id] = widget
        self.step_order.append(step_id)
        return widget

    def start_step(self, step_id):
        if step_id in self.steps:
            if self.workflow_start_time is None:
                self.workflow_start_time = time.monotonic()
                self.total_timer.start()
            self.steps[step_id].set_status("running")
            idx = self.step_order.index(step_id)
            total = max(1, len(self.step_order))
            val = int((idx / total) * 100)
            self.overall_progress.setValue(val)
            stage_text = t(
                "Stage {index}/{total}: {name}",
                index=idx + 1,
                total=total,
                name=self.steps[step_id].name_label.text(),
            )
            self.current_step_label.setText(stage_text)
            self.footer.setText(stage_text)
            self.footer.setStyleSheet("color: #9fb7d5; font-size: 12px;")
            self._start_dot_pulse((0, 229, 255))
            self._sync_compact_geometry()

    def finish_step(self, step_id):
        if step_id in self.steps:
            self.steps[step_id].set_status("done")
            idx = self.step_order.index(step_id)
            total = max(1, len(self.step_order))
            val = int(((idx + 1) / total) * 100)
            self.overall_progress.setValue(val)
            self._stop_dot_pulse((0, 255, 136))

    def fail_step(self, step_id):
        if step_id in self.steps:
            self.steps[step_id].set_status("failed")
            name = self.steps[step_id].name_label.text()
            error_text = t("Error encountered during: {name}", name=name)
            self.current_step_label.setText(error_text)
            self.footer.setText(error_text)
            self.footer.setStyleSheet("color: #FF4444; font-weight: bold; font-size: 12px;")
            self._stop_dot_pulse((255, 68, 68))
            self._stop_total_timer()
            self._sync_compact_geometry()

    def skip_step(self, step_id):
        if step_id in self.steps:
            self.steps[step_id].set_status("skipped")

    def set_completed(self, message: str = ""):
        self.stop_btn.hide()
        self.listen_ready_btn.hide()
        for step_id in self.step_order:
            widget = self.steps.get(step_id)
            if widget is None:
                continue
            if widget.status == "running":
                widget.set_status("done")
            elif widget.status == "pending":
                widget.set_status("skipped")
        self.overall_progress.setValue(100)
        self._stop_dot_pulse((0, 255, 136))
        completion_text = t(message or "✨ Pipeline execution complete! Video is ready.")
        self.current_step_label.setText(t("✨ Pipeline execution complete! Video is ready."))
        self.footer.setText(completion_text)
        self.footer.setStyleSheet("color: #00FF88; font-weight: bold; font-size: 12px;")
        self._stop_total_timer()
        self._sync_compact_geometry()
        self.raise_()
        self.activateWindow()

    def _update_total_time(self):
        if self.workflow_start_time is None:
            return
        elapsed = int(time.monotonic() - self.workflow_start_time)
        mins = elapsed // 60
        secs = elapsed % 60
        self.total_time_label.setText(t("Total time: {minutes:02d}:{seconds:02d}", minutes=mins, seconds=secs))

    def _stop_total_timer(self):
        if self.total_timer.isActive():
            self.total_timer.stop()
        if self.workflow_start_time is not None:
            elapsed = int(time.monotonic() - self.workflow_start_time)
            mins = elapsed // 60
            secs = elapsed % 60
            self.total_time_label.setText(t("Total time: {minutes:02d}:{seconds:02d}", minutes=mins, seconds=secs))
            self.workflow_start_time = None

    def _on_stop(self):
        self._stopped = True
        self.stop_btn.setEnabled(False)
        self.stop_btn.setText(t("Stopping..."))
        self.footer.setText(t("Stopping pipeline..."))
        self.footer.setStyleSheet("color: #FF6B6B; font-weight: bold; font-size: 12px;")
        self._sync_compact_geometry()
        self.stop_requested.emit()

    def cancel_stop_request(self):
        self._stopped = False
        self.stop_btn.setEnabled(True)
        self.stop_btn.setText(t("Stop"))
        self.footer.setText(t("Pipeline is still running."))
        self.footer.setStyleSheet("color: #9fb7d5; font-size: 12px;")
        self._sync_compact_geometry()

    def hideEvent(self, event):
        self._stop_total_timer()
        super().hideEvent(event)
        self._set_preview_overlays_suppressed(False)

    # Drag support for frameless window
    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._drag_pos = event.globalPosition().toPoint()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if event.buttons() == Qt.LeftButton and self._drag_pos is not None:
            self._manually_moved = True
            self.move(self.pos() + event.globalPosition().toPoint() - self._drag_pos)
            self._drag_pos = event.globalPosition().toPoint()
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        self._drag_pos = None
        super().mouseReleaseEvent(event)
