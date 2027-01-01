import os
import shutil
import subprocess
import tempfile

from audio_output import audio_encoding_args
try:
    from audio_output import loudnorm_filter
except ImportError:
    from app.audio_output import loudnorm_filter
from runtime_paths import bin_path, subprocess_text_kwargs
from video_filter_chain import build_video_filter_chain, normalize_video_filter_state, escape_quoted_filter_path


from h264_encoding import (
    ENCODER_CACHE as _FFMPEG_ENCODER_CACHE, supports_encoder as _ffmpeg_supports_encoder,
    quality_levels as _resolve_quality_levels, preferred_args, cpu_fallback_command,
    strip_hwaccel_args, record_last_used_encoder,
)

CHUNKED_TIMEWARP_PARTS_THRESHOLD = 24
CHUNKED_TIMEWARP_CHUNK_SIZE = 20


def _ffmpeg_path():
    return bin_path("ffmpeg", "ffmpeg.exe")


def _subprocess_run_kwargs() -> dict:
    kwargs = {}
    if os.name == "nt":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        startupinfo = subprocess.STARTUPINFO()
        startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        kwargs["startupinfo"] = startupinfo
    return kwargs


def _preferred_h264_encoder_args(ffmpeg_path: str, fast: bool = False, video_quality: str = "medium") -> list[str]:
    return preferred_args(ffmpeg_path, fast=fast, video_quality=video_quality, probe=_ffmpeg_supports_encoder)


def _run_ffmpeg_with_h264_fallback(
    ffmpeg: str,
    base_cmd: list[str],
    output_path: str,
    *,
    fast: bool = False,
    video_quality: str = "medium",
    error_message: str = "FFmpeg command failed.",
    total_duration: float = None,
    on_progress=None,
) -> None:
    from video_processor import _run_ffmpeg_command_with_progress, raise_if_encoding_canceled

    levels = _resolve_quality_levels(video_quality)
    encoder_args = _preferred_h264_encoder_args(ffmpeg, fast=fast, video_quality=video_quality)
    encoder_name = encoder_args[1] if len(encoder_args) > 1 else ""
    cmd = [*base_cmd, *encoder_args, output_path]
    raise_if_encoding_canceled()
    try:
        _run_ffmpeg_command_with_progress(cmd, total_duration=total_duration, on_progress=on_progress)
        record_last_used_encoder(encoder_name)
    except subprocess.CalledProcessError as exc:
        raise_if_encoding_canceled()
        has_hwaccel = "-hwaccel" in base_cmd
        if encoder_name == "libx264" and not has_hwaccel:
            raise RuntimeError(exc.stderr or exc.output or error_message) from exc
        print(f"[FFmpeg] {encoder_name} failed; retrying on CPU: {exc.stderr or exc.output or error_message}")
        if callable(on_progress):
            on_progress(0, "GPU encoding failed; retrying on CPU...")
        clean_base = strip_hwaccel_args(base_cmd)
        fallback_cmd = [
            *clean_base,
            "-c:v",
            "libx264",
            "-preset",
            "veryfast" if fast else levels["x264_preset"],
            "-crf",
            levels["crf"],
            "-pix_fmt",
            "yuv420p",
            output_path,
        ]
        try:
            raise_if_encoding_canceled()
            _run_ffmpeg_command_with_progress(fallback_cmd, total_duration=total_duration, on_progress=on_progress)
            record_last_used_encoder("libx264")
        except subprocess.CalledProcessError as fallback_exc:
            raise_if_encoding_canceled()
            raise RuntimeError(fallback_exc.stderr or fallback_exc.output or error_message) from fallback_exc


