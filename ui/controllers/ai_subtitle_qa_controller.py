"""Run an optional AI content QA over primary subtitles and apply undoable fixes."""
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
from threading import Event
from uuid import uuid4

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal, Slot

from app.services.project_service import ProjectService
from app.services.result_review import cue_key
from app.subtitle_speakers import speaker_of
from i18n import current_language, t
try:
    from translation.orchestrator import TRANSLATION_ONLY_PROVIDERS, resolve_analysis_provider
except ImportError:
    from app.translation.orchestrator import TRANSLATION_ONLY_PROVIDERS, resolve_analysis_provider
from ui.widgets.ai_subtitle_qa_dialog import AiSubtitleQaDialog


class _Signals(QObject):
    progress = Signal(str, int, int)
    batch_ready = Signal(str, object, object)
    completed = Signal(str, object, str)
    status_message = Signal(str, str)
    context_ready = Signal(str, str)


class AiQaJob(QRunnable):
    def __init__(self, source, provider, *, analyze_context=False, context_segments=None):
        super().__init__()
        self.source, self.provider = deepcopy(source), provider
        self.analyze_context = bool(analyze_context)
        self.context_segments = deepcopy(context_segments) if context_segments else []
        self.token = uuid4().hex
        self.canceled = Event()
        self.signals = _Signals()

    def run(self):
        result, error = None, ""
        try:
            from translation import TranslationOrchestrator
            orch = TranslationOrchestrator()
            if self.analyze_context and not self.source.get("context") and self.context_segments:
                if self.canceled.is_set():
                    raise InterruptedError()
                self.signals.status_message.emit(
                    self.token, t("Analyzing dialogue context & addressing rules...")
                )
                extracted = orch.extract_dialogue_context(
                    segments=self.context_segments,
                    src_lang=self.source.get("source_language") or "zh-Hans",
                    target_lang=self.source.get("target_language") or "vi",
                    override_provider=self.provider,
                )
                if self.canceled.is_set():
                    raise InterruptedError()
                extracted = str(extracted or "").strip()
                if extracted:
                    self.source["context"] = extracted
                    self.signals.context_ready.emit(self.token, extracted)
            result = orch.audit_subtitles(
                self.source, override_provider=self.provider,
                progress=lambda _phase, done, total: self.signals.progress.emit(self.token, done, total),
                batch_callback=lambda findings, processed: self.signals.batch_ready.emit(
                    self.token, findings, processed),
                is_canceled=self.canceled.is_set)
        except InterruptedError:
            error = "canceled"
        except Exception as exc:
            error = str(exc)
        self.signals.completed.emit(self.token, result, error)


