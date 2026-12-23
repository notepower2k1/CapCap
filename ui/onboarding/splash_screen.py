from __future__ import annotations

import math
import os
import shutil
import subprocess
import time
from typing import Callable

from PySide6.QtCore import (
    QEasingCurve,
    QEventLoop,
    QPropertyAnimation,
    QRectF,
    Qt,
    QThread,
    QTimer,
    Signal,
)
from PySide6.QtGui import (
    QColor,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QRadialGradient,
)
from PySide6.QtWidgets import (
    QApplication,
    QLabel,
    QProgressBar,
    QVBoxLayout,
    QWidget,
)

try:
    from i18n import t
except ImportError:
    from ui.i18n import t

try:
    import runtime_paths
except ImportError:
    from app import runtime_paths


def _is_offscreen() -> bool:
    if os.environ.get("QT_QPA_PLATFORM", "").strip().lower() == "offscreen":
        return True
    app = QApplication.instance()
    return app is not None and app.platformName().strip().lower() == "offscreen"


def _find_media_executable(tool: str) -> str:
    candidates = [
        runtime_paths.bin_path("ffmpeg", f"{tool}.exe"),
        runtime_paths.bin_path(f"{tool}.exe"),
    ]
    resource_fn = getattr(runtime_paths, "resource_path", None)
    if callable(resource_fn):
        candidates.insert(0, resource_fn("bin", f"{tool}.exe"))
    for candidate in candidates:
        if candidate and os.path.isfile(candidate):
            return candidate
    return shutil.which(tool) or ""


_PRELOADED_GPU_PROBE: tuple | None = None


def set_preloaded_gpu_probe(result: tuple | None) -> None:
    global _PRELOADED_GPU_PROBE
    _PRELOADED_GPU_PROBE = result


def consume_preloaded_gpu_probe() -> tuple | None:
    global _PRELOADED_GPU_PROBE
    result = _PRELOADED_GPU_PROBE
    _PRELOADED_GPU_PROBE = None
    return result


def default_startup_io_preload(progress_cb: Callable[[int, str], None]) -> None:
    """Warm up resource registry, GPU probe, and media binaries off the GUI thread."""
    progress_cb(20, "Checking hardware & resources...")
    service = None
    try:
        try:
            from services import ResourceDownloadService
        except ImportError:
            from app.services import ResourceDownloadService

        service = ResourceDownloadService(runtime_paths.workspace_root())
        service.list_resources()
    except Exception:
        service = None

    set_preloaded_gpu_probe(None)
    try:
        result = subprocess.run(
            ["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"],
            capture_output=True,
            text=True,
            timeout=4,
            **runtime_paths.subprocess_hidden_kwargs(),
        )
        if result.returncode == 0 and result.stdout.strip():
            parts = result.stdout.strip().split("\n")[0].strip().split(",")
            gpu_name = parts[0].strip()
            if len(parts) >= 2:
                try:
                    vram_mb = int(parts[1].strip())
                    vram_gb = round(vram_mb / 1024)
                    gpu_name = f"{gpu_name} ({vram_gb}GB)"
                except ValueError:
                    pass
            cuda_ready = False
            diagnostic = {"reason": "", "torch": "not_needed", "detail": ""}
            if service is not None:
                try:
                    cuda_ready = bool(service.is_requirement_met("cuda:whisper"))
                    diagnostic["reason"] = "" if cuda_ready else "pack_missing"
                except Exception as exc:
                    diagnostic["reason"] = "pack_check_failed"
                    diagnostic["detail"] = f"CUDA pack check {type(exc).__name__}: {exc}"
            else:
                diagnostic["reason"] = "pack_check_failed"
            set_preloaded_gpu_probe((True, gpu_name, cuda_ready, diagnostic))
    except Exception:
        set_preloaded_gpu_probe(None)

    progress_cb(50, "Warming up media engine (FFmpeg)...")
    try:
        for tool in ("ffmpeg", "ffprobe"):
            exe = _find_media_executable(tool)
            if exe:
                subprocess.run(
                    [exe, "-version"],
                    capture_output=True,
                    text=True,
                    timeout=3,
                    **runtime_paths.subprocess_hidden_kwargs(),
                )
    except Exception:
        pass

    progress_cb(72, "Loading Launcher...")


class _StartupPreloadWorker(QThread):
    progress_updated = Signal(int, str)
    preload_done = Signal()

    def __init__(self, preload_fn: Callable[[Callable[[int, str], None]], None] | None = None, parent=None):
        super().__init__(parent)
        self._preload_fn = preload_fn or default_startup_io_preload

    def run(self) -> None:
        try:
            self._preload_fn(lambda pct, msg: self.progress_updated.emit(int(pct), str(msg)))
        except Exception:
            pass
        finally:
            self.preload_done.emit()


