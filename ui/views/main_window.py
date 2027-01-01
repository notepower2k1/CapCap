import os

from PySide6.QtCore import QTimer, Qt
from PySide6.QtGui import QColor, QImage, QPixmap
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QMenu, QPushButton, QScrollArea, QSizePolicy, QVBoxLayout, QWidget

from .advanced_tabs import build_advanced_group
from .assistant_dialog import AssistantButton, assistant_text, can_use_assistant
from .preview_panel import build_preview_panel
from .start_panel import build_start_group
from ui.help import bind_help, create_help_button, open_help, start_inspect_mode
from ui.i18n import t

try:
    from ui.widgets.next_step_banner import NextStepBanner
except ImportError:
    from widgets.next_step_banner import NextStepBanner

try:
    from onboarding import OnboardingTourOverlay, build_editor_onboarding_steps
except ImportError:
    from ui.onboarding import OnboardingTourOverlay, build_editor_onboarding_steps


class _TitleBar(QFrame):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._drag_pos = None

    def mousePressEvent(self, event):
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        super().mouseReleaseEvent(event)


def build_main_window_ui(gui):
    central_widget = QWidget()
    central_widget.setObjectName("centralWidget")
    gui.setCentralWidget(central_widget)
    root_layout = QVBoxLayout(central_widget)
    root_layout.setContentsMargins(6, 6, 6, 6)
    root_layout.setSpacing(6)
    gui.root_layout = root_layout

    sidebar_widget = _build_left_panel(gui)
    root_layout.addWidget(_build_header_bar(gui))
    gui.onboarding_tour = OnboardingTourOverlay(gui)

    content_layout = QHBoxLayout()
    content_layout.setSpacing(6)
    gui.content_layout = content_layout
    right_panel = build_preview_panel(gui)

    content_layout.addWidget(sidebar_widget)
    content_layout.addWidget(right_panel, 1)
    gui.right_panel = right_panel
    root_layout.addLayout(content_layout, 1)
    gui.next_step_banner = NextStepBanner(central_widget)
    gui.next_step_banner.dismiss_requested.connect(lambda: gui.set_next_step_hints_enabled(False))
    gui.next_step_banner.hide()

    _connect_ui_signals(gui)
    if hasattr(gui, "left_panel_stack"):
        gui.left_panel_stack.currentChanged.connect(gui.sync_runtime_log_view)
    _initialize_ui_state(gui)
    if hasattr(gui, "_refresh_next_step_banner"):
        gui._refresh_next_step_banner()
    QTimer.singleShot(0, gui, gui.sync_left_panel_container_width)
    QTimer.singleShot(0, gui.sync_runtime_log_view)
    # Configure the static responsive profile before the editor is shown.
    # The first show event only finalizes geometry that Qt cannot know until
    # the window has a real viewport.
    gui.prepare_responsive_layout()
    bind_help(gui, "editor.window")