def _build_canvas_vf(target_width=None, target_height=None, scale_mode: str = "fit", focus_x: float = 0.5, focus_y: float = 0.5, video_filter_state=None, video_path=None, source_size: tuple[int, int] | None = None) -> str:
    from app.video_layout import filter_chain, render_layout
    layout = render_layout(video_filter_state)
    if layout:
        sw = sh = None
        if isinstance(source_size, (tuple, list)) and len(source_size) == 2:
            try:
                cand_w, cand_h = int(source_size[0]), int(source_size[1])
                if cand_w > 0 and cand_h > 0:
                    sw, sh = cand_w, cand_h
            except (TypeError, ValueError):
                sw = sh = None
        if sw is None or sh is None:
            from video_processor import get_video_dimensions
            sw, sh = get_video_dimensions(video_path)
        return filter_chain(layout, target_width or sw, target_height or sh, sw, sh, scale_mode, (focus_x, focus_y))
    try:
        if target_width and target_height:
            tw = int(target_width)
            th = int(target_height)
            if tw > 0 and th > 0:
                mode = str(scale_mode or "fit").strip().lower()
                if mode == "fill":
                    fx = max(0.0, min(1.0, float(focus_x)))
                    fy = max(0.0, min(1.0, float(focus_y)))
                    return f"scale=w={tw}:h={th}:force_original_aspect_ratio=increase,crop={tw}:{th}:(iw-{tw})*{fx:.6f}:(ih-{th})*{fy:.6f}"
                return f"scale=w={tw}:h={th}:force_original_aspect_ratio=decrease,pad={tw}:{th}:(ow-iw)/2:(oh-ih)/2"
    except Exception:
        return ""
    return ""


def _normalize_video_filter_state(video_filter_state) -> dict:
    return normalize_video_filter_state(video_filter_state)


def _escape_ffmpeg_path(path: str) -> str:
    return escape_quoted_filter_path(path)


def _build_video_filter_vf(video_filter_state=None) -> str:
    return build_video_filter_chain(video_filter_state)


def _merge_video_filter_chain(*parts) -> str:
    return ",".join(str(part).strip() for part in parts if str(part or "").strip())


def _canvas_and_color_vf(video_path, width, height, mode, fx, fy, state):
    tx_chain = ""
    tx_size = None
    if isinstance(state, dict) and state.get("transform") and video_path:
        try:
            from app.video_transform import build_transform_filter
            from video_processor import get_video_dimensions
            sw, sh = get_video_dimensions(video_path)
            tx_chain, tx_w, tx_h = build_transform_filter(state.get("transform"), sw, sh)
            tx_size = (tx_w, tx_h)
        except Exception:
            tx_chain = ""
            tx_size = None
    canvas = _build_canvas_vf(width, height, mode, fx, fy, state, video_path, source_size=tx_size)
    color = _build_video_filter_vf(state)
    if tx_chain:
        from video_filter_chain import build_video_color_chain, build_video_lut_chain
        color = build_video_color_chain(state)
        lut = build_video_lut_chain(state)
        return _merge_video_filter_chain(color, tx_chain, lut, canvas)
    # Layout backgrounds should not inherit source colour adjustments. This
    # matches native preview and the final export's source -> layout ordering.
    return _merge_video_filter_chain(color, canvas) if (state or {}).get('video_layout') else _merge_video_filter_chain(canvas, color)


def trim_video_clip(video_path: str, output_video_path: str, start_seconds: float, duration_seconds: float) -> str:
    ffmpeg = _ffmpeg_path()
    if not os.path.exists(ffmpeg):
        raise FileNotFoundError(f"FFmpeg not found at {ffmpeg}")
    if not os.path.exists(video_path):
        raise FileNotFoundError(f"Video not found: {video_path}")

    os.makedirs(os.path.dirname(output_video_path) or ".", exist_ok=True)

    base_cmd = [
        ffmpeg,
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-hwaccel",
        "auto",
        "-ss",
        str(max(0.0, float(start_seconds))),
        "-t",
        str(max(0.1, float(duration_seconds))),
        "-i",
        video_path,
        "-c:a",
        "aac",
        "-b:a",
        "192k",
    ]
    _run_ffmpeg_with_h264_fallback(
        ffmpeg,
        base_cmd,
        output_video_path,
        fast=True,
        error_message="FFmpeg trim video clip failed.",
    )
    return output_video_path


