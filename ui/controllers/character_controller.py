from copy import deepcopy
from html import escape
import os
from pathlib import Path

from PySide6.QtCore import QObject, QThread, Signal, Qt
from PySide6.QtWidgets import QApplication, QCheckBox, QComboBox, QHBoxLayout, QLabel, QMainWindow, QMessageBox, QPushButton, QVBoxLayout, QWidget

from i18n import t, qt_label
try:
    from translation.orchestrator import TRANSLATION_ONLY_PROVIDERS, resolve_analysis_provider
except ImportError:
    from app.translation.orchestrator import TRANSLATION_ONLY_PROVIDERS, resolve_analysis_provider
from services.character_workspace import analyze_characters, cue_key, load_workspace, save_workspace, speaker_of, with_speakers
from services.project_service import ProjectService
from widgets.translation_progress_dialog import TranslationProgressDialog


class CharacterAnalysisWorker(QThread):
    progress = Signal(str, int, int)
    completed = Signal(object, object, str)

    def __init__(self, cues, video, audio, speakers, context, source_lang, target_lang, provider, parent,
                 *, diarization_mode="", multi_speaker=False, project_root=""):
        super().__init__(parent)
        self.cues = deepcopy(cues)
        self.video, self.audio = video, audio
        self.speakers, self.context = speakers, context
        self.source_lang, self.target_lang, self.provider = source_lang, target_lang, provider
        from services.speaker_diarization_service import SpeakerDiarizationService
        self.diarization_mode = SpeakerDiarizationService.normalize_mode(
            diarization_mode, multi_speaker=multi_speaker
        )
        self.multi_speaker = self.diarization_mode == "multi"
        self.project_root = str(project_root or "")

    def run(self):
        data = None
        turns = []
        try:
            from services.speaker_diarization_service import SpeakerDiarizationService
            from workflows.prepare_workflow import PrepareWorkflow
            from engines.ffmpeg_adapter import FFmpegAdapter

            if self.speakers:
                self.progress.emit(t("Detecting speakers"), 0, 1)
                audio = self.audio
                audio_path = Path(audio)
                if not audio_path.is_file() or (audio_path.stat().st_size == 0 and bool(self.video)):
                    if self.video and Path(self.video).is_file():
                        try:
                            from video_processor import _has_audio_stream
                        except ImportError:
                            from app.video_processor import _has_audio_stream
                        if not _has_audio_stream(self.video):
                            raise RuntimeError(t("The source video has no audio track for speaker detection. Assign speaker labels manually instead."))
                    audio_path.parent.mkdir(parents=True, exist_ok=True)
                    ok = FFmpegAdapter().extract_audio(self.video, audio)
                    if not ok or not (audio_path.is_file() and audio_path.stat().st_size > 0):
                        raise RuntimeError(t("Audio extraction failed."))
                if self.diarization_mode == "standard":
                    turns = SpeakerDiarizationService().diarize(audio)
                else:
                    turns = SpeakerDiarizationService().diarize(
                        audio,
                        progress_callback=lambda done, total: self.progress.emit(t("Detecting speakers"), done, total),
                        mode=self.diarization_mode,
                        project_root=self.project_root,
                        is_canceled=self.isInterruptionRequested,
                    )
                self.cues = PrepareWorkflow._apply_speaker_labels(self.cues, turns, clear_unmatched=True)
                self.progress.emit(t("Detecting speakers"), 1, 1)
            if self.isInterruptionRequested():
                raise InterruptedError(t("Canceled"))
            if self.context:
                data = analyze_characters(
                    self.cues, self.source_lang, self.target_lang, self.provider,
                    self.progress.emit, self.isInterruptionRequested,
                )
            self.completed.emit({"workspace": data, "turns": turns}, self.cues, "")
        except Exception as exc:
            self.completed.emit({"workspace": None, "turns": turns} if turns else None, self.cues, str(exc))


