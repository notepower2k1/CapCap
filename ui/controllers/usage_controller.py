"""Background GUI activity sampling; creates no user interface."""
import time
from PySide6.QtCore import QObject, QEvent, QTimer
from PySide6.QtWidgets import QApplication
from services.usage_telemetry import client


class UsageController(QObject):
    def __init__(self, app):
        super().__init__(app)
        self.last_input = time.monotonic()
        self.last_tick = self.last_input
        app.installEventFilter(self)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.tick)
        self.timer.start(30000)
        app.aboutToQuit.connect(client.flush_on_exit)
        client.start_session()

    def eventFilter(self, watched, event):
        if event.type() in (QEvent.KeyPress, QEvent.MouseButtonPress, QEvent.Wheel):
            self.last_input = time.monotonic()
        return False

    def tick(self):
        now = time.monotonic()
        elapsed = min(30, max(0, int(now - self.last_tick)))
        self.last_tick = now
        try:
            from services.processing_queue import editor_busy
            processing = editor_busy()
        except Exception:
            processing = False
        active = QApplication.activeWindow() is not None and now - self.last_input < 60
        if active or processing:
            client.record("heartbeat", active_seconds=elapsed if active else 0, processing_seconds=elapsed if processing else 0)


def install_usage_reporting(app):
    if not hasattr(app, "_usage_controller"):
        app._usage_controller = UsageController(app)
