"""Generate proposals, validate their source, then apply one undoable text edit."""
from copy import deepcopy
import math
import os
from threading import Event
from uuid import uuid4

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal, Slot
from i18n import t
from app.services.project_service import ProjectService
from app.services.result_review import cue_key
from app.subtitle_speakers import speaker_of
try:
    from translation.orchestrator import TRANSLATION_ONLY_PROVIDERS, resolve_analysis_provider
except ImportError:
    from app.translation.orchestrator import TRANSLATION_ONLY_PROVIDERS, resolve_analysis_provider
from ui.widgets.subtitle_shortening_dialog import SubtitleShorteningDialog

SHORTENABLE_CODES = {"long_text", "text_overflow", "read_speed", "voice_overflow"}


def can_shorten(item):
    return (item.get("target", {}).get("kind") in {"primary", "secondary"}
            and any(finding.get("code") in SHORTENABLE_CODES for finding in item.get("findings", [])))


class _Signals(QObject):
    progress = Signal(str, int, int)
    batch_ready = Signal(str, object)
    completed = Signal(str, object, str)


class ShorteningJob(QRunnable):
    def __init__(self, source, provider):
        super().__init__()
        self.source, self.provider = deepcopy(source), provider
        self.token = uuid4().hex
        self.canceled = Event()
        self.signals = _Signals()

    def run(self):
        result, error = None, ""
        try:
            from translation import TranslationOrchestrator
            result = TranslationOrchestrator().shorten_subtitles(self.source, override_provider=self.provider,
                progress=lambda _phase, done, total: self.signals.progress.emit(self.token, done, total),
                batch_callback=lambda proposals: self.signals.batch_ready.emit(self.token, proposals),
                is_canceled=self.canceled.is_set)
        except InterruptedError:
            error = "canceled"
        except Exception as exc:
            error = str(exc)
        self.signals.completed.emit(self.token, result, error)