class CharacterController(QObject):
    def __init__(self, gui):
        super().__init__(gui)
        self.gui = gui
        self.busy = False
        self.dialog = None
        self.loaded_root = None

    def build_panel(self):
        panel = QWidget()
        layout = QVBoxLayout(panel)
        self.gui.speaker_diarization_cb = QCheckBox(t("Speaker detection"))
        self.gui.speaker_diarization_cb.setChecked(False)
        self.gui.speaker_diarization_cb.toggled.connect(self.options_changed)
        layout.addWidget(self.gui.speaker_diarization_cb)
        mode_row = QVBoxLayout()
        mode_row.setContentsMargins(18, 0, 0, 0)
        mode_row.setSpacing(3)
        self.diarization_mode_label = QLabel(t("Mode:"))
        self.gui.speaker_diarization_mode_combo = QComboBox()
        combo = self.gui.speaker_diarization_mode_combo
        combo.addItem(t("Standard (≤4 speakers, fast)"), "standard")
        combo.addItem(t("Many speakers (>4 speakers)"), "multi")
        combo.addItem(t("2 voices: Male / Female"), "gender_2")
        combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        combo.setMinimumContentsLength(10)
        for index in range(combo.count()):
            combo.setItemData(index, combo.itemText(index), Qt.ToolTipRole)
        combo.currentIndexChanged.connect(self._sync_diarization_mode_tooltip)
        combo.currentIndexChanged.connect(self.options_changed)
        self._sync_diarization_mode_tooltip()
        mode_row.addWidget(self.diarization_mode_label)
        mode_row.addWidget(combo)
        layout.addLayout(mode_row)
        self.gui.character_context_cb = QCheckBox(qt_label("Context & addressing analysis"))
        self.gui.character_context_cb.setChecked(False)
        self.gui.character_context_cb.toggled.connect(self.options_changed)
        layout.addWidget(self.gui.character_context_cb)
        analysis_hint = QLabel(t("These options run only when you click Analyze. The main workflow reuses saved results without running a new analysis."))
        analysis_hint.setWordWrap(True)
        analysis_hint.setObjectName("helperLabel")
        layout.addWidget(analysis_hint)
        self.prerequisite_hint = QLabel(t("Create or import a transcript first."))
        self.prerequisite_hint.setObjectName("helperLabel")
        self.prerequisite_hint.setWordWrap(True)
        layout.addWidget(self.prerequisite_hint)
        self.run_button = QPushButton(t("Analyze"))
        self.run_button.clicked.connect(self.run)
        layout.addWidget(self.run_button)
        self.summary = QLabel()
        self.summary.setTextFormat(Qt.RichText)
        self.summary.setWordWrap(True)
        layout.addWidget(self.summary)
        self.open_button = QPushButton(qt_label("Review & edit"))
        self.open_button.clicked.connect(self.open_editor)
        layout.addWidget(self.open_button)
        self.series_button = QPushButton(t("Series memory"))
        self.series_button.clicked.connect(self.open_series_memory)
        layout.addWidget(self.series_button)
        layout.addStretch()
        self.refresh()
        return panel

    def root(self):
        state = getattr(self.gui, "current_project_state", None)
        return str(getattr(state, "project_root", "") or "")

    def workspace(self):
        return load_workspace(self.root()) if self.root() else {"profiles": {}, "context": "", "stale": False}

    def transcript_ready(self):
        return any(str(cue.get("original_text") or cue.get("text") or "").strip()
                   for cue in getattr(self.gui, "current_segments", None) or [])

    def processing_running(self):
        for name in ("prepare_workflow_thread", "translation_thread", "voice_thread", "_secondary_subtitle_worker"):
            worker = getattr(self.gui, name, None)
            if isinstance(worker, QThread) and worker.isRunning():
                return True
        return False

    def busy_project_roots(self) -> set[str]:
        def _norm(path) -> str:
            return os.path.normcase(os.path.abspath(str(path))) if path else ""

        roots: set[str] = set()
        own_root = _norm(self.root())
        if own_root and (
            self.busy
            or self.processing_running()
            or getattr(self.gui, "_pipeline_active", False)
        ):
            roots.add(own_root)
        if QApplication.instance() is not None:
            thread_names = (
                "voice_thread",
                "prepare_workflow_thread",
                "export_thread",
                "transcription_thread",
                "translation_thread",
                "vocal_thread",
                "extraction_thread",
            )
            for window in QApplication.topLevelWidgets():
                if not isinstance(window, QMainWindow):
                    continue
                state = getattr(window, "current_project_state", None)
                proj_root = _norm(getattr(state, "project_root", "") or "")
                if not proj_root:
                    continue
                if getattr(window, "_pipeline_active", False) or any(
                    isinstance(worker := getattr(window, name, None), QThread) and worker.isRunning()
                    for name in thread_names
                ):
                    roots.add(proj_root)
        return roots

    def _save_project_state(self, state) -> None:
        if state is None:
            return
        project_service = getattr(self.gui, "project_service", None)
        if project_service is not None and hasattr(project_service, "save_project"):
            project_service.save_project(state)

    def _sync_open_episode_translation_ui(self, rows: list[dict], *, after_persist=None) -> None:
        if hasattr(self.gui, "_sync_segment_models_from_current_segments"):
            self.gui._sync_segment_models_from_current_segments()
        if hasattr(self.gui, "_sync_hidden_translated_text_from_segments"):
            self.gui._sync_hidden_translated_text_from_segments()
        if hasattr(self.gui, "apply_segments_to_timeline"):
            self.gui.apply_segments_to_timeline()
        if hasattr(self.gui, "_regenerate_translated_srt_from_segments"):
            self.gui._regenerate_translated_srt_from_segments()
        else:
            srt_path = str(getattr(self.gui, "last_translated_srt_path", "") or "").strip()
            if srt_path:
                from subtitle_builder import generate_srt
                generate_srt(rows, srt_path)
        if hasattr(self.gui, "persist_translation_project_data"):
            self.gui.persist_translation_project_data(
                rows, str(getattr(self.gui, "last_translated_srt_path", "") or "")
            )
        if hasattr(self.gui, "persist_current_timeline_project_data"):
            self.gui.persist_current_timeline_project_data()
        if after_persist is not None:
            after_persist()
        if hasattr(self.gui, "sync_segment_editor_rows"):
            self.gui.sync_segment_editor_rows()
        if hasattr(self.gui, "schedule_live_subtitle_preview_refresh"):
            self.gui.schedule_live_subtitle_preview_refresh()
        if hasattr(self.gui, "refresh_ui_state"):
            self.gui.refresh_ui_state()
        review = getattr(self.gui, "result_review_controller", None)
        if review is not None and hasattr(review, "changed"):
            review.changed()

    @staticmethod
    def _restore_episode_settings(state, pre_settings: dict) -> None:
        for key in (
            "voice_signature",
            "translation_signature",
            "character_voice_dirty_cues",
            "queue_processing_ready",
        ):
            if key not in pre_settings or pre_settings[key] is None:
                state.settings.pop(key, None)
            else:
                state.set_setting(key, deepcopy(pre_settings[key]))
        if hasattr(state, "touch"):
            state.touch()

    def apply_open_episode_translations(
        self, cue_replacements: dict[int, str], *, mark_tts_dirty: bool = True
    ) -> str:
        rows = deepcopy(list(getattr(self.gui, "current_translated_segments", None) or []))
        replacements = {int(k): str(v) for k, v in (cue_replacements or {}).items()}
        updated_indices: set[int] = set()
        dirty_groups = set()
        for idx, new_text in replacements.items():
            if not (0 <= idx < len(rows)):
                continue
            row = rows[idx]
            if bool(row.get("locked", False)):
                continue
            locked_check = getattr(self.gui, "_is_segment_locked", None)
            if callable(locked_check):
                try:
                    if locked_check(idx):
                        continue
                except Exception:
                    pass
            row["text"] = new_text
            for alias in ("subtitle_vi", "final_text"):
                if alias in row:
                    row[alias] = new_text
            row["tts_text"] = new_text
            row.pop("dubbing_vi", None)
            if "manual_highlights" in row:
                row["manual_highlights"] = [
                    val for val in (row["manual_highlights"] or [])
                    if val.casefold() in new_text.casefold()
                ]
            updated_indices.add(idx)
            if row.get("tts_group_id"):
                dirty_groups.add(row["tts_group_id"])
        if mark_tts_dirty:
            for idx, row in enumerate(rows):
                if bool(row.get("locked", False)):
                    continue
                if idx in updated_indices or (
                    row.get("tts_group_id") and row.get("tts_group_id") in dirty_groups
                ):
                    row["_tts_dirty"] = True
                    row["voice_edited"] = False
                    row.pop("_wav_path", None)
                    row.pop("pre_speed_ratio", None)
                    if isinstance(row.get("metadata"), dict):
                        row["metadata"].pop("_wav_path", None)
        self.gui.current_translated_segments = rows
        self.gui._single_line_split_cache = None
        state = getattr(self.gui, "current_project_state", None)
        if state is not None:
            state.set_setting("voice_signature", "")
            existing_dirty = set(state.settings.get("character_voice_dirty_cues", []) or [])
            state.set_setting("character_voice_dirty_cues", sorted(existing_dirty | updated_indices))
            if state.mode in {"voice", "both"} and state.settings.get("queue_processing_ready") is True:
                state.set_setting("queue_processing_ready", False)
        self.gui._voiceover_force_refresh = True
        self._sync_open_episode_translation_ui(
            rows,
            after_persist=lambda: self._save_project_state(state),
        )
        from services.series_consistency import translation_digest
        return translation_digest(rows)

    def restore_open_episode_translations(self, entry: dict) -> bool:
        rows = deepcopy(entry.get("pre_translated") or [])
        current_rows = deepcopy(list(self.gui.current_translated_segments or []))
        checker = getattr(self.gui, "_is_segment_locked", None)
        for idx, base in enumerate(current_rows):
            if not isinstance(base, dict):
                continue
            locked = bool(base.get("locked", False))
            if not locked and callable(checker):
                try:
                    locked = bool(checker(idx))
                except Exception:
                    locked = False
            if not locked:
                continue
            if idx < len(rows):
                rows[idx] = deepcopy(base)
                rows[idx]["locked"] = True
            else:
                snapshot = deepcopy(base)
                snapshot["locked"] = True
                rows.append(snapshot)
        self.gui.current_translated_segments = rows
        self.gui._single_line_split_cache = None
        self.gui._voiceover_force_refresh = True
        pre_settings = entry.get("pre_settings") or {}
        state = getattr(self.gui, "current_project_state", None)
        if state is not None:
            self._restore_episode_settings(state, pre_settings)

        def _finalize_restore() -> None:
            if state is not None:
                # Re-apply saved settings because persistence helpers may recompute translation_signature.
                self._restore_episode_settings(state, pre_settings)
                self._save_project_state(state)

        self._sync_open_episode_translation_ui(rows, after_persist=_finalize_restore)
        return True

    def refresh(self, *_):
        if not hasattr(self, "summary"):
            return
        cues = getattr(self.gui, "current_segments", None) or []
        root = self.root()
        if root != self.loaded_root:
            self.loaded_root = root
            state = getattr(self.gui, "current_project_state", None)
            options = state.settings.get("character_analysis_options", {}) if state else {}
            for control, key, default in (
                (self.gui.speaker_diarization_cb, "speakers", False),
                (self.gui.character_context_cb, "context", False),
            ):
                control.blockSignals(True)
                control.setChecked(bool(options.get(key, default)))
                control.blockSignals(False)
            saved_mode = options.get("diarization_mode") or ("multi" if options.get("multi_speaker") else "standard")
            combo = self.gui.speaker_diarization_mode_combo
            idx = combo.findData(saved_mode)
            combo.blockSignals(True)
            combo.setCurrentIndex(idx if idx >= 0 else 0)
            combo.blockSignals(False)
        data = with_speakers(self.workspace(), cues)
        profiles = data["profiles"]

        def _color_hex(speaker_id):
            fn = getattr(self.gui, "_speaker_timeline_color_hex", None)
            if callable(fn) and speaker_id:
                return str(fn(speaker_id))
            from ui.views.editor.timeline_palette import speaker_timeline_color_hex
            return speaker_timeline_color_hex(speaker_id)

        counts = {s: sum(1 for cue in cues if speaker_of(cue) == s) for s in profiles}
        unassigned = sum(1 for cue in cues if not speaker_of(cue))
        lines = [escape(t("{count} characters", count=len(profiles)))]
        for s, p in profiles.items():
            name_str = escape(str(p.get("name") or s))
            role_str = f" — {escape(str(p['role']))}" if p.get("role") else ""
            color_hex = escape(_color_hex(s))
            lines.append(f'<span style="color:{color_hex};">●</span> {name_str} ({counts[s]}){role_str}')
        if unassigned > 0:
            from ui.views.editor.timeline_palette import UNASSIGNED_SUBTITLE_FILL
            lines.append(
                f'<span style="color:{UNASSIGNED_SUBTITLE_FILL};">●</span> '
                f'{escape(t("Unassigned"))} ({unassigned})'
            )
        context = data.get("context", "")
        memory = data.get("series_memory", {})
        if isinstance(memory, dict) and memory:
            lines.append(escape(t(
                "Series: {name} · revision {revision}",
                name=memory.get("name", ""),
                revision=memory.get("revision", 0),
            )))
        from services.character_workspace import load_context_revisions
        revisions = load_context_revisions(root, cues) if root else {}
        if revisions:
            lines.append(escape(t(
                'Context version: {version}; updates to review: {count}; dialogue to check: {affected}',
                version=revisions.get('version', 0),
                count=len(revisions.get('review', [])),
                affected=len(revisions.get('affected_cues', [])),
            )))
        lines.append("")
        lines.append(escape(context[:500] if context else t("Context has not been analyzed.")).replace("\n", "<br>"))
        if data.get("stale"):
            lines.append(escape(t("Context & addressing rules need review after speaker changes.")))
        state = getattr(self.gui, "current_project_state", None)
        if state and (state.settings.get("character_translation_dirty_cues") or state.settings.get("character_voice_dirty_cues")):
            lines.append(escape(t("Some dialogue needs translation or voice regeneration.")))
        text = "<br>".join(lines)
        if self.summary.text() != text:
            self.summary.setText(text)
        ready = not self.busy and not self.processing_running()
        has_transcript = self.transcript_ready()
        self.prerequisite_hint.setVisible(not has_transcript)
        reason = "" if has_transcript else t("Create or import a transcript first.")
        self.run_button.setToolTip(reason)
        self.open_button.setToolTip(reason)
        self.run_button.setEnabled(
            ready and bool(self.root()) and has_transcript
            and (self.gui.speaker_diarization_cb.isChecked()
                 or self.gui.character_context_cb.isChecked())
        )
        self.open_button.setEnabled(ready and bool(self.root()) and has_transcript)
        self.series_button.setEnabled(ready and bool(self.root()) and has_transcript)
        self.series_button.setToolTip(reason or t("Transcript → speaker labels → confirm characters → use for this episode. Re-analyzing context is optional."))
        self.gui.speaker_diarization_cb.setEnabled(not self.busy)
        if self.gui.get_transcription_engine() == "ocr":
            self.gui.speaker_diarization_cb.setToolTip(
                t("Detects speakers from the source video's audio track and maps labels onto OCR subtitles. Requires an audio track.")
            )
        else:
            self.gui.speaker_diarization_cb.setToolTip(
                t("Detects speakers offline with Nemotron-3 from the source video's audio track.")
            )
        self.gui.character_context_cb.setEnabled(not self.busy)
        mode_enabled = not self.busy and self.gui.speaker_diarization_cb.isChecked()
        self.gui.speaker_diarization_mode_combo.setEnabled(mode_enabled)
        self.diarization_mode_label.setEnabled(mode_enabled)
        self.diarization_mode_label.setToolTip(t(
            "Standard: fast offline detection up to 4 speakers. Many speakers: chunks long audio and clusters 5+ voices with 3D-Speaker. 2 voices: groups all speakers into 1 Male and 1 Female voice using voice embeddings + pitch."
        ))
        self._sync_diarization_mode_tooltip()

    def _sync_diarization_mode_tooltip(self, _index: int = -1) -> None:
        combo = getattr(self.gui, "speaker_diarization_mode_combo", None)
        if combo is not None:
            combo.setToolTip(combo.currentText())

    def _selected_diarization_mode(self) -> str:
        combo = getattr(self.gui, "speaker_diarization_mode_combo", None)
        return str(combo.currentData() or "standard") if combo is not None else "standard"

    def options_changed(self, *_):
        state = getattr(self.gui, "current_project_state", None)
        if state is not None:
            opts = {
                "speakers": self.gui.speaker_diarization_cb.isChecked(),
                "context": self.gui.character_context_cb.isChecked(),
            }
            mode = self._selected_diarization_mode()
            if mode != "standard":
                opts["diarization_mode"] = mode
            state.set_setting("character_analysis_options", opts)
            self.gui.project_service.save_project(state)
        self.refresh()

    def labels_changed(self):
        if not self.root():
            return
        data = self.workspace()
        data["stale"] = bool(data.get("context"))
        data["edited"] = True
        data["speaker_overrides"] = {cue_key(cue): speaker_of(cue) for cue in self.gui.current_segments or []}
        save_workspace(self.root(), data)
        state = self.gui.current_project_state
        state.set_setting("translation_signature", "")
        state.set_setting("voice_signature", "")
        affected = list(range(len(self.gui.current_segments or [])))
        state.set_setting("character_translation_dirty_cues", affected)
        state.set_setting("character_voice_dirty_cues", affected)
        self.gui.project_service.save_project(state)
        self.refresh()

    def _speakers_up_to_date(self, state, audio: str, diarization_mode: str) -> bool:
        if not self.gui._detected_speaker_ids():
            return False
        saved_sig = str(state.settings.get("speaker_diarization_signature") or "").strip()
        if not saved_sig or not audio or not Path(audio).is_file():
            return False
        from services.speaker_diarization_service import SpeakerDiarizationService
        from workflows.prepare_workflow import PrepareWorkflow
        current_sig = PrepareWorkflow._speaker_diarization_signature(
            audio,
            SpeakerDiarizationService.cache_key(mode=diarization_mode),
        )
        return saved_sig == current_sig

    def run(self, _checked=False, *, speakers=None, context=None):
        if self.busy:
            return
        state = self.gui.ensure_current_project()
        if state is None:
            return
        cues = self.gui.current_segments or []
        explicit_speakers = speakers is not None
        speakers = self.gui.speaker_diarization_cb.isChecked() if speakers is None else speakers
        speakers = bool(speakers)
        context = self.gui.character_context_cb.isChecked() if context is None else context
        if not speakers and not context:
            return
        if not self.transcript_ready():
            QMessageBox.information(self.gui, t("Characters & context"), t("Create or import a transcript first."))
            return
        provider = str(getattr(self.gui, "_last_translation_provider", "") or "").strip().lower()
        if context:
            effective_provider = resolve_analysis_provider(
                provider, settings=getattr(self.gui, "settings", None)
            )
            if effective_provider in TRANSLATION_ONLY_PROVIDERS:
                if effective_provider == "local_ai":
                    message = t(
                        "Local AI (Index-Translate-2B) only translates subtitles. "
                        "Choose an Analysis AI provider in Settings → AI Translation."
                    )
                elif effective_provider == "supporter_ai":
                    message = t(
                        "CapCap AI (Supporter) only translates subtitles. "
                        "Choose an Analysis AI provider in Settings → AI Translation."
                    )
                else:
                    message = t(
                        "Select an Analysis AI provider in Settings → AI Translation "
                        "to run context & character analysis."
                    )
                QMessageBox.information(self.gui, t("Characters & context"), message)
                return
            provider = effective_provider
        root = self.root()
        diarization_mode = self._selected_diarization_mode()
        audio = str(state.artifacts.get("extracted_audio") or state.artifacts.get("audio_extracted")
                    or Path(root) / "source" / "extracted_audio.wav")
        if speakers and context and not explicit_speakers and self._speakers_up_to_date(state, audio, diarization_mode):
            speakers = False
            log = getattr(self.gui, "log", None)
            if callable(log):
                log(f"[Characters] Reusing up-to-date speaker labels (mode={diarization_mode}); running context analysis only.")
        if (speakers and self.gui._detected_speaker_ids()) or (context and self.workspace().get("context")):
            if QMessageBox.question(self.gui, t("Analyze again"), t("Replace existing analysis and manual corrections for the selected tasks?")) != QMessageBox.Yes:
                return
        if self.processing_running():
            QMessageBox.information(self.gui, t("Characters & context"), t("Wait for the current workflow to finish."))
            return
        self.busy = True
        self.refresh()
        progress = TranslationProgressDialog(self.gui, video_task="characters")
        progress.canceled.connect(self.cancel)
        progress.show()
        self.dialog = progress
        worker = CharacterAnalysisWorker(
            cues, self.gui.video_path_edit.text().strip(), audio, speakers, context,
            self.gui.get_source_language_code(), self.gui.get_target_language_code(), provider, self.gui,
            diarization_mode=diarization_mode,
            project_root=root,
        )
        self.gui.character_analysis_thread = worker
        worker.progress.connect(self.progress)
        worker.completed.connect(lambda result, rows, error: self.finished(root, speakers, worker, result, rows, error))
        worker.finished.connect(lambda: self.worker_stopped(worker))
        worker.start()

    def progress(self, message, done, total):
        if self.dialog:
            self.dialog.set_status(t("Characters & context"), message)
            self.dialog.set_progress(done, total)

    def cancel(self):
        worker = getattr(self.gui, "character_analysis_thread", None)
        if worker:
            worker.requestInterruption()

    def finished(self, root, speakers, worker, result, cues, error):
        if self.dialog:
            self.dialog.canceled.disconnect(self.cancel)
            self.dialog.close()
            self.dialog.deleteLater()
            self.dialog = None
        if root != self.root() or worker.isInterruptionRequested():
            return
        if error and not result:
            QMessageBox.warning(self.gui, t("Characters & context"), error)
            return
        data = result["workspace"] or self.workspace()
        if speakers:
            from services.speaker_diarization_service import SpeakerDiarizationService
            from workflows.prepare_workflow import PrepareWorkflow
            state = self.gui.current_project_state
            if Path(worker.audio).is_file() and Path(worker.audio).stat().st_size > 0:
                self.gui.project_service.update_artifact(state, "extracted_audio", str(worker.audio), save=False)
            self.gui.project_service.save_json_artifact(
                state, "speaker_diarization", "analysis/speaker_diarization.json", result["turns"],
            )
            state.set_setting("speaker_diarization_signature", PrepareWorkflow._speaker_diarization_signature(
                worker.audio,
                SpeakerDiarizationService.cache_key(
                    mode=getattr(worker, "diarization_mode", "standard")
                ),
            ))
            data.pop("speaker_overrides", None)
            data = with_speakers(data, cues)
            for turn in result["turns"]:
                profile = data["profiles"].setdefault(
                    turn["speaker"], {"name": turn["speaker"], "relations": {}}
                )
                gender = turn.get("gender")
                if gender in ("male", "female"):
                    default_name = t("Male voice") if gender == "male" else t("Female voice")
                    if not profile.get("name") or profile.get("name") == turn["speaker"]:
                        profile["name"] = default_name
                    if not profile.get("gender"):
                        profile["gender"] = gender
            detected_ids = {
                str(turn.get("speaker") or "").strip()
                for turn in (result.get("turns") or [])
                if turn.get("speaker")
            } | {
                speaker_of(cue) for cue in (cues or []) if speaker_of(cue)
            }
            if detected_ids and isinstance(data.get("profiles"), dict):
                data["profiles"] = {
                    speaker_id: profile
                    for speaker_id, profile in data["profiles"].items()
                    if speaker_id in detected_ids
                }
                for profile in data["profiles"].values():
                    if isinstance(profile, dict) and isinstance(profile.get("relations"), dict):
                        profile["relations"] = {
                            other: rule
                            for other, rule in profile["relations"].items()
                            if other in detected_ids
                        }
            if not result["workspace"]:
                data["stale"] = bool(data.get("context"))
        self.busy = False
        self.save_editor(data, cues, self.gui._speaker_voice_assignments(), manual=False)
        if error:
            QMessageBox.warning(self.gui, t("Characters & context"), error)

    def worker_stopped(self, worker):
        if worker is self.gui.character_analysis_thread:
            self.busy = False
            self.refresh()

    def open_editor(self):
        if not self.root():
            return
        if not self.transcript_ready():
            QMessageBox.information(self.gui, t("Characters & context"), t("Create or import a transcript first."))
            return
        if self.busy or self.processing_running():
            QMessageBox.information(self.gui, t("Characters & context"), t("Wait for the current workflow to finish."))
            return
        if hasattr(self.gui, "_preview_is_playing") and self.gui._preview_is_playing():
            self.gui.media_player.pause()
        from widgets.character_editor import CharacterEditor
        dialog = CharacterEditor(self)
        dialog.exec()
        dialog.player.stop()
        self.gui.highlight_timeline_speaker("")
        dialog.deleteLater()
        self.refresh()

    def open_series_memory(self):
        if not self.root() or not self.transcript_ready():
            QMessageBox.information(self.gui, t("Series memory"), t("Create or import a transcript first."))
            return
        if self.busy or self.processing_running():
            QMessageBox.information(self.gui, t("Series memory"), t("Wait for the current workflow to finish."))
            return
        if hasattr(self.gui, "_preview_is_playing") and self.gui._preview_is_playing():
            self.gui.media_player.pause()
        from widgets.series_memory_dialog import SeriesMemoryDialog
        dialog = SeriesMemoryDialog(self)
        dialog.exec()
        dialog.deleteLater()
        self.refresh()

    def set_series_binding(self, binding):
        state = self.gui.current_project_state
        previous = deepcopy(state.settings.get("series_memory_binding", {}))
        state.set_setting("series_memory_binding", deepcopy(binding))
        try:
            self.gui.project_service.save_project(state)
        except OSError:
            state.set_setting("series_memory_binding", previous)
            raise
        self.refresh()

    def save_editor(self, workspace, cues, assignments, *, manual=True):
        if not self.root():
            return False
        state = self.gui.current_project_state
        original = self.gui.current_segments or []
        if len(cues) != len(original):
            QMessageBox.warning(self.gui, t("Characters & context"), t("Transcript changed. Reopen the character editor."))
            return False
        locked_indices = {
            i for i, row in enumerate(original)
            if isinstance(row, dict) and bool(row.get("locked", False))
        }
        locked_check = getattr(self.gui, "_is_segment_locked", None)
        if callable(locked_check):
            for i in range(len(original)):
                if i in locked_indices:
                    continue
                try:
                    if locked_check(i):
                        locked_indices.add(i)
                except Exception:
                    pass
        changed = [
            i for i, cue in enumerate(cues)
            if i not in locked_indices and speaker_of(cue) != speaker_of(original[i])
        ]
        profile_changed = workspace != self.workspace()
        voice_changed = assignments != self.gui._speaker_voice_assignments()
        if manual and (changed or profile_changed or voice_changed):
            from services.character_workspace import source_signature
            workspace["source_signature"] = source_signature(cues, self.gui.get_source_language_code(), self.gui.get_target_language_code())
            workspace["edited"] = True
            overrides = workspace.setdefault("speaker_overrides", {})
            for index in changed:
                overrides[cue_key(cues[index])] = speaker_of(cues[index])
        try:
            save_workspace(self.root(), workspace)
        except OSError as exc:
            QMessageBox.warning(self.gui, t("Characters & context"), str(exc))
            return False
        for i in changed:
            speaker = speaker_of(cues[i])
            self.gui.current_segments[i]["speaker"] = speaker
            self.gui.current_segments[i].setdefault("metadata", {})["speaker"] = speaker
        translated = self.gui.current_translated_segments or []
        translated_changed = []
        if len(translated) == len(cues):
            translated_changed = [
                i for i, cue in enumerate(cues)
                if i not in locked_indices and speaker_of(cue) != speaker_of(translated[i])
            ]
            for i in translated_changed:
                speaker = speaker_of(cues[i])
                translated[i]["speaker"] = speaker
                translated[i].setdefault("metadata", {})["speaker"] = speaker
        elif changed:
            from workflows.prepare_workflow import PrepareWorkflow
            locked_base = deepcopy(translated)
            turns = [{"start": cue["start"], "end": cue["end"], "speaker": speaker_of(cue)} for cue in cues]
            updated_translated = PrepareWorkflow._apply_speaker_labels(
                translated, turns, clear_unmatched=True
            )
            preserve = getattr(self.gui, "_preserve_locked_segments", None)
            if callable(preserve):
                updated_translated = preserve(updated_translated, locked_base)
            self.gui.current_translated_segments = updated_translated
            translated_changed = list(changed)
        for speaker, profile in workspace["profiles"].items():
            assignments.setdefault(speaker, {})["name"] = profile.get("name") or speaker
        state.set_setting("speaker_voice_assignments", deepcopy(assignments))
        if changed or translated_changed:
            self.gui._sync_segment_models_from_current_segments()
            self.gui.timeline.set_segments(self.gui.get_active_segments())
            self.gui._refresh_speaker_subtitle_colors_if_needed()
            self.gui.persist_current_timeline_project_data()
        if changed or profile_changed or voice_changed:
            state.set_setting("translation_signature", "")
            state.set_setting("voice_signature", "")
            if profile_changed or voice_changed:
                affected = set(range(len(cues))) - locked_indices
            else:
                affected = set(changed)
            for key in ("character_translation_dirty_cues", "character_voice_dirty_cues"):
                state.set_setting(key, sorted(set(state.settings.get(key, [])) | affected))
            self.gui._voiceover_force_refresh = True
        self.gui.project_service.save_project(state)
        self.gui.refresh_ui_state()
        return True

    def translate_again(self, indexes=None):
        self.gui.current_project_state.set_setting("translation_signature", "")
        self.gui.project_service.save_project(self.gui.current_project_state)
        self.gui.subtitle_controller.run_translation(selected_indexes=indexes)

    def rerun_speakers(self):
        self.run(speakers=True, context=False)

    def rerun_context(self):
        self.run(speakers=False, context=True)
