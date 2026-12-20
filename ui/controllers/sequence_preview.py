"""Background media jobs and an isolated player in the existing preview card."""
from pathlib import Path
from threading import Event
from uuid import uuid4

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Qt, QUrl, Signal, Slot
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QSlider, QVBoxLayout, QWidget
from i18n import t


class _Signals(QObject):
    done = Signal(object, str)
    progress = Signal(object, int)


class _MediaJob(QRunnable):
    def __init__(self, action, output, label, complete, temporary):
        super().__init__()
        self.action, self.output, self.label = action, output, label
        self.complete, self.temporary = complete, temporary
        self.cancel = Event()
        self.finished = Event()
        self.signals = _Signals()

    def run(self):
        error = ""
        try:
            if not self.cancel.is_set():
                self.action(self.output, self.cancel.is_set, self.progress)
        except Exception as exc:
            if not self.cancel.is_set():
                error = str(getattr(exc, "stderr", None) or exc or t("Error"))[-700:]
        finally:
            if self.cancel.is_set() or error:
                if self.temporary:
                    _remove(self.output)
            self.finished.set()
        self.signals.done.emit(self, error)

    def progress(self, percent, *_):
        if not self.cancel.is_set():
            self.signals.progress.emit(self, int(percent))


def _remove(path):
    if path:
        try:
            Path(path).unlink(missing_ok=True)
        except OSError:
            pass  # Qt may still hold the preview until the next event loop.


class SequencePreview(QObject):
    def __init__(self, gui, layout, status, cancel_button):
        super().__init__(gui)
        self.gui, self.layout = gui, layout
        self.status, self.cancel_button = status, cancel_button
        self.job = self.player = self.path = None
        self.jobs = set()
        cancel_button.clicked.connect(self.cancel)

    def start(self, action, title, *, output=None, complete=None, temporary_output=False):
        self.cancel()
        self.stop()
        destination = output or self.gui.get_project_temp_path(
            "preview", f"sequence-{uuid4().hex}.mp4", create_parent=True)
        job = _MediaJob(action, str(destination), title, complete, output is None or temporary_output)
        job.signals.done.connect(self._done, Qt.QueuedConnection)
        job.signals.progress.connect(self._progress, Qt.QueuedConnection)
        self.jobs.add(job)
        self.job = job
        self.status.setText(title + "…")
        self.cancel_button.show()
        QThreadPool.globalInstance().start(job)

    def cancel(self):
        job, self.job = self.job, None
        if job:
            job.cancel.set()
            if job.temporary:
                _remove(job.output)
            self.status.clear()
            self.cancel_button.hide()

    def shutdown(self):
        """Cancel and reap this card's jobs, then release temporary media."""
        job, self.job = self.job, None
        if job:
            job.cancel.set()
        for pending in list(self.jobs):
            pending.cancel.set()
        for pending in list(self.jobs):
            pending.finished.wait(5.0)
            for signal, slot in ((pending.signals.done, self._done), (pending.signals.progress, self._progress)):
                try:
                    signal.disconnect(slot)
                except (RuntimeError, TypeError):
                    pass
            if pending.temporary:
                _remove(pending.output)
        self.jobs.clear()
        self.cancel_button.hide()
        self.status.clear()
        self.stop()

    @Slot(object, int)
    def _progress(self, job, percent):
        if job is self.job:
            self.status.setText(f"{job.label} · {percent}%")

    @Slot(object, str)
    def _done(self, job, error):
        self.jobs.discard(job)
        if job is not self.job:
            if job.temporary:
                _remove(job.output)
            return
        self.job = None
        self.cancel_button.hide()
        if job.cancel.is_set():
            if job.temporary:
                _remove(job.output)
            self.status.clear()
            return
        if error:
            self.status.setText(error)
            self.gui.log(f"[Sequence] {error}")
            return
        self.status.clear()
        if job.complete:
            job.complete(job.output)
        else:
            self.show(job.output, job.label)

    def _build_player(self):
        from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
        from PySide6.QtMultimediaWidgets import QVideoWidget
        self.pane = QWidget()
        column = QVBoxLayout(self.pane)
        column.setContentsMargins(0, 0, 0, 0)
        self.title = QLabel()
        self.title.setObjectName("sectionTitle")
        column.addWidget(self.title)
        video = QVideoWidget()
        video.setMinimumHeight(160)
        column.addWidget(video, 1)
        controls = QHBoxLayout()
        self.play = QPushButton()
        self.play.clicked.connect(self.toggle)
        controls.addWidget(self.play)
        self.seek = QSlider(Qt.Horizontal)
        controls.addWidget(self.seek, 1)
        close = QPushButton(t("Back to main video"))
        close.clicked.connect(self.stop)
        controls.addWidget(close)
        column.addLayout(controls)
        self.layout.insertWidget(self.layout.indexOf(self.gui.video_view) + 1, self.pane, 1)
        self.player = QMediaPlayer(self.pane)
        self.audio = QAudioOutput(self.pane)
        self.player.setAudioOutput(self.audio)
        self.player.setVideoOutput(video)
        self.player.durationChanged.connect(self.seek.setMaximum)
        self.player.positionChanged.connect(self.seek.setValue)
        self.seek.sliderMoved.connect(self.player.setPosition)
        self.player.playbackStateChanged.connect(
            lambda _: self.play.setText(t("Pause") if self.player.isPlaying() else t("Play")))
        self.player.errorOccurred.connect(lambda *_: self.status.setText(self.player.errorString()))

    def show(self, path, title):
        if not self.player:
            self._build_player()
        if self.gui._preview_is_playing():
            self.gui.media_player.pause()
        self.gui.hide_filter_thumbnail_preview()
        self.gui.video_view.hide()
        self.title.setText(title)
        self.path = path
        self.pane.show()
        self.play.setText(t("Play"))
        self.player.setSource(QUrl.fromLocalFile(path))
        self.player.play()

    def toggle(self):
        if not self.path:
            return False
        if self.player.isPlaying():
            self.player.pause()
        else:
            if self.player.duration() and self.player.position() >= self.player.duration():
                self.player.setPosition(0)
            self.player.play()
        return True

    def stop(self):
        if not self.path:
            return False
        self.player.stop()
        self.player.setSource(QUrl())
        self.pane.hide()
        self.gui.video_view.show()
        _remove(self.path)
        self.path = None
        return True
