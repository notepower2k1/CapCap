"""Background caption detection for the OCR editor and the selected blur layer."""
import os
from threading import Event

from PySide6.QtCore import QObject, QRectF, QRunnable, QThread, QThreadPool, QTimer, Signal, Slot
from PySide6.QtWidgets import QApplication, QMenu, QMessageBox

from ui.i18n import t


def _rect(values):
    try:
        x, y, w, h = map(float, values)
        if 0 <= x < x+w <= 1.0001 and 0 <= y < y+h <= 1.0001:
            return (x, y, w, h)
    except (ValueError, TypeError):
        pass
    return None


def _identity(gui):
    state = getattr(gui, "current_project_state", None)
    if not state:
        return None
    path = os.path.normcase(os.path.abspath(gui.video_path_edit.text().strip()))
    if path != os.path.normcase(os.path.abspath(state.input_video)):
        return None
    try:
        stat = os.stat(path)
    except OSError:
        return None
    return (state.project_id, path, stat.st_size, stat.st_mtime_ns)


class _Signals(QObject):
    finished = Signal(object, object, str)


class _Scan(QRunnable):
    def __init__(self, identity, target, original):
        super().__init__()
        self.identity = identity
        self.target = target
        self.original = original
        self.cancel = Event()
        self.signals = _Signals()

    def run(self):
        if self.cancel.is_set():
            return
        try:
            from services.subtitle_region import detect_region
            result = detect_region(self.identity[1], self.cancel.is_set)
            error = ""
        except Exception as exc:
            result, error = None, str(exc)
        if not self.cancel.is_set():
            self.signals.finished.emit(self, result, error)


