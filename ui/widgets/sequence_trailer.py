"""Trailer scene list in the sequence inspector. AI edits stay local until accepted."""
from copy import deepcopy
import os
from threading import Event

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Qt, Signal, Slot
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDoubleSpinBox, QHBoxLayout, QLabel, QListWidget,
    QMessageBox, QPushButton, QSpinBox, QVBoxLayout, QWidget,
)

from app.services.time_warp_service import TimeWarpService
from i18n import current_language
from translation import TranslationOrchestrator
from translation.orchestrator import TRANSLATION_ONLY_PROVIDERS, resolve_analysis_provider
from translation.video_summary import transcript_snapshot
from translation.video_trailer import generate_video_trailer
from ui.widgets.sequence_controls import SourceEditor
from ui.widgets.sequence_transition import TransitionEditor


def _label(en, vi):
    return vi if current_language() == "vi" else en


def trailer_dub_path(gui):
    path = (gui.resolve_selected_audio_path() if gui.using_existing_audio_source()
            else gui._resolve_preview_voice_only_audio_path())
    return path if path and os.path.isfile(path) else ""


def trailer_source_duration_seconds(gui):
    """Return the unwarped source-video duration used by trailer scene timestamps."""
    try:
        total = float(gui._audio_total_duration_ms() or 0) / 1000.0
    except (AttributeError, TypeError, ValueError):
        total = 0.0
    warps = getattr(gui, "video_time_warps", []) or []
    if warps:
        total -= sum(max(0.0, float(warp.get("duration", 0) or 0))
                     for warp in warps if isinstance(warp, dict))
    return max(0.0, total)


def trailer_source_time_seconds(gui):
    """Read the playhead in source-media time, including while a warped preview is loaded."""
    try:
        seconds = float(gui.media_player.position() or 0) / 1000.0
    except (AttributeError, TypeError, ValueError):
        seconds = 0.0
    warps = getattr(gui, "video_time_warps", []) or []
    if warps:
        try:
            from ui.utils.media_utils import _is_warped_preview
            if _is_warped_preview(gui):
                seconds = TimeWarpService.timeline_to_media_time(seconds, warps)
        except (TypeError, ValueError):
            pass
    return max(0.0, seconds)


def trailer_dialogue_rows(segments, warps, duration=0.0):
    rows, digest = transcript_snapshot(segments)
    if warps and rows:
        plan = TimeWarpService.compile_plan(warps)
        mapped = []
        for row in rows:
            start = TimeWarpService.timeline_to_media_time(row["start"], plan)
            end = TimeWarpService.timeline_to_media_time(row["end"], plan)
            if duration:
                start, end = max(0.0, min(start, duration)), max(0.0, min(end, duration))
            if end - start > 1e-6:
                mapped.append(dict(row, start=round(start, 3), end=round(end, 3)))
        rows = mapped
    elif duration and rows:
        rows = [dict(row, start=max(0.0, min(row["start"], duration)),
                     end=max(0.0, min(row["end"], duration)))
                for row in rows if row["end"] > row["start"]]
        rows = [row for row in rows if row["end"] - row["start"] > 1e-6]
    return rows, digest


def _summary_overview(controller, digest):
    result = getattr(controller, "result", None)
    if isinstance(result, dict):
        if result.get("transcript_digest") == digest and isinstance(result.get("summary"), str):
            return result["summary"]
        return ""
    if result is not None and getattr(result, "transcript_digest", None) == digest:
        value = getattr(result, "summary", "")
        return value if isinstance(value, str) else ""
    return ""


class _Result(QObject):
    ready = Signal(object, object, str)


class _Suggest(QRunnable):
    def __init__(self, source, provider, context):
        super().__init__()
        self.source = source
        self.provider = provider
        self.context = context
        self.stop = Event()
        self.result = _Result()

    def run(self):
        try:
            scenes = TranslationOrchestrator()._run_video_analysis(
                generate_video_trailer, self.source, self.provider, lambda *_: None,
                self.stop.is_set, json_reply_key="scenes")
        except Exception as exc:
            self.result.ready.emit(self, None, str(exc))
        else:
            self.result.ready.emit(self, scenes, "")


