import contextlib
import os
import shutil
import sys
import time
from tempfile import TemporaryDirectory

from PySide6.QtCore import QThread, Signal

APP_PATH = os.path.join(os.path.dirname(__file__), "..", "..", "app")
if APP_PATH not in sys.path:
    sys.path.append(APP_PATH)

try:
    from video_processor import cancelable_encoding
except ImportError:
    try:
        from app.video_processor import cancelable_encoding
    except ImportError:
        cancelable_encoding = None

from services import EngineRuntime


def _encoding_scope(worker):
    if cancelable_encoding is None:
        return contextlib.nullcontext()
    return cancelable_encoding(worker.isInterruptionRequested)


def _is_no_subtitles_mode(subtitle_style) -> bool:
    if not isinstance(subtitle_style, dict):
        return False
    presentation = subtitle_style.get("subtitle_presentation")
    return isinstance(presentation, dict) and str(presentation.get("mode") or "").strip().lower() == "none"


class PreviewMuxWorker(QThread):
    finished = Signal(str, str)
    is_preview_worker = True

    def __init__(self, video_path, audio_path, output_path, mode="voice", srt_path="", subtitle_style=None, render_subtitles=True, target_width=None, target_height=None, output_scale_mode="fit", output_fill_focus_x=0.5, output_fill_focus_y=0.5, video_filter_state=None, mask_regions=None, logo_layers=None, temp_dir="", parent=None):
        super().__init__(parent)
        self.video_path = video_path
        self.audio_path = audio_path
        self.output_path = output_path
        self.mode = mode
        self.srt_path = srt_path
        self.subtitle_style = subtitle_style or {}
        self.render_subtitles = bool(render_subtitles)
        self.target_width = target_width
        self.target_height = target_height
        self.output_scale_mode = output_scale_mode
        self.output_fill_focus_x = output_fill_focus_x
        self.output_fill_focus_y = output_fill_focus_y
        self.video_filter_state = video_filter_state or {}
        self.mask_regions = mask_regions or []
        self.logo_layers = logo_layers or []
        self.temp_dir = temp_dir

    def run(self):
        try:
            with _encoding_scope(self):
                self._run_impl()
        except InterruptedError:
            self.finished.emit("", "Preview canceled")

    def _run_impl(self):
        temp_paths = []
        try:
            from video_processor import get_video_duration
            from preview_processor import apply_timewarp_to_video_clip, mux_audio_into_video_for_preview
            from app.services.source_render import prepared_source, video_gaps

            no_subs = _is_no_subtitles_mode(self.subtitle_style)
            want_subtitles = bool(
                self.render_subtitles
                and not no_subs
                and self.mode in ("subtitle", "both")
                and self.srt_path
                and os.path.exists(self.srt_path)
            )
            has_dubbed_audio = bool(self.mode in ("voice", "both") and self.audio_path and os.path.exists(self.audio_path))
            final_render_applies_filters = bool(
                want_subtitles
                or (has_dubbed_audio and (self.mask_regions or self.logo_layers))
            )

            temp_dir = self.temp_dir or os.path.join(os.getcwd(), "temp")
            os.makedirs(temp_dir, exist_ok=True)
            warps = (self.subtitle_style or {}).get("video_time_warps")
            plan = self.subtitle_style.get("source_edits") or {}
            current_video = prepared_source(self.video_path, plan, self.subtitle_style.get("source_edits_cache") or temp_dir,
                                            include_audio=not has_dubbed_audio)
            filters = dict(self.video_filter_state, video_gaps=video_gaps(plan, warps)) if plan else self.video_filter_state

            # When warps exist and we have dubbed/timeline audio (voice/both):
            # Warp the video track FIRST (without audio) so video frames match timeline audio coordinates.
            if warps and has_dubbed_audio:
                temp_warped_path = os.path.normpath(os.path.join(temp_dir, f"preview_warped_{int(time.time())}.mp4"))
                temp_paths.append(temp_warped_path)
                apply_timewarp_to_video_clip(
                    current_video,
                    temp_warped_path,
                    warps,
                    get_video_duration(current_video),
                    include_audio=False,
                )
                current_video = temp_warped_path
                effective_warps_for_subtitles = None
            else:
                effective_warps_for_subtitles = warps

            if has_dubbed_audio:
                temp_mux_path = os.path.normpath(os.path.join(temp_dir, f"preview_mux_{int(time.time())}.mp4"))
                temp_paths.append(temp_mux_path)
                current_video = mux_audio_into_video_for_preview(
                    current_video,
                    self.audio_path,
                    temp_mux_path,
                    target_width=None if final_render_applies_filters else self.target_width,
                    target_height=None if final_render_applies_filters else self.target_height,
                    scale_mode=self.output_scale_mode,
                    focus_x=self.output_fill_focus_x,
                    focus_y=self.output_fill_focus_y,
                    video_filter_state={} if final_render_applies_filters else filters,
                )

            has_visual_edits = bool(
                self.mask_regions
                or self.logo_layers
                or (self.target_width and self.target_height)
                or filters
            )
            if want_subtitles:
                engine = EngineRuntime()
                ok = engine.embed_subtitles(
                    current_video,
                    self.srt_path,
                    self.output_path,
                    subtitle_style=self.subtitle_style,
                    mask_regions=self.mask_regions,
                    logo_layers=self.logo_layers,
                    target_width=self.target_width,
                    target_height=self.target_height,
                    output_scale_mode=self.output_scale_mode,
                    output_fill_focus_x=self.output_fill_focus_x,
                    output_fill_focus_y=self.output_fill_focus_y,
                    video_filter_state=filters,
                    fast=True,
                    video_time_warps=effective_warps_for_subtitles,
                )
                if not ok:
                    raise RuntimeError("Failed to render subtitle preview video.")
                output = self.output_path
            elif effective_warps_for_subtitles or (plan and not has_dubbed_audio) or (has_dubbed_audio and (self.mask_regions or self.logo_layers)) or (not has_dubbed_audio and has_visual_edits):
                from video_processor import embed_ass_subtitles, get_video_dimensions, srt_to_ass
                with TemporaryDirectory(prefix="capcap-preview-nosub-", dir=temp_dir) as no_sub_dir:
                    empty_srt = os.path.join(no_sub_dir, "empty_preview.srt")
                    with open(empty_srt, "w", encoding="utf-8") as f:
                        f.write("")
                    source_w, source_h = get_video_dimensions(current_video)
                    empty_ass = srt_to_ass(empty_srt, self.target_width or source_w, self.target_height or source_h)
                    ok = embed_ass_subtitles(
                        current_video,
                        empty_ass,
                        self.output_path,
                        mask_regions=self.mask_regions,
                        logo_layers=self.logo_layers,
                        target_width=self.target_width,
                        target_height=self.target_height,
                        output_scale_mode=self.output_scale_mode,
                        output_fill_focus_x=self.output_fill_focus_x,
                        output_fill_focus_y=self.output_fill_focus_y,
                        video_filter_state=filters,
                        fast=True,
                        video_time_warps=effective_warps_for_subtitles,
                    )
                if not ok:
                    raise RuntimeError("Failed to render freeze frame preview video.")
                output = self.output_path
            else:
                if current_video != self.output_path:
                    shutil.copyfile(current_video, self.output_path)
                output = self.output_path

            self.finished.emit(output, "")
        except InterruptedError:
            self.finished.emit("", "Preview canceled")
        except Exception as exc:
            self.finished.emit("", str(exc))
        finally:
            for p in temp_paths:
                if p and os.path.exists(p):
                    try:
                        os.remove(p)
                    except OSError:
                        pass