def apply_timewarp_to_video_clip(
    input_video_path: str,
    output_video_path: str,
    warps: list[dict],
    media_duration: float,
    fps: float = 30.0,
    include_audio: bool = False,
) -> str:
    """Apply time warps (slow-motion / freeze frame) to a video clip using FFmpeg filtergraph."""
    if not warps:
        if input_video_path != output_video_path:
            shutil.copyfile(input_video_path, output_video_path)
        return output_video_path

    ffmpeg = _ffmpeg_path()
    if not os.path.exists(ffmpeg):
        raise FileNotFoundError(f"FFmpeg not found at {ffmpeg}")
    if not os.path.exists(input_video_path):
        raise FileNotFoundError(f"Video not found: {input_video_path}")

    from app.services.time_warp_service import TimeWarpService
    audio_arg = "0:a" if include_audio else None
    parts = TimeWarpService.build_video_parts(media_duration, warps)
    if not parts:
        if input_video_path != output_video_path:
            shutil.copyfile(input_video_path, output_video_path)
        return output_video_path

    os.makedirs(os.path.dirname(output_video_path) or ".", exist_ok=True)

    if len(parts) <= CHUNKED_TIMEWARP_PARTS_THRESHOLD:
        warp_res = TimeWarpService.build_ffmpeg_timewarp_parts_filtergraph(
            "0:v", parts, media_duration, fps=fps, audio_stream=audio_arg
        )
        if audio_arg:
            filter_str, v_pad, a_pad = warp_res
        else:
            filter_str, v_pad = warp_res
            a_pad = None

        if not filter_str:
            if input_video_path != output_video_path:
                shutil.copyfile(input_video_path, output_video_path)
            return output_video_path

        base_cmd = [
            ffmpeg,
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-hwaccel",
            "auto",
            "-filter_threads",
            "0",
            "-filter_complex_threads",
            "0",
            "-i",
            input_video_path,
            "-filter_complex",
            filter_str,
            "-map",
            f"[{v_pad.strip('[]')}]",
        ]
        if a_pad:
            base_cmd += ["-map", f"[{a_pad.strip('[]')}]", "-c:a", "aac", "-b:a", "192k"]
        else:
            base_cmd += ["-an"]

        _run_ffmpeg_with_h264_fallback(
            ffmpeg,
            base_cmd,
            output_video_path,
            fast=True,
            error_message="FFmpeg apply timewarp to clip failed.",
        )
        return output_video_path

    rate = max(1.0, float(fps or 30.0))
    frame_window = 1.0 / rate
    temp_parent = os.path.dirname(os.path.abspath(output_video_path)) or None
    with tempfile.TemporaryDirectory(prefix="capcap-tw-chunks-", dir=temp_parent) as temp_dir:
        chunk_files = []
        for chunk_idx, offset in enumerate(range(0, len(parts), CHUNKED_TIMEWARP_CHUNK_SIZE)):
            chunk_parts = parts[offset:offset + CHUNKED_TIMEWARP_CHUNK_SIZE]
            try:
                warp_res = TimeWarpService.build_ffmpeg_timewarp_parts_filtergraph(
                    "0:v", chunk_parts, media_duration, fps=fps, audio_stream=audio_arg
                )
            except ValueError:
                all_zero_frames = all(
                    (round((float(p[1]) + float(p[2])) * rate) - round(float(p[1]) * rate)) <= 0
                    for p in chunk_parts
                )
                if all_zero_frames:
                    continue
                raise

            if audio_arg:
                filter_str, v_pad, a_pad = warp_res
            else:
                filter_str, v_pad = warp_res
                a_pad = None
            if not filter_str:
                continue

            src_starts = [
                max(0.0, min(float(p[0]), max(0.0, float(media_duration) - frame_window)))
                for p in chunk_parts
            ]
            src_ends = [
                float(p[0]) if bool(p[4]) else (float(p[0]) + float(p[2]) * float(p[3]))
                for p in chunk_parts
            ]
            chunk_min_src = min(src_starts)
            chunk_max_src = max([chunk_min_src + frame_window, *src_ends])
            seek_s = max(0.0, chunk_min_src - 3.0)
            read_dur = max(2.0, (chunk_max_src - seek_s) + 5.0)

            chunk_path = os.path.join(temp_dir, f"chunk_{chunk_idx:03d}.mkv")
            base_cmd = [
                ffmpeg,
                "-hide_banner",
                "-loglevel",
                "error",
                "-y",
                "-hwaccel",
                "auto",
                "-filter_threads",
                "4",
                "-filter_complex_threads",
                "4",
                "-ss",
                f"{seek_s:.6f}",
                "-copyts",
                "-t",
                f"{read_dur:.6f}",
                "-i",
                input_video_path,
                "-filter_complex",
                filter_str,
                "-map",
                f"[{v_pad.strip('[]')}]",
            ]
            if a_pad:
                base_cmd += ["-map", f"[{a_pad.strip('[]')}]", "-c:a", "aac", "-b:a", "192k"]
            else:
                base_cmd += ["-an"]

            _run_ffmpeg_with_h264_fallback(
                ffmpeg,
                base_cmd,
                chunk_path,
                fast=True,
                error_message="FFmpeg apply chunked timewarp failed.",
            )
            chunk_files.append(chunk_path)

        if not chunk_files:
            raise ValueError("Fit Voice output is shorter than one frame")

        concat_list_path = os.path.join(temp_dir, "list.ffconcat")
        with open(concat_list_path, "w", encoding="utf-8") as f:
            f.write("ffconcat version 1.0\n")
            for p in chunk_files:
                escaped = p.replace("\\", "/").replace("'", "'\\''")
                f.write(f"file '{escaped}'\n")

        concat_cmd = [
            ffmpeg,
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-f",
            "concat",
            "-safe",
            "0",
            "-i",
            concat_list_path,
            "-c",
            "copy",
            "-movflags",
            "+faststart",
            output_video_path,
        ]
        try:
            subprocess.run(concat_cmd, check=True, capture_output=True, **subprocess_text_kwargs())
        except subprocess.CalledProcessError as exc:
            raise RuntimeError(exc.stderr or exc.output or "FFmpeg concat timewarp chunks failed.") from exc

    return output_video_path


