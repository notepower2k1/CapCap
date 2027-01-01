import math
import os
import re
import subprocess
import sys
from contextlib import ExitStack
from functools import wraps
from tempfile import TemporaryDirectory
import time

from app.layers.logo_motion import normalize_logo_motion
from services import EngineRuntime, ProjectService


def _classify_export_error(exc) -> str:
    msg = str(exc or "").lower()
    if (
        getattr(exc, "errno", None) == 28
        or isinstance(exc, PermissionError)
        or "no space" in msg
        or "disk full" in msg
    ):
        return "disk"
    if isinstance(exc, subprocess.CalledProcessError) or "ffmpeg" in msg:
        return "ffmpeg"
    if "audio" in msg or "wav" in msg or "loudnorm" in msg:
        return "audio"
    return "other"


def _last_used_encoder() -> str:
    try:
        from h264_encoding import get_last_used_encoder
        return get_last_used_encoder()
    except Exception:
        return ""


def _reset_encoder_tracking() -> None:
    try:
        from h264_encoding import reset_last_used_encoder
        reset_last_used_encoder()
    except Exception:
        pass


def _release_gpu_models_for_export() -> None:
    """Free Whisper and OmniVoice VRAM before FFmpeg NVENC export."""
    try:
        from whisper_processor import unload_whisper_models
        unload_whisper_models()
    except Exception:
        pass
    try:
        from engines.omnivoice_tts import unload_omnivoice
        unload_omnivoice()
    except Exception:
        pass
    try:
        torch_mod = sys.modules.get("torch")
        if torch_mod is not None and torch_mod.cuda.is_available():
            torch_mod.cuda.empty_cache()
    except Exception:
        pass


def _cancelable_export(run):
    """Propagate the worker's cancel flag through nested FFmpeg operations."""
    @wraps(run)
    def wrapped(self, **kwargs):
        is_canceled = kwargs.get("is_canceled")
        if not is_canceled:
            return run(self, **kwargs)
        from video_processor import cancelable_encoding
        with cancelable_encoding(is_canceled):
            return run(self, **kwargs)
    return wrapped


