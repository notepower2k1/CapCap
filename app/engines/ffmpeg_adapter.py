from video_processor import embed_ass_subtitles, embed_subtitles, extract_audio, get_video_dimensions


class FFmpegAdapter:
    def extract_audio(self, video_path: str, audio_output_path: str) -> bool:
        return extract_audio(video_path, audio_output_path)

    def embed_subtitles(self, video_path: str, srt_path: str, output_path: str, *, subtitle_style=None, blur_region=None, blur_regions=None, mask_regions=None, logo_layers=None, text_ass_path="", text_image_layers=None, target_width=None, target_height=None, output_scale_mode="fit", output_fill_focus_x=0.5, output_fill_focus_y=0.5, output_fps=None, video_filter_state=None, audio_gain_db=0.0, fast=False, video_quality="medium", video_time_warps=None, on_progress=None, audio_quality=None, strip_source_metadata: bool = False, audio_input_path: str = "", pip_layers=None, target_lufs: str = "off") -> bool:
        subtitle_style = subtitle_style or {}
        resolved_warps = video_time_warps or subtitle_style.get("video_time_warps")
        resolved_blur = blur_region or blur_regions or subtitle_style.get("blur_region")
        return embed_subtitles(
            video_path,
            srt_path,
            output_path,
            alignment=subtitle_style.get("alignment", 2),
            margin_v=subtitle_style.get("margin_v", 30),
            font_name=subtitle_style.get("font_name", "Arial"),
            font_size=subtitle_style.get("font_size", 18),
            font_scale=subtitle_style.get("font_scale", 1.0),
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
            blur_region=resolved_blur,
            mask_regions=mask_regions,
            logo_layers=logo_layers,
            text_ass_path=text_ass_path,
            text_image_layers=text_image_layers,
            target_width=target_width,
            target_height=target_height,
            output_scale_mode=output_scale_mode,
            output_fill_focus_x=output_fill_focus_x,
            output_fill_focus_y=output_fill_focus_y,
            output_fps=output_fps,
            video_filter_state=video_filter_state,
            audio_gain_db=audio_gain_db,
            audio_quality=audio_quality,
            fast=fast,
            video_quality=video_quality,
            video_time_warps=resolved_warps,
            on_progress=on_progress,
            strip_source_metadata=strip_source_metadata,
            audio_input_path=audio_input_path,
            pip_layers=pip_layers,
            target_lufs=target_lufs,
        )

    def embed_ass_subtitles(self, video_path: str, ass_path: str, output_path: str, *, blur_region=None, mask_regions=None, logo_layers=None, text_ass_path="", text_image_layers=None, target_width=None, target_height=None, output_scale_mode="fit", output_fill_focus_x=0.5, output_fill_focus_y=0.5, output_fps=None, video_filter_state=None, audio_gain_db=0.0, fast=False, video_quality="medium", video_time_warps=None, on_progress=None, audio_quality=None, strip_source_metadata: bool = False, audio_input_path: str = "", pip_layers=None, target_lufs: str = "off") -> bool:
        return embed_ass_subtitles(
            video_path,
            ass_path,
            output_path,
            blur_region=blur_region,
            mask_regions=mask_regions,
            logo_layers=logo_layers,
            text_ass_path=text_ass_path,
            text_image_layers=text_image_layers,
            target_width=target_width,
            target_height=target_height,
            output_scale_mode=output_scale_mode,
            output_fill_focus_x=output_fill_focus_x,
            output_fill_focus_y=output_fill_focus_y,
            output_fps=output_fps,
            video_filter_state=video_filter_state,
            audio_gain_db=audio_gain_db,
            audio_quality=audio_quality,
            fast=fast,
            video_quality=video_quality,
            video_time_warps=video_time_warps,
            on_progress=on_progress,
            strip_source_metadata=strip_source_metadata,
            audio_input_path=audio_input_path,
            pip_layers=pip_layers,
            target_lufs=target_lufs,
        )

    def get_video_dimensions(self, video_path: str):
        return get_video_dimensions(video_path)

    def get_video_duration(self, video_path: str) -> float:
        try:
            import video_processor
            return float(video_processor.get_video_duration(video_path) or 0.0)
        except Exception:
            return 0.0
