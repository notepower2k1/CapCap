"""Manual, cancellable result assessment, isolated from all export actions."""
from copy import deepcopy
import json
import math
from pathlib import Path
from threading import Event
from uuid import uuid4

from PySide6.QtCore import QObject, QRunnable, QThreadPool, QTimer, Signal, Slot, Qt
from PySide6.QtGui import QFont, QFontDatabase, QFontInfo
from PySide6.QtWidgets import (QAbstractSpinBox, QCheckBox, QComboBox, QHBoxLayout, QLabel,
    QLineEdit, QProgressBar, QPushButton)

from i18n import t, current_source_text
from app.services.result_review import VERSION, GROUPS, cue_key, evaluate, fingerprint
from app.voice_timing_status import layer_voice_timing_status
from ui.widgets.result_review_dialog import CATEGORIES, ResultReviewDialog

try:
    from services.gui_project_bridge import uses_original_subtitles
except ImportError:
    def uses_original_subtitles(_state):
        return False


class _Signals(QObject):
    progress = Signal(str, str, int, int)
    completed = Signal(object, str)


class ReviewJob(QRunnable):
    def __init__(self, snapshot):
        super().__init__()
        self.snapshot = snapshot
        self.token = uuid4().hex
        self.canceled = Event()
        self.signals = _Signals()

    def run(self):
        result, error = None, ""
        try:
            from video_processor import measure_subtitle_layout
            result = evaluate(self.snapshot, canceled=self.canceled.is_set,
                measure_layout=measure_subtitle_layout,
                progress=lambda group, done, total: self.signals.progress.emit(self.token, group, done, total))
        except InterruptedError:
            error = "canceled"
        except Exception as exc:
            error = str(exc)
        self.signals.completed.emit(dict(token=self.token, root=self.snapshot["root"], report=result), error)


