import json
import os

try:
    from i18n import current_source_text, set_current_source_text
except ImportError:
    from ui.i18n import current_source_text, set_current_source_text

try:
    from app.asr_options import DEFAULT_ASR_OPTIONS, normalize_asr_options
except ImportError:
    from asr_options import DEFAULT_ASR_OPTIONS, normalize_asr_options


ASR_FILTER_SETTINGS = {
    "dedup_enabled": ("asr_dedup_enabled", "CAPCAP_ASR_DEDUP_ENABLED"),
    "dedup_similarity": ("asr_dedup_similarity", "CAPCAP_ASR_DEDUP_SIMILARITY"),
    "hallucination_filter_enabled": (
        "asr_hallucination_filter_enabled",
        "CAPCAP_WHISPER_HALLUCINATION_FILTER",
    ),
    "hallucination_silence_threshold": (
        "asr_hallucination_silence_threshold",
        "CAPCAP_WHISPER_HALLUCINATION_SILENCE_SECONDS",
    ),
}


def _asr_environment_value(value):
    return ("1" if value else "0") if isinstance(value, bool) else str(float(value))


def get_asr_filter_settings(settings, environ=None):
    """Read and normalize global ASR filter preferences without changing state."""
    environment = os.environ if environ is None else environ
    supplied = {}
    defaults = DEFAULT_ASR_OPTIONS
    for option_name, (settings_key, env_name) in ASR_FILTER_SETTINGS.items():
        raw_value = environment.get(env_name)
        if raw_value is None:
            raw_value = settings.value(settings_key, defaults[option_name])
        try:
            supplied[option_name] = normalize_asr_options({option_name: raw_value})[option_name]
        except (TypeError, ValueError):
            supplied[option_name] = defaults[option_name]
    return normalize_asr_options(supplied)


def persist_asr_filter_settings(settings, options, environ=None):
    """Persist accepted ASR filter settings to QSettings and the process env."""
    environment = os.environ if environ is None else environ
    normalized = normalize_asr_options(options)
    updates = {}
    for option_name, (settings_key, env_name) in ASR_FILTER_SETTINGS.items():
        value = normalized[option_name]
        settings.setValue(settings_key, value)
        serialized = _asr_environment_value(value)
        environment[env_name] = serialized
        updates[env_name] = serialized
    return updates


def restore_asr_filter_settings(settings, environ=None):
    """Restore canonical ASR settings from the environment or QSettings."""
    environment = os.environ if environ is None else environ
    normalized = get_asr_filter_settings(settings, environment)
    for option_name, (settings_key, env_name) in ASR_FILTER_SETTINGS.items():
        value = normalized[option_name]
        settings.setValue(settings_key, value)
        environment[env_name] = _asr_environment_value(value)
    return normalized