def _build_header_bar(gui):
    header = _TitleBar()
    header.setObjectName("statusCard")
    header.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
    layout = QHBoxLayout(header)
    layout.setContentsMargins(12, 6, 12, 6)
    layout.setSpacing(8)
    gui.header_bar = header
    gui.header_layout = layout
    from ui.controllers.supporter_controller import application_supporter_controller
    from ui.views.notification_center import NotificationBell
    supporter_controller = application_supporter_controller()
    gui.notification_bell = NotificationBell(supporter_controller, header)
    bind_help(gui.notification_bell, "launcher.notifications")
    gui.assistant_btn = AssistantButton(supporter_controller, gui, header)

    logo_label = QLabel()
    logo_label.setFixedSize(28, 28)
    logo_label.setAlignment(Qt.AlignCenter)
    raw_logo = getattr(gui, "logo_path", "")
    png_logo = os.path.splitext(raw_logo)[0] + ".png" if raw_logo else ""
    effective_logo = png_logo if os.path.exists(png_logo) else raw_logo
    if os.path.exists(effective_logo):
        logo_pixmap = QPixmap(effective_logo)
        if not logo_pixmap.isNull():
            white_logo = _tint_pixmap(logo_pixmap, QColor("#FFFFFF"))
            logo_label.setPixmap(white_logo.scaled(24, 24, Qt.KeepAspectRatio, Qt.SmoothTransformation))
    layout.addWidget(logo_label)
    gui.header_logo_label = logo_label

    brand_label = QLabel("CapCap")
    brand_label.setObjectName("heroTitle")
    brand_label.setStyleSheet("color: #ffffff; font-size: 16px; font-weight: 800;")
    layout.addWidget(brand_label)
    gui.header_brand_label = brand_label

    gui.project_title_label = QLabel("Project: No video selected")
    gui.project_title_label.setObjectName("statusHeadline")
    gui.project_title_label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
    layout.addWidget(gui.project_title_label, 1)
    layout.addWidget(gui.assistant_btn)
    layout.addWidget(gui.notification_bell)

    from ui.widgets.horizontal_scroll_strip import HorizontalScrollStrip

    gui.header_actions_scroll = HorizontalScrollStrip(
        header,
        align_right=True,
        min_viewport_width=140,
        spacing=8,
    )
    actions_layout = gui.header_actions_scroll.content_layout
    gui.run_all_btn.setMinimumHeight(34)
    actions_layout.addWidget(gui.run_all_btn)
    gui.export_btn.setObjectName("secondaryActionBtn")
    gui.export_btn.setMinimumHeight(34)
    actions_layout.addWidget(gui.export_btn)
    gui.preview_5s_btn.setObjectName("secondaryActionBtn")
    gui.preview_5s_btn.setMinimumHeight(34)
    gui.preview_5s_btn.setMinimumWidth(140)
    gui.preview_5s_btn.setToolTip("Render five seconds with current edits, framing, layers, audio, and optional subtitles")
    actions_layout.addWidget(gui.preview_5s_btn)

    gui.toggle_panel_btn = QPushButton("Control")
    gui.toggle_panel_btn.setObjectName("secondaryActionBtn")
    gui.toggle_panel_btn.setMinimumHeight(34)
    gui.toggle_panel_btn.setMinimumWidth(180)
    gui.toggle_panel_btn.setToolTip("Toggle side panel")
    gui.toggle_panel_btn.setText("Controls")
    gui.toggle_panel_btn.clicked.connect(gui.toggle_controls_panel)
    # Hide the toggle button - the workflow panel is always visible.
    gui.toggle_panel_btn.setVisible(False)
    actions_layout.addWidget(gui.toggle_panel_btn)

    gui.more_actions_btn = QPushButton("More")
    gui.more_actions_btn.setObjectName("secondaryActionBtn")
    gui.more_actions_btn.setMinimumHeight(34)
    gui.more_actions_btn.setMinimumWidth(180)
    more_menu = QMenu(gui.more_actions_btn)
    more_menu.setObjectName("headerMoreMenu")

    gui.resource_export_menu = more_menu.addMenu(t("Export Resources"))
    gui.resource_export_menu.setObjectName("headerMoreMenu")
    gui.export_capcut_action = gui.resource_export_menu.addAction(t("Export to CapCut…"))
    def export_capcut():
        from controllers.capcut_export_controller import export_capcut_project
        export_capcut_project(gui)
    gui.export_capcut_action.triggered.connect(export_capcut)
    gui.export_others_action = gui.resource_export_menu.addAction(t("Export Resources…"))
    def export_others():
        from controllers.resource_export_controller import export_other_resources
        export_other_resources(gui)
    gui.export_others_action.triggered.connect(export_others)

    gui.preview_5s_action = None
    more_menu.addSeparator()
    gui.workspace_layout_toggle_action = more_menu.addAction(t("Switch to portrait layout (9:16)"))
    gui.workspace_layout_toggle_action.triggered.connect(gui.toggle_workspace_layout_mode)
    more_menu.addSeparator()
    gui.clean_project_action = more_menu.addAction("Clean")
    gui.clean_project_action.triggered.connect(gui.clean_current_project)
    gui.exit_project_action = more_menu.addAction("Exit")
    gui.exit_project_action.triggered.connect(gui.exit_to_launcher)
    gui.settings_action = more_menu.addAction("Settings")
    gui.settings_action.triggered.connect(gui.open_model_settings_dialog)
    gui.feedback_action = more_menu.addAction("Feedback")
    gui.feedback_action.triggered.connect(gui.open_feedback_dialog)
    more_menu.addSeparator()
    gui.assistant_action = more_menu.addAction(
        assistant_text("Ask CapCap Assistant", "Hỏi trợ lý CapCap")
    )
    gui.assistant_action.triggered.connect(
        lambda _checked=False: gui.assistant_btn.open_panel()
    )
    gui.help_guide_action = more_menu.addAction(t("Help Guide (F1)"))
    gui.help_guide_action.triggered.connect(lambda: open_help(None, context_widget=gui))
    gui.inspect_ui_action = more_menu.addAction(t("Inspect UI (Shift+F1)"))
    gui.inspect_ui_action.triggered.connect(lambda: start_inspect_mode(gui))
    gui.quick_start_guide_action = more_menu.addAction(t("Quick Start Guide"))
    gui.quick_start_guide_action.triggered.connect(lambda _checked=False: gui.start_editor_onboarding())
    gui.more_actions_btn.setMenu(more_menu)

    def _sync_assistant_action(status=None):
        if status is None:
            status = supporter_controller.status
        allowed = can_use_assistant(status)
        # Always available: ineligible users get the Supporter benefit/activation gate.
        gui.assistant_action.setVisible(True)
        gui.assistant_action.setEnabled(True)
        gui.assistant_action.setText(
            assistant_text("Ask CapCap Assistant", "Hỏi trợ lý CapCap")
        )
        if allowed:
            tip = assistant_text(
                "Open the CapCap Assistant chat panel.",
                "Mở khung trò chuyện Trợ lý CapCap.",
            )
        else:
            tip = assistant_text(
                "Open CapCap Assistant (verified, active Supporter key required).",
                "Mở Trợ lý CapCap (cần key Supporter đã xác minh và còn hiệu lực).",
            )
        gui.assistant_action.setToolTip(tip)

    supporter_controller.changed.connect(_sync_assistant_action)
    _sync_assistant_action(supporter_controller.status)
    gui._sync_assistant_action = _sync_assistant_action
    actions_layout.addWidget(gui.more_actions_btn)
    gui.help_btn = create_help_button(header, "editor.window", compact=False)
    gui.help_btn.setFixedSize(34, 34)
    actions_layout.addWidget(gui.help_btn)
    gui.header_actions_scroll.sync_height()
    layout.addWidget(gui.header_actions_scroll, 0)
    bind_help(gui.run_all_btn, "editor.run_all")
    bind_help(gui.export_btn, "editor.export")
    bind_help(gui.preview_5s_btn, "editor.preview_5s")
    bind_help(gui.more_actions_btn, "editor.more_menu")
    gui.titlebar_min_btn = None
    gui.titlebar_close_btn = None
    return header


