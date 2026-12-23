from collections import defaultdict, deque
from copy import deepcopy

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QSortFilterProxyModel, QThread, Qt, QUrl, Signal
from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
from PySide6.QtMultimediaWidgets import QVideoWidget
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QDialog, QDoubleSpinBox, QFormLayout, QHBoxLayout,
    QInputDialog, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMessageBox,
    QPlainTextEdit, QPushButton, QScrollArea, QSplitter, QTabWidget, QTableView,
    QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from i18n import t, qt_label
from services.character_workspace import speaker_of, with_speakers, source_signature
from services.voice_speed_sync import (
    AUTO_MAX_MULTIPLIER,
    MAX_BASE_SPEED,
    MIN_BASE_SPEED,
    clamp_base_speed,
    compute_speed_multipliers,
    get_cached_voice_speed,
    is_paid_remote_voice,
    measure_voices_speed,
)
from ui.help import bind_help, create_help_button
from ui.views.editor.timeline_palette import UNASSIGNED_SUBTITLE_FILL, speaker_timeline_color_hex
from utils.capcut_notice import watch_capcut_selection


_SPEAKER_DOT_ICONS: dict[str, QIcon] = {}


def _speaker_dot_icon(hex_color: str) -> QIcon:
    key = str(hex_color or "").strip() or UNASSIGNED_SUBTITLE_FILL
    cached = _SPEAKER_DOT_ICONS.get(key)
    if cached is not None:
        return cached
    pixmap = QPixmap(12, 12)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing, True)
    painter.setPen(QColor("#dcecff"))
    painter.setBrush(QColor(key))
    painter.drawEllipse(1, 1, 10, 10)
    painter.end()
    icon = QIcon(pixmap)
    _SPEAKER_DOT_ICONS[key] = icon
    return icon


class CueModel(QAbstractTableModel):
    def __init__(self, cues, profiles, parent=None, *, translated=None, color_for_speaker=None):
        super().__init__(parent)
        self.cues, self.profiles = cues, profiles
        self.pending = set()
        self.color_for_speaker = color_for_speaker
        translated = translated or []
        # Follow the same correspondence as SegmentService: positional while
        # the lists have the same shape, exact timing after adding/removing cues.
        if len(cues) == len(translated):
            matches = translated
        else:
            def timing(cue):
                return tuple(round(float(cue.get(key, 0) or 0), 3) for key in ("start", "end"))

            by_timing = defaultdict(deque)
            for cue in translated:
                by_timing[timing(cue)].append(cue)
            matches = [by_timing[timing(cue)].popleft() if by_timing[timing(cue)] else {} for cue in cues]
        self.translations = [str(cue.get("text") or "") for cue in matches]
        self.search_texts = [
            (str(cue.get("original_text") or cue.get("text") or "").casefold(), text.casefold())
            for cue, text in zip(cues, self.translations)
        ]

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.cues)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else 5

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if role == Qt.DisplayRole and orientation == Qt.Horizontal:
            return (t("Time"), t("Character"), t("Status"), t("Original dialogue"), t("Translated text"))[section]

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid() or not (0 <= index.row() < len(self.cues)):
            return None
        cue = self.cues[index.row()]
        if index.column() == 1:
            speaker = speaker_of(cue)
            hex_color = ""
            if speaker and callable(self.color_for_speaker):
                hex_color = self.color_for_speaker(speaker)
            elif not speaker:
                hex_color = UNASSIGNED_SUBTITLE_FILL
            if role == Qt.DecorationRole and hex_color:
                return _speaker_dot_icon(hex_color)
            if role == Qt.ForegroundRole and hex_color:
                return QColor(hex_color)
        text = (self.translations[index.row()] if index.column() == 4
                else cue.get("original_text") or cue.get("text") or "")
        if role == Qt.ToolTipRole:
            return text
        if role != Qt.DisplayRole:
            return None
        if index.column() == 0:
            return f"{cue.get('start', 0):.2f} – {cue.get('end', 0):.2f}"
        if index.column() == 1:
            speaker = speaker_of(cue)
            return self.profiles.get(speaker, {}).get("name") or speaker or t("Unassigned")
        if index.column() == 2:
            return t("Needs update") if index.row() in self.pending else ""
        return text

    def refresh_labels(self):
        if self.cues:
            self.dataChanged.emit(self.index(0, 1), self.index(len(self.cues) - 1, 2), [])


class CueFilter(QSortFilterProxyModel):
    speaker = None
    query = ""

    def filterAcceptsRow(self, row, parent):
        model = self.sourceModel()
        if model is None or not 0 <= row < len(model.cues):
            return False
        cue = model.cues[row]
        matches_speaker = self.speaker is None or speaker_of(cue) == self.speaker
        return matches_speaker and any(self.query in text for text in model.search_texts[row])


class _VoiceSpeedMeasureWorker(QThread):
    progress = Signal(str, int, int)
    completed = Signal(dict, str)

    def __init__(self, voices, target_language="vi", normalizer_dictionary=None, force_refresh=False, parent=None):
        super().__init__(parent)
        self.voices = list(voices or [])
        self.target_language = str(target_language or "vi")
        self.normalizer_dictionary = dict(normalizer_dictionary or {})
        self.force_refresh = bool(force_refresh)
        self._cancelled = False

    def cancel(self):
        self._cancelled = True

    def run(self):
        try:
            results = measure_voices_speed(
                self.voices,
                target_language=self.target_language,
                normalizer_dictionary=self.normalizer_dictionary,
                force_refresh=self.force_refresh,
                on_progress=lambda voice, done, total: self.progress.emit(str(voice), int(done), int(total)),
                is_cancelled=lambda: self._cancelled,
            )
            self.completed.emit(results, "")
        except Exception as exc:
            self.completed.emit({}, str(exc))


