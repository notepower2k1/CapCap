"""Side-by-side Hybrid OCR + STT transcript comparison and merge dialog."""
from __future__ import annotations

from copy import deepcopy
import json
import os

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QColor
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
from PySide6.QtMultimediaWidgets import QVideoWidget
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QSplitter,
    QStyledItemDelegate,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

try:
    from i18n import t
except ImportError:
    from ui.i18n import t

try:
    from language_support import SENSEVOICE_LANGUAGES, SOURCE_LANGUAGES
except ImportError:
    from app.language_support import SENSEVOICE_LANGUAGES, SOURCE_LANGUAGES

try:
    from utils.capcut_notice import watch_capcut_selection
except ImportError:
    from ui.utils.capcut_notice import watch_capcut_selection

try:
    from worker_adapters.processing_workers import AlternateRangeTranscriptionWorker
except ImportError:
    from ui.worker_adapters.processing_workers import AlternateRangeTranscriptionWorker

try:
    from services.hybrid_transcript import (
        _resolve_cluster_choice,
        compare_ocr_and_stt,
        load_hybrid_backup,
        load_source_transcript,
        merge_hybrid_clusters,
        save_hybrid_backup,
        save_source_transcript,
    )
except ImportError:
    from app.services.hybrid_transcript import (
        _resolve_cluster_choice,
        compare_ocr_and_stt,
        load_hybrid_backup,
        load_source_transcript,
        merge_hybrid_clusters,
        save_hybrid_backup,
        save_source_transcript,
    )

try:
    from subtitle_builder import generate_srt
except ImportError:
    from app.subtitle_builder import generate_srt


_GROUP_META: dict[str, tuple[str, str]] = {
    "conflict": ("Conflict", "#fbbf24"),
    "stt_only": ("STT only (missed by OCR)", "#38bdf8"),
    "ocr_only_speech": ("OCR only (speech present)", "#c084fc"),
    "ocr_only_screen": ("On-screen text (no speech)", "#94a3b8"),
    "agreed": ("Agreed", "#4ade80"),
}