class ExportWorkflow:
    def _emit_progress(self, on_progress, percent: int, message: str):
        if callable(on_progress):
            on_progress(int(percent), str(message or "Exporting video..."))

    def __init__(self, workspace_root: str):
        self.workspace_root = workspace_root
        self.project_service = ProjectService(workspace_root)
        self.engine_runtime = EngineRuntime()

    def _load_state(self, project_state_path: str = ""):
        return self.project_service.load_project(project_state_path) if project_state_path else None

    def _mark_started(self, state):
        if state:
            self.project_service.update_step(state, "export", "running")

    def _mark_failed(self, state):
        if state:
            self.project_service.update_step(state, "export", "failed")

    def _mark_completed(self, state, output_path: str):
        if not state:
            return
        self.project_service.update_artifact(state, "final_video", output_path, save=False)
        self.project_service.update_step(state, "export", "done", save=False)
        self.project_service.save_project(state)

    def _subtitle_options(self, subtitle_style):
        style = dict(subtitle_style or {})
        style.setdefault("alignment", 2)
        style.setdefault("margin_v", 30)
        style.setdefault("font_name", "Arial")
        style.setdefault("font_size", 18)
        style.setdefault("font_color", "&H00FFFFFF")
        style.setdefault("background_box", False)
        style.setdefault("animation", "Static")
        style.setdefault("custom_position_enabled", False)
        style.setdefault("custom_position_x", 50)
        style.setdefault("custom_position_y", 86)
        style.setdefault("highlight_color", style.get("font_color", "&H00FFFFFF"))
        style.setdefault("outline_color", "&H00000000")
        style.setdefault("outline_width", 2.0)
        style.setdefault("shadow_color", "&H80000000")
        style.setdefault("shadow_depth", 1.0)
        style.setdefault("background_color", "&H80000000")
        style.setdefault("background_alpha", 0.5)
        style.setdefault("bold", False)
        style.setdefault("preset_key", "")
        style.setdefault("animation_duration", 0.22)
        style.setdefault("manual_highlights", [])
        style.setdefault("word_timings", [])
        style.setdefault("karaoke_timing_mode", "vietnamese")
        style.setdefault("single_line", False)
        style.setdefault("blur_region", None)
        return style

    def _resolve_target_dimensions(self, video_path: str, output_quality: str, output_ratio: str = "source"):
        from app.output_geometry import resolve_output_dimensions
        return resolve_output_dimensions(*self.engine_runtime.get_video_dimensions(video_path), output_quality, output_ratio)

    def _resolve_target_fps(self, output_fps: str):
        key = str(output_fps or "source").strip().lower()
        if key in ("", "source", "same", "original", "auto"):
            return None
        try:
            fps = int(float(key))
        except Exception:
            return None
        return fps if fps > 0 else None

    def _resolve_target_ratio(self, output_ratio: str):
        from app.output_geometry import canvas_ratio
        return canvas_ratio(output_ratio)

    def _build_temp_mux_path(self, project_temp_dir: str = "") -> str:
        tmp_dir = str(project_temp_dir or "").strip() or os.path.join(self.workspace_root, "temp")
        os.makedirs(tmp_dir, exist_ok=True)
        return os.path.join(tmp_dir, f"final_mux_{int(time.time())}.mp4")

    def _build_temp_warped_path(self, project_temp_dir: str = "") -> str:
        tmp_dir = str(project_temp_dir or "").strip() or os.path.join(self.workspace_root, "temp")
        os.makedirs(tmp_dir, exist_ok=True)
        return os.path.join(tmp_dir, f"final_warped_{int(time.time())}.mp4")

    def _get_video_duration(self, video_path: str) -> float:
        if hasattr(self.engine_runtime, "get_video_duration"):
            try:
                return float(self.engine_runtime.get_video_duration(video_path) or 0.0)
            except Exception:
                pass
        try:
            from video_processor import get_video_duration
            return float(get_video_duration(video_path) or 0.0)
        except Exception:
            return 0.0

    def _safe_duration(self, video_path: str) -> float:
        try:
            raw = self._get_video_duration(video_path)
            if raw is None or isinstance(raw, bool) or not isinstance(raw, (int, float)):
                return 0.0
            value = float(raw)
            if not math.isfinite(value):
                return 0.0
            return max(0.0, value)
        except Exception:
            return 0.0

    def _export_subtitle_video(
        self,
        *,
        video_path: str,
        srt_path: str,
        ass_path: str,
        output_path: str,
        subtitle_style,
        target_width=None,
        target_height=None,
        output_scale_mode="fit",
        output_fill_focus_x=0.5,
        output_fill_focus_y=0.5,
        output_fps=None,
        video_filter_state=None,
        mask_regions=None,
        logo_layers=None,
        blur_regions=None,
        text_ass_path="",
        text_image_layers=None,
        original_audio_gain_db=0.0,
        video_quality="medium",
        on_progress=None,
        audio_quality=None,
        strip_source_metadata: bool = False,
        audio_input_path: str = "",
        pip_layers=None,
        target_lufs: str = "off",
    ):
        from app.audio_output import normalize_target_lufs
        print(f"[Export] _export_subtitle_video: mask_regions={mask_regions}, logo_layers={logo_layers}")
        print(f"[Export] ass_path={ass_path}, exists={os.path.exists(ass_path) if ass_path else False}")
        effective_ass_path = ass_path if ass_path and os.path.exists(ass_path) else text_ass_path
        secondary_text_ass = text_ass_path if effective_ass_path != text_ass_path else ""
        warps = (subtitle_style or {}).get("video_time_warps")
        resolved_blur = blur_regions if blur_regions else (subtitle_style or {}).get("blur_region")
        from app.subtitle_presentation import config as _presentation_config
        presentation_mode = _presentation_config((subtitle_style or {}).get("subtitle_presentation"))["mode"]
        with ExitStack() as stack:
            if not (effective_ass_path and os.path.exists(effective_ass_path)) and presentation_mode == "none":
                from app.subtitle_presentation import presentation_ass
                no_sub_dir = stack.enter_context(TemporaryDirectory(prefix="capcap-no-sub-"))
                canvas_w = int(target_width or 0)
                canvas_h = int(target_height or 0)
                if not canvas_w or not canvas_h:
                    source_w, source_h = self.engine_runtime.get_video_dimensions(video_path)
                    canvas_w = canvas_w or int(source_w or 1920)
                    canvas_h = canvas_h or int(source_h or 1080)
                effective_ass_path = presentation_ass({"mode": "none"}, [], [], {}, canvas_w, canvas_h, no_sub_dir)
            if effective_ass_path and os.path.exists(effective_ass_path):
                embed_kwargs = dict(
                    blur_region=resolved_blur,
                    mask_regions=mask_regions,
                    logo_layers=logo_layers,
                    text_ass_path=secondary_text_ass,
                    text_image_layers=text_image_layers,
                    target_width=target_width,
                    target_height=target_height,
                    output_scale_mode=output_scale_mode,
                    output_fill_focus_x=output_fill_focus_x,
                    output_fill_focus_y=output_fill_focus_y,
                    output_fps=output_fps,
                    video_filter_state=video_filter_state,
                    audio_gain_db=original_audio_gain_db,
                    audio_quality=audio_quality,
                    video_quality=video_quality,
                    video_time_warps=warps,
                    on_progress=on_progress,
                    strip_source_metadata=strip_source_metadata,
                )
                if audio_input_path:
                    embed_kwargs["audio_input_path"] = audio_input_path
                if pip_layers:
                    embed_kwargs["pip_layers"] = pip_layers
                if normalize_target_lufs(target_lufs) != "off":
                    embed_kwargs["target_lufs"] = target_lufs
                ok = self.engine_runtime.embed_ass_subtitles(
                    video_path,
                    effective_ass_path,
                    output_path,
                    **embed_kwargs,
                )
            else:
                embed_kwargs = dict(
                    subtitle_style=self._subtitle_options(subtitle_style),
                    blur_region=resolved_blur,
                    blur_regions=resolved_blur,
                    mask_regions=mask_regions,
                    logo_layers=logo_layers,
                    text_image_layers=text_image_layers,
                    target_width=target_width,
                    target_height=target_height,
                    output_scale_mode=output_scale_mode,
                    output_fill_focus_x=output_fill_focus_x,
                    output_fill_focus_y=output_fill_focus_y,
                    output_fps=output_fps,
                    video_filter_state=video_filter_state,
                    audio_gain_db=original_audio_gain_db,
                    audio_quality=audio_quality,
                    video_quality=video_quality,
                    video_time_warps=warps,
                    on_progress=on_progress,
                    strip_source_metadata=strip_source_metadata,
                )
                if audio_input_path:
                    embed_kwargs["audio_input_path"] = audio_input_path
                if pip_layers:
                    embed_kwargs["pip_layers"] = pip_layers
                if normalize_target_lufs(target_lufs) != "off":
                    embed_kwargs["target_lufs"] = target_lufs
                ok = self.engine_runtime.embed_subtitles(
                    video_path,
                    srt_path,
                    output_path,
                    **embed_kwargs,
                )
        if not ok:
            detail = ""
            try:
                from video_processor import get_last_embed_error
                detail = get_last_embed_error()
            except Exception:
                detail = ""
            base_msg = (
                "Failed to render the output video."
                if presentation_mode == "none"
                else "Failed to burn subtitles into the output video."
            )
            if detail:
                raise RuntimeError(f"{base_msg}\n\nFFmpeg: {detail}")
            raise RuntimeError(base_msg)

    def _extract_overlay_layers(self, state):
        from app.layers.text import TEXT_LAYER_EXPORT_SCALE
        """Extract timed visual layers from project state for export."""
        mask_regions = []
        logo_layers = []
        text_layers = []
        blur_regions = []
        
        if not state:
            print("[Export] No project state available, skipping overlay extraction")
            return mask_regions, logo_layers, text_layers, blur_regions
        
        try:
            # Extract logo layers from timeline
            mask_visible = state.settings.get("preview_track_visibility", {}).get("M1", True)
            saw_mask_track = False
            timeline_data = state.artifacts.get("timeline")
            print(f"[Export] timeline artifact: {timeline_data}")
            if timeline_data:
                import json
                # timeline_data is a file path, not JSON string
                if isinstance(timeline_data, str) and os.path.exists(timeline_data):
                    print(f"[Export] Reading timeline from file: {timeline_data}")
                    try:
                        with open(timeline_data, "r", encoding="utf-8") as f:
                            timeline_data = json.load(f)
                    except (json.JSONDecodeError, IOError) as e:
                        print(f"[Export] Failed to read timeline file: {e}")
                        timeline_data = None
                elif isinstance(timeline_data, str) and timeline_data.strip():
                    # Fallback: try parsing as JSON string (legacy format)
                    try:
                        timeline_data = json.loads(timeline_data)
                    except json.JSONDecodeError:
                        timeline_data = None
            
            if timeline_data and isinstance(timeline_data, dict):
                tracks = timeline_data.get("tracks", [])
                print(f"[Export] Found {len(tracks)} track(s) in timeline")
                for track in tracks:
                    track_type = track.get("type", "")
                    track_name = track.get("name", "")
                    layers = track.get("layers", [])
                    print(f"[Export] Checking track: name='{track_name}' type='{track_type}' has {len(layers)} layer(s)")
                    
                    # Extract mask regions from mask track (type="mask")
                    if track_type == "mask":
                        saw_mask_track = True
                        ordered = bool(timeline_data.get("overlay_order"))
                        for layer in layers:
                            try:
                                source = str(layer.get("source", ""))
                                if (ordered or layer.get("mode") == "image") and not (
                                    track.get("visible", True) and layer.get("visible", True) and mask_visible
                                ):
                                    continue
                                if layer.get("mode") == "image":
                                    if source and not os.path.isabs(source):
                                        source = os.path.join(state.project_root, source)
                                mask_regions.append({
                                    "x": float(layer.get("position_x", 0.3)),
                                    "y": float(layer.get("position_y", 0.4)),
                                    "width": float(layer.get("width", 0.4)),
                                    "height": float(layer.get("height", 0.2)),
                                    "color": str(layer.get("color", "#000000")),
                                    "mode": str(layer.get("mode", "solid")),
                                    "source": source,
                                    "opacity": float(layer.get("opacity", 1.0)),
                                    "pixelate_size": int(layer.get("pixelate_size", 12)),
                                    "blur_strength": int(layer.get("blur_strength", 20)),
                                    "start": max(0.0, float(layer.get("start", 0.0))),
                                    "end": max(0.0, float(layer.get("end", 0.0))),
                                })
                            except (TypeError, ValueError):
                                continue
                        print(f"[Export] Extracted {len(mask_regions)} mask region(s) from mask track")

                    if track_type == "blur":
                        for layer in layers:
                            if not layer.get("visible", True):
                                continue
                            try:
                                blur_regions.append({
                                    "x": float(layer.get("position_x", 0.0)),
                                    "y": float(layer.get("position_y", 0.0)),
                                    "width": float(layer.get("width", 0.0)),
                                    "height": float(layer.get("height", 0.0)),
                                    "blur_strength": float(layer.get("blur_strength", 20.0)),
                                    "blur_opacity": float(layer.get("blur_opacity", 1.0)),
                                    "pixelate": bool(layer.get("pixelate", False)),
                                    "pixelate_size": int(layer.get("pixelate_size", 12)),
                                    "delogo": bool(layer.get("delogo", False)),
                                    "start": max(0.0, float(layer.get("start", 0.0))),
                                    "end": max(0.0, float(layer.get("end", 0.0))),
                                })
                            except (TypeError, ValueError):
                                continue
                    
                    # Extract logo/image layers from image track (type="image")
                    if track_type == "image":
                        for layer in layers:
                            if layer.get("visible", True):
                                source = layer.get("source", "")
                                if not source:
                                    continue
                                transform = layer.get("transform", {})
                                # Transform x,y are in pixels, need to normalize to 0-1
                                # For now, assume they are percentages (0-100) and convert to 0-1
                                x = float(transform.get("x", 10.0)) / 100.0
                                y = float(transform.get("y", 10.0)) / 100.0
                                # Scale is relative, assume 0.2 (20%) as base size
                                scale_x = float(transform.get("scale_x", 1.0))
                                scale_y = float(transform.get("scale_y", 1.0))
                                w = 0.2 * scale_x
                                h = 0.2 * scale_y
                                logo_layers.append({
                                    "source": str(source),
                                    "x": x,
                                    "y": y,
                                    "width": w,
                                    "height": h,
                                    "opacity": float(layer.get("opacity", 1.0)),
                                    "rotation": float(transform.get("rotation", 0.0)),
                                    "start": max(0.0, float(layer.get("start", 0.0))),
                                    "end": max(0.0, float(layer.get("end", 0.0))),
                                    "motion": normalize_logo_motion((layer.get("metadata") or {}).get("motion")),
                                })
                                print(f"[Export] Added logo layer: source={source}, x={x}, y={y}, w={w}, h={h}")
            
                    # Extract ordinary text layers. Their transform x/y is
                    # already normalized (unlike legacy logo percentages).
                    if track_type == "text":
                        for layer in layers:
                            if not layer.get("visible", True):
                                continue
                            text = str(layer.get("text", "") or "").strip()
                            if not text:
                                continue
                            transform = layer.get("transform", {}) or {}
                            try:
                                text_layers.append({
                                    "text": text,
                                    "font_name": str(layer.get("font_name", "Arial") or "Arial"),
                                # Text preview uses the same Qt-to-libass
                                # calibration as subtitles (0.85). Persist
                                # the logical source value in the project,
                                # then apply the calibration only to the ASS
                                # export size so both views match visually.
                                "font_size": max(1, int(round(float(layer.get("font_size", 60) or 60) * TEXT_LAYER_EXPORT_SCALE))),
                                    "font_color": str(layer.get("font_color", "#FFFFFF") or "#FFFFFF"),
                                    "opacity": max(0., min(1., float(layer.get("opacity", 1.0)))),
                                    "background_color": str(layer.get("background_color", "") or ""),
                                    "background_opacity": max(0.0, min(1.0, float(layer.get("background_opacity", 0.5) or 0.0))),
                                    "font_bold": bool(layer.get("font_bold", False)),
                                    "font_italic": bool(layer.get("font_italic", False)),
                                    "font_underline": bool(layer.get("font_underline", False)),
                                    "x": float(transform.get("x", 0.5)),
                                    "y": float(transform.get("y", 0.5)),
                                    "start": max(0.0, float(layer.get("start", 0.0))),
                                    "end": max(0.0, float(layer.get("end", 0.0))),
                                    "motion": normalize_logo_motion((layer.get("metadata") or {}).get("motion")),
                                })
                            except (TypeError, ValueError):
                                continue

            # Fallback: extract mask regions from settings if not found in timeline
            if not mask_regions and not saw_mask_track:
                mask_state = state.settings.get("mask_state", {})
                print(f"[Export] Fallback: checking settings mask_state: {mask_state}")
                if mask_state and mask_state.get("enabled", False):
                    regions = mask_state.get("regions", [])
                    print(f"[Export] Found {len(regions)} mask region(s) in settings")
                    for region in regions:
                        mask_regions.append({
                            "x": float(region.get("x", 0.3)),
                            "y": float(region.get("y", 0.4)),
                            "width": float(region.get("width", 0.4)),
                            "height": float(region.get("height", 0.2)),
                            "mode": str(region.get("mode", "solid")),
                            "color": str(region.get("color", "#000000")),
                            "pixelate_size": int(region.get("pixelate_size", 12)),
                            "blur_strength": int(region.get("blur_strength", 20)),
                        })

            if not blur_regions:
                blur_state = state.settings.get("blur_state", {})
                print(f"[Export] Fallback: checking settings blur_state: {blur_state}")
                if blur_state and blur_state.get("enabled", False):
                    regions = blur_state.get("regions", [])
                    print(f"[Export] Found {len(regions)} blur region(s) in settings")
                    for region in regions:
                        if not isinstance(region, dict):
                            continue
                        blur_regions.append({
                            "x": float(region.get("x", 0.0)),
                            "y": float(region.get("y", 0.0)),
                            "width": float(region.get("width", 0.0)),
                            "height": float(region.get("height", 0.0)),
                            "blur_strength": float(region.get("blur_strength", 20.0)),
                            "blur_opacity": float(region.get("blur_opacity", 1.0)),
                            "pixelate": bool(region.get("pixelate", False)),
                            "pixelate_size": int(region.get("pixelate_size", 12)),
                            "delogo": bool(region.get("delogo", False)),
                            "start": max(0.0, float(region.get("start", 0.0))),
                            "end": max(0.0, float(region.get("end", 0.0))),
                        })
        except Exception as e:
            print(f"Warning: Failed to extract overlay layers: {e}")
            import traceback
            traceback.print_exc()
        
        print(f"[Export] Final overlay extraction: {len(mask_regions)} mask(s), {len(logo_layers)} logo(s), {len(text_layers)} text layer(s), {len(blur_regions)} blur(s)")
        return mask_regions, logo_layers, text_layers, blur_regions

    @staticmethod
    def _ass_timestamp(seconds: float) -> str:
        total = max(0, int(round(float(seconds) * 100)))
        hours, total = divmod(total, 360000)
        minutes, total = divmod(total, 6000)
        whole, centis = divmod(total, 100)
        return f"{hours}:{minutes:02d}:{whole:02d}.{centis:02d}"

    @staticmethod
    def _ass_color(value: str) -> str:
        value = str(value or "#FFFFFF").strip().lstrip("#")
        if not re.fullmatch(r"[0-9a-fA-F]{6}", value):
            value = "FFFFFF"
        return f"&H00{value[4:6]}{value[2:4]}{value[0:2]}"

    @classmethod
    def _ass_color_with_opacity(cls, value: str, opacity: float) -> str:
        """Return an ASS BGR color with opacity converted to ASS alpha."""
        base = cls._ass_color(value)
        alpha = max(0, min(255, int(round((1.0 - max(0.0, min(1.0, float(opacity)))) * 255))))
        return f"&H{alpha:02X}{base[4:]}"

    def _build_text_layer_ass(self, ass_path: str, text_layers, temp_dir: str = "", width=None, height=None) -> str:
        """Append editor TextLayer events to a disposable ASS file for export."""
        from app.layers.text import TEXT_LAYER_PADDING_X
        if not text_layers:
            return ass_path
        try:
            if ass_path and os.path.exists(ass_path):
                with open(ass_path, "r", encoding="utf-8-sig") as handle:
                    source = handle.read()
                width = int(re.search(r"(?mi)^PlayResX:\s*(\d+)", source).group(1))
                height = int(re.search(r"(?mi)^PlayResY:\s*(\d+)", source).group(1))
            else:
                width, height = max(1, int(width or 1920)), max(1, int(height or 1080))
                source = (
                    f"[Script Info]\nPlayResX: {width}\nPlayResY: {height}\n\n[V4+ Styles]\n"
                    "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n"
                    "\n[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
                )
        except Exception as exc:
            print(f"[Export] Could not build TextLayer ASS overlay: {exc}")
            return ass_path
        styles, events = [], []
        for index, layer in enumerate(text_layers):
            style_name = f"CapCapText{index}"
            styles.append(
                f"Style: {style_name},{layer['font_name']},{layer['font_size']},{self._ass_color(layer['font_color'])},"
                # Keep this field order exactly aligned with the ASS
                # Format line (including StrikeOut). A shifted style record
                # can make libass reject the whole subtitle style section.
                f"&H000000FF,{self._ass_color_with_opacity(layer['background_color'], layer.get('background_opacity', 0.5)) if layer.get('background_color') else '&H00000000'},{self._ass_color_with_opacity(layer['background_color'], layer.get('background_opacity', 0.5)) if layer.get('background_color') else '&H00000000'},{ -1 if layer['font_bold'] else 0},0,0,0,100,100,0,0,{3 if layer.get('background_color') else 1},{TEXT_LAYER_PADDING_X if layer.get('background_color') else 0},0,5,0,0,0,0"
            )
            text = str(layer["text"]).replace("\\", "\\\\").replace("{", "\\{").replace("}", "\\}").replace("\r\n", "\n").replace("\n", "\\N")
            start, end = float(layer["start"]), float(layer["end"])
            if end <= start:
                end = start + 0.01
            x = int(round(float(layer["x"]) * width))
            y = int(round(float(layer["y"]) * height))
            events.append(f"Dialogue: 10,{self._ass_timestamp(start)},{self._ass_timestamp(end)},{style_name},,0,0,0,,{{\\an5\\pos({x},{y})}}{text}")
        output_dir = str(temp_dir or os.path.dirname(ass_path) or os.path.join(self.workspace_root, "temp"))
        os.makedirs(output_dir, exist_ok=True)
        output_path = os.path.join(output_dir, f"text_layers_{int(time.time() * 1000)}.ass")
        source = source.replace("[Events]", "\n".join(styles) + "\n[Events]", 1)
        with open(output_path, "w", encoding="utf-8") as handle:
            handle.write(source.rstrip() + "\n" + "\n".join(events) + "\n")
        print(f"[Export] Added {len(text_layers)} TextLayer event(s) to {output_path}")
        return output_path

    def _build_text_layer_images(self, text_layers, temp_dir: str, width: int, height: int) -> list[dict]:
        """Render static Text layers with the editor's Qt renderer for FFmpeg."""
        if not text_layers:
            return []
        from app.layers.text_renderer import render_text_layer

        base_temp_dir = str(temp_dir or "").strip() or os.path.join(self.workspace_root, "temp")
        output_dir = os.path.join(base_temp_dir, "text_layer_images")
        os.makedirs(output_dir, exist_ok=True)
        result = []
        for index, layer in enumerate(text_layers):
            try:
                rendered = render_text_layer(layer, int(width), int(height))
                path = os.path.join(output_dir, f"text_layer_{index}_{int(time.time() * 1000)}.png")
                if not rendered.image.save(path, "PNG"):
                    raise RuntimeError("QImage could not save PNG")
                result.append({
                    "path": path,
                    "x": int(round(rendered.rect.left())),
                    "y": int(round(rendered.rect.top())),
                    "width": max(1, int(round(rendered.rect.width()))),
                    "height": max(1, int(round(rendered.rect.height()))),
                    "canvas_w": int(width),
                    "canvas_h": int(height),
                    "start": float(layer.get("start", 0.0) or 0.0),
                    "end": float(layer.get("end", 0.0) or 0.0),
                    "motion": normalize_logo_motion(layer.get("motion")),
                })
                print(
                    f"[Export Geometry] TextLayer {index}: center="
                    f"({float(layer.get('x', 0.5)):.4f},{float(layer.get('y', 0.5)):.4f}) "
                    f"canvas={int(width)}x{int(height)}"
                )
            except Exception as exc:
                print(f"[Export] Could not render TextLayer {index} as PNG: {exc}")
        print(f"[Export] Rendered {len(result)} TextLayer image overlay(s).")
        return result

    def _ensure_subtitle_ass(self, ass_path: str, srt_path: str, subtitle_style, video_path: str, target_width=None, target_height=None) -> str:
        """Build ASS from the active SRT and current style controls.

        A project may already contain an ASS file from an earlier preview or
        export.  Reusing that file would silently ignore changes made in the
        subtitle style UI (notably background box, color, and opacity).
        """
        from app.subtitle_presentation import config, presentation_ass, map_to_timeline, read_srt
        presentation = config((subtitle_style or {}).get("subtitle_presentation"))
        if presentation["mode"] == "none":
            return ""
        if presentation["mode"] != "single":
            primary = read_srt(srt_path) if presentation["mode"] != "none" and srt_path and os.path.isfile(srt_path) else []
            secondary = presentation.get("secondary_segments", [])
            secondary = map_to_timeline(secondary, (subtitle_style or {}).get("video_time_warps") or [])
            width, height = self.engine_runtime.get_video_dimensions(video_path)
            directory = os.path.join(os.path.dirname(srt_path or ass_path or video_path), "presentation_export")
            return presentation_ass(presentation, primary, secondary, subtitle_style or {}, target_width or width, target_height or height, directory)
        # The editor's live preview ASS is generated from the current segment
        # list and style immediately before export. Reusing it makes the
        # libass event geometry byte-for-byte identical in MPV and FFmpeg.
        # Other ASS paths are still rebuilt from SRT so stale legacy exports
        # cannot silently ignore style changes.
        if ass_path and os.path.exists(ass_path) and os.path.basename(ass_path).lower().startswith("live_preview_"):
            print(f"[Export] Reusing live preview ASS for WYSIWYG: {ass_path}")
            return ass_path
        if not srt_path or not os.path.exists(srt_path):
            return ass_path if ass_path and os.path.exists(ass_path) else ""
        from video_processor import srt_to_ass
        style = self._subtitle_options(subtitle_style)
        source_w, source_h = self.engine_runtime.get_video_dimensions(video_path)
        width = int(target_width or source_w or 1920)
        height = int(target_height or source_h or 1080)
        generated = srt_to_ass(
            srt_path, width, height,
            alignment=int(style["alignment"]), margin_v=int(style["margin_v"]),
            font_name=str(style["font_name"]), font_size=int(style["font_size"]),
            font_color=str(style["font_color"]), background_box=bool(style["background_box"]),
            animation_style=str(style["animation"]), highlight_color=str(style["highlight_color"]),
            outline_color=str(style["outline_color"]), outline_width=float(style["outline_width"]),
            shadow_color=str(style["shadow_color"]), shadow_depth=float(style["shadow_depth"]),
            background_color=str(style["background_color"]), background_alpha=float(style["background_alpha"]),
            background_width=str(style.get("background_width", "fit_text")), background_shape=str(style.get("background_shape", "rectangle")),
            background_padding=float(style.get("background_padding", 6)),
            background_radius=float(style.get("background_radius", 0)),
            bold=bool(style["bold"]), preset_key=str(style["preset_key"]),
            animation_duration=float(style["animation_duration"]), manual_highlights=style["manual_highlights"],
            word_timings=style["word_timings"], karaoke_timing_mode=str(style["karaoke_timing_mode"]),
            speaker_colors=style.get("speaker_colors", []),
            custom_position_enabled=bool(style["custom_position_enabled"]),
            custom_position_x=float(style["custom_position_x"]), custom_position_y=float(style["custom_position_y"]),
            custom_position_bottom_y=style.get("custom_position_bottom_y"),
            single_line=bool(style["single_line"]), log_generation=True,
            font_scale=float(style.get("font_scale", 1.0)),
        )
        print(f"[Export] Generated missing subtitle ASS: {generated}")
        return generated

    @_cancelable_export
    def run(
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
        on_progress=None,
        video_quality: str = "medium",
        audio_quality=None,
        strip_source_metadata: bool | None = None,
        preview_only: bool = False,
        is_canceled=None,
        trailer_dub_path: str = "",
    ) -> str:
        export_started = time.perf_counter()
        _reset_encoder_tracking()
        if is_canceled and is_canceled():
            raise InterruptedError("Export canceled")
        source_duration_sec = 0.0
        try:
            source_duration_sec = self._safe_duration(video_path)
        except Exception:
            source_duration_sec = 0.0
        subtitle_style = subtitle_style or {}
        from app.subtitle_presentation import KEY, config
        state = self._load_state(project_state_path)
        requested = subtitle_style.get(KEY)
        saved = state.settings.get(KEY) if state else None
        explicit_none = isinstance(requested, dict) and str(requested.get("mode") or "").strip().lower() == "none"
        presentation = config(requested if explicit_none else (saved or requested))
        if not explicit_none and requested and saved and all(requested.get(key) == saved.get(key) for key in ("mode", "source", "language")):
            # Queue exports capture styles before Prepare creates the secondary
            # translation. Use the completed project data with those styles.
            presentation["styles"] = requested.get("styles", presentation["styles"])
            if requested.get("secondary_render_style"):
                presentation["secondary_render_style"] = requested["secondary_render_style"]
        is_edit_only = presentation["mode"] == "none"
        if presentation["mode"] != "single":
            subtitle_style = dict(subtitle_style, **{KEY: presentation})
            if state and not is_edit_only:
                presentation["original_srt"] = state.artifacts.get("subtitle_original_srt", "")
                if presentation["original_srt"] and not os.path.isabs(presentation["original_srt"]):
                    presentation["original_srt"] = os.path.join(state.project_root, presentation["original_srt"])
                if presentation["mode"] == "bilingual":
                    from app.subtitle_presentation import build_secondary, read_srt
                    needs_original = not presentation["secondary_segments"]
                    original = read_srt(presentation["original_srt"]) if needs_original and presentation["original_srt"] else []
                    presentation = build_secondary(presentation, original)
                    subtitle_style[KEY] = presentation
        target_w, target_h = self._resolve_target_dimensions(video_path, output_quality, output_ratio)
        target_fps = self._resolve_target_fps(output_fps)
        # Export subtitles on the final canvas so they can occupy the layout
        # background as well as the video slot.
        source_w, source_h = self.engine_runtime.get_video_dimensions(video_path)
        from app.video_transform import transform_output_size
        tx_w, tx_h = transform_output_size(
            (video_filter_state or {}).get("transform") if isinstance(video_filter_state, dict) else None,
            source_w, source_h,
        )
        ass_style = dict(subtitle_style)
        from app.subtitle_presentation import subtitle_to_canvas, secondary_style, style_from_controls
        canvas_size = (target_w or tx_w, target_h or tx_h)
        if presentation["mode"] == "bilingual":
            secondary = presentation.get("secondary_render_style") or style_from_controls(presentation["styles"].get("secondary", {}), secondary_style(subtitle_style))
            presentation["secondary_render_style"] = subtitle_to_canvas(secondary, (tx_w, tx_h), canvas_size,
                output_scale_mode, (output_fill_focus_x, output_fill_focus_y))
        ass_style = subtitle_to_canvas(ass_style, (tx_w, tx_h), canvas_size,
            output_scale_mode, (output_fill_focus_x, output_fill_focus_y))
        supplied_ass = ass_path
        ass_path = self._ensure_subtitle_ass(
            "", srt_path, ass_style, video_path, *canvas_size
        )

        state = self._load_state(project_state_path)
        effective_strip_metadata = (
            bool(state.settings.get("strip_source_metadata", False))
            if (strip_source_metadata is None and state)
            else bool(strip_source_metadata)
        )
        print(f"[Export] strip_source_metadata={effective_strip_metadata}")
        if not preview_only:
            previous_step = getattr(state, "steps", {}).get("export")
            self._mark_started(state)
        self._emit_progress(on_progress, 5, "Preparing final export...")
        if not preview_only:
            _release_gpu_models_for_export()
        
        print(f"[Export] Project state loaded: {state is not None}")
        if state:
            print(f"[Export] Project root: {state.project_root}")
            print(f"[Export] Artifacts: {list(state.artifacts.keys())}")
        
        # Text is rendered by Qt into cropped transparent PNGs, matching the
        # editor's QPainter/QFontMetrics geometry instead of libass metrics.
        mask_regions, logo_layers, text_layers, blur_regions = self._extract_overlay_layers(state)
        render_w, render_h = target_w, target_h
        if not render_w or not render_h:
            render_w, render_h = tx_w, tx_h
        # Text layers are rendered to target-canvas PNGs.  Their stored
        # normalized positions are source-video coordinates, so use the same
        # Fit/Fill transform as the preview before Qt renders the bitmap.
        if text_layers and ((target_w and target_h) or (video_filter_state or {}).get('video_layout')):
            from app.output_geometry import source_point_to_canvas
            source_size = (tx_w, tx_h)
            for layer in text_layers:
                layer["x"], layer["y"] = source_point_to_canvas(
                    layer.get("x", .5), layer.get("y", .5), source_size, canvas_size,
                    output_scale_mode, (output_fill_focus_x, output_fill_focus_y), (video_filter_state or {}).get("video_layout"))
        text_image_layers = self._build_text_layer_images(text_layers, project_temp_dir, render_w or 1920, render_h or 1080)
        print(f"[Export] Extracted {len(mask_regions)} mask(s), {len(logo_layers)} logo(s), {len(text_layers)} text layer(s), {len(blur_regions)} blur(s)")

        tmp_mux_path = ""
        tmp_pip_path = ""
        tmp_warped_video = ""
        sequence_dir = None
        warps = []
        target_lufs = "off"
        try:
            from app.video_sequence import active_parts
            parts = active_parts(state.settings if state else {})
            if len(parts) > 1:
                final_path = output_path
                if project_temp_dir:
                    os.makedirs(project_temp_dir, exist_ok=True)
                sequence_dir = TemporaryDirectory(prefix="capcap-main-", dir=project_temp_dir or None)
                output_path = os.path.join(sequence_dir.name, "main.mp4")
                trailer_subs = (ass_path if presentation["mode"] != "none" else "") or srt_path or supplied_ass
                if not trailer_subs:
                    trailer_subs = state.artifacts.get("subtitle_translated_srt") or state.artifacts.get("subtitle_original_srt")
                    if trailer_subs and not os.path.isabs(trailer_subs):
                        trailer_subs = os.path.join(state.project_root, trailer_subs)
                trailer = next((p for p in parts if p["role"] == "trailer"), {})
                def existing_asset(candidate):
                    candidate = str(candidate or "").strip()
                    if not candidate:
                        return ""
                    if not os.path.isabs(candidate) and state:
                        candidate = os.path.join(state.project_root, candidate)
                    return candidate if os.path.isfile(candidate) else ""
                # Trailer dub is narration only, matching the preview resolver;
                # never use the mixed A1+TS1+A2 export sidecar when voice exists.
                artifacts = state.artifacts if state else {}
                trailer_dub = ""
                for candidate in (
                    trailer_dub_path, trailer.get("dub_path"), artifacts.get("voice_vi", ""),
                    os.path.join(state.project_root, "tts", "voice_vi.wav") if state else "",
                    audio_path, artifacts.get("mixed_vi", ""),
                ):
                    trailer_dub = existing_asset(candidate)
                    if trailer_dub:
                        break
                if not ass_path and not srt_path:
                    from app.subtitle_presentation import presentation_ass
                    ass_path = presentation_ass({"mode": "none"}, [], [], ass_style, *canvas_size, sequence_dir.name)
                final_progress = on_progress

                def on_progress(pct, msg):
                    self._emit_progress(final_progress, max(5, int(pct * .75)), msg)
            if is_canceled and is_canceled():
                raise InterruptedError("Export canceled")
            warps = (subtitle_style or {}).get("video_time_warps") or []
            source_plan = subtitle_style.get("source_edits") or {}
            if source_plan:
                from app.services.source_render import prepared_source, video_gaps

                self._emit_progress(on_progress, 8, "Preparing edited source tracks...")
                source_cache = subtitle_style.get("source_edits_cache") or os.path.join(project_temp_dir or self.workspace_root, "source_edits")
                video_path = prepared_source(video_path, source_plan, source_cache, include_audio=mode == "subtitle")
                video_filter_state = dict(video_filter_state or {}, video_gaps=video_gaps(source_plan, warps))
            from app.audio_output import normalize_target_lufs, normalize_video_audio_lufs
            target_lufs = (
                normalize_target_lufs((getattr(state, "settings", {}) or {}).get("export_target_lufs") if state is not None else None)
                if not preview_only
                else "off"
            )
            inline_lufs = target_lufs if (not preview_only and not sequence_dir and target_lufs != "off") else "off"
            lufs_applied_inline = False
            pip_layers = (subtitle_style or {}).get("pip_layers")
            if not pip_layers and state is not None:
                from app.services.pip_and_transitions import extract_pip_layers

                pip_layers = extract_pip_layers(getattr(state, "timeline", None))
            has_visual_overlays = bool(text_image_layers or mask_regions or logo_layers or blur_regions)
            can_inline_pip = bool(pip_layers) and not warps and (
                mode in ("both", "subtitle") or (mode == "voice" and has_visual_overlays)
            )
            inline_pip_layers = pip_layers if can_inline_pip else None
            render_start_pct = 15
            if pip_layers and not can_inline_pip:
                from app.services.pip_and_transitions import apply_pip_layers

                pip_dir = project_temp_dir or os.path.dirname(output_path) or self.workspace_root
                os.makedirs(pip_dir, exist_ok=True)
                pip_out = os.path.join(pip_dir, f"pip_composited_{os.getpid()}.mp4")
                tmp_pip_path = pip_out
                self._emit_progress(on_progress, 10, "Compositing PiP layers...")
                video_path = apply_pip_layers(
                    video_path,
                    pip_layers,
                    pip_out,
                    window_start=0.0,
                    window_duration=None,
                    include_audio=(mode == "subtitle"),
                    on_progress=lambda pct, msg: self._emit_progress(
                        on_progress, int(10 + (pct / 100.0) * 35), msg
                    ),
                )
                render_start_pct = 45 if video_path == pip_out else 15
            if mode == "subtitle":
                video_for_sub = video_path
                effective_style = subtitle_style
                if warps and hasattr(self.engine_runtime, "apply_timewarp_to_video_clip"):
                    parts_count = 0
                    try:
                        from app.services.time_warp_service import TimeWarpService
                        media_dur = self._get_video_duration(video_path)
                        parts_count = len(TimeWarpService.build_video_parts(media_dur, warps))
                    except Exception:
                        parts_count = 0
                    if parts_count > 24:
                        from video_processor import _has_audio_stream
                        tmp_warped_video = self._build_temp_warped_path(project_temp_dir)
                        self._emit_progress(on_progress, 10, "Applying video time warps...")
                        self.engine_runtime.apply_timewarp_to_video_clip(
                            video_path,
                            tmp_warped_video,
                            warps,
                            media_dur,
                            fps=target_fps or 30.0,
                            include_audio=_has_audio_stream(video_path),
                        )
                        video_for_sub = tmp_warped_video
                        effective_style = {**(subtitle_style or {}), "video_time_warps": None}

                self._emit_progress(
                    on_progress,
                    render_start_pct,
                    "Exporting video..." if is_edit_only else "Burning subtitles into the video...",
                )
                if abs(float(original_audio_gain_db or 0.0)) > 0.001:
                    print(f"[Export] Applying A1 Original audio gain: {float(original_audio_gain_db):.2f} dB")
                def _sub_prog_s(pct, msg):
                    scaled = int(render_start_pct + (pct / 100.0) * (95 - render_start_pct))
                    self._emit_progress(on_progress, scaled, msg)
                self._export_subtitle_video(
                    video_path=video_for_sub,
                    srt_path=srt_path,
                    ass_path=ass_path,
                    output_path=output_path,
                    subtitle_style=effective_style,
                    target_width=target_w,
                    target_height=target_h,
                    output_scale_mode=output_scale_mode,
                    output_fill_focus_x=output_fill_focus_x,
                    output_fill_focus_y=output_fill_focus_y,
                    output_fps=target_fps,
                    video_filter_state=video_filter_state,
                    mask_regions=mask_regions,
                    logo_layers=logo_layers,
                    blur_regions=blur_regions,
                    text_image_layers=text_image_layers,
                    original_audio_gain_db=original_audio_gain_db,
                    video_quality=video_quality,
                    audio_quality=audio_quality,
                    on_progress=_sub_prog_s,
                    strip_source_metadata=effective_strip_metadata,
                    pip_layers=inline_pip_layers,
                    target_lufs=inline_lufs,
                )
                lufs_applied_inline = (inline_lufs != "off")
            elif mode == "voice":
                video_for_mux = video_path
                effective_style = subtitle_style
                if warps:
                    tmp_warped_video = self._build_temp_warped_path(project_temp_dir)
                    self._emit_progress(on_progress, 10, "Applying video time warps...")
                    self.engine_runtime.apply_timewarp_to_video_clip(
                        video_path,
                        tmp_warped_video,
                        warps,
                        self._get_video_duration(video_path),
                        fps=target_fps or 30.0,
                        include_audio=False,
                    )
                    video_for_mux = tmp_warped_video
                    effective_style = dict(subtitle_style or {})
                    effective_style["video_time_warps"] = None

                self._emit_progress(
                    on_progress,
                    render_start_pct,
                    "Muxing audio into the video..." if is_edit_only else "Muxing Vietnamese audio into the video...",
                )
                has_visual_overlays = bool(
                    text_image_layers or mask_regions or logo_layers or blur_regions
                )
                if not has_visual_overlays:
                    def _mux_prog_v(pct, msg):
                        self._emit_progress(
                            on_progress,
                            int(render_start_pct + (pct / 100.0) * (94 - render_start_pct)),
                            msg,
                        )
                    mux_kwargs = dict(
                        target_width=target_w,
                        target_height=target_h,
                        output_scale_mode=output_scale_mode,
                        focus_x=output_fill_focus_x,
                        focus_y=output_fill_focus_y,
                        output_fps=target_fps,
                        video_filter_state=video_filter_state,
                        video_quality=video_quality,
                        on_progress=_mux_prog_v if callable(on_progress) else None,
                        audio_quality=audio_quality,
                        strip_source_metadata=effective_strip_metadata,
                    )
                    if inline_lufs != "off":
                        mux_kwargs["target_lufs"] = inline_lufs
                    self.engine_runtime.mux_audio_for_preview(
                        video_for_mux,
                        audio_path,
                        output_path,
                        **mux_kwargs,
                    )
                    lufs_applied_inline = (inline_lufs != "off")
                else:
                    def _sub_prog_v(pct, msg):
                        scaled = int(render_start_pct + (pct / 100.0) * (95 - render_start_pct))
                        self._emit_progress(on_progress, scaled, msg)
                    self._export_subtitle_video(
                        video_path=video_for_mux,
                        srt_path=srt_path,
                        ass_path=ass_path,
                        output_path=output_path,
                        subtitle_style=effective_style,
                        target_width=target_w,
                        target_height=target_h,
                        output_scale_mode=output_scale_mode,
                        output_fill_focus_x=output_fill_focus_x,
                        output_fill_focus_y=output_fill_focus_y,
                        output_fps=target_fps,
                        video_filter_state=video_filter_state,
                        mask_regions=mask_regions,
                        logo_layers=logo_layers,
                        blur_regions=blur_regions,
                        text_image_layers=text_image_layers,
                        video_quality=video_quality,
                        audio_quality=audio_quality,
                        audio_input_path=audio_path,
                        on_progress=_sub_prog_v,
                        strip_source_metadata=effective_strip_metadata,
                        pip_layers=inline_pip_layers,
                        target_lufs=inline_lufs,
                    )
                    lufs_applied_inline = (inline_lufs != "off")
            elif mode == "both":
                video_for_mux = video_path
                effective_style = subtitle_style
                if warps:
                    tmp_warped_video = self._build_temp_warped_path(project_temp_dir)
                    self._emit_progress(on_progress, 10, "Applying video time warps...")
                    self.engine_runtime.apply_timewarp_to_video_clip(
                        video_path,
                        tmp_warped_video,
                        warps,
                        self._get_video_duration(video_path),
                        fps=target_fps or 30.0,
                        include_audio=False,
                    )
                    video_for_mux = tmp_warped_video
                    effective_style = dict(subtitle_style or {})
                    effective_style["video_time_warps"] = None

                self._emit_progress(
                    on_progress,
                    render_start_pct,
                    "Exporting video..." if is_edit_only else "Burning styled subtitles into the final video...",
                )
                def _sub_prog_b(pct, msg):
                    scaled = int(render_start_pct + (pct / 100.0) * (95 - render_start_pct))
                    self._emit_progress(on_progress, scaled, msg)
                self._export_subtitle_video(
                    video_path=video_for_mux,
                    srt_path=srt_path,
                    ass_path=ass_path,
                    output_path=output_path,
                    subtitle_style=effective_style,
                    target_width=target_w,
                    target_height=target_h,
                    output_scale_mode=output_scale_mode,
                    output_fill_focus_x=output_fill_focus_x,
                    output_fill_focus_y=output_fill_focus_y,
                    output_fps=target_fps,
                    video_filter_state=video_filter_state,
                    mask_regions=mask_regions,
                    logo_layers=logo_layers,
                    blur_regions=blur_regions,
                    text_image_layers=text_image_layers,
                    video_quality=video_quality,
                    audio_quality=audio_quality,
                    audio_input_path=audio_path,
                    on_progress=_sub_prog_b,
                    strip_source_metadata=effective_strip_metadata,
                    pip_layers=inline_pip_layers,
                    target_lufs=inline_lufs,
                )
                lufs_applied_inline = (inline_lufs != "off")
            else:
                raise ValueError(f"Unsupported export mode: {mode}")

            if is_canceled and is_canceled():
                raise InterruptedError("Export canceled")
            if sequence_dir:
                from app.services.video_sequence_render import render_sequence
                on_progress = final_progress
                self._emit_progress(on_progress, 72, "Joining video clips...")
                render_sequence(
                    output_path, final_path, parts, video_quality=video_quality,
                    source_path=video_path, dub_path=trailer_dub, subtitle_path=trailer_subs,
                    is_canceled=is_canceled, preview=preview_only, video_time_warps=warps,
                    audio_quality=audio_quality, strip_source_metadata=effective_strip_metadata,
                    on_progress=lambda pct, msg: self._emit_progress(on_progress, 72 + int(pct * .23), msg),
                )
                output_path = final_path
            if is_canceled and is_canceled():
                raise InterruptedError("Export canceled")
            if not preview_only and target_lufs != "off" and not lufs_applied_inline:
                self._emit_progress(on_progress, 94, f"Normalizing output loudness ({target_lufs} LUFS)...")
                normalize_video_audio_lufs(
                    output_path,
                    target_lufs,
                    audio_quality=audio_quality,
                )
            if preview_only:
                self._emit_progress(on_progress, 100, "Preview ready.")
                return output_path
            self._emit_progress(on_progress, 95, "Finalizing exported video...")
            self._mark_completed(state, output_path)
            from services.usage_telemetry import record_usage
            if os.path.isfile(output_path) and os.path.getsize(output_path) > 0:
                export_features = []
                try:
                    if blur_regions:
                        export_features.append("blur")
                except Exception:
                    pass
                try:
                    delogo = False
                    for region in (blur_regions or []):
                        if isinstance(region, dict) and str(region.get("mode") or "").strip().lower() == "delogo":
                            delogo = True
                            break
                    if not delogo and state is not None:
                        settings_map = getattr(state, "settings", None)
                        if isinstance(settings_map, dict):
                            blur_state = settings_map.get("blur_state")
                            if isinstance(blur_state, dict) and str(blur_state.get("mode") or "").strip().lower() == "delogo":
                                delogo = True
                    if delogo:
                        export_features.append("delogo")
                except Exception:
                    pass
                try:
                    if isinstance(video_filter_state, dict):
                        from app.video_transform import is_identity_transform
                        if not is_identity_transform(video_filter_state.get("transform")):
                            export_features.append("transform")
                except Exception:
                    pass
                try:
                    from app.video_layout import render_layout
                    if render_layout(video_filter_state):
                        export_features.append("layout")
                except Exception:
                    pass
                try:
                    if warps:
                        export_features.append("time_warp")
                except Exception:
                    pass
                try:
                    if target_lufs != "off":
                        export_features.append("lufs")
                except Exception:
                    pass
                out_duration_sec = self._safe_duration(output_path) or source_duration_sec
                elapsed_sec = max(1, int(round(time.perf_counter() - export_started)))
                record_usage("project", video_path)
                record_usage(
                    "export",
                    video_path,
                    video_duration_seconds=int(round(out_duration_sec)),
                    export_elapsed_seconds=elapsed_sec,
                    export_mode=mode,
                    export_encoder=_last_used_encoder(),
                    export_features=export_features,
                )
            self._emit_progress(on_progress, 100, "Export completed.")
            return output_path
        except Exception as exc:
            if isinstance(exc, InterruptedError) or (is_canceled and is_canceled()):
                if state and not preview_only:
                    latest = self._load_state(project_state_path)
                    if latest and latest.steps.get("export") == "running":
                        if previous_step is None:
                            latest.steps.pop("export", None)
                        else:
                            latest.set_step_status("export", previous_step)
                        self.project_service.save_project(latest)
                if not preview_only:
                    try:
                        from services.usage_telemetry import record_usage
                        record_usage(
                            "export_canceled",
                            video_path,
                            video_duration_seconds=int(round(source_duration_sec)),
                            export_elapsed_seconds=max(0, int(round(time.perf_counter() - export_started))),
                            export_mode=mode,
                            export_encoder=_last_used_encoder(),
                        )
                    except Exception:
                        pass
                raise InterruptedError("Export canceled") from exc
            if not preview_only:
                self._mark_failed(state)
                try:
                    from services.usage_telemetry import record_usage
                    record_usage(
                        "export_failed",
                        video_path,
                        video_duration_seconds=int(round(source_duration_sec)),
                        export_elapsed_seconds=max(0, int(round(time.perf_counter() - export_started))),
                        export_mode=mode,
                        export_encoder=_last_used_encoder(),
                        export_error=_classify_export_error(exc),
                    )
                except Exception:
                    pass
            raise
        finally:
            if sequence_dir:
                sequence_dir.cleanup()
            if tmp_warped_video and os.path.exists(tmp_warped_video):
                try:
                    os.remove(tmp_warped_video)
                except OSError:
                    pass
            if tmp_mux_path and os.path.exists(tmp_mux_path):
                try:
                    os.remove(tmp_mux_path)
                except OSError:
                    pass
            if tmp_pip_path and os.path.exists(tmp_pip_path):
                try:
                    os.remove(tmp_pip_path)
                except OSError:
                    pass
            for item in text_image_layers:
                path = str(item.get("path", "") or "")
                if path and os.path.exists(path):
                    try:
                        os.remove(path)
                    except OSError:
                        pass

