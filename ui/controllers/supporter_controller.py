"""Background key operations shared by launcher and Supporter dialog."""
import threading
from PySide6.QtCore import QObject, Signal, Slot, QTimer
from PySide6.QtWidgets import QApplication
from services.supporter_client import supporter_client, SupporterError


class SupporterController(QObject):
    changed = Signal(dict)
    _completed = Signal(object)

    def __init__(self, parent=None, client=None):
        super().__init__(parent)
        self.client = client or supporter_client()
        self.status = self.client.cached_status()
        self.busy = False
        self._completed.connect(self._finish)

    def run(self, action, *args):
        if self.busy:
            return
        self.busy = True
        self.status = self.status | {"busy": True, "error_code": None}
        self.changed.emit(dict(self.status))
        def work():
            try:
                result = (getattr(self.client, action)(*args), None)
            except SupporterError as exc:
                result = (None, exc.code)
            except Exception:
                result = (None, "SERVICE_UNAVAILABLE")
            try:
                self._completed.emit(result)
            except RuntimeError:
                pass  # The window can close while a bounded network request finishes.

        threading.Thread(target=work, name="CapCap-Supporter", daemon=True).start()

    def mark_read(self, identifiers):
        if not self.busy:
            self.run('mark_notifications_read',dict(self.status),identifiers)

    @Slot(object)
    def _finish(self, result):
        data, error = result
        self.busy = False
        if data is not None:
            self.status = dict(data)
        else:
            self.status = self.client.cached_status()
            self.status.update(error_code=error, verified=False)
            if error in ("INVALID_DEVICE_SESSION", "DEVICE_MISMATCH"):
                self.status.update(active=False, status="invalid", entitlements=[])
        self.status["busy"] = False
        self.changed.emit(dict(self.status))


def application_supporter_controller():
    """Keep one verification/result alive when switching launcher and editor."""
    app = QApplication.instance()
    if app is None:
        raise RuntimeError("A QApplication is required")
    controller = getattr(app, "_capcap_supporter_controller", None)
    if controller is None:
        controller = SupporterController(app)
        app._capcap_supporter_controller = controller
        if controller.status.get("configured"):
            QTimer.singleShot(0, lambda: controller.run("refresh"))
    return controller
