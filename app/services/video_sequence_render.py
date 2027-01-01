"""Join finished video and extra clips without moving any project timeline items."""
from dataclasses import dataclass, replace
from fractions import Fraction
import json
import math
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from app.video_sequence import plan_timing, transition
from app.services.time_warp_service import TimeWarpService
from audio_output import audio_encoding_args
from video_filter_chain import escape_quoted_filter_path
from video_processor import (
    _ffmpeg_path, _ffprobe_path, _preferred_h264_encoder_args,
    _run_ffmpeg_command_with_progress, _subprocess_run_kwargs, cancelable_encoding, cpu_fallback_command,
)
try:
    from video_processor import _faststart_args
except ImportError:
    from app.video_processor import _faststart_args


@dataclass(frozen=True)
class Clip:
    path: str
    frames: int
    start: float
    image: bool
    audio: bool
    volume: float
    fill: bool
    dub: str = ""
    subtitles: str = ""
    audio_index: int | None = None
    warps: tuple = ()
    media_duration: float = 0
    local_warps: tuple = ()


def _probe(path):
    if not Path(path).is_file():
        raise FileNotFoundError(path)
    output = subprocess.check_output([
        _ffprobe_path(), "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)
    ], timeout=30, **_subprocess_run_kwargs())
    info = json.loads(output)
    video = next((s for s in info["streams"] if s["codec_type"] == "video"
                  and not s.get("disposition", {}).get("attached_pic")), None)
    if not video:
        raise ValueError(f"No video stream in {path}")
    return (video, float(video.get("duration") or info["format"].get("duration") or 0),
            any(s["codec_type"] == "audio" for s in info["streams"]))


def probe_media(path):
    return _probe(path)


def video_frame_rate(video):
    fps = Fraction(video["avg_frame_rate"] if video.get("avg_frame_rate") not in (None, "0/0")
                   else video["r_frame_rate"]).limit_denominator(100000)
    if fps <= 0:
        raise ValueError("Invalid main video frame rate")
    return fps


def _clip(part, main_path, main_info, fps, source_info=None):
    main = part["role"] == "main"
    path = str(main_path if main else part.get("path", ""))
    _, duration, audio = main_info if main else (source_info or _probe(path))
    image = not main and part.get("kind") == "image"
    if main:
        start, end, volume = 0, duration, 1
    elif image:
        start, end, volume = 0, float(part.get("duration", 3)), 0
    else:
        start = float(part.get("start", 0))
        end = min(duration, float(part.get("end") or duration))
        volume = float(part.get("volume", 1))
    if not (0 <= start < end and math.isfinite(end) and 0 <= volume <= 10):
        raise ValueError(f"Invalid clip range or volume: {path}")
    return Clip(path, max(1, round((end - start) * fps)), start, image,
                audio and not image, volume, not main and part.get("scale") == "fill")


def _compile_parts(parts, main_path, main_info, fps, source_path, dub_path, subtitle_path,
                   boundary, scene_boundary, video_time_warps, *, probes=None, check_assets=True):
    clips, specs, ends = [], [], []
    main_index = -1
    if scene_boundary is not None and (boundary is not None or len(parts) != 1
                                       or parts[0]["role"] != "trailer"
                                       or parts[0].get("source") == "external"):
        raise ValueError("Select only the trailer for a scene preview")
    for part in parts:
        if part["role"] == "main":
            main_index = len(clips)
        if part["role"] != "trailer" or part.get("source") == "external":
            source_info = None
            if probes is not None:
                path = str(main_path if part["role"] == "main" else part.get("path", ""))
                if part["role"] == "main":
                    source_info = main_info
                elif part.get("kind") == "image":
                    source_info = (None, 0.0, False)
                else:
                    source_info = probes.get(path)
                    if source_info is None:
                        raise FileNotFoundError(path)
            clips.append(_clip(part, main_path, main_info, fps, source_info))
        else:
            scenes = part.get("scenes") or []
            if not scenes:
                raise ValueError("Select at least one trailer scene")
            dub = part.get("audio") == "dub"
            subs = part.get("subtitles")
            if check_assets:
                if dub and not Path(dub_path or "").is_file():
                    raise FileNotFoundError("Missing dubbed audio for trailer")
                if subs and not Path(subtitle_path or "").is_file():
                    raise FileNotFoundError("Missing subtitles for trailer")
            source = str(source_path or main_path)
            if probes is not None:
                if source == str(main_path):
                    info = main_info
                else:
                    info = probes.get(source)
                    if info is None:
                        raise FileNotFoundError(source)
            else:
                info = main_info if source == str(main_path) else _probe(source)
            warps = tuple(video_time_warps or ()) if dub or subs else ()
            plan = TimeWarpService.compile_plan(warps)
            for i, scene in enumerate(scenes):
                start, end = float(scene.get("start", -1)), float(scene.get("end", -1))
                if not 0 <= start < end <= info[1] + 1 / fps:
                    raise ValueError(f"Invalid time range for trailer scene {i + 1}")
                # Main-derived scenes never inherit volume/scale saved for an external trailer.
                item = dict(role="scene", path=source, start=start, end=end, volume=1, scale="fit")
                clip = _clip(item, main_path, main_info, fps, info)
                if plan:
                    start = TimeWarpService.media_to_timeline_time(start, plan)
                    end = TimeWarpService.media_to_timeline_time(min(end, info[1]), plan)
                    clip = replace(clip, start=start, frames=max(1, round((end - start) * fps)), warps=warps)
                clips.append(replace(clip, audio=dub or clip.audio, dub=str(dub_path) if dub else "",
                                     subtitles=str(subtitle_path) if subs else ""))
                if i + 1 < len(scenes):
                    specs.append(transition(scene.get("transition")))
        ends.append(len(clips) - 1)
        if len(ends) < len(parts):
            specs.append(transition(part.get("transition")))
    if boundary is not None:
        if not 0 <= boundary < len(parts) - 1:
            raise IndexError("Invalid sequence boundary")
        boundary = ends[boundary]
    return clips, specs, main_index, scene_boundary if scene_boundary is not None else boundary