class ResultReviewController(QObject):
    def __init__(self, gui, layout):
        super().__init__(gui)
        self.gui = gui
        from ui.controllers.subtitle_shortening_controller import SubtitleShorteningController
        from ui.controllers.ai_subtitle_qa_controller import AiSubtitleQaController
        self.shortening = SubtitleShorteningController(self)
        self.ai_qa = AiSubtitleQaController(self)
        self.root = None
        self.report = None
        self.stale = False
        self.job = None
        self.dialog = None
        self.message = ""
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setInterval(350)
        self.timer.timeout.connect(self.check_stale)
        note = QLabel(t("Review subtitles, voice and layers. Assessment is optional and does not block export."))
        note.setWordWrap(True)
        note.setObjectName("helperLabel")
        layout.addWidget(note)
        row = QHBoxLayout()
        self.run_button = QPushButton(t("Assess video"))
        self.run_button.setObjectName("assessVideoButton")
        self.run_button.clicked.connect(self.start)
        row.addWidget(self.run_button, 1)
        self.cancel_button = QPushButton(t("Cancel"))
        self.cancel_button.clicked.connect(self.cancel)
        row.addWidget(self.cancel_button)
        layout.addLayout(row)
        self.progress = QProgressBar()
        layout.addWidget(self.progress)
        self.status = QLabel(t("Not assessed yet"))
        self.status.setTextFormat(Qt.PlainText)
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.summary = QLabel()
        self.summary.setWordWrap(True)
        self.summary.setTextFormat(Qt.PlainText)
        layout.addWidget(self.summary)
        self.details_button = QPushButton(t("View details"))
        self.details_button.clicked.connect(self.open_details)
        layout.addWidget(self.details_button)
        self.ai_qa_button = QPushButton(t("AI content check"))
        self.ai_qa_button.clicked.connect(self.ai_qa.open)
        layout.addWidget(self.ai_qa_button)
        self.render_state()

    def bind(self):
        for name in ("layoutChanged", "layerTimingChanged", "segmentTimingChanged"):
            getattr(self.gui.timeline, name).connect(self.changed)
        for name, widget in vars(self.gui).items():
            if name.startswith(("subtitle_", "output_", "lang_", "voice_timing_", "voice_rhythm_")) or name in {"video_path_edit", "final_output_folder_edit", "audio_source_edit"}:
                if isinstance(widget, QComboBox):
                    widget.currentIndexChanged.connect(self.changed)
                elif isinstance(widget, QAbstractSpinBox):
                    getattr(widget, "valueChanged", widget.editingFinished).connect(self.changed)
                elif isinstance(widget, QCheckBox):
                    widget.toggled.connect(self.changed)
                elif isinstance(widget, QLineEdit):
                    widget.textChanged.connect(self.changed)
        for name in ("transcript_text", "translated_text"):
            getattr(self.gui, name).textChanged.connect(self.changed)

    def project_root(self):
        return str(getattr(getattr(self.gui, "current_project_state", None), "project_root", "") or "")

    def refresh_project(self):
        root = self.project_root()
        if root != self.root:
            self.shutdown()
            self.root, self.report, self.stale, self.message = root, None, False, ""
            if root:
                try:
                    saved = json.loads((Path(root) / "analysis/result_review.json").read_text(encoding="utf-8"))
                    if (saved.get("version") == VERSION and isinstance(saved.get("issues"), list)
                            and isinstance(saved.get("items"), list) and isinstance(saved.get("severity_counts"), dict)
                            and all(isinstance(saved["severity_counts"].get(level), int) for level in ("attention", "suggestion"))
                            and isinstance(saved.get("counts"), dict) and isinstance(saved.get("signature"), str)):
                        if all(isinstance(row, dict) and row.get("category") in GROUPS
                               and isinstance(row.get("title"), str) and isinstance(row.get("detail"), str)
                               and isinstance(row.get("params", {}), dict) and isinstance(row.get("target", {}), dict)
                               for row in saved["issues"]) and all(
                               isinstance(item, dict) and isinstance(item.get("findings"), list)
                               and isinstance(item.get("categories"), list) and isinstance(item.get("target"), dict)
                               and item.get("severity") in {"attention", "suggestion"} for item in saved["items"]):
                            self.report = saved
                            self.timer.start()
                except (OSError, ValueError, TypeError, AttributeError):
                    pass
        self.render_state()

    def snapshot(self, *, full=False):
        gui = self.gui
        state = gui.current_project_state
        presentation = gui.subtitle_presentation_controller
        presentation.capture_style()
        cfg = presentation.cfg
        model = gui.timeline._timeline
        fields = ("start", "end", "text", "speaker", "_tts_dirty", "_wav_path", "_audio_end",
                  "voice_speed", "tts_group_end", "tts_group_id", "extended_duration")
        rows = [dict((key, deepcopy(row[key])) for key in fields if key in row) for row in gui.get_active_segments()]
        secondary = [dict((key, deepcopy(row[key])) for key in fields if key in row)
                     for row in presentation.timeline_rows(copy_rows=False)]
        primary_visible = bool(cfg["mode"] != "none" and getattr(gui, "_subtitle_track_preview_visible", True))
        layers = []
        voice_status = {}
        sync_mode = getattr(gui.timeline, "_voice_sync_mode", current_source_text(gui.voice_timing_sync_combo))
        flags = {"text": "_text_track_preview_visible", "image": "_logo_track_preview_visible", "mask": "_mask_track_preview_visible"}
        for track in model.tracks:
            if not track.visible or (track.type.value == "audio" and gui._is_audio_track_muted(track.name)):
                continue
            for layer in track.layers:
                kind = layer.type.value
                if kind in {"subtitle", "dub_subtitle"} and not layer.metadata.get("secondary_subtitle"):
                    index = layer.metadata.get("_seg_index")
                    if index is not None:
                        voice_status[str(index)] = dict(layer_voice_timing_status(layer, sync_mode),
                            speed=float(getattr(layer, "voice_speed", 1.)),
                            muted=bool(getattr(layer, "muted", False)))
                if kind in {"subtitle", "dub_subtitle"} or not layer.visible or layer.opacity <= 0:
                    continue
                if kind == "audio" and (getattr(layer, "muted", False) or getattr(layer, "volume", 1.) <= 0):
                    continue
                if not getattr(gui, flags.get(kind, "_review_unused_visibility"), True):
                    continue
                layers.append(layer.to_dict())
        canvas = gui._subtitle_render_dimensions()
        source = (getattr(gui.video_view, "video_source_width", 0) or canvas[0],
                  getattr(gui.video_view, "video_source_height", 0) or canvas[1])
        layout = gui.video_layout_controller.current()
        external_voice = bool(gui.using_existing_audio_source() and not gui._is_audio_track_muted("A2 Dub"))
        voice_file = gui.resolve_selected_audio_path() if external_voice else gui._resolve_preview_voice_only_audio_path()
        tts_enabled = bool(not external_voice and not state.settings.get("tts_skipped") and not gui._is_audio_track_muted("A2 Dub") and
            (voice_file or any(row.get("_wav_path") for row in rows) or state.steps.get("generate_tts") in {"done", "completed"}))
        transcript = [
            dict((k, deepcopy(row[k])) for k in ("start", "end", "text") if k in row)
            for row in (getattr(gui, "current_segments", None) or [])
        ]
        has_translation = bool(getattr(gui, "current_translated_segments", None))
        translation_expected = bool(
            transcript
            and not uses_original_subtitles(state)
            and not (state and state.settings.get("recap_project") and not has_translation)
        )
        src_lang = str(gui.get_source_language_code() if hasattr(gui, "get_source_language_code") else "").strip().lower()
        tgt_lang = str(gui.get_target_language_code() if hasattr(gui, "get_target_language_code") else "").strip().lower()
        source_audio = ""
        try:
            source_audio = str(gui._resolve_preview_original_audio_path() or "")
        except Exception:
            source_audio = ""
        if not source_audio and state is not None:
            artifacts = getattr(state, "artifacts", {}) or {}
            source_audio = str(artifacts.get("extracted_audio") or artifacts.get("audio_extracted") or "")
        data = dict(root=self.project_root(), video=gui.video_path_edit.text().strip(), source_audio=source_audio,
            duration=float(model.duration), canvas=canvas, source_size=source,
            geometry=dict(mode=gui.get_output_scale_mode_key(), focus=gui.get_output_fill_focus(), layout=layout),
            primary=rows, secondary=secondary, primary_visible=primary_visible,
            secondary_visible=bool(primary_visible and cfg["mode"] == "bilingual"),
            language=gui.get_target_language_code() if gui.current_translated_segments else gui.get_source_language_code(),
            secondary_language=cfg["language"],
            transcript=transcript, source_language=src_lang, target_language=tgt_lang,
            has_translation=has_translation, translation_expected=translation_expected,
            styles=deepcopy(cfg["styles"]), layers=layers, tts_enabled=tts_enabled,
            voice_status=voice_status, voice_sync_mode=sync_mode,
            subtitle_font_scale=float(getattr(gui, "subtitle_export_font_scale", 1.)),
            voice_file=voice_file, external_voice_enabled=external_voice,
            voice_timeline_priority=str(sync_mode).strip().lower() in {"timeline", "timeline priority"},
            speaker_voices=any(profile.get("voice") for profile in gui._speaker_voice_assignments().values()),
            output_dir=gui.final_output_folder_edit.text().strip(), bounds={}, fonts=[])
        if full:
            gui._resolved_subtitle_font_name("Arial")  # Register bundled families before checking them.
            fonts = set(QFontDatabase.families())
            requested = {style.get("font", "") for style in data["styles"].values()}
            requested.update(layer.get("font_name", "") for layer in layers if layer["type"] == "text")
            # DirectWrite aliases need not appear in the enumerated family list.
            for name in requested:
                if name and QFontInfo(QFont(name)).family().casefold() == name.casefold():
                    fonts.add(name)
            data["fonts"] = sorted(fonts)
            data["bounds"] = self.layer_bounds(data)
            data["render_styles"] = {role: presentation.export_style([], role) for role in ("primary", "secondary")
                                     if data[role + "_visible"]}
        return data

    @staticmethod
    def layer_bounds(data):
        from app.output_geometry import source_point_to_canvas
        from app.layers.text_renderer import layout_text_layer
        bounds = {}
        cw, ch = data["canvas"]
        geometry = data["geometry"]
        def point(x, y):
            return source_point_to_canvas(x, y, data["source_size"], data["canvas"],
                geometry["mode"], geometry["focus"], geometry["layout"])
        for layer in data["layers"]:
            kind, transform = layer["type"], layer.get("transform", {})
            if kind == "text":
                x, y = point(transform.get("x", .5), transform.get("y", .5))
                item = dict(layer, x=x, y=y, font_size=max(1, round(layer.get("font_size", 60)*.85)))
                rect = layout_text_layer(item, cw, ch).rect
                bounds[layer["id"]] = [rect.x(), rect.y(), rect.width(), rect.height()]
            elif kind in {"image", "mask"}:
                if kind == "image":
                    x, y = transform.get("x", 10)/100, transform.get("y", 10)/100
                    w, h = .2*transform.get("scale_x", 1), .2*transform.get("scale_y", 1)
                else:
                    x, y, w, h = [layer.get(key, 0) for key in ("position_x", "position_y", "width", "height")]
                left, top = point(x, y)
                right, bottom = point(x+w, y+h)
                width, height = abs(right-left)*cw, abs(bottom-top)*ch
                angle = math.radians(float(transform.get("rotation", 0))) if kind == "image" else 0.
                rw = abs(math.cos(angle))*width + abs(math.sin(angle))*height
                rh = abs(math.sin(angle))*width + abs(math.cos(angle))*height
                bounds[layer["id"]] = [(left+right)*cw/2-rw/2, (top+bottom)*ch/2-rh/2, rw, rh]
        return bounds

    def changed(self, *_):
        if self.report is not None and not self.stale:
            self.timer.start()

    def check_stale(self):
        self.refresh_project()
        if self.report is not None and not self.stale:
            try:
                self.stale = fingerprint(self.snapshot()) != self.report.get("signature")
            except (AttributeError, TypeError, ValueError):
                self.stale = True
            self.render_state()

    def start(self, *_):
        self.refresh_project()
        if self.job is not None or not self.root:
            return
        try:
            snapshot = self.snapshot(full=True)
        except Exception as exc:
            self.message = t("Assessment failed: {error}", error=exc)
            self.render_state()
            return
        self.job = ReviewJob(snapshot)
        self.message = ""
        self.status.setText(t("Assessing video…"))
        self.progress.setValue(0)
        self.job.signals.progress.connect(self.on_progress)
        self.job.signals.completed.connect(self.finished)
        self.render_state()
        self.gui.log(f"[Result Review] Start primary={len(snapshot['primary'])} secondary={len(snapshot['secondary'])} layers={len(snapshot['layers'])}")
        QThreadPool.globalInstance().start(self.job)

    def restart_after_edit(self):
        # A report already in flight describes the previous subtitle text.
        # Retire its token so a late reply cannot replace the new assessment.
        had_review = (
            self.report is not None
            or self.job is not None
            or self.dialog is not None
        )
        self.cancel()
        self.job = None
        self.timer.stop()
        if not had_review:
            self.stale = False
            return
        self.stale = self.report is not None
        self.start()

    @Slot(str, str, int, int)
    def on_progress(self, token, group, done, total):
        if self.job is None or token != self.job.token:
            return
        value = min(100, round((GROUPS.index(group) + done/max(1, total))*25))
        self.progress.setValue(value)
        self.status.setText(t("Assessing {category}…", category=t(CATEGORIES[group])))
        if self.dialog is not None:
            self.dialog.progress.setValue(value)
            self.dialog.status.setText(self.status.text())

    @Slot(object, str)
    def finished(self, envelope, error):
        if self.job is None or envelope["token"] != self.job.token or envelope["root"] != self.project_root():
            return
        canceled = self.job.canceled.is_set() or error == "canceled"
        self.job = None
        if canceled:
            self.message = t("Assessment canceled. The previous result was kept.")
        elif error:
            self.message = t("Assessment failed: {error}", error=error)
            self.gui.log(f"[Result Review] Failed: {error}")
        else:
            self.report = envelope["report"]
            self.message = ""
            try:
                self.stale = fingerprint(self.snapshot()) != self.report["signature"]
            except (AttributeError, TypeError, ValueError):
                self.stale = True
            try:
                path = Path(self.root) / "analysis/result_review.json"
                path.parent.mkdir(parents=True, exist_ok=True)
                self.gui.project_service._write_json_atomically(str(path), self.report)
            except OSError as exc:
                self.gui.log(f"[Result Review] Could not cache result: {exc}")
            self.gui.log(f"[Result Review] Complete observations={len(self.report['issues'])} stale={self.stale}")
        self.render_state()
        if self.dialog is not None:
            self.dialog.set_report(self.report)

    def cancel(self, *_):
        if self.job is not None:
            self.job.canceled.set()

    def shutdown(self):
        self.shortening.clear()
        self.ai_qa.clear()
        self.cancel()
        self.job = None
        self.timer.stop()
        if self.dialog is not None:
            self.dialog.close()

    def render_state(self):
        busy = self.job is not None
        self.run_button.setText(t("Assess again" if self.report else "Assess video"))
        self.run_button.setEnabled(bool(self.project_root()) and not busy)
        self.cancel_button.setVisible(busy)
        self.progress.setVisible(busy)
        self.details_button.setEnabled(self.report is not None)
        self.ai_qa_button.setEnabled(bool(self.root) and not busy)
        if not busy:
            self.status.setText(self.message or t("Needs reassessment" if self.stale else "Assessed" if self.report else "Not assessed yet"))
        if self.report is None:
            self.summary.setText("")
        else:
            count = len(self.report["items"])
            levels = self.report["severity_counts"]
            self.summary.setText(t("{count} items to review · {attention} need review · {suggestions} suggestions",
                count=count, attention=levels["attention"], suggestions=levels["suggestion"])
                if count else t("No issues found under the current assessment criteria."))
            if count:
                self.summary.setText(self.summary.text()+"\n\n"+"\n".join(f"{t(label)}: {self.report['counts'].get(key, 0)}" for key, label in CATEGORIES.items()))
        if self.dialog is not None:
            compact_summary = self.summary.text().replace("\n\n", " · ").replace("\n", " · ")
            self.dialog.status.setText(self.status.text()+"\n"+compact_summary)
            self.dialog.run_button.setEnabled(not busy)
            self.dialog.ai_qa_button.setEnabled(bool(self.root) and not busy)
            self.dialog.cancel_button.setVisible(busy)
            self.dialog.progress.setVisible(busy)

    def open_details(self, *_):
        if self.report is None:
            return
        if self.dialog is None:
            self.dialog = ResultReviewDialog(self)
        self.dialog.set_report(self.report)
        self.render_state()
        self.dialog.show()
        self.dialog.raise_()

    def navigate(self, issue):
        if self.root != self.project_root():
            self.refresh_project()
            return
        target = issue.get("target", {})
        gui = self.gui
        def seek(value):
            try:
                seconds = float(value)
            except (TypeError, ValueError):
                seconds = 0.
            seconds = max(0., seconds) if math.isfinite(seconds) else 0.
            gui.set_position(round(seconds*1000))
            return seconds
        if target.get("kind") == "layer":
            layer = next((layer for track in gui.timeline._timeline.tracks for layer in track.layers if layer.id == target.get("id")), None)
            if layer is None:
                return self.navigation_changed()
            seconds = seek(layer.start)
            gui.timeline.select_layer(layer.id)
            gui.on_timeline_layer_selected(layer.id)
            gui.timeline.reveal_position(seconds, layer.id)
        elif target.get("kind") in {"primary", "secondary"}:
            secondary = target["kind"] == "secondary"
            if secondary and gui.subtitle_presentation_controller.cfg["mode"] != "bilingual":
                return self.navigation_changed()
            if not target.get("key"):
                gui.subtitle_presentation_controller.style_role.setCurrentIndex(int(secondary))
                gui.workflow_tab_buttons["style"].setChecked(True)
                return
            rows = gui.subtitle_presentation_controller.timeline_rows(copy_rows=False) if secondary else gui.get_active_segments()
            index = target.get("index")
            if not isinstance(index, int) or not 0 <= index < len(rows) or cue_key(rows[index]) != target["key"]:
                index = next((i for i, row in enumerate(rows) if cue_key(row) == target["key"]), None)
            if index is None:
                return self.navigation_changed()
            seconds = seek(rows[index]["start"])
            if secondary:
                gui.subtitle_presentation_controller.select_secondary(index)
                layer_id = f"secondary-{index}"
            else:
                layer_id = next((lid for lid, cue_index in gui.timeline._segment_indices.items()
                                 if cue_index == index), "")
                # Opening details can follow the player's previous position
                # while an asynchronous seek is pending. Apply the explicit
                # review selection afterwards so that follow cannot replace it.
                gui.show_subtitle_inspector_details()
                gui.timeline.select_layer(layer_id)
                gui.on_timeline_segment_selected(index)
            gui.timeline.reveal_position(seconds, layer_id)
        elif target.get("kind") == "transcript":
            seconds = seek(target.get("start", 0.0))
            index = target.get("index")
            rows = gui.get_active_segments()
            if (not getattr(gui, "current_translated_segments", None)
                    and isinstance(index, int) and 0 <= index < len(rows)):
                layer_id = next((lid for lid, cue_index in gui.timeline._segment_indices.items()
                                 if cue_index == index), "")
                if hasattr(gui, "show_subtitle_inspector_details"):
                    gui.show_subtitle_inspector_details()
                gui.timeline.select_layer(layer_id)
                gui.on_timeline_segment_selected(index)
                gui.timeline.reveal_position(seconds, layer_id)
            else:
                if hasattr(gui, "show_subtitle_inspector_details"):
                    gui.show_subtitle_inspector_details()
                gui.timeline.reveal_position(seconds)
        elif target.get("kind") == "missed_speech":
            start = seek(target.get("start", 0.0))
            try:
                end = float(target.get("end", start) or start)
            except (TypeError, ValueError):
                end = start
            if end > start and hasattr(gui.timeline, "set_selection_range"):
                gui.timeline.set_selection_range(start, end)
            gui.timeline.reveal_position(start)

    def navigation_changed(self):
        if self.dialog is not None:
            self.dialog.status.setText(t("This item changed. Assess again to locate it accurately."))