class AiSubtitleQaController(QObject):
    def __init__(self, review):
        super().__init__(review)
        self.review, self.gui = review, review.gui
        self.dialog, self.job = None, None
        self.root, self.cues, self.context = "", [], ""
        self.cues_by_id = {}
        self.findings, self.retained, self.processed_ids = [], [], set()
        self.config = ()
        self.source_language, self.target_language = "", ""
        self.provider, self.fingerprint_value = "", ""
        self.progress_offset = 0

    def primary_bank(self):
        return "current_translated_segments" if self.gui.current_translated_segments else "current_segments"

    def selected_provider(self):
        return resolve_analysis_provider(settings=self.gui.settings)

    def configuration(self):
        gui = self.gui
        translated = bool(gui.current_translated_segments)
        source_language = str(gui.get_source_language_code() or "")
        target_language = str(gui.get_target_language_code() or "") if translated else source_language
        return (self.primary_bank(), source_language, target_language)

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
            except RuntimeError:
                continue
        return False

    @staticmethod
    def _seconds(value):
        try:
            return float(value or 0.0)
        except (TypeError, ValueError):
            return 0.0

    @staticmethod
    def _row_has_generated_tts(row) -> bool:
        if not isinstance(row, dict):
            return False
        if str(row.get("_wav_path") or "").strip():
            return True
        meta = row.get("metadata")
        if isinstance(meta, dict) and str(meta.get("_wav_path") or "").strip():
            return True
        try:
            if float(row.get("_audio_end", 0.0) or 0.0) > 0.0:
                return True
        except (TypeError, ValueError):
            pass
        return False

    def _has_generated_tts(self, rows=None, row=None) -> bool:
        if self._row_has_generated_tts(row):
            return True
        voice_path = str(getattr(self.gui, "last_voice_vi_path", "") or "").strip()
        if voice_path and os.path.exists(voice_path):
            return True
        for item in (rows or ()):
            if self._row_has_generated_tts(item):
                return True
        return False

    def collect_cues(self):
        gui = self.gui
        translated_rows = gui.current_translated_segments or gui.current_segments or []
        original_rows = gui.current_segments or []
        cues = []
        for index, row in enumerate(translated_rows):
            if not isinstance(row, dict):
                continue
            original_row = original_rows[index] if index < len(original_rows) and isinstance(original_rows[index], dict) else {}
            cues.append(dict(
                id=f"cue:{index}", index=index, key=cue_key(row),
                start=self._seconds(row.get("start")), end=self._seconds(row.get("end")),
                speaker=speaker_of(row),
                original=str(original_row.get("text", "") or ""),
                translated=str(row.get("text", "") or ""),
            ))
        return cues

    @staticmethod
    def compute_fingerprint(cues, context, source_language, target_language, mode=""):
        payload = {
            "cues": [{key: cue.get(key, "") for key in (
                "id", "index", "start", "end", "speaker", "original", "translated")} for cue in cues],
            "context": context,
            "source_language": source_language,
            "target_language": target_language,
        }
        if mode:
            payload["mode"] = mode
        encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
        return hashlib.sha256(encoded).hexdigest()

    def cache_path(self):
        return Path(self.root) / "analysis/ai_subtitle_qa.json"

    def load_cache(self, fingerprint):
        if not self.root or not fingerprint:
            return None
        try:
            saved = json.loads(self.cache_path().read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError):
            return None
        if not isinstance(saved, dict) or saved.get("fingerprint") != fingerprint:
            return None
        raw_findings = saved.get("findings")
        if not isinstance(raw_findings, list):
            return None
        findings = [finding for finding in raw_findings
                    if isinstance(finding, dict) and finding.get("id") in self.cues_by_id]
        raw_processed = saved.get("processed_ids")
        if isinstance(raw_processed, list):
            processed = {str(value) for value in raw_processed if str(value) in self.cues_by_id}
        elif saved.get("complete"):
            processed = set(self.cues_by_id)
        else:
            processed = set()
        return findings, processed, bool(saved.get("complete"))

    def save_cache(self, complete):
        if not self.root or not self.fingerprint_value:
            return
        payload = dict(fingerprint=self.fingerprint_value, findings=list(self.findings),
                       processed_ids=sorted(self.processed_ids), complete=bool(complete))
        path = self.cache_path()
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            writer = getattr(getattr(self.gui, "project_service", None), "_write_json_atomically", None)
            if callable(writer):
                writer(str(path), payload)
            else:
                path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        except OSError as exc:
            try:
                self.gui.log(f"[AI Subtitle QA] Could not cache result: {exc}")
            except Exception:
                pass

    def clear_cache(self):
        if not self.root:
            return
        try:
            self.cache_path().unlink(missing_ok=True)
        except OSError:
            pass

    def open(self, *, transcript_only: bool = False):
        if self.job is not None and self.dialog is not None:
            self.dialog.show()
            self.dialog.raise_()
            return
        root = self.review.project_root()
        cues = self.collect_cues()
        if not root or not cues:
            self.review.message = t("Select subtitles before running AI content check.")
            self.review.render_state()
            return
        self.clear()
        self.root = root
        self.cues = cues
        self.cues_by_id = {cue["id"]: cue for cue in cues}
        self.context = ProjectService.load_dialogue_context(root)
        self.config = self.configuration()
        _, self.source_language, self.target_language = self.config
        self.provider = self.selected_provider()
        transcript_only = bool(transcript_only)
        mode = "transcript_only" if transcript_only else ""
        self.fingerprint_value = self.compute_fingerprint(
            self.cues, self.context, self.source_language, self.target_language, mode=mode)
        self.dialog = AiSubtitleQaDialog(self, cues, self.provider, transcript_only=transcript_only)
        self.dialog.set_context_status(bool(self.context))
        if transcript_only:
            self.dialog.set_transcript_only_mode(True)
        cached = self.load_cache(self.fingerprint_value)
        if cached is not None:
            findings, processed, complete = cached
            self.findings, self.processed_ids = findings, processed
            self.dialog.model.set_findings(findings)
            if findings:
                self.dialog.status.setText(t("Found {count} potential issues. Review and check the fixes you want to apply.",
                                              count=len(findings)))
            elif complete:
                self.dialog.status.setText(t("No content issues found by AI."))
            self._update_run_button()
        self.dialog.show()
        self.dialog.raise_()

    def unchanged(self):
        if self.root != self.review.project_root() or self.config != self.configuration():
            return False
        if self.context != ProjectService.load_dialogue_context(self.root):
            return False
        return self.collect_cues() == self.cues

    def run_check(self):
        if self.job is not None or self.dialog is None:
            return
        self.provider = self.selected_provider()
        self.dialog.set_provider(self.provider)
        if self.workflow_busy():
            self.dialog.status.setText(
                t("Pause playback and wait for the current workflow to finish before running AI content check."))
            return
        if self.provider in TRANSLATION_ONLY_PROVIDERS:
            self.dialog.status.setText(t("Select an AI provider in Settings to run AI content check."))
            return
        check_translation = self.dialog.check_translation_cb.isChecked()
        check_transcript = self.dialog.check_transcript_cb.isChecked()
        if not check_translation and not check_transcript:
            self.dialog.status.setText(t("Select at least one check option above."))
            return
        transcript_only = bool(check_transcript and not check_translation)
        self.dialog.model.set_transcript_only(transcript_only)
        mode = "transcript_only" if transcript_only else ""
        self.fingerprint_value = self.compute_fingerprint(
            self.cues, self.context, self.source_language, self.target_language, mode=mode)
        if not self.unchanged():
            self.dialog.status.setText(
                t("Subtitles or context changed. Close this window and select the cues again."))
            return
        pending = [cue for cue in self.cues if cue["id"] not in self.processed_ids]
        continuing = bool(self.processed_ids and pending)
        if not continuing:
            pending = list(self.cues)
            self.processed_ids = set()
            self.findings = []
        self.retained = [finding for finding in self.findings
                         if finding.get("id") in self.processed_ids]
        self.findings = list(self.retained)
        if not continuing:
            self.dialog.model.set_findings([])
        self.progress_offset = len(self.processed_ids)
        analyze_context = bool(not self.context and self.dialog.analyze_context_cb.isChecked())
        context_segments = [
            dict(
                start=cue["start"],
                end=cue["end"],
                text=(cue["original"] or cue["translated"]),
                speaker=cue["speaker"],
            )
            for cue in self.cues
        ] if analyze_context else None
        self.dialog.set_busy(True)
        if analyze_context:
            self.dialog.status.setText(t("Analyzing dialogue context & addressing rules..."))
            self.dialog.progress.setRange(0, 0)
        else:
            self.dialog.progress.setRange(0, 100)
            self.dialog.status.setText(t("Checking subtitles with AI: {done}/{total}",
                                         done=self.progress_offset, total=len(self.cues)))
            self.dialog.progress.setValue(round(self.progress_offset / max(1, len(self.cues)) * 100))
        source = dict(
            cues=[dict(id=cue["id"], index=cue["index"], start=cue["start"], end=cue["end"],
                       speaker=cue["speaker"], original=cue["original"], translated=cue["translated"])
                  for cue in pending],
            context=self.context,
            source_language=self.source_language,
            target_language=self.target_language,
            check_translation=check_translation,
            check_transcript=check_transcript,
            ui_language=current_language(),
        )
        self.job = AiQaJob(
            source, self.provider,
            analyze_context=analyze_context, context_segments=context_segments)
        self.job.signals.progress.connect(self.on_progress)
        self.job.signals.batch_ready.connect(self.on_batch_ready)
        self.job.signals.completed.connect(self.finished)
        self.job.signals.status_message.connect(self.on_status_message)
        self.job.signals.context_ready.connect(self.on_context_ready)
        self.gui.log(f"[AI Subtitle QA] Start provider={self.provider} cues={len(pending)} retained={self.progress_offset}")
        QThreadPool.globalInstance().start(self.job)

    @Slot(str, int, int)
    def on_progress(self, token, done, total):
        if self.job is None or token != self.job.token or self.dialog is None:
            return
        if self.dialog.progress.maximum() == 0:
            self.dialog.progress.setRange(0, 100)
        completed = self.progress_offset + done
        total_cues = len(self.cues)
        self.dialog.progress.setValue(round(completed / max(1, total_cues) * 100))
        self.dialog.status.setText(t("Checking subtitles with AI: {done}/{total}",
                                     done=completed, total=total_cues))

    @Slot(str, str)
    def on_status_message(self, token, text):
        if self.job is None or token != self.job.token or self.dialog is None:
            return
        self.dialog.status.setText(str(text or ""))

    @Slot(str, str)
    def on_context_ready(self, token, context_text):
        if (self.job is None or token != self.job.token or self.job.canceled.is_set()
                or self.root != self.review.project_root() or not self.unchanged()):
            return
        context_text = str(context_text or "").strip()
        if not context_text:
            return
        ProjectService.save_dialogue_context(self.root, context_text)
        self.context = context_text
        mode = "transcript_only" if (
            self.dialog is not None and self.dialog.is_transcript_only_mode()
        ) else ""
        self.fingerprint_value = self.compute_fingerprint(
            self.cues, self.context, self.source_language, self.target_language, mode=mode
        )
        if self.dialog is not None:
            self.dialog.set_context_status(True)
        refresh_btn = getattr(self.gui, "refresh_saved_dialogue_context_button", None)
        if callable(refresh_btn):
            try:
                refresh_btn()
            except Exception:
                pass

    def merge_findings(self, new_findings):
        merged = {finding.get("id"): finding for finding in self.retained
                  if isinstance(finding, dict)}
        for finding in new_findings or []:
            if isinstance(finding, dict) and finding.get("id") in self.cues_by_id:
                merged[finding.get("id")] = finding
        def order(finding):
            try:
                return int(finding.get("index", 0))
            except (TypeError, ValueError):
                return 0
        self.findings = sorted(merged.values(), key=order)

    @Slot(str, object, object)
    def on_batch_ready(self, token, findings, processed):
        if (self.job is None or token != self.job.token or self.job.canceled.is_set()
                or self.root != self.review.project_root() or not self.unchanged()):
            return
        if isinstance(processed, (list, tuple, set)):
            self.processed_ids.update(str(value) for value in processed
                                      if str(value) in self.cues_by_id)
        self.merge_findings(findings)
        if self.dialog is not None:
            self.dialog.model.set_findings(self.findings)
        self.save_cache(complete=False)

    @Slot(str, object, str)
    def finished(self, token, result, error):
        if self.job is None or token != self.job.token:
            return
        canceled = self.job.canceled.is_set() or error == "canceled"
        self.job = None
        if self.root != self.review.project_root():
            return
        if self.dialog is not None:
            self.dialog.progress.setRange(0, 100)
            self.dialog.set_busy(False)
        complete = False
        if canceled:
            if self.dialog is not None:
                self.dialog.status.setText(t("AI check canceled. Subtitles were not changed."))
            if self.processed_ids:
                self.save_cache(complete=False)
        elif error:
            if self.processed_ids:
                self.save_cache(complete=False)
            if self.dialog is not None:
                if self.findings:
                    self.dialog.status.setText(
                        t("Found {count} potential issues. Completed results were kept; retry the remaining cues. Error: {error}",
                          count=len(self.findings), error=error))
                else:
                    self.dialog.status.setText(t("Could not check subtitles with AI: {error}", error=error))
            self.gui.log(f"[AI Subtitle QA] Failed provider={self.provider} error={error}")
        elif not self.unchanged():
            if self.dialog is not None:
                self.dialog.status.setText(
                    t("Subtitles or context changed. Close this window and select the cues again."))
        else:
            if isinstance(result, list):
                self.merge_findings(result)
            self.processed_ids.update(cue["id"] for cue in self.cues)
            if self.dialog is not None:
                self.dialog.model.set_findings(self.findings)
            self.save_cache(complete=True)
            complete = True
            if self.dialog is not None:
                if self.findings:
                    self.dialog.status.setText(
                        t("Found {count} potential issues. Review and check the fixes you want to apply.",
                          count=len(self.findings)))
                else:
                    self.dialog.status.setText(t("No content issues found by AI."))
            self.gui.log(f"[AI Subtitle QA] Ready findings={len(self.findings)} cues={len(self.cues)}")
        self._update_run_button()
        if self.dialog is not None:
            self.dialog.update_actions()

    def _update_run_button(self):
        if self.dialog is None:
            return
        remaining = len(self.cues) - len(self.processed_ids)
        if self.processed_ids and remaining > 0:
            self.dialog.run_btn.setText(t("Retry remaining ({count})", count=remaining))
        else:
            self.dialog.run_btn.setText(t("Run AI check"))

    def navigate_to_finding(self, finding):
        cue = self.cues_by_id.get(finding.get("id"))
        if cue is None:
            cue = next((item for item in self.cues if item["index"] == finding.get("index")), None)
        if cue is None:
            return
        self.review.navigate({"target": {
            "kind": "primary",
            "index": finding.get("index", cue.get("index", 0)),
            "key": cue.get("key", ""),
            "start": cue["start"],
        }})

    def apply(self):
        if self.dialog is None or self.job is not None or self.dialog.model.busy:
            return
        if not self.unchanged():
            self.dialog.status.setText(
                t("Subtitles or context changed. Close this window and select the cues again."))
            return
        if self.workflow_busy():
            self.dialog.status.setText(
                t("Pause playback and wait for the current workflow to finish before running AI content check."))
            return
        model = self.dialog.model
        if not model.checked:
            return
        locked_check = getattr(self.gui, "_is_segment_locked", None)

        def _is_locked(index: int, row: dict | None = None) -> bool:
            if isinstance(row, dict) and bool(row.get("locked", False)):
                return True
            rows = getattr(self.gui, "current_translated_segments", None) or getattr(
                self.gui, "current_segments", None
            ) or []
            if 0 <= int(index) < len(rows) and isinstance(rows[int(index)], dict):
                if bool(rows[int(index)].get("locked", False)):
                    return True
            if callable(locked_check):
                try:
                    return bool(locked_check(index))
                except Exception:
                    return False
            return False

        if bool(self.dialog.is_transcript_only_mode()):
            self._apply_transcript_only(model, _is_locked)
            return

        findings_by_id = {item.get("id"): item for item in model.findings}
        selected = []
        for cue_id in list(model.checked):
            finding = findings_by_id.get(cue_id)
            cue = self.cues_by_id.get(cue_id)
            if finding is None or cue is None:
                continue
            if _is_locked(int(cue.get("index", -1))):
                continue
            text = model.effective_suggestion(finding).strip()
            if not text or text == model.current_text(cue_id).strip():
                continue
            selected.append((cue, text))
        if not selected:
            if model.checked:
                self.dialog.status.setText(t("This subtitle cue is locked."))
            return
        before = self.review.shortening.capture({"primary"})
        bank = self.primary_bank()
        active_rows = self.gui.get_active_segments()
        has_tts = self._has_generated_tts(rows=active_rows)
        rows = list(active_rows)
        setattr(self.gui, bank, rows)
        self.gui._single_line_split_cache = None
        dirty_groups = set()
        selected_indices = set()
        copied_indices = set()

        for cue, text in selected:
            index = cue["index"]
            if not 0 <= index < len(rows):
                continue
            row = rows[index]
            if _is_locked(index, row):
                continue
            if index not in copied_indices:
                rows[index] = deepcopy(row)
                copied_indices.add(index)
                row = rows[index]
            selected_indices.add(index)
            row["text"] = text
            for alias in ("subtitle_vi", "final_text"):
                if alias in row:
                    row[alias] = text
            if "manual_highlights" in row:
                row["manual_highlights"] = [value for value in row["manual_highlights"]
                                            if str(value).casefold() in text.casefold()]
            row["tts_text"] = text
            row.pop("dubbing_vi", None)
            if bank == "current_segments":
                row["original_text"] = text
            if row.get("tts_group_id"):
                dirty_groups.add(row["tts_group_id"])
        for index, row in enumerate(rows):
            if (index in selected_indices or row.get("tts_group_id") in dirty_groups) and not _is_locked(index, row):
                if index not in copied_indices:
                    rows[index] = deepcopy(row)
                    copied_indices.add(index)
                    row = rows[index]
                if has_tts:
                    row.update(_tts_dirty=True, voice_edited=False)
                else:
                    row.pop("_tts_dirty", None)
                row.pop("_wav_path", None)
                row.pop("pre_speed_ratio", None)
                if isinstance(row.get("metadata"), dict):
                    row["metadata"].pop("_wav_path", None)
        self.clear_cache()
        self.dialog.accept()
        self.review.shortening.refresh({"primary"})
        after = self.review.shortening.capture({"primary"})
        self.gui._push_timeline_undo_entry(
            dict(type="ai_subtitle_qa", root=self.root, before=before, after=after))
        self.gui.log(f"[AI Subtitle QA] Applied cues={len(selected_indices)}")
        self.review.restart_after_edit()

    def _rewrite_original_srt(self):
        srt_path = str(getattr(self.gui, "last_original_srt_path", "") or "")
        segments = getattr(self.gui, "current_segments", None) or []
        if not srt_path or not segments:
            return
        try:
            try:
                from subtitle_builder import generate_srt
            except ImportError:
                from app.subtitle_builder import generate_srt
            generate_srt(segments, srt_path)
        except Exception as exc:
            try:
                self.gui.log(f"[AI Subtitle QA] Could not rewrite original SRT: {exc}")
            except Exception:
                pass

    def _apply_transcript_only(self, model, _is_locked):
        orig_bank = getattr(self.gui, "current_segments", None) or []
        trans_bank = getattr(self.gui, "current_translated_segments", None) or []
        findings_by_id = {item.get("id"): item for item in model.findings}
        selected = []
        for cue_id in list(model.checked):
            finding = findings_by_id.get(cue_id)
            cue = self.cues_by_id.get(cue_id)
            if finding is None or cue is None:
                continue
            index = int(cue.get("index", -1))
            orig_row = orig_bank[index] if 0 <= index < len(orig_bank) else None
            trans_row = trans_bank[index] if 0 <= index < len(trans_bank) else None
            if _is_locked(index, orig_row) or _is_locked(index, trans_row):
                continue
            text = model.effective_suggestion(finding).strip()
            if not text or text == model.current_text(cue_id).strip():
                continue
            selected.append((cue, text))
        if not selected:
            if model.checked:
                self.dialog.status.setText(t("This subtitle cue is locked."))
            return
        before = self.review.shortening.capture({"primary"})
        original_before = (
            before["primary"]
            if before.get("bank") == "current_segments"
            else deepcopy(orig_bank)
        )
        has_tts = self._has_generated_tts(rows=trans_bank or orig_bank)
        orig_rows = list(orig_bank)
        trans_rows = list(trans_bank) if trans_bank else []
        dirty_groups = set()
        selected_indices = set()
        copied_orig = set()
        copied_trans = set()

        for cue, text in selected:
            index = cue["index"]
            if 0 <= index < len(orig_rows) and not _is_locked(index, orig_rows[index]):
                if index not in copied_orig:
                    orig_rows[index] = deepcopy(orig_rows[index])
                    copied_orig.add(index)
                orig_rows[index]["text"] = text
                orig_rows[index]["original_text"] = text
                selected_indices.add(index)
            if trans_rows and 0 <= index < len(trans_rows):
                trow = trans_rows[index]
                if not _is_locked(index, trow):
                    if index not in copied_trans:
                        trans_rows[index] = deepcopy(trow)
                        copied_trans.add(index)
                        trow = trans_rows[index]
                    trow["original_text"] = text
                    prev_orig = str(cue.get("original") or "").strip()
                    prev_trans = str(trow.get("text") or "").strip()
                    if not prev_trans or prev_trans == prev_orig:
                        trow["text"] = text
                        for alias in ("subtitle_vi", "final_text"):
                            if alias in trow:
                                trow[alias] = text
                        trow["tts_text"] = text
                        trow.pop("dubbing_vi", None)
                        if trow.get("tts_group_id"):
                            dirty_groups.add(trow["tts_group_id"])
                        if has_tts:
                            trow.update(_tts_dirty=True, voice_edited=False)
                        else:
                            trow.pop("_tts_dirty", None)
                        trow.pop("_wav_path", None)
                        trow.pop("pre_speed_ratio", None)
                        if isinstance(trow.get("metadata"), dict):
                            trow["metadata"].pop("_wav_path", None)
        for index, trow in enumerate(trans_rows):
            if not isinstance(trow, dict):
                continue
            if trow.get("tts_group_id") in dirty_groups and not _is_locked(index, trow):
                if index not in copied_trans:
                    trans_rows[index] = deepcopy(trow)
                    copied_trans.add(index)
                    trow = trans_rows[index]
                if has_tts:
                    trow.update(_tts_dirty=True, voice_edited=False)
                else:
                    trow.pop("_tts_dirty", None)
                trow.pop("_wav_path", None)
                trow.pop("pre_speed_ratio", None)
                if isinstance(trow.get("metadata"), dict):
                    trow["metadata"].pop("_wav_path", None)
        self.gui.current_segments = orig_rows
        if trans_rows:
            self.gui.current_translated_segments = trans_rows
        self.gui._single_line_split_cache = None
        self.clear_cache()
        self.dialog.accept()
        self._rewrite_original_srt()
        self.review.shortening.refresh({"primary"})
        after = self.review.shortening.capture({"primary"})
        original_after = (
            after["primary"]
            if after.get("bank") == "current_segments"
            else deepcopy(getattr(self.gui, "current_segments", None))
        )
        self.gui._push_timeline_undo_entry(
            dict(type="ai_subtitle_qa", root=self.root, before=before, after=after,
                 transcript_only=True, original_before=original_before, original_after=original_after))
        self.gui.log(f"[AI Subtitle QA] Applied transcript fixes cues={len(selected_indices)}")
        self.review.restart_after_edit()

    def apply_history(self, entry, *, use_after):
        if self.job is not None or self.workflow_busy():
            self.review.message = t(
                "Pause playback and wait for the current workflow to finish before running AI content check.")
            self.review.render_state()
            return False
        expected = entry["before" if use_after else "after"]
        state_matches = (
            entry.get("root") == self.review.project_root()
            and self.history_key(self.review.shortening.capture({"primary"})) == self.history_key(expected)
        )
        if state_matches and entry.get("transcript_only"):
            expected_orig = entry.get("original_before" if use_after else "original_after")
            current_orig = getattr(self.gui, "current_segments", None) or []
            state_matches = (
                self.history_key({"primary": current_orig})
                == self.history_key({"primary": expected_orig or []})
            )
        if not state_matches:
            self.review.message = t(
                "Subtitles changed after AI content check. Undo/Redo was not applied to avoid overwriting edits.")
            self.review.render_state()
            return False
        state = deepcopy(entry["after" if use_after else "before"])
        setattr(self.gui, state["bank"], state["primary"])
        self.gui._single_line_split_cache = state["split"]
        if entry.get("transcript_only"):
            self.gui.current_segments = deepcopy(
                entry.get("original_after" if use_after else "original_before")
            )
            self._rewrite_original_srt()
        self.review.shortening.refresh({"primary"})
        self.review.restart_after_edit()
        return True

    @staticmethod
    def history_key(state):
        state = deepcopy(state)
        for key in ("primary", "secondary", "split"):
            for row in state.get(key) or []:
                row.pop("_audio_end", None)
                row.pop("pre_speed_ratio", None)
        return state

    def cancel(self):
        if self.job is not None:
            self.job.canceled.set()
            if self.dialog is not None:
                self.dialog.status.setText(
                    t("Canceling AI check… The pending reply will be discarded."))
                self.dialog.cancel_btn.setEnabled(False)

    def clear(self):
        self.cancel()
        self.job = None
        if self.dialog is not None:
            self.dialog.close()
            self.dialog.deleteLater()
            self.dialog = None
        self.root, self.cues, self.context = "", [], ""
        self.cues_by_id = {}
        self.findings, self.retained, self.processed_ids = [], [], set()
        self.config = ()
        self.source_language, self.target_language = "", ""
        self.fingerprint_value = ""
        self.progress_offset = 0