def save_user_settings(gui):
    s = gui.settings
    s.setValue("output_mode", current_source_text(gui.output_mode_combo))
    # Canvas & output settings
    if hasattr(gui, "output_quality_combo"):
        s.setValue("output_quality", str(gui.output_quality_combo.currentData() or ""))
    if hasattr(gui, "output_fps_combo"):
        s.setValue("output_fps", str(gui.output_fps_combo.currentData() or ""))
    if hasattr(gui, "output_ratio_combo"):
        s.setValue("output_ratio", str(gui.output_ratio_combo.currentData() or ""))
    if hasattr(gui, "output_scale_mode_combo"):
        s.setValue("output_scale_mode", str(gui.output_scale_mode_combo.currentData() or ""))

    # Audio handling mode
    if hasattr(gui, "audio_handling_combo"):
        s.setValue("audio_handling_mode", str(gui.audio_handling_combo.currentData() or "fast"))

    # Project-dependent output/filter/style values are intentionally
    # not stored in global QSettings. Remove keys written by older builds.
    for key in (
        "video_filter_preset", "video_filter_intensity", "video_filter_overrides", "video_filter_modified",
        "premium_voice_name", "premium_voice_value", "voice_tier",
        "subtitle_font", "subtitle_size", "subtitle_animation", "subtitle_animation_time",
        "subtitle_position_mode", "subtitle_align", "subtitle_custom_x", "subtitle_custom_y",
        "subtitle_x_offset", "subtitle_vertical_offset", "subtitle_color", "subtitle_background_color",
        "subtitle_background", "subtitle_background_width", "subtitle_background_shape", "subtitle_background_radius",
        "subtitle_outline", "subtitle_background_alpha", "subtitle_bold", "subtitle_speaker_colors",
        "subtitle_auto_keyword_highlight", "subtitle_highlight_color", "subtitle_highlight_mode",
    ):
        s.remove(key)

    # Subtitle style controls (serialized to JSON)
    if hasattr(gui, "_current_subtitle_style_controls_state"):
        try:
            style_payload = gui._current_subtitle_style_controls_state()
            if style_payload:
                # Ensure single_line is NOT persisted as True
                style_payload["single_line"] = False
                s.setValue("subtitle_style_controls", json.dumps(style_payload))
                if "preset" in style_payload:
                    s.setValue("subtitle_preset", str(style_payload["preset"]))
        except Exception:
            pass

    # Voice settings
    if hasattr(gui, "voice_engine_combo"):
        s.setValue("voice_engine", str(gui.voice_engine_combo.currentData() or gui.voice_engine_combo.currentText() or ""))
    if hasattr(gui, "free_voice_combo"):
        s.setValue("free_voice_value", str(gui.free_voice_combo.currentData() or ""))
        s.setValue("free_voice_name", str(gui.free_voice_combo.currentText() or ""))
    if hasattr(gui, "voice_gender_combo"):
        s.setValue("voice_gender", str(gui.voice_gender_combo.currentText() or "Female"))
    if hasattr(gui, "voice_speed_spin"):
        s.setValue("voice_speed", str(gui.voice_speed_spin.currentText() or "1.0x (Normal)"))
    if hasattr(gui, "voice_timing_sync_combo"):
        s.setValue("voice_timing_sync_mode", current_source_text(gui.voice_timing_sync_combo))
    if hasattr(gui, "voice_rhythm_extend_cb"):
        s.setValue("voice_rhythm_extend", gui.voice_rhythm_extend_cb.isChecked())

    # Default transcription engine
    current_engine = gui.get_transcription_engine() if hasattr(gui, "get_transcription_engine") else os.getenv("TRANSCRIPTION_ENGINE", "sensevoice")
    s.setValue("default_transcription_engine", current_engine)

    s.setValue("source_lang", current_source_text(gui.lang_whisper_combo))
    s.setValue("whisper_model_name", getattr(gui, "selected_whisper_model_name", "auto"))
    s.setValue("final_output_folder", gui.final_output_folder_edit.text())
    s.setValue("audio_folder", gui.audio_folder_edit.text())
    s.setValue("srt_output_folder", gui.srt_output_folder_edit.text())
    s.setValue("voice_output_folder", gui.voice_output_folder_edit.text())
    # Speaker diarization choices are intentionally session-local and not cached.
    s.remove("speaker_diarization")
    s.remove("speaker_diarization_num_speakers")
    for key in (
        "audio_source", "background_audio", "mixed_audio",
        "use_existing_audio", "keep_audio", "keep_timeline",
    ):
        s.remove(key)
    if hasattr(gui, "anchor_inspector_cb"):
        s.setValue("anchor_inspector", gui.anchor_inspector_cb.isChecked())
    s.setValue("auto_preview_frame", gui.auto_preview_frame_cb.isChecked())
    if hasattr(gui, "ai_dubbing_rewrite_cb"):
        s.setValue("ai_dubbing_rewrite", gui.ai_dubbing_rewrite_cb.isChecked())
    if hasattr(gui, "toggle_advanced_btn"):
        s.setValue("advanced_section_open", gui.toggle_advanced_btn.isChecked())
    s.setValue("translation_provider", os.getenv("OPENAI_PROVIDER") or os.getenv("AI_POLISHER_PROVIDER") or "google")
    s.setValue("analysis_provider", os.getenv("CAPCAP_ANALYSIS_PROVIDER") or "same")
    env_batch = str(os.getenv("CAPCAP_AI_TRANSLATION_MAX_SEGMENTS", "")).strip()
    if env_batch.isdigit() and int(env_batch) > 0:
        s.setValue("translation_batch_size", int(env_batch))
    s.setValue("translation_preset_id", os.getenv("CAPCAP_TRANSLATION_PRESET_ID", "general_default"))
    s.setValue("auto_translation_context", os.getenv("CAPCAP_AUTO_TRANSLATION_CONTEXT", "1"))
    s.setValue("browser_ai_platform", os.getenv("CAPCAP_BROWSER_AI_PLATFORM", "gemini"))
    s.setValue("browser_ai_temp_chat", os.getenv("CAPCAP_BROWSER_AI_TEMP_CHAT", "1"))
    s.setValue("browser_ai_workers", os.getenv("CAPCAP_BROWSER_AI_WORKERS", "1"))
    s.setValue("browser_ai_gemini_account", os.getenv("CAPCAP_BROWSER_AI_GEMINI_ACCOUNT", "0"))
    s.setValue("browser_ai_gemini_model", os.getenv("CAPCAP_BROWSER_AI_GEMINI_MODEL", ""))
    s.setValue("browser_ai_chatgpt_model", os.getenv("CAPCAP_BROWSER_AI_CHATGPT_MODEL", ""))