def _tint_pixmap(pixmap: QPixmap, color: QColor) -> QPixmap:
    image = pixmap.toImage().convertToFormat(QImage.Format_ARGB32)
    tinted = QImage(image.size(), QImage.Format_ARGB32)
    tinted.fill(Qt.transparent)

    for y in range(image.height()):
        for x in range(image.width()):
            pixel = image.pixelColor(x, y)
            alpha = pixel.alpha()
            if alpha <= 0:
                continue
            pixel.setRed(color.red())
            pixel.setGreen(color.green())
            pixel.setBlue(color.blue())
            pixel.setAlpha(alpha)
            tinted.setPixelColor(x, y, pixel)
    return QPixmap.fromImage(tinted)


def _build_left_panel(gui):
    scroll_area = QScrollArea()
    gui.left_panel_scroll_area = scroll_area
    scroll_area.setObjectName("leftPanelArea")
    scroll_area.setWidgetResizable(True)
    scroll_area.setFixedWidth(360)
    scroll_area.setAlignment(Qt.AlignTop | Qt.AlignLeft)
    scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    scroll_area.setFrameShape(QFrame.NoFrame)

    left_panel_container = QWidget()
    left_panel_container.setObjectName("leftPanelContainer")
    gui.left_panel_container = left_panel_container
    left_layout = QVBoxLayout(left_panel_container)
    left_layout.setContentsMargins(6, 0, 6, 0)
    left_layout.setSpacing(8)
    scroll_area.setWidget(left_panel_container)
    scroll_area.installEventFilter(gui)
    scroll_area.viewport().installEventFilter(gui)
    scroll_area.verticalScrollBar().installEventFilter(gui)

    left_column = QWidget()
    left_column.setObjectName("leftPanelColumn")
    left_column.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Expanding)
    left_column_layout = QVBoxLayout(left_column)
    left_column_layout.setContentsMargins(0, 0, 0, 0)
    left_column_layout.setSpacing(0)
    gui.left_panel_column = left_column

    header_widget = QWidget()
    header_widget.setObjectName("leftPanelHeader")
    header_widget.setFixedWidth(360)
    header_layout = QVBoxLayout(header_widget)
    header_layout.setContentsMargins(6, 4, 6, 4)
    header_layout.setSpacing(0)
    gui.left_panel_header_widget = header_widget
    left_column_layout.addWidget(header_widget)
    left_column_layout.addWidget(scroll_area, 1)

    build_start_group(gui, left_layout, pinned_header_layout=header_layout)
    build_advanced_group(gui, left_layout)

    # Wrap the pinned workflow header and scroll_area in an outer container so
    # we can add a toggle tab on the right edge that collapses/expands the sidebar.
    sidebar_wrapper = QWidget()
    sidebar_wrapper.setObjectName("sidebarWrapper")
    sidebar_wrapper.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Expanding)
    wrapper_layout = QHBoxLayout(sidebar_wrapper)
    wrapper_layout.setContentsMargins(0, 0, 0, 0)
    wrapper_layout.setSpacing(0)
    wrapper_layout.addWidget(left_column)

    # Collapse tab: a narrow vertical strip on the right edge of the sidebar
    gui.sidebar_collapse_tab = QPushButton("\u25c0")
    gui.sidebar_collapse_tab.setObjectName("sidebarCollapseTab")
    gui.sidebar_collapse_tab.ensurePolished()
    gui.sidebar_collapse_tab.setFixedWidth(20)
    gui.sidebar_collapse_tab.setCursor(Qt.PointingHandCursor)
    gui.sidebar_collapse_tab.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Expanding)
    gui.sidebar_collapse_tab.setToolTip(t("Hide/show AI panel"))
    gui.sidebar_collapse_tab.setCheckable(True)
    gui.sidebar_collapse_tab.setChecked(True)  # visible by default
    gui.sidebar_collapse_tab.clicked.connect(gui.toggle_sidebar_panel)
    wrapper_layout.addWidget(gui.sidebar_collapse_tab)

    gui.sidebar_wrapper = sidebar_wrapper
    return sidebar_wrapper


