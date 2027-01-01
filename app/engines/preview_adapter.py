from preview_processor import (
    apply_timewarp_to_video_clip,
    mux_audio_into_video_clip_for_preview,
    mux_audio_into_video_for_preview,
    render_subtitle_frame_preview,
    trim_video_clip,
)


class PreviewAdapter:
    def mux_audio_for_preview(self, video_path: str, audio_path: str, output_video_path: str, *, target_width=None, target_height=None, output_scale_mode="fit", focus_x=0.5, focus_y=0.5, output_fps=None, video_filter_state=None, video_quality="medium", on_progress=None, audio_quality=None, strip_source_metadata: bool = False, target_lufs: str = "off") -> str:
        return mux_audio_into_video_for_preview(
            video_path,
            audio_path,
            output_video_path,
            target_width=target_width,
            target_height=target_height,
            scale_mode=output_scale_mode,
            focus_x=focus_x,
            focus_y=focus_y,
            output_fps=output_fps,
            video_filter_state=video_filter_state,
            video_quality=video_quality,
            audio_quality=audio_quality,
            on_progress=on_progress,
            strip_source_metadata=strip_source_metadata,
            target_lufs=target_lufs,
        )

    def trim_video_clip(self, video_path: str, output_video_path: str, start_seconds: float, duration_seconds: float) -> str:
        return trim_video_clip(video_path, output_video_path, start_seconds, duration_seconds)

    def apply_timewarp_to_video_clip(
        self,
        input_video_path: str,
        output_video_path: str,
        warps: list[dict],
        media_duration: float,
        fps: float = 30.0,
        include_audio: bool = False,
    ) -> str:
        return apply_timewarp_to_video_clip(
            input_video_path,
            output_video_path,
            warps,
            media_duration,
            fps=fps,
            include_audio=include_audio,
        )

    def mux_audio_into_clip(
        self,
        video_path: str,
        audio_path: str,
        output_video_path: str,
        start_seconds: float,
        duration_seconds: float,
        *,
        target_width=None,
        target_height=None,
        output_scale_mode="fit",
        focus_x=0.5,
        focus_y=0.5,
        video_filter_state=None,
        video_is_pretrimmed: bool = False,
    ) -> str:
        return mux_audio_into_video_clip_for_preview(
            video_path,
            audio_path,
            output_video_path,
            start_seconds,
            duration_seconds,
            target_width=target_width,
            target_height=target_height,
            scale_mode=output_scale_mode,
            focus_x=focus_x,
            focus_y=focus_y,
            video_filter_state=video_filter_state,
            video_is_pretrimmed=video_is_pretrimmed,
        )

    def render_subtitle_frame(
        self,
        video_path: str,
        srt_path: str,
        output_image_path: str,
        timestamp_seconds: float,
        *,
        subtitle_style=None,
    ) -> str:
        subtitle_style = subtitle_style or {}
        return render_subtitle_frame_preview(
            video_path,
            srt_path,
            output_image_path,
            timestamp_seconds,
            alignment=subtitle_style.get("alignment", 2),
            margin_v=subtitle_style.get("margin_v", 30),
            font_name=subtitle_style.get("font_name", "Arial"),
            font_size=subtitle_style.get("font_size", 18),
            font_color=subtitle_style.get("font_color", "&H00FFFFFF"),
            background_box=subtitle_style.get("background_box", False),
            animation_style=subtitle_style.get("animation", "Static"),
            highlight_color=subtitle_style.get("highlight_color", subtitle_style.get("font_color", "&H00FFFFFF")),
            outline_color=subtitle_style.get("outline_color", "&H00000000"),
            outline_width=subtitle_style.get("outline_width", 2.0),
            shadow_color=subtitle_style.get("shadow_color", "&H80000000"),
            shadow_depth=subtitle_style.get("shadow_depth", 1.0),
            background_color=subtitle_style.get("background_color", "&H80000000"),
            background_alpha=subtitle_style.get("background_alpha", 0.5),
            bold=subtitle_style.get("bold", False),
            preset_key=subtitle_style.get("preset_key", ""),
            animation_duration=subtitle_style.get("animation_duration", 0.22),
            manual_highlights=subtitle_style.get("manual_highlights", []),
            word_timings=subtitle_style.get("word_timings", []),
            speaker_colors=subtitle_style.get("speaker_colors", []),
            karaoke_timing_mode=subtitle_style.get("karaoke_timing_mode", "vietnamese"),
            custom_position_enabled=subtitle_style.get("custom_position_enabled", False),
            custom_position_x=subtitle_style.get("custom_position_x", 50),
            custom_position_y=subtitle_style.get("custom_position_y", 86),
            custom_position_bottom_y=subtitle_style.get("custom_position_bottom_y"),
            single_line=subtitle_style.get("single_line", False),
        )