class SubtitleRegionController(QObject):
    def __init__(self, gui):
        super().__init__(gui)
        self.gui = gui
        self.overlay = gui.ocr_region_overlay
        self.job = None
        self.identity = None
        self.cache = {}
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.auto)
        self.overlay.edited.connect(self.manual)
        gui.blur_find_btn.clicked.connect(self.blur)
        gui.ocr_region_btn.customContextMenuRequested.connect(self.menu)
        # Serialise scans even if the previous editor closes during CUDA startup.
        app = QApplication.instance()
        if not hasattr(app, "_subtitle_scan_pool"):
            app._subtitle_scan_pool = QThreadPool(app)
            app._subtitle_scan_pool.setMaxThreadCount(1)
            app._subtitle_scan_pool.setThreadPriority(QThread.LowPriority)
        self.pool = app._subtitle_scan_pool

    def status(self, message=""):
        self.overlay.scan_status = message
        self.overlay.update()
        self.gui.ocr_region_btn.setToolTip(
            (message + "\n" if message else "") + t("Show or hide OCR region. Right-click to detect again."))

    def cancel(self):
        self.timer.stop()
        if self.job:
            self.job.cancel.set()
            self.job = None
        self.gui.blur_find_btn.setEnabled(True)
        self.gui.blur_find_btn.setText(t("Find subtitle region"))
        self.status()

    def restore(self):
        self.cancel()
        self.identity = _identity(self.gui)
        self.cache = {}
        if not self.identity:
            return
        settings = self.gui.current_project_state.settings
        saved = settings.get("subtitle_region_v1") or {}
        if isinstance(saved, dict) and saved.get("source") == list(self.identity[2:]):
            for key in ("manual", "detected"):
                if crop := _rect(saved.get(key)):
                    self.cache[key] = list(crop)
        profile = settings.get("processing_profile") or {}
        old = profile.get("environment", {}).get("OCR_SUBTITLE_RECT", "")
        if old and not saved:
            legacy = _rect(old.split(","))
            if legacy and legacy != (0., .75, 1., .25):
                self.cache["manual"] = legacy
        crop = _rect(self.cache.get("manual")) or _rect(self.cache.get("detected"))
        if crop:
            self.set_crop(crop)
            if profile:
                profile.setdefault("environment", {})["OCR_SUBTITLE_RECT"] = os.environ["OCR_SUBTITLE_RECT"]
        else:
            self.overlay._norm = QRectF(0, .75, 1, .25)
            os.environ.pop("OCR_SUBTITLE_RECT", None)
            if saved:
                profile.get("environment", {}).pop("OCR_SUBTITLE_RECT", None)
            os.environ["OCR_CROP_RATIO"] = "0.2500"
            self.overlay.update()
        self.engine_changed()

    def engine_changed(self, *, switched=False):
        self.cancel()
        if self.gui.get_transcription_engine() != "ocr":
            return
        if switched:
            self.gui.toggle_ocr_overlay_visibility(True)
        crop = _rect(self.cache.get("manual")) or _rect(self.cache.get("detected"))
        if crop:
            self.set_crop(crop)
        elif switched or not self.gui.current_segments:
            self.timer.start(350)

    def ready(self):
        if self.job and self.job.target is not None:
            self.cancel()
        if self.job or self.timer.isActive():
            if QMessageBox.question(self.gui, t("Finding subtitles…"),
                    t("Stop detection and continue with the current region?"),
                    QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
                return False
            self.cancel()
        return True

    def auto(self):
        if (not self.identity or self.identity != _identity(self.gui)
                or self.gui.get_transcription_engine() != "ocr"
                or self.cache.get("manual")
                or self.cache.get("detected") or self.busy()):
            return
        self.start()

    def busy(self):
        return bool(getattr(self.gui, "_pipeline_active", False)
                    or getattr(self.gui, "_alternate_ocr_range_pending", None)
                    or getattr(self.gui, "_is_cleaning_or_resetting", False)
                    or getattr(self.gui, "_closing", False))

    def set_crop(self, crop):
        self.overlay._norm = QRectF(*crop)
        self.overlay._save_rect()
        self.overlay.update()

    def save(self):
        state = self.gui.current_project_state
        self.cache["source"] = list(self.identity[2:])
        state.set_setting("subtitle_region_v1", dict(self.cache))
        profile = state.settings.get("processing_profile")
        if profile and os.environ.get("OCR_SUBTITLE_RECT"):
            profile.setdefault("environment", {})["OCR_SUBTITLE_RECT"] = os.environ["OCR_SUBTITLE_RECT"]
        try:
            self.gui.project_service.save_project(state)
        except OSError as exc:
            self.gui.log(f"[OCR] Could not save subtitle region: {exc}")

    def manual(self):
        if self.identity and self.identity == _identity(self.gui) and not self.busy():
            self.cancel()
            self.cache["manual"] = list(self.overlay._norm.getRect())
            self.save()

    def menu(self, point):
        menu = QMenu(self.gui)
        action = menu.addAction(t("Detect subtitle region again"))
        identity = self.identity
        if (menu.exec(self.gui.ocr_region_btn.mapToGlobal(point)) == action
                and identity == self.identity):
            self.gui.toggle_ocr_overlay_visibility(True)
            self.start()

    def selected(self):
        timeline = self.gui.timeline
        for track in getattr(timeline._timeline, "tracks", []):
            if track.name == "B1" and not track.locked:
                for layer in track.layers:
                    if layer.id == timeline._selected_layer_id and not layer.locked:
                        return layer
        return None

    @staticmethod
    def geometry(layer):
        return (layer.position_x, layer.position_y, layer.width, layer.height)

    def blur(self):
        layer = self.selected()
        if layer is None:
            QMessageBox.information(self.gui, t("Blur"), t("Select an unlocked blur layer first."))
            return
        self.start(layer)

    def start(self, layer=None):
        if self.busy() or not self.identity or self.identity != _identity(self.gui):
            return
        self.cancel()
        original = self.geometry(layer) if layer else self.overlay._norm.getRect()
        job = self.job = _Scan(self.identity, layer, original)
        if layer:
            crop = _rect(self.cache.get("manual")) or _rect(self.cache.get("detected"))
            if crop:
                self.done(job, crop, "")
                return
        self.gui.blur_find_btn.setEnabled(False)
        if layer:
            self.gui.blur_find_btn.setText(t("Finding subtitles…"))
        else:
            self.status(t("Finding subtitles…"))
        job.signals.finished.connect(self.done)
        self.pool.start(job)

    @Slot(object, object, str)
    def done(self, job, crop, error):
        if self.job is not job:
            return
        self.cancel()
        if job.identity != _identity(self.gui) or self.busy():
            return
        layer = job.target
        if layer:
            if layer is not self.selected() or self.geometry(layer) != job.original:
                return
        elif (
            (self.gui.get_transcription_engine() != "ocr" and not bool(getattr(self.gui, "_ocr_overlay_visible", False)))
            or self.overlay._drag_mode
            or self.overlay._norm.getRect() != job.original
        ):
            return
        if not crop:
            message = t("OCR unavailable. Select manually.") if error else t("No clear subtitles. Select manually.")
            self.gui.log("[OCR] " + (error or message))
            if layer:
                QMessageBox.information(self.gui, t("Blur"), message)
            else:
                self.status(message)
            return
        if layer:
            layer.position_x, layer.position_y, layer.width, layer.height = crop
            self.gui._timed_layer_preview_signature = None
            self.gui.refresh_timed_layer_preview()
            self.gui.schedule_timeline_project_persist(blur_state=True)
            if self.gui.get_transcription_engine() == "ocr" and not self.cache.get("manual"):
                self.set_crop(crop)
        else:
            self.cache.pop("manual", None)
            self.set_crop(crop)
            self.status(t("Subtitle region detected"))
        if not self.cache.get("manual"):
            self.cache["detected"] = list(crop)
        self.save()
        self.gui.log(f"[OCR] Subtitle region: {crop}")
