"""Prepare edited V1 and A1 media on the original, unwarped project clock."""
from __future__ import annotations

import hashlib
import json
import math
import subprocess
import tempfile
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from uuid import uuid4


@dataclass(frozen=True)
class SourcePart:
    start: float
    end: float
    source_start: float | None
    speed: float = 1.0


def source_parts(plan, track, *, merge=True):
    """Return a continuous clock of source ranges and gaps for one track."""
    duration = float(plan.get("duration", 0))
    if not math.isfinite(duration) or duration <= 0:
        raise ValueError("Invalid source timeline duration")
    if track not in plan:
        return [SourcePart(0, duration, 0)]
    ranges = []
    cursor = 0.0
    for clip in sorted(plan[track], key=lambda clip: clip["start"]):
        start, end, source = (float(clip[field]) for field in ("start", "end", "source_start"))
        speed = float(clip.get("speed", 1.0))
        if not all(math.isfinite(value) for value in (start, end, source, speed)) or source < 0 or speed <= 0:
            raise ValueError("Invalid source clip range")
        left, right = max(cursor, start), min(duration, end)
        if right <= left + 1e-7:
            continue
        if left > cursor + 1e-7:
            ranges.append(SourcePart(cursor, left, None))
        source += (left - start) * speed
        previous = ranges[-1] if ranges else None
        if (merge and previous and previous.source_start is not None and abs(previous.end - left) < 1e-7
                and abs(previous.speed - speed) < 1e-7
                and abs(previous.source_start + (previous.end - previous.start) * speed - source) < 1e-7):
            ranges[-1] = SourcePart(previous.start, right, previous.source_start, speed)
        else:
            ranges.append(SourcePart(left, right, source, speed))
        cursor = right
    if cursor < duration - 1e-7:
        ranges.append(SourcePart(cursor, duration, None))
    return ranges


def _edited_parts(plan, track):
    if track not in (plan or {}):
        return []
    parts = source_parts(plan, track)
    if (len(parts) == 1 and parts[0].source_start == 0 and abs(parts[0].start) < 1e-7
            and abs(parts[0].end - float(plan["duration"])) < 1e-7 and parts[0].speed == 1):
        return []
    return parts


def has_source_edits(plan, track):
    return bool(_edited_parts(plan, track))


def warped_source_parts(parts, clock_parts):
    """Yield source/timeline mappings after applying the global Fit Voice clock.

    Each result is (source, start, duration, speed, freeze). A None source
    represents a gap, including freezes whose anchor lands inside a gap.
    """
    for media, target, duration, speed, freeze in clock_parts:
        if freeze:
            anchor = min(media, max(0.0, parts[-1].end - 1e-7))
            for clip in parts:
                if clip.start <= anchor < clip.end:
                    source = None if clip.source_start is None else clip.source_start + (anchor - clip.start) * clip.speed
                    yield source, target, duration, 1.0, True
                    break
            continue
        right = media + duration * speed
        for clip in parts:
            left, end = max(media, clip.start), min(right, clip.end)
            if end <= left + 1e-7:
                continue
            source = None if clip.source_start is None else clip.source_start + (left - clip.start) * clip.speed
            yield source, target + (left - media) / speed, (end - left) / speed, clip.speed * speed, False


def video_gaps(plan, warps=None):
    if "video" not in (plan or {}):
        return []
    parts = source_parts(plan, "video")
    if not warps:
        return [(part.start, part.end) for part in parts if part.source_start is None]
    from app.services.time_warp_service import TimeWarpService

    clock = TimeWarpService.build_video_parts(float(plan["duration"]), warps)
    gaps = []
    for source, start, duration, _, _ in warped_source_parts(parts, clock):
        if source is None:
            if gaps and abs(gaps[-1][1] - start) < 1e-7:
                gaps[-1] = (gaps[-1][0], start + duration)
            else:
                gaps.append((start, start + duration))
    return gaps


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


def _binary(name):
    from runtime_paths import bin_path

    path = bin_path("ffmpeg", f"{name}.exe")
    return path if Path(path).is_file() else name


def _run(args):
    from video_processor import _run_ffmpeg_command_with_progress

    try:
        return _run_ffmpeg_command_with_progress(args).stdout
    except subprocess.CalledProcessError as error:
        raise RuntimeError((error.stderr or "Source media preparation failed").strip()) from error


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


def _ffmpeg():
    return [_binary("ffmpeg"), "-nostdin", "-v", "error", "-y"]


