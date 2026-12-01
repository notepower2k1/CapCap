"""Read-only, advisory checks over an immutable editor/export snapshot."""
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil

VERSION = 1
GROUPS = ("subtitles", "voice", "layers", "resources")
DEFAULT_LIMITS = dict(min_duration=.6, max_cps=20., max_cjk_cps=12., max_line_chars=52,
                      max_lines=2, overlap=.05, voice_overflow=.15, voice_speed=1.5,
                      min_free_bytes=512 * 1024 * 1024)


def fingerprint(snapshot):
    data = {key: value for key, value in snapshot.items() if key not in {"fonts", "bounds"}}
    return hashlib.sha256(json.dumps(data, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()


def cue_key(row):
    return hashlib.sha256(json.dumps([row.get("start"), row.get("end"), row.get("text", "")],
                                    ensure_ascii=False, default=str).encode()).hexdigest()[:20]


def _number(value, default=0.):
    try:
        value = float(value)
        return value if math.isfinite(value) else default
    except (TypeError, ValueError):
        return default


def evaluate(snapshot, *, progress=lambda *args: None, canceled=lambda: False):
    """Return findings, never repair inputs or make an export decision."""
    issues = []
    limits = dict(DEFAULT_LIMITS, **snapshot.get("limits", {}))
    duration = _number(snapshot.get("duration"))
    root = Path(snapshot.get("root") or ".")

    def check():
        if canceled():
            raise InterruptedError("canceled")

    def add(group, code, title, detail, target=None, **params):
        issues.append(dict(category=group, code=code, title=title, detail=detail,
                           params=params, target=target or {}))

    def tick(group, done, total):
        check()
        progress(group, done, max(1, total))

    def target_for(row, role, index):
        return dict(kind=role, index=index, key=cue_key(row), start=_number(row.get("start")))

    tracks = []
    if snapshot.get("primary_visible"):
        tracks.append(("primary", snapshot.get("primary", [])))
    if snapshot.get("secondary_visible"):
        tracks.append(("secondary", snapshot.get("secondary", [])))
    total = sum(len(rows) for _, rows in tracks) or 1
    done = 0
    for role, rows in tracks:
        if not rows:
            add("subtitles", "empty_track", "Subtitle track is empty",
                "Create or import subtitles for this visible track.", dict(kind=role))
        intervals = []
        language = snapshot.get("secondary_language" if role == "secondary" else "language", "")
        cps_limit = limits["max_cjk_cps"] if str(language).split("-")[0] in {"zh", "ja", "ko"} else limits["max_cps"]
        for index, row in enumerate(rows):
            check()
            target = target_for(row, role, index)
            start, end = _number(row.get("start"), -1), _number(row.get("end"), -1)
            text = str(row.get("text", "")).strip()
            if start < 0 or end <= start:
                add("subtitles", "invalid_timing", "Subtitle timing is invalid",
                    "The start must be non-negative and the end must be after the start.", target)
            else:
                intervals.append((start, end, target))
                if duration and end > duration + .05:
                    add("subtitles", "past_end", "Subtitle extends beyond the timeline",
                        "Ends at {end:.2f}s; the current timeline ends at {duration:.2f}s.", target, end=end, duration=duration)
                if end - start < limits["min_duration"]:
                    add("subtitles", "short_cue", "Subtitle appears briefly",
                        "Visible for {seconds:.2f}s; review whether it can be read in time.", target, seconds=end-start)
                speed = len(re.sub(r"\s", "", text)) / (end-start)
                if speed > cps_limit:
                    add("subtitles", "read_speed", "Reading speed is high",
                        "About {speed:.1f} characters/s; the suggested threshold is {limit:g}.", target, speed=speed, limit=cps_limit)
            if not text:
                add("subtitles", "empty_text", "Subtitle text is empty", "Review this cue's content.", target)
            if any(len(line) > limits["max_line_chars"] for line in text.splitlines()) or len(text.splitlines()) > limits["max_lines"]:
                add("subtitles", "long_text", "Subtitle text may be too long",
                    "More than {chars} characters on a line or {lines} explicit lines. Actual wrapping depends on the font and canvas.",
                    target, chars=limits["max_line_chars"], lines=limits["max_lines"])
            done += 1
            if done % max(1, total//100) == 0:
                tick("subtitles", done, total)
        previous_end = -1.
        for start, end, target in sorted(intervals, key=lambda item: item[:2]):
            if previous_end - start > limits["overlap"]:
                add("subtitles", "overlap", "Subtitles overlap on the same track",
                    "Overlap of about {seconds:.2f}s. This can be intentional.", target, seconds=min(end, previous_end)-start)
            previous_end = max(previous_end, end)
    tick("subtitles", total, total)

    rows = snapshot.get("primary", []) if snapshot.get("tts_enabled") else []
    for index, row in enumerate(rows):
        check()
        target = target_for(row, "primary", index)
        if row.get("_tts_dirty"):
            add("voice", "stale_voice", "Voice may be out of date",
                "The dialogue changed after voice generation. Listen again or regenerate this cue.", target)
        speed = _number(row.get("voice_speed"), 1)
        if speed > limits["voice_speed"]:
            add("voice", "fast_voice", "Voice playback speed is high",
                "Playback speed is {speed:.2f}x; listen to the result before exporting.", target, speed=speed)
        end = max(_number(row.get("end")), _number(row.get("tts_group_end")))
        audio_end = _number(row.get("_audio_end"))
        if not snapshot.get("voice_timeline_priority") and audio_end - end > limits["voice_overflow"]:
            add("voice", "voice_overflow", "Voice extends beyond its time slot",
                "Voice extends about {seconds:.2f}s beyond the cue or voice group.", target, seconds=audio_end-end)
        if not row.get("_wav_path") and not snapshot.get("voice_file"):
            add("voice", "missing_voice", "Voice audio is missing",
                "No generated cue audio or complete voice track is available.", target)
        if snapshot.get("speaker_voices") and not row.get("speaker"):
            add("voice", "unassigned_speaker", "Speaker has not been assigned",
                "Speaker-specific voices are enabled; review this cue's speaker.", target)
        if index % max(1, len(rows)//100) == 0:
            tick("voice", index+1, len(rows))
    tick("voice", len(rows), len(rows))

    fonts = {str(font).casefold() for font in snapshot.get("fonts", [])}
    for index, layer in enumerate(snapshot.get("layers", [])):
        check()
        target = dict(kind="layer", id=layer["id"], name=layer.get("name", ""), start=_number(layer.get("start")))
        start, end = _number(layer.get("start"), -1), _number(layer.get("end"), -1)
        if start < 0 or end <= start:
            add("layers", "invalid_layer_timing", "Layer timing needs review",
                "The layer has no valid start/end interval.", target)
        if duration and start >= duration:
            add("layers", "unused_layer", "Layer starts after the timeline ends",
                "This layer may not appear in the exported video.", target)
        bounds = snapshot.get("bounds", {}).get(layer["id"])
        if bounds and not (layer.get("transform") or {}).get("keyframes"):
            x, y, w, h = bounds
            cw, ch = snapshot["canvas"]
            if x+w <= 0 or y+h <= 0 or x >= cw or y >= ch:
                add("layers", "off_canvas", "Layer is outside the output canvas",
                    "The layer's bounds do not intersect the output canvas, including its letterbox areas.", target)
        if layer.get("type") == "text" and not str(layer.get("text", "")).strip():
            add("layers", "empty_layer", "Text layer is empty", "Enter text or remove the unused layer.", target)
        if layer.get("type") == "text" and fonts and str(layer.get("font_name", "Arial")).casefold() not in fonts:
            add("layers", "font_fallback", "Layer font is unavailable",
                "The font {font} is unavailable. Preview/export may use a replacement font.", target, font=layer.get("font_name", "Arial"))
        tick("layers", index+1, len(snapshot.get("layers", [])))
    for role, style in snapshot.get("styles", {}).items():
        if (role == "primary" and not snapshot.get("primary_visible")) or (role == "secondary" and not snapshot.get("secondary_visible")):
            continue
        font = str(style.get("font", ""))
        if fonts and font and font.casefold() not in fonts:
            add("layers", "font_fallback", "Subtitle font is unavailable",
                "The font {font} is unavailable. Preview/export may use a replacement font.", dict(kind=role), font=font)
    tick("layers", 1, 1)

    files = [(snapshot.get("video", ""), "Source video", {})]
    for layer in snapshot.get("layers", []):
        source = layer.get("source")
        if source:
            files.append((source, layer.get("name") or "Layer", dict(kind="layer", id=layer["id"], start=_number(layer.get("start")))))
    if snapshot.get("voice_file") and (snapshot.get("tts_enabled") or snapshot.get("external_voice_enabled")):
        files.append((snapshot["voice_file"], "Voice audio", {}))
    if snapshot.get("tts_enabled"):
        files += [(row["_wav_path"], "Voice audio", target_for(row, "primary", i)) for i, row in enumerate(rows) if row.get("_wav_path")]
    checked = set()
    for index, (value, name, target) in enumerate(files):
        check()
        path = Path(value) if value else None
        if path is not None and not path.is_absolute():
            path = root / path
        if path not in checked:
            checked.add(path)
            try:
                if path is None:
                    raise FileNotFoundError("No file selected")
                with path.open("rb") as handle:
                    if not handle.read(1):
                        raise OSError("Empty file")
            except OSError:
                add("resources", "missing_file", "A media file cannot be read",
                    "{name}: {path}", target, name=name, path=str(path or ""))
        tick("resources", index+1, len(files))
    output = snapshot.get("output_dir")
    if output:
        destination = Path(output)
        while not destination.exists() and destination.parent != destination:
            destination = destination.parent
        if not destination.is_dir() or not os.access(destination, os.W_OK):
            add("resources", "output_access", "Output folder may not be writable",
                "Review the output folder: {path}", path=str(output))
        try:
            free = shutil.disk_usage(destination).free
            if free < limits["min_free_bytes"]:
                add("resources", "disk_space", "Free disk space is low",
                    "About {mb:.0f} MB is available. Required space depends on export settings.", mb=free/1024/1024)
        except OSError:
            pass
    check()
    progress("resources", 1, 1)
    return dict(version=VERSION, signature=fingerprint(snapshot), created_at=datetime.now(timezone.utc).isoformat(),
                issues=issues, counts={group: sum(issue["category"] == group for issue in issues) for group in GROUPS},
                limits=limits)