class VoiceSpeedSyncDialog(QDialog):
    """Compare speaking rates across assigned speaker voices and sync base speeds."""

    def __init__(self, editor: "CharacterEditor"):
        super().__init__(editor)
        self.editor = editor
        self.gui = editor.gui
        self.worker = None
        self.target_language = str(
            self.gui.get_target_language_code() if hasattr(self.gui, "get_target_language_code") else "vi"
        )
        self.default_voice = str(
            self.gui.get_active_voice_name() if hasattr(self.gui, "get_active_voice_name") else ""
        ).strip()
        self.entries = []
        for speaker, profile in editor.workspace.get("profiles", {}).items():
            assign = editor.assignments.get(speaker, {}) or {}
            voice = str(assign.get("voice") or self.default_voice).strip()
            self.entries.append({
                "speaker": speaker,
                "name": str(profile.get("name") or speaker),
                "voice": voice,
                "current_base": clamp_base_speed(assign.get("base_speed", 1.0)),
                "rate": None,
                "proposed_base": clamp_base_speed(assign.get("base_speed", 1.0)),
                "skipped_paid": is_paid_remote_voice(voice),
            })
        self.setWindowTitle(t("Sync voice speeds"))
        self.setMinimumSize(720, 420)
        self.setStyleSheet(editor.styleSheet())
        layout = QVBoxLayout(self)

        hint = QLabel(t(
            "Measures each assigned voice on a shared calibration sentence (cached globally) "
            "and increases only slower voices up to the target speed (capped at 1.30x)."
        ))
        hint.setWordWrap(True)
        layout.addWidget(hint)

        controls = QHBoxLayout()
        controls.addWidget(QLabel(t("Baseline mode")))
        self.mode_combo = QComboBox()
        self.mode_combo.addItem(t("Auto (fastest for 2, P75 for 3+)"), ("auto", ""))
        self.mode_combo.addItem(t("Match fastest voice"), ("fastest", ""))
        self.mode_combo.addItem(t("Match median speed"), ("median", ""))
        for item in self.entries:
            if item["voice"] and not item["skipped_paid"]:
                self.mode_combo.addItem(
                    t("Match: {name}", name=item["name"]),
                    ("reference", item["speaker"]),
                )
        self.mode_combo.currentIndexChanged.connect(self.recompute_proposed)
        controls.addWidget(self.mode_combo, 1)
        self.force_cb = QCheckBox(t("Re-measure cached voices"))
        controls.addWidget(self.force_cb)
        layout.addLayout(controls)

        self.table = QTableWidget(len(self.entries), 5)
        self.table.setHorizontalHeaderLabels([
            t("Character"), t("Voice"), t("Measured speed"), t("Current base"), t("Synced base"),
        ])
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        layout.addWidget(self.table, 1)

        self.status_label = QLabel("")
        self.status_label.setWordWrap(True)
        layout.addWidget(self.status_label)

        buttons = QHBoxLayout()
        self.measure_btn = QPushButton(t("Measure voices"))
        self.measure_btn.clicked.connect(self.start_measure)
        buttons.addWidget(self.measure_btn)
        buttons.addStretch(1)
        self.apply_btn = QPushButton(t("Apply synced speeds"))
        self.apply_btn.setEnabled(False)
        self.apply_btn.clicked.connect(self.apply_and_close)
        buttons.addWidget(self.apply_btn)
        close_btn = QPushButton(t("Cancel"))
        close_btn.clicked.connect(self.reject)
        buttons.addWidget(close_btn)
        layout.addLayout(buttons)

        # Pre-populate any already cached measurements instantly.
        for item in self.entries:
            if item["voice"] and not item["skipped_paid"]:
                cached = get_cached_voice_speed(item["voice"], target_language=self.target_language)
                if cached:
                    item["rate"] = float(cached.get("units_per_sec", 0.0) or 0.0) or None
        self.recompute_proposed()
        self.refresh_table()

    def _voice_label(self, voice_id: str) -> str:
        if not voice_id:
            return t("Unassigned")
        catalog = getattr(self.gui, "voice_catalog_map", {}) or {}
        meta = catalog.get(voice_id)
        if isinstance(meta, dict) and meta.get("name"):
            return str(meta["name"])
        return voice_id

    def recompute_proposed(self, *_):
        mode, ref_speaker = self.mode_combo.currentData() or ("auto", "")
        rates = {
            item["speaker"]: item["rate"]
            for item in self.entries
            if item["rate"] and item["rate"] > 0.0
        }
        if len(rates) >= 2:
            multipliers = compute_speed_multipliers(
                rates,
                mode=mode,
                reference_key=ref_speaker,
                max_multiplier=AUTO_MAX_MULTIPLIER,
            )
            for item in self.entries:
                if item["speaker"] in multipliers:
                    item["proposed_base"] = multipliers[item["speaker"]]
            self.apply_btn.setEnabled(True)
            self.status_label.setText(t(
                "Ready to sync {count} voice(s). Click Apply to update base speeds.",
                count=len(rates),
            ))
        else:
            self.apply_btn.setEnabled(False)
            if any(item["skipped_paid"] for item in self.entries):
                self.status_label.setText(t(
                    "Paid remote voices (ElevenLabs) are skipped automatically. Click Measure voices for local voices."
                ))
            else:
                self.status_label.setText(t(
                    "Assign at least 2 voices and click Measure voices to compare speaking speeds."
                ))
        self.refresh_table()

    def refresh_table(self):
        self.table.setRowCount(len(self.entries))
        for row, item in enumerate(self.entries):
            self.table.setItem(row, 0, QTableWidgetItem(item["name"]))
            self.table.setItem(row, 1, QTableWidgetItem(self._voice_label(item["voice"])))
            if item["skipped_paid"]:
                rate_text = t("Skipped (paid API)")
            elif item["rate"]:
                rate_text = t("{rate:.2f} words/s", rate=item["rate"])
            else:
                rate_text = t("Not measured")
            self.table.setItem(row, 2, QTableWidgetItem(rate_text))
            self.table.setItem(row, 3, QTableWidgetItem(f"{item['current_base']:.2f}x"))
            self.table.setItem(row, 4, QTableWidgetItem(f"{item['proposed_base']:.2f}x"))
        self.table.resizeColumnsToContents()

    def start_measure(self):
        if self.worker is not None and self.worker.isRunning():
            return
        voices = [
            item["voice"]
            for item in self.entries
            if item["voice"] and not item["skipped_paid"]
        ]
        if len(set(voices)) < 2:
            QMessageBox.information(
                self,
                t("Sync voice speeds"),
                t("Assign at least 2 different local voices before syncing."),
            )
            return
        normalizer_dict = {}
        if hasattr(self.gui, "_effective_normalizer_dictionary"):
            try:
                normalizer_dict = self.gui._effective_normalizer_dictionary()
            except Exception:
                normalizer_dict = {}
        self.measure_btn.setEnabled(False)
        self.apply_btn.setEnabled(False)
        self.status_label.setText(t("Measuring voice speeds..."))
        self.worker = _VoiceSpeedMeasureWorker(
            voices,
            target_language=self.target_language,
            normalizer_dictionary=normalizer_dict,
            force_refresh=self.force_cb.isChecked(),
            parent=self,
        )
        self.worker.progress.connect(
            lambda voice, done, total: self.status_label.setText(
                t("Measuring {done}/{total}: {voice}", done=done, total=total, voice=self._voice_label(voice))
            )
        )
        self.worker.completed.connect(self.on_measure_finished)
        self.worker.start()

    def on_measure_finished(self, results: dict, error: str):
        self.measure_btn.setEnabled(True)
        if error:
            self.status_label.setText(t("Failed to measure voice speeds: {error}", error=error))
            return
        for item in self.entries:
            metric = results.get(item["voice"])
            if isinstance(metric, dict) and float(metric.get("units_per_sec", 0.0) or 0.0) > 0.0:
                item["rate"] = float(metric["units_per_sec"])
        self.recompute_proposed()

    def apply_and_close(self):
        for item in self.entries:
            if not item["rate"]:
                continue
            speaker = item["speaker"]
            entry = self.editor.assignments.setdefault(speaker, {})
            value = clamp_base_speed(item["proposed_base"])
            if abs(value - 1.0) < 0.005:
                entry.pop("base_speed", None)
            else:
                entry["base_speed"] = value
            self.editor.model.pending.update(
                i for i, cue in enumerate(self.editor.cues) if speaker_of(cue) == speaker
            )
        self.editor.model.refresh_labels()
        self.editor.refresh_base_speed_controls()
        self.editor.changed()
        self.accept()

    def reject(self):
        if self.worker is not None and self.worker.isRunning():
            self.worker.cancel()
            self.worker.wait(1000)
        super().reject()