def _connect_ui_signals(gui):
    gui.extract_btn.clicked.connect(gui.run_extraction)
    gui.vocal_sep_btn.clicked.connect(gui.run_vocal_separation)
    gui.transcribe_btn.clicked.connect(gui.run_transcription)
    gui.import_original_srt_btn.clicked.connect(gui.import_original_srt)
    gui.translate_btn.clicked.connect(gui.run_translation)
    gui.rewrite_translation_btn.clicked.connect(gui.run_rewrite_translation)
    gui.import_translation_btn.clicked.connect(gui.import_translated_srt)
    if hasattr(gui, "normalizer_dict_btn"):
        gui.normalizer_dict_btn.clicked.connect(gui.open_normalizer_dict_dialog)
    gui.preview_btn.clicked.connect(gui.preview_video)
    if hasattr(gui, "reset_framing_btn"):
        gui.reset_framing_btn.clicked.connect(gui.reset_preview_framing)
    if hasattr(gui, "left_panel_stack"):
        gui.left_panel_stack.currentChanged.connect(gui.on_left_panel_workflow_changed)
    gui.output_mode_combo.currentTextChanged.connect(gui.on_output_mode_changed)
    if hasattr(gui, "output_quality_combo"):
        gui.output_quality_combo.currentIndexChanged.connect(gui.on_output_ratio_changed)
    gui.audio_handling_combo.currentTextChanged.connect(gui.refresh_ui_state)
    if hasattr(gui, "audio_mix_preset_combo"):
        gui.audio_mix_preset_combo.currentIndexChanged.connect(
            gui.on_audio_mix_preset_changed
        )
    if hasattr(gui, "audio_a1_volume_slider"):
        gui.audio_a1_volume_slider.valueChanged.connect(
            gui.on_audio_a1_volume_changed
        )
    if hasattr(gui, "audio_a2_volume_slider"):
        gui.audio_a2_volume_slider.valueChanged.connect(
            gui.on_audio_a2_volume_changed
        )
    if hasattr(gui, "audio_music_volume_slider"):
        gui.audio_music_volume_slider.valueChanged.connect(
            gui.on_audio_music_volume_changed
        )
    if hasattr(gui, "audio_ducking_cb"):
        gui.audio_ducking_cb.toggled.connect(gui.on_audio_ducking_changed)
    if hasattr(gui, "audio_ducking_db_slider"):
        gui.audio_ducking_db_slider.valueChanged.connect(
            gui.on_audio_ducking_changed
        )
    if hasattr(gui, "audio_inspector_gain_spin"):
        gui.audio_inspector_gain_spin.valueChanged.connect(
            gui.on_audio_inspector_gain_changed
        )
    if hasattr(gui, "audio_inspector_speed_spin"):
        gui.audio_inspector_speed_spin.valueChanged.connect(
            gui.on_audio_inspector_speed_changed
        )
    if hasattr(gui, "audio_inspector_fade_in_spin"):
        gui.audio_inspector_fade_in_spin.valueChanged.connect(
            gui.on_audio_inspector_fade_in_changed
        )
    if hasattr(gui, "audio_inspector_fade_out_spin"):
        gui.audio_inspector_fade_out_spin.valueChanged.connect(
            gui.on_audio_inspector_fade_out_changed
        )
    if hasattr(gui, "audio_inspector_mute_btn"):
        gui.audio_inspector_mute_btn.toggled.connect(
            gui.on_audio_inspector_mute_toggled
        )
    if hasattr(gui, "audio_inspector_solo_btn"):
        gui.audio_inspector_solo_btn.toggled.connect(
            gui.on_audio_inspector_solo_toggled
        )
    if hasattr(gui, "audio_inspector_regenerate_voice_btn"):
        gui.audio_inspector_regenerate_voice_btn.clicked.connect(
            gui.on_audio_inspector_regenerate_voice_clicked
        )
    if hasattr(gui, "blur_restore_original_btn"):
        gui.blur_restore_original_btn.clicked.connect(
            lambda _checked=False: gui.apply_blur_follow_subtitles(restore=True)
        )
    if hasattr(gui, "blur_follow_subtitles_btn"):
        gui.blur_follow_subtitles_btn.clicked.connect(
            lambda _checked=False: gui.apply_blur_follow_subtitles()
        )
    if hasattr(gui, "blur_inspector_show_cb"):
        gui.blur_inspector_show_cb.toggled.connect(
            gui.on_blur_inspector_show_toggled
        )
    if hasattr(gui, "preview_speed_combo"):
        gui.preview_speed_combo.currentIndexChanged.connect(gui.on_preview_speed_changed)
    gui.final_output_folder_edit.textChanged.connect(gui.voice_output_folder_edit.setText)
    gui.final_output_folder_edit.textChanged.connect(gui.srt_output_folder_edit.setText)
    gui.video_path_edit.textChanged.connect(gui.refresh_ui_state)
    gui.video_path_edit.textChanged.connect(gui.update_project_header)
    gui.audio_source_edit.textChanged.connect(gui.refresh_ui_state)
    gui.bg_music_edit.textChanged.connect(gui.refresh_ui_state)
    gui.mixed_audio_edit.textChanged.connect(gui.refresh_ui_state)
    gui.use_generated_audio_radio.toggled.connect(gui.on_audio_source_mode_changed)
    if hasattr(gui, "subtitle_single_line_cb"):
        gui.subtitle_single_line_cb.toggled.connect(gui.on_single_line_toggled)
    if hasattr(gui, "subtitle_words_per_segment_spin"):
        gui.subtitle_words_per_segment_spin.valueChanged.connect(lambda _value: gui.on_single_line_toggled(gui.subtitle_single_line_cb.isChecked()))
    gui.use_existing_audio_radio.toggled.connect(gui.on_audio_source_mode_changed)
    gui.blur_area_btn.toggled.connect(gui.toggle_blur_effect_enabled)
    # The visible Blur button creates a timeline-backed B1 layer.  Keeping
    # creation in one path ensures multiple Blur layers receive independent
    # timing, selection, persistence, and preview state.
    gui.blur_add_btn.clicked.connect(lambda: gui.on_add_timeline_layer("blur"))
    gui.ocr_region_btn.clicked.connect(gui.toggle_ocr_overlay_visibility)
    if hasattr(gui, "ocr_translator_btn"):
        gui.ocr_translator_btn.toggled.connect(gui.toggle_ocr_translator)
    if hasattr(gui, "ocr_translator_overlay"):
        gui.ocr_translator_overlay.captureRequested.connect(gui.capture_ocr_translator_region)
        gui.ocr_translator_overlay.rectChanged.connect(gui._on_ocr_translator_rect_changed)
    if hasattr(gui, "video_view") and hasattr(gui.video_view, "framingChanged"):
        gui.video_view.framingChanged.connect(gui.on_preview_framing_changed)
    gui.transcript_text.textChanged.connect(gui.refresh_ui_state)
    gui.transcript_text.textChanged.connect(gui.schedule_live_subtitle_preview_refresh)
    gui.transcript_text.textChanged.connect(gui.sync_segment_editor_from_hidden_text)
    gui.translated_text.textChanged.connect(gui.refresh_ui_state)
    gui.translated_text.textChanged.connect(gui.schedule_live_subtitle_preview_refresh)
    gui.translated_text.textChanged.connect(gui.sync_segment_editor_from_hidden_text)
    if hasattr(gui, "anchor_inspector_cb"):
        gui.anchor_inspector_cb.toggled.connect(gui.on_anchor_inspector_toggled)
    gui.subtitle_font_combo.currentTextChanged.connect(gui.update_subtitle_preview_style)
    gui.subtitle_font_size_spin.valueChanged.connect(gui.update_subtitle_preview_style)
    if hasattr(gui, "subtitle_font_scale_spin"):
        gui.subtitle_font_scale_spin.valueChanged.connect(gui.on_subtitle_font_scale_changed)
        gui.subtitle_font_size_spin.valueChanged.connect(gui.sync_subtitle_font_scale_control)
    gui.subtitle_animation_combo.currentTextChanged.connect(gui.on_subtitle_animation_changed)
    gui.subtitle_bold_cb.toggled.connect(gui.update_subtitle_preview_style)
    if hasattr(gui, "subtitle_speaker_colors_cb"):
        gui.subtitle_speaker_colors_cb.toggled.connect(gui.update_subtitle_preview_style)
    gui.subtitle_preset_tiktok_radio.toggled.connect(gui.on_subtitle_preset_changed)
    gui.subtitle_preset_youtube_radio.toggled.connect(gui.on_subtitle_preset_changed)
    gui.subtitle_preset_minimal_radio.toggled.connect(gui.on_subtitle_preset_changed)
    gui.subtitle_preset_custom_radio.toggled.connect(gui.on_subtitle_preset_changed)
    gui.subtitle_highlight_color_combo.currentTextChanged.connect(gui.update_subtitle_preview_style)
    gui.subtitle_animation_time_spin.valueChanged.connect(gui.update_subtitle_preview_style)
    gui.subtitle_position_mode_combo.currentTextChanged.connect(gui.on_subtitle_position_mode_changed)
    gui.subtitle_align_combo.currentTextChanged.connect(gui.update_subtitle_preview_style)
    gui.subtitle_custom_x_spin.valueChanged.connect(gui.update_subtitle_preview_style)
    gui.subtitle_custom_y_spin.valueChanged.connect(gui.update_subtitle_preview_style)
    gui.subtitle_x_offset_spin.valueChanged.connect(gui.update_subtitle_preview_style)
    gui.subtitle_bottom_offset_spin.valueChanged.connect(gui.update_subtitle_preview_style)
    gui.subtitle_background_cb.toggled.connect(gui.update_subtitle_preview_style)
    if hasattr(gui, "subtitle_outline_cb"):
        gui.subtitle_outline_cb.toggled.connect(gui.update_subtitle_preview_style)
    if hasattr(gui, "subtitle_bg_alpha_spin"):
        gui.subtitle_bg_alpha_spin.valueChanged.connect(gui.update_subtitle_preview_style)
    if hasattr(gui, "subtitle_background_padding_spin"):
        gui.subtitle_background_padding_spin.valueChanged.connect(gui.update_subtitle_preview_style)
    if hasattr(gui, "subtitle_background_radius_spin"):
        gui.subtitle_background_radius_spin.valueChanged.connect(gui.update_subtitle_preview_style)
    if hasattr(gui, "subtitle_background_width_combo"):
        gui.subtitle_background_width_combo.currentIndexChanged.connect(gui.on_subtitle_background_width_changed)
        gui.subtitle_background_shape_combo.currentIndexChanged.connect(gui.update_subtitle_preview_style)

    gui.subtitle_font_combo.currentTextChanged.connect(gui.on_subtitle_style_control_edited)
    gui.subtitle_font_size_spin.valueChanged.connect(gui.on_subtitle_style_control_edited)
    gui.subtitle_animation_combo.currentTextChanged.connect(gui.on_subtitle_style_control_edited)
    gui.subtitle_bold_cb.toggled.connect(gui.on_subtitle_style_control_edited)
    gui.subtitle_highlight_color_combo.currentTextChanged.connect(gui.on_subtitle_style_control_edited)
    gui.subtitle_animation_time_spin.valueChanged.connect(gui.on_subtitle_style_control_edited)
    gui.subtitle_background_cb.toggled.connect(gui.on_subtitle_style_control_edited)
    gui.subtitle_karaoke_timing_combo.currentTextChanged.connect(gui.on_subtitle_style_control_edited)
    if hasattr(gui, "subtitle_outline_cb"):
        gui.subtitle_outline_cb.toggled.connect(gui.on_subtitle_style_control_edited)
    if hasattr(gui, "subtitle_bg_alpha_spin"):
        gui.subtitle_bg_alpha_spin.valueChanged.connect(gui.on_subtitle_style_control_edited)
    if hasattr(gui, "subtitle_background_padding_spin"):
        gui.subtitle_background_padding_spin.valueChanged.connect(gui.on_subtitle_style_control_edited)
    if hasattr(gui, "subtitle_background_radius_spin"):
        gui.subtitle_background_radius_spin.valueChanged.connect(gui.on_subtitle_style_control_edited)
    if hasattr(gui, "subtitle_background_width_combo"):
        gui.subtitle_background_width_combo.currentIndexChanged.connect(gui.on_subtitle_style_control_edited)
        gui.subtitle_background_shape_combo.currentIndexChanged.connect(gui.on_subtitle_style_control_edited)
    if hasattr(gui, "subtitle_single_line_cb"):
        gui.subtitle_single_line_cb.toggled.connect(gui.on_subtitle_style_control_edited)

    # add_layer_btn uses QMenu (connected via actions in preview_panel.py)
    gui.result_review_controller.bind()
    if hasattr(gui, "onboarding_tour"):
        gui.onboarding_tour.step_action_requested.connect(gui._on_editor_onboarding_step_action)
        gui.onboarding_tour.dismissed.connect(gui._on_editor_onboarding_dismissed)
        gui.onboarding_tour.all_steps_completed.connect(gui._on_editor_onboarding_completed)

    gui.on_advanced_toggled(bool(getattr(gui, "toggle_advanced_btn", None) and gui.toggle_advanced_btn.isChecked()))