class QuickPreviewWorker(QThread):
    finished = Signal(str, str)
    is_preview_worker = True

    def __init__(self, video_path, output_path, mode, start_seconds, duration_seconds, srt_path="", ass_path="", audio_path="", subtitle_style=None, target_width=None, target_height=None, output_scale_mode="fit", output_fill_focus_x=0.5, output_fill_focus_y=0.5, video_filter_state=None, original_audio_gain_db=0.0, mask_regions=None, blur_regions=None, logo_layers=None, text_ass_path="", text_image_layers=None, temp_dir="", video_time_warps=None, parent=None, *, audio_quality=None, pip_layers=None, audio_mix_job=None):
        super().__init__(parent)
        self.video_path = video_path
        self.output_path = output_path
        self.mode = mode
        self.audio_quality = audio_quality
        self.pip_layers = pip_layers
        self.audio_mix_job = audio_mix_job
        self.start_seconds = start_seconds
        self.duration_seconds = duration_seconds
        self.srt_path = srt_path
        self.ass_path = ass_path
        self.audio_path = audio_path
        self.subtitle_style = subtitle_style or {}
        self.target_width = target_width
        self.target_height = target_height
        self.output_scale_mode = output_scale_mode
        self.output_fill_focus_x = output_fill_focus_x
        self.output_fill_focus_y = output_fill_focus_y
        self.video_filter_state = video_filter_state or {}
        self.original_audio_gain_db = float(original_audio_gain_db or 0.0)
        self.mask_regions = mask_regions or []
        self.blur_regions = blur_regions or []
        self.logo_layers = logo_layers or []
        self.text_ass_path = text_ass_path
        self.text_image_layers = text_image_layers or []
        self.temp_dir = temp_dir
        self.video_time_warps = list(video_time_warps if video_time_warps is not None else (self.subtitle_style or {}).get("video_time_warps") or [])

    def run(self):
        try:
            with _encoding_scope(self):
                self._run_impl()
        except InterruptedError:
            self.finished.emit("", "Preview canceled")

    def _run_impl(self):
        temp_paths = []
        try:
            from preview_processor import apply_timewarp_to_video_clip, mux_audio_into_video_clip_for_preview, trim_video_clip
            from app.services.source_render import prepared_source, slice_source_plan, video_gaps, window_video_filters
            from app.services.time_warp_service import TimeWarpService

            no_subs = _is_no_subtitles_mode(self.subtitle_style)
            temp_dir = self.temp_dir or os.path.join(os.getcwd(), "temp")
            os.makedirs(temp_dir, exist_ok=True)
            if self.text_ass_path and os.path.exists(self.text_ass_path):
                temp_paths.append(self.text_ass_path)
            if not no_subs and self.ass_path and os.path.exists(self.ass_path):
                temp_paths.append(self.ass_path)
            temp_paths.extend(str(item.get("path", "")) for item in self.text_image_layers if item.get("path"))
            stamp = int(time.time())

            raw_warps = list(self.video_time_warps or (self.subtitle_style or {}).get("video_time_warps") or [])
            plan = self.subtitle_style.get("source_edits") or {}
            media_start, media_dur, clip_warps = TimeWarpService.slice_time_warps_for_window(
                raw_warps, self.start_seconds, self.duration_seconds
            )
            cache_dir = self.subtitle_style.get("source_edits_cache") or temp_dir
            use_sliced_plan = False
            if (plan
                    and float(plan.get("duration") or 0.0) > max(30.0, float(media_dur or 0.0) * 3.0)
                    and media_dur > 0.0):
                sliced_plan = slice_source_plan(plan, media_start, media_dur)
                if sliced_plan:
                    video_path = prepared_source(self.video_path, sliced_plan, cache_dir,
                                                 include_audio=self.mode == "subtitle")
                    use_sliced_plan = True
                else:
                    video_path = prepared_source(self.video_path, plan, cache_dir,
                                                 include_audio=self.mode == "subtitle")
            else:
                video_path = prepared_source(self.video_path, plan, cache_dir,
                                             include_audio=self.mode == "subtitle")
            filters = dict(self.video_filter_state, video_gaps=video_gaps(plan, raw_warps)) if plan else self.video_filter_state
            filters = window_video_filters(filters, self.start_seconds, self.duration_seconds)

            base_clip = os.path.join(temp_dir, f"preview_base_{stamp}.mp4")
            temp_paths.append(base_clip)
            trim_start = 0.0 if use_sliced_plan else media_start
            if media_dur <= 0:
                # A window entirely inside a freeze needs only a source
                # frame. At EOF, sample the last frame rather than trim an
                # empty clip beyond the source. The plan still has zero
                # source duration, so this decode handle adds no output time.
                from video_processor import get_video_duration
                source_duration = get_video_duration(video_path)
                if source_duration > 0:
                    media_start = min(media_start, max(0., source_duration - 1. / 30.))
                trim_start = 0.0 if use_sliced_plan else media_start
            trim_video_clip(video_path, base_clip, trim_start, media_dur)

            # Apply timewarps (slow-motion / freeze) to the base clip if any exist
            if clip_warps:
                warped_clip = os.path.join(temp_dir, f"preview_warped_{stamp}.mp4")
                temp_paths.append(warped_clip)
                # If subtitle-only, keep and warp original audio; if voice/both, audio comes from audio_path
                from video_processor import _has_audio_stream
                include_audio = self.mode == "subtitle" and _has_audio_stream(base_clip)
                apply_timewarp_to_video_clip(
                    base_clip,
                    warped_clip,
                    clip_warps,
                    media_dur,
                    include_audio=include_audio,
                )
                current_video = warped_clip
            else:
                current_video = base_clip

            effective_pips = self.pip_layers or (self.subtitle_style or {}).get("pip_layers")
            if effective_pips:
                from app.services.pip_and_transitions import apply_pip_layers
                pip_clip = os.path.join(temp_dir, f"preview_pip_{stamp}.mp4")
                temp_paths.append(pip_clip)
                current_video = apply_pip_layers(
                    current_video,
                    effective_pips,
                    pip_clip,
                    window_start=self.start_seconds,
                    window_duration=self.duration_seconds,
                )

            # If voice or both mode, mux the timeline audio slice into current_video
            if self.mode in ("voice", "both"):
                audio_path_to_mux = ""
                mux_start_seconds = self.start_seconds
                if self.audio_mix_job:
                    try:
                        from ui.controllers.preview_controller import run_export_audio_mix_job
                    except ImportError:
                        from controllers.preview_controller import run_export_audio_mix_job
                    mixed_slice = run_export_audio_mix_job(
                        self.audio_mix_job,
                        is_cancelled=self.isInterruptionRequested,
                    )
                    if mixed_slice:
                        audio_path_to_mux = mixed_slice
                        if self.audio_mix_job.get("window_start_s") is not None:
                            temp_paths.append(mixed_slice)
                            mux_start_seconds = 0.0
                elif self.audio_path and os.path.exists(self.audio_path):
                    audio_path_to_mux = self.audio_path
                if audio_path_to_mux and os.path.exists(audio_path_to_mux):
                    prefix = "preview_mux" if self.audio_quality else "preview_voice"
                    voice_clip = os.path.join(temp_dir, f"{prefix}_{stamp}.mp4")
                    temp_paths.append(voice_clip)
                    mux_audio_into_video_clip_for_preview(
                        current_video,
                        audio_path_to_mux,
                        voice_clip,
                        mux_start_seconds,
                        self.duration_seconds,
                        scale_mode=self.output_scale_mode,
                        focus_x=self.output_fill_focus_x,
                        focus_y=self.output_fill_focus_y,
                        video_is_pretrimmed=True,
                        audio_quality=self.audio_quality,
                    )
                    current_video = voice_clip

            has_audio_edit = bool(
                self.mode == "subtitle"
                and (abs(self.original_audio_gain_db) > 0.001 or self.audio_quality)
            )
            has_overlays = bool(
                self.mask_regions
                or self.blur_regions
                or self.logo_layers
                or self.text_image_layers
                or self.text_ass_path
                or (self.target_width and self.target_height)
                or filters
                or has_audio_edit
            )

            if not no_subs and self.mode in ("subtitle", "both") and self.ass_path and os.path.exists(self.ass_path):
                engine = EngineRuntime()
                ok = engine.embed_ass_subtitles(
                    current_video,
                    self.ass_path,
                    self.output_path,
                    blur_region=self.blur_regions,
                    mask_regions=self.mask_regions,
                    logo_layers=self.logo_layers,
                    text_ass_path=self.text_ass_path,
                    text_image_layers=self.text_image_layers,
                    target_width=self.target_width,
                    target_height=self.target_height,
                    output_scale_mode=self.output_scale_mode,
                    output_fill_focus_x=self.output_fill_focus_x,
                    output_fill_focus_y=self.output_fill_focus_y,
                    video_filter_state=filters,
                    audio_gain_db=self.original_audio_gain_db if self.mode == "subtitle" else 0.0,
                    fast=True,
                    audio_quality=self.audio_quality if self.mode == "subtitle" else None,
                    video_time_warps=None,
                )
                if not ok:
                    raise RuntimeError("Failed to render subtitle preview clip.")
            elif not no_subs and self.mode in ("subtitle", "both") and self.srt_path and os.path.exists(self.srt_path):
                engine = EngineRuntime()
                subtitle_style = dict(self.subtitle_style)
                subtitle_style["blur_region"] = self.blur_regions
                ok = engine.embed_subtitles(
                    current_video,
                    self.srt_path,
                    self.output_path,
                    subtitle_style=subtitle_style,
                    mask_regions=self.mask_regions,
                    logo_layers=self.logo_layers,
                    text_ass_path=self.text_ass_path,
                    text_image_layers=self.text_image_layers,
                    target_width=self.target_width,
                    target_height=self.target_height,
                    output_scale_mode=self.output_scale_mode,
                    output_fill_focus_x=self.output_fill_focus_x,
                    output_fill_focus_y=self.output_fill_focus_y,
                    video_filter_state=filters,
                    audio_gain_db=self.original_audio_gain_db if self.mode == "subtitle" else 0.0,
                    fast=True,
                    audio_quality=self.audio_quality if self.mode == "subtitle" else None,
                    video_time_warps=None,
                )
                if not ok:
                    raise RuntimeError("Failed to render subtitle preview clip.")
            elif has_overlays:
                from video_processor import embed_ass_subtitles, get_video_dimensions, srt_to_ass
                with TemporaryDirectory(prefix="capcap-quick-nosub-", dir=temp_dir) as no_sub_dir:
                    empty_srt = os.path.join(no_sub_dir, "empty_clip.srt")
                    with open(empty_srt, "w", encoding="utf-8") as f:
                        f.write("")
                    source_w, source_h = get_video_dimensions(current_video)
                    empty_ass = srt_to_ass(empty_srt, self.target_width or source_w, self.target_height or source_h)
                    ok = embed_ass_subtitles(
                        current_video,
                        empty_ass,
                        self.output_path,
                        blur_region=self.blur_regions,
                        mask_regions=self.mask_regions,
                        logo_layers=self.logo_layers,
                        text_ass_path=self.text_ass_path,
                        text_image_layers=self.text_image_layers,
                        target_width=self.target_width,
                        target_height=self.target_height,
                        output_scale_mode=self.output_scale_mode,
                        output_fill_focus_x=self.output_fill_focus_x,
                        output_fill_focus_y=self.output_fill_focus_y,
                        video_filter_state=filters,
                        audio_gain_db=self.original_audio_gain_db if self.mode == "subtitle" else 0.0,
                        fast=True,
                        audio_quality=self.audio_quality if self.mode == "subtitle" else None,
                        video_time_warps=None,
                    )
                if not ok:
                    raise RuntimeError("Failed to render preview clip.")
            else:
                shutil.copyfile(current_video, self.output_path)

            self.finished.emit(self.output_path, "")
        except InterruptedError:
            self.finished.emit("", "Preview canceled")
        except Exception as exc:
            self.finished.emit("", str(exc))
        finally:
            for path in temp_paths:
                if os.path.exists(path):
                    try:
                        os.remove(path)
                    except OSError:
                        pass