def _fmt_ts(seconds: float) -> str:
    """Format seconds as MM:SS.d (or H:MM:SS.d) for compact display."""
    sec = max(0.0, float(seconds or 0.0))
    hours = int(sec // 3600)
    mins = int((sec % 3600) // 60)
    rem = sec % 60.0
    if hours > 0:
        return f"{hours}:{mins:02d}:{rem:04.1f}"
    return f"{mins:02d}:{rem:04.1f}"


def _format_time_range(start: float, end: float) -> str:
    return f"{_fmt_ts(start)} – {_fmt_ts(end)}"


class _DecisionComboDelegate(QStyledItemDelegate):
    """Lightweight combo delegate instantiated only when editing column 4."""

    def __init__(self, dialog: HybridTranscriptDialog, parent=None):
        super().__init__(parent)
        self.dialog = dialog

    def createEditor(self, parent, option, index):
        item0 = self.dialog.table.item(index.row(), 0)
        cid = str(item0.data(Qt.UserRole) or "") if item0 is not None else ""
        cluster = self.dialog._cluster_by_id(cid)
        if not cluster:
            return None
        combo = QComboBox(parent)
        for choice_key, label in self.dialog._decision_options(cluster):
            combo.addItem(label, choice_key)
        combo.activated.connect(
            lambda _idx, ed=combo: (self.commitData.emit(ed), self.closeEditor.emit(ed))
        )
        return combo

    def setEditorData(self, editor, index):
        current_key = str(index.data(Qt.UserRole) or "")
        idx = editor.findData(current_key)
        if idx >= 0:
            editor.setCurrentIndex(idx)
        QTimer.singleShot(0, editor, editor.showPopup)

    def setModelData(self, editor, model, index):
        choice_key = str(editor.currentData() or "")
        if not choice_key:
            return
        item0 = self.dialog.table.item(index.row(), 0)
        cid = str(item0.data(Qt.UserRole) or "") if item0 is not None else ""
        if cid:
            self.dialog._set_cluster_decision(cid, choice_key, row=index.row())


class HybridTranscriptDialog(QDialog):
    """Compare OCR and STT transcripts side-by-side and merge dialogue cues."""

    def __init__(self, gui, parent=None):
        qt_parent = parent if isinstance(parent, QWidget) else (gui if isinstance(gui, QWidget) else None)
        super().__init__(qt_parent)
        self.gui = gui
        self.state = getattr(gui, "current_project_state", None)
        self.project_root = str(getattr(self.state, "project_root", "") or "")
        engine = str(gui.get_transcription_engine() or "").strip().lower()
        self.primary_source = "ocr" if engine == "ocr" else "stt"
        self.opposite_source = "stt" if self.primary_source == "ocr" else "ocr"

        self.primary_segments = deepcopy(list(getattr(gui, "current_segments", None) or []))
        self.ocr_segments: list[dict] = []
        self.stt_segments: list[dict] = []
        self._opposite_loaded = False

        self.comparison: dict | None = None
        self._clusters_by_id: dict[str, dict] = {}
        self.choices: dict[str, str] = {}
        self.custom_texts: dict[str, str] = {}
        self.worker: AlternateRangeTranscriptionWorker | None = None
        self._active_cluster_id = ""
        self._updating_ui = False

        self._load_initial_sources()

        self.setWindowTitle(t("Hybrid OCR + STT Comparison"))
        self.setWindowFlag(Qt.WindowMaximizeButtonHint, True)
        self.setMinimumSize(860, 620)
        screen = self.screen()
        if screen is not None:
            avail = screen.availableGeometry()
            self.resize(min(1280, max(960, avail.width() - 60)), min(780, max(620, avail.height() - 60)))
        else:
            self.resize(1160, 720)

        self.setStyleSheet(
            "QDialog { background: #101826; color: #e6eef9; }"
            "QLabel { color: #d8e5f5; }"
            "QFrame#runnerCard { background: #142132; border: 1px solid #30465f; border-radius: 8px; }"
            "QFrame#previewCard { background: #142132; border: 1px solid #30465f; border-radius: 8px; }"
            "QTableWidget, QLineEdit { background: #142132; color: #e6eef9; "
            "border: 1px solid #30465f; selection-background-color: #285578; }"
            "QHeaderView::section { background: #203249; color: #d8e5f5; padding: 6px; border: 0; }"
            "QComboBox { background: #18273b; color: #e6eef9; border: 1px solid #30465f; "
            "padding: 3px 8px; min-height: 26px; }"
            "QPushButton { background: #1d324c; color: #e6eef9; border: 1px solid #365273; "
            "border-radius: 5px; padding: 5px 12px; min-height: 26px; }"
            "QPushButton:hover { background: #254162; }"
            "QPushButton:disabled { background: #182332; color: #6f849d; border-color: #263649; }"
            "QPushButton#primaryActionBtn { background: #0e7490; border-color: #22d3ee; font-weight: 600; }"
            "QPushButton#primaryActionBtn:hover { background: #0891b2; }"
            "QPushButton#primaryActionBtn:disabled { background: #182332; color: #6f849d; border-color: #263649; }"
        )

        self._build_ui()

        self._clip_source_path: str = ""
        self._clip_end_ms: int | None = None
        self._pending_clip_seek_ms: int | None = None
        self._pending_preview_seek_ms: int | None = None
        self._playing_cluster_id: str = ""
        self._preview_seek_timer = QTimer(self)
        self._preview_seek_timer.setSingleShot(True)
        self._preview_seek_timer.setInterval(150)
        self._preview_seek_timer.timeout.connect(self._seek_preview_frame_for_selected_cluster)
        self._clip_player = QMediaPlayer(self)
        self._clip_audio = QAudioOutput(self)
        self._clip_audio.setVolume(1.0)
        self._clip_audio.setMuted(False)
        try:
            from PySide6.QtMultimedia import QMediaDevices

            self._clip_audio.setDevice(QMediaDevices.defaultAudioOutput())
        except Exception:
            pass
        self._clip_player.setAudioOutput(self._clip_audio)
        self._clip_player.setVideoOutput(self.video_widget)
        self._clip_player.positionChanged.connect(self._on_clip_position_changed)
        self._clip_player.mediaStatusChanged.connect(self._on_clip_media_status_changed)
        self._clip_player.playbackStateChanged.connect(self._on_clip_playback_state_changed)
        self._clip_player.errorOccurred.connect(self._on_clip_error)

        has_video = bool(self._video_file_path())
        self.preview_panel.setVisible(has_video)
        self.toggle_preview_btn.setChecked(has_video)
        self.toggle_preview_btn.setText(t("Hide video") if has_video else t("Show video"))
        self.toggle_preview_btn.setEnabled(bool(self._clip_media_path()))

        self._init_initial_state()
        QTimer.singleShot(0, self, self._preload_clip_source_if_visible)

    def _load_initial_sources(self) -> None:
        if self.project_root:
            if not self.primary_segments:
                cached_primary = load_source_transcript(self.project_root, self.primary_source)
                if cached_primary and cached_primary.get("segments"):
                    self.primary_segments = deepcopy(cached_primary["segments"])
            elif load_source_transcript(self.project_root, self.primary_source) is None:
                try:
                    save_source_transcript(
                        self.project_root,
                        self.primary_source,
                        self.primary_segments,
                        engine=str(self.gui.get_transcription_engine() or ""),
                    )
                except OSError:
                    pass

            cached_opposite = load_source_transcript(self.project_root, self.opposite_source)
            if cached_opposite is not None and isinstance(cached_opposite.get("segments"), list):
                if self.opposite_source == "ocr":
                    self.ocr_segments = deepcopy(cached_opposite["segments"])
                else:
                    self.stt_segments = deepcopy(cached_opposite["segments"])
                self._opposite_loaded = True

        if self.primary_source == "ocr":
            self.ocr_segments = deepcopy(self.primary_segments)
        else:
            self.stt_segments = deepcopy(self.primary_segments)

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(14, 14, 14, 14)
        root.setSpacing(10)

        # Top Section — Source & Opposite Engine Selector
        runner_card = QFrame(self)
        runner_card.setObjectName("runnerCard")
        runner_layout = QVBoxLayout(runner_card)
        runner_layout.setContentsMargins(12, 10, 12, 10)
        runner_layout.setSpacing(8)

        self.primary_label = QLabel(self)
        self.primary_label.setStyleSheet("font-weight: 600; color: #93c5fd;")
        runner_layout.addWidget(self.primary_label)

        controls_row = QHBoxLayout()
        controls_row.setSpacing(8)

        self._build_opposite_controls(controls_row)

        self.run_btn = QPushButton(self)
        self.run_btn.setObjectName("primaryActionBtn")
        self.run_btn.clicked.connect(self.run_opposite_source)
        controls_row.addWidget(self.run_btn)

        self.cancel_run_btn = QPushButton(t("Cancel"), self)
        self.cancel_run_btn.setVisible(False)
        self.cancel_run_btn.clicked.connect(self._cancel_worker)
        controls_row.addWidget(self.cancel_run_btn)
        controls_row.addStretch()

        runner_layout.addLayout(controls_row)

        if self.opposite_source == "ocr":
            ocr_region_row = QHBoxLayout()
            ocr_region_row.setSpacing(8)
            self.ocr_region_status_label = QLabel(self)
            self.ocr_region_status_label.setTextFormat(Qt.PlainText)
            self.ocr_region_status_label.setStyleSheet("color: #9fb3ca;")
            ocr_region_row.addWidget(self.ocr_region_status_label)
            self.edit_ocr_region_btn = QPushButton(t("Edit OCR region"), self)
            self.edit_ocr_region_btn.clicked.connect(self._open_ocr_region_editor)
            ocr_region_row.addWidget(self.edit_ocr_region_btn)
            self.detect_ocr_region_btn = QPushButton(t("Find subtitle region"), self)
            self.detect_ocr_region_btn.clicked.connect(self._detect_ocr_region)
            ocr_region_row.addWidget(self.detect_ocr_region_btn)
            ocr_region_row.addStretch()
            runner_layout.addLayout(ocr_region_row)

        self.progress_bar = QProgressBar(self)
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setVisible(False)
        runner_layout.addWidget(self.progress_bar)

        self.run_status = QLabel(self)
        self.run_status.setTextFormat(Qt.PlainText)
        self.run_status.setWordWrap(True)
        self.run_status.setStyleSheet("color: #9fb3ca;")
        runner_layout.addWidget(self.run_status)

        root.addWidget(runner_card)

        # Middle Section — Filter, Preset & 5-Group Table
        toolbar = QHBoxLayout()
        toolbar.setSpacing(8)

        toolbar.addWidget(QLabel(t("Filter:"), self))
        self.filter_combo = QComboBox(self)
        self.filter_combo.addItem(t("Conflict"), "conflict")
        self.filter_combo.addItem(t("Needs review (Conflict / Missing)"), "review")
        self.filter_combo.addItem(t("All groups"), "all")
        self.filter_combo.addItem(t("STT only (missed by OCR)"), "stt_only")
        self.filter_combo.addItem(t("OCR only (speech present)"), "ocr_only_speech")
        self.filter_combo.addItem(t("On-screen text (no speech)"), "ocr_only_screen")
        self.filter_combo.addItem(t("Agreed"), "agreed")
        self.filter_combo.setCurrentIndex(0)
        self.filter_combo.currentIndexChanged.connect(self.refresh_table)
        toolbar.addWidget(self.filter_combo)

        toolbar.addSpacing(12)
        toolbar.addWidget(QLabel(t("Preset:"), self))
        self.preset_combo = QComboBox(self)
        self.preset_combo.addItem(t("Balanced (OCR text + STT timing)"), "balanced")
        self.preset_combo.addItem(t("Prefer OCR"), "prefer_ocr")
        self.preset_combo.addItem(t("Prefer STT"), "prefer_stt")
        toolbar.addWidget(self.preset_combo)

        self.apply_preset_btn = QPushButton(t("Apply preset"), self)
        self.apply_preset_btn.clicked.connect(self.apply_preset)
        toolbar.addWidget(self.apply_preset_btn)
        toolbar.addStretch()

        self.toggle_preview_btn = QPushButton(t("Hide video"), self)
        self.toggle_preview_btn.setCheckable(True)
        self.toggle_preview_btn.clicked.connect(self._on_toggle_preview_panel)
        toolbar.addWidget(self.toggle_preview_btn)

        root.addLayout(toolbar)

        self.table = QTableWidget(0, 5, self)
        self.table.setHorizontalHeaderLabels([
            t("Group"),
            t("Time"),
            t("OCR"),
            t("STT"),
            t("Decision"),
        ])
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.decision_delegate = _DecisionComboDelegate(self, self.table)
        self.table.setItemDelegateForColumn(4, self.decision_delegate)
        self.table.verticalHeader().hide()
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.Stretch)
        header.setSectionResizeMode(3, QHeaderView.Stretch)
        header.setSectionResizeMode(4, QHeaderView.ResizeToContents)
        self.table.setWordWrap(True)
        self.table.itemSelectionChanged.connect(self._on_table_selection_changed)
        self.table.cellClicked.connect(self._on_table_cell_clicked)
        self.table.cellDoubleClicked.connect(
            lambda _row, col: self._play_selected_clip(force_play=True) if col != 4 else None
        )

        self.preview_panel = QFrame(self)
        self.preview_panel.setObjectName("previewCard")
        self.preview_panel.setMinimumWidth(280)
        preview_layout = QVBoxLayout(self.preview_panel)
        preview_layout.setContentsMargins(10, 10, 10, 10)
        preview_layout.setSpacing(8)

        preview_header = QLabel(t("Video preview"), self.preview_panel)
        preview_header.setStyleSheet("font-weight: 600; color: #93c5fd;")
        preview_layout.addWidget(preview_header)

        self.preview_time_label = QLabel(self.preview_panel)
        self.preview_time_label.setTextFormat(Qt.PlainText)
        self.preview_time_label.setStyleSheet("color: #9fb3ca;")
        preview_layout.addWidget(self.preview_time_label)

        self.video_widget = QVideoWidget(self.preview_panel)
        self.video_widget.setMinimumHeight(180)
        self.video_widget.setStyleSheet("background: #080e18;")
        preview_layout.addWidget(self.video_widget)

        self.preview_ocr_label = QLabel(self.preview_panel)
        self.preview_ocr_label.setTextFormat(Qt.PlainText)
        self.preview_ocr_label.setWordWrap(True)
        preview_layout.addWidget(self.preview_ocr_label)

        self.preview_stt_label = QLabel(self.preview_panel)
        self.preview_stt_label.setTextFormat(Qt.PlainText)
        self.preview_stt_label.setWordWrap(True)
        preview_layout.addWidget(self.preview_stt_label)

        preview_layout.addStretch(1)

        self.main_splitter = QSplitter(Qt.Horizontal, self)
        self.main_splitter.addWidget(self.table)
        self.main_splitter.addWidget(self.preview_panel)
        self.main_splitter.setStretchFactor(0, 3)
        self.main_splitter.setStretchFactor(1, 1)
        self.main_splitter.setSizes([760, 340])
        root.addWidget(self.main_splitter, 1)

        # Detail bar
        detail_bar = QHBoxLayout()
        detail_bar.setSpacing(8)

        self.play_clip_btn = QPushButton(t("Play clip"), self)
        self.play_clip_btn.clicked.connect(self._play_selected_clip)
        detail_bar.addWidget(self.play_clip_btn)

        self.custom_text_edit = QLineEdit(self)
        self.custom_text_edit.setPlaceholderText(
            t("Edit text for the selected row to override its merged result...")
        )
        detail_bar.addWidget(self.custom_text_edit, 1)

        self.apply_custom_btn = QPushButton(t("Use edited text"), self)
        self.apply_custom_btn.clicked.connect(self._apply_custom_text)
        detail_bar.addWidget(self.apply_custom_btn)

        root.addLayout(detail_bar)

        # Footer
        footer = QHBoxLayout()
        footer.setSpacing(8)

        self.summary_label = QLabel(self)
        self.summary_label.setTextFormat(Qt.PlainText)
        self.summary_label.setWordWrap(True)
        footer.addWidget(self.summary_label, 1)

        self.add_screen_text_layers_btn = QPushButton(t("Add screen text as Text Layers"), self)
        self.add_screen_text_layers_btn.clicked.connect(self.add_screen_text_to_layers)
        footer.addWidget(self.add_screen_text_layers_btn)

        self.restore_btn = QPushButton(t("Restore previous transcript"), self)
        self.restore_btn.clicked.connect(self.restore_backup)
        footer.addWidget(self.restore_btn)

        self.apply_btn = QPushButton(t("Apply to transcript"), self)
        self.apply_btn.setObjectName("primaryActionBtn")
        self.apply_btn.clicked.connect(self.apply_to_transcript)
        footer.addWidget(self.apply_btn)

        self.close_btn = QPushButton(t("Close"), self)
        self.close_btn.clicked.connect(self.close)
        footer.addWidget(self.close_btn)

        root.addLayout(footer)

    def _populate_language_combo(self, combo: QComboBox) -> None:
        source_language = str(self.gui.get_source_language_code() or "auto")
        combo.addItem(t("Project language ({lang})", lang=source_language), source_language)
        if source_language != "auto":
            combo.addItem(t("Auto detect"), "auto")
        for label, code in SOURCE_LANGUAGES:
            if code not in {source_language, "auto"}:
                combo.addItem(t(label), code)

    def _build_opposite_controls(self, row: QHBoxLayout) -> None:
        self.lang_combo = QComboBox(self)
        self._populate_language_combo(self.lang_combo)

        if self.opposite_source == "stt":
            row.addWidget(QLabel(t("Engine:"), self))
            self.stt_engine_combo = QComboBox(self)
            self.stt_engine_combo.addItem(t("Whisper"), "whisper")
            self.stt_engine_combo.addItem(t("SenseVoice"), "sensevoice")
            self.stt_engine_combo.addItem(t("CapCut"), "capcut")
            watch_capcut_selection(self.stt_engine_combo)
            row.addWidget(self.stt_engine_combo)

            self._whisper_model_box = QWidget(self)
            model_layout = QHBoxLayout(self._whisper_model_box)
            model_layout.setContentsMargins(0, 0, 0, 0)
            model_layout.setSpacing(6)
            model_layout.addWidget(QLabel(t("Model:"), self._whisper_model_box))
            self.whisper_model_combo = QComboBox(self._whisper_model_box)
            self.whisper_model_combo.addItem("base", "base")
            self.whisper_model_combo.addItem("small", "small")
            if os.environ.get("CAPCAP_DEVICE", "cuda").strip().lower() == "cuda":
                self.whisper_model_combo.addItem("medium", "medium")
                self.whisper_model_combo.addItem("turbo", "turbo")
                self.whisper_model_combo.addItem("large-v3", "large-v3")
            current_model = str(self.gui.get_whisper_model_name() or "small").strip().lower()
            model_idx = self.whisper_model_combo.findData(current_model)
            self.whisper_model_combo.setCurrentIndex(model_idx if model_idx >= 0 else 0)
            model_layout.addWidget(self.whisper_model_combo)
            row.addWidget(self._whisper_model_box)

            row.addWidget(QLabel(t("Language:"), self))
            row.addWidget(self.lang_combo)

            self.stt_engine_combo.currentIndexChanged.connect(self._update_stt_controls)
            self.lang_combo.currentIndexChanged.connect(self._update_stt_controls)
            self._update_stt_controls()
        else:
            row.addWidget(QLabel(t("OCR Engine:"), self))
            self.ocr_backend_combo = QComboBox(self)
            self.ocr_backend_combo.addItem(t("RapidOCR"), "rapidocr")
            self.ocr_backend_combo.addItem(t("Windows OCR"), "winocr")
            settings_obj = getattr(self.gui, "settings", None)
            saved_backend = settings_obj.value("ocr_backend", "rapidocr") if settings_obj is not None else "rapidocr"
            current_backend = str(os.getenv("OCR_BACKEND", saved_backend) or "rapidocr").strip().lower()
            backend_idx = self.ocr_backend_combo.findData(current_backend)
            self.ocr_backend_combo.setCurrentIndex(backend_idx if backend_idx >= 0 else 0)
            row.addWidget(self.ocr_backend_combo)

            self._ocr_quality_box = QWidget(self)
            qual_layout = QHBoxLayout(self._ocr_quality_box)
            qual_layout.setContentsMargins(0, 0, 0, 0)
            qual_layout.setSpacing(6)
            qual_layout.addWidget(QLabel(t("Quality:"), self._ocr_quality_box))
            self.ocr_quality_combo = QComboBox(self._ocr_quality_box)
            self.ocr_quality_combo.addItem(t("Standard"), "standard")
            self.ocr_quality_combo.addItem(t("Balanced"), "balanced")
            self.ocr_quality_combo.addItem(t("Fast"), "fast")
            current_quality = str(os.getenv("OCR_QUALITY", "standard") or "standard").strip().lower()
            qual_idx = self.ocr_quality_combo.findData(current_quality)
            self.ocr_quality_combo.setCurrentIndex(qual_idx if qual_idx >= 0 else 0)
            qual_layout.addWidget(self.ocr_quality_combo)
            row.addWidget(self._ocr_quality_box)

            row.addWidget(QLabel(t("FPS:"), self))
            self.ocr_fps_combo = QComboBox(self)
            for label, val in (("1 FPS", "1"), ("1.5 FPS", "1.5"), ("2 FPS", "2"), ("3 FPS", "3"), ("4 FPS", "4")):
                self.ocr_fps_combo.addItem(t(label), val)
            fps_idx = self.ocr_fps_combo.findData("2")
            self.ocr_fps_combo.setCurrentIndex(fps_idx if fps_idx >= 0 else 0)
            row.addWidget(self.ocr_fps_combo)

            row.addWidget(QLabel(t("Language:"), self))
            row.addWidget(self.lang_combo)

            self.ocr_backend_combo.currentIndexChanged.connect(self._update_ocr_controls)
            self._update_ocr_controls()

    def _update_stt_controls(self) -> None:
        if not hasattr(self, "stt_engine_combo"):
            return
        lang = str(self.lang_combo.currentData() or "auto")
        supports_sense = lang in SENSEVOICE_LANGUAGES
        sense_idx = self.stt_engine_combo.findData("sensevoice")
        if sense_idx >= 0:
            item = self.stt_engine_combo.model().item(sense_idx)
            if item is not None:
                item.setEnabled(supports_sense)
            view = self.stt_engine_combo.view()
            if view is not None:
                view.setRowHidden(sense_idx, not supports_sense)
            if not supports_sense and self.stt_engine_combo.currentData() == "sensevoice":
                whisper_idx = self.stt_engine_combo.findData("whisper")
                if whisper_idx >= 0:
                    self.stt_engine_combo.setCurrentIndex(whisper_idx)
        self._whisper_model_box.setVisible(self.stt_engine_combo.currentData() == "whisper")

    def _update_ocr_controls(self) -> None:
        if not hasattr(self, "ocr_backend_combo"):
            return
        backend = str(self.ocr_backend_combo.currentData() or "rapidocr").strip().lower()
        self._ocr_quality_box.setVisible(backend == "rapidocr")

    def _init_initial_state(self) -> None:
        self._update_primary_label()
        self._update_run_button_label()
        self._refresh_ocr_region_status()
        self._refresh_restore_button()
        if self._opposite_loaded:
            self.recompute_comparison()
        else:
            self.apply_btn.setEnabled(False)
            self.add_screen_text_layers_btn.setEnabled(False)
            self.play_clip_btn.setEnabled(False)
            self.apply_custom_btn.setEnabled(False)
            self.run_status.setText(
                t("Run {target} to compare side by side with the current transcript.",
                  target="STT" if self.opposite_source == "stt" else "OCR")
            )
            self.update_summary()

    def _update_primary_label(self) -> None:
        if self.primary_source == "ocr":
            self.primary_label.setText(t("Primary source: OCR ({count} cues)", count=len(self.primary_segments)))
        else:
            self.primary_label.setText(t("Primary source: STT ({count} cues)", count=len(self.primary_segments)))

    def _update_run_button_label(self) -> None:
        if self.opposite_source == "stt":
            label = t("Re-run STT") if self._opposite_loaded else t("Run STT & Compare")
        else:
            label = t("Re-run OCR") if self._opposite_loaded else t("Run OCR & Compare")
        self.run_btn.setText(label)

    def _refresh_restore_button(self) -> None:
        has_backup = bool(self.project_root and load_hybrid_backup(self.project_root) is not None)
        self.restore_btn.setEnabled(has_backup)

    @staticmethod
    def _parse_ocr_rect(seq) -> tuple[float, float, float, float] | None:
        if not isinstance(seq, (list, tuple)) or len(seq) != 4:
            return None
        try:
            x, y, w, h = (float(v) for v in seq)
        except (TypeError, ValueError):
            return None
        if not (0.0 <= x <= 1.0 and 0.0 <= y <= 1.0 and 0.0 < w <= 1.0 and 0.0 < h <= 1.0):
            return None
        return (x, y, w, h)

    def _format_ocr_region_status(self) -> str:
        saved = (getattr(self.state, "settings", {}) or {}).get("subtitle_region_v1")
        rect: tuple[float, float, float, float] | None = None
        source = ""
        if isinstance(saved, dict):
            manual = self._parse_ocr_rect(saved.get("manual"))
            if manual is not None:
                rect, source = manual, "manual"
            else:
                detected = self._parse_ocr_rect(saved.get("detected"))
                if detected is not None:
                    rect, source = detected, "detected"
        if rect is None:
            raw_env = str(os.getenv("OCR_SUBTITLE_RECT", "") or "").strip()
            if raw_env:
                env_rect = self._parse_ocr_rect(raw_env.split(","))
                if env_rect is not None and not all(
                    abs(a - b) < 1e-6 for a, b in zip(env_rect, (0.0, 0.75, 1.0, 0.25))
                ):
                    rect, source = env_rect, "manual"
        if rect is not None:
            x, y, w, h = rect
            formatted = f"x={round(x * 100)}%, y={round(y * 100)}%, {round(w * 100)}%×{round(h * 100)}%"
            if source == "manual":
                return t("OCR region: Manual ({rect})", rect=formatted)
            return t("OCR region: Auto-detected ({rect})", rect=formatted)
        return t("OCR region: Default (bottom 25%)")

    def _refresh_ocr_region_status(self) -> None:
        if hasattr(self, "ocr_region_status_label"):
            self.ocr_region_status_label.setText(self._format_ocr_region_status())

    def _open_ocr_region_editor(self) -> None:
        self._stop_clip_playback(release=True)
        if hasattr(self.gui, "toggle_ocr_overlay_visibility"):
            self.gui.toggle_ocr_overlay_visibility(True)
        self.reject()

    def _detect_ocr_region(self) -> None:
        self._stop_clip_playback(release=True)
        if hasattr(self.gui, "toggle_ocr_overlay_visibility"):
            self.gui.toggle_ocr_overlay_visibility(True)
        if hasattr(self.gui, "subtitle_region_controller"):
            QTimer.singleShot(0, lambda: self.gui.subtitle_region_controller.start(interactive=True))
        self.reject()

    def current_preset(self) -> str:
        return str(self.preset_combo.currentData() or "balanced")

    def _existing_audio_path(self) -> str:
        if not self.state:
            return ""
        artifacts = getattr(self.state, "artifacts", {}) or {}
        return str(artifacts.get("extracted_audio") or artifacts.get("audio_extracted") or "")

    def _video_file_path(self) -> str:
        video = self.gui.video_path_edit.text().strip() if hasattr(self.gui, "video_path_edit") else ""
        if not video and self.state is not None:
            video = str(getattr(self.state, "input_video", "") or "")
        return video if video and os.path.isfile(video) else ""

    def _clip_media_path(self) -> str:
        video = self._video_file_path()
        if video:
            return video
        audio = self._existing_audio_path()
        if audio and os.path.isfile(audio):
            return audio
        return ""

    def _load_speaker_turns(self) -> list:
        if not self.state:
            return []
        if hasattr(self.gui, "project_service"):
            try:
                turns = self.gui.project_service.load_json_artifact(self.state, "speaker_diarization", default=[])
                if isinstance(turns, list):
                    return turns
            except Exception:
                pass
        path = str((getattr(self.state, "artifacts", {}) or {}).get("speaker_diarization") or "")
        if path and os.path.isfile(path):
            try:
                with open(path, "r", encoding="utf-8") as handle:
                    data = json.load(handle)
                if isinstance(data, list):
                    return data
            except (OSError, json.JSONDecodeError, ValueError, TypeError):
                pass
        return []

    def _validate_engine_ready(self, engine_name: str, ocr_backend: str) -> bool:
        action_label = t("Hybrid OCR + STT Comparison")
        if engine_name == "whisper":
            if hasattr(self.gui, "ensure_required_resources"):
                return bool(self.gui.ensure_required_resources(action_label, include_whisper=True))
            return True
        if engine_name == "sensevoice":
            if hasattr(self.gui, "_resource_service"):
                missing = self.gui._resource_service().validate_sensevoice_runtime()
                if missing:
                    missing_lines = "\n".join(f"- {t(label)}" for _resource_id, label in missing)
                    box = QMessageBox(self)
                    box.setIcon(QMessageBox.Warning)
                    box.setWindowTitle(t("CapCap Cannot Start This Step"))
                    box.setText(t("SenseVoice cannot start because a required local component is unavailable."))
                    box.setInformativeText(missing_lines)
                    open_btn = box.addButton(t("Manage Resources"), QMessageBox.AcceptRole)
                    box.addButton(t("Close"), QMessageBox.RejectRole)
                    box.exec()
                    if box.clickedButton() is open_btn and hasattr(self.gui, "open_resource_manager_dialog"):
                        self.gui.open_resource_manager_dialog()
                    return False
            return True
        if engine_name == "ocr":
            if ocr_backend in ("winocr", "windows", "windows_ocr"):
                try:
                    import winocr  # noqa: F401
                except ImportError:
                    QMessageBox.warning(
                        self,
                        t("Hybrid OCR + STT Comparison"),
                        t("Windows OCR library 'winocr' is not installed. Please install it with: pip install winocr"),
                    )
                    return False
                return True
            if hasattr(self.gui, "ensure_required_resources"):
                return bool(self.gui.ensure_required_resources(action_label, include_ocr=True))
        return True

    def run_opposite_source(self) -> None:
        if self.worker is not None:
            return
        video_path = self.gui.video_path_edit.text().strip() if hasattr(self.gui, "video_path_edit") else ""
        if not video_path or not os.path.isfile(video_path):
            QMessageBox.warning(self, t("Hybrid OCR + STT Comparison"), t("Please load a video first."))
            return

        language = str(self.lang_combo.currentData() or "auto")
        if self.opposite_source == "stt":
            engine_name = str(self.stt_engine_combo.currentData() or "whisper")
            model = str(self.whisper_model_combo.currentData() or "small") if engine_name == "whisper" else ""
            ocr_backend = "rapidocr"
            ocr_quality = None
            ocr_fps = None
            ocr_region = "bottom"
            try:
                from utils.settings_utils import get_asr_filter_settings
            except ImportError:
                from ui.utils.settings_utils import get_asr_filter_settings
            asr_options = get_asr_filter_settings(self.gui.settings) if hasattr(self.gui, "settings") else None
        else:
            engine_name = "ocr"
            model = ""
            ocr_backend = str(self.ocr_backend_combo.currentData() or "rapidocr")
            ocr_quality = str(self.ocr_quality_combo.currentData() or "standard") if ocr_backend == "rapidocr" else None
            ocr_fps = float(self.ocr_fps_combo.currentData() or 2.0)
            ocr_region = str(os.getenv("OCR_SUBTITLE_REGION") or "bottom").strip().lower()
            asr_options = None

        if not self._validate_engine_ready(engine_name, ocr_backend):
            return

        existing_audio = self._existing_audio_path()
        worker = AlternateRangeTranscriptionWorker(
            video_path,
            0.0,
            0.0,
            engine_name,
            model,
            language,
            ocr_region=ocr_region,
            ocr_fps=ocr_fps,
            ocr_backend=ocr_backend,
            asr_options=asr_options,
            existing_audio_path=existing_audio,
            ocr_quality=ocr_quality,
            full_video=True,
        )
        worker.setParent(self)
        self.worker = worker
        self._running_engine_name = engine_name

        self.run_btn.setEnabled(False)
        self.cancel_run_btn.setVisible(True)
        self.cancel_run_btn.setEnabled(True)
        self.progress_bar.setValue(0)
        self.progress_bar.setVisible(True)
        self.run_status.setText(t("Running…"))

        worker.progress.connect(self._on_worker_progress)
        worker.completed.connect(self._on_worker_completed)
        worker.finished.connect(self._on_worker_finished)
        worker.start()

    def _cancel_worker(self) -> None:
        if self.worker is not None and self.worker.isRunning():
            self.cancel_run_btn.setEnabled(False)
            self.worker.requestInterruption()

    def _on_worker_progress(self, pct: int, message: str = "") -> None:
        clamped = max(0, min(100, int(pct)))
        self.progress_bar.setValue(clamped)
        if message:
            self.run_status.setText(f"{clamped}% · {message}")
        else:
            self.run_status.setText(t("Running… {pct}%", pct=clamped))

    def _on_worker_completed(self, segments: list, error: str) -> None:
        engine_name = getattr(self, "_running_engine_name", self.opposite_source)
        if error == "canceled":
            self.run_status.setText(t("Comparison canceled."))
            return
        if error:
            self.run_status.setText(t("{engine} failed.\n\n{error}", engine=engine_name.upper(), error=error))
            QMessageBox.warning(
                self,
                t("Hybrid OCR + STT Comparison"),
                t("Comparison failed.\n\n{error}", error=error),
            )
            return

        detected = deepcopy(list(segments or []))
        if self.project_root:
            try:
                save_source_transcript(self.project_root, self.opposite_source, detected, engine=engine_name)
                if self.primary_segments and load_source_transcript(self.project_root, self.primary_source) is None:
                    save_source_transcript(
                        self.project_root,
                        self.primary_source,
                        self.primary_segments,
                        engine=str(self.gui.get_transcription_engine() or ""),
                    )
            except OSError:
                pass

        if self.opposite_source == "ocr":
            self.ocr_segments = detected
        else:
            self.stt_segments = detected
        self._opposite_loaded = True
        self.recompute_comparison()
        if not detected:
            self.run_status.setText(t("No cues detected by {engine}.", engine=engine_name.upper()))

    def _on_worker_finished(self) -> None:
        worker = self.worker
        self.worker = None
        self.progress_bar.setVisible(False)
        self.cancel_run_btn.setVisible(False)
        self.cancel_run_btn.setEnabled(True)
        self.run_btn.setEnabled(True)
        self._update_run_button_label()
        if worker is not None:
            worker.deleteLater()

    def recompute_comparison(self) -> None:
        self.comparison = compare_ocr_and_stt(
            self.ocr_segments,
            self.stt_segments,
            speaker_turns=self._load_speaker_turns(),
            audio_path=self._existing_audio_path(),
            primary_source=self.primary_source,
        )
        self._clusters_by_id = {
            str(c.get("id", "")): c
            for c in self.comparison.get("clusters", [])
        }
        self.choices.clear()
        self.custom_texts.clear()
        self._update_run_button_label()
        counts = self.comparison.get("counts", {})
        self.run_status.setText(
            t(
                "Comparison ready: {total} clusters ({conflict} conflict, {stt_only} STT only, "
                "{ocr_only_speech} OCR speech, {ocr_only_screen} screen text, {agreed} agreed).",
                total=self.comparison.get("total_clusters", 0),
                conflict=counts.get("conflict", 0),
                stt_only=counts.get("stt_only", 0),
                ocr_only_speech=counts.get("ocr_only_speech", 0),
                ocr_only_screen=counts.get("ocr_only_screen", 0),
                agreed=counts.get("agreed", 0),
            )
        )
        self.refresh_table()
        self.update_summary()

    def apply_preset(self) -> None:
        self.choices.clear()
        self.refresh_table()
        self.update_summary()

    def _filtered_clusters(self) -> list[dict]:
        if not self.comparison:
            return []
        clusters = self.comparison.get("clusters", [])
        key = str(self.filter_combo.currentData() or "conflict")
        if key == "all":
            return list(clusters)
        if key == "review":
            return [c for c in clusters if c.get("needs_review")]
        return [c for c in clusters if c.get("group") == key]

    def _decision_options(self, cluster: dict) -> list[tuple[str, str]]:
        cid = str(cluster.get("id", ""))
        has_ocr = bool(cluster.get("ocr_cues"))
        has_stt = bool(cluster.get("stt_cues"))
        options: list[tuple[str, str]] = []
        if has_ocr and has_stt:
            options.extend([
                ("ocr_text_stt_timing", t("OCR text + STT timing")),
                ("use_ocr", t("Use OCR")),
                ("use_stt", t("Use STT")),
                ("skip", t("Skip")),
            ])
        elif has_ocr:
            options.extend([
                ("use_ocr", t("Use OCR")),
                ("skip_screen_text", t("Skip (screen text)")),
            ])
        elif has_stt:
            options.extend([
                ("use_stt", t("Use STT")),
                ("skip", t("Skip")),
            ])
        if self.custom_texts.get(cid, "").strip() or self.choices.get(cid) == "custom":
            options.append(("custom", t("Custom text")))
        return options

    def _cluster_by_id(self, cid: str) -> dict | None:
        if not cid:
            return None
        if self._clusters_by_id:
            return self._clusters_by_id.get(cid)
        if not self.comparison:
            return None
        for cluster in self.comparison.get("clusters", []):
            if str(cluster.get("id", "")) == cid:
                return cluster
        return None

    def _choice_display_label(self, choice_key: str) -> str:
        mapping = {
            "ocr_text_stt_timing": t("OCR text + STT timing"),
            "use_ocr": t("Use OCR"),
            "use_stt": t("Use STT"),
            "skip": t("Skip"),
            "skip_screen_text": t("Skip (screen text)"),
            "custom": t("Custom text"),
        }
        return mapping.get(choice_key, choice_key)

    def _set_cluster_decision(self, cluster_id: str, choice_key: str, *, row: int | None = None) -> None:
        if not choice_key:
            return
        self.choices[cluster_id] = choice_key
        target_row = None
        if row is not None and 0 <= row < self.table.rowCount():
            item0 = self.table.item(row, 0)
            if item0 is not None and str(item0.data(Qt.UserRole) or "") == cluster_id:
                target_row = row
        if target_row is None:
            for r in range(self.table.rowCount()):
                item0 = self.table.item(r, 0)
                if item0 is not None and str(item0.data(Qt.UserRole) or "") == cluster_id:
                    target_row = r
                    break
        if target_row is not None:
            decision_item = self.table.item(target_row, 4)
            if decision_item is not None:
                decision_item.setText(f"{self._choice_display_label(choice_key)} ▾")
                decision_item.setData(Qt.UserRole, choice_key)
        self.update_summary()

    def _on_table_cell_clicked(self, row: int, col: int) -> None:
        if col == 4:
            item = self.table.item(row, 4)
            if item is not None:
                self.table.editItem(item)

    def _on_toggle_preview_panel(self, checked: bool) -> None:
        self.preview_panel.setVisible(bool(checked))
        self.toggle_preview_btn.setText(t("Hide video") if checked else t("Show video"))
        if checked:
            self._schedule_preview_frame_seek()

    def _preload_clip_source_if_visible(self) -> None:
        if not self.isVisible() or not self.preview_panel.isVisible() or self._clip_source_path:
            return
        self._seek_preview_frame_for_selected_cluster()

    def _schedule_preview_frame_seek(self) -> None:
        if self.preview_panel.isVisible() and not self._playing_cluster_id:
            self._preview_seek_timer.start()

    def _seek_preview_frame_for_selected_cluster(self) -> None:
        if not self.preview_panel.isVisible():
            return
        if self._playing_cluster_id and (
            self._clip_player.playbackState() == QMediaPlayer.PlaybackState.PlayingState
            or self._pending_clip_seek_ms is not None
        ):
            return
        cluster = self._selected_cluster()
        if not cluster:
            return
        start_s = max(0.0, float(cluster.get("start", 0.0) or 0.0))
        end_s = max(start_s, float(cluster.get("end", start_s) or start_s))
        mid_ms = int(round(((start_s + end_s) / 2.0) * 1000))
        media_path = self._clip_media_path()
        if not media_path:
            return
        if self._clip_source_path != media_path:
            self._clip_source_path = media_path
            self._pending_preview_seek_ms = mid_ms
            self._clip_player.setSource(QUrl.fromLocalFile(media_path))
            return
        status = self._clip_player.mediaStatus()
        if status in (
            QMediaPlayer.MediaStatus.LoadedMedia,
            QMediaPlayer.MediaStatus.BufferedMedia,
            QMediaPlayer.MediaStatus.EndOfMedia,
        ):
            self._pending_preview_seek_ms = None
            self._clip_player.setPosition(mid_ms)
            self._clip_player.pause()
        else:
            self._pending_preview_seek_ms = mid_ms

    def refresh_table(self) -> None:
        self._updating_ui = True
        self.table.setUpdatesEnabled(False)
        try:
            rows = self._filtered_clusters()
            self.table.setRowCount(len(rows))
            preset = self.current_preset()
            selected_row = -1

            for row_idx, cluster in enumerate(rows):
                cid = str(cluster.get("id", ""))
                group = str(cluster.get("group", ""))
                group_label, group_color = _GROUP_META.get(group, (group, "#d8e5f5"))

                group_item = QTableWidgetItem(t(group_label))
                group_item.setData(Qt.UserRole, cid)
                group_item.setForeground(QColor(group_color))
                group_item.setFlags(Qt.ItemIsSelectable | Qt.ItemIsEnabled)
                self.table.setItem(row_idx, 0, group_item)

                time_item = QTableWidgetItem(_format_time_range(cluster["start"], cluster["end"]))
                if cluster.get("ocr_text") and cluster.get("stt_text"):
                    time_item.setToolTip(f"Similarity: {float(cluster.get('similarity', 0.0)):.2f}")
                time_item.setFlags(Qt.ItemIsSelectable | Qt.ItemIsEnabled)
                self.table.setItem(row_idx, 1, time_item)

                ocr_text = str(cluster.get("ocr_text", "") or "")
                ocr_item = QTableWidgetItem(ocr_text)
                ocr_item.setToolTip(ocr_text)
                ocr_item.setFlags(Qt.ItemIsSelectable | Qt.ItemIsEnabled)
                self.table.setItem(row_idx, 2, ocr_item)

                stt_text = str(cluster.get("stt_text", "") or "")
                stt_item = QTableWidgetItem(stt_text)
                stt_item.setToolTip(stt_text)
                stt_item.setFlags(Qt.ItemIsSelectable | Qt.ItemIsEnabled)
                self.table.setItem(row_idx, 3, stt_item)

                resolved = _resolve_cluster_choice(
                    cluster, self.choices, self.custom_texts, preset, self.primary_source
                )
                decision_item = QTableWidgetItem(f"{self._choice_display_label(resolved)} ▾")
                decision_item.setData(Qt.UserRole, resolved)
                decision_item.setForeground(QColor("#93c5fd"))
                decision_item.setFlags(Qt.ItemIsSelectable | Qt.ItemIsEnabled | Qt.ItemIsEditable)
                self.table.setItem(row_idx, 4, decision_item)

                est_lines = max(1, min(4, max(len(ocr_text), len(stt_text)) // 28 + 1))
                self.table.setRowHeight(row_idx, max(34, 18 * est_lines + 14))

                if cid == self._active_cluster_id:
                    selected_row = row_idx

            if rows:
                target_row = selected_row if selected_row >= 0 else 0
                self.table.selectRow(target_row)
                self._active_cluster_id = str(rows[target_row]["id"])
            else:
                self._active_cluster_id = ""
        finally:
            self.table.setUpdatesEnabled(True)
            self._updating_ui = False
        self._sync_detail_bar()

    def _on_table_selection_changed(self) -> None:
        if self._updating_ui:
            return
        row = self.table.currentRow()
        if row >= 0:
            item = self.table.item(row, 0)
            self._active_cluster_id = str(item.data(Qt.UserRole) or "") if item is not None else ""
        else:
            self._active_cluster_id = ""
        self._sync_detail_bar()
        if (
            self._active_cluster_id
            and self._playing_cluster_id == self._active_cluster_id
            and (
                self._clip_player.playbackState() == QMediaPlayer.PlaybackState.PlayingState
                or self._pending_clip_seek_ms is not None
            )
        ):
            self.play_clip_btn.setText(t("Stop clip"))
        else:
            self.play_clip_btn.setText(t("Play clip"))
            if self._active_cluster_id and not self._playing_cluster_id:
                self._schedule_preview_frame_seek()

    def _selected_cluster(self) -> dict | None:
        return self._cluster_by_id(self._active_cluster_id)

    def _sync_detail_bar(self) -> None:
        cluster = self._selected_cluster()
        has_sel = cluster is not None
        self.play_clip_btn.setEnabled(has_sel)
        self.apply_custom_btn.setEnabled(has_sel)
        self.custom_text_edit.setEnabled(has_sel)
        if not has_sel:
            self.custom_text_edit.setText("")
            self.preview_time_label.setText("")
            self.preview_ocr_label.setText("")
            self.preview_stt_label.setText("")
            return
        cid = str(cluster.get("id", ""))
        existing_custom = str(self.custom_texts.get(cid, "") or "")
        if existing_custom:
            self.custom_text_edit.setText(existing_custom)
        else:
            self.custom_text_edit.setText(str(cluster.get("ocr_text") or cluster.get("stt_text") or ""))
        self.preview_time_label.setText(_format_time_range(cluster.get("start", 0.0), cluster.get("end", 0.0)))
        ocr_txt = str(cluster.get("ocr_text") or "").strip() or "—"
        stt_txt = str(cluster.get("stt_text") or "").strip() or "—"
        self.preview_ocr_label.setText(t("OCR: {text}", text=ocr_txt))
        self.preview_stt_label.setText(t("STT: {text}", text=stt_txt))

    def _play_selected_clip(self, _checked: bool = False, *, force_play: bool = False) -> None:
        self._preview_seek_timer.stop()
        self._pending_preview_seek_ms = None
        cluster = self._selected_cluster()
        if not cluster:
            return
        cid = str(cluster.get("id", ""))
        if (
            not force_play
            and self._playing_cluster_id == cid
            and (
                self._clip_player.playbackState() == QMediaPlayer.PlaybackState.PlayingState
                or self._pending_clip_seek_ms is not None
            )
        ):
            self._stop_clip_playback()
            return

        start_s = max(0.0, float(cluster.get("start", 0.0) or 0.0))
        end_s = max(start_s, float(cluster.get("end", start_s) or start_s))
        start_ms = int(round(start_s * 1000))
        end_ms = max(start_ms + 300, int(round(end_s * 1000)) + 120)

        if hasattr(self.gui, "set_position"):
            self.gui.set_position(start_ms)

        media_path = self._clip_media_path()
        if not media_path:
            self.run_status.setText(t("No audio or video file available to play."))
            return

        self._playing_cluster_id = cid
        self._clip_end_ms = end_ms
        self.play_clip_btn.setText(t("Stop clip"))
        self.run_status.setText(t("Playing {range}...", range=_format_time_range(start_s, end_s)))

        if self._clip_source_path != media_path:
            self._clip_source_path = media_path
            self._pending_clip_seek_ms = start_ms
            self._clip_player.setSource(QUrl.fromLocalFile(media_path))

        status = self._clip_player.mediaStatus()
        if status in (
            QMediaPlayer.MediaStatus.LoadedMedia,
            QMediaPlayer.MediaStatus.BufferedMedia,
            QMediaPlayer.MediaStatus.EndOfMedia,
        ):
            self._pending_clip_seek_ms = None
            self._clip_player.setPosition(start_ms)
            self._clip_player.play()
        else:
            self._pending_clip_seek_ms = start_ms

    def _on_clip_media_status_changed(self, status) -> None:
        if status not in (
            QMediaPlayer.MediaStatus.LoadedMedia,
            QMediaPlayer.MediaStatus.BufferedMedia,
        ):
            return
        if self._pending_clip_seek_ms is not None:
            target_ms = self._pending_clip_seek_ms
            self._pending_clip_seek_ms = None
            self._pending_preview_seek_ms = None
            self._clip_player.setPosition(target_ms)
            self._clip_player.play()
        elif self._pending_preview_seek_ms is not None:
            target_ms = self._pending_preview_seek_ms
            self._pending_preview_seek_ms = None
            self._clip_player.setPosition(target_ms)
            self._clip_player.pause()

    def _on_clip_position_changed(self, position: int) -> None:
        if self._clip_end_ms is not None and position >= self._clip_end_ms:
            self._stop_clip_playback()

    def _on_clip_playback_state_changed(self, state) -> None:
        if state != QMediaPlayer.PlaybackState.PlayingState and self._pending_clip_seek_ms is None:
            self._clip_end_ms = None
            self._playing_cluster_id = ""
            self.play_clip_btn.setText(t("Play clip"))

    def _on_clip_error(self, _error, error_string: str = "") -> None:
        self._stop_clip_playback()
        if error_string:
            self.run_status.setText(str(error_string))

    def _stop_clip_playback(self, *, release: bool = False) -> None:
        if release:
            self._preview_seek_timer.stop()
            self._pending_preview_seek_ms = None
        self._clip_end_ms = None
        self._pending_clip_seek_ms = None
        self._playing_cluster_id = ""
        try:
            if release:
                self._clip_player.stop()
            else:
                self._clip_player.pause()
        except Exception:
            pass
        self.play_clip_btn.setText(t("Play clip"))

    def _apply_custom_text(self) -> None:
        cluster = self._selected_cluster()
        if not cluster:
            return
        cid = str(cluster.get("id", ""))
        text = self.custom_text_edit.text().strip()
        if text:
            self.custom_texts[cid] = text
            self.choices[cid] = "custom"
        else:
            self.custom_texts.pop(cid, None)
            if self.choices.get(cid) == "custom":
                self.choices.pop(cid, None)
        self.refresh_table()
        self.update_summary()

    def _current_merged(self) -> dict | None:
        if not self.comparison:
            return None
        return merge_hybrid_clusters(
            self.comparison.get("clusters", []),
            self.choices,
            custom_texts=self.custom_texts,
            preset=self.current_preset(),
            primary_source=self.primary_source,
        )

    def update_summary(self) -> None:
        merged = self._current_merged()
        if merged is None or self.comparison is None:
            self.summary_label.setText("")
            self.apply_btn.setEnabled(False)
            self.add_screen_text_layers_btn.setEnabled(False)
            return
        clusters = self.comparison.get("clusters", [])
        review_count = sum(
            1
            for c in clusters
            if c.get("needs_review")
            and str(c.get("id", "")) not in self.choices
            and not str(self.custom_texts.get(str(c.get("id", "")), "")).strip()
        )
        summary = merged.get("summary", {})
        self.summary_label.setText(
            t(
                "{dialogue} dialogue cues · {screen} on-screen skipped · {review} needing review",
                dialogue=summary.get("dialogue_count", 0),
                screen=summary.get("screen_text_count", 0),
                review=review_count,
            )
        )
        self.apply_btn.setEnabled(bool(merged.get("segments")))
        self.add_screen_text_layers_btn.setEnabled(
            bool(merged.get("screen_text_segments")) and hasattr(self.gui, "add_timed_text_layers")
        )

    def add_screen_text_to_layers(self) -> None:
        merged = self._current_merged()
        screen_cues = list((merged or {}).get("screen_text_segments") or [])
        if not screen_cues or not hasattr(self.gui, "add_timed_text_layers"):
            return
        preview_lines = [
            f"• {_format_time_range(c.get('start', 0.0), c.get('end', 0.0))}  {str(c.get('text', '')).strip()}"
            for c in screen_cues[:6]
        ]
        if len(screen_cues) > 6:
            preview_lines.append(f"... (+{len(screen_cues) - 6})")
        prompt = (
            t(
                "Create {count} timed Text Layer(s) on track T1 Text for the skipped on-screen cues (no TTS)?",
                count=len(screen_cues),
            )
            + "\n\n"
            + "\n".join(preview_lines)
            + "\n\n"
            + t("Click 'Apply to transcript' afterwards if you also want them removed from the main subtitle track.")
        )
        reply = QMessageBox.question(
            self,
            t("Add screen text as Text Layers"),
            prompt,
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.Yes,
        )
        if reply != QMessageBox.Yes:
            return
        created = int(self.gui.add_timed_text_layers(screen_cues) or 0)
        self.run_status.setText(t("Added {count} timed Text Layer(s) on track T1 Text.", count=created))

    def _apply_segments_to_project(
        self,
        new_segments: list[dict],
        *,
        new_translated_segments: list[dict] | None = None,
        restored_settings: dict | None = None,
        screen_text_cues: list[dict] | None = None,
    ) -> None:
        gui = self.gui
        locked_source = deepcopy(list(gui.current_segments or []))
        locked_translated = deepcopy(list(getattr(gui, "current_translated_segments", None) or []))
        gui.current_segments = deepcopy(list(new_segments or []))
        preserve = getattr(gui, "_preserve_locked_segments", None)
        if callable(preserve) and locked_source:
            gui.current_segments = preserve(gui.current_segments, locked_source)
        gui._single_line_split_cache = None
        if new_translated_segments is not None:
            gui.current_translated_segments = deepcopy(list(new_translated_segments))
            if callable(preserve) and locked_translated:
                gui.current_translated_segments = preserve(
                    gui.current_translated_segments, locked_translated
                )

        state = getattr(gui, "current_project_state", None)
        if state is not None:
            if restored_settings is not None:
                state.set_setting(
                    "translation_signature",
                    str(restored_settings.get("translation_signature", "") or ""),
                )
                state.set_setting(
                    "voice_signature",
                    str(restored_settings.get("voice_signature", "") or ""),
                )
                if "hybrid_screen_text_cues" in restored_settings:
                    state.set_setting(
                        "hybrid_screen_text_cues",
                        deepcopy(restored_settings.get("hybrid_screen_text_cues") or []),
                    )
            else:
                state.set_setting("translation_signature", "")
                state.set_setting("voice_signature", "")
                if screen_text_cues is not None:
                    state.set_setting("hybrid_screen_text_cues", deepcopy(list(screen_text_cues)))
            if hasattr(gui, "project_service"):
                gui.project_service.save_project(state)

        srt_path = str(getattr(gui, "last_original_srt_path", "") or "")
        if not srt_path and state is not None:
            artifacts = getattr(state, "artifacts", {}) or {}
            srt_path = str(artifacts.get("subtitle_original_srt") or artifacts.get("srt_original") or "")
        if srt_path:
            try:
                generate_srt(gui.current_segments, srt_path)
            except Exception as exc:
                if hasattr(gui, "log"):
                    gui.log(f"[Hybrid] Could not update original SRT: {exc}")

        if hasattr(gui, "_sync_segment_models_from_current_segments"):
            gui._sync_segment_models_from_current_segments()
        if hasattr(gui, "persist_transcription_project_data"):
            gui.persist_transcription_project_data(gui.current_segments, srt_path)
        if hasattr(gui, "_sync_hidden_transcript_text_from_segments"):
            gui._sync_hidden_transcript_text_from_segments()
        if new_translated_segments is not None and hasattr(gui, "_sync_hidden_translated_text_from_segments"):
            gui._sync_hidden_translated_text_from_segments()
        if hasattr(gui, "apply_segments_to_timeline"):
            gui.apply_segments_to_timeline()
        if hasattr(gui, "persist_current_timeline_project_data"):
            gui.persist_current_timeline_project_data()
        if hasattr(gui, "sync_segment_editor_rows"):
            gui.sync_segment_editor_rows()
        if hasattr(gui, "schedule_live_subtitle_preview_refresh"):
            gui.schedule_live_subtitle_preview_refresh()
        if hasattr(gui, "refresh_ui_state"):
            gui.refresh_ui_state()
        review = getattr(gui, "result_review_controller", None)
        if review is not None:
            review.changed()

    def apply_to_transcript(self) -> None:
        merged = self._current_merged()
        if not merged or not merged.get("segments"):
            return

        dialogue_cues = merged["segments"]
        screen_cues = merged.get("screen_text_segments", [])
        reply = QMessageBox.question(
            self,
            t("Apply Hybrid Transcript"),
            t(
                "Replace the current transcript with {dialogue} hybrid cues? A backup will be saved first, "
                "and Translation / TTS / Result assessment will be marked for update.",
                dialogue=len(dialogue_cues),
            ),
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if reply != QMessageBox.Yes:
            return

        if self.project_root:
            settings_map = getattr(self.state, "settings", {}) if self.state is not None else {}
            pre_settings = {
                "translation_signature": str(settings_map.get("translation_signature", "") or ""),
                "voice_signature": str(settings_map.get("voice_signature", "") or ""),
                "hybrid_screen_text_cues": deepcopy(settings_map.get("hybrid_screen_text_cues", [])),
            }
            save_hybrid_backup(
                self.project_root,
                pre_segments=list(getattr(self.gui, "current_segments", None) or []),
                pre_translated_segments=getattr(self.gui, "current_translated_segments", None),
                pre_settings=pre_settings,
            )

        self._apply_segments_to_project(dialogue_cues, screen_text_cues=screen_cues)
        self.primary_segments = deepcopy(dialogue_cues)
        self._update_primary_label()
        self._refresh_restore_button()
        self.run_status.setText(t("Applied {count} hybrid cues to the project transcript.", count=len(dialogue_cues)))

    def restore_backup(self) -> None:
        if not self.project_root:
            return
        backup = load_hybrid_backup(self.project_root)
        if not backup:
            return

        reply = QMessageBox.question(
            self,
            t("Restore Previous Transcript"),
            t("Restore the transcript and settings saved before applying the hybrid merge?"),
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if reply != QMessageBox.Yes:
            return

        pre_segments = deepcopy(backup.get("pre_segments") or [])
        pre_translated = backup.get("pre_translated_segments")
        pre_settings = backup.get("pre_settings") or {}
        self._apply_segments_to_project(
            pre_segments,
            new_translated_segments=deepcopy(pre_translated) if pre_translated is not None else None,
            restored_settings=pre_settings,
        )
        self.primary_segments = deepcopy(pre_segments)
        self._update_primary_label()
        self.run_status.setText(t("Restored the previous transcript from backup."))

    def _stop_worker_on_close(self) -> None:
        if self.worker is not None and self.worker.isRunning():
            self.worker.requestInterruption()
            self.worker.wait(3000)

    def reject(self) -> None:
        self._stop_clip_playback(release=True)
        self._stop_worker_on_close()
        super().reject()

    def closeEvent(self, event) -> None:
        self._stop_clip_playback(release=True)
        self._stop_worker_on_close()
        super().closeEvent(event)
