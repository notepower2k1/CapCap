import os

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QAction
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QPushButton,
    QProgressBar,
    QRadioButton,
    QSizePolicy,
    QSlider,
    QStackedWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)
from widgets.spin_boxes import ReliableDoubleSpinBox, ReliableSpinBox
from utils.capcut_notice import watch_capcut_selection
from ui.help import bind_help

try:
    from i18n import current_source_text, t
except ImportError:
    from ui.i18n import current_source_text, t


def _section_title(text):
    label = QLabel(text)
    label.setObjectName("sectionTitle")
    return label


def _section_card():
    card = QFrame()
    card.setObjectName("statusCard")
    layout = QVBoxLayout(card)
    layout.setContentsMargins(12, 12, 12, 12)
    layout.setSpacing(8)
    return card, layout


def _build_collapsible_section(title: str, start_expanded: bool = True):
    wrapper = QFrame()
    wrapper.setObjectName("statusCard")
    wrapper_layout = QVBoxLayout(wrapper)
    wrapper_layout.setContentsMargins(12, 11, 12, 11)
    wrapper_layout.setSpacing(8)

    toggle_btn = QToolButton()
    toggle_btn.setText(("▼ " if start_expanded else "▶ ") + t(title))
    toggle_btn.setCheckable(True)
    toggle_btn.setChecked(start_expanded)
    toggle_btn.setToolButtonStyle(Qt.ToolButtonTextOnly)
    toggle_btn.setStyleSheet("QToolButton { text-align: left; font-weight: 700; color: #8ad7ff; border: none; padding: 0; }")

    content = QWidget(wrapper)
    content_layout = QVBoxLayout(content)
    content_layout.setContentsMargins(0, 0, 0, 0)
    content_layout.setSpacing(10)
    content.setVisible(start_expanded)

    def _toggle_section(checked: bool):
        toggle_btn.setText(("▼ " if checked else "▶ ") + t(title))
        content.setVisible(checked)
        content.setMaximumHeight(16777215 if checked else 0)

    toggle_btn.toggled.connect(_toggle_section)
    wrapper_layout.addWidget(toggle_btn)
    wrapper_layout.addWidget(content)
    return wrapper, content_layout


def _build_hidden_status_widgets(gui):
    gui.workflow_hint_label = QLabel()
    gui.workflow_hint_label.setObjectName("helperLabel")
    gui.workflow_hint_label.setWordWrap(True)
    gui.workflow_hint_label.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Minimum)
    gui.workflow_hint_label.setTextInteractionFlags(Qt.NoTextInteraction)


def _build_style_preset_card(title: str, line_one: str, line_two: str, radio: QRadioButton):
    card = QFrame()
    card.setObjectName("statusCard")
    card.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
    card.setStyleSheet(
        "QFrame#statusCard { background-color: #132132; border: 1px solid #35506f; border-radius: 14px; }"
        "QFrame#statusCard:hover { border-color: #5aa6d9; }"
    )
    layout = QVBoxLayout(card)
    layout.setContentsMargins(10, 10, 10, 10)
    layout.setSpacing(4)
    layout.addWidget(radio, 0, Qt.AlignTop)

    title_label = QLabel(title)
    title_label.setObjectName("sectionTitle")
    title_label.setAlignment(Qt.AlignCenter)

    style_key = title.strip().lower()
    preview_frame = QFrame()
    preview_frame.setFixedHeight(88)
    preview_frame.setStyleSheet(
        "QFrame {"
        "background:qlineargradient(x1:0,y1:0,x2:1,y2:1,stop:0 #1d2940, stop:1 #0d1522);"
        "border:1px solid #2d425d; border-radius: 12px; }"
    )
    preview_layout = QVBoxLayout(preview_frame)
    preview_layout.setContentsMargins(10, 10, 10, 10)
    preview_layout.setSpacing(2)

    preview_top = QLabel(line_one)
    preview_bottom = QLabel(line_two)
    preview_top.setAlignment(Qt.AlignCenter)
    preview_bottom.setAlignment(Qt.AlignCenter)

    if style_key == "tiktok":
        preview_top.setStyleSheet("font-size: 18px; font-weight: 900; color: #ffffff;")
        preview_bottom.setStyleSheet("font-size: 16px; font-weight: 900; color: #ffd400;")
    elif style_key == "youtube":
        preview_top.setStyleSheet(
            "font-size: 14px; font-weight: 700; color: #ffffff; "
            "background-color: rgba(0, 0, 0, 255); padding: 4px 8px; border-radius: 7px;"
        )
        preview_bottom.setStyleSheet(
            "font-size: 14px; font-weight: 700; color: #ffffff; "
            "background-color: rgba(0, 0, 0, 255); padding: 4px 8px; border-radius: 7px;"
        )
    elif style_key == "short":
        preview_top.setStyleSheet("font-size: 15px; font-weight: 800; color: #ffffff; letter-spacing: 1px;")
        preview_bottom.setStyleSheet("font-size: 13px; color: #dbe5f3;")
    else:
        preview_top.setStyleSheet("font-size: 15px; font-weight: 800; color: #ffffff;")
        preview_bottom.setStyleSheet(
            "font-size: 13px; color: #ffffff; background-color: rgba(0, 0, 0, 120); "
            "padding: 3px 8px; border-radius: 7px;"
        )

    preview_layout.addStretch(1)
    preview_layout.addWidget(preview_top)
    preview_layout.addWidget(preview_bottom)
    preview_layout.addStretch(1)

    layout.addWidget(title_label, 0, Qt.AlignCenter)
    layout.addWidget(preview_frame)
    return card


def _build_filter_preset_button(label: str):
    btn = QPushButton(label)
    btn.setCheckable(True)
    btn.setObjectName("workflowTabBtn")
    btn.setMinimumHeight(32)
    btn.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
    return btn


def _build_filter_slider_row(title: str, slider: QSlider, value_label: QLabel):
    wrapper = QWidget()
    layout = QVBoxLayout(wrapper)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(4)
    header = QHBoxLayout()
    header.setContentsMargins(0, 0, 0, 0)
    header.setSpacing(8)
    title_label = QLabel(title)
    title_label.setObjectName("helperLabel")
    value_label.setObjectName("helperLabel")
    value_label.setMinimumWidth(42)
    value_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
    header.addWidget(title_label)
    header.addStretch(1)
    header.addWidget(value_label)
    layout.addLayout(header)
    layout.addWidget(slider)
    return wrapper


def _update_device_label(gui):
    import os
    cpu_mode = os.getenv("CAPCAP_DEVICE", "cuda").strip().lower() == "cpu"
    if cpu_mode:
        gui.device_mode_label.setText(t("CPU mode"))
        gui.device_mode_label.setStyleSheet("font-size: 11px; color: #ffa500;")
    else:
        gpu_name = os.getenv("CAPCAP_GPU_NAME", "").strip()
        if gpu_name:
            gui.device_mode_label.setText(gpu_name)
        else:
            gui.device_mode_label.setText(t("GPU mode"))
        gui.device_mode_label.setStyleSheet("font-size: 11px; color: #4ecdc4;")