def mux_audio_into_video_for_preview(
    video_path: str,
    audio_path: str,
    output_video_path: str,
    *,
    target_width=None,
    target_height=None,
    scale_mode="fit",
    focus_x=0.5,
    focus_y=0.5,
    output_fps=None,
    video_filter_state=None,
    video_quality: str = "medium",
    on_progress=None,
    audio_quality=None,
    strip_source_metadata: bool = False,
    faststart: bool = False,
    target_lufs: str = "off",
) -> str:
    """Create a video by replacing audio.

    - When no target size is provided, this keeps video stream copy for speed.
    - When target size is provided, video is re-encoded and scaled/padded.

    This is used for quick local preview and also for voice-only final export.
    """
    ffmpeg = _ffmpeg_path()
    if not os.path.exists(ffmpeg):
        raise FileNotFoundError(f"FFmpeg not found at {ffmpeg}")
    if not os.path.exists(video_path):
        raise FileNotFoundError(f"Video not found: {video_path}")
    if not os.path.exists(audio_path):
        raise FileNotFoundError(f"Audio not found: {audio_path}")

    from video_processor import _run_ffmpeg_command_with_progress, get_video_duration
    total_duration = get_video_duration(video_path) if callable(on_progress) else None

    os.makedirs(os.path.dirname(output_video_path) or ".", exist_ok=True)

    vf = _canvas_and_color_vf(video_path, target_width, target_height, scale_mode, focus_x, focus_y, video_filter_state)
    fps_value = None
    try:
        if output_fps:
            parsed_fps = int(float(output_fps))
            if parsed_fps > 0:
                fps_value = parsed_fps
    except Exception:
        fps_value = None

    cmd = [
        ffmpeg,
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-i",
        video_path,
        "-i",
        audio_path,
        "-map",
        "0:v:0",
        "-map",
        "1:a:0",
    ]

    needs_encode = bool(vf or fps_value)
    if vf:
        cmd += ["-vf", vf]

    is_temp_mux = os.path.basename(str(output_video_path)).startswith(("final_mux_", "preview_mux_"))
    metadata_args = ["-map_metadata", "-1", "-map_chapters", "-1"] if strip_source_metadata else []
    lufs_filt = loudnorm_filter(target_lufs)
    include_faststart = (not is_temp_mux) and (
        bool(faststart)
        or os.environ.get("CAPCAP_EXPORT_FASTSTART", "").strip().lower() in ("1", "true", "yes")
    )

    if needs_encode:
        base_cmd = list(cmd)
        first_i = base_cmd.index("-i")
        base_cmd[first_i:first_i] = ["-hwaccel", "auto"]
        if fps_value:
            base_cmd += ["-r", str(fps_value)]
        base_cmd += [
            *audio_encoding_args(audio_quality),
            "-shortest",
        ]
        if include_faststart:
            base_cmd += [
                "-movflags",
                "+faststart",
            ]
        if lufs_filt:
            base_cmd += ["-af", lufs_filt]
        base_cmd += metadata_args
        _run_ffmpeg_with_h264_fallback(
            ffmpeg,
            base_cmd,
            output_video_path,
            fast=True,
            video_quality=video_quality,
            error_message="FFmpeg mux failed.",
            total_duration=total_duration,
            on_progress=on_progress,
        )
    else:
        cmd += [
            "-c:v",
            "copy",
            *audio_encoding_args(audio_quality),
            "-shortest",
        ]
        if include_faststart:
            cmd += [
                "-movflags",
                "+faststart",
            ]
        if lufs_filt:
            cmd += ["-af", lufs_filt]
        cmd += metadata_args
        cmd += [output_video_path]
        try:
            _run_ffmpeg_command_with_progress(cmd, total_duration=total_duration, on_progress=on_progress)
        except subprocess.CalledProcessError as exc:
            raise RuntimeError(exc.stderr or exc.output or "FFmpeg mux failed.") from exc
    return output_video_path