class SubtitleShorteningController(QObject):
    def __init__(self, review):
        super().__init__(review)
        self.review, self.gui = review, review.gui
        self.dialog, self.job = None, None
        self.root, self.cues, self.context = "", [], ""

    def rows(self, role):
        return (self.gui.get_active_segments() if role == "primary" else
                self.gui.subtitle_presentation_controller.timeline_rows(copy_rows=False))

    def primary_bank(self):
        return "current_translated_segments" if self.gui.current_translated_segments else "current_segments"

    def selected_provider(self):
        return resolve_analysis_provider(settings=self.gui.settings)

    def configuration(self):
        cfg = self.gui.subtitle_presentation_controller.cfg
        return (self.primary_bank(), cfg["mode"], cfg["source"], cfg["language"],
                self.gui.get_source_language_code(), self.gui.get_target_language_code())

    def workflow_busy(self):
        if getattr(self.gui, "_pipeline_active", False) or self.gui._preview_is_playing():
            return True
        workers = [getattr(self.gui, name, None) for name in (
            "translation_thread", "transcription_thread", "voice_thread", "voiceover_thread",
            "rewrite_translation_thread", "prepare_workflow_thread", "_secondary_subtitle_worker",
            "_alternate_range_transcription_worker", "character_analysis_thread")]
        workers.extend((getattr(self.gui, "_segment_preview_threads", {}) or {}).values())
        for worker in workers:
            try:
                if worker is not None and worker.isRunning():
                    return True
            except RuntimeError:  # A retired Qt worker may already be deleted.
                continue
        return False

    @staticmethod
    def neighbors(rows, index):
        return [dict(text=str(rows[i].get("text", ""))[:1200], speaker=speaker_of(rows[i]))
                for i in (index-1, index+1) if 0 <= i < len(rows)]

    def locked(self, role, index):
        for track in self.gui.timeline._timeline.tracks:
            for layer in track.layers:
                meta = layer.metadata
                matches = (meta.get("secondary_subtitle") and meta.get("index") == index) if role == "secondary" else (
                    not meta.get("secondary_subtitle") and meta.get("_seg_index") == index)
                if matches:
                    return track.locked or layer.locked
        return True

    def open(self, items):
        if self.job is not None:
            self.dialog.show()
            self.dialog.raise_()
            return
        if self.workflow_busy():
            self.review.message = t("Pause playback and wait for the current workflow to finish before shortening subtitles.")
            self.review.render_state()
            return
        root = self.review.project_root()
        cues, seen = [], set()
        cfg = self.gui.subtitle_presentation_controller.cfg
        for item in items:
            if not can_shorten(item):
                continue
            target, role = item["target"], item["target"]["kind"]
            rows = self.rows(role)
            index = target.get("index", -1)
            if not 0 <= index < len(rows) or cue_key(rows[index]) != target.get("key"):
                index = next((i for i, row in enumerate(rows) if cue_key(row) == target.get("key")), -1)
            if index < 0 or (role, index) in seen or self.locked(role, index):
                continue
            row = rows[index]
            text = str(row.get("text", "")).strip()
            seconds = float(row["end"]) - float(row["start"])
            if not text or not math.isfinite(seconds) or seconds <= 0:
                continue
            seen.add((role, index))
            language = (self.gui.get_target_language_code() if self.gui.current_translated_segments
                        else self.gui.get_source_language_code()) if role == "primary" else (
                        self.gui.get_source_language_code() if cfg["source"] == "original" else cfg["language"])
            cps = 12 if language.split("-")[0] in {"zh", "ja", "ko"} else 20
            cues.append(dict(id=f"{role}:{index}", role=role, index=index, key=cue_key(row),
                start=row["start"], end=row["end"], text=text, language=language,
                speaker=speaker_of(row), original_text=row.get("source_text", ""), neighbors=self.neighbors(rows, index),
                target_characters=max(1, min(round(len("".join(text.split()))*.8), int(seconds*cps)))))
        if not cues or not root:
            self.review.message = t("Select unlocked subtitles with long text, high reading speed or voice overflow. Assess again if they changed.")
            self.review.render_state()
            return
        self.clear()
        self.root, self.cues = root, cues
        self.context = ProjectService.load_dialogue_context(root)
        self.config = self.configuration()
        self.provider = self.selected_provider()
        self.dialog = SubtitleShorteningDialog(self, cues, self.provider)
        self.dialog.show()

    def unchanged(self):
        if self.root != self.review.project_root() or self.config != self.configuration():
            return False
        if self.context != ProjectService.load_dialogue_context(self.root):
            return False
        for cue in self.cues:
            rows, index = self.rows(cue["role"]), cue["index"]
            if (not 0 <= index < len(rows) or cue_key(rows[index]) != cue["key"]
                    or speaker_of(rows[index]) != cue["speaker"] or self.locked(cue["role"], index)
                    or self.neighbors(rows, index) != cue["neighbors"]):
                return False
        return True

    def generate(self):
        if self.job is not None:
            return
        self.provider = self.selected_provider()
        self.dialog.set_provider(self.provider)
        if self.workflow_busy() or not self.unchanged():
            self.dialog.status.setText(t("Subtitles or context changed. Close this window and select the cues again."))
            return
        if self.provider in TRANSLATION_ONLY_PROVIDERS:
            self.dialog.status.setText(t("Select an AI provider in Settings to shorten subtitles."))
            return
        pending = [cue for cue in self.cues if cue["id"] not in self.dialog.model.proposals]
        continuing = bool(self.dialog.model.proposals and pending)
        if not continuing:
            pending = self.cues
            self.dialog.model.set_proposals({})
        self.progress_offset = len(self.dialog.model.proposals)
        self.dialog.set_busy(True)
        self.dialog.status.setText(t("Generating shortening proposals…"))
        self.dialog.progress.setValue(round(self.progress_offset/len(self.cues)*100))
        self.job = ShorteningJob(dict(cues=pending, context=self.context), self.provider)
        self.job.signals.progress.connect(self.on_progress)
        self.job.signals.batch_ready.connect(self.on_batch_ready)
        self.job.signals.completed.connect(self.finished)
        self.gui.log(f"[Subtitle Shortening] Start provider={self.provider} cues={len(pending)} retained={self.progress_offset}")
        QThreadPool.globalInstance().start(self.job)

    @Slot(str, int, int)
    def on_progress(self, token, done, total):
        if self.job is not None and token == self.job.token:
            completed = self.progress_offset + done
            self.dialog.progress.setValue(round(completed/max(1, len(self.cues))*100))
            self.dialog.status.setText(t("Shortening subtitles: {done}/{total}", done=completed, total=len(self.cues)))

    @Slot(str, object)
    def on_batch_ready(self, token, proposals):
        if (self.job is None or token != self.job.token or self.job.canceled.is_set()
                or self.root != self.review.project_root() or not self.unchanged()):
            return
        self.dialog.model.set_proposals(dict(self.dialog.model.proposals, **proposals))
        self.dialog.table.selectRow(0)
        self.dialog.selection_changed()

    @Slot(str, object, str)
    def finished(self, token, proposals, error):
        if self.job is None or token != self.job.token:
            return
        canceled = self.job.canceled.is_set() or error == "canceled"
        self.job = None
        if self.root != self.review.project_root():
            return
        self.dialog.set_busy(False)
        if canceled:
            self.dialog.status.setText(t("Shortening canceled. Subtitles were not changed."))
        elif error:
            retained = len(self.dialog.model.proposals)
            self.dialog.status.setText(t("Created {done}/{total} proposals. Completed proposals were kept; retry the remaining cues. Error: {error}",
                done=retained, total=len(self.cues), error=error) if retained else
                t("Could not shorten subtitles: {error}", error=error))
            self.gui.log(f"[Subtitle Shortening] Failed provider={self.provider} error={error}")
        elif not self.unchanged():
            self.dialog.status.setText(t("Subtitles or context changed. Close this window and select the cues again."))
        else:
            self.dialog.model.set_proposals(dict(self.dialog.model.proposals, **proposals))
            self.dialog.table.selectRow(0)
            self.dialog.selection_changed()
            self.dialog.status.setText(t("Review the proposals and check only the cues you want to apply.")
                if self.dialog.model.checked else t("AI kept the original text. No shorter proposals are available to apply."))
            self.gui.log(f"[Subtitle Shortening] Ready proposals={len(proposals)} changed={len(self.dialog.model.checked)}")
        remaining = len(self.cues) - len(self.dialog.model.proposals)
        self.dialog.generate.setText(t("Retry remaining proposals ({count})", count=remaining)
            if self.dialog.model.proposals and remaining else t("Generate proposals"))
        if not self.unchanged():
            self.dialog.apply.setEnabled(False)

    def cancel(self):
        if self.job is not None:
            self.job.canceled.set()
            if self.dialog is not None:
                self.dialog.status.setText(t("Canceling shortening… The pending reply will be discarded."))
                self.dialog.cancel.setEnabled(False)

    def clear(self):
        self.cancel()
        self.job = None
        if self.dialog is not None:
            self.dialog.close()
            self.dialog.deleteLater()
            self.dialog = None

    def capture(self, roles):
        state = {}
        if "primary" in roles:
            state.update(bank=self.primary_bank(), primary=deepcopy(getattr(self.gui, self.primary_bank())),
                         split=deepcopy(getattr(self.gui, "_single_line_split_cache", None)))
        if "secondary" in roles:
            state["secondary"] = self.gui.subtitle_presentation_controller.secondary_rows()
        return state

    def refresh(self, roles):
        gui, presentation = self.gui, self.gui.subtitle_presentation_controller
        if "primary" in roles:
            gui._voiceover_force_refresh = True
            gui._sync_segment_models_from_current_segments()
            gui._sync_hidden_translated_text_from_segments()
            gui._sync_hidden_transcript_text_from_segments()
            gui.apply_segments_to_timeline()
        if "secondary" in roles:
            presentation.changed()
            if hasattr(presentation, "inspector"):
                presentation.inspector.refresh(presentation.selected_secondary_index)
        gui.persist_current_timeline_project_data()
        if "primary" in roles:
            if self.primary_bank() == "current_translated_segments":
                gui._regenerate_translated_srt_from_segments()
            elif gui.last_original_srt_path:
                from subtitle_builder import generate_srt
                generate_srt(gui.current_segments, gui.last_original_srt_path)
        gui.sync_segment_editor_rows()
        gui.schedule_live_subtitle_preview_refresh()
        gui.schedule_auto_frame_preview()
        gui.refresh_ui_state()
        self.review.changed()

    def apply(self):
        if self.job is not None or not self.dialog.model.checked:
            return
        if self.workflow_busy() or not self.unchanged():
            self.dialog.status.setText(t("Subtitles or context changed. Close this window and select the cues again."))
            return
        selected = [cue for cue in self.cues if cue["id"] in self.dialog.model.checked]
        roles = {cue["role"] for cue in selected}
        before = self.capture(roles)
        if "primary" in roles:
            # Persist the currently visible split cues as authored cues. This
            # preserves their displayed timing, including single-line mode.
            rows = deepcopy(self.gui.get_active_segments())
            setattr(self.gui, self.primary_bank(), rows)
            self.gui._single_line_split_cache = None
        secondary = deepcopy(self.gui.subtitle_presentation_controller.cfg.get("secondary_segments", []))
        dirty_groups = set()
        for cue in selected:
            row = rows[cue["index"]] if cue["role"] == "primary" else secondary[cue["index"]]
            row["text"] = self.dialog.model.proposals[cue["id"]]
            for alias in ("subtitle_vi", "final_text"):
                if alias in row:
                    row[alias] = row["text"]
            if "manual_highlights" in row:
                row["manual_highlights"] = [value for value in row["manual_highlights"] if value.casefold() in row["text"].casefold()]
            if cue["role"] == "primary":
                row["tts_text"] = row["text"]
                row.pop("dubbing_vi", None)
                if self.primary_bank() == "current_segments":
                    row["original_text"] = row["text"]
                if row.get("tts_group_id"):
                    dirty_groups.add(row["tts_group_id"])
        if "primary" in roles:
            selected_indices = {cue["index"] for cue in selected if cue["role"] == "primary"}
            for index, row in enumerate(rows):
                if index in selected_indices or row.get("tts_group_id") in dirty_groups:
                    row.update(_tts_dirty=True, voice_edited=False)
                    row.pop("_wav_path", None)
                    row.pop("pre_speed_ratio", None)
                    if isinstance(row.get("metadata"), dict):
                        row["metadata"].pop("_wav_path", None)
        if "secondary" in roles:
            self.gui.subtitle_presentation_controller.cfg["secondary_segments"] = secondary
        self.refresh(roles)
        self.gui._push_timeline_undo_entry(dict(type="review_shorten", root=self.root, roles=sorted(roles),
                                               before=before, after=self.capture(roles)))
        self.gui.log(f"[Subtitle Shortening] Applied cues={len(selected)}")
        self.dialog.accept()
        self.review.restart_after_edit()

    def apply_history(self, entry, *, use_after):
        if self.workflow_busy():
            self.review.message = t("Pause playback and wait for the current workflow to finish before shortening subtitles.")
            self.review.render_state()
            return False
        expected = entry["before" if use_after else "after"]
        if entry["root"] != self.review.project_root() or self.history_key(self.capture(entry["roles"])) != self.history_key(expected):
            self.review.message = t("Subtitles changed after shortening. Undo/Redo was not applied to avoid overwriting edits.")
            self.review.render_state()
            return False
        state = deepcopy(entry["after" if use_after else "before"])
        if "primary" in state:
            setattr(self.gui, state["bank"], state["primary"])
            self.gui._single_line_split_cache = state["split"]
        if "secondary" in state:
            self.gui.subtitle_presentation_controller.cfg["secondary_segments"] = state["secondary"]
        self.refresh(entry["roles"])
        self.review.restart_after_edit()
        return True

    @staticmethod
    def history_key(state):
        state = deepcopy(state)
        # Merely selecting/previewing a cue can fill these read-through caches.
        # Content, timing, dirty flags and generated file paths remain guarded.
        for key in ("primary", "secondary", "split"):
            for row in state.get(key) or []:
                row.pop("_audio_end", None)
                row.pop("pre_speed_ratio", None)
        return state
