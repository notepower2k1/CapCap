from __future__ import annotations

from services.project_service import ProjectService


class WorkflowRuntime:
    def __init__(self, workspace_root: str):
        self.workspace_root = workspace_root
        self.project_service = ProjectService(workspace_root)
        
        # Import workflows here to avoid circular imports
        from workflows.prepare_workflow import PrepareWorkflow
        from workflows.voice_workflow import VoiceWorkflow
        from workflows.export_workflow import ExportWorkflow
        
        self.prepare_workflow = PrepareWorkflow(workspace_root)
        self.voice_workflow = VoiceWorkflow(workspace_root)
        self.export_workflow = ExportWorkflow(workspace_root)

    def run_prepare(
        self,
        video_path: str,
        *,
        source_language: str = "auto",
        target_language: str = "vi",
        mode: str = "subtitle",
        audio_handling_mode: str = "fast",
        translator_ai: bool = True,
        optimize_subtitles: bool = False,
        translator_style: str = "",
        whisper_model_name: str = "ggml-base.bin",
        transcription_engine: str = "whisper",
        speaker_diarization: bool = False,
        speaker_diarization_num_speakers: int = -1,
        analyze_dialogue_context: bool | None = None,
        reuse_saved_analysis: bool = False,
        skip_translation: bool = False,
        prefetch_voice_name: str = "",
        prefetch_voice_speed: float = 1.0,
        step_callback=None,
        force_transcription: bool = False,
        elevenlabs_model_id: str | None = None,
        asr_options: dict | None = None,
        subtitle_presentation: dict | None = None,
    ) -> str:
        if step_callback: step_callback("prepare")
        prepare_kwargs = dict(
            source_language=source_language,
            target_language=target_language,
            mode=mode,
            audio_handling_mode=audio_handling_mode,
            translator_ai=translator_ai,
            optimize_subtitles=optimize_subtitles,
            translator_style=translator_style,
            whisper_model_name=whisper_model_name,
            transcription_engine=transcription_engine,
            speaker_diarization=speaker_diarization,
            speaker_diarization_num_speakers=speaker_diarization_num_speakers,
            analyze_dialogue_context=analyze_dialogue_context,
            skip_translation=skip_translation,
            prefetch_voice_name=prefetch_voice_name,
            prefetch_voice_speed=prefetch_voice_speed,
            step_callback=step_callback,
            force_transcription=force_transcription,
            asr_options=asr_options,
            **({"subtitle_presentation": subtitle_presentation} if subtitle_presentation is not None else {}),
        )
        if elevenlabs_model_id:
            prepare_kwargs["elevenlabs_model_id"] = elevenlabs_model_id
        if reuse_saved_analysis:
            prepare_kwargs["reuse_saved_analysis"] = True
        return self.prepare_workflow.run(video_path, **prepare_kwargs)

    def run_voice(
        self,
        *,
        segments,
        output_dir: str,
        background_path: str = "",
        audio_handling_mode: str = "fast",
        voice_name: str = "ngochuyen",
        voice_speed: float = 1.0,
        timing_sync_mode: str = "off",
        original_volume: int = 50,
        dub_volume: int = 100,
        project_state_path: str = "",
        project_temp_dir: str = "",
        ai_rewrite_dubbing: bool = False,
        dubbing_style_instruction: str = "",
        source_language: str = "auto",
        on_progress: callable = None,
        elevenlabs_model_id: str | None = None,
        target_language: str | None = None,
    ):
        segments = list(segments or [])
        voice_names = [str(voice_name or "").strip()]
        voice_names.extend(
            str((segment or {}).get("voice_name") or "").strip()
            for segment in segments
            if isinstance(segment, dict)
        )
        try:
            from utils.voice_preview_utils import voice_provider
        except (ImportError, ModuleNotFoundError):
            try:
                from app.utils.voice_preview_utils import voice_provider
            except (ImportError, ModuleNotFoundError):
                voice_provider = lambda name: "elevenlabs" if name.lower().startswith("elevenlabs:") else ""
        uses_elevenlabs = any(
            voice_provider(name) == "elevenlabs"
            for name in dict.fromkeys(name for name in voice_names if name)
        )
        run_kwargs = dict(
            segments=segments,
            output_dir=output_dir,
            background_path=background_path,
            audio_handling_mode=audio_handling_mode,
            voice_name=voice_name,
            voice_speed=voice_speed,
            timing_sync_mode=timing_sync_mode,
            original_volume=original_volume,
            dub_volume=dub_volume,
            project_state_path=project_state_path,
            project_temp_dir=project_temp_dir,
            ai_rewrite_dubbing=ai_rewrite_dubbing,
            dubbing_style_instruction=dubbing_style_instruction,
            source_language=source_language,
            on_progress=on_progress,
        )
        if uses_elevenlabs:
            run_kwargs["elevenlabs_model_id"] = elevenlabs_model_id
            run_kwargs["target_language"] = target_language
        if any(name.startswith("omnivoice:") for name in voice_names):
            run_kwargs["target_language"] = target_language
        return self.voice_workflow.run(**run_kwargs)

    def run_export(
        self,
        *,
        video_path: str,
        output_path: str,
        mode: str,
        srt_path: str = "",
        ass_path: str = "",
        audio_path: str = "",
        subtitle_style=None,
        output_quality: str = "source",
        output_fps: str = "source",
        output_ratio: str = "source",
        output_scale_mode: str = "fit",
        output_fill_focus_x: float = 0.5,
        output_fill_focus_y: float = 0.5,
        video_filter_state=None,
        original_audio_gain_db: float = 0.0,
        project_state_path: str = "",
        project_temp_dir: str = "",
        on_progress: callable = None,
        video_quality: str = "medium",
        audio_quality=None,
        strip_source_metadata: bool | None = None,
    ) -> str:
        return self.export_workflow.run(
            video_path=video_path,
            output_path=output_path,
            mode=mode,
            srt_path=srt_path,
            ass_path=ass_path,
            audio_path=audio_path,
            subtitle_style=subtitle_style,
            output_quality=output_quality,
            output_fps=output_fps,
            output_ratio=output_ratio,
            output_scale_mode=output_scale_mode,
            output_fill_focus_x=output_fill_focus_x,
            output_fill_focus_y=output_fill_focus_y,
            video_filter_state=video_filter_state,
            original_audio_gain_db=original_audio_gain_db,
            project_state_path=project_state_path,
            project_temp_dir=project_temp_dir,
            on_progress=on_progress,
            video_quality=video_quality,
            audio_quality=audio_quality,
            strip_source_metadata=strip_source_metadata,
        )

    def project_state_path(self, state) -> str:
        return self.project_service.project_file(state.project_root)