def mux_audio_into_video_clip_for_preview(
    video_path: str,
    audio_path: str,
    output_video_path: str,
    start_seconds: float,
    duration_seconds: float,
    target_width=None,
    target_height=None,
    scale_mode="fit",
    focus_x=0.5,
    focus_y=0.5,
    video_filter_state=None,
    video_is_pretrimmed: bool = False,
    audio_quality=None,
) -> str:
    ffmpeg = _ffmpeg_path()
    if not os.path.exists(ffmpeg):
        raise FileNotFoundError(f"FFmpeg not found at {ffmpeg}")
    if not os.path.exists(video_path):
        raise FileNotFoundError(f"Video not found: {video_path}")
    if not os.path.exists(audio_path):
        raise FileNotFoundError(f"Audio not found: {audio_path}")

    os.makedirs(os.path.dirname(output_video_path) or ".", exist_ok=True)

    vf = _canvas_and_color_vf(video_path, target_width, target_height, scale_mode, focus_x, focus_y, video_filter_state)

    cmd = [
        ffmpeg,
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-hwaccel",
        "auto",
    ]
    if not video_is_pretrimmed:
        cmd += [
            "-ss",
            str(max(0.0, float(start_seconds))),
            "-t",
            str(max(0.1, float(duration_seconds))),
        ]
    cmd += [
        "-i",
        video_path,
        "-ss",
        str(max(0.0, float(start_seconds))),
        "-t",
        str(max(0.1, float(duration_seconds))),
        "-i",
        audio_path,
        "-map",
        "0:v:0",
        "-map",
        "1:a:0",
    ]
    if vf:
        cmd += [
            "-vf",
            vf,
        ]
    base_cmd = [*cmd,
        *audio_encoding_args(audio_quality),
        "-shortest",
    ]
    _run_ffmpeg_with_h264_fallback(
        ffmpeg,
        base_cmd,
        output_video_path,
        fast=True,
        error_message="FFmpeg mux clip failed.",
    )
    return output_video_path