def timing_for_parts(parts, main_path, main_info, fps, probes, video_time_warps=None):
    """Frame timing for already-probed parts without rendering or asset-file checks."""
    clips, specs, _, _ = _compile_parts(
        parts, main_path, main_info, fps, None, None, None, None, None, video_time_warps,
        probes=probes, check_assets=False)
    return plan_timing([clip.frames for clip in clips], specs, fps)


def _preview_pair(clips, specs, timing, boundary, fps):
    if not 0 <= boundary < len(specs):
        raise IndexError("Invalid sequence boundary")
    left, right = clips[boundary:boundary + 2]
    overlap = timing.overlaps[boundary]
    # Seek directly to the tail. Preserve the overlap already limited by adjacent clips.
    side = max(1, round((3 * fps - overlap) / 2))
    skip = max(0, left.frames - overlap - side)
    pair = [replace(left, frames=left.frames - skip, start=left.start + float(skip / fps)),
            replace(right, frames=min(right.frames, overlap + side))]
    return pair, [dict(specs[boundary], duration=float(overlap / fps))]


def _input_filters(i, clip, fps, width, height, pixel_format):
    size = f"{width}:{height}"
    scale = (f"scale={size}:force_original_aspect_ratio=increase,crop={size}" if clip.fill else
             f"scale={size}:force_original_aspect_ratio=decrease,pad={size}:(ow-iw)/2:(oh-ih)/2")
    samples = round(48000 * clip.frames / fps)
    captions = ""
    if clip.subtitles:
        # Input seeking resets timestamps. libass needs the original source clock.
        path = escape_quoted_filter_path(clip.subtitles)
        captions = f"settb=AVTB,setpts=PTS+{clip.start:.9f}/TB,subtitles=filename='{path}',"
    video_input = f"{i}:v:0"
    audio_index = clip.audio_index if clip.audio_index is not None else i
    audio_input = f"{audio_index}:a:0"
    prefix = ""
    if clip.local_warps:
        warp_audio = clip.audio and not clip.dub
        graph, picture, *sound = TimeWarpService.build_ffmpeg_timewarp_filtergraph(
            video_input, clip.local_warps, clip.media_duration, float(fps),
            audio_input if warp_audio else None)
        # The shared Fit Voice graph uses fixed output names. Scope them per scene.
        prefix = graph.replace("[v_", f"[scene{i}_v_").replace("[a_", f"[scene{i}_a_") + ";"
        video_input = f"scene{i}_{picture}"
        if warp_audio:
            audio_input = f"scene{i}_{sound[0]}"
    video = (f"{prefix}[{video_input}]setpts=PTS-STARTPTS,fps={fps}:eof_action=pass,{scale},setsar=1,{captions}format={pixel_format},"
             f"tpad=stop_mode=clone:stop=-1,trim=end_frame={clip.frames},settb={1/fps},setpts=N[v{i}]")
    source = (f"[{audio_input}]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,"
              f"volume={clip.volume},apad" if clip.audio else "anullsrc=r=48000:cl=stereo")
    audio = f"{source},atrim=end_sample={samples},asetpts=N/SR/TB[a{i}]"
    return video, audio


