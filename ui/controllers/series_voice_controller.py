"""Background voice matching for the series dialog; manual choices win."""
from copy import deepcopy
from pathlib import Path

from PySide6.QtCore import QObject, QThread, QTimer, Signal, Qt
from PySide6.QtWidgets import QTableWidgetItem

from i18n import t
from services.character_workspace import source_signature
from services.speaker_identity import SpeakerIdentityService, suggest_by_voice


class VoiceprintWorker(QThread):
    progress = Signal(str, int, int)
    completed = Signal(object, str)

    def __init__(self, audio, cues, root, source_digest, parent):
        super().__init__(parent)
        self.audio, self.cues, self.root, self.source_digest = audio, deepcopy(cues), root, source_digest

    def run(self):
        try:
            samples = SpeakerIdentityService().extract(self.audio, self.cues, self.root,
                progress=self.progress.emit, is_canceled=self.isInterruptionRequested)
            self.completed.emit(samples, "")
        except InterruptedError:
            self.completed.emit({}, "canceled")
        except Exception as exc:
            print(f"[Series Voice] Extraction failed: {type(exc).__name__}: {exc}", flush=True)
            self.completed.emit({}, str(exc))


class SeriesVoiceController(QObject):
    def __init__(self, dialog):
        super().__init__(dialog)
        self.dialog, self.worker = dialog, None
        self.samples, self.busy = {}, False
        self.active = True
        self.manual_links = set()
        dialog.finished.connect(self.cancel)
        QTimer.singleShot(0, self.start)

    def start(self):
        if not self.active:
            return
        dialog = self.dialog
        if not any(cue.get("speaker") or cue.get("metadata", {}).get("speaker") for cue in dialog.cues):
            dialog.voice_status.setText(t("Assign speaker labels to get voice-based suggestions."))
            return
        state = dialog.gui.current_project_state
        audio = str(state.artifacts.get("extracted_audio") or state.artifacts.get("audio_extracted") or "")
        path = Path(audio)
        if audio and not path.is_absolute():
            path = Path(dialog.root) / path
        if not audio or not path.is_file():
            dialog.voice_status.setText(t("No original audio for voice matching. Name suggestions are still available."))
            return
        previous = getattr(dialog.gui, "_series_voice_thread", None)
        if isinstance(previous, QThread) and previous.isRunning():
            previous.requestInterruption()
            self.busy = True
            dialog.voice_status.setText(t("Preparing voice matching..."))
            previous.finished.connect(self.start)
            dialog.render_preview()
            return
        self.busy = True
        dialog.voice_status.setText(t("Comparing character voices..."))
        self.worker = VoiceprintWorker(str(path), dialog.cues, dialog.root, dialog.source_digest, dialog.gui)
        worker, gui = self.worker, dialog.gui
        gui._series_voice_thread = worker
        worker.progress.connect(self.progress)
        worker.completed.connect(self.completed)

        def release():
            if getattr(gui, "_series_voice_thread", None) is worker:
                gui._series_voice_thread = None
            worker.deleteLater()

        worker.finished.connect(release)
        dialog.render_preview()
        worker.start()

    def progress(self, stage, done, total):
        if not self.active:
            return
        key = "Downloading voice matching model: {done}%" if stage == "download" else "Preparing voice samples: {done}/{total}"
        self.dialog.voice_status.setText(t(key, done=done, total=total))

    def completed(self, samples, error):
        self.busy = False
        if not self.active:
            return
        dialog = self.dialog
        if (dialog.controller.root() != dialog.root or source_signature(dialog.gui.current_segments or [],
                dialog.gui.get_source_language_code(), dialog.gui.get_target_language_code()) != dialog.source_digest):
            dialog.voice_status.setText(t("Transcript changed. Reopen the character editor."))
            dialog.render_preview()
            return
        self.samples = dict(samples or {})
        if error:
            dialog.voice_status.setText(t("Voice matching unavailable; you can still select characters manually."))
            dialog.voice_status.setToolTip(error)
        else:
            dialog.voice_status.setText(t("{count} voice samples ready. Samples are saved to the series only when you update its memory.", count=len(self.samples)))
        self.refresh()
        dialog.render_preview()

    def refresh(self):
        dialog = self.dialog
        if not dialog.series or not self.samples:
            return
        from widgets.series_memory_dialog import NEW_CHARACTER
        from services.series_memory import suggest_links
        results = suggest_by_voice(self.samples, dialog.series)
        names = suggest_links(dialog.workspace, dialog.series)
        for row, speaker in enumerate(dialog.combos):
            result = results.get(speaker, {})
            status = result.get("status", "unknown")
            conflict = bool(names.get(speaker) and status in ("good", "review", "new")
                            and names[speaker] != result.get("character"))
            label = {"good": "Good voice match", "review": "Check voice match", "new": "New character?",
                     "no_reference": "No saved voice yet", "unknown": "Not enough evidence"}.get(status, "Not enough evidence")
            if speaker in self.manual_links:
                label = "Selected manually"
            elif dialog.links_reviewed:
                label = "Confirmed character"
            elif conflict:
                label = "Voice and name differ"
            item = QTableWidgetItem(t(label))
            item.setFlags(item.flags() & ~Qt.ItemIsEditable)
            if "score" in result and status != "no_reference":
                item.setToolTip(t("Voice similarity: {score}. This is not a probability.", score=f'{result["score"]:.2f}'))
            dialog.links.setItem(row, 2, item)
            if (dialog.links_reviewed or speaker in self.manual_links
                    or dialog.series["target_language"].split("-", 1)[0] != dialog.target_language.split("-", 1)[0]):
                continue
            character = result.get("character")
            if status == "new" and conflict:
                character = names[speaker]
            elif status == "new":
                character = NEW_CHARACTER
            if not character:
                continue
            combo = dialog.combos[speaker]
            combo.blockSignals(True)
            combo.setCurrentIndex(max(0, combo.findData(character)))
            combo.blockSignals(False)
            dialog.suggested_links[speaker] = character

    def cancel(self, *_):
        self.active = False
        if self.worker is not None:
            try:
                if self.worker.isRunning():
                    self.worker.requestInterruption()
            except RuntimeError:
                pass
