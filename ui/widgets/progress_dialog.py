from PySide6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QLabel, 
    QProgressBar, QFrame, QScrollArea, QWidget, 
    QGraphicsDropShadowEffect, QPushButton, QProgressDialog
)
import time
from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QColor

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
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 16)
        layout.setSpacing(12)

        self._label = QLabel(label_text, self)
        self._label.setWordWrap(True)
        layout.addWidget(self._label)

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
        self.background_button.clicked.connect(self.canceled.emit)
        btn_row.addWidget(self.background_button)

        layout.addLayout(btn_row)

    def set_background_only(self, enabled: bool):
        self._background_only = bool(enabled)

    def setLabelText(self, text: str):
        self._label.setText(text)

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
            self.hide()
            event.ignore()
            return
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

    def __init__(self, parent=None):
        super().__init__(parent)
        self._stopped = False
        self._drag_pos = None
        self.setWindowTitle(t("CapCap AI Pipeline"))
        self.setFixedSize(580, 700)
        # Do not force the progress dialog above QMessageBox/other dialogs.
        self.setWindowFlags(self.windowFlags() | Qt.FramelessWindowHint)
        self.setWindowModality(Qt.NonModal)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.workflow_start_time = None
        self.total_timer = QTimer(self)
        self.total_timer.setInterval(1000)
        self.total_timer.timeout.connect(self._update_total_time)
        
        self.main_frame = QFrame(self)
        self.main_frame.setObjectName("mainFrame")
        self.main_frame.setFixedSize(560, 680)
        self.main_frame.move(10, 10)
        self.main_frame.setStyleSheet("""
            #mainFrame {
                background-color: #0f1724;
                border: 1px solid #28364c;
                border-radius: 20px;
            }
        """)
        
        shadow = QGraphicsDropShadowEffect(self)
        shadow.setBlurRadius(30)
        shadow.setXOffset(0)
        shadow.setYOffset(10)
        shadow.setColor(QColor(0, 0, 0, 180))
        self.main_frame.setGraphicsEffect(shadow)

        layout = QVBoxLayout(self.main_frame)
        layout.setContentsMargins(30, 30, 30, 30)
        
        header_layout = QHBoxLayout()
        self.title_label = QLabel("AI Production Pipeline")
        self.title_label.setStyleSheet("font-size: 20px; font-weight: 800; color: white;")
        header_layout.addWidget(self.title_label)
        
        self.close_btn = QPushButton("✕", self)
        self.close_btn.setFixedSize(30, 30)
        self.close_btn.setStyleSheet("""
            QPushButton {
                background: none;
                color: #666;
                font-size: 18px;
                border: none;
            }
            QPushButton:hover {
                color: white;
            }
        """)
        self.close_btn.clicked.connect(self.hide)
        header_layout.addStretch()
        header_layout.addWidget(self.close_btn)
        layout.addLayout(header_layout)
        
        self.overall_progress = QProgressBar()
        self.overall_progress.setFixedHeight(8)
        self.overall_progress.setRange(0, 100)
        self.overall_progress.setValue(0)
        self.overall_progress.setTextVisible(False)
        self.overall_progress.setStyleSheet("""
            QProgressBar {
                background: #222;
                border: none;
                border-radius: 4px;
            }
            QProgressBar::chunk {
                background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #00E5FF, stop:1 #00FF88);
                border-radius: 4px;
            }
        """)
        layout.addSpacing(10)
        layout.addWidget(self.overall_progress)
        
        layout.addSpacing(20)
        
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll_content = QWidget()
        self.scroll_layout = QVBoxLayout(self.scroll_content)
        self.scroll_layout.setContentsMargins(0, 10, 5, 0)
        self.scroll_layout.setSpacing(2)
        self.scroll_layout.addStretch()
        
        self.scroll.setWidget(self.scroll_content)
        self.scroll.setStyleSheet("background: transparent;")
        layout.addWidget(self.scroll)
        
        self.steps = {}
        self.step_order = []
        
        self.footer = QLabel(t("Initializing workflow engine..."))
        self.footer.setStyleSheet("color: #888; font-size: 13px; margin-top: 15px;")
        layout.addWidget(self.footer)

        self.total_time_label = QLabel(t("Total time: 00:00"))
        self.total_time_label.setStyleSheet("color: #d7e3f4; font-size: 12px; margin-top: 6px;")
        layout.addWidget(self.total_time_label)

        self.dismiss_btn = QPushButton(t("Close"))
        self.dismiss_btn.setFixedHeight(34)
        self.dismiss_btn.setStyleSheet("""
            QPushButton {
                background-color: #162133;
                color: #dbe5f3;
                border: 1px solid #31445d;
                border-radius: 10px;
                font-weight: 700;
                padding: 6px 16px;
            }
            QPushButton:hover {
                background-color: #1f2b3d;
            }
        """)
        self.dismiss_btn.clicked.connect(self.hide)

        self.stop_btn = QPushButton(t("Stop"))
        self.stop_btn.setFixedHeight(34)
        self.stop_btn.setStyleSheet("""
            QPushButton {
                background-color: #5a1a1a;
                color: #ff6b6b;
                border: 1px solid #8b2a2a;
                border-radius: 10px;
                font-weight: 700;
                padding: 6px 16px;
            }
            QPushButton:hover {
                background-color: #7a2828;
                color: #ff8888;
            }
        """)
        self.stop_btn.clicked.connect(self._on_stop)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)
        self.stop_btn.setMinimumWidth(200)
        self.dismiss_btn.setMinimumWidth(200)
        btn_row.addWidget(self.stop_btn)
        btn_row.addWidget(self.dismiss_btn)
        layout.addLayout(btn_row)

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

    def showEvent(self, event):
        self._set_preview_overlays_suppressed(True)
        super().showEvent(event)

    def add_step(self, step_id, name):
        widget = StepWidget(name)
        self.steps[step_id] = widget
        self.step_order.append(step_id)
        self.scroll_layout.insertWidget(len(self.step_order) - 1, widget)
        return widget

    def start_step(self, step_id):
        if step_id in self.steps:
            if self.workflow_start_time is None:
                self.workflow_start_time = time.monotonic()
                self.total_timer.start()
            self.steps[step_id].set_status("running")
            idx = self.step_order.index(step_id)
            val = int((idx / len(self.step_order)) * 100)
            self.overall_progress.setValue(val)
            self.footer.setText(t(
                "Stage {index}/{total}: {name}",
                index=idx + 1, total=len(self.step_order), name=self.steps[step_id].name_label.text(),
            ))

    def finish_step(self, step_id):
        if step_id in self.steps:
            self.steps[step_id].set_status("done")
            idx = self.step_order.index(step_id)
            val = int(((idx + 1) / len(self.step_order)) * 100)
            self.overall_progress.setValue(val)

    def fail_step(self, step_id):
        if step_id in self.steps:
            self.steps[step_id].set_status("failed")
            self.footer.setText(t(
                "Error encountered during: {name}",
                name=self.steps[step_id].name_label.text(),
            ))
            self.footer.setStyleSheet("color: #FF4444; font-weight: bold; margin-top: 15px;")
            self._stop_total_timer()

    def skip_step(self, step_id):
        if step_id in self.steps:
            self.steps[step_id].set_status("skipped")

    def set_completed(self, message: str = ""):
        self.stop_btn.hide()
        for step_id in self.step_order:
            widget = self.steps.get(step_id)
            if widget is None:
                continue
            if widget.status == "running":
                widget.set_status("done")
            elif widget.status == "pending":
                widget.set_status("skipped")
        self.overall_progress.setValue(100)
        self.footer.setText(t(message or "✨ Pipeline execution complete! Video is ready."))
        self.footer.setStyleSheet("color: #00FF88; font-weight: bold; font-size: 14px; margin-top: 15px;")
        self._stop_total_timer()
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
        self.footer.setStyleSheet("color: #FF6B6B; font-weight: bold; font-size: 14px; margin-top: 15px;")
        self.stop_requested.emit()

    def cancel_stop_request(self):
        self._stopped = False
        self.stop_btn.setEnabled(True)
        self.stop_btn.setText(t("Stop"))
        self.footer.setText(t("Pipeline is still running."))
        self.footer.setStyleSheet("color: #888; font-size: 13px; margin-top: 15px;")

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
            self.move(self.pos() + event.globalPosition().toPoint() - self._drag_pos)
            self._drag_pos = event.globalPosition().toPoint()
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        self._drag_pos = None
        super().mouseReleaseEvent(event)