class TrailerEditor(QWidget):
    changed = Signal(dict)
    preview = Signal(int, int)
    choose_external = Signal()
    preview_external = Signal()

    def __init__(self, gui, parent=None):
        super().__init__(parent)
        self.gui = gui
        self._job = self._draft = self._project = None
        self._value = {}
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        source_row = QHBoxLayout()
        self.source_label = QLabel(_label("Trailer source", "Nguồn trailer"))
        source_row.addWidget(self.source_label)
        self.source_combo = QComboBox()
        self.source_combo.addItem(_label("Main video", "Video chính"), "main")
        self.source_combo.addItem(_label("External video", "Video bên ngoài"), "external")
        source_row.addWidget(self.source_combo, 1)
        layout.addLayout(source_row)
        self.external_source = SourceEditor()
        self.external_source.edited.connect(self._edit_external)
        self.external_source.choose.connect(self.choose_external.emit)
        self.external_source.preview.connect(self.preview_external.emit)
        self.external_source.hide()
        layout.addWidget(self.external_source)
        self.main_panel = QWidget()
        self.main_body = QVBoxLayout(self.main_panel)
        self.main_body.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.main_panel)
        self.source_combo.currentIndexChanged.connect(self._source_changed)

        def row(*widgets):
            line = QHBoxLayout()
            for widget in widgets:
                line.addWidget(widget)
            self.main_body.addLayout(line)

        def button(en, vi, callback):
            control = QPushButton(_label(en, vi))
            control.clicked.connect(lambda: callback())
            return control

        self.audio = QComboBox()
        self.audio.addItem(_label("Original audio", "Tiếng gốc"), "original")
        self.audio.addItem(_label("Dub", "Lồng tiếng"), "dub")
        self.subtitles = QCheckBox(_label("Subtitles", "Phụ đề"))
        row(self.audio, self.subtitles)
        self.audio.currentIndexChanged.connect(self._options)
        self.subtitles.toggled.connect(self._options)

        self.target = QSpinBox()
        self.target.setRange(1, 300)
        self.target.setValue(30)
        self.target.setSuffix(" s")
        self.suggest = button("Suggest scenes · AI", "AI gợi ý cảnh", self._suggest)
        self.stop = button("Cancel", "Hủy", self.cancel)
        row(self.target, self.suggest, self.stop)
        self.status = QLabel()
        self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.PlainText)
        self.main_body.addWidget(self.status)
        self.accept = button("Replace trailer", "Thay trailer", self._accept)
        self.reject = button("Discard", "Bỏ nháp", self._discard)
        row(self.accept, self.reject)
        self.list = QListWidget()
        self.list.setFixedHeight(105)
        self.list.currentRowChanged.connect(self._select)
        self.main_body.addWidget(self.list)
        self.up = button("↑", "↑", lambda: self._move(-1))
        self.down = button("↓", "↓", lambda: self._move(1))
        self.remove = button("Remove", "Xóa", self._remove)
        self.watch = button("Preview scene", "Xem cảnh", lambda: self.preview.emit(self.list.currentRow(), -1))
        row(self.up, self.down, self.remove, self.watch)

        self.start, self.end = QDoubleSpinBox(), QDoubleSpinBox()
        for field, en, vi in ((self.start, "Mark in", "Đánh dấu đầu"), (self.end, "Mark out", "Đánh dấu cuối")):
            field.setDecimals(3)
            field.setSuffix(" s")
            field.setMaximum(9999999)
            row(button(en, vi, lambda field=field: field.setValue(trailer_source_time_seconds(gui))), field)
        self.update_scene = button("Update scene", "Sửa cảnh", lambda: self._save(True))
        row(button("Add scene", "Thêm cảnh", lambda: self._save(False)), self.update_scene)
        self.whole = button("Preview trailer", "Xem trailer", lambda: self.preview.emit(-1, -1))
        self.main_body.addWidget(self.whole)
        self.join = QLabel(_label("Transition to next scene", "Chuyển sang cảnh tiếp theo"))
        self.main_body.addWidget(self.join)
        self.transition = TransitionEditor()
        self.transition.changed.connect(self._transition)
        self.transition.apply_all.connect(lambda spec: self._transition(spec, True))
        self.transition.preview.connect(lambda: self.preview.emit(-1, self.list.currentRow()))
        self.main_body.addWidget(self.transition)
        self.set_value({})

    def _identity(self):
        return (getattr(self.gui.current_project_state, "project_root", ""), self.gui._current_video_path)

    def set_value(self, value):
        project = self._identity()
        self.audio.model().item(1).setEnabled(bool(project[1] and trailer_dub_path(self.gui)))
        data = dict(enabled=False, transition={}, scenes=[], audio="original", subtitles=False, source="main")
        data.update(deepcopy(value))
        if self._project == project and data == self._value:
            return
        self.cancel()
        self._project = project
        self._value = data
        self._discard()

    def preview_value(self):
        return deepcopy(self._draft or self._value)

    def _sync_source_visibility(self):
        data = self._draft or self._value
        external = data.get("source") == "external"
        self.main_panel.setVisible(not external)
        self.external_source.setVisible(external)
        if external:
            self.external_source.set_value("trailer", data)

    def _sync_source_enabled(self):
        self.source_combo.setEnabled(self._job is None and self._draft is None)

    def _source_changed(self):
        data = self._draft or self._value
        if self._job is not None or self._draft is not None:
            self.source_combo.blockSignals(True)
            self.source_combo.setCurrentIndex(max(0, self.source_combo.findData(data.get("source", "main"))))
            self.source_combo.blockSignals(False)
            return
        source = self.source_combo.currentData() or "main"
        data["source"] = source
        if source == "external":
            data.setdefault("path", "")
            data.setdefault("kind", "video")
            data.setdefault("start", 0.0)
            data.setdefault("end", 0.0)
            data.setdefault("volume", 1.0)
            data.setdefault("scale", "fit")
        self._sync_source_visibility()
        self._publish()

    def _edit_external(self, data):
        (self._draft or self._value).update(data)
        self._publish()

    @property
    def _scenes(self):
        return (self._draft or self._value)["scenes"]

    def _publish(self):
        if self._draft is None:
            self.changed.emit(self.preview_value())

    def _options(self):
        (self._draft or self._value).update(audio=self.audio.currentData(), subtitles=self.subtitles.isChecked())
        self._publish()

    def _refresh(self, index):
        data = self._draft or self._value
        self.source_combo.blockSignals(True)
        self.source_combo.setCurrentIndex(max(0, self.source_combo.findData(data.get("source", "main"))))
        self.source_combo.blockSignals(False)
        self.audio.blockSignals(True)
        self.subtitles.blockSignals(True)
        self.audio.setCurrentIndex(self.audio.findData(data["audio"]))
        self.subtitles.setChecked(data["subtitles"])
        self.audio.blockSignals(False)
        self.subtitles.blockSignals(False)
        self.accept.setVisible(self._draft is not None)
        self.reject.setVisible(self._draft is not None)
        self.accept.setEnabled(bool(self._scenes))
        self.suggest.setVisible(self._draft is None and self._job is None)
        self.target.setVisible(self._draft is None)
        self.stop.setVisible(self._job is not None)
        self.list.blockSignals(True)
        self.list.clear()
        for i, scene in enumerate(self._scenes, 1):
            self.list.addItem(f"{i}   {scene['start']:.3f} → {scene['end']:.3f} s")
        self.list.setCurrentRow(min(index, len(self._scenes) - 1))
        self.list.blockSignals(False)
        self._select(self.list.currentRow())
        prefix = _label("AI draft · ", "Bản nháp AI · ") if self._draft else ""
        length = sum(s["end"] - s["start"] for s in self._scenes)
        self.status.setText(prefix + _label("Before transitions", "Trước chuyển cảnh") + f" · {length:.2f} s")
        self._sync_source_visibility()
        self._sync_source_enabled()

    def _select(self, i):
        valid = 0 <= i < len(self._scenes)
        has_next = valid and i + 1 < len(self._scenes)
        self.up.setEnabled(i > 0)
        self.down.setEnabled(has_next)
        self.whole.setEnabled(bool(self._scenes))
        for control in (self.watch, self.remove, self.update_scene):
            control.setEnabled(valid)
        self.join.setVisible(has_next)
        self.transition.setVisible(has_next)
        scene = self._scenes[i] if valid else {}
        self.start.setValue(scene.get("start", 0))
        self.end.setValue(scene.get("end", 0))
        if has_next:
            self.transition.set_value(scene.get("transition", {}))

    def _save(self, replace):
        start, end = self.start.value(), self.end.value()
        if not 0 <= start < end <= trailer_source_duration_seconds(self.gui) + 1e-6:
            self.status.setText(_label("Choose a valid range within the video.", "Chọn khoảng hợp lệ trong video."))
            return
        index = self.list.currentRow()
        if replace:
            self._scenes[index].update(start=start, end=end)
        else:
            index = len(self._scenes)
            self._scenes.append(dict(start=start, end=end, transition={}))
        self._refresh(index)
        self._publish()

    def _move(self, step):
        i = self.list.currentRow()
        self._scenes.insert(i + step, self._scenes.pop(i))
        self._refresh(i + step)
        self._publish()

    def _remove(self):
        i = self.list.currentRow()
        self._scenes.pop(i)
        self._refresh(i)
        self._publish()

    def _transition(self, spec, all_scenes=False):
        indices = range(len(self._scenes) - 1) if all_scenes else [self.list.currentRow()]
        for index in indices:
            self._scenes[index]["transition"] = dict(spec)
        self._publish()

    def _suggest(self):
        duration = trailer_source_duration_seconds(self.gui)
        warps = getattr(self.gui, "video_time_warps", []) or []
        rows, digest = trailer_dialogue_rows(self.gui.current_segments or [], warps, duration)
        if not rows:
            self.status.setText(_label("Timed dialogue required.", "Cần lời thoại có mốc thời gian."))
            return
        provider = resolve_analysis_provider(settings=self.gui.settings)
        if provider in TRANSLATION_ONLY_PROVIDERS:
            if provider == "local_ai":
                self.status.setText(_label(
                    "Local AI (Index-Translate-2B) only translates subtitles. Select an Analysis AI provider in Settings.",
                    "Local AI (Index-Translate-2B) chỉ dịch phụ đề. Hãy chọn nhà cung cấp AI phân tích trong Cài đặt.",
                ))
            elif provider == "supporter_ai":
                self.status.setText(_label(
                    "CapCap AI (Supporter) only translates subtitles. Select another AI provider in Settings.",
                    "CapCap AI (Supporter) chỉ dịch phụ đề. Hãy chọn nhà cung cấp AI khác trong Cài đặt.",
                ))
            else:
                self.status.setText(_label(
                    "Select an Analysis AI provider in Settings to suggest trailer scenes.",
                    "Chọn nhà cung cấp AI phân tích trong Cài đặt để gợi ý cảnh trailer.",
                ))
            return
        overview = _summary_overview(getattr(self.gui, "video_summary_controller", None), digest)
        question = _label(f"Send timed dialogue and any available summary to {provider}?",
                          f"Gửi lời thoại có mốc thời gian và tóm tắt nếu có đến {provider}?")
        if QMessageBox.question(self, "Trailer", question, QMessageBox.Yes | QMessageBox.No,
                                QMessageBox.No) != QMessageBox.Yes:
            return
        source = (rows, overview, self.target.value(), duration, self.gui.get_target_language_code())
        self._job = _Suggest(source, provider, (self._project, digest))
        self._job.result.ready.connect(self._completed, Qt.QueuedConnection)
        self.stop.show()
        self.suggest.hide()
        self.status.setText(_label("Finding scenes…", "Đang chọn cảnh…"))
        self._sync_source_enabled()
        QThreadPool.globalInstance().start(self._job)

    @Slot(object, object, str)
    def _completed(self, job, scenes, error):
        if self._job is not job:
            return
        self._job = None
        self.suggest.show()
        self.stop.hide()
        current_digest = trailer_dialogue_rows(
            self.gui.current_segments or [], getattr(self.gui, "video_time_warps", []) or [],
            trailer_source_duration_seconds(self.gui))[1]
        if job.context != (self._identity(), current_digest):
            self.status.setText(_label("Source changed. Try again.", "Nguồn đã đổi. Hãy thử lại."))
        elif not scenes:
            self.status.setText(_label("AI failed. ", "Lỗi AI. ") + error)
        else:
            self._draft = dict(deepcopy(self._value), scenes=scenes)
            self._refresh(0)
        self._sync_source_enabled()

    def cancel(self):
        if self._job is not None:
            self._job.stop.set()
            self._job = None
            self.suggest.show()
            self.stop.hide()
            self.status.setText(_label("Canceled.", "Đã hủy."))
            self._sync_source_enabled()

    def shutdown(self):
        job, self._job = self._job, None
        if job is not None:
            job.stop.set()
            try:
                job.result.ready.disconnect(self._completed)
            except (RuntimeError, TypeError):
                pass
        self.suggest.show()
        self.stop.hide()
        self._sync_source_enabled()

    def _discard(self):
        self._draft = None
        self._refresh(0)

    def _accept(self):
        self._value = self._draft
        self._discard()
        self._publish()