def _initialize_ui_state(gui):
    QTimer.singleShot(100, gui.video_view.reposition_subtitle)

    gui.current_segments = []
    gui.current_translated_segments = []
    gui._frame_preview_running = False
    gui._pending_auto_frame_preview = False
    gui._show_dialog_on_frame_preview = False
    gui.auto_frame_preview_timer = QTimer(gui)
    gui.auto_frame_preview_timer.setSingleShot(True)
    gui.auto_frame_preview_timer.setInterval(700)
    gui.auto_frame_preview_timer.timeout.connect(gui.trigger_auto_frame_preview)
    gui.seek_frame_preview_timer = QTimer(gui)
    gui.seek_frame_preview_timer.setSingleShot(True)
    gui.seek_frame_preview_timer.setInterval(300)
    gui.seek_frame_preview_timer.timeout.connect(gui.trigger_seek_frame_preview)
    gui.live_subtitle_preview_timer = QTimer(gui)
    gui.live_subtitle_preview_timer.setSingleShot(True)
    gui.live_subtitle_preview_timer.setInterval(250)
    gui.live_subtitle_preview_timer.timeout.connect(gui.refresh_live_subtitle_preview)
    gui.subtitle_ass_debounce_timer = QTimer(gui)
    gui.subtitle_ass_debounce_timer.setSingleShot(True)
    # Font and size controls can emit many intermediate values while being
    # dragged.  Only the settled value needs an exact libass layout pass.
    gui.subtitle_ass_debounce_timer.setInterval(360)
    gui.subtitle_ass_debounce_timer.timeout.connect(gui._start_deferred_subtitle_ass_build)
    gui.video_filter_preview_timer = QTimer(gui)
    gui.video_filter_preview_timer.setSingleShot(True)
    gui.video_filter_preview_timer.setInterval(350)
    gui.video_filter_preview_timer.timeout.connect(gui.run_live_video_filter_preview)
    # Inspector shell starts collapsed (handle only). The shell expands
    # when the user clicks a track layer or toggles the inspector open.
    gui._inspector_collapsed = True
    gui.last_extracted_audio = ""
    gui.last_vocals_path = ""
    gui.last_music_path = ""
    gui.last_original_srt_path = ""
    gui.last_translated_srt_path = ""
    gui.last_voice_vi_path = ""
    gui.last_mixed_vi_path = ""
    gui.last_preview_video_path = ""
    gui.last_styled_preview_path = ""
    gui.last_styled_preview_signature = ""
    gui.last_exported_video_path = ""
    gui.last_exact_preview_5s_path = ""
    gui.last_exact_preview_frame_path = ""
    gui._preview_video_has_burned_subtitles = False
    # Regular preview uses MPV/libass just like Fast Preview and export. The
    # Qt subtitle widget remains as an invisible drag target only.
    gui._use_libass_live_preview = True
    gui._preview_audio_track_mode = "both"
    gui._mute_original = False
    gui._mute_dubbed = False
    gui._preview_audio_track_switching = False
    gui.live_preview_subtitle_path = ""
    gui.live_preview_ass_path = ""
    gui.live_preview_segments = []
    gui.live_preview_editor_name = ""
    gui._live_preview_signature = None
    gui._styled_preview_running = False
    gui._suspend_live_subtitle_sync = False
    gui._syncing_segment_editor = False
    gui._syncing_hidden_editor_text = False
    gui._segment_editor_rows = []
    gui._selected_segment_index = -1
    # Export-only calibration. Keep it at 1.0 for the authored size; raise
    # it when the burned ASS text needs to match a larger Qt preview.
    gui.subtitle_export_font_scale = 1
    gui.use_exact_subtitle_preview = True

    gui.update_subtitle_preview_style()
    gui.refresh_ui_state()
    gui.on_subtitle_preset_changed()
    gui.on_output_mode_changed(gui.output_mode_combo.currentText())
    gui.update_project_header()
    gui.refresh_ui_state()
    # Inspector starts expanded by default
    gui._inspector_collapsed = False
    gui.set_inspector_collapsed(False)
    # Sync shell width to current collapsed state
    if hasattr(gui, "_sync_subtitle_inspector_shell_width"):
        try:
            gui._sync_subtitle_inspector_shell_width(visible=True)
        except Exception:
            pass
    gui.sync_segment_editor_rows()
    gui.set_controls_panel_visible(True)