def render_subtitle_frame_preview(
    video_path: str,
    srt_path: str,
    output_image_path: str,
    timestamp_seconds: float,
    *,
    alignment: int = 2,
    margin_v: int = 30,
    font_name: str = "Arial",
    font_size: int = 18,
    font_color: str = "&H00FFFFFF",
    background_box: bool = False,
    animation_style: str = "Static",
    highlight_color: str = "&H00FFFFFF",
    outline_color: str = "&H00000000",
    outline_width: float = 2.0,
    shadow_color: str = "&H80000000",
    shadow_depth: float = 1.0,
    background_color: str = "&H80000000",
    background_alpha: float = 0.5,
    bold: bool = False,
    preset_key: str = "",
    animation_duration: float = 0.22,
    manual_highlights=None,
    word_timings=None,
    speaker_colors=None,
    karaoke_timing_mode: str = "vietnamese",
    custom_position_enabled: bool = False,
    custom_position_x: float = 50.0,
    custom_position_y: float = 86.0,
    single_line: bool = False,
    target_width=None,
    target_height=None,
    scale_mode: str = "fit",
    focus_x: float = 0.5,
    focus_y: float = 0.5,
    video_filter_state=None,
    subtitle_presentation=None,
) -> str:
    ffmpeg = _ffmpeg_path()
    if not os.path.exists(ffmpeg):
        raise FileNotFoundError(f"FFmpeg not found at {ffmpeg}")
    if not os.path.exists(video_path):
        raise FileNotFoundError(f"Video not found: {video_path}")
    from video_processor import get_video_dimensions, srt_to_ass, _ass_filter_expression

    os.makedirs(os.path.dirname(output_image_path) or ".", exist_ok=True)
    video_w, video_h = get_video_dimensions(video_path)
    try:
        if target_width and target_height:
            tw = int(target_width)
            th = int(target_height)
            if tw > 0 and th > 0:
                video_w, video_h = tw, th
    except Exception:
        pass

    ass_path = ""
    vf_parts = [
        _canvas_and_color_vf(video_path, target_width, target_height, scale_mode, focus_x, focus_y, video_filter_state),
    ]
    from app.subtitle_presentation import config
    presentation = config(subtitle_presentation)
    if presentation["mode"] == "none":
        pass
    elif presentation["mode"] != "single":
        from app.subtitle_presentation import render_ass, read_srt, compose_ass, secondary_style, style_from_controls
        from app.services.time_warp_service import TimeWarpService
        primary = read_srt(srt_path) if presentation["mode"] == "bilingual" and srt_path else []
        primary = TimeWarpService.map_segments_to_media_time(primary, presentation.get("time_warps") or [])
        secondary = presentation.get("secondary_segments") or []
        if presentation["mode"] == "bilingual" and not secondary:
            raise ValueError("Secondary subtitles are missing. Create or import them first.")
        def active(rows):
            return [dict(row, start=0., end=1.) for row in rows if row["start"] <= timestamp_seconds < row["end"]]
        style = {key: value for key, value in locals().copy().items() if key in {
            "alignment", "margin_v", "font_name", "font_size", "font_color", "background_box", "highlight_color",
            "outline_color", "outline_width", "shadow_color", "shadow_depth", "background_color", "background_alpha",
            "bold", "preset_key", "animation_duration", "custom_position_enabled", "custom_position_x", "custom_position_y", "single_line"}}
        style["animation"] = animation_style
        directory = os.path.splitext(output_image_path)[0] + "_subtitles"
        ass_path = render_ass(active(primary), style, video_w, video_h, os.path.join(directory, "main.srt"))
        if presentation["mode"] == "bilingual":
            second_style = presentation.get("secondary_render_style") or style_from_controls(presentation["styles"].get("secondary", {}), secondary_style(style))
            other = render_ass(active(secondary), second_style, video_w, video_h, os.path.join(directory, "secondary.srt"))
            ass_path = compose_ass(ass_path, other, os.path.join(directory, "frame.ass"))
        vf_parts.append(_ass_filter_expression(ass_path))
    elif srt_path:
        if not os.path.exists(srt_path):
            raise FileNotFoundError(f"SRT not found: {srt_path}")
        ass_path = srt_to_ass(
            srt_path,
            video_w,
            video_h,
            alignment=alignment,
            margin_v=margin_v,
            font_name=font_name,
            font_size=font_size,
            font_color=font_color,
            background_box=background_box,
            animation_style=animation_style,
            highlight_color=highlight_color,
            outline_color=outline_color,
            outline_width=outline_width,
            shadow_color=shadow_color,
            shadow_depth=shadow_depth,
            background_color=background_color,
            background_alpha=background_alpha,
            bold=bold,
            preset_key=preset_key,
            animation_duration=animation_duration,
            manual_highlights=manual_highlights,
            word_timings=word_timings,
            speaker_colors=speaker_colors,
            karaoke_timing_mode=karaoke_timing_mode,
            custom_position_enabled=custom_position_enabled,
            custom_position_x=custom_position_x,
            custom_position_y=custom_position_y,
            single_line=single_line,
        )

        vf_parts.append(_ass_filter_expression(ass_path))

    vf = _merge_video_filter_chain(*vf_parts)

    cmd = [
        ffmpeg,
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-ss",
        str(max(0.0, float(timestamp_seconds))),
        "-i",
        video_path,
    ]
    if vf:
        cmd += ["-vf", vf]
    cmd += [
        "-frames:v",
        "1",
        output_image_path,
    ]
    proc = subprocess.run(cmd, capture_output=True, **subprocess_text_kwargs())
    try:
        if ass_path and os.path.exists(ass_path):
            os.remove(ass_path)
    except OSError:
        pass
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr or proc.stdout or "FFmpeg frame preview render failed.")
    return output_image_path