def _graph(clips, specs, timing, fps, width, height):
    filters = []
    pixel_format = "yuv444p" if any(timing.overlaps) else "yuv420p"
    for i, clip in enumerate(clips):
        filters.extend(_input_filters(i, clip, fps, width, height, pixel_format))
    video, audio = "[v0]", "[a0]"
    for i, spec in enumerate(specs, 1):
        overlap = timing.overlaps[i - 1]
        if overlap:
            duration = float(overlap / fps)
            offset = float(timing.starts[i] / fps)
            join = f"xfade=transition={spec['effect']}:duration={duration:.9f}:offset={offset:.9f}"
            if spec["crossfade"]:
                mix = f"acrossfade=ns={round(48000 * overlap / fps)}"
            else:
                # Cut the outgoing sound exactly when the incoming picture starts.
                filters.append(f"{audio}atrim=end_sample={round(48000 * timing.starts[i] / fps)}[cut{i}]")
                audio = f"[cut{i}]"
                mix = "concat=n=2:v=0:a=1"
        else:
            join = f"concat=n=2:v=1:a=0,fps={fps}"
            mix = "concat=n=2:v=0:a=1"
        filters.append(f"{video}[v{i}]{join},settb={1/fps},setpts=N[jv{i}]")
        filters.append(f"{audio}[a{i}]{mix},asetpts=N/SR/TB[ja{i}]")
        video, audio = f"[jv{i}]", f"[ja{i}]"
    return ";".join(filters), video, audio


def _check_cancel(is_canceled):
    if is_canceled and is_canceled():
        raise InterruptedError("Video sequence canceled")


def render_sequence(main_path, output_path, parts, *, boundary=None, video_quality="medium",
                    audio_quality=None, strip_source_metadata=False, on_progress=None,
                    source_path=None, dub_path=None, subtitle_path=None, is_canceled=None,
                    canvas=None, preview=False, scene_boundary=None, video_time_warps=None):
    """Render all parts, or only the two sides of a zero-based preview boundary."""
    _check_cancel(is_canceled)
    main_info = _probe(main_path)
    video = main_info[0]
    fps = video_frame_rate(video)
    clips, specs, main_index, boundary = _compile_parts(
        parts, main_path, main_info, fps, source_path, dub_path, subtitle_path, boundary, scene_boundary,
        video_time_warps)
    timing = plan_timing([c.frames for c in clips], specs, fps)
    if boundary is not None:
        clips, specs = _preview_pair(clips, specs, timing, boundary, fps)
        timing = plan_timing([c.frames for c in clips], specs, fps)

    ffmpeg = _ffmpeg_path()
    cmd = [ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error", "-y"]
    dub_inputs = []
    for i, clip in enumerate(clips):
        start, duration = clip.start, float(clip.frames / fps)
        if clip.warps:
            # Slice after preview trimming, keeping dub and captions on the output clock.
            start, duration, local = TimeWarpService.slice_time_warps_for_window(
                clip.warps, clip.start, duration)
            clip = replace(clip, media_duration=duration, local_warps=tuple(local))
            clips[i] = clip
        seek = []
        if clip.image:
            seek.extend(["-loop", "1", "-framerate", str(fps)])
        elif start:
            seek.extend(["-ss", f"{start:.9f}"])
        seek.extend(["-t", f"{max(duration, float(1/fps)):.9f}", "-i"])
        cmd.extend([*seek, clip.path])
        if clip.dub:
            clips[i] = replace(clip, audio_index=len(clips) + len(dub_inputs))
            dub_inputs.append(["-ss", f"{clip.start:.9f}", "-t", f"{float(clip.frames / fps):.9f}", "-i", clip.dub])
    for extra in dub_inputs:
        cmd.extend(extra)
    width, height = canvas or (video["width"], video["height"])
    if min(width, height) <= 0 or width % 2 or height % 2:
        raise ValueError("Canvas dimensions must be positive even numbers")
    graph, v, a = _graph(clips, specs, timing, fps, width, height)
    fast = preview or boundary is not None
    metadata = -1 if strip_source_metadata or fast else main_index
    cmd.extend(["-filter_complex", graph, "-map", v, "-map", a,
                *_preferred_h264_encoder_args(ffmpeg, fast=fast, video_quality=video_quality),
                *audio_encoding_args(audio_quality), "-map_metadata", str(metadata),
                "-map_chapters", "-1", *_faststart_args()])
    # Keep the previous export intact if a source disappears or the encoder fails.
    output = Path(output_path)
    with TemporaryDirectory(dir=output.parent, prefix="capcap-join-") as folder, cancelable_encoding(is_canceled):
        target = Path(folder) / output.name
        cmd.append(str(target))
        seconds = float(timing.total_frames / fps)
        try:
            _run_ffmpeg_command_with_progress(cmd, seconds, on_progress)
        except subprocess.CalledProcessError:
            _check_cancel(is_canceled)
            if "libx264" in cmd:
                raise
            retry = cpu_fallback_command(cmd, fast=fast, video_quality=video_quality)
            _check_cancel(is_canceled)
            _run_ffmpeg_command_with_progress(retry, seconds, on_progress)
        _check_cancel(is_canceled)
        os.replace(target, output)
    return timing