class ExactFramePreviewWorker(QThread):
    finished = Signal(str, str)
    is_preview_worker = True

    def __init__(self, video_path, output_path, timestamp_seconds, srt_path="", subtitle_style=None, target_width=None, target_height=None, output_scale_mode="fit", output_fill_focus_x=0.5, output_fill_focus_y=0.5, video_filter_state=None, parent=None, *, timeline_seconds=None):
        super().__init__(parent)
        self.video_path = video_path
        self.output_path = output_path
        self.timestamp_seconds = timestamp_seconds
        self.timeline_seconds = timestamp_seconds if timeline_seconds is None else timeline_seconds
        self.srt_path = srt_path
        self.subtitle_style = subtitle_style or {}
        self.target_width = target_width
        self.target_height = target_height
        self.output_scale_mode = output_scale_mode
        self.output_fill_focus_x = output_fill_focus_x
        self.output_fill_focus_y = output_fill_focus_y
        self.video_filter_state = video_filter_state or {}

    def run(self):
        try:
            from preview_processor import render_subtitle_frame_preview
            from app.services.source_render import edited_video, video_gaps, window_video_filters

            plan = self.subtitle_style.get("source_edits") or {}
            video_path = edited_video(self.video_path, plan, self.subtitle_style.get("source_edits_cache") or os.path.dirname(self.output_path) or ".")
            warps = self.subtitle_style.get("video_time_warps") or []
            filters = dict(self.video_filter_state, video_gaps=video_gaps(plan, warps)) if plan else self.video_filter_state
            filters = window_video_filters(filters, self.timeline_seconds, .05)

            output = render_subtitle_frame_preview(
                video_path,
                self.srt_path,
                self.output_path,
                self.timestamp_seconds,
                subtitle_presentation=dict(self.subtitle_style.get("subtitle_presentation") or {},
                    time_warps=self.subtitle_style.get("video_time_warps") or []),
                alignment=self.subtitle_style.get("alignment", 2),
                margin_v=self.subtitle_style.get("margin_v", 30),
                font_name=self.subtitle_style.get("font_name", "Arial"),
                font_size=self.subtitle_style.get("font_size", 18),
                font_color=self.subtitle_style.get("font_color", "&H00FFFFFF"),
                background_box=self.subtitle_style.get("background_box", False),
                animation_style=self.subtitle_style.get("animation", "Static"),
                highlight_color=self.subtitle_style.get("highlight_color", self.subtitle_style.get("font_color", "&H00FFFFFF")),
                outline_color=self.subtitle_style.get("outline_color", "&H00000000"),
                outline_width=self.subtitle_style.get("outline_width", 2.0),
                shadow_color=self.subtitle_style.get("shadow_color", "&H80000000"),
                shadow_depth=self.subtitle_style.get("shadow_depth", 1.0),
                background_color=self.subtitle_style.get("background_color", "&H80000000"),
                background_alpha=self.subtitle_style.get("background_alpha", 0.5),
                bold=self.subtitle_style.get("bold", False),
                preset_key=self.subtitle_style.get("preset_key", ""),
                animation_duration=self.subtitle_style.get("animation_duration", 0.22),
                manual_highlights=self.subtitle_style.get("manual_highlights", []),
                word_timings=self.subtitle_style.get("word_timings", []),
                karaoke_timing_mode=self.subtitle_style.get("karaoke_timing_mode", "vietnamese"),
                custom_position_enabled=self.subtitle_style.get("custom_position_enabled", False),
                custom_position_x=self.subtitle_style.get("custom_position_x", 50),
                custom_position_y=self.subtitle_style.get("custom_position_y", 86),
                target_width=self.target_width,
                target_height=self.target_height,
                scale_mode=self.output_scale_mode,
                focus_x=self.output_fill_focus_x,
                focus_y=self.output_fill_focus_y,
                video_filter_state=filters,
            )
            self.finished.emit(output, "")
        except Exception as exc:
            self.finished.emit("", str(exc))
