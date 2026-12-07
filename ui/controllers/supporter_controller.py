"""Background key operations shared by launcher and Supporter dialog."""
import threading
from PySide6.QtCore import QObject, Signal, Slot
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
