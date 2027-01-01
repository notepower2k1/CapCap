"""Prepare edited V1 and A1 media on the original, unwarped project clock."""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
import copy
import hashlib
import json
import math
import subprocess
import tempfile
from fractions import Fraction
from pathlib import Path
from uuid import uuid4

try:
    from h264_encoding import (
        HARDWARE_ENCODERS,
        encoder_args,
        is_hardware_command,
        selected_encoder_name,
    )
except ImportError:
    from app.h264_encoding import (
        HARDWARE_ENCODERS,
        encoder_args,
        is_hardware_command,
        selected_encoder_name,
    )

from app.services.media_sources import PRIMARY_SOURCE_ID, resolve_source_path
from app.services.render_plan import (
    PLAN_EPS,
    SourcePart,
    edited_parts as _edited_parts,
    has_source_edits,
    source_parts,
    video_gaps,
    warped_source_parts,
)


def window_video_filters(state, start, duration):
    """Rebase timeline filter intervals onto a clip whose PTS starts at zero."""
    end = start + duration
    state = dict(state or {})
    gaps = state.get("video_gaps")
    if gaps:
        state["video_gaps"] = [(max(left, start) - start, min(right, end) - start)
                               for left, right in gaps if left < end and right > start]
    layout = state.get("video_layout")
    if layout and layout.get("_background_layers"):
        state["video_layout"] = dict(layout, _background_layers=[
            dict(layer, start=max(layer["start"], start) - start, end=min(layer["end"], end) - start)
            for layer in layout["_background_layers"] if layer["start"] < end and layer["end"] > start
        ])
    return state


def _transition_bounds(transition):
    if not isinstance(transition, dict):
        return None
    if transition.get("start") is not None and transition.get("end") is not None:
        try:
            return float(transition["start"]), float(transition["end"])
        except (TypeError, ValueError):
            return None
    if transition.get("start") is not None and transition.get("duration") is not None:
        try:
            start = float(transition["start"])
            return start, start + float(transition["duration"])
        except (TypeError, ValueError):
            return None
    anchor = None
    for key in ("time", "at", "position"):
        if transition.get(key) is not None:
            anchor = transition.get(key)
            break
    if anchor is None or transition.get("duration") is None:
        return None
    try:
        start = float(anchor)
        return start, start + float(transition["duration"])
    except (TypeError, ValueError):
        return None


def slice_source_plan(plan: dict, window_start: float, window_duration: float) -> dict:
    """Return a plan rebased to a timeline window, or {} when unsafe."""
    if not isinstance(plan, dict) or not plan:
        return {}
    try:
        window_duration = float(window_duration or 0.0)
    except (TypeError, ValueError):
        return {}
    if not math.isfinite(window_duration) or window_duration <= PLAN_EPS:
        return {}
    try:
        window_start = max(0.0, float(window_start or 0.0))
    except (TypeError, ValueError):
        return {}
    if not math.isfinite(window_start):
        return {}
    ws = window_start
    wd = window_duration
    we = ws + wd

    raw_transitions = plan.get("transitions")
    sliced_transitions = []
    if isinstance(raw_transitions, (list, tuple)):
        for transition in raw_transitions:
            bounds = _transition_bounds(transition)
            if bounds is None:
                continue
            t_start, t_end = bounds
            if not (math.isfinite(t_start) and math.isfinite(t_end)):
                continue
            if t_start < ws < t_end or t_start < we < t_end:
                return {}
            if t_end <= ws or t_start >= we:
                continue
            if t_start < ws or t_end > we:
                return {}
            shifted = copy.deepcopy(transition)
            if shifted.get("start") is not None:
                try:
                    shifted["start"] = float(shifted["start"]) - ws
                    if shifted.get("end") is not None:
                        shifted["end"] = float(shifted["end"]) - ws
                except (TypeError, ValueError):
                    continue
            else:
                for key in ("time", "at", "position"):
                    if shifted.get(key) is not None:
                        try:
                            shifted[key] = float(shifted[key]) - ws
                        except (TypeError, ValueError):
                            pass
                        break
            sliced_transitions.append(shifted)

    result = {"duration": wd}
    for track in ("video", "audio"):
        sliced_clips = []
        for clip in plan.get(track) or []:
            if not isinstance(clip, dict):
                continue
            try:
                clip_start = float(clip.get("start", 0.0))
                clip_end = float(clip.get("end", 0.0))
            except (TypeError, ValueError):
                continue
            if not (math.isfinite(clip_start) and math.isfinite(clip_end)):
                continue
            ov_s = max(clip_start, ws)
            ov_e = min(clip_end, we)
            if ov_e - ov_s <= PLAN_EPS:
                continue
            new_clip = copy.deepcopy(clip)
            new_clip["start"] = ov_s - ws
            new_clip["end"] = ov_e - ws
            if clip.get("source_start") is not None and not clip.get("freeze"):
                try:
                    speed = float(clip.get("speed", 1.0) or 1.0)
                    new_clip["source_start"] = (
                        float(clip["source_start"]) + (ov_s - clip_start) * speed
                    )
                except (TypeError, ValueError):
                    pass
            sliced_clips.append(new_clip)
        result[track] = sliced_clips
    if isinstance(raw_transitions, (list, tuple)):
        result["transitions"] = sliced_transitions
    sources = plan.get("sources")
    if isinstance(sources, dict):
        result["sources"] = copy.deepcopy(sources)
    return result