def _assemble(parts, output, units_per_second, make_segment, metadata_source=None):
    if output.is_file():
        return str(output)
    with tempfile.TemporaryDirectory(prefix=".source-", dir=output.parent) as directory:
        directory = Path(directory)
        entries = []
        for part in parts:
            count = round(part.end * units_per_second) - round(part.start * units_per_second)
            if count <= 0:
                continue
            filename = f"part_{len(entries)}{output.suffix}"
            make_segment(part, count, directory / filename)
            entries.append(f"file {filename}\nduration {count / units_per_second:.9f}\n")
        if not entries:
            filename = f"part_0{output.suffix}"
            make_segment(parts[0], 1, directory / filename)
            entries.append(f"file {filename}\n")
        manifest = directory / "parts.txt"
        manifest.write_text("".join(entries), encoding="ascii")
        staged = directory / output.name
        command = [*_ffmpeg(), "-f", "concat", "-safe", "1", "-i", str(manifest)]
        if metadata_source:
            command += ["-i", str(metadata_source), "-map", "0:v:0", "-map_metadata", "1", "-map_chapters", "1"]
        _run([*command, "-c", "copy", str(staged)])
        _publish(staged, output)
    return str(output)


def _publish(staged, output):
    try:
        staged.replace(output)
    except PermissionError:
        if not output.is_file():
            raise


def edited_video(path, plan, cache_dir, *, threads: int | None = None):
    """Return a cached video-only render when V1 changes its source mapping."""
    parts = _edited_parts(plan, "video")
    if not parts:
        return path
    output = _cache_file(cache_dir, "video", ".mp4", (_signature(path), parts))
    if output.is_file():
        return str(output)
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

    def make_segment(part, count, target):
        if part.source_start is None:
            input_args = ["-f", "lavfi", "-i", f"color=black:s={width}x{height}:r={fps}"]
            filters = f"setsar={sar.replace(':', '/')}"
            if info.get("color_range") == "pc":
                filters = f"scale=in_range=tv:out_range=pc,{filters}"
        else:
            input_args = ["-ss", f"{part.source_start:.9f}", "-i", str(path)]
            filters = (f"setpts=(PTS-STARTPTS)/{part.speed:.12g},fps={fps},"
                       f"pad={width}:{height}:0:0,setsar={sar.replace(':', '/')},tpad=stop=-1:stop_mode=clone")
        thread_args = ["-threads", str(max(1, int(threads)))] if threads else []
        _run([*_ffmpeg(), *input_args, "-map", "0:v:0", "-vf", filters, "-frames:v", str(count),
              "-an", *thread_args, "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-pix_fmt", "yuv420p",
              *color_args, str(target)])

    return _assemble(parts, output, fps, make_segment, metadata_source=path)


def edited_audio(path, plan, cache_dir):
    """Return the A1-only source with silence wherever an A1 clip is absent."""
    parts = _edited_parts(plan, "audio")
    if not parts or not path:
        return path
    output = _cache_file(cache_dir, "audio", ".wav", (_signature(path), parts))
    if output.is_file():
        return str(output)
    info = _stream(path, "a:0")
    if not info:
        return ""
    rate = int(info["sample_rate"])
    channels = int(info["channels"])
    layout = info.get("channel_layout") or f"{channels}c"

    def make_segment(part, count, target):
        if part.source_start is None:
            input_args = ["-f", "lavfi", "-i", f"anullsrc=r={rate}:cl={layout}"]
            filters = f"atrim=end_sample={count}"
        else:
            from app.services.time_warp_service import TimeWarpService

            input_args = ["-ss", f"{part.source_start:.9f}", "-i", str(path)]
            tempo = TimeWarpService._format_atempo_chain(part.speed) + "," if part.speed != 1 else ""
            filters = f"{tempo}apad=whole_len={count},atrim=end_sample={count}"
        _run([*_ffmpeg(), *input_args, "-map", "0:a:0", "-af", filters, "-ac", str(channels),
              "-c:a", "pcm_s16le", str(target)])

    return _assemble(parts, output, rate, make_segment)


def prepared_source(path, plan, cache_dir, *, include_audio=True, threads: int | None = None):
    """Provide an FFmpeg-ready source containing the edited video and A1."""
    video = edited_video(path, plan, cache_dir, threads=threads)
    if not include_audio:
        return video
    audio = edited_audio(path, plan, cache_dir)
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
    try:
        _run([*command, *mapping, "-map_metadata", source_index, "-map_chapters", source_index, "-c", "copy", str(staged)])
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
    if any(abs(part.speed - 1.0) > 1e-6 for part in parts):
        return ""
    filler = None
    if any(part.source_start is None for part in parts):
        filler = ensure_black_filler(path, cache_dir)
        if not filler:
            return ""
    src_enc = _edl_encode(path)
    filler_enc = _edl_encode(filler) if filler else ""
    entries = []
    for part in parts:
        dur = part.end - part.start
        if dur <= 1e-6:
            continue
        if part.source_start is None:
            remaining = dur
            while remaining > 1e-6:
                chunk = min(1.0, remaining)
                entries.append(f"{filler_enc},0,{chunk:.6f}")
                remaining -= chunk
        else:
            entries.append(f"{src_enc},{part.source_start:.6f},{dur:.6f}")
    if not entries:
        return ""
    return "edl://!no_chapters;" + ";".join(entries)