def build_start_group(gui, left_layout, pinned_header_layout=None):
    _build_hidden_status_widgets(gui)

    gui.video_path_edit = QLineEdit()
    gui.video_path_edit.setPlaceholderText("Choose one video to process...")
    gui.video_path_edit.hide()

    gui.final_output_folder_edit = QLineEdit(os.path.join(gui.workspace_root, "output"))
    gui.final_output_folder_edit.setPlaceholderText("Folder to save final results...")
    gui.final_output_folder_edit.hide()

    gui.run_all_btn = QToolButton()
    gui.run_all_btn.setObjectName("mainActionBtn")
    gui.run_all_btn.setPopupMode(QToolButton.MenuButtonPopup)
    gui._generate_full_action = QAction("Generate Full Pipeline", gui.run_all_btn)
    gui._generate_full_action.triggered.connect(gui.choose_pipeline_steps)
    gui.run_all_btn.setDefaultAction(gui._generate_full_action)
    gui._generate_menu = None

    gui.export_btn = QPushButton("Export")
    gui.export_btn.setObjectName("mainActionBtn")
    gui.export_btn.clicked.connect(gui.export_final_video)

    gui.preview_5s_btn = QPushButton("Fast Preview")
    gui.preview_5s_btn.clicked.connect(gui.preview_five_seconds)
    gui.preview_frame_btn = QPushButton("Open Large Frame Preview")
    gui.preview_frame_btn.clicked.connect(gui.preview_exact_frame)
    gui.open_output_btn = QPushButton("Open Results Folder")
    gui.open_output_btn.clicked.connect(lambda: gui.open_folder(gui.final_output_folder_edit.text()))

    gui.stabilize_button(gui.run_all_btn, min_width=240)
    gui.stabilize_button(gui.export_btn, min_width=180)

    workflow_shell, workflow_shell_layout = _section_card()
    workflow_shell_layout.setSpacing(12)

    workflow_title = QLabel("Workflow")
    workflow_title.setObjectName("statusHeadline")
    workflow_shell_layout.addWidget(workflow_title)

    # Generation milestones remain visible while users work through the
    # configuration pages below.
    gui.workflow_stage_badges = {}
    # Keep the label widgets too: the Translate label is updated with the
    # provider that actually completed the most recent translation.
    gui.workflow_stage_labels = {}
    stage_box = QFrame()
    stage_box.setObjectName("workflowStageBox")
    stage_layout = QVBoxLayout(stage_box)
    stage_layout.setContentsMargins(12, 10, 12, 10)
    stage_layout.setSpacing(6)
    for key, title in (("prepare", "Prepare"), ("transcript", "Transcript"),
                       ("translate", "Translate"), ("tts", "Generate Voice"),
                       ("export", "Export")):
        row = QHBoxLayout()
        label = QLabel(t(title))
        status = QLabel(t("Not started"))
        status.setObjectName("helperLabel")
        row.addWidget(label)
        row.addStretch(1)
        row.addWidget(status)
        stage_layout.addLayout(row)
        gui.workflow_stage_badges[key] = status
        gui.workflow_stage_labels[key] = label
    workflow_shell_layout.addWidget(stage_box)

    gui.device_mode_label = QLabel()
    gui.device_mode_label.setObjectName("helperLabel")
    _update_device_label(gui)
    workflow_shell_layout.addWidget(gui.device_mode_label)

    tab_bar = QWidget()
    tab_bar_layout = QGridLayout(tab_bar)
    tab_bar_layout.setContentsMargins(0, 0, 0, 0)
    tab_bar_layout.setHorizontalSpacing(8)
    tab_bar_layout.setVerticalSpacing(8)
    tab_bar_layout.setColumnStretch(0, 1)
    tab_bar_layout.setColumnStretch(1, 1)
    tab_group = QButtonGroup(gui)
    tab_group.setExclusive(True)
    gui.left_panel_stack = QStackedWidget()
    gui.left_panel_stack.setObjectName("leftPanelStack")

    gui.workflow_page_containers = {}
    gui.workflow_page_hints = {}
    gui.workflow_tab_buttons = {}

    def _make_page(page_key: str):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)

        lock_hint = QLabel("")
        lock_hint.setObjectName("helperLabel")
        lock_hint.setWordWrap(True)
        lock_hint.setVisible(False)
        layout.addWidget(lock_hint)

        bordered = page_key in {"layout", "sequence", "summary", "characters", "review"}
        content = QFrame() if bordered else QWidget()
        if bordered:
            content.setObjectName("statusCard")
        content_layout = QVBoxLayout(content)
        padding = 12 if bordered else 0
        content_layout.setContentsMargins(padding, padding, padding, padding)
        content_layout.setSpacing(10)
        layout.addWidget(content)

        gui.workflow_page_containers[page_key] = content
        gui.workflow_page_hints[page_key] = lock_hint
        return page, content_layout

    pages = []
    media_page, media_layout = _make_page("media")
    audio_page, audio_layout = _make_page("audio")
    # Advanced controls that belong to the Audio workflow are attached here
    # after their shared runtime widgets have been created.
    gui.workflow_audio_layout = audio_layout
    language_page, language_layout = _make_page("language")
    characters_page, characters_layout = _make_page("characters")
    voice_page, voice_layout = _make_page("voice")
    style_page, style_layout = _make_page("style")
    advanced_page, advanced_layout = _make_page("advanced")
    gui.workflow_advanced_layout = advanced_layout
    layout_page, video_layout = _make_page("layout")
    sequence_page, sequence_layout = _make_page("sequence")
    summary_page, summary_layout = _make_page("summary")
    review_page, review_layout = _make_page("review")
    help_page, help_layout = _make_page("help")
    pages.extend([media_page, audio_page, language_page, characters_page, voice_page, style_page, layout_page,
                  sequence_page, summary_page, review_page, advanced_page, help_page])

    def _add_tab(label: str, page_index: int, page_key: str, checked: bool = False):
        btn = QPushButton(label)
        btn.setProperty("page_index", page_index)
        btn.setCheckable(True)
        btn.setChecked(checked)
        btn.setMinimumHeight(34)
        btn.setMinimumWidth(0)
        btn.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        btn.setObjectName("workflowTabBtn")
        tab_group.addButton(btn)
        row = page_index // 2
        col = page_index % 2
        tab_bar_layout.addWidget(btn, row, col)
        btn.toggled.connect(lambda active, idx=page_index: active and gui.left_panel_stack.setCurrentIndex(idx))
        gui.workflow_tab_buttons[page_key] = btn
        return btn

    _add_tab("Media", 0, "media", checked=True)
    gui.audio_tab_btn = _add_tab("Audio", 1, "audio")
    gui.audio_tab_btn.setEnabled(False)
    gui.audio_tab_btn.setToolTip(t("Available after loading a video project"))
    _add_tab("Language", 2, "language")
    _add_tab(t("Context"), 3, "characters")
    _add_tab("Voice", 4, "voice")
    _add_tab("Style", 5, "style")
    _add_tab(t("Video Layout"), 6, "layout")
    _add_tab(t("Opening and ending"), 7, "sequence")
    _add_tab(t("Summary"), 8, "summary")
    _add_tab(t("Result assessment"), 9, "review")
    _add_tab("Advanced", 10, "advanced")
    _add_tab(t("Help"), 11, "help")
    try:
        from ui.utils.workflow_icons import apply_workflow_tab_icons
    except ImportError:
        from utils.workflow_icons import apply_workflow_tab_icons
    apply_workflow_tab_icons(gui.workflow_tab_buttons)
    for page_key, tab_btn in gui.workflow_tab_buttons.items():
        if page_key != "help":
            bind_help(tab_btn, f"editor.tab_{page_key}")
    for page_key, container in gui.workflow_page_containers.items():
        if page_key != "help":
            bind_help(container, f"editor.tab_{page_key}")
    gui.show_progress_btn = QPushButton("Show Progress")
    gui.show_progress_btn.clicked.connect(gui.show_active_progress_dialog)
    gui.show_progress_btn.setVisible(False)
    gui.show_progress_btn.setEnabled(False)
    gui.show_progress_btn.setObjectName("workflowTabBtn")
    gui.show_progress_btn.setMinimumHeight(34)
    gui.show_progress_btn.setMinimumWidth(0)
    gui.show_progress_btn.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
    tab_bar_layout.addWidget(gui.show_progress_btn, 6, 0, 1, 2)
    workflow_shell_layout.addWidget(tab_bar)

    upload_card, upload_layout = _build_collapsible_section(t("Video"))
    upload_card.hide()

    output_layout = media_layout
    # Output is always subtitles + voice. Keep the hidden compatibility
    # control because older settings/project helpers still read it.
    gui.output_mode_combo = QComboBox(gui)
    gui.output_mode_combo.addItem("Vietnamese subtitles + voice")
    gui.output_mode_combo.setCurrentText("Vietnamese subtitles + voice")
    gui.output_mode_combo.hide()

    output_quality_card, output_quality_layout = _section_card()
    output_quality_title = QLabel("Quality")
    output_quality_title.setObjectName("sectionTitle")
    output_quality_layout.addWidget(output_quality_title)
    gui.output_quality_combo = QComboBox()
    gui.output_quality_combo.addItem("Max (source)", "source")
    gui.output_quality_combo.addItem("720p", "720p")
    gui.output_quality_combo.addItem("1080p (Full HD)", "1080p")
    gui.output_quality_combo.addItem("1440p (2K)", "1440p")
    gui.output_quality_combo.addItem("2160p (4K)", "2160p")
    output_quality_layout.addWidget(gui.output_quality_combo)
    output_fps_row = QVBoxLayout()
    output_fps_row.addWidget(QLabel("Frame rate"))
    gui.output_fps_combo = QComboBox()
    gui.output_fps_combo.addItem("Source (Recommended)", "source")
    gui.output_fps_combo.addItem("24 FPS", "24")
    gui.output_fps_combo.addItem("30 FPS", "30")
    gui.output_fps_combo.addItem("60 FPS", "60")
    output_fps_row.addWidget(gui.output_fps_combo)
    output_quality_layout.addLayout(output_fps_row)
    output_ratio_row = QVBoxLayout()
    output_ratio_row.addWidget(QLabel("Ratio"))
    gui.output_ratio_combo = QComboBox()
    gui.output_ratio_combo.addItem("Source (Recommended)", "source")
    gui.output_ratio_combo.addItem("16:9", "16:9")
    gui.output_ratio_combo.addItem("9:16", "9:16")
    gui.output_ratio_combo.addItem("1:1", "1:1")
    gui.output_ratio_combo.addItem("4:3", "4:3")
    gui.output_ratio_combo.currentIndexChanged.connect(gui.on_output_ratio_changed)
    output_ratio_row.addWidget(gui.output_ratio_combo)
    from widgets.output_canvas import choose_custom_canvas
    gui.custom_canvas_btn = QPushButton(t("Custom video canvas"))
    gui.custom_canvas_btn.clicked.connect(lambda: choose_custom_canvas(gui))
    output_ratio_row.addWidget(gui.custom_canvas_btn)
    output_quality_layout.addLayout(output_ratio_row)
    output_scale_row = QVBoxLayout()
    output_scale_row.addWidget(QLabel("Canvas"))
    gui.output_scale_mode_combo = QComboBox()
    gui.output_scale_mode_combo.addItem("Fit", "fit")
    gui.output_scale_mode_combo.addItem("Fill", "fill")
    gui.output_scale_mode_combo.currentIndexChanged.connect(gui.on_output_scale_mode_changed)
    output_scale_row.addWidget(gui.output_scale_mode_combo)
    gui.reset_framing_btn = QPushButton("Reset Framing")
    gui.reset_framing_btn.setToolTip("Reset the fill focus to center")
    gui.reset_framing_btn.hide()
    output_scale_row.addWidget(gui.reset_framing_btn)
    output_quality_layout.addLayout(output_scale_row)
    gui.auto_layer_reframe_cb = QCheckBox(t("Auto-adjust layers"))
    gui.auto_layer_reframe_cb.setChecked(True)
    output_quality_layout.addWidget(gui.auto_layer_reframe_cb)
    output_layout.addWidget(output_quality_card)

    audio_cleanup_card, audio_cleanup_layout = _section_card()
    audio_cleanup_title = QLabel("Audio Processing")
    audio_cleanup_title.setObjectName("sectionTitle")
    audio_cleanup_layout.addWidget(audio_cleanup_title)
    gui.audio_handling_combo = QComboBox()
    gui.audio_handling_combo.addItem("Fast (recommended)", "fast")
    gui.audio_handling_combo.addItem("Cleaner voice (remove original voice)", "clean")
    gui.audio_handling_combo.setCurrentIndex(0)
    audio_cleanup_layout.addWidget(gui.audio_handling_combo)
    gui.audio_handling_hint_label = QLabel("Fast transcribes the full source mix. Cleaner separates vocals for transcription; choose Music Layer separately for the final mix.", gui)
    gui.audio_handling_hint_label.setObjectName("helperLabel")
    gui.audio_handling_hint_label.setWordWrap(True)
    audio_cleanup_layout.addWidget(gui.audio_handling_hint_label)

    output_layout.addWidget(audio_cleanup_card)
    characters_layout.addWidget(gui.character_controller.build_panel())
    if getattr(gui.character_controller, "series_button", None) is not None:
        bind_help(gui.character_controller.series_button, "series_memory.dialog")

    if hasattr(gui, "update_speaker_diarization_availability"):
        gui.update_speaker_diarization_availability()

    gui.lang_whisper_combo = QComboBox()
    from language_support import LANGUAGES, SOURCE_LANGUAGES
    for label, code in SOURCE_LANGUAGES:
        gui.lang_whisper_combo.addItem(t(label), code)
    idx_zh = gui.lang_whisper_combo.findData("zh")
    if idx_zh >= 0:
        gui.lang_whisper_combo.setCurrentIndex(idx_zh)
    gui.lang_whisper_combo.currentIndexChanged.connect(gui.on_source_language_changed)
    gui.lang_target_combo = QComboBox()
    for label, code in LANGUAGES:
        gui.lang_target_combo.addItem(t(label), code)
    saved_target_lang = str(getattr(gui, "settings", None).value("target_language", "vi") if getattr(gui, "settings", None) else "vi" or "vi").strip().lower()
    target_idx = gui.lang_target_combo.findData(saved_target_lang)
    gui.lang_target_combo.setCurrentIndex(target_idx if target_idx >= 0 else 0)
    language_pair_card, language_pair_layout = _section_card()
    language_pair_title = QLabel("Language Pair")
    language_pair_title.setObjectName("sectionTitle")
    language_pair_layout.addWidget(language_pair_title)
    source_row = QVBoxLayout()
    source_row.addWidget(QLabel("Original language"))
    source_row.addWidget(gui.lang_whisper_combo)
    target_row = QVBoxLayout()
    target_row.addWidget(QLabel("Translate to"))
    target_row.addWidget(gui.lang_target_combo)
    language_pair_layout.addLayout(source_row)
    language_pair_layout.addLayout(target_row)
    language_layout.addWidget(language_pair_card)
    gui.lang_target_combo.currentIndexChanged.connect(gui.on_target_language_changed)

    presentation_card, presentation_layout = _section_card()
    presentation_layout.addWidget(_section_title(t("Subtitles")))
    gui.subtitle_presentation_card = presentation_card
    language_layout.addWidget(presentation_card)

    hybrid_card, hybrid_layout = _section_card()
    hybrid_layout.addWidget(_section_title(t("Hybrid OCR + STT")))
    hybrid_hint = QLabel(t("Compare OCR and speech recognition side by side to recover missed dialogue and filter out on-screen text."))
    hybrid_hint.setObjectName("helperLabel")
    hybrid_hint.setWordWrap(True)
    hybrid_layout.addWidget(hybrid_hint)
    gui.hybrid_compare_btn = QPushButton(t("Compare OCR + STT"))
    gui.hybrid_compare_btn.clicked.connect(lambda: gui.open_hybrid_transcript_dialog())
    hybrid_layout.addWidget(gui.hybrid_compare_btn)
    language_layout.addWidget(hybrid_card)

    transcript_qa_card, transcript_qa_layout = _section_card()
    transcript_qa_layout.addWidget(_section_title(t("AI Transcript Check")))
    transcript_qa_hint = QLabel(t("Audit and clean OCR/ASR typos in the original transcript with AI before translating."))
    transcript_qa_hint.setObjectName("helperLabel")
    transcript_qa_hint.setWordWrap(True)
    transcript_qa_layout.addWidget(transcript_qa_hint)
    gui.language_check_transcript_btn = QPushButton(t("Check transcript (AI)"))
    gui.language_check_transcript_btn.clicked.connect(lambda: gui.open_ai_transcript_check())
    transcript_qa_layout.addWidget(gui.language_check_transcript_btn)
    language_layout.addWidget(transcript_qa_card)

    gui.voice_section_card = gui.workflow_page_containers["voice"]
    gui.voice_engine_combo = QComboBox()
    gui.voice_engine_combo.addItem("Piper Voice", "piper")
    gui.voice_engine_combo.addItem("VieNeu TTS", "vieneu")
    gui.voice_engine_combo.addItem("OmniVoice (audio.cpp)", "omnivoice")
    gui.voice_engine_combo.addItem("CapCut API (Beta)", "capcut")
    gui.voice_engine_combo.addItem("ElevenLabs API", "elevenlabs")
    gui.free_voice_combo = QComboBox()
    gui.voice_gender_combo = QComboBox()
    gui.voice_gender_combo.addItems(["Any", "Male", "Female"])
    # Default to the bundled Ngọc Huyền voice and its matching gender. Users
    # can choose Any to show the complete voice list.
    gui.voice_gender_combo.setCurrentText("Female")
    gui.voice_gender_combo.currentTextChanged.connect(gui.on_voice_gender_changed)
    gui.voice_speed_spin = QComboBox(gui)
    gui.voice_speed_spin.setEditable(True)
    speed_presets = [
        ("0.8x", 0.8),
        ("0.85x", 0.85),
        ("0.9x", 0.9),
        ("0.95x", 0.95),
        ("1.0x (Normal)", 1.0),
        ("1.05x", 1.05),
        ("1.1x", 1.1),
        ("1.15x", 1.15),
        ("1.2x", 1.2),
        ("1.25x", 1.25),
        ("1.3x", 1.3),
        ("1.4x", 1.4),
        ("1.5x", 1.5),
        ("1.6x", 1.6),
        ("1.8x", 1.8),
        ("2.0x", 2.0),
    ]
    for label, val in speed_presets:
        gui.voice_speed_spin.addItem(label, val)
    normal_idx = [v for _, v in speed_presets].index(1.0)
    gui.voice_speed_spin.setCurrentIndex(normal_idx)
    gui.voice_timing_sync_combo = QComboBox()
    from services.reading_rhythm import READING_RHYTHM, prefers_reading_rhythm
    gui.voice_timing_sync_combo.addItems(["Off", "Smart", "Timeline Priority", "Force Fit", READING_RHYTHM])
    gui.voice_timing_sync_combo.setCurrentText("Smart")
    gui.voice_rhythm_extend_cb = QCheckBox("Automatically extend video")
    gui.voice_rhythm_extend_cb.setToolTip("Use gaps between lines first, then slow the video to fit the remaining speech.")

    def _on_voice_timing_sync_changed(_value: str = ""):
        mode = current_source_text(gui.voice_timing_sync_combo)
        gui.voice_rhythm_extend_cb.setVisible(prefers_reading_rhythm(mode))
        if hasattr(gui, "timeline") and gui.timeline is not None:
            gui.timeline.set_voice_sync_mode(mode)
    gui.voice_timing_sync_combo.currentIndexChanged.connect(_on_voice_timing_sync_changed)
    _on_voice_timing_sync_changed()
    gui.free_voice_combo.currentIndexChanged.connect(gui.on_selected_voice_changed)
    gui.voice_engine_combo.currentIndexChanged.connect(gui.on_voice_engine_changed)
    watch_capcut_selection(gui.voice_engine_combo)
    gui.preview_voice_btn = QPushButton("Preview Selected Voice")
    gui.preview_voice_btn.clicked.connect(gui.preview_selected_voice_sample)
    gui.voice_preview_meta_label = QLabel("Listen to a short sample before generating the full voice track.", gui)
    gui.voice_preview_meta_label.setObjectName("helperLabel")
    gui.voice_preview_meta_label.setWordWrap(True)
    gui.voice_preview_meta_label.hide()
    voice_setup_card, voice_setup_layout = _section_card()
    voice_setup_title = QLabel("Voice Setup")
    voice_setup_title.setObjectName("sectionTitle")
    voice_setup_layout.addWidget(voice_setup_title)
    voice_setup_layout.addWidget(QLabel("Voice engine"))
    voice_setup_layout.addWidget(gui.voice_engine_combo)
    from engines.omnivoice_tts import INFERENCE_PRESETS, inference_steps
    gui.omnivoice_quality_panel = QWidget()
    omni_quality_layout = QVBoxLayout(gui.omnivoice_quality_panel)
    omni_quality_layout.setContentsMargins(0, 0, 0, 0)
    omni_quality_layout.setSpacing(6)
    omni_quality_layout.addWidget(QLabel(t("OmniVoice generation quality")))
    gui.omnivoice_quality_combo = QComboBox()
    for label, steps, description in INFERENCE_PRESETS:
        gui.omnivoice_quality_combo.addItem(t(label), steps)
        gui.omnivoice_quality_combo.setItemData(gui.omnivoice_quality_combo.count()-1, t(description), Qt.ToolTipRole)
    selected_steps = inference_steps(gui.settings.value("omnivoice_steps", inference_steps()))
    os.environ["CAPCAP_OMNIVOICE_STEPS"] = str(selected_steps)
    gui.omnivoice_quality_combo.setCurrentIndex(gui.omnivoice_quality_combo.findData(selected_steps))
    gui.omnivoice_quality_hint = QLabel(t(next(p[2] for p in INFERENCE_PRESETS if p[1] == selected_steps)))
    gui.omnivoice_quality_hint.setObjectName("helperLabel")
    gui.omnivoice_quality_hint.setWordWrap(True)
    gui.omnivoice_quality_combo.currentIndexChanged.connect(gui.on_omnivoice_quality_changed)
    omni_quality_layout.addWidget(gui.omnivoice_quality_combo)
    omni_quality_layout.addWidget(gui.omnivoice_quality_hint)
    gui.omnivoice_quality_panel.hide()
    voice_setup_layout.addWidget(gui.omnivoice_quality_panel)
    gui.fast_voice_panel = QWidget()
    fast_voice_layout = QVBoxLayout(gui.fast_voice_panel)
    fast_voice_layout.setContentsMargins(0, 0, 0, 0)
    fast_voice_layout.setSpacing(8)
    gui.voice_selector_label = QLabel("Voice model")
    fast_voice_layout.addWidget(gui.voice_selector_label)
    voice_picker_row = QHBoxLayout()
    voice_picker_row.setSpacing(6)
    voice_picker_row.addWidget(gui.free_voice_combo, 1)
    gui.create_voice_clone_btn = QPushButton("+ Clone Voice")
    gui.create_voice_clone_btn.setCursor(Qt.PointingHandCursor)
    gui.create_voice_clone_btn.setToolTip("Create a new voice from a reference audio sample (VieNeu-TTS)")
    gui.create_voice_clone_btn.clicked.connect(gui.open_create_voice_clone_dialog)
    gui.create_voice_clone_btn.hide()
    voice_picker_row.addWidget(gui.create_voice_clone_btn)
    fast_voice_layout.addLayout(voice_picker_row)
    fast_voice_layout.addWidget(QLabel("Voice type"))
    fast_voice_layout.addWidget(gui.voice_gender_combo)
    gui.voice_speed_label = QLabel("Voice speed")
    fast_voice_layout.addWidget(gui.voice_speed_label)
    fast_voice_layout.addWidget(gui.voice_speed_spin)
    voice_setup_layout.addWidget(gui.fast_voice_panel)

    # Voice preview belongs to the global/default voice configuration.  It is
    # deliberately kept outside the per-speaker diarization controls below.
    voice_setup_layout.addWidget(gui.preview_voice_btn)
    voice_setup_layout.addWidget(gui.voice_preview_meta_label)
    voice_setup_layout.addWidget(
        gui.make_helper_label(
            t("Above is the default voice. You can assign separate voices per character/speaker.")
        )
    )
    gui.assign_speaker_voices_btn = QPushButton(t("Assign voices per speaker"))
    gui.assign_speaker_voices_btn.setToolTip(
        t("Open Characters & Context to assign a voice for each detected speaker.")
    )
    gui.assign_speaker_voices_btn.clicked.connect(
        lambda _checked=False: gui.character_controller.open_editor()
        if hasattr(gui, "character_controller") and hasattr(gui.character_controller, "open_editor")
        else None
    )
    voice_setup_layout.addWidget(gui.assign_speaker_voices_btn)
    # These legacy tuning controls are retained for internal compatibility
    # after removing the Voice Tuning panel, but must never become orphaned
    # top-level widgets.
    gui.ai_dubbing_rewrite_cb = QCheckBox("Use AI Rewrite Dubbing for voice timing", gui)
    gui.ai_dubbing_rewrite_cb.setChecked(False)
    gui.ai_dubbing_rewrite_cb.hide()
    gui.ai_dubbing_rewrite_hint_label = QLabel(
        "Keeps subtitle text readable, but lets AI create a shorter spoken version for TTS when timing is tight.",
        gui,
    )
    gui.ai_dubbing_rewrite_hint_label.setObjectName("helperLabel")
    gui.ai_dubbing_rewrite_hint_label.setWordWrap(True)
    gui.ai_dubbing_rewrite_hint_label.hide()
    voice_layout.addWidget(voice_setup_card)

    voice_timing_card, voice_timing_layout = _section_card()
    timing_title = QLabel("Voice timing synchronization")
    timing_title.setObjectName("sectionTitle")
    timing_hint = QLabel("Controls how generated voice timing follows the subtitle timeline.")
    timing_hint.setObjectName("helperLabel")
    timing_hint.setWordWrap(True)
    voice_timing_layout.addWidget(timing_title)
    voice_timing_layout.addWidget(timing_hint)
    voice_timing_layout.addWidget(gui.voice_timing_sync_combo)
    voice_timing_layout.addWidget(gui.voice_rhythm_extend_cb)
    voice_layout.addWidget(voice_timing_card)

    subtitle_card = QWidget()
    subtitle_layout = QVBoxLayout(subtitle_card)
    subtitle_layout.setContentsMargins(0, 0, 0, 0)
    subtitle_layout.setSpacing(10)
    gui.subtitle_style_card = subtitle_card
    base_style_label = QLabel("Presets")
    base_style_label.setObjectName("sectionTitle")
    subtitle_layout.addWidget(base_style_label)
    gui.subtitle_preset_tiktok_radio = QRadioButton("TikTok")
    gui.subtitle_preset_youtube_radio = QRadioButton("YouTube")
    gui.subtitle_preset_minimal_radio = QRadioButton("Short")
    gui.subtitle_preset_custom_radio = QRadioButton("Custom")
    gui.subtitle_preset_youtube_radio.setChecked(True)
    gui.subtitle_preset_group = QButtonGroup(gui)
    gui.subtitle_preset_group.addButton(gui.subtitle_preset_tiktok_radio)
    gui.subtitle_preset_group.addButton(gui.subtitle_preset_youtube_radio)
    gui.subtitle_preset_group.addButton(gui.subtitle_preset_minimal_radio)
    gui.subtitle_preset_group.addButton(gui.subtitle_preset_custom_radio)

    preset_grid = QGridLayout()
    preset_grid.setContentsMargins(0, 0, 0, 0)
    preset_grid.setHorizontalSpacing(8)
    preset_grid.setVerticalSpacing(8)
    preset_grid.setColumnStretch(0, 1)
    preset_grid.setColumnStretch(1, 1)
    preset_grid.addWidget(_build_style_preset_card("TikTok", "TRENDING", "WORDS POP", gui.subtitle_preset_tiktok_radio), 0, 0)
    preset_grid.addWidget(_build_style_preset_card("YouTube", "Clean subtitle", "with solid box", gui.subtitle_preset_youtube_radio), 0, 1)
    preset_grid.addWidget(_build_style_preset_card("Short", "HELLO", "world", gui.subtitle_preset_minimal_radio), 1, 0)
    preset_grid.addWidget(_build_style_preset_card("Custom", "My", "style", gui.subtitle_preset_custom_radio), 1, 1)
    subtitle_layout.addLayout(preset_grid)

    style_library_card, style_library_layout = _section_card()
    style_library_title = QLabel("Saved Styles")
    style_library_title.setObjectName("sectionTitle")
    style_library_layout.addWidget(style_library_title)
    gui.save_subtitle_style_btn = QPushButton("+ Save This Style")
    gui.save_subtitle_style_btn.clicked.connect(gui.save_current_subtitle_style_preset)
    gui.saved_subtitle_style_combo = QComboBox()
    gui.saved_subtitle_style_combo.addItem(t("My Presets"))
    gui.saved_subtitle_style_combo.currentIndexChanged.connect(gui.load_selected_subtitle_style_preset)
    style_library_layout.addWidget(gui.save_subtitle_style_btn)
    style_library_layout.addWidget(gui.saved_subtitle_style_combo)

    preset_actions_row = QHBoxLayout()
    preset_actions_row.setSpacing(6)
    gui.rename_subtitle_style_btn = QPushButton(t("Rename"))
    gui.rename_subtitle_style_btn.setEnabled(False)
    gui.rename_subtitle_style_btn.clicked.connect(gui.rename_current_subtitle_style_preset)
    preset_actions_row.addWidget(gui.rename_subtitle_style_btn)

    gui.delete_subtitle_style_btn = QPushButton(t("Delete"))
    gui.delete_subtitle_style_btn.setEnabled(False)
    gui.delete_subtitle_style_btn.clicked.connect(gui.delete_current_subtitle_style_preset)
    preset_actions_row.addWidget(gui.delete_subtitle_style_btn)
    style_library_layout.addLayout(preset_actions_row)
    subtitle_layout.addWidget(style_library_card)
    gui.style_library_card = style_library_card

    highlight_card, highlight_card_layout = _build_collapsible_section("Keyword Highlight", start_expanded=False)
    gui.subtitle_highlight_color_combo = QComboBox()
    gui.subtitle_highlight_color_combo.addItems(["Yellow", "Cyan", "Green", "Pink"])
    highlight_color_row = QHBoxLayout()
    highlight_color_row.addWidget(QLabel("Color:"))
    highlight_color_row.addWidget(gui.subtitle_highlight_color_combo, 1)
    highlight_card_layout.addLayout(highlight_color_row)

    subtitle_layout.addWidget(highlight_card)
    gui.highlight_card = highlight_card

    position_card, position_layout = _build_collapsible_section(t("Text Position"), start_expanded=False)
    position_wrapper = QFrame()
    position_wrapper.setObjectName("statusCard")
    position_wrapper_layout = QVBoxLayout(position_wrapper)
    position_wrapper_layout.setContentsMargins(12, 12, 12, 12)
    position_wrapper_layout.setSpacing(10)

    position_grid = QGridLayout()
    position_grid.setContentsMargins(0, 0, 0, 0)
    position_grid.setHorizontalSpacing(10)
    position_grid.setVerticalSpacing(8)

    gui.subtitle_position_mode_combo = QComboBox()
    gui.subtitle_position_mode_combo.addItem("Quick placement", "anchor")
    gui.subtitle_position_mode_combo.addItem("Custom X/Y", "custom")
    gui.subtitle_align_label = QLabel(t("Placement:"))
    gui.subtitle_align_combo = QComboBox()
    gui.subtitle_align_combo.addItems(["Bottom", "Bottom Left", "Bottom Right", "Center", "Top"])
    gui.subtitle_align_combo.setCurrentText("Bottom")
    gui.subtitle_custom_x_label = QLabel(t("Custom X:"))
    gui.subtitle_custom_x_spin = ReliableSpinBox()
    gui.subtitle_custom_x_spin.setRange(0, 100)
    gui.subtitle_custom_x_spin.setValue(50)
    gui.subtitle_custom_x_spin.setSuffix(" %")
    gui.subtitle_custom_y_label = QLabel(t("Custom Y:"))
    gui.subtitle_custom_y_spin = ReliableSpinBox()
    gui.subtitle_custom_y_spin.setRange(0, 100)
    gui.subtitle_custom_y_spin.setValue(86)
    gui.subtitle_custom_y_spin.setSuffix(" %")
    gui.subtitle_bottom_offset_label = QLabel(t("Vertical Offset:"))
    gui.subtitle_bottom_offset_spin = ReliableSpinBox()
    gui.subtitle_bottom_offset_spin.setRange(0, 300)
    gui.subtitle_bottom_offset_spin.setValue(30)
    gui.subtitle_bottom_offset_spin.setSuffix(" px")

    position_grid.addWidget(QLabel(t("Placement mode:")), 0, 0)
    position_grid.addWidget(gui.subtitle_position_mode_combo, 0, 1)
    position_grid.addWidget(gui.subtitle_align_label, 1, 0)
    position_grid.addWidget(gui.subtitle_align_combo, 1, 1)
    position_grid.addWidget(gui.subtitle_custom_x_label, 2, 0)
    position_grid.addWidget(gui.subtitle_custom_x_spin, 2, 1)
    position_grid.addWidget(gui.subtitle_custom_y_label, 3, 0)
    position_grid.addWidget(gui.subtitle_custom_y_spin, 3, 1)
    position_grid.addWidget(gui.subtitle_bottom_offset_label, 4, 0)
    position_grid.addWidget(gui.subtitle_bottom_offset_spin, 4, 1)

    position_wrapper_layout.addLayout(position_grid)
    position_layout.addWidget(position_wrapper)
    subtitle_layout.addWidget(position_card)
    gui.subtitle_position_card = position_card

    timing_card, timing_layout = _build_collapsible_section(t("Animation"), start_expanded=False)
    timing_wrapper = QFrame()
    timing_wrapper.setObjectName("statusCard")
    timing_wrapper_layout = QVBoxLayout(timing_wrapper)
    timing_wrapper_layout.setContentsMargins(12, 12, 12, 12)
    timing_wrapper_layout.setSpacing(10)

    timing_grid = QGridLayout()
    timing_grid.setContentsMargins(0, 0, 0, 0)
    timing_grid.setHorizontalSpacing(10)
    timing_grid.setVerticalSpacing(8)

    custom_title_card, custom_title_layout = _build_collapsible_section(t("Text Style"), start_expanded=False)
    custom_wrapper = QFrame()
    custom_wrapper.setObjectName("statusCard")
    custom_wrapper_layout = QVBoxLayout(custom_wrapper)
    custom_wrapper_layout.setContentsMargins(12, 12, 12, 12)
    custom_wrapper_layout.setSpacing(10)
    gui.custom_settings_toggle_btn = QToolButton()
    gui.custom_settings_toggle_btn.setText(t("▼ Style Details"))
    gui.custom_settings_toggle_btn.setCheckable(True)
    gui.custom_settings_toggle_btn.setChecked(True)
    gui.custom_settings_toggle_btn.setToolButtonStyle(Qt.ToolButtonTextOnly)
    gui.custom_settings_toggle_btn.setStyleSheet("QToolButton { text-align: left; font-weight: 700; color: #dbe5f3; border: none; padding: 0; }")
    custom_wrapper_layout.addWidget(gui.custom_settings_toggle_btn)

    gui.custom_settings_content = QWidget()
    custom_controls_layout = QGridLayout(gui.custom_settings_content)
    custom_controls_layout.setContentsMargins(0, 0, 0, 0)
    custom_controls_layout.setHorizontalSpacing(10)
    custom_controls_layout.setVerticalSpacing(8)

    gui.subtitle_font_combo = QComboBox()
    gui.subtitle_font_combo.setEditable(True)
    gui.subtitle_font_combo.addItems(["Montserrat", "Roboto", "Inter", "Poppins", "Arial", "Segoe UI", "Tahoma", "Verdana", "Times New Roman"])
    gui.subtitle_font_combo.setCurrentText("Segoe UI")
    gui.subtitle_font_size_spin = ReliableSpinBox()
    # Retained as the canonical source-video size for projects/export. The
    # percentage picker below is the user-facing control.
    gui.subtitle_font_size_spin.setRange(1, 1000)
    gui.subtitle_font_size_spin.setValue(60)
    from widgets.font_controls import font_scale_input
    gui.subtitle_font_scale_spin = font_scale_input()
    gui.subtitle_color_btn = QPushButton("White")
    gui.subtitle_color_hex = "#FFFFFF"
    gui.subtitle_color_btn.clicked.connect(gui.choose_subtitle_color)
    gui.subtitle_background_color_btn = QPushButton("#000000")
    gui.subtitle_background_color_hex = "#000000"
    gui.subtitle_background_color_btn.clicked.connect(gui.choose_subtitle_background_color)
    gui.subtitle_background_cb = QCheckBox(t("Background Box"))
    gui.subtitle_background_cb.setChecked(False)
    gui.subtitle_outline_cb = QCheckBox(t("Text Outline"))
    gui.subtitle_outline_cb.setChecked(True)
    gui.subtitle_bold_cb = QCheckBox(t("Bold"))
    gui.subtitle_bold_cb.setChecked(True)
    gui.subtitle_speaker_colors_cb = QCheckBox(t("Use speaker colors"))
    gui.subtitle_speaker_colors_cb.setToolTip(
        "Use each diarized speaker's TS1 color for their subtitle text."
    )
    gui.subtitle_single_line_cb = QCheckBox(t("Single-line subtitle (Netflix)"))
    gui.subtitle_single_line_cb.setChecked(False)
    gui.subtitle_animation_combo = QComboBox()
    gui.subtitle_animation_combo.addItems(
        ["Static", "Pop In", "Slide Up", "Fade In", "Fade Out", "Pulse", "Background Appear", "Typewriter", "Word Highlight Karaoke"]
    )
    gui.subtitle_animation_combo.setCurrentText("Pop In")
    gui.subtitle_animation_combo.currentTextChanged.connect(lambda _value: gui.on_subtitle_animation_changed())
    gui.subtitle_animation_time_spin = ReliableDoubleSpinBox()
    gui.subtitle_animation_time_spin.setRange(0.1, 2.5)
    gui.subtitle_animation_time_spin.setSingleStep(0.05)
    gui.subtitle_animation_time_spin.setDecimals(2)
    gui.subtitle_animation_time_spin.setValue(0.22)
    gui.subtitle_animation_time_spin.setSuffix(" s")
    gui.subtitle_animation_time_label = QLabel(t("Duration"))
    gui.subtitle_bg_alpha_spin = ReliableDoubleSpinBox()
    gui.subtitle_bg_alpha_spin.setRange(0.0, 1.0)
    gui.subtitle_bg_alpha_spin.setSingleStep(0.05)
    gui.subtitle_bg_alpha_spin.setDecimals(2)
    gui.subtitle_bg_alpha_spin.setValue(0.6)
    gui.subtitle_bg_alpha_spin.setSuffix(" alpha")
    gui.subtitle_karaoke_timing_label = QLabel(t("Text Timing"))
    gui.subtitle_karaoke_timing_combo = QComboBox()
    gui.subtitle_karaoke_timing_combo.addItem("Vietnamese pacing", "vietnamese")
    gui.subtitle_karaoke_timing_combo.addItem("Source speech timing", "source")
    gui.subtitle_karaoke_timing_combo.setCurrentIndex(0)
    gui.subtitle_karaoke_timing_combo.currentTextChanged.connect(lambda _value: gui.update_subtitle_preview_style())

    custom_controls_layout.addWidget(QLabel("Font:"), 0, 0)
    custom_controls_layout.addWidget(gui.subtitle_font_combo, 0, 1)
    custom_controls_layout.addWidget(QLabel("Size:"), 1, 0)
    custom_controls_layout.addWidget(gui.subtitle_font_scale_spin, 1, 1)
    custom_controls_layout.addWidget(QLabel("Text Color:"), 2, 0)
    custom_controls_layout.addWidget(gui.subtitle_color_btn, 2, 1)
    custom_controls_layout.addWidget(gui.subtitle_outline_cb, 3, 0)
    custom_controls_layout.addWidget(gui.subtitle_bold_cb, 3, 1)
    custom_controls_layout.addWidget(gui.subtitle_speaker_colors_cb, 4, 0, 1, 2)
    custom_wrapper_layout.addWidget(gui.custom_settings_content)
    custom_title_layout.addWidget(custom_wrapper)
    subtitle_layout.addWidget(custom_title_card)
    gui.custom_title_card = custom_title_card

    single_line_card, single_line_layout = _build_collapsible_section("Single Line Subtitle", start_expanded=False)
    single_line_wrapper = QFrame()
    single_line_wrapper.setObjectName("statusCard")
    single_line_grid = QGridLayout(single_line_wrapper)
    single_line_grid.setContentsMargins(12, 12, 12, 12)
    gui.subtitle_single_line_cb.setText("Enable Netflix-style single-line subtitles")
    gui.subtitle_words_per_segment_spin = ReliableSpinBox()
    gui.subtitle_words_per_segment_spin.setRange(1, 20)
    gui.subtitle_words_per_segment_spin.setValue(4)
    gui.subtitle_words_per_segment_spin.setSuffix(" words")
    single_line_grid.addWidget(gui.subtitle_single_line_cb, 0, 0, 1, 2)
    single_line_grid.addWidget(QLabel("Words per segment:"), 1, 0)
    single_line_grid.addWidget(gui.subtitle_words_per_segment_spin, 1, 1)
    single_line_layout.addWidget(single_line_wrapper)
    subtitle_layout.addWidget(single_line_card)

    background_card, background_layout = _build_collapsible_section("Background", start_expanded=False)
    background_wrapper = QFrame()
    background_wrapper.setObjectName("statusCard")
    background_wrapper_layout = QGridLayout(background_wrapper)
    background_wrapper_layout.setContentsMargins(12, 12, 12, 12)
    background_wrapper_layout.setHorizontalSpacing(10)
    background_wrapper_layout.setVerticalSpacing(8)
    background_wrapper_layout.addWidget(gui.subtitle_background_cb, 0, 0, 1, 2)
    gui.subtitle_background_width_combo = QComboBox()
    gui.subtitle_background_width_combo.addItem("Fit Text (per line)", "fit_text")
    gui.subtitle_background_width_combo.addItem("Full Subtitle Block (Exact)", "full_area")
    gui.subtitle_background_width_combo.setToolTip(
        "Fit Text is the fast default and wraps each subtitle line.\n"
        "Full Subtitle Block is an advanced exact-layout option; it measures libass after editing settles."
    )
    background_wrapper_layout.addWidget(QLabel("Width:"), 1, 0)
    background_wrapper_layout.addWidget(gui.subtitle_background_width_combo, 1, 1)
    gui.subtitle_background_exact_hint = QLabel(
        "Exact layout updates after editing stops. Fit Text is recommended for fastest editing."
    )
    gui.subtitle_background_exact_hint.setObjectName("subtleHint")
    gui.subtitle_background_exact_hint.setWordWrap(True)
    gui.subtitle_background_exact_hint.setVisible(False)
    background_wrapper_layout.addWidget(gui.subtitle_background_exact_hint, 2, 0, 1, 2)
    gui.subtitle_background_shape_label = QLabel("Shape:")
    gui.subtitle_background_shape_combo = QComboBox()
    gui.subtitle_background_shape_combo.addItem("Rectangle", "rectangle")
    gui.subtitle_background_shape_combo.setToolTip("Subtitle background shape.")
    gui.subtitle_background_shape_label.setVisible(False)
    gui.subtitle_background_shape_combo.setVisible(False)
    background_wrapper_layout.addWidget(gui.subtitle_background_shape_label, 3, 0)
    background_wrapper_layout.addWidget(gui.subtitle_background_shape_combo, 3, 1)
    gui.subtitle_background_padding_spin = ReliableSpinBox()
    gui.subtitle_background_padding_spin.setRange(0, 30)
    gui.subtitle_background_padding_spin.setValue(6)
    gui.subtitle_background_padding_spin.setSuffix(" px")
    background_wrapper_layout.addWidget(QLabel("Padding:"), 4, 0)
    background_wrapper_layout.addWidget(gui.subtitle_background_padding_spin, 4, 1)
    gui.subtitle_background_radius_spin = ReliableSpinBox()
    gui.subtitle_background_radius_spin.setRange(0, 80)
    gui.subtitle_background_radius_spin.setValue(0)
    gui.subtitle_background_radius_spin.setSuffix(" px")
    gui.subtitle_background_radius_spin.setToolTip("Round the subtitle background corners.")
    background_wrapper_layout.addWidget(QLabel("Corner radius:"), 5, 0)
    background_wrapper_layout.addWidget(gui.subtitle_background_radius_spin, 5, 1)
    background_wrapper_layout.addWidget(QLabel("Color:"), 6, 0)
    background_wrapper_layout.addWidget(gui.subtitle_background_color_btn, 6, 1)
    background_wrapper_layout.addWidget(QLabel("Opacity:"), 7, 0)
    background_wrapper_layout.addWidget(gui.subtitle_bg_alpha_spin, 7, 1)
    background_layout.addWidget(background_wrapper)
    subtitle_layout.addWidget(background_card)
    gui.subtitle_background_card = background_card

    timing_grid.addWidget(QLabel("Animation:"), 0, 0)
    timing_grid.addWidget(gui.subtitle_animation_combo, 0, 1)
    timing_grid.addWidget(gui.subtitle_animation_time_label, 1, 0)
    timing_grid.addWidget(gui.subtitle_animation_time_spin, 1, 1)
    timing_grid.addWidget(gui.subtitle_karaoke_timing_label, 2, 0)
    timing_grid.addWidget(gui.subtitle_karaoke_timing_combo, 2, 1)

    timing_wrapper_layout.addLayout(timing_grid)
    timing_layout.addWidget(timing_wrapper)
    subtitle_layout.addWidget(timing_card)
    gui.subtitle_timing_card = timing_card

    gui.subtitle_preset_summary_label = QLabel()
    gui.subtitle_preset_summary_label.setObjectName("helperLabel")
    gui.subtitle_preset_summary_label.setWordWrap(True)
    gui.subtitle_preset_summary_label.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Minimum)
    gui.subtitle_preset_summary_label.setTextInteractionFlags(Qt.NoTextInteraction)
    subtitle_layout.addWidget(gui.subtitle_preset_summary_label)

    gui.subtitle_x_offset_spin = ReliableSpinBox()
    gui.subtitle_x_offset_spin.setRange(-400, 400)
    gui.subtitle_x_offset_spin.setValue(0)
    gui.subtitle_x_offset_spin.hide()

    def _toggle_custom_section(checked: bool):
        gui.custom_settings_toggle_btn.setText(t("▼ Style Details") if checked else t("▶ Style Details"))
        gui.custom_settings_content.setVisible(checked)

    gui.custom_settings_toggle_btn.toggled.connect(_toggle_custom_section)
    style_layout.addWidget(subtitle_card)

    audio_mix_layout = audio_layout
    audio_mix_inner_card, audio_mix_inner_layout = _section_card()
    audio_mix_title = QLabel("Quick Mix Preset")
    audio_mix_title.setObjectName("sectionTitle")
    audio_mix_inner_layout.addWidget(audio_mix_title)
    gui.audio_mix_preset_combo = QComboBox()
    gui.audio_mix_preset_combo.addItem("Original Only", "original_only")
    gui.audio_mix_preset_combo.addItem("Prefer Original", "prefer_original")
    gui.audio_mix_preset_combo.addItem("Balanced", "balanced")
    gui.audio_mix_preset_combo.addItem("Prefer Dub", "prefer_dub")
    gui.audio_mix_preset_combo.addItem("Dub Only", "dub_only")
    gui.audio_mix_preset_combo.addItem("Custom", "custom")
    gui.audio_mix_preset_combo.setCurrentIndex(2)
    audio_mix_inner_layout.addWidget(gui.audio_mix_preset_combo)
    from widgets.named_presets import NamedPresets
    from ui.utils.audio_mix_settings import capture_preset, apply_preset
    gui.saved_audio_mix_presets = NamedPresets(gui, settings=gui.settings, key="custom_audio_mix_presets",
        capture=lambda: capture_preset(gui), apply=lambda value: apply_preset(gui, value))
    audio_mix_inner_layout.addWidget(gui.saved_audio_mix_presets)
    gui.audio_mix_preset_hint_label = QLabel("Optional shortcut for Original/TTS. Track Volumes below remain authoritative; Music is independent.", gui)
    gui.audio_mix_preset_hint_label.setObjectName("helperLabel")
    gui.audio_mix_preset_hint_label.setWordWrap(True)
    audio_mix_inner_layout.addWidget(gui.audio_mix_preset_hint_label)
    audio_mix_layout.addWidget(audio_mix_inner_card)

    audio_tracks_card, audio_tracks_layout = _section_card()
    tracks_title = QLabel("Track Volumes")
    tracks_title.setObjectName("sectionTitle")
    audio_tracks_layout.addWidget(tracks_title)

    a1_row = QHBoxLayout()
    a1_label = QLabel("A1 Original")
    a1_label.setMinimumWidth(100)
    a1_row.addWidget(a1_label)
    gui.audio_a1_volume_slider = QSlider(Qt.Horizontal)
    gui.audio_a1_volume_slider.setMinimum(0)
    gui.audio_a1_volume_slider.setMaximum(200)
    gui.audio_a1_volume_slider.setValue(50)
    gui.audio_a1_volume_slider.setTickInterval(50)
    gui.audio_a1_volume_slider.setTickPosition(QSlider.TicksBelow)
    a1_row.addWidget(gui.audio_a1_volume_slider, 1)
    gui.audio_a1_volume_label = QLabel("50%")
    gui.audio_a1_volume_label.setObjectName("helperLabel")
    gui.audio_a1_volume_label.setMinimumWidth(40)
    gui.audio_a1_volume_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
    a1_row.addWidget(gui.audio_a1_volume_label)
    audio_tracks_layout.addLayout(a1_row)

    a2_row = QHBoxLayout()
    a2_label = QLabel("TS1 Dub")
    a2_label.setMinimumWidth(100)
    a2_row.addWidget(a2_label)
    gui.audio_a2_volume_slider = QSlider(Qt.Horizontal)
    gui.audio_a2_volume_slider.setMinimum(0)
    gui.audio_a2_volume_slider.setMaximum(200)
    gui.audio_a2_volume_slider.setValue(100)
    gui.audio_a2_volume_slider.setTickInterval(50)
    gui.audio_a2_volume_slider.setTickPosition(QSlider.TicksBelow)
    a2_row.addWidget(gui.audio_a2_volume_slider, 1)
    gui.audio_a2_volume_label = QLabel("100%")
    gui.audio_a2_volume_label.setObjectName("helperLabel")
    gui.audio_a2_volume_label.setMinimumWidth(40)
    gui.audio_a2_volume_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
    a2_row.addWidget(gui.audio_a2_volume_label)
    audio_tracks_layout.addLayout(a2_row)

    # Keep the optional Music volume control as one collapsible row.  A2
    # Music is only meaningful after a Music Layer has been added, so the
    # row starts hidden and is shown by the timeline-state synchronizer.
    gui.audio_music_volume_row = QWidget(gui)
    music_row = QHBoxLayout(gui.audio_music_volume_row)
    music_row.setContentsMargins(0, 0, 0, 0)
    music_row.setSpacing(6)
    music_label = QLabel("A2 Music")
    music_label.setMinimumWidth(100)
    music_row.addWidget(music_label)
    gui.audio_music_volume_slider = QSlider(Qt.Horizontal)
    gui.audio_music_volume_slider.setMinimum(0)
    gui.audio_music_volume_slider.setMaximum(200)
    gui.audio_music_volume_slider.setValue(30)
    gui.audio_music_volume_slider.setTickInterval(50)
    gui.audio_music_volume_slider.setTickPosition(QSlider.TicksBelow)
    music_row.addWidget(gui.audio_music_volume_slider, 1)
    gui.audio_music_volume_label = QLabel("30%")
    gui.audio_music_volume_label.setObjectName("helperLabel")
    gui.audio_music_volume_label.setMinimumWidth(40)
    gui.audio_music_volume_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
    music_row.addWidget(gui.audio_music_volume_label)
    gui.audio_music_volume_row.setVisible(False)
    audio_tracks_layout.addWidget(gui.audio_music_volume_row)

    gui.audio_ducking_cb = QCheckBox("Auto-duck background & music during voiceover")
    gui.audio_ducking_cb.setChecked(False)
    gui.audio_ducking_cb.setToolTip(
        "Automatically lower A1 Original and A2 Music while dubbed speech is playing."
    )
    audio_tracks_layout.addWidget(gui.audio_ducking_cb)

    gui.audio_ducking_amount_row = QWidget(gui)
    duck_row = QHBoxLayout(gui.audio_ducking_amount_row)
    duck_row.setContentsMargins(18, 0, 0, 0)
    duck_row.setSpacing(6)
    duck_label = QLabel("Ducking")
    duck_label.setMinimumWidth(82)
    duck_row.addWidget(duck_label)
    gui.audio_ducking_db_slider = QSlider(Qt.Horizontal)
    gui.audio_ducking_db_slider.setMinimum(-24)
    gui.audio_ducking_db_slider.setMaximum(-3)
    gui.audio_ducking_db_slider.setValue(-10)
    gui.audio_ducking_db_slider.setTickInterval(3)
    gui.audio_ducking_db_slider.setTickPosition(QSlider.TicksBelow)
    gui.audio_ducking_db_slider.setEnabled(False)
    duck_row.addWidget(gui.audio_ducking_db_slider, 1)
    gui.audio_ducking_db_label = QLabel("-10 dB")
    gui.audio_ducking_db_label.setObjectName("helperLabel")
    gui.audio_ducking_db_label.setMinimumWidth(46)
    gui.audio_ducking_db_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
    duck_row.addWidget(gui.audio_ducking_db_label)
    audio_tracks_layout.addWidget(gui.audio_ducking_amount_row)

    gui.tts_loudness_balance_cb = QCheckBox(t("Balance TTS clip loudness"))
    gui.tts_loudness_balance_cb.setChecked(True)
    gui.tts_loudness_balance_cb.setToolTip(
        t("Level each dubbed TTS clip to a consistent loudness without boosting silence or clipping.")
    )
    if hasattr(gui, "save_tts_loudness_balance"):
        gui.tts_loudness_balance_cb.toggled.connect(gui.save_tts_loudness_balance)
    audio_tracks_layout.addWidget(gui.tts_loudness_balance_cb)

    audio_mix_layout.addWidget(audio_tracks_card)
    quality_label = QLabel("Export Audio Quality")
    quality_label.setObjectName("sectionTitle")
    audio_tracks_layout.addWidget(quality_label)
    gui.export_audio_quality_combo = QComboBox()
    gui.export_audio_quality_combo.addItem("High (48 kHz, stereo)", "high")
    gui.export_audio_quality_combo.addItem("Standard (48 kHz, stereo)", "standard")
    gui.export_audio_quality_combo.addItem("Economy (16 kHz, mono)", "economy")
    gui.export_audio_quality_combo.setCurrentIndex(gui.export_audio_quality_combo.findData("standard"))
    quality_label.setBuddy(gui.export_audio_quality_combo)
    audio_tracks_layout.addWidget(gui.export_audio_quality_combo)
    audio_tracks_layout.addWidget(gui.make_helper_label("Applies to Export and Fast Preview."))
    gui.export_audio_quality_combo.currentIndexChanged.connect(gui.save_export_audio_quality)

    lufs_label = QLabel(t("Output Loudness (LUFS)"))
    lufs_label.setObjectName("sectionTitle")
    audio_tracks_layout.addWidget(lufs_label)
    gui.export_lufs_combo = QComboBox()
    gui.export_lufs_combo.addItem(t("Off"), "off")
    gui.export_lufs_combo.addItem("-14 LUFS (YouTube)", "-14")
    gui.export_lufs_combo.addItem("-16 LUFS (TikTok / Podcast)", "-16")
    gui.export_lufs_combo.addItem("-18 LUFS (Gentle)", "-18")
    gui.export_lufs_combo.setCurrentIndex(0)
    lufs_label.setBuddy(gui.export_lufs_combo)
    audio_tracks_layout.addWidget(gui.export_lufs_combo)
    audio_tracks_layout.addWidget(gui.make_helper_label(t("Applies FFmpeg loudnorm to the exported MP4 audio track.")))
    if hasattr(gui, "save_export_target_lufs"):
        gui.export_lufs_combo.currentIndexChanged.connect(gui.save_export_target_lufs)
    from ui.utils.audio_mix_settings import restore_mix
    restore_mix(gui)
    from ui.controllers.subtitle_presentation_controller import SubtitlePresentationController
    gui.subtitle_presentation_controller = SubtitlePresentationController(gui, presentation_layout, subtitle_layout)
    from ui.controllers.video_layout_controller import VideoLayoutController
    gui.video_layout_controller = VideoLayoutController(gui, video_layout)
    from ui.controllers.video_sequence_controller import VideoSequenceController
    gui.sequence_controller = VideoSequenceController(gui, sequence_layout)
    from ui.controllers.video_summary_controller import VideoSummaryController
    gui.video_summary_controller = VideoSummaryController(gui, summary_page, summary_layout)
    from ui.controllers.result_review_controller import ResultReviewController
    gui.result_review_controller = ResultReviewController(gui, review_layout)
    if getattr(gui.result_review_controller, "details_button", None) is not None:
        bind_help(gui.result_review_controller.details_button, "result_review.dialog")

    next_step_card = QFrame()
    next_step_card.setObjectName("statusCard")
    next_step_layout = QVBoxLayout(next_step_card)
    next_step_layout.setContentsMargins(12, 12, 12, 12)
    next_step_layout.setSpacing(8)
    next_step_title = QLabel(t("Next-Step Suggestions"))
    next_step_title.setObjectName("sectionTitle")
    next_step_layout.addWidget(next_step_title)
    next_step_layout.addWidget(
        gui.make_helper_label(
            t("Show a compact one-line bar below the header suggesting the next recommended step.")
        )
    )
    gui.next_step_hints_cb = QCheckBox(t("Show next-step suggestion bar"))
    enabled = gui.is_next_step_hints_enabled() if hasattr(gui, "is_next_step_hints_enabled") else True
    gui.next_step_hints_cb.setChecked(bool(enabled))
    if hasattr(gui, "set_next_step_hints_enabled"):
        gui.next_step_hints_cb.toggled.connect(
            lambda checked: gui.set_next_step_hints_enabled(bool(checked))
        )
    next_step_layout.addWidget(gui.next_step_hints_cb)
    help_layout.addWidget(next_step_card)

    shortcuts_card = QFrame()
    shortcuts_card.setObjectName("statusCard")
    shortcuts_card_layout = QVBoxLayout(shortcuts_card)
    shortcuts_card_layout.setContentsMargins(12, 12, 12, 12)
    shortcuts_card_layout.setSpacing(8)
    shortcuts_title = QLabel(t("Quick Actions & Shortcuts"))
    shortcuts_title.setObjectName("sectionTitle")
    shortcuts_card_layout.addWidget(shortcuts_title)
    shortcuts_card_layout.addWidget(
        gui.make_helper_label(
            t("View all keyboard shortcuts for navigating, editing, and managing the timeline.")
        )
    )
    gui.shortcuts_help_btn = QPushButton(t("View Keyboard Shortcuts"))
    try:
        from ui.utils.workflow_icons import make_action_icon
    except ImportError:
        from utils.workflow_icons import make_action_icon
    gui.shortcuts_help_btn.setIcon(make_action_icon("shortcuts"))
    gui.shortcuts_help_btn.setIconSize(QSize(14, 14))
    try:
        from ui.views.shortcuts_dialog import show_shortcuts_dialog
    except ImportError:
        from views.shortcuts_dialog import show_shortcuts_dialog
    gui.shortcuts_help_btn.clicked.connect(lambda _checked=False: show_shortcuts_dialog(gui))
    shortcuts_card_layout.addWidget(gui.shortcuts_help_btn)
    help_layout.addWidget(shortcuts_card)

    dict_card = QFrame()
    dict_card.setObjectName("statusCard")
    dict_card_layout = QVBoxLayout(dict_card)
    dict_card_layout.setContentsMargins(12, 12, 12, 12)
    dict_card_layout.setSpacing(8)
    dict_title = QLabel(t("Normalizer Dictionary"))
    dict_title.setObjectName("sectionTitle")
    dict_card_layout.addWidget(dict_title)
    dict_card_layout.addWidget(
        gui.make_helper_label(
            t("Project pronunciation dictionary applied to all TTS engines (translated subtitles stay unchanged).")
        )
    )
    gui.help_normalizer_dict_btn = QPushButton(t("Open Normalizer Dictionary"))
    gui.help_normalizer_dict_btn.setIcon(make_action_icon("dictionary"))
    gui.help_normalizer_dict_btn.setIconSize(QSize(14, 14))
    if hasattr(gui, "open_normalizer_dict_dialog"):
        gui.help_normalizer_dict_btn.clicked.connect(gui.open_normalizer_dict_dialog)
    dict_card_layout.addWidget(gui.help_normalizer_dict_btn)
    help_layout.addWidget(dict_card)

    doctor_card = QFrame()
    doctor_card.setObjectName("statusCard")
    doctor_card_layout = QVBoxLayout(doctor_card)
    doctor_card_layout.setContentsMargins(12, 12, 12, 12)
    doctor_card_layout.setSpacing(8)
    doctor_title = QLabel(t("System Doctor"))
    doctor_title.setObjectName("sectionTitle")
    doctor_card_layout.addWidget(doctor_title)
    doctor_card_layout.addWidget(
        gui.make_helper_label(
            t("Check FFmpeg, libmpv, GPU/CUDA, OCR, browser extension, disk space, and folder permissions.")
        )
    )
    gui.system_doctor_btn = QPushButton(t("Run System Doctor"))
    gui.system_doctor_btn.setIcon(make_action_icon("doctor"))
    gui.system_doctor_btn.setIconSize(QSize(14, 14))
    try:
        from ui.views.system_doctor_dialog import show_system_doctor_dialog
    except ImportError:
        from views.system_doctor_dialog import show_system_doctor_dialog
    gui.system_doctor_btn.clicked.connect(
        lambda _checked=False: show_system_doctor_dialog(getattr(gui, "workspace_root", "."), gui)
    )
    doctor_card_layout.addWidget(gui.system_doctor_btn)
    help_layout.addWidget(doctor_card)

    cache_card = QFrame()
    cache_card.setObjectName("statusCard")
    cache_card_layout = QVBoxLayout(cache_card)
    cache_card_layout.setContentsMargins(12, 12, 12, 12)
    cache_card_layout.setSpacing(8)
    cache_title = QLabel(t("Cache Cleanup"))
    cache_title.setObjectName("sectionTitle")
    cache_card_layout.addWidget(cache_title)
    cache_card_layout.addWidget(
        gui.make_helper_label(
            t("Clean expired or oversized temporary caches without touching the open project.")
        )
    )
    gui.cache_cleanup_btn = QPushButton(t("Open Cache Cleanup"))
    gui.cache_cleanup_btn.setIcon(make_action_icon("cache"))
    gui.cache_cleanup_btn.setIconSize(QSize(14, 14))
    try:
        from ui.views.cache_cleanup_dialog import show_cache_cleanup_dialog
    except ImportError:
        from views.cache_cleanup_dialog import show_cache_cleanup_dialog

    def _open_cache_cleanup():
        state = getattr(gui, "current_project_state", None)
        active_id = str(getattr(state, "project_id", "") or "")
        show_cache_cleanup_dialog(getattr(gui, "workspace_root", "."), active_project_id=active_id, parent=gui)

    gui.cache_cleanup_btn.clicked.connect(lambda _checked=False: _open_cache_cleanup())
    cache_card_layout.addWidget(gui.cache_cleanup_btn)
    help_layout.addWidget(cache_card)

    for page in pages:
        if page is not summary_page:
            page.layout().addStretch()
        gui.left_panel_stack.addWidget(page)

    if pinned_header_layout is not None:
        pages_shell = QFrame()
        pages_shell.setObjectName("statusCard")
        pages_layout = QVBoxLayout(pages_shell)
        pages_layout.setContentsMargins(12, 12, 12, 12)
        pages_layout.setSpacing(12)
        pages_layout.addWidget(gui.left_panel_stack, 1)
        gui.workflow_pages_shell = pages_shell
        left_layout.addWidget(pages_shell)
        pinned_header_layout.addWidget(workflow_shell)
    else:
        workflow_shell_layout.addWidget(gui.left_panel_stack, 1)
        left_layout.addWidget(workflow_shell)
    gui.workflow_shell = workflow_shell
    gui.workflow_tab_shell = workflow_shell


def build_workflow_group(left_layout):
    return None


_build_start_panel = build_start_group