def _binary(name):
    from runtime_paths import bin_path

    path = bin_path("ffmpeg", f"{name}.exe")
    return path if Path(path).is_file() else name


_low_priority_var = ContextVar("source_render_low_priority", default=False)


def _run(args, *, low_priority: bool = False):
    from video_processor import _run_ffmpeg_command_with_progress

    effective = bool(low_priority or _low_priority_var.get())
    try:
        if effective:
            return _run_ffmpeg_command_with_progress(args, low_priority=True).stdout
        return _run_ffmpeg_command_with_progress(args).stdout
    except subprocess.CalledProcessError as error:
        raise RuntimeError((error.stderr or "Source media preparation failed").strip()) from error


def _call_run(args, low_priority=False):
    if not low_priority:
        return _run(args)
    token = _low_priority_var.set(True)
    try:
        return _run(args)
    finally:
        _low_priority_var.reset(token)


def _stream(path, selector):
    from video_processor import _text_subprocess_run_kwargs, raise_if_encoding_canceled

    raise_if_encoding_canceled()
    command = [_binary("ffprobe"), "-v", "error", "-select_streams", selector,
               "-show_streams", "-of", "json", str(path)]
    try:
        result = subprocess.run(command, capture_output=True, check=True, timeout=15, **_text_subprocess_run_kwargs())
    except subprocess.SubprocessError as error:
        raise RuntimeError(f"Could not inspect source media: {Path(path).name}") from error
    return next(iter(json.loads(result.stdout)["streams"]), None)


def _cache_file(cache_dir, kind, suffix, signature):
    digest = hashlib.sha256(repr((1, kind, signature)).encode("utf-8")).hexdigest()[:20]
    directory = Path(cache_dir)
    directory.mkdir(parents=True, exist_ok=True)
    return directory / f"source_{kind}_{digest}{suffix}"


def _signature(path):
    path = Path(path).resolve()
    stat = path.stat()
    return str(path), stat.st_size, stat.st_mtime_ns


def _resolve_part_source(part: SourcePart, default_path: str, plan: dict) -> str:
    resolved = resolve_source_path(part.source_id, plan.get("sources"), default_path)
    if not resolved or not Path(resolved).is_file():
        raise FileNotFoundError(f"Missing media source '{part.source_id}': {resolved}")
    return resolved