class _AnimatedLogoWidget(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(128, 128)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self._pixmap = self._load_logo_pixmap()

        offscreen = _is_offscreen()
        self._elapsed_ms = 350 if offscreen else 0
        self._angle = 0.0

        self._timer = QTimer(self)
        self._timer.setInterval(25)
        self._timer.timeout.connect(self._on_tick)
        if not offscreen:
            self._timer.start()

    @staticmethod
    def _load_logo_pixmap() -> QPixmap:
        for name in ("capcap_white.png", "capcap.png"):
            path = runtime_paths.asset_path(name)
            if path and os.path.isfile(path):
                pm = QPixmap(path)
                if not pm.isNull():
                    return pm.scaled(76, 76, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        return QPixmap()

    def stop(self) -> None:
        if self._timer.isActive():
            self._timer.stop()

    def _on_tick(self) -> None:
        self._elapsed_ms += 25
        self._angle = (self._angle + 4.5) % 360.0
        self.update()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.SmoothPixmapTransform, True)

        fade_t = min(1.0, max(0.0, self._elapsed_ms / 350.0))
        scale = 0.88 + 0.12 * fade_t
        painter.setOpacity(fade_t)

        cx = self.width() / 2.0
        cy = self.height() / 2.0

        pulse = 0.5 + 0.5 * math.sin(self._elapsed_ms * 0.005)
        glow_alpha = int(45 + 50 * pulse)
        glow = QRadialGradient(cx, cy, 56.0)
        glow.setColorAt(0.0, QColor(78, 205, 196, glow_alpha))
        glow.setColorAt(0.65, QColor(78, 205, 196, glow_alpha // 3))
        glow.setColorAt(1.0, QColor(78, 205, 196, 0))
        painter.setPen(Qt.NoPen)
        painter.setBrush(glow)
        painter.drawEllipse(QRectF(cx - 56.0, cy - 56.0, 112.0, 112.0))

        painter.save()
        painter.translate(cx, cy)
        painter.scale(scale, scale)

        ring_r = 48.0
        ring_rect = QRectF(-ring_r, -ring_r, ring_r * 2.0, ring_r * 2.0)
        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(QColor(78, 205, 196, 45), 1.5))
        painter.drawEllipse(ring_rect)

        painter.setPen(QPen(QColor("#4ecdc4"), 2.5, Qt.SolidLine, Qt.RoundCap))
        painter.drawArc(ring_rect, int(-self._angle * 16), -110 * 16)

        if not self._pixmap.isNull():
            pw = self._pixmap.width()
            ph = self._pixmap.height()
            painter.drawPixmap(int(-pw / 2), int(-ph / 2), self._pixmap)
        else:
            painter.setPen(QPen(QColor("#4ecdc4"), 2.0))
            painter.setBrush(QColor(15, 27, 46, 220))
            painter.drawEllipse(QRectF(-28.0, -28.0, 56.0, 56.0))

        painter.restore()


class StartupSplashWindow(QWidget):
    """Frameless dark-glass splash window shown during startup preload."""

    finished = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowFlags(Qt.SplashScreen | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setFixedSize(460, 320)

        screen = QApplication.primaryScreen()
        if screen is not None:
            geom = screen.availableGeometry()
            self.move(
                geom.x() + (geom.width() - self.width()) // 2,
                geom.y() + (geom.height() - self.height()) // 2,
            )

        self._started = False
        self._finished = False
        self._closing = False
        self._started_at = 0.0
        self._min_duration_ms = 0
        self._worker: _StartupPreloadWorker | None = None
        self._main_thread_steps: list[tuple[int, str, Callable[[], None] | None]] = []
        self._fade_anim: QPropertyAnimation | None = None
        self._step_exception: Exception | None = None

        self._build_ui()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(32, 26, 32, 26)
        layout.setSpacing(8)
        layout.setAlignment(Qt.AlignCenter)

        self.logo_widget = _AnimatedLogoWidget(self)
        layout.addWidget(self.logo_widget, 0, Qt.AlignHCenter)

        self.title_label = QLabel("CapCap", self)
        self.title_label.setAlignment(Qt.AlignCenter)
        self.title_label.setStyleSheet(
            "font-size: 22px; font-weight: 800; color: #ffffff; background: transparent;"
        )
        layout.addWidget(self.title_label)

        self.subtitle_label = QLabel(t("Video Translation & Voiceover Studio"), self)
        self.subtitle_label.setAlignment(Qt.AlignCenter)
        self.subtitle_label.setStyleSheet(
            "font-size: 12px; color: #8ad7ff; font-weight: 600; background: transparent;"
        )
        layout.addWidget(self.subtitle_label)

        try:
            from app.services.usage_telemetry import APP_VERSION
        except ImportError:
            from services.usage_telemetry import APP_VERSION
        self.version_label = QLabel(f"Version {APP_VERSION}", self)
        self.version_label.setAlignment(Qt.AlignCenter)
        self.version_label.setStyleSheet(
            "font-size: 10px; color: #5b7696; font-weight: 600; background: transparent;"
        )
        layout.addWidget(self.version_label)

        layout.addSpacing(10)

        self.progress_bar = QProgressBar(self)
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.progress_bar.setTextVisible(False)
        self.progress_bar.setFixedHeight(6)
        self.progress_bar.setStyleSheet(
            """
            QProgressBar {
                background-color: #09111e;
                border: none;
                border-radius: 3px;
            }
            QProgressBar::chunk {
                background: qlineargradient(
                    x1: 0, y1: 0, x2: 1, y2: 0,
                    stop: 0 #4ecdc4,
                    stop: 1 #6ee7d6
                );
                border-radius: 3px;
            }
            """
        )
        layout.addWidget(self.progress_bar)

        self.status_label = QLabel(t("Starting CapCap..."), self)
        self.status_label.setAlignment(Qt.AlignCenter)
        self.status_label.setStyleSheet(
            "font-size: 11px; color: #9fb8d4; font-weight: 600; background: transparent;"
        )
        layout.addWidget(self.status_label)

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        rect = QRectF(1.0, 1.0, self.width() - 2.0, self.height() - 2.0)
        path = QPainterPath()
        path.addRoundedRect(rect, 16.0, 16.0)

        grad = QLinearGradient(0.0, 0.0, 0.0, float(self.height()))
        grad.setColorAt(0.0, QColor("#0a101e"))
        grad.setColorAt(1.0, QColor("#0f1b2e"))
        painter.fillPath(path, grad)
        painter.setPen(QPen(QColor("#264666"), 1.5))
        painter.drawPath(path)

    def set_progress(self, percent: int, message_key: str) -> None:
        clamped = max(0, min(100, int(percent)))
        self.progress_bar.setValue(clamped)
        self.status_label.setText(t(message_key) if message_key else "")

    def start_preload(
        self,
        *,
        preload_fn=None,
        main_thread_steps=None,
        min_duration_ms: int = 600,
    ) -> None:
        if self._started or self._finished or self._closing:
            return
        self._started = True
        self._started_at = time.monotonic()
        self._min_duration_ms = 0 if _is_offscreen() else max(0, int(min_duration_ms))
        self._main_thread_steps = list(main_thread_steps) if main_thread_steps else []

        self._worker = _StartupPreloadWorker(preload_fn or default_startup_io_preload, self)
        self._worker.progress_updated.connect(self.set_progress)
        self._worker.preload_done.connect(self._on_worker_done)
        self._worker.start()

    def _on_worker_done(self) -> None:
        if self._closing or self._finished:
            return
        delay = 0 if _is_offscreen() else 25
        QTimer.singleShot(delay, self._run_next_main_step)

    def _run_next_main_step(self) -> None:
        if self._closing or self._finished:
            return
        if self._main_thread_steps:
            percent, message_key, step_fn = self._main_thread_steps.pop(0)
            self.set_progress(percent, message_key)
            if callable(step_fn):
                try:
                    step_fn()
                except Exception as exc:
                    self._step_exception = exc
                    self._finalize()
                    return
            delay = 0 if _is_offscreen() else 25
            QTimer.singleShot(delay, self._run_next_main_step)
            return

        self.set_progress(100, "Ready!")
        elapsed_ms = (time.monotonic() - self._started_at) * 1000.0
        remaining_ms = max(0, int(round(self._min_duration_ms - elapsed_ms)))
        if remaining_ms > 0:
            QTimer.singleShot(remaining_ms, self._begin_fade_out)
        else:
            self._begin_fade_out()

    def _begin_fade_out(self) -> None:
        if self._closing or self._finished:
            return
        if _is_offscreen():
            self._finalize()
            return
        self._fade_anim = QPropertyAnimation(self, b"windowOpacity", self)
        self._fade_anim.setDuration(160)
        self._fade_anim.setStartValue(float(self.windowOpacity()))
        self._fade_anim.setEndValue(0.0)
        self._fade_anim.setEasingCurve(QEasingCurve.OutCubic)
        self._fade_anim.finished.connect(self._finalize)
        self._fade_anim.start()

    def _finalize(self) -> None:
        if self._finished:
            return
        self._finished = True
        self.logo_widget.stop()
        if self._worker is not None:
            self._worker.wait(500)
        self.close()
        self.finished.emit()

    def closeEvent(self, event) -> None:
        self._closing = True
        self.logo_widget.stop()
        if self._fade_anim is not None and self._fade_anim.state() == QPropertyAnimation.Running:
            self._fade_anim.stop()
        if self._worker is not None and self._worker.isRunning():
            self._worker.wait(500)
        super().closeEvent(event)
        if not self._finished:
            self._finished = True
            self.finished.emit()


def run_startup_splash(
    app,
    *,
    preload_fn=None,
    main_thread_steps=None,
    min_duration_ms: int = 600,
) -> None:
    splash = StartupSplashWindow()
    loop = QEventLoop(splash)
    splash.finished.connect(loop.quit)
    splash.show()
    QTimer.singleShot(
        0,
        lambda: splash.start_preload(
            preload_fn=preload_fn,
            main_thread_steps=main_thread_steps,
            min_duration_ms=min_duration_ms,
        ),
    )
    if not splash._finished:
        loop.exec()
    step_exc = splash._step_exception
    splash.deleteLater()
    if app is not None:
        app.processEvents()
    if step_exc is not None:
        raise step_exc