def load_user_settings(gui):
    s = gui.settings
    # Keep the worker environment in sync before any transcription workers
    # snapshot these options. Explicit .env values take precedence over saved
    # preferences, matching the other startup settings below.
    restore_asr_filter_settings(s)
    # Generation is always Subtitle + Voice; ignore legacy single-output
    # preferences while preserving the hidden compatibility combo.
    set_current_source_text(gui.output_mode_combo, "Vietnamese subtitles + voice")
    if hasattr(gui, "output_quality_combo"):
        saved_q = str(s.value("output_quality", "") or "")
        idx = gui.output_quality_combo.findData(saved_q) if saved_q else 0
        gui.output_quality_combo.setCurrentIndex(max(0, idx))
    if hasattr(gui, "output_fps_combo"):
        saved_fps = str(s.value("output_fps", "") or "")
        idx = gui.output_fps_combo.findData(saved_fps) if saved_fps else 0
        gui.output_fps_combo.setCurrentIndex(max(0, idx))
    if hasattr(gui, "output_ratio_combo"):
        saved_r = str(s.value("output_ratio", "") or "")
        from widgets.output_canvas import ensure_canvas_item
        idx = ensure_canvas_item(gui.output_ratio_combo, saved_r) if saved_r else 0
        gui.output_ratio_combo.setCurrentIndex(max(0, idx))
    if hasattr(gui, "output_scale_mode_combo"):
        saved_s = str(s.value("output_scale_mode", "") or "")
        idx = gui.output_scale_mode_combo.findData(saved_s) if saved_s else 0
        gui.output_scale_mode_combo.setCurrentIndex(max(0, idx))
    if hasattr(gui, "audio_handling_combo"):
        saved_audio_mode = str(s.value("audio_handling_mode", "fast") or "fast")
        idx = gui.audio_handling_combo.findData(saved_audio_mode)
        if idx >= 0:
            gui.audio_handling_combo.setCurrentIndex(idx)
    filter_preset = "original"
    filter_intensity = 75
    filter_overrides = {}
    filter_modified = {}
    if hasattr(gui, "set_video_filter_state"):
        gui.set_video_filter_state(filter_preset, filter_intensity, filter_overrides, filter_modified)
    source_lang = s.value("source_lang", "zh")
    gui.selected_whisper_model_name = str(
        s.value("whisper_model_name", getattr(gui, "selected_whisper_model_name", "auto")) or "auto"
    ).strip().lower()
    source_index = gui.lang_whisper_combo.findData(source_lang)
    if source_index < 0:
        source_index = gui.lang_whisper_combo.findText(source_lang)
    if source_index >= 0:
        gui.lang_whisper_combo.setCurrentIndex(source_index)
    gui.final_output_folder_edit.setText(s.value("final_output_folder", gui.final_output_folder_edit.text()))
    gui.audio_folder_edit.setText(s.value("audio_folder", gui.audio_folder_edit.text()))
    gui.srt_output_folder_edit.setText(s.value("srt_output_folder", gui.srt_output_folder_edit.text()))
    gui.voice_output_folder_edit.setText(s.value("voice_output_folder", gui.voice_output_folder_edit.text()))
    for key in ("audio_source", "background_audio", "mixed_audio"):
        s.remove(key)
    for env_k, s_k, def_v in (
        ("CAPCUT_BACKEND", "capcut_backend", "web"),
        ("CAPCUT_PC_PATH", "capcut_pc_path", ""),
        ("CAPCUT_STT_CHUNK_SECONDS", "capcut_stt_chunk_seconds", "600"),
        ("CAPCUT_STT_WORKERS", "capcut_stt_workers", "5"),
        ("CAPCUT_TTS_BATCH_SIZE", "capcut_tts_batch_size", "30"),
        ("CAPCUT_TTS_WORKERS", "capcut_tts_workers", "30"),
        ("CAPCAP_TRANSLATION_PRESET_ID", "translation_preset_id", "general_default"),
        ("CAPCAP_AI_TRANSLATION_MAX_SEGMENTS", "translation_batch_size", "80"),
        ("CAPCAP_AUTO_TRANSLATION_CONTEXT", "auto_translation_context", "1"),
        ("CAPCAP_BROWSER_AI_PLATFORM", "browser_ai_platform", "gemini"),
        ("CAPCAP_BROWSER_AI_TEMP_CHAT", "browser_ai_temp_chat", "1"),
        ("CAPCAP_BROWSER_AI_WORKERS", "browser_ai_workers", "1"),
        ("CAPCAP_BROWSER_AI_GEMINI_ACCOUNT", "browser_ai_gemini_account", "0"),
        ("CAPCAP_BROWSER_AI_GEMINI_MODEL", "browser_ai_gemini_model", ""),
        ("CAPCAP_BROWSER_AI_CHATGPT_MODEL", "browser_ai_chatgpt_model", ""),
    ):
        v = str(os.getenv(env_k) or s.value(s_k, def_v) or def_v).strip()
        os.environ[env_k] = v
        s.setValue(s_k, v)
    active_provider = (os.getenv("OPENAI_PROVIDER") or os.getenv("AI_POLISHER_PROVIDER") or s.value("translation_provider", "google")).strip().lower()
    if active_provider == "gemini":
        active_provider = "google_ai_studio"
    elif active_provider == "chatgpt":
        active_provider = "openai"
    elif active_provider == "xai":
        active_provider = "grok"
    elif active_provider in ("gemini_web", "chatgpt_web"):
        active_provider = "browser_ai"
    os.environ["OPENAI_PROVIDER"] = active_provider
    os.environ["AI_POLISHER_PROVIDER"] = active_provider
    s.setValue("translation_provider", active_provider)
    raw_analysis_provider = str(
        os.getenv("CAPCAP_ANALYSIS_PROVIDER") or s.value("analysis_provider", "same") or "same"
    ).strip().lower()
    if raw_analysis_provider == "gemini":
        raw_analysis_provider = "google_ai_studio"
    elif raw_analysis_provider == "chatgpt":
        raw_analysis_provider = "openai"
    elif raw_analysis_provider == "xai":
        raw_analysis_provider = "grok"
    elif raw_analysis_provider in ("gemini_web", "chatgpt_web"):
        raw_analysis_provider = "browser_ai"
    if raw_analysis_provider == "same":
        raw_analysis_provider = ""
    os.environ["CAPCAP_ANALYSIS_PROVIDER"] = raw_analysis_provider
    s.setValue("analysis_provider", raw_analysis_provider or "same")
    provider_credentials = []
    for env_prefix in (
        "GOOGLE_AI_STUDIO", "OPENAI", "DEEPSEEK", "GROK",
        "OPENROUTER", "CUSTOM_OPENAI",
    ):
        settings_prefix = env_prefix.lower()
        provider_credentials.extend((
            (f"{env_prefix}_API_KEY", f"{settings_prefix}_api_key"),
            (f"{env_prefix}_MODEL", f"{settings_prefix}_model"),
            (f"{env_prefix}_BASE_URL", f"{settings_prefix}_base_url"),
        ))
    provider_credentials.extend((
        ("OLLAMA_API_KEY", "ollama_api_key"),
        ("OLLAMA_MODEL", "ollama_model"),
        ("OLLAMA_BASE_URL", "ollama_base_url"),
    ))
    for env_key, settings_key in provider_credentials:
        if str(os.getenv(env_key, "") or "").strip():
            continue
        saved_value = str(s.value(settings_key, "") or "").strip()
        if saved_value:
            os.environ[env_key] = saved_value
    try:
        from translation.providers.browser_bridge_provider import ensure_bridge_server_running
        ensure_bridge_server_running()
    except Exception:
        pass

    saved_default_engine = str(s.value("default_transcription_engine", "") or "").strip().lower()
    if saved_default_engine in {"whisper", "sensevoice", "ocr", "capcut"}:
        os.environ["TRANSCRIPTION_ENGINE"] = saved_default_engine

    # Voice selection, audio mode, subtitle style, and filters use the widget
    # defaults for a new session/project; they are not inherited globally.
    if hasattr(gui, "use_premium_voice_radio"):
        gui.use_premium_voice_radio.setChecked(False)
    if hasattr(gui, "use_free_voice_radio"):
        gui.use_free_voice_radio.setChecked(True)

    # Restore Voice settings
    saved_engine = str(s.value("voice_engine", "") or "").strip()
    if saved_engine and hasattr(gui, "voice_engine_combo"):
        idx = gui.voice_engine_combo.findData(saved_engine)
        if idx < 0:
            idx = gui.voice_engine_combo.findText(saved_engine)
        if idx >= 0:
            gui.voice_engine_combo.setCurrentIndex(idx)

    saved_gender = str(s.value("voice_gender", "") or "").strip()
    if saved_gender and hasattr(gui, "voice_gender_combo"):
        idx = gui.voice_gender_combo.findText(saved_gender)
        if idx >= 0:
            gui.voice_gender_combo.setCurrentIndex(idx)

    saved_speed = str(s.value("voice_speed", "") or "").strip()
    if saved_speed and hasattr(gui, "voice_speed_spin"):
        idx = gui.voice_speed_spin.findText(saved_speed)
        if idx >= 0:
            gui.voice_speed_spin.setCurrentIndex(idx)
        else:
            gui.voice_speed_spin.setEditText(saved_speed)

    saved_free_voice = str(s.value("free_voice_value", "") or "").strip()
    if saved_free_voice and hasattr(gui, "free_voice_combo"):
        if hasattr(gui, "set_voice_combo_value"):
            gui.set_voice_combo_value(gui.free_voice_combo, saved_free_voice)
        else:
            idx = gui.free_voice_combo.findData(saved_free_voice)
            if idx >= 0:
                gui.free_voice_combo.setCurrentIndex(idx)

    saved_sync = str(s.value("voice_timing_sync_mode", "") or "").strip()
    if saved_sync and hasattr(gui, "voice_timing_sync_combo"):
        if not set_current_source_text(gui.voice_timing_sync_combo, saved_sync):
            idx = gui.voice_timing_sync_combo.findText(saved_sync)
            if idx >= 0:
                gui.voice_timing_sync_combo.setCurrentIndex(idx)

    if hasattr(gui, "voice_rhythm_extend_cb"):
        gui.voice_rhythm_extend_cb.setChecked(str(s.value("voice_rhythm_extend", False)).lower() == "true")
    gui.keep_timeline_cb.setChecked(True)
    if hasattr(gui, "anchor_inspector_cb"):
        gui.anchor_inspector_cb.setChecked(
            str(s.value("anchor_inspector", gui.anchor_inspector_cb.isChecked())).lower() == "true"
        )
    auto_preview_enabled = str(s.value("auto_preview_frame", "false")).lower() == "true"
    if gui.auto_preview_frame_cb.isHidden():
        auto_preview_enabled = False
        s.setValue("auto_preview_frame", False)
    gui.auto_preview_frame_cb.setChecked(auto_preview_enabled)

    # Subtitle style controls retain their UI defaults for a new session.
    if hasattr(gui, "speaker_diarization_cb"):
        if hasattr(gui, "update_speaker_diarization_availability"):
            gui.update_speaker_diarization_availability()
    if hasattr(gui, "timeline"):
        gui.timeline.set_voice_sync_mode(current_source_text(gui.voice_timing_sync_combo))
    
    if hasattr(gui, "ai_dubbing_rewrite_cb"):
        gui.ai_dubbing_rewrite_cb.setChecked(str(s.value("ai_dubbing_rewrite", "true")).lower() == "true")
    gui.use_generated_audio_radio.setChecked(True)
    gui.use_existing_audio_radio.setChecked(False)
    advanced_open = str(s.value("advanced_section_open", "false")).lower() == "true"
    if hasattr(gui, "toggle_advanced_btn"):
        gui.toggle_advanced_btn.setChecked(advanced_open)
    else:
        gui.on_advanced_toggled(advanced_open)
    gui.on_audio_source_mode_changed()
    raw_style = s.value("subtitle_style_controls", None)
    applied_style = False
    if raw_style:
        try:
            style_dict = json.loads(raw_style) if isinstance(raw_style, str) else raw_style
            if isinstance(style_dict, dict) and style_dict and hasattr(gui, "_apply_subtitle_style_controls_state"):
                # Strictly force single_line to False
                style_dict["single_line"] = False
                preset = str(style_dict.get("preset", "youtube")).lower()
                radio_map = {
                    "tiktok": getattr(gui, "subtitle_preset_tiktok_radio", None),
                    "youtube": getattr(gui, "subtitle_preset_youtube_radio", None),
                    "minimal": getattr(gui, "subtitle_preset_minimal_radio", None),
                    "short": getattr(gui, "subtitle_preset_minimal_radio", None),
                    "custom": getattr(gui, "subtitle_preset_custom_radio", None),
                }
                radio = radio_map.get(preset)
                if radio is not None:
                    radio.setChecked(True)
                gui._apply_subtitle_style_controls_state(style_dict)
                if hasattr(gui, "subtitle_single_line_cb"):
                    gui.subtitle_single_line_cb.setChecked(False)
                gui._subtitle_custom_style_state = dict(style_dict)
                applied_style = True
        except Exception:
            pass
    if not applied_style:
        gui.on_subtitle_preset_changed()
        if hasattr(gui, "_capture_subtitle_custom_style_state"):
            gui._capture_subtitle_custom_style_state()

    if hasattr(gui, "subtitle_single_line_cb"):
        gui.subtitle_single_line_cb.setChecked(False)
    gui.update_subtitle_preview_style()
    gui.on_output_mode_changed(current_source_text(gui.output_mode_combo))

    # Clear stale audio/project cache if no video is selected
    video_path = gui.video_path_edit.text().strip() if hasattr(gui, "video_path_edit") else ""
    if not video_path or not os.path.exists(video_path):
        if hasattr(gui, "audio_source_edit"):
            gui.audio_source_edit.clear()
        if hasattr(gui, "current_project_state"):
            gui.current_project_state = None
        if hasattr(gui, "processed_artifacts"):
            gui.processed_artifacts.clear()

    gui.refresh_ui_state()
