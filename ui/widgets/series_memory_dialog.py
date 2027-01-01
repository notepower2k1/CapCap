"""Review and transfer series knowledge without sharing episode speaker IDs."""
from copy import deepcopy

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout, QHeaderView,
    QInputDialog, QLabel, QLineEdit, QMessageBox, QPlainTextEdit, QPushButton,
    QScrollArea, QTabWidget, QTableWidget, QTableWidgetItem, QToolButton, QVBoxLayout, QWidget)

from i18n import qt_label, t
from services.character_workspace import guidance, source_signature, with_speakers
from services.series_memory import (SeriesMemoryStore, apply_memory, binding_for, current_mapping,
                                   language_key, normalize_aliases, publish_profiles, speaker_readiness, suggest_links)
from ui.help import bind_help, create_help_button
from widgets.series_consistency_panel import SeriesConsistencyPanel


NEW_CHARACTER = "__new_character__"


def fit_choice_message_box(message):
    """QMessageBox's default half-screen limit can squeeze styled long buttons."""
    message.ensurePolished()
    buttons = message.buttons()
    for button in buttons:
        button.ensurePolished()
        button.setMinimumWidth(max(button.sizeHint().width(),
                                   button.fontMetrics().horizontalAdvance(button.text()) + 36))
    button_box = message.findChild(QDialogButtonBox)
    if button_box is None:
        return
    screen = message.screen().availableGeometry()
    available = min(1120, max(320, screen.width() - 80))
    natural = sum(button.minimumWidth() for button in buttons) + 12 * max(0, len(buttons) - 1) + 48
    stacked = natural > available
    button_box.setOrientation(Qt.Vertical if stacked else Qt.Horizontal)
    width = min(available, max(480, max(button.minimumWidth() for button in buttons) + 48) if stacked
                else max(560, natural))
    # QMessageBox computes and fixes its size in showEvent. A label constraint
    # participates in that calculation; resize()/setMinimumWidth() alone does not.
    label = message.findChild(QLabel, "qt_msgbox_label")
    if label is not None:
        label.setWordWrap(True)
        label.setMinimumWidth(max(0, width - 48))