def _clip_transform_filters(transform_tuple, width, height) -> list[str]:
    if not transform_tuple:
        return []
    cfg = dict(transform_tuple)
    filters = []
    if cfg.get("flip_h"):
        filters.append("hflip")
    if cfg.get("flip_v"):
        filters.append("vflip")
    sx = float(cfg.get("scale_x", 1.0))
    sy = float(cfg.get("scale_y", 1.0))
    if abs(sx - 1.0) > 1e-4 or abs(sy - 1.0) > 1e-4:
        tw = max(2, int(round(width * sx)) // 2 * 2)
        th = max(2, int(round(height * sy)) // 2 * 2)
        filters.append(f"scale={tw}:{th}")
        filters.append(
            f"pad=max(iw\\,{width}):max(ih\\,{height}):(ow-iw)/2:(oh-ih)/2:black,"
            f"crop={width}:{height}:(iw-{width})/2:(ih-{height})/2"
        )
    rot = float(cfg.get("rotation", 0.0))
    if abs(rot) > 1e-4:
        filters.append(f"rotate={math.radians(rot):.8f}:ow=iw:oh=ih:fillcolor=black")
    ox = int(round(float(cfg.get("x", 0.0))))
    oy = int(round(float(cfg.get("y", 0.0))))
    if ox != 0 or oy != 0:
        ax, ay = abs(ox), abs(oy)
        pw, ph = width + 2 * ax, height + 2 * ay
        filters.append(
            f"pad={pw}:{ph}:(ow-iw)/2+{ox}:(oh-ih)/2+{oy}:black,"
            f"crop={width}:{height}:{ax}:{ay}"
        )
    return filters


def _ffmpeg():
    return [_binary("ffmpeg"), "-nostdin", "-v", "error", "-y"]


def _assemble(
    parts,
    output,
    units_per_second,
    make_segment,
    metadata_source=None,
    *,
    segment_key=None,
    segment_kind=None,
    segment_cache=None,
    threads=None,
    low_priority=False,
):
    if output.is_file():
        return str(output)
    cache = None
    if segment_key is not None and segment_kind:
        from app.services.source_segment_cache import SourceSegmentCache

        cache = segment_cache if segment_cache is not None else SourceSegmentCache(output.parent)

    def prepare_segment(part, count, target):
        if cache is None:
            make_segment(part, count, target)
            return
        key = segment_key(part, count)
        if cache.materialize(segment_kind, output.suffix, key, target):
            return
        make_segment(part, count, target)
        cache.store(segment_kind, output.suffix, key, target)

    try:
        with tempfile.TemporaryDirectory(prefix=".source-", dir=output.parent) as directory:
            directory = Path(directory)
            entries = []
            valid_parts = []
            seg_paths = []
            seg_durations = []
            for part in parts:
                count = round(part.end * units_per_second) - round(part.start * units_per_second)
                if count <= 0:
                    continue
                filename = f"part_{len(entries)}{output.suffix}"
                target = directory / filename
                prepare_segment(part, count, target)
                valid_parts.append(part)
                seg_paths.append(str(target))
                seg_durations.append(count / units_per_second)
                entries.append(f"file {filename}\nduration {count / units_per_second:.9f}\n")
            if not entries:
                filename = f"part_0{output.suffix}"
                target = directory / filename
                prepare_segment(parts[0], 1, target)
                valid_parts = [parts[0]]
                seg_paths = [str(target)]
                seg_durations = [1 / units_per_second]
                entries.append(f"file {filename}\n")
            manifest = directory / "parts.txt"
            manifest.write_text("".join(entries), encoding="ascii")
            staged = directory / output.name
            has_transitions = (
                len(valid_parts) >= 2
                and any(part.transition is not None for part in valid_parts[:-1])
            )
            if has_transitions:
                from app.services.pip_and_transitions import apply_clip_transitions

                seg_transitions = [part.transition for part in valid_parts[:-1]]
                apply_clip_transitions(
                    seg_paths,
                    seg_durations,
                    seg_transitions,
                    staged,
                    audio=(output.suffix.lower() == ".wav"),
                    threads=threads,
                )
                _publish(staged, output)
            else:
                command = [*_ffmpeg(), "-f", "concat", "-safe", "1", "-i", str(manifest)]
                if metadata_source:
                    command += ["-i", str(metadata_source), "-map", "0:v:0", "-map_metadata", "1", "-map_chapters", "1"]
                _call_run([*command, "-c", "copy", str(staged)], low_priority=low_priority)
                _publish(staged, output)
    finally:
        if cache is not None:
            cache.prune()
    return str(output)


def _publish(staged, output):
    try:
        staged.replace(output)
    except PermissionError:
        if not output.is_file():
            raise


class _HardwareEncoderFallback(Exception):
    pass


def edited_video(path, plan, cache_dir, *, threads: int | None = None):
    """Return a cached video-only render when V1 changes its source mapping."""
    parts = _edited_parts(plan, "video")
    if not parts:
        return path
    source_sig = _signature(path)
    source_paths = {}
    source_sigs = {}
    for part in parts:
        if part.source_start is None:
            continue
        sid = part.source_id
        if sid in source_paths:
            continue
        clip_path = _resolve_part_source(part, path, plan)
        source_paths[sid] = clip_path
        source_sigs[sid] = _signature(clip_path)
    has_secondary = any(part.source_id != PRIMARY_SOURCE_ID for part in parts)
    cache_signature = (source_sig, parts)
    if has_secondary:
        cache_signature = (source_sig, parts, sorted(source_sigs.items()))
    output = _cache_file(cache_dir, "video", ".mp4", cache_signature)
    if output.is_file():
        return str(output)
    info, width, height, sar, fps, color_args = _video_spec(path)
    spec_cache = {path: (info, width, height, sar, fps, color_args)}

    def clip_spec(clip_path):
        if clip_path not in spec_cache:
            spec_cache[clip_path] = _video_spec(clip_path)
        return spec_cache[clip_path]

    def make_segment(part, count, target):
        if part.source_start is None:
            input_args = ["-f", "lavfi", "-i", f"color=black:s={width}x{height}:r={fps}"]
            filters = f"setsar={sar.replace(':', '/')}"
            if info.get("color_range") == "pc":
                filters = f"scale=in_range=tv:out_range=pc,{filters}"
        else:
            clip_path = source_paths[part.source_id]
            clip_info, clip_w, clip_h, clip_sar, _clip_fps, _ = clip_spec(clip_path)
            input_args = ["-ss", f"{part.source_start:.9f}", "-i", str(clip_path)]
            transform_filters = _clip_transform_filters(part.transform, width, height)
            transform_prefix = f"{','.join(transform_filters)}," if transform_filters else ""
            if part.freeze:
                filters = (f"trim=end_frame=1,setpts=PTS-STARTPTS,fps={fps},"
                           f"scale={width}:{height}:force_original_aspect_ratio=decrease,"
                           f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:black,"
                           f"{transform_prefix}setsar={sar.replace(':', '/')},tpad=stop=-1:stop_mode=clone")
            elif clip_path != path or (clip_w, clip_h, clip_sar) != (width, height, sar):
                filters = (f"setpts=(PTS-STARTPTS)/{part.speed:.12g},fps={fps},"
                           f"scale={width}:{height}:force_original_aspect_ratio=decrease,"
                           f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:black,"
                           f"{transform_prefix}setsar={sar.replace(':', '/')},tpad=stop=-1:stop_mode=clone")
            else:
                filters = (f"setpts=(PTS-STARTPTS)/{part.speed:.12g},fps={fps},"
                           f"pad={width}:{height}:0:0,{transform_prefix}setsar={sar.replace(':', '/')},"
                           f"tpad=stop=-1:stop_mode=clone")
        thread_args = ["-threads", str(max(1, int(threads)))] if threads else []
        cmd = [*_ffmpeg(), *input_args, "-map", "0:v:0", "-vf", filters, "-frames:v", str(count),
               "-an", *thread_args, *encoder_args(encoder_state["name"], fast=True),
               *color_args, str(target)]
        try:
            _call_run(cmd, low_priority=bool(threads))
        except RuntimeError:
            if encoder_state["name"] in HARDWARE_ENCODERS and is_hardware_command(cmd):
                encoder_state["name"] = "libx264"
                raise _HardwareEncoderFallback()
            raise
        encoder_state["built"] += 1

    def segment_key(part, count):
        from app.services.source_segment_cache import build_segment_key

        return build_segment_key(
            "video",
            f"v2-{encoder_state['name']}-fast",
            source_sigs.get(part.source_id, source_sig),
            part.source_start,
            part.speed,
            count,
            (width, height, sar, f"{fps.numerator}/{fps.denominator}",
             tuple(color_args), str(info.get("color_range") or ""),
             bool(part.freeze), part.transform),
        )

    encoder_state = {"name": selected_encoder_name(_ffmpeg()[0]), "built": 0}
    try:
        return _assemble(
            parts,
            output,
            fps,
            make_segment,
            metadata_source=path,
            segment_key=segment_key,
            segment_kind="video",
            threads=threads,
            low_priority=bool(threads),
        )
    except _HardwareEncoderFallback:
        encoder_state["name"] = "libx264"
        return _assemble(
            parts,
            output,
            fps,
            make_segment,
            metadata_source=path,
            segment_key=segment_key,
            segment_kind="video",
            threads=threads,
            low_priority=bool(threads),
        )


def edited_audio(path, plan, cache_dir):
    """Return the A1-only source with silence wherever an A1 clip is absent."""
    parts = _edited_parts(plan, "audio")
    if not parts:
        return path
    has_secondary = any(part.source_id != PRIMARY_SOURCE_ID for part in parts)
    if not path and not has_secondary:
        return path
    source_paths = {}
    source_sigs = {}
    for part in parts:
        if part.source_start is None:
            continue
        sid = part.source_id
        if sid in source_paths:
            continue
        clip_path = _resolve_part_source(part, path, plan)
        source_paths[sid] = clip_path
        source_sigs[sid] = _signature(clip_path)
    source_sig = _signature(path) if path and Path(path).is_file() else ("", 0, 0)
    cache_signature = (source_sig, parts)
    if has_secondary:
        cache_signature = (source_sig, parts, sorted(source_sigs.items()))
    audio_info_cache = {}

    def audio_info_for(clip_path):
        if clip_path not in audio_info_cache:
            audio_info_cache[clip_path] = _stream(clip_path, "a:0")
        return audio_info_cache[clip_path]

    canonical = audio_info_for(path) if path and Path(path).is_file() else None
    if not canonical:
        for part in parts:
            if part.source_start is None:
                continue
            clip_path = source_paths.get(part.source_id)
            if not clip_path:
                continue
            info = audio_info_for(clip_path)
            if info:
                canonical = info
                break
    if not canonical:
        return ""
    if len(parts) == 1:
        part = parts[0]
        if (part.source_start is not None
                and part.start <= PLAN_EPS
                and part.source_start <= PLAN_EPS
                and abs(part.speed - 1.0) <= PLAN_EPS
                and not part.freeze
                and not part.muted
                and abs(part.volume - 1.0) <= PLAN_EPS):
            clip_path = source_paths.get(part.source_id)
            if clip_path:
                clip_audio = audio_info_for(clip_path)
                if clip_audio:
                    try:
                        same_format = (
                            int(clip_audio.get("sample_rate") or 0) == int(canonical.get("sample_rate") or 0)
                            and int(clip_audio.get("channels") or 0) == int(canonical.get("channels") or 0)
                        )
                        clip_dur = float(clip_audio.get("duration") or 0.0)
                    except (TypeError, ValueError):
                        same_format = False
                        clip_dur = 0.0
                    if same_format and clip_dur > 0 and abs(part.end - clip_dur) <= 0.35:
                        return str(clip_path)
    output = _cache_file(cache_dir, "audio", ".wav", cache_signature)
    if output.is_file():
        return str(output)
    rate = int(canonical["sample_rate"])
    channels = int(canonical["channels"])
    layout = canonical.get("channel_layout") or f"{channels}c"

    def make_segment(part, count, target):
        silent = (part.source_start is None or part.freeze or part.muted
                  or part.volume <= 1e-4)
        clip_path = None
        if not silent:
            clip_path = source_paths[part.source_id]
            if not audio_info_for(clip_path):
                silent = True
        if silent:
            input_args = ["-f", "lavfi", "-i", f"anullsrc=r={rate}:cl={layout}"]
            filters = f"atrim=end_sample={count}"
        else:
            from app.services.time_warp_service import TimeWarpService

            input_args = ["-ss", f"{part.source_start:.9f}", "-i", str(clip_path)]
            tempo = TimeWarpService._format_atempo_chain(part.speed) + "," if part.speed != 1 else ""
            gain = f"volume={part.volume:.6g}," if abs(part.volume - 1.0) > PLAN_EPS else ""
            filters = (f"{gain}{tempo}aresample={rate},aformat=channel_layouts={layout},"
                       f"apad=whole_len={count},atrim=end_sample={count}")
        _run([*_ffmpeg(), *input_args, "-map", "0:a:0", "-af", filters, "-ac", str(channels),
              "-c:a", "pcm_s16le", str(target)])

    def segment_key(part, count):
        from app.services.source_segment_cache import build_segment_key

        if part.muted or part.freeze or part.volume <= 1e-4:
            sig = "silent"
        elif part.source_start is None:
            sig = source_sigs.get(part.source_id, source_sig)
        else:
            clip_path = source_paths[part.source_id]
            sig = source_sigs[part.source_id] if audio_info_for(clip_path) else "silent"
        return build_segment_key(
            "audio",
            "a1-pcm_s16le",
            sig,
            part.source_start,
            part.speed,
            count,
            (rate, channels, layout, round(part.volume, 6)),
        )

    return _assemble(
        parts,
        output,
        rate,
        make_segment,
        segment_key=segment_key,
        segment_kind="audio",
    )


def prepared_source(path, plan, cache_dir, *, include_audio=True, threads: int | None = None):
    """Provide an FFmpeg-ready source containing the edited video and A1."""
    video = edited_video(path, plan, cache_dir, threads=threads)
    if not include_audio:
        return video
    audio = edited_audio(path, plan, cache_dir)
    if video == audio:
        return str(video)
    if video == path and audio in (path, ""):
        return path
    output = _cache_file(cache_dir, "av", ".mkv", (_signature(path), video, audio))
    if output.is_file():
        return str(output)
    staged = output.with_name(f".{output.stem}.{uuid4().hex}{output.suffix}")
    command = [*_ffmpeg(), "-i", str(video)]
    mapping = ["-map", "0:v:0"]
    if audio:
        command += ["-i", str(audio)]
        mapping += ["-map", "1:a:0?"]
    if video != path:
        command += ["-i", str(path)]
        source_index = "2" if audio else "1"
    else:
        source_index = "0"
    codec_args = ["-c", "copy"]
    if audio and Path(audio).suffix.lower() == ".wav":
        try:
            if Path(audio).is_file() and Path(audio).stat().st_size > 100 * 1024 * 1024:
                codec_args = ["-c:v", "copy", "-c:a", "aac", "-b:a", "128k"]
        except OSError:
            pass
    try:
        _call_run([*command, *mapping, "-map_metadata", source_index, "-map_chapters", source_index,
                   *codec_args, str(staged)],
                  low_priority=bool(threads))
        _publish(staged, output)
    finally:
        staged.unlink(missing_ok=True)
    return str(output)


def _video_spec(path):
    info = _stream(path, "v:0")
    if not info:
        raise ValueError("Source has no video stream")
    width, height = int(info["width"]), int(info["height"])
    sar = str(info.get("sample_aspect_ratio", "1:1"))
    if sar in ("0:1", "N/A"):
        sar = "1:1"
    rotation = next((data.get("rotation", 0) for data in info.get("side_data_list", []) if "rotation" in data), 0)
    if abs(rotation) % 180 == 90:
        width, height = height, width
        sar = ":".join(reversed(sar.split(":")))
    width += width % 2
    height += height % 2
    try:
        fps = Fraction(info["avg_frame_rate"])
    except (KeyError, ValueError, ZeroDivisionError):
        fps = Fraction(30)
    if fps <= 0:
        fps = Fraction(30)
    color_args = []
    for field, option in (("color_space", "-colorspace"), ("color_primaries", "-color_primaries"),
                          ("color_transfer", "-color_trc"), ("color_range", "-color_range")):
        value = info.get(field)
        if value and value not in ("unknown", "reserved"):
            color_args += [option, value]
    return info, width, height, sar, fps, color_args


def ensure_black_filler(path, cache_dir):
    """Return a cached 1-second intra-only black MP4 matching the source video geometry/color."""
    info, width, height, sar, fps, color_args = _video_spec(path)
    output = _cache_file(cache_dir, "black", ".mp4", (width, height, sar, str(fps), tuple(color_args)))
    if output.is_file():
        return str(output)
    staged = output.with_name(f".{output.stem}.{uuid4().hex}{output.suffix}")
    filters = f"setsar={sar.replace(':', '/')}"
    if info.get("color_range") == "pc":
        filters = f"scale=in_range=tv:out_range=pc,{filters}"
    try:
        _run([*_ffmpeg(), "-f", "lavfi", "-i", f"color=black:s={width}x{height}:r={fps}:d=1",
              "-vf", filters, "-an", "-c:v", "libx264", "-preset", "ultrafast", "-g", "1",
              "-pix_fmt", "yuv420p", *color_args, str(staged)])
        _publish(staged, output)
    finally:
        staged.unlink(missing_ok=True)
    return str(output)


def _edl_encode(path):
    raw = str(path)
    return f"%{len(raw.encode('utf-8'))}%{raw}"


def build_mpv_edl(path, plan, cache_dir):
    """Build an instant zero-encode mpv EDL URI for edited V1 video, or '' if unneeded/unsupported."""
    parts = _edited_parts(plan, "video")
    if not parts:
        return ""
    if any(abs(part.speed - 1.0) > PLAN_EPS for part in parts):
        return ""
    if any(part.freeze or part.transform is not None or part.transition is not None for part in parts):
        return ""
    filler = None
    if any(part.source_start is None for part in parts):
        filler = ensure_black_filler(path, cache_dir)
        if not filler:
            return ""
    plan_sources = plan.get("sources") if isinstance(plan, dict) else None
    encoded_paths: dict[str, str] = {}
    filler_enc = _edl_encode(filler) if filler else ""
    entries = []
    for part in parts:
        dur = part.end - part.start
        if dur <= PLAN_EPS:
            continue
        if part.source_start is None:
            remaining = dur
            while remaining > PLAN_EPS:
                chunk = min(1.0, remaining)
                entries.append(f"{filler_enc},0,{chunk:.6f}")
                remaining -= chunk
        else:
            if part.source_id == PRIMARY_SOURCE_ID:
                clip_path = path
            else:
                clip_path = resolve_source_path(part.source_id, plan_sources, default_path="")
            if not clip_path:
                return ""
            encoded = encoded_paths.get(clip_path)
            if encoded is None:
                encoded = _edl_encode(clip_path)
                encoded_paths[clip_path] = encoded
            entries.append(f"{encoded},{part.source_start:.6f},{dur:.6f}")
    if not entries:
        return ""
    return "edl://!no_chapters;" + ";".join(entries)