class CharacterEditor(QDialog):
    def __init__(self, controller):
        super().__init__(controller.gui)
        self.controller, self.gui = controller, controller.gui
        self.workspace = with_speakers(controller.workspace(), controller.gui.current_segments or [])
        self.cues = deepcopy(controller.gui.current_segments or [])
        self.assignments = deepcopy(self.gui._speaker_voice_assignments())
        self.initial = deepcopy((self.workspace, self.cues, self.assignments))
        self.selected = None
        self.loading = False
        self.preview_end = None
        self.setWindowTitle(t("Characters & context"))
        self.setWindowFlag(Qt.WindowMaximizeButtonHint, True)
        self.setMinimumSize(960, 620)
        available = self.screen().availableGeometry()
        self.resize(min(1380, available.width() - 60), min(860, available.height() - 60))
        self.setStyleSheet(
            "QDialog, QWidget#characterPane { background: #101826; color: #e6eef9; }"
            "QLabel { color: #d8e5f5; }"
            "QListWidget, QTableView, QPlainTextEdit { background: #142132; color: #e6eef9;"
            " border: 1px solid #30465f; selection-background-color: #285578; }"
            "QHeaderView::section { background: #203249; color: #d8e5f5; padding: 5px; border: 0; }"
            "QScrollArea { border: 0; background: #101826; }"
        )
        outer = QVBoxLayout(self)
        bind_help(self, "character_editor.dialog")
        top_row = QHBoxLayout()
        self.status = QLabel()
        top_row.addWidget(self.status, 1)
        top_row.addWidget(create_help_button(self, "character_editor.dialog"))
        outer.addLayout(top_row)
        splitter = QSplitter()
        outer.addWidget(splitter, 1)

        left = QWidget()
        left_layout = QVBoxLayout(left)
        self.people = QListWidget()
        self.people.currentRowChanged.connect(self.select_person)
        left_layout.addWidget(self.people)
        for label, action in ((t("Add character"), self.add_person), (t("Move all dialogue"), self.move_all),
                              (t("Merge characters"), self.merge_person)):
            button = QPushButton(label)
            button.clicked.connect(action)
            left_layout.addWidget(button)
        splitter.addWidget(left)

        middle = QWidget()
        middle_layout = QVBoxLayout(middle)
        self.video = QVideoWidget()
        self.video.setMinimumHeight(150)
        self.video.setMaximumHeight(260)
        middle_layout.addWidget(self.video)
        self.player = QMediaPlayer(self)
        self.audio = QAudioOutput(self)
        self.player.setAudioOutput(self.audio)
        self.player.setVideoOutput(self.video)
        self.player.positionChanged.connect(self.check_preview_end)
        self.player.errorOccurred.connect(lambda *args: self.status.setText(self.player.errorString()))
        video_path = self.gui.video_path_edit.text().strip()
        self.player.setSource(QUrl.fromLocalFile(video_path))
        play_row = QHBoxLayout()
        for label, action in ((t("Play source segment"), self.play_source), (t("Pause"), self.player.pause)):
            button = QPushButton(label)
            button.clicked.connect(action)
            play_row.addWidget(button)
        middle_layout.addLayout(play_row)
        self.search = QLineEdit()
        self.search.setToolTip(t("Search original or translated dialogue within the selected character. Case-insensitive; accents must match."))
        self.search.textChanged.connect(self.filter_text)
        middle_layout.addWidget(self.search)
        self.model = CueModel(self.cues, self.workspace["profiles"], self,
                              translated=self.gui.current_translated_segments,
                              color_for_speaker=self._speaker_color_hex)
        self.search.setPlaceholderText(t("Search translated or original dialogue")
                                       if any(self.model.translations) else t("Search original dialogue"))
        settings = self.gui.current_project_state.settings
        self.model.pending = set(settings.get("character_translation_dirty_cues", [])) | set(settings.get("character_voice_dirty_cues", []))
        self.initial_pending = set(self.model.pending)
        from services.character_workspace import load_context_revisions
        self.context_revisions = load_context_revisions(controller.root(), self.cues)
        self.model.pending.update(self.context_revisions.get('affected_cues', []))
        self.initial_pending = set(self.model.pending)
        self.proxy = CueFilter(self)
        self.proxy.setSourceModel(self.model)
        self.table = QTableView()
        self.table.setModel(self.proxy)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.table.setWordWrap(False)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setColumnWidth(0, 115)
        self.table.setColumnWidth(1, 110)
        self.table.setColumnWidth(2, 100)
        self.table.setColumnWidth(3, 220)
        self.table.setColumnHidden(4, not any(self.model.translations))
        self.table.doubleClicked.connect(lambda _: self.play_source())
        middle_layout.addWidget(self.table, 1)
        details = QHBoxLayout()
        self.original_detail = QPlainTextEdit()
        self.original_detail.setReadOnly(True)
        self.original_detail.setFixedHeight(96)
        self.original_detail.setPlaceholderText(t("Select dialogue to view its full text."))
        original_column = QVBoxLayout()
        original_column.addWidget(QLabel(t("Original dialogue")))
        original_column.addWidget(self.original_detail)
        details.addLayout(original_column, 1)
        self.translation_panel = QWidget()
        translated_column = QVBoxLayout(self.translation_panel)
        translated_column.setContentsMargins(0, 0, 0, 0)
        translated_column.addWidget(QLabel(t("Translated text")))
        self.translated_detail = QPlainTextEdit()
        self.translated_detail.setReadOnly(True)
        self.translated_detail.setFixedHeight(96)
        translated_column.addWidget(self.translated_detail)
        self.translation_panel.hide()
        details.addWidget(self.translation_panel, 1)
        middle_layout.addLayout(details)
        self.table.selectionModel().selectionChanged.connect(self.refresh_dialogue_details)
        self.table.selectionModel().currentRowChanged.connect(self.refresh_dialogue_details)
        move_row = QHBoxLayout()
        self.target = QComboBox()
        move_row.addWidget(self.target, 1)
        move = QPushButton(t("Move selected dialogue"))
        move.clicked.connect(self.move_selected)
        move_row.addWidget(move)
        middle_layout.addLayout(move_row)
        splitter.addWidget(middle)

        tabs = QTabWidget()
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        profile = QWidget()
        profile.setObjectName("characterPane")
        form = QFormLayout(profile)
        form.setRowWrapPolicy(QFormLayout.WrapAllRows)
        form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
        self.fields = {}
        for key, label in (("name", t("Name")), ("gender", t("Gender")), ("role", t("Role"))):
            edit = QLineEdit()
            self.fields[key] = edit
            edit.textEdited.connect(self.profile_changed)
            form.addRow(label, edit)
        self.description = QPlainTextEdit()
        self.description.setMaximumHeight(105)
        self.description.textChanged.connect(self.profile_changed)
        form.addRow(t("Description"), self.description)
        self.engine = QComboBox()
        for label, value in (("All", "all"), ("Piper", "piper"), ("VieNeu", "vieneu"),
                             ("OmniVoice", "omnivoice"), ("CapCut", "capcut"), ("ElevenLabs", "elevenlabs")):
            self.engine.addItem(label, value)
        self.gender = QComboBox()
        for label, value in ((t("Any"), "any"), (t("Male"), "male"), (t("Female"), "female")):
            self.gender.addItem(label, value)
        self.voice = QComboBox()
        watch_capcut_selection(self.voice)
        self.engine.currentIndexChanged.connect(self.refresh_voices)
        self.gender.currentIndexChanged.connect(self.refresh_voices)
        self.voice.currentIndexChanged.connect(self.voice_changed)
        form.addRow(t("Engine"), self.engine)
        form.addRow(t("Voice type"), self.gender)
        form.addRow(t("Voice"), self.voice)
        base_speed_row = QHBoxLayout()
        base_speed_row.setSpacing(6)
        self.base_speed = QDoubleSpinBox()
        self.base_speed.setRange(MIN_BASE_SPEED, MAX_BASE_SPEED)
        self.base_speed.setSingleStep(0.05)
        self.base_speed.setDecimals(2)
        self.base_speed.setSuffix("x")
        self.base_speed.setValue(1.0)
        self.base_speed.setToolTip(t(
            "Base speaking speed for this character's voice (applied before global voice speed and Fit Voice)."
        ))
        self.base_speed.valueChanged.connect(self.base_speed_changed)
        base_speed_row.addWidget(self.base_speed)
        self.base_speed_reset_btn = QPushButton(t("Reset"))
        self.base_speed_reset_btn.clicked.connect(lambda _=False: self.base_speed.setValue(1.0))
        base_speed_row.addWidget(self.base_speed_reset_btn)
        self.base_speed_hint = QLabel("")
        base_speed_row.addWidget(self.base_speed_hint, 1)
        form.addRow(t("Base speed"), base_speed_row)
        self.sync_speeds_btn = QPushButton(t("Sync voice speeds"))
        self.sync_speeds_btn.setToolTip(t(
            "Compare speaking speeds across assigned voices and auto-adjust slower voices to match."
        ))
        self.sync_speeds_btn.clicked.connect(self.open_speed_sync_dialog)
        form.addRow("", self.sync_speeds_btn)
        self.relations = QTableWidget(0, 4)
        self.relations.setMinimumWidth(0)
        self.relations.setMinimumHeight(180)
        self.relations.setHorizontalHeaderLabels([t("Character"), t("Self pronoun"), t("Address as"), t("Relationship")])
        self.relations.horizontalHeader().setStretchLastSection(True)
        self.relations.cellChanged.connect(self.relations_changed)
        form.addRow(t("Addressing other characters"), self.relations)
        reverse_hint = QLabel(t("Select the other character to edit the reverse direction."))
        reverse_hint.setWordWrap(True)
        form.addRow(reverse_hint)
        scroll.setWidget(profile)
        tabs.addTab(scroll, t("Character profile"))
        self.context = QPlainTextEdit()
        self.context.setPlainText(self.workspace.get("context", ""))
        self.context.textChanged.connect(self.context_changed)
        context_page = QWidget()
        context_layout = QVBoxLayout(context_page)
        context_layout.addWidget(self.context)
        reviewed = QPushButton(t("Mark context as reviewed"))
        reviewed.clicked.connect(self.mark_reviewed)
        context_layout.addWidget(reviewed)
        tabs.addTab(context_page, t("Shared context"))
        updates_page = QWidget()
        updates_layout = QVBoxLayout(updates_page)
        updates_hint = QLabel(t('Review proposed context changes below and edit the character profiles or shared context manually.'))
        updates_hint.setWordWrap(True)
        updates_layout.addWidget(updates_hint)
        updates_view = QPlainTextEdit()
        updates_view.setReadOnly(True)
        fields = {'name': 'Name', 'gender': 'Gender', 'role': 'Role', 'description': 'Description',
                  'self': 'Self pronoun', 'address': 'Address as', 'relationship': 'Relationship', 'context': 'Context'}
        proposals = []
        for item in self.context_revisions.get('review', []):
            who = item.get('speaker', '')
            other = item.get('other', '')
            heading = f"Batch {item.get('batch', '')} · {who}" + (f" → {other}" if other else '')
            text = f"{heading}\n{t(fields.get(item.get('field'), 'Context'))}: {item.get('value', '')}"
            if item.get('previous'):
                text += '\n' + t('Previous value: {value}', value=item['previous'])
            for proof in item.get('evidence', []):
                text += '\n' + t('Source cue {cue}: {quote}', cue=proof.get('cue'), quote=proof.get('quote', ''))
            proposals.append(text)
        updates_view.setPlainText('\n\n'.join(proposals))
        updates_layout.addWidget(updates_view)
        reviewed_updates = QPushButton(t('Mark proposals as reviewed'))
        def dismiss_updates():
            if not self.save():
                return
            from services.project_service import ProjectService
            from pathlib import Path
            import json
            path = Path(controller.root()) / 'analysis' / 'translation_context.json'
            try:
                data = json.loads(path.read_text(encoding='utf-8'))
                data['review'] = []
                ProjectService._write_json_atomically(str(path), data)
                self.context_revisions['review'] = []
                updates_view.clear()
                reviewed_updates.setEnabled(False)
            except (OSError, ValueError) as exc:
                QMessageBox.warning(self, t('Context'), str(exc))
        reviewed_updates.clicked.connect(dismiss_updates)
        reviewed_updates.setEnabled(bool(proposals))
        updates_layout.addWidget(reviewed_updates)
        tabs.addTab(updates_page, t('Context updates to review'))
        splitter.addWidget(tabs)
        splitter.setSizes([220, 670, 430])

        buttons = QHBoxLayout()
        for label, action in ((t("Undo changes"), self.restore), (t("Detect speakers again"), controller.rerun_speakers),
                              (t("Analyze context again"), controller.rerun_context)):
            button = QPushButton(label)
            button.clicked.connect(action if action == self.restore else lambda _=False, fn=action: self.rerun(fn))
            buttons.addWidget(button)
        buttons.addStretch()
        for label, action in ((t("Save"), self.save), (qt_label("Save & translate again"), self.translate), (t("Close"), self.close)):
            button = QPushButton(label)
            button.clicked.connect(action)
            buttons.addWidget(button)
        outer.addLayout(buttons)
        self.rebuild_people()

    def _speaker_color_hex(self, speaker: str) -> str:
        if not speaker:
            return UNASSIGNED_SUBTITLE_FILL
        fn = getattr(self.gui, "_speaker_timeline_color_hex", None)
        if callable(fn):
            return str(fn(speaker))
        return speaker_timeline_color_hex(speaker)

    def dirty(self):
        return (self.workspace, self.cues, self.assignments) != self.initial

    def changed(self):
        label = t("Unsaved changes") if self.dirty() else t("Saved")
        if self.workspace.get("stale"):
            label += " · " + t("Context & addressing rules need review after speaker changes.")
        self.status.setText(label)

    def mark_reviewed(self):
        self.workspace["stale"] = False
        self.changed()

    def rebuild_people(self):
        self.loading = True
        self.people.clear()
        self.people.addItem(f"{t('All characters')} ({len(self.cues)})")
        unassigned = sum(not speaker_of(cue) for cue in self.cues)
        unassigned_item = QListWidgetItem(f"{t('Unassigned')} ({unassigned})")
        unassigned_item.setIcon(_speaker_dot_icon(UNASSIGNED_SUBTITLE_FILL))
        unassigned_item.setForeground(QColor(UNASSIGNED_SUBTITLE_FILL))
        self.people.addItem(unassigned_item)
        for speaker, profile in self.workspace["profiles"].items():
            count = sum(speaker_of(cue) == speaker for cue in self.cues)
            color_hex = self._speaker_color_hex(speaker)
            item = QListWidgetItem(f"{profile.get('name') or speaker} ({count})")
            item.setData(Qt.UserRole, speaker)
            item.setIcon(_speaker_dot_icon(color_hex))
            item.setForeground(QColor(color_hex))
            self.people.addItem(item)
        self.target.clear()
        for speaker, profile in self.workspace["profiles"].items():
            color_hex = self._speaker_color_hex(speaker)
            self.target.addItem(_speaker_dot_icon(color_hex), profile.get("name") or speaker, speaker)
        self.loading = False
        self.people.setCurrentRow(0)
        self.model.profiles = self.workspace["profiles"]
        self.model.refresh_labels()
        self.changed()

    def select_person(self, row):
        if self.loading:
            return
        self.selected = self.people.item(row).data(Qt.UserRole) if row >= 2 else None
        self.proxy.speaker = self.selected if row >= 2 else ("" if row == 1 else None)
        self.proxy.invalidate()
        self.refresh_dialogue_details()
        self.loading = True
        profile = self.workspace["profiles"].get(self.selected, {})
        for key, widget in self.fields.items():
            widget.setText(profile.get(key, ""))
            widget.setEnabled(self.selected is not None)
        self.description.setPlainText(profile.get("description", ""))
        self.description.setEnabled(self.selected is not None)
        entry = self.assignments.get(self.selected, {})
        self.engine.setCurrentIndex(max(0, self.engine.findData(str(entry.get("voice_engine_filter", "all")).lower())))
        self.gender.setCurrentIndex(max(0, self.gender.findData(str(entry.get("voice_gender_filter", "any")).lower())))
        self.loading = False
        self.refresh_voices(save_filters=False)
        self.refresh_base_speed_controls()
        self.loading = True
        others = [s for s in self.workspace["profiles"] if self.selected and s != self.selected]
        self.relations.setRowCount(len(others))
        for row, other in enumerate(others):
            color_hex = self._speaker_color_hex(other)
            item = QTableWidgetItem(self.workspace["profiles"][other].get("name") or other)
            item.setData(Qt.UserRole, other)
            item.setFlags(item.flags() & ~Qt.ItemIsEditable)
            item.setIcon(_speaker_dot_icon(color_hex))
            item.setForeground(QColor(color_hex))
            self.relations.setItem(row, 0, item)
            rule = profile.get("relations", {}).get(other, {})
            for col, key in enumerate(("self", "address", "relationship"), 1):
                self.relations.setItem(row, col, QTableWidgetItem(rule.get(key, "")))
        self.loading = False
        self.gui.highlight_timeline_speaker(self.selected or "")

    def profile_changed(self):
        if self.loading or not self.selected:
            return
        profile = self.workspace["profiles"][self.selected]
        profile.update({key: widget.text() for key, widget in self.fields.items()})
        profile["description"] = self.description.toPlainText()
        self.model.pending.update(range(len(self.cues)))
        item = self.people.currentItem()
        count = sum(speaker_of(cue) == self.selected for cue in self.cues)
        item.setText(f"{profile['name'] or self.selected} ({count})")
        target_index = self.target.findData(self.selected)
        if target_index >= 0:
            self.target.setItemText(target_index, profile["name"] or self.selected)
        self.model.refresh_labels()
        self.changed()

    def relations_changed(self, row, col):
        if self.loading or not self.selected or col == 0:
            return
        other = self.relations.item(row, 0).data(Qt.UserRole)
        rule = self.workspace["profiles"][self.selected].setdefault("relations", {}).setdefault(other, {})
        rule[("self", "address", "relationship")[col - 1]] = self.relations.item(row, col).text()
        self.model.pending.update(range(len(self.cues)))
        self.model.refresh_labels()
        self.changed()

    def context_changed(self):
        self.workspace["context"] = self.context.toPlainText()
        self.model.pending.update(range(len(self.cues)))
        self.model.refresh_labels()
        self.changed()

    def refresh_voices(self, *_args, save_filters=True):
        if self.loading:
            return
        entry = self.assignments.get(self.selected, {})
        assigned = entry.get("voice", "")
        self.voice.blockSignals(True)
        self.voice.clear()
        self.voice.addItem(t("Use default voice"), "")
        for label, value in self.gui._voice_display_entries(
            gender=self.gender.currentData(), engine=self.engine.currentData(), include_voice=assigned,
        ):
            self.voice.addItem(label, value)
        self.voice.setCurrentIndex(max(0, self.voice.findData(assigned)))
        self.voice.blockSignals(False)
        if self.selected and save_filters:
            self.assignments.setdefault(self.selected, {}).update(
                voice_engine_filter=self.engine.currentData(), voice_gender_filter=self.gender.currentData(),
            )
            self.changed()

    def voice_changed(self):
        if self.loading or not self.selected:
            return
        self.assignments.setdefault(self.selected, {})["voice"] = self.voice.currentData() or ""
        self.model.pending.update(i for i, cue in enumerate(self.cues) if speaker_of(cue) == self.selected)
        self.model.refresh_labels()
        self.refresh_base_speed_controls()
        self.changed()

    def refresh_base_speed_controls(self):
        has_speaker = self.selected is not None
        entry = self.assignments.get(self.selected, {}) if has_speaker else {}
        speed_val = clamp_base_speed(entry.get("base_speed", 1.0))
        self.base_speed.blockSignals(True)
        self.base_speed.setValue(speed_val)
        self.base_speed.setEnabled(has_speaker)
        self.base_speed.blockSignals(False)
        self.base_speed_reset_btn.setEnabled(has_speaker)
        hint = ""
        if has_speaker:
            default_voice = str(
                self.gui.get_active_voice_name() if hasattr(self.gui, "get_active_voice_name") else ""
            ).strip()
            voice_id = str(entry.get("voice") or default_voice).strip()
            target_lang = str(
                self.gui.get_target_language_code() if hasattr(self.gui, "get_target_language_code") else "vi"
            )
            cached = get_cached_voice_speed(voice_id, target_language=target_lang) if voice_id else None
            if cached:
                hint = t("{rate:.2f} words/s", rate=float(cached.get("units_per_sec", 0.0)))
        self.base_speed_hint.setText(hint)

    def base_speed_changed(self, value: float):
        if self.loading or not self.selected:
            return
        entry = self.assignments.setdefault(self.selected, {})
        speed_val = clamp_base_speed(value)
        if abs(speed_val - 1.0) < 0.005:
            entry.pop("base_speed", None)
        else:
            entry["base_speed"] = speed_val
        self.model.pending.update(i for i, cue in enumerate(self.cues) if speaker_of(cue) == self.selected)
        self.model.refresh_labels()
        self.changed()

    def open_speed_sync_dialog(self):
        dialog = VoiceSpeedSyncDialog(self)
        dialog.exec()

    def filter_text(self, text):
        self.proxy.query = text.strip().casefold()
        self.proxy.invalidate()
        self.refresh_dialogue_details()

    def refresh_dialogue_details(self, *_):
        selection = self.table.selectionModel()
        index = selection.currentIndex()
        if not index.isValid() or not selection.isSelected(index):
            rows = selection.selectedRows()
            index = rows[0] if rows else QModelIndex()
        original, translated = "", ""
        source = self.proxy.mapToSource(index) if index.isValid() else QModelIndex()
        if source.isValid() and 0 <= source.row() < len(self.cues):
            row = source.row()
            cue = self.cues[row]
            original = str(cue.get("original_text") or cue.get("text") or "")
            translated = self.model.translations[row]
        self.original_detail.setPlainText(original)
        self.translated_detail.setPlainText(translated)
        self.translation_panel.setVisible(bool(translated))

    def add_person(self):
        name, ok = QInputDialog.getText(self, t("Add character"), t("Name"))
        if not ok or not name.strip():
            return
        index = 0
        while f"SPEAKER_{index:02d}" in self.workspace["profiles"]:
            index += 1
        self.workspace["profiles"][f"SPEAKER_{index:02d}"] = {"name": name.strip(), "relations": {}}
        self.rebuild_people()
        self.people.setCurrentRow(self.people.count() - 1)

    def move_indexes(self, indexes, target):
        indexes = sorted({index for index in indexes if 0 <= index < len(self.cues)})
        if not indexes or target not in self.workspace["profiles"]:
            return
        log = getattr(self.gui, "log", None)
        if callable(log):
            sources = sorted({speaker_of(self.cues[index]) for index in indexes})
            log(f"[Characters] Moving dialogue cues={len(indexes)} sources={sources} target={target}")
        # Speaker edits can remove every visible row from the proxy filter.
        # Reset before mutating, so Qt retires its selection/persistent indexes
        # before those rows change membership. layoutChanged alone corrupts
        # the proxy's old row mapping and can crash in deferred view updates.
        self.model.beginResetModel()
        try:
            for index in indexes:
                self.cues[index]["speaker"] = target
                self.cues[index].setdefault("metadata", {})["speaker"] = target
                self.model.pending.add(index)
            self.workspace["stale"] = True
        finally:
            self.model.endResetModel()
        self.rebuild_people()
        self.refresh_dialogue_details()
        if callable(log):
            log(f"[Characters] Dialogue moved cues={len(indexes)} target={target}; changes pending save")

    def move_selected(self):
        target = self.target.currentData()
        if target:
            self.move_indexes([self.proxy.mapToSource(i).row() for i in self.table.selectionModel().selectedRows()], target)

    def destination(self):
        choices = [(s, p.get("name") or s) for s, p in self.workspace["profiles"].items() if s != self.selected]
        if not self.selected or not choices:
            return None
        labels = [f"{name} · {speaker}" for speaker, name in choices]
        value, ok = QInputDialog.getItem(self, t("Move all dialogue"), t("Character"), labels, 0, False)
        return choices[labels.index(value)][0] if ok else None

    def move_all(self):
        target = self.destination()
        if target:
            self.move_indexes([i for i, cue in enumerate(self.cues) if speaker_of(cue) == self.selected], target)

    def merge_person(self):
        source = self.selected
        target = self.destination()
        if not target or QMessageBox.question(self, t("Merge characters"), t("Move all dialogue and remove the source profile?")) != QMessageBox.Yes:
            return
        self.move_indexes([i for i, cue in enumerate(self.cues) if speaker_of(cue) == source], target)
        self.workspace["profiles"].pop(source)
        self.assignments.pop(source, None)
        self.workspace["stale"] = True
        for profile in self.workspace["profiles"].values():
            profile.get("relations", {}).pop(source, None)
        self.rebuild_people()

    def play_source(self):
        rows = self.table.selectionModel().selectedRows()
        if not rows:
            return
        cue = self.cues[self.proxy.mapToSource(rows[0]).row()]
        self.preview_end = round(float(cue["end"]) * 1000)
        self.player.setPosition(round(float(cue["start"]) * 1000))
        self.player.play()

    def check_preview_end(self, position):
        if self.preview_end is not None and position >= self.preview_end:
            self.player.pause()
            self.preview_end = None

    def restore(self):
        self.model.beginResetModel()
        try:
            self.workspace, cues, self.assignments = deepcopy(self.initial)
            self.cues[:] = cues
            self.model.profiles = self.workspace["profiles"]
            self.model.pending = set(self.initial_pending)
        finally:
            self.model.endResetModel()
        self.context.blockSignals(True)
        self.context.setPlainText(self.workspace.get("context", ""))
        self.context.blockSignals(False)
        self.rebuild_people()

    def save(self):
        self.workspace["source_signature"] = source_signature(
            self.cues, self.gui.get_source_language_code(), self.gui.get_target_language_code(),
        )
        if not self.controller.save_editor(self.workspace, self.cues, self.assignments):
            return False
        self.initial = deepcopy((self.workspace, self.cues, self.assignments))
        self.initial_pending = set(self.model.pending)
        self.changed()
        return True

    def translate(self):
        indexes = [self.proxy.mapToSource(i).row() for i in self.table.selectionModel().selectedRows()]
        choice = QMessageBox(self)
        choice.setWindowTitle(t("Translate again"))
        choice.setText(t("Choose the dialogue to translate again."))
        all_button = choice.addButton(t("All subtitles"), QMessageBox.AcceptRole)
        selected_button = choice.addButton(t("Selected dialogue"), QMessageBox.AcceptRole)
        selected_button.setEnabled(bool(indexes) and len(self.gui.current_translated_segments or []) == len(self.cues))
        choice.addButton(QMessageBox.Cancel)
        choice.exec()
        if choice.clickedButton() in (all_button, selected_button) and self.save():
            selected = indexes if choice.clickedButton() == selected_button else None
            self.accept()
            self.player.stop()
            self.controller.translate_again(selected)

    def rerun(self, action):
        if self.dirty() and not self.save():
            return
        self.player.stop()
        self.accept()
        action()

    def reject(self):
        if self.dirty():
            result = QMessageBox.question(
                self, t("Unsaved changes"), t("Save changes before closing?"),
                QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel,
            )
            if result == QMessageBox.Cancel or (result == QMessageBox.Save and not self.save()):
                return
        self.player.stop()
        self.gui.highlight_timeline_speaker("")
        super().reject()