class SeriesMemoryDialog(QDialog):
    def __init__(self, controller):
        super().__init__(controller.gui)
        self.controller, self.gui = controller, controller.gui
        self.root = controller.root()
        self.cues = deepcopy(self.gui.current_segments or [])
        self.source_language = self.gui.get_source_language_code()
        self.target_language = self.gui.get_target_language_code()
        self.source_digest = source_signature(self.cues, self.source_language, self.target_language)
        self.workspace = with_speakers(controller.workspace(), self.cues)
        self.store = SeriesMemoryStore(self.gui.workspace_root)
        self.series, self.loading, self.combos = None, False, {}
        self.suggested_links = {}
        self.links_reviewed = False
        self.preview_timer = QTimer(self)
        self.preview_timer.setSingleShot(True)
        self.preview_timer.setInterval(120)
        self.preview_timer.timeout.connect(self.render_preview)
        self.stale_binding = False
        self.setWindowTitle(t("Series memory"))
        self.setWindowFlag(Qt.WindowMaximizeButtonHint, True)
        self.setMinimumSize(800, 580)
        available = self.screen().availableGeometry()
        self.resize(min(1050, available.width() - 50), min(800, available.height() - 50))
        self.setStyleSheet(
            "QDialog, QWidget#seriesPane { background: #101826; color: #e6eef9; }"
            "QLabel { color: #d8e5f5; }"
            "QTableWidget, QTreeWidget, QPlainTextEdit { background: #142132; color: #e6eef9;"
            " border: 1px solid #30465f; selection-background-color: #285578; }"
            "QHeaderView::section { background: #203249; color: #d8e5f5; padding: 5px; border: 0; }"
            "QToolButton { color: #9fb3ca; background: transparent; border: 0; padding: 6px 0; }"
            "QPushButton#mainActionBtn:disabled { background: #203249; color: #8294a9; border: 0; }"
            "QTabWidget::pane { border: 1px solid #30465f; background: #101826; }"
            "QTabBar::tab { background: #142132; color: #9fb3ca; padding: 7px 14px;"
            " border: 1px solid #30465f; border-bottom: 0; }"
            "QTabBar::tab:selected { background: #203249; color: #e6eef9; }"
            "QTabBar::tab:disabled { color: #5b6d82; }"
            "QGroupBox { border: 1px solid #30465f; border-radius: 4px; margin-top: 8px;"
            " padding-top: 14px; font-weight: bold; color: #e6eef9; }"
            "QGroupBox::title { subcontrol-origin: margin; left: 10px; padding: 0 4px; }"
        )
        outer = QVBoxLayout(self)
        bind_help(self, "series_memory.dialog")
        bar = QHBoxLayout()
        bar.addWidget(QLabel(t("Series")))
        self.selector = QComboBox()
        self.selector.currentIndexChanged.connect(self.select_series)
        bar.addWidget(self.selector, 1)
        self.create_button = QPushButton(t("Create new series"))
        self.create_button.clicked.connect(self.create_series)
        bar.addWidget(self.create_button)
        remove = QPushButton(t("Delete series"))
        remove.clicked.connect(self.delete_series)
        bar.addWidget(remove)
        self.help_btn = create_help_button(self, "series_memory.dialog")
        bar.addWidget(self.help_btn)
        outer.addLayout(bar)
        self.tabs = QTabWidget()
        self.episode_tab = QWidget()
        self.episode_tab.setObjectName("seriesPane")
        ep_layout = QVBoxLayout(self.episode_tab)
        self.active_label = QLabel()
        self.active_label.setTextFormat(Qt.PlainText)
        ep_layout.addWidget(self.active_label)
        helper = QLabel(t("Choose a series, check who each character is, then use it for this episode. Updating the shared memory is a separate action."))
        helper.setWordWrap(True)
        helper.setObjectName("helperLabel")
        ep_layout.addWidget(helper)
        self.empty_series_hint = QLabel(t("No series selected. Choose an existing series above or click 'Create new series' to share character names, voices, and rules across episodes."))
        self.empty_series_hint.setObjectName("helperLabel")
        self.empty_series_hint.setWordWrap(True)
        self.empty_series_hint.setStyleSheet(
            "background: #142132; border: 1px solid #2b4463; border-radius: 6px;"
            " padding: 10px; color: #b7c9e0;"
        )
        ep_layout.addWidget(self.empty_series_hint)
        self.voice_status = QLabel()
        self.voice_status.setWordWrap(True)
        self.voice_status.setTextFormat(Qt.PlainText)
        self.voice_status.setObjectName("helperLabel")
        ep_layout.addWidget(self.voice_status)
        self.requirements = QLabel()
        self.requirements.setWordWrap(True)
        self.requirements.setTextFormat(Qt.PlainText)
        self.requirements.setObjectName("helperLabel")
        ep_layout.addWidget(self.requirements)
        self.detection_button = QPushButton(self.detection_label())
        self.detection_button.clicked.connect(self.request_speakers)
        ep_layout.addWidget(self.detection_button)
        self.links_container = QWidget()
        self.links_container.setObjectName("seriesPane")
        links_layout = QVBoxLayout(self.links_container)
        self.links = QTableWidget(0, 3)
        bind_help(self.links, "series_memory.voice_matching")
        links_layout.addWidget(QLabel(t("Who is this character in the series?")))
        self.links.setHorizontalHeaderLabels([t("Character in this episode"), t("Character in the series"), t("Voice suggestion")])
        self.links.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.links.verticalHeader().setVisible(False)
        self.links.setMinimumHeight(100)
        links_layout.addWidget(self.links, 1)
        links_layout.addWidget(QLabel(t("Content to use for this episode")))
        self.preview = QPlainTextEdit()
        self.preview.setReadOnly(True)
        self.preview.setMinimumHeight(85)
        links_layout.addWidget(self.preview, 1)
        ep_layout.addWidget(self.links_container, 1)
        self.optional_toggle = QToolButton()
        self.optional_toggle.setText(t("Terminology and shared rules (optional)"))
        self.optional_toggle.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.optional_toggle.setCheckable(True)
        self.optional_toggle.setArrowType(Qt.RightArrow)
        ep_layout.addWidget(self.optional_toggle)
        shared = QWidget()
        shared.setObjectName("seriesPane")
        shared_layout = QVBoxLayout(shared)
        form = QFormLayout()
        self.name = QLineEdit()
        self.name.setMaxLength(120)
        self.notes = QPlainTextEdit()
        self.notes.setPlaceholderText(t("Shared facts and translation rules only; keep episode summaries in the project context."))
        self.notes.setMaximumHeight(80)
        form.addRow(t("Series name"), self.name)
        form.addRow(t("Shared rules"), self.notes)
        shared_layout.addLayout(form)
        shared_layout.addWidget(QLabel(t("Character names and accepted variants")))
        self.character_aliases = QTableWidget(0, 2)
        self.character_aliases.setHorizontalHeaderLabels(
            [t("Canonical name"), t("Accepted names / variants (optional)")]
        )
        self.character_aliases.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.character_aliases.verticalHeader().setVisible(False)
        self.character_aliases.setMinimumHeight(80)
        shared_layout.addWidget(self.character_aliases, 1)
        shared_layout.addWidget(QLabel(t("Preferred terminology")))
        self.terms = QTableWidget(0, 3)
        self.terms.setHorizontalHeaderLabels(
            [t("Original term"), t("Preferred translation"), t("Accepted variants (optional)")]
        )
        self.terms.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.terms.verticalHeader().setVisible(False)
        self.terms.setMinimumHeight(90)
        shared_layout.addWidget(self.terms, 1)
        terms_bar = QHBoxLayout()
        add = QPushButton(t("Add term"))
        add.clicked.connect(lambda: self.terms.insertRow(self.terms.rowCount()))
        terms_bar.addWidget(add)
        remove_term = QPushButton(t("Remove term"))
        remove_term.clicked.connect(lambda: self.terms.removeRow(self.terms.currentRow()))
        terms_bar.addWidget(remove_term)
        terms_bar.addStretch()
        shared_layout.addLayout(terms_bar)
        shared_hint = QLabel(t("Edit profiles in Review & edit. Update series memory to share those changes with future episodes."))
        shared_hint.setWordWrap(True)
        shared_layout.addWidget(shared_hint)
        self.optional_panel = QScrollArea()
        self.optional_panel.setWidgetResizable(True)
        self.optional_panel.setWidget(shared)
        self.optional_panel.setMaximumHeight(270)
        self.optional_panel.hide()
        self.optional_toggle.toggled.connect(self.toggle_optional)
        ep_layout.addWidget(self.optional_panel)
        self.tabs.addTab(self.episode_tab, qt_label("Episode & rules"))
        self.consistency_panel = SeriesConsistencyPanel(self)
        self.tabs.addTab(self.consistency_panel, qt_label("Consistency & Find/Replace"))
        self.pronunciation_tab = QWidget()
        self.pronunciation_tab.setObjectName("seriesPane")
        pron_layout = QVBoxLayout(self.pronunciation_tab)
        pron_helper = QLabel(
            t("Shared pronunciation rules inherited by episodes linked to this series. Applies to all TTS engines without changing subtitle text.")
        )
        pron_helper.setWordWrap(True)
        pron_helper.setObjectName("helperLabel")
        pron_layout.addWidget(pron_helper)

        pron_layout.addWidget(QLabel(t("Acronyms")))
        self.pron_acronyms = QTableWidget(0, 2)
        self.pron_acronyms.setHorizontalHeaderLabels([t("Acronym"), t("Transliteration")])
        self.pron_acronyms.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.pron_acronyms.verticalHeader().setVisible(False)
        self.pron_acronyms.setSelectionBehavior(QTableWidget.SelectRows)
        self.pron_acronyms.setMinimumHeight(110)
        pron_layout.addWidget(self.pron_acronyms, 1)
        acro_bar = QHBoxLayout()
        add_acro_btn = QPushButton(t("+ Add Row"))
        add_acro_btn.clicked.connect(lambda: self._add_pronunciation_row(self.pron_acronyms))
        acro_bar.addWidget(add_acro_btn)
        remove_acro_btn = QPushButton(t("Remove Selected"))
        remove_acro_btn.clicked.connect(lambda: self._remove_pronunciation_rows(self.pron_acronyms))
        acro_bar.addWidget(remove_acro_btn)
        acro_bar.addStretch()
        pron_layout.addLayout(acro_bar)

        pron_layout.addWidget(QLabel(t("Non-Vietnamese Words")))
        self.pron_words = QTableWidget(0, 2)
        self.pron_words.setHorizontalHeaderLabels([t("Original"), t("Transliteration")])
        self.pron_words.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.pron_words.verticalHeader().setVisible(False)
        self.pron_words.setSelectionBehavior(QTableWidget.SelectRows)
        self.pron_words.setMinimumHeight(110)
        pron_layout.addWidget(self.pron_words, 1)
        words_bar = QHBoxLayout()
        add_word_btn = QPushButton(t("+ Add Row"))
        add_word_btn.clicked.connect(lambda: self._add_pronunciation_row(self.pron_words))
        words_bar.addWidget(add_word_btn)
        remove_word_btn = QPushButton(t("Remove Selected"))
        remove_word_btn.clicked.connect(lambda: self._remove_pronunciation_rows(self.pron_words))
        words_bar.addWidget(remove_word_btn)
        words_bar.addStretch()
        pron_layout.addLayout(words_bar)

        pron_actions = QHBoxLayout()
        pron_actions.addStretch()
        self.save_pronunciation_btn = QPushButton(t("Save pronunciation dictionary"))
        self.save_pronunciation_btn.setObjectName("mainActionBtn")
        self.save_pronunciation_btn.clicked.connect(self.save_pronunciation_dictionary)
        pron_actions.addWidget(self.save_pronunciation_btn)
        pron_layout.addLayout(pron_actions)

        self.tabs.addTab(self.pronunciation_tab, qt_label("Pronunciation dictionary"))
        outer.addWidget(self.tabs, 1)
        self.status = QLabel()
        self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.PlainText)
        outer.addWidget(self.status)
        actions = QHBoxLayout()
        self.apply_button = QPushButton(t("Use for this episode"))
        bind_help(self.apply_button, "series_memory.use_btn")
        self.apply_button.setObjectName("mainActionBtn")
        self.apply_button.setDefault(True)
        self.apply_button.clicked.connect(self.apply)
        actions.addWidget(self.apply_button)
        self.publish_button = QPushButton(t("Update series memory"))
        bind_help(self.publish_button, "series_memory.update_btn")
        self.publish_button.clicked.connect(self.publish)
        actions.addWidget(self.publish_button)
        self.detach_button = QPushButton(t("Unlink series"))
        self.detach_button.setToolTip(t("Remove shared rules from this project. Already copied character profiles remain editable here."))
        self.detach_button.clicked.connect(self.detach)
        actions.addWidget(self.detach_button)
        actions.addStretch()
        close = QPushButton(t("Close"))
        close.clicked.connect(self.reject)
        actions.addWidget(close)
        outer.addLayout(actions)
        self.name.textChanged.connect(self.update_preview)
        self.notes.textChanged.connect(self.update_preview)
        self.character_aliases.itemChanged.connect(self.update_preview)
        self.terms.itemChanged.connect(self.update_preview)
        from controllers.series_voice_controller import SeriesVoiceController
        self.voice = SeriesVoiceController(self)
        self.reload()

    def toggle_optional(self, expanded):
        self.optional_panel.setVisible(expanded)
        self.optional_toggle.setArrowType(Qt.DownArrow if expanded else Qt.RightArrow)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "optional_panel"):
            self.optional_panel.setMaximumHeight(min(270, max(120, self.height() // 3)))

    def update_active_label(self):
        memory = self.controller.workspace().get("series_memory", {})
        if isinstance(memory, dict) and memory:
            key = ("This episode uses: {name} · revision {revision}" if memory.get("source_signature") == self.source_digest
                   else "Previously used: {name} · revision {revision}. Review the character links again.")
            self.active_label.setText(t(key,
                                       name=memory.get("name", ""), revision=memory.get("revision", 0)))
            if memory.get("shared_only"):
                self.active_label.setText(self.active_label.text() + " · " + t("Only terminology and shared rules"))
        else:
            self.active_label.setText(t("No series memory is applied to this episode yet."))

    def check_project(self):
        if not any(str(cue.get("original_text") or cue.get("text") or "").strip() for cue in self.cues):
            raise ValueError("Create or import a transcript first.")
        if (self.controller.root() != self.root
                or source_signature(self.gui.current_segments or [], self.gui.get_source_language_code(),
                                    self.gui.get_target_language_code()) != self.source_digest):
            raise ValueError("Transcript changed. Reopen the character editor.")
        if self.controller.processing_running():
            raise ValueError("Wait for the current workflow to finish.")

    def detection_label(self):
        state = getattr(self.gui, "current_project_state", None)
        prior = bool(state and (state.settings.get("speaker_diarization_signature")
                               or state.artifacts.get("speaker_diarization")))
        return t("Detect speakers again" if prior else "Detect speakers for this episode")

    def reload(self, preferred=None, mapping=None):
        self.loading = True
        binding = self.gui.current_project_state.settings.get("series_memory_binding", {})
        binding = binding if isinstance(binding, dict) else {}
        snapshot = self.workspace.get("series_memory", {})
        snapshot = snapshot if isinstance(snapshot, dict) else {}
        selected = preferred or binding.get("series_id") or snapshot.get("id")
        self.selector.clear()
        self.selector.addItem(t("Choose a series"), "")
        self.available_series = {series["id"]: series for series in self.store.list()}
        for series in self.available_series.values():
            self.selector.addItem(f'{series["name"]} ({series["target_language"]})', series["id"])
        index = self.selector.findData(selected)
        self.selector.setCurrentIndex(max(0, index))
        self.loading = False
        self.select_series(mapping=mapping, force=True)
        self.update_active_label()

    def select_series(self, _index=None, *, mapping=None, force=False):
        if self.loading:
            return
        if not force and self.shared_dirty():
            if QMessageBox.question(self, t("Series memory"), t("Discard unsaved changes?"),
                                    QMessageBox.Discard | QMessageBox.Cancel) != QMessageBox.Discard:
                self.selector.blockSignals(True)
                self.selector.setCurrentIndex(max(0, self.selector.findData(self.series["id"])))
                self.selector.blockSignals(False)
                return
        self.loading = True
        try:
            selected = self.selector.currentData()
            self.series = self.store.load(selected) if selected else None
            self.name.setText(self.series["name"] if self.series else "")
            self.notes.setPlainText(self.series["notes"] if self.series else "")
            terms = self.series["glossary"] if self.series else []
            self.terms.setRowCount(len(terms))
            for row, term in enumerate(terms):
                for column, key in enumerate(("source", "translation")):
                    self.terms.setItem(row, column, QTableWidgetItem(term[key]))
                self.terms.setItem(row, 2, QTableWidgetItem(", ".join(term.get("aliases") or [])))
            if self.series:
                chars = list((self.series.get("characters") or {}).items())
                self.character_aliases.setRowCount(len(chars))
                for row, (char_id, profile) in enumerate(chars):
                    name_item = QTableWidgetItem(str(profile.get("name") or ""))
                    name_item.setData(Qt.UserRole, char_id)
                    self.character_aliases.setItem(row, 0, name_item)
                    self.character_aliases.setItem(
                        row, 1, QTableWidgetItem(", ".join(profile.get("aliases") or []))
                    )
            else:
                self.character_aliases.setRowCount(0)
            self._load_pronunciation_tables(
                self.series.get("pronunciation_dictionary", {}) if self.series else {}
            )
            self.links.setRowCount(0)
            self.combos = {}
            self.suggested_links = {}
            self.links_reviewed = mapping is not None
            self.voice.manual_links.clear()
            self.stale_binding = False
            if self.series:
                binding = self.gui.current_project_state.settings.get("series_memory_binding", {})
                binding = binding if isinstance(binding, dict) else {}
                if mapping is None:
                    mapping = current_mapping(binding, self.series, self.cues, self.source_language, self.target_language)
                    self.stale_binding = bool(not mapping and binding.get("speaker_map")
                                              and binding.get("series_id") == self.series["id"])
                    reviewed = (binding.get("series_id") == self.series["id"]
                                and binding.get("source_signature") == self.source_digest
                                and mapping == binding.get("speaker_map"))
                    self.links_reviewed = reviewed
                    if (not reviewed and not self.stale_binding
                            and language_key(self.series["target_language"]) == language_key(self.target_language)):
                        self.suggested_links = suggest_links(self.workspace, self.series)
                        mapping = self.suggested_links
                for speaker, profile in self.workspace["profiles"].items():
                    row = self.links.rowCount()
                    self.links.insertRow(row)
                    item = QTableWidgetItem(f'{profile.get("name") or speaker} ({speaker})')
                    item.setFlags(item.flags() & ~Qt.ItemIsEditable)
                    self.links.setItem(row, 0, item)
                    combo = QComboBox()
                    combo.addItem(t("Not linked"), "")
                    combo.addItem(t("Create a new series character"), NEW_CHARACTER)
                    for character, saved in self.series["characters"].items():
                        label = saved.get("name") or character[:8]
                        if self.suggested_links.get(speaker) == character:
                            label = t("{name} (suggested)", name=label)
                        combo.addItem(label, character)
                    combo.setCurrentIndex(max(0, combo.findData(mapping.get(speaker, ""))))
                    combo.currentIndexChanged.connect(lambda _index, speaker=speaker: self.link_changed(speaker))
                    self.links.setCellWidget(row, 1, combo)
                    self.combos[speaker] = combo
                    item = QTableWidgetItem(t("Suggested by name") if speaker in self.suggested_links else "")
                    item.setFlags(item.flags() & ~Qt.ItemIsEditable)
                    self.links.setItem(row, 2, item)
        except (OSError, ValueError, TypeError) as exc:
            self.series = None
            self._load_pronunciation_tables({})
            self.status.setText(t(str(exc)))
        finally:
            self.loading = False
        self.voice.refresh()
        self.render_preview()
        self.consistency_panel.set_series(self.series)
        self.tabs.setTabEnabled(1, self.series is not None)
        self.tabs.setTabEnabled(2, self.series is not None)
        if self.series is None and self.tabs.currentIndex() in (1, 2):
            self.tabs.setCurrentIndex(0)
        self._update_empty_series_state()

    def _update_empty_series_state(self):
        has_series = self.series is not None
        self.empty_series_hint.setVisible(not has_series)
        self.links_container.setVisible(has_series)

    def draft(self):
        data = deepcopy(self.series)
        data["name"] = self.name.text().strip()
        data["notes"] = self.notes.toPlainText().strip()
        data["glossary"] = []
        for row in range(self.terms.rowCount()):
            values = [self.terms.item(row, column).text().strip() if self.terms.item(row, column) else "" for column in range(3)]
            if any(values):
                if not values[0] or not values[1]:
                    raise ValueError("Fill in both the original term and its translation.")
                entry = dict(source=values[0], translation=values[1])
                aliases = normalize_aliases(values[2], exclude=values[1])
                if aliases:
                    entry["aliases"] = aliases
                data["glossary"].append(entry)
        for row in range(self.character_aliases.rowCount()):
            item0 = self.character_aliases.item(row, 0)
            if item0 is None:
                continue
            char_id = item0.data(Qt.UserRole)
            if not char_id or char_id not in data["characters"]:
                continue
            profile = data["characters"][char_id]
            canon_name = item0.text().strip()
            if canon_name:
                profile["name"] = canon_name
            elif "name" in profile:
                profile["name"] = ""
            item1 = self.character_aliases.item(row, 1)
            alias_text = item1.text().strip() if item1 is not None else ""
            aliases = normalize_aliases(alias_text, exclude=profile.get("name", ""))
            if aliases:
                profile["aliases"] = aliases
            elif "aliases" in profile and profile["aliases"] == []:
                pass
            else:
                profile.pop("aliases", None)
        pron_dict = self._draft_pronunciation_dictionary()
        if pron_dict["acronyms"] or pron_dict["non_vietnamese_words"] or "pronunciation_dictionary" in data:
            data["pronunciation_dictionary"] = pron_dict
        return data

    @staticmethod
    def _add_pronunciation_row(table: QTableWidget) -> None:
        row = table.rowCount()
        table.insertRow(row)
        table.setItem(row, 0, QTableWidgetItem(""))
        table.setItem(row, 1, QTableWidgetItem(""))
        table.scrollToBottom()

    @staticmethod
    def _remove_pronunciation_rows(table: QTableWidget) -> None:
        rows = sorted({idx.row() for idx in table.selectedIndexes()}, reverse=True)
        if not rows and table.currentRow() >= 0:
            rows = [table.currentRow()]
        for row in rows:
            table.removeRow(row)

    def _load_pronunciation_tables(self, dictionary) -> None:
        mapping = dictionary if isinstance(dictionary, dict) else {}
        specs = (
            ("acronyms", self.pron_acronyms, ("acronym", "original", "word", "source", "text", "key")),
            ("non_vietnamese_words", self.pron_words, ("original", "word", "acronym", "source", "text", "key")),
        )
        value_fields = ("transliteration", "pronunciation", "vietnamese_pronunciation", "replacement", "value")
        for bucket, table, key_fields in specs:
            entries = mapping.get(bucket, [])
            if isinstance(entries, dict):
                entries = [entries]
            table.setRowCount(0)
            for entry in entries if isinstance(entries, (list, tuple)) else ():
                if not isinstance(entry, dict):
                    continue
                col_a = next((str(entry.get(k) or "").strip() for k in key_fields if str(entry.get(k) or "").strip()), "")
                col_b = next((str(entry.get(k) or "").strip() for k in value_fields if str(entry.get(k) or "").strip()), "")
                if col_a or col_b:
                    row = table.rowCount()
                    table.insertRow(row)
                    table.setItem(row, 0, QTableWidgetItem(col_a))
                    table.setItem(row, 1, QTableWidgetItem(col_b))

    def _draft_pronunciation_dictionary(self) -> dict:
        def _collect(table: QTableWidget, col_a: str, col_b: str) -> list[dict]:
            rows = []
            for row in range(table.rowCount()):
                item0 = table.item(row, 0)
                item1 = table.item(row, 1)
                a = item0.text().strip() if item0 is not None else ""
                b = item1.text().strip() if item1 is not None else ""
                if a and b:
                    rows.append({col_a: a, col_b: b})
            return rows

        return {
            "acronyms": _collect(self.pron_acronyms, "acronym", "transliteration"),
            "non_vietnamese_words": _collect(self.pron_words, "original", "transliteration"),
        }

    def save_pronunciation_dictionary(self) -> None:
        if not self.series:
            return
        try:
            self.check_project()
            data = self.draft()
            self.series = self.store.save(data, expected_revision=self.series["revision"])
            try:
                from tts_processor import reset_vietnamese_normalizer_cache
                reset_vietnamese_normalizer_cache()
            except Exception:
                pass
            self.gui._voiceover_force_refresh = True
            self.gui._pending_voice_signature = ""
            if hasattr(self.gui, "refresh_ui_state"):
                self.gui.refresh_ui_state()
            self.reload(self.series["id"], self.selected_links()[0])
            self.status.setText(t("Series pronunciation dictionary saved."))
        except (OSError, ValueError, TypeError) as exc:
            self.show_error(exc)

    def add_accepted_variant(self, target_type: str, target_key: str, variant: str) -> bool:
        if not self.series:
            return False
        variant_text = str(variant or "").strip()
        if not variant_text:
            return False
        updated = False
        if target_type == "character":
            for row in range(self.character_aliases.rowCount()):
                item0 = self.character_aliases.item(row, 0)
                if item0 is None or item0.data(Qt.UserRole) != target_key:
                    continue
                canon = item0.text().strip()
                item1 = self.character_aliases.item(row, 1)
                existing = normalize_aliases(item1.text() if item1 is not None else "", exclude=canon)
                merged = normalize_aliases([*existing, variant_text], exclude=canon)
                if len(merged) <= len(existing):
                    return False
                if item1 is None:
                    item1 = QTableWidgetItem()
                    self.character_aliases.setItem(row, 1, item1)
                item1.setText(", ".join(merged))
                updated = True
                break
        elif target_type == "glossary":
            key_cf = str(target_key or "").strip().casefold()
            for row in range(self.terms.rowCount()):
                item0 = self.terms.item(row, 0)
                if item0 is None or item0.text().strip().casefold() != key_cf:
                    continue
                item1 = self.terms.item(row, 1)
                translation = item1.text().strip() if item1 is not None else ""
                item2 = self.terms.item(row, 2)
                existing = normalize_aliases(item2.text() if item2 is not None else "", exclude=translation)
                merged = normalize_aliases([*existing, variant_text], exclude=translation)
                if len(merged) <= len(existing):
                    return False
                if item2 is None:
                    item2 = QTableWidgetItem()
                    self.terms.setItem(row, 2, item2)
                item2.setText(", ".join(merged))
                updated = True
                break
        if not updated:
            return False
        self.optional_toggle.setChecked(True)
        self.render_preview()
        return True

    def shared_dirty(self):
        if self.series is None:
            return False
        try:
            return self.draft() != self.series
        except ValueError:
            return True

    def selected_links(self):
        mapping = {speaker: combo.currentData() for speaker, combo in self.combos.items() if combo.currentData()}
        create = [speaker for speaker, value in mapping.items() if value == NEW_CHARACTER]
        return {speaker: value for speaker, value in mapping.items() if value != NEW_CHARACTER}, create

    def link_changed(self, speaker):
        if self.loading:
            return
        self.suggested_links.pop(speaker, None)
        self.voice.manual_links.add(speaker)
        self.voice.refresh()
        self.update_preview()

    def confirm_suggestions(self):
        if not self.suggested_links:
            return True
        answer = QMessageBox.question(self, t("Confirm characters"),
            t("{count} character choices were suggested by voice or name, including possible new characters. Have you checked them?",
              count=len(self.suggested_links)), QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if answer != QMessageBox.Yes:
            return False
        self.suggested_links = {}
        return True

    def update_preview(self, *_):
        if not self.loading:
            self.preview_timer.start()

    def render_preview(self):
        if self.loading:
            return
        self._update_empty_series_state()
        self.publish_button.setEnabled(self.series is not None and not self.voice.busy)
        self.create_button.setEnabled(not self.voice.busy)
        self.apply_button.setEnabled(self.series is not None)
        self.optional_panel.setEnabled(self.series is not None)
        mapping, _ = self.selected_links()
        readiness = speaker_readiness(self.cues, mapping)
        is_ocr = self.gui.get_transcription_engine() == "ocr"
        notes = [t("Transcript → speaker labels → confirm characters → use for this episode. Re-analyzing context is optional.")]
        if not readiness["total"]:
            notes = [t("Create or import a transcript first.")]
        elif readiness["missing"] == readiness["total"]:
            notes.append(t("No dialogue has a speaker label. Detect speakers or assign labels manually to use character addressing rules."))
        elif readiness["missing"]:
            notes.append(t("{missing}/{total} cues have no speaker label. Character addressing rules cannot be applied reliably to those cues.",
                           missing=readiness["missing"], total=readiness["total"]))
        if is_ocr:
            notes.append(t("OCR subtitles: you can detect speakers from the video's audio track, assign labels manually in Review & edit, or use only terminology and shared rules."))
        if readiness["unlinked"] and self.series:
            notes.append(t("{count} speakers in this episode have no series character selected.", count=len(readiness["unlinked"])))
        self.requirements.setText("\n".join(notes))
        self.detection_button.setVisible(bool(readiness["total"] and readiness["missing"]))
        self.detection_button.setText(self.detection_label())
        self.detection_button.setToolTip(t("Optional: reruns speaker detection for the entire episode. You can instead label the missing cues manually."))
        self.apply_button.setEnabled(self.series is not None and bool(readiness["total"]))
        if not self.series:
            self.preview.clear()
            self.status.setText(t("Create or choose a series to reuse character names and addressing rules."))
            return
        try:
            mapping, create = self.selected_links()
            data = self.draft()
            binding = binding_for(data, mapping, self.cues, self.source_language, self.target_language)
            preview = guidance(apply_memory(self.workspace, data, binding, self.cues,
                                           self.source_language, self.target_language))
            self.preview.setPlainText(preview.replace("### Reviewed series terminology and rules", t("Shared rules")))
            status = t("{selected} characters selected; {new} new characters. Memory revision {revision}.",
                       selected=len(mapping), new=len(create), revision=self.series["revision"])
            if self.stale_binding:
                status = t("Transcript or speaker labels changed. Review the character links again.") + "\n" + status
            elif self.suggested_links:
                status += "\n" + t("Voice and name suggestions need your confirmation before use.")
            self.status.setText(status)
        except (ValueError, TypeError) as exc:
            self.preview.clear()
            self.status.setText(t(str(exc)))

    def close_for_review(self, action):
        self.check_project()
        if self.shared_dirty() and QMessageBox.question(self, t("Series memory"), t("Discard unsaved changes?"),
                    QMessageBox.Discard | QMessageBox.Cancel) != QMessageBox.Discard:
            return
        super().reject()
        QTimer.singleShot(0, action)

    def request_speakers(self):
        try:
            self.check_project()
            # Close first so the existing analysis popup can own the UI. Nothing
            # is applied and no character-context analysis is requested here.
            self.close_for_review(lambda: self.controller.run(speakers=True, context=False))
        except (OSError, ValueError) as exc:
            self.show_error(exc)

    def choose_readiness_action(self, readiness, *, has_common):
        from widgets.series_action_dialog import SeriesActionDialog
        message = SeriesActionDialog(self)
        message.setWindowTitle(t("Check speaker labels"))
        if readiness["missing"]:
            message.setText(t("{missing}/{total} cues have no speaker label. Detect speakers or review labels before using character addressing rules.",
                              missing=readiness["missing"], total=readiness["total"]))
        else:
            message.setText(t("{count} speakers have no series character selected. Only the selected characters will receive saved profiles and addressing rules.",
                              count=len(readiness["unlinked"])))
        detect = None
        if readiness["missing"]:
            detect = message.addButton(self.detection_label(), QMessageBox.ActionRole)
            detect.setToolTip(t("Optional: reruns speaker detection for the entire episode. You can instead label the missing cues manually."))
        edit = message.addButton(t("Edit speaker labels"), QMessageBox.ActionRole) if readiness["missing"] else None
        use_selected = None
        if readiness["speakers"] and self.selected_links()[0]:
            use_selected = message.addButton(t("Use selected characters only"), QMessageBox.AcceptRole)
        common = message.addButton(t("Only terminology and shared rules"), QMessageBox.ActionRole)
        common.setEnabled(has_common)
        if not has_common:
            common.setToolTip(t("This series has no terminology or shared rules yet."))
        back = message.addButton(t("Back to character selection"), QMessageBox.RejectRole)
        message.setDefaultButton(back)
        message.setEscapeButton(back)
        message.exec()
        clicked = message.clickedButton()
        if detect is not None and clicked is detect:
            return "detect"
        if edit is not None and clicked is edit:
            return "edit"
        if use_selected is not None and clicked is use_selected:
            return "selected"
        return "shared" if clicked is common else "review"

    def checked_application(self, series, mapping):
        readiness = speaker_readiness(self.cues, mapping)
        if not readiness["missing"] and not readiness["unlinked"]:
            return mapping, False
        has_common = bool(series["notes"].strip() or series["glossary"])
        action = self.choose_readiness_action(readiness, has_common=has_common)
        if action == "detect":
            self.request_speakers()
            return None
        if action == "edit":
            self.close_for_review(self.controller.open_editor)
            return None
        if action == "shared":
            if not has_common:
                raise ValueError("This series has no terminology or shared rules yet.")
            return {}, True
        if action == "selected":
            active = {speaker: character for speaker, character in mapping.items() if speaker in readiness["speakers"]}
            return (active, False) if active else None
        return None

    def choose_series_action(self):
        choice = QMessageBox(self)
        choice.setWindowTitle(t("Series memory"))
        choice.setText(t("Is this episode part of an existing series, or do you want to create a separate series?"))
        existing = choice.addButton(t("Use an existing series"), QMessageBox.AcceptRole)
        create = choice.addButton(t("Create a new series from this episode"), QMessageBox.ActionRole)
        cancel = choice.addButton(t("Cancel"), QMessageBox.RejectRole)
        compatible = [series for series in self.available_series.values()
                      if language_key(series["target_language"]) == language_key(self.target_language)]
        existing.setEnabled(bool(compatible))
        choice.setDefaultButton(existing if compatible else create)
        choice.setEscapeButton(cancel)
        fit_choice_message_box(choice)
        choice.exec()
        return "existing" if choice.clickedButton() is existing else "create" if choice.clickedButton() is create else None

    def create_series(self):
        try:
            self.check_project()
            if self.voice.busy:
                return
            action = self.choose_series_action()
            if action == "existing":
                if self.series is None or language_key(self.series["target_language"]) != language_key(self.target_language):
                    target = next((series["id"] for series in self.available_series.values()
                                   if language_key(series["target_language"]) == language_key(self.target_language)), "")
                    self.selector.setCurrentIndex(max(0, self.selector.findData(target)))
                self.selector.setFocus()
                return
            if action != "create":
                return
            if self.shared_dirty() and QMessageBox.question(self, t("Series memory"), t("Discard unsaved changes?"),
                        QMessageBox.Discard | QMessageBox.Cancel) != QMessageBox.Discard:
                return
            name, ok = QInputDialog.getText(self, t("Create new series"), t("Series name"))
            if not ok or not name.strip():
                return
            data, mapping = self.store.create_from_workspace(name, self.target_language, self.workspace,
                                                            voice_samples=self.voice.samples)
            self.series = data
            self.reload(data["id"], mapping)
            checked = self.checked_application(data, mapping) if mapping else None
            applied = self.apply_snapshot(data, checked[0], shared_only=checked[1], close=False) if checked else False
            self.status.setText(t("Series created and used for this episode.") if applied
                                else t("Series created. Add shared rules or characters before using it."))
        except (OSError, ValueError) as exc:
            self.show_error(exc)

    def publish(self):
        try:
            self.check_project()
            if self.voice.busy:
                return
            if not self.series:
                return
            mapping, create = self.selected_links()
            if not self.confirm_suggestions():
                return
            data, mapping = publish_profiles(self.draft(), self.workspace, mapping, create_speakers=create)
            from services.speaker_identity import enroll_samples
            data = enroll_samples(data, mapping, self.voice.samples)
            binding_for(data, mapping, self.cues, self.source_language, self.target_language)
            self.series = self.store.save(data, expected_revision=self.series["revision"])
            try:
                self.controller.set_series_binding(binding_for(self.series, mapping, self.cues,
                                                              self.source_language, self.target_language))
            finally:
                self.reload(self.series["id"], mapping)
            self.status.setText(t("Series memory updated. Use for this episode to apply the changes here."))
        except (OSError, ValueError, TypeError) as exc:
            self.show_error(exc)

    def apply(self):
        try:
            self.check_project()
            if not self.series:
                return
            mapping, create = self.selected_links()
            if self.shared_dirty() or create:
                raise ValueError("Update series memory to save shared changes and new characters first.")
            latest = self.store.load(self.series["id"])
            if latest["revision"] != self.series["revision"]:
                raise ValueError("Series memory changed. Reopen it before saving.")
            binding_for(latest, mapping, self.cues, self.source_language, self.target_language)
            checked = self.checked_application(latest, mapping)
            if checked and (checked[1] or self.confirm_suggestions()):
                if not checked[0] and not latest["notes"].strip() and not latest["glossary"]:
                    raise ValueError("Link a character or add shared rules before applying.")
                self.apply_snapshot(latest, checked[0], shared_only=checked[1])
        except (OSError, ValueError, TypeError) as exc:
            self.show_error(exc)

    def apply_snapshot(self, series, mapping, *, shared_only=False, close=True):
        binding = binding_for(series, mapping, self.cues, self.source_language, self.target_language)
        workspace = apply_memory(self.workspace, series, binding, self.cues, self.source_language, self.target_language,
                                 shared_only=shared_only)
        if not self.controller.save_editor(workspace, self.cues, deepcopy(self.gui._speaker_voice_assignments())):
            return False
        self.controller.set_series_binding(binding)
        self.workspace = with_speakers(self.controller.workspace(), self.cues)
        self.update_active_label()
        print(f'[Series Memory] Applied id={series["id"]} revision={series["revision"]} linked={len(mapping)}', flush=True)
        if close:
            self.accept()
        return True

    def detach(self):
        try:
            self.check_project()
            workspace = deepcopy(self.workspace)
            workspace.pop("series_memory", None)
            if self.controller.save_editor(workspace, self.cues, deepcopy(self.gui._speaker_voice_assignments())):
                self.controller.set_series_binding({})
                self.accept()
        except (OSError, ValueError) as exc:
            self.show_error(exc)

    def delete_series(self):
        if not self.series:
            return
        if QMessageBox.question(self, t("Delete series"), t("Delete this shared memory? Existing project snapshots will be kept.")) != QMessageBox.Yes:
            return
        try:
            self.check_project()
            self.store.delete(self.series["id"], expected_revision=self.series["revision"])
            self.reload()
        except (OSError, ValueError) as exc:
            self.show_error(exc)

    def show_error(self, error):
        print(f"[Series Memory] Operation failed: {type(error).__name__}", flush=True)
        QMessageBox.warning(self, t("Series memory"), t(str(error)))

    def reject(self):
        if self.shared_dirty() and QMessageBox.question(self, t("Series memory"), t("Discard unsaved changes?"),
                    QMessageBox.Discard | QMessageBox.Cancel) != QMessageBox.Discard:
            return
        super().reject()
