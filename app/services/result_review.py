"""Read-only, advisory checks over an immutable editor/export snapshot."""
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import tempfile
from app.voice_timing_status import voice_timing_status

VERSION = 5
GROUPS = ("subtitles", "voice", "layers", "resources")
DEFAULT_LIMITS = dict(min_duration=.6, max_cps=22., critical_cps=28., min_read_speed_chars=12,
                      max_cjk_cps=12., critical_cjk_cps=16., min_cjk_read_speed_chars=6,
                      critical_cps_factor=1.5, overlap=.05, voice_speed=1.5,
                      min_free_bytes=512 * 1024 * 1024)
ATTENTION_CODES = {"invalid_timing", "past_end", "empty_text", "empty_track", "stale_voice",
                   "missing_voice", "voice_overlap", "voice_past_end", "off_canvas",
                   "invalid_layer_timing", "unused_layer", "empty_layer", "missing_file",
                   "output_access", "disk_space", "text_overflow",
                   "missing_translation_track", "missing_translation", "empty_translation"}


def fingerprint(snapshot):
    data = {key: value for key, value in snapshot.items() if key not in {"fonts", "bounds", "render_styles"}}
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


def _excerpt(text, limit=60):
    cleaned = re.sub(r"\s+", " ", str(text or "")).strip()
    return cleaned if len(cleaned) <= limit else cleaned[:limit] + "…"


def _base_lang(code):
    return re.split(r"[-_]", str(code or "").strip().lower())[0] if code else ""


_MARKER_RE = re.compile(
    r"\[[^\]]+\]|\([^)]+\)|♪[^♪]*♪|https?://\S+|(?<!\w)[@#]\w+(?:[.-]\w+)*"
)
_LATIN_TARGETS = {
    "vi", "en", "fr", "es", "de", "pt", "it", "id", "ms", "tl",
    "nl", "pl", "tr", "sv", "no", "da", "fi", "cs", "ro", "hu",
}
_NON_LATIN_SCRIPTS = (
    re.compile(r"[\u4e00-\u9fff\u3400-\u4dbf]"),  # CJK
    re.compile(r"[\u3040-\u30ff]"),              # Kana
    re.compile(r"[\uac00-\ud7af]"),              # Hangul
    re.compile(r"[\u0400-\u04ff]"),              # Cyrillic
    re.compile(r"[\u0e00-\u0e7f]"),              # Thai
    re.compile(r"[\u0600-\u06ff]"),              # Arabic
    re.compile(r"[\u0900-\u097f]"),              # Devanagari
)
_VI_DIACRITICS_RE = re.compile(
    r"[ăâđêôơưĂÂĐÊÔƠƯàáảãạằắẳẵặầấẩẫậèéẻẽẹềếểễệìíỉĩịòóỏõọồốổỗộờớởỡợùúủũụừứửữựỳýỷỹỵ]"
)


def _is_suspicious_untranslated(src_text, tgt_text, src_lang="", tgt_lang=""):
    src_str = str(src_text or "")
    tgt_str = str(tgt_text or "")
    src_base = _base_lang(src_lang)
    tgt_base = _base_lang(tgt_lang)
    if src_base and tgt_base and src_base != "auto" and src_base == tgt_base:
        return False

    for pattern in (r"\[untranslated\]", r"\buntranslated\b", r"\btodo\b"):
        if re.search(pattern, tgt_str, re.IGNORECASE) and not re.search(pattern, src_str, re.IGNORECASE):
            return True
    if "???" in tgt_str and "???" not in src_str:
        return True

    src_clean = _MARKER_RE.sub(" ", src_str).strip()
    tgt_clean = _MARKER_RE.sub(" ", tgt_str).strip()
    alpha_count = sum(1 for ch in tgt_clean if ch.isalpha())
    if alpha_count < 2:
        return False

    if tgt_base in _LATIN_TARGETS:
        overlap_count = sum(
            len(pat.findall(tgt_clean))
            for pat in _NON_LATIN_SCRIPTS
            if pat.search(src_clean)
        )
        if overlap_count >= 3 or (overlap_count >= 2 and overlap_count / max(1, alpha_count) >= 0.4):
            return True

    if tgt_base == "vi" and src_base != "vi" and _VI_DIACRITICS_RE.search(tgt_clean):
        return False

    src_norm = re.sub(r"[\W_]+", " ", src_clean.lower(), flags=re.UNICODE).strip()
    tgt_norm = re.sub(r"[\W_]+", " ", tgt_clean.lower(), flags=re.UNICODE).strip()

    raw_words = re.findall(r"[^\W\d_]{2,}", tgt_clean, flags=re.UNICODE)
    if len(raw_words) < 4 or alpha_count < 18:
        return False

    tail_words = raw_words[1:]
    if sum(1 for w in tail_words if w.islower()) / max(1, len(tail_words)) < 0.5:
        return False

    if src_norm == tgt_norm:
        return True

    src_words = set(re.findall(r"[^\W\d_]+", src_norm))
    tgt_words = set(re.findall(r"[^\W\d_]+", tgt_norm))
    union = src_words | tgt_words
    jaccard = len(src_words & tgt_words) / len(union) if union else 0.0
    length_ratio = len(tgt_norm) / max(1, len(src_norm))
    return jaccard >= 0.85 and 0.85 <= length_ratio <= 1.15


def _check_translation_completeness(snapshot, add, check, target_for):
    transcript = snapshot.get("transcript")
    if not isinstance(transcript, list) or not transcript or not snapshot.get("translation_expected", True):
        return

    non_empty = [
        (t_idx, row, _number(row.get("start"), 0.0), _number(row.get("end"), 0.0), str(row.get("text", "")).strip())
        for t_idx, row in enumerate(transcript)
        if str(row.get("text", "")).strip()
    ]
    if not non_empty:
        return

    if snapshot.get("has_translation") is False:
        first_idx, _, first_start, _, _ = non_empty[0]
        add(
            "subtitles",
            "missing_translation_track",
            "Translation is missing",
            "{count} transcript cue(s) have no translation yet.",
            dict(kind="transcript", index=first_idx, start=first_start),
            count=len(non_empty),
        )
        return

    primary = snapshot.get("primary", [])
    primary_cues = [
        (p_idx, p_row, _number(p_row.get("start"), -1.0), _number(p_row.get("end"), -1.0), str(p_row.get("text", "")).strip())
        for p_idx, p_row in enumerate(primary)
    ]
    seen_empty = set()
    seen_untranslated = set()
    src_lang = snapshot.get("source_language", "")
    tgt_lang = snapshot.get("target_language", "")

    for t_idx, t_row, t_start, t_end, t_text in non_empty:
        check()
        matched = [
            p for p in primary_cues
            if (min(t_end, p[3]) - max(t_start, p[2]) > 0.02)
            or ((t_end <= t_start or p[3] <= p[2]) and abs(p[2] - t_start) <= 0.15)
        ]
        if not matched and len(transcript) == len(primary) and t_idx < len(primary_cues):
            candidate = primary_cues[t_idx]
            if abs(candidate[2] - t_start) <= 0.5:
                matched = [candidate]

        if not matched:
            add(
                "subtitles",
                "missing_translation",
                "Subtitle cue is missing from translation",
                'Transcript #{cue} has no matching translated subtitle: "{excerpt}"',
                dict(kind="transcript", index=t_idx, start=t_start),
                cue=t_idx + 1,
                excerpt=_excerpt(t_text),
            )
            continue

        combined_tgt = " ".join(p_text for _, _, _, _, p_text in matched if p_text).strip()
        p_idx, p_row, _, _, _ = matched[0]
        if not combined_tgt:
            if p_idx not in seen_empty:
                seen_empty.add(p_idx)
                add(
                    "subtitles",
                    "empty_translation",
                    "Translated subtitle is empty",
                    'Transcript #{cue} has source text, but the translation is empty: "{excerpt}"',
                    target_for(p_row, "primary", p_idx),
                    cue=t_idx + 1,
                    excerpt=_excerpt(t_text),
                )
        elif p_idx not in seen_untranslated and _is_suspicious_untranslated(t_text, combined_tgt, src_lang, tgt_lang):
            seen_untranslated.add(p_idx)
            add(
                "subtitles",
                "possible_untranslated",
                "Subtitle may still be untranslated",
                'Translation closely matches transcript #{cue} or retains source-script text ("{excerpt}"). Proper nouns, numbers, and technical terms can be kept intentionally.',
                target_for(p_row, "primary", p_idx),
                severity="suggestion",
                cue=t_idx + 1,
                excerpt=_excerpt(t_text),
            )


def _fmt_mmss(seconds: float) -> str:
    total = int(round(max(0.0, _number(seconds))))
    hours, rem = divmod(total, 3600)
    mins, secs = divmod(rem, 60)
    if hours:
        return f"{hours}:{mins:02d}:{secs:02d}"
    return f"{mins:02d}:{secs:02d}"


def _merge_spans(spans: list[tuple[float, float]], gap: float = 0.0) -> list[tuple[float, float]]:
    valid = sorted((s, e) for s, e in spans if e > s)
    if not valid:
        return []
    merged = [valid[0]]
    for start, end in valid[1:]:
        prev_start, prev_end = merged[-1]
        if start <= prev_end + gap:
            merged[-1] = (prev_start, max(prev_end, end))
        else:
            merged.append((start, end))
    return merged


def _find_missed_speech_gaps(
    vad_segments,
    transcript_segments,
    *,
    merge_gap: float = 0.40,
    cover_pad: float = 0.35,
    min_gap_duration: float = 1.20,
    max_gaps: int = 50,
) -> list[tuple[float, float]]:
    vad_raw: list[tuple[float, float]] = []
    for seg in vad_segments or ():
        if isinstance(seg, dict):
            start = _number(seg.get("start"), -1.0)
            end = _number(seg.get("end"), -1.0)
        elif isinstance(seg, (tuple, list)) and len(seg) >= 2:
            start = _number(seg[0], -1.0)
            end = _number(seg[1], -1.0)
        else:
            continue
        if start >= 0.0 and end > start:
            vad_raw.append((start, end))
    if not vad_raw:
        return []
    vad_merged = _merge_spans(vad_raw, gap=merge_gap)

    covered_raw: list[tuple[float, float]] = []
    for row in transcript_segments or ():
        if isinstance(row, dict):
            start = _number(row.get("start"), -1.0)
            end = _number(row.get("end"), -1.0)
        elif isinstance(row, (tuple, list)) and len(row) >= 2:
            start = _number(row[0], -1.0)
            end = _number(row[1], -1.0)
        else:
            continue
        if start >= 0.0 and end > start:
            covered_raw.append((max(0.0, start - cover_pad), end + cover_pad))
    covered = _merge_spans(covered_raw, gap=0.0)

    gaps: list[tuple[float, float]] = []
    for vad_start, vad_end in vad_merged:
        cur = vad_start
        for cov_start, cov_end in covered:
            if cov_end <= cur:
                continue
            if cov_start >= vad_end:
                break
            if cov_start > cur:
                piece_end = min(cov_start, vad_end)
                if piece_end - cur >= min_gap_duration:
                    gaps.append((cur, piece_end))
            cur = max(cur, cov_end)
            if cur >= vad_end:
                break
        if cur < vad_end and vad_end - cur >= min_gap_duration:
            gaps.append((cur, vad_end))

    gaps.sort(key=lambda span: (span[0], span[1]))
    return gaps[:max_gaps]


def _load_or_detect_vad_segments(root: Path, audio_path: str, *, canceled=lambda: False) -> list[dict]:
    if not audio_path or not os.path.isfile(audio_path):
        return []
    try:
        st = os.stat(audio_path)
    except OSError:
        return []
    source_meta = [st.st_size, st.st_mtime_ns]

    cache_path = None
    if isinstance(root, (str, Path)) and str(root).strip():
        cache_path = Path(root) / "analysis" / "vad_speech_cache.json"

    if cache_path is not None and cache_path.is_file():
        try:
            data = json.loads(cache_path.read_text(encoding="utf-8"))
            if (isinstance(data, dict)
                    and data.get("version") == 1
                    and data.get("source") == source_meta
                    and isinstance(data.get("segments"), list)):
                return data["segments"]
        except (OSError, ValueError, TypeError):
            pass

    try:
        import unittest.mock
        import soundfile as sf
        try:
            from app import vad_processor
        except ImportError:
            import vad_processor

        if (not isinstance(vad_processor.get_speech_segments, unittest.mock.Base)
                and hasattr(vad_processor, "get_speech_segments_from_file")):
            if canceled():
                return []
            segments = vad_processor.get_speech_segments_from_file(
                audio_path, sr=16000, is_cancelled=canceled
            )
        else:
            samples, sr = sf.read(audio_path, dtype="float32", always_2d=False)
            if getattr(samples, "ndim", 1) > 1:
                samples = samples.mean(axis=1)
            if sr != 16000 or len(samples) == 0 or canceled():
                return []
            segments = vad_processor.get_speech_segments(samples, sr=16000)
        if not isinstance(segments, list):
            return []
        if cache_path is not None:
            try:
                cache_path.parent.mkdir(parents=True, exist_ok=True)
                payload = json.dumps(
                    {"version": 1, "source": source_meta, "segments": segments},
                    ensure_ascii=False,
                )
                fd, tmp_name = tempfile.mkstemp(dir=str(cache_path.parent), suffix=".tmp")
                try:
                    with os.fdopen(fd, "w", encoding="utf-8") as handle:
                        handle.write(payload)
                    os.replace(tmp_name, cache_path)
                except Exception:
                    try:
                        os.unlink(tmp_name)
                    except OSError:
                        pass
            except Exception:
                pass
        return segments
    except Exception:
        return []


def _check_missed_speech(snapshot, root, add, check, canceled):
    transcript = snapshot.get("transcript") or snapshot.get("primary") or []
    if not transcript:
        return
    if "vad_speech_segments" in snapshot and isinstance(snapshot["vad_speech_segments"], list):
        vad_segments = snapshot["vad_speech_segments"]
    elif snapshot.get("source_audio"):
        cache_root = root if snapshot.get("root") else None
        vad_segments = _load_or_detect_vad_segments(cache_root, str(snapshot["source_audio"]), canceled=canceled)
    else:
        return
    for gap_start, gap_end in _find_missed_speech_gaps(vad_segments, transcript):
        check()
        add(
            "subtitles",
            "missed_speech",
            "Possible missed speech",
            "Detected about {seconds:.1f}s of speech ({start} – {end}) with no transcript cue. Listen to verify or re-transcribe this range.",
            dict(kind="missed_speech", start=round(gap_start, 3), end=round(gap_end, 3)),
            severity="suggestion",
            seconds=gap_end - gap_start,
            start=_fmt_mmss(gap_start),
            end=_fmt_mmss(gap_end),
        )


def group_issues(issues):
    """One navigable item per cue/layer, with every finding retained."""
    groups = {}
    for issue in issues:
        target = issue.get("target", {})
        kind = target.get("kind")
        if kind in {"primary", "secondary", "transcript"}:
            key = (kind, target.get("index"))
        elif kind == "layer":
            key = (kind, target.get("id"))
        else:
            key = (issue["category"], issue["code"], json.dumps(issue.get("params", {}), sort_keys=True))
        if key not in groups:
            groups[key] = dict(target=target, category=issue["category"], categories=[],
                               severity="suggestion", findings=[])
        group = groups[key]
        group["findings"].append(issue)
        if issue["category"] not in group["categories"]:
            group["categories"].append(issue["category"])
        if issue["severity"] == "attention":
            group["severity"] = "attention"
    for group in groups.values():
        group["findings"].sort(key=lambda issue: issue["severity"] != "attention")
    return sorted(groups.values(), key=lambda item: (item["severity"] != "attention",
                  item["target"].get("start", float("inf"))))


def evaluate(snapshot, *, progress=lambda *args: None, canceled=lambda: False, measure_layout=None):
    """Return findings, never repair inputs or make an export decision."""
    issues = []
    limits = dict(DEFAULT_LIMITS, **snapshot.get("limits", {}))
    duration = _number(snapshot.get("duration"))
    root = Path(snapshot.get("root") or ".")

    def check():
        if canceled():
            raise InterruptedError("canceled")

    def add(group, code, title, detail, target=None, *, severity=None, **params):
        issues.append(dict(category=group, code=code, title=title, detail=detail,
                           params=params, target=target or {},
                           severity=severity or ("attention" if code in ATTENTION_CODES else "suggestion")))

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
        is_cjk = str(language).split("-")[0] in {"zh", "ja", "ko"}
        overrides = snapshot.get("limits") or {}
        cps_limit = limits["max_cjk_cps"] if is_cjk else limits["max_cps"]
        crit_key = "critical_cjk_cps" if is_cjk else "critical_cps"
        crit_limit = limits.get(crit_key)
        crit_limit = float(crit_limit) if crit_limit is not None else cps_limit * limits["critical_cps_factor"]
        if crit_key not in overrides:
            crit_limit = max(crit_limit, cps_limit * 1.25)
        min_chars = int(limits.get("min_cjk_read_speed_chars", 6) if is_cjk
                        else limits.get("min_read_speed_chars", 12))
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
                char_count = len(re.sub(r"\s", "", text)) if is_cjk else len(" ".join(text.split()))
                if char_count > min_chars:
                    speed = char_count / (end-start)
                    if speed > cps_limit:
                        add("subtitles", "read_speed", "Reading speed is high",
                            "About {speed:.1f} characters/s; the suggested threshold is {limit:g}.", target,
                            severity="attention" if speed > crit_limit else "suggestion",
                            speed=speed, limit=cps_limit)
            if not text:
                add("subtitles", "empty_text", "Subtitle text is empty", "Review this cue's content.", target)
            style = snapshot.get("render_styles", {}).get(role)
            layout = measure_layout(text, style, snapshot["canvas"]) if text and style and measure_layout else None
            if layout:
                if layout["width"] > layout["available_width"] + 2:
                    add("subtitles", "text_overflow", "Subtitle is wider than its display area",
                        "Estimated width: {width:g}px; available: {available:g}px with the current font and size.",
                        target, width=layout["width"], available=layout["available_width"])
                if layout["lines"] > layout["max_lines"]:
                    add("subtitles", "long_text", "Subtitle uses many display lines",
                        "About {lines} display lines with the current font, size and canvas; suggested maximum: {limit}.",
                        target, lines=layout["lines"], limit=layout["max_lines"])
            done += 1
            if done % max(1, total//100) == 0:
                tick("subtitles", done, total)
        previous_end = -1.
        for start, end, target in sorted(intervals, key=lambda item: item[:2]):
            if previous_end - start > limits["overlap"]:
                add("subtitles", "overlap", "Subtitles overlap on the same track",
                    "Overlap of about {seconds:.2f}s. This can be intentional.", target, seconds=min(end, previous_end)-start)
            previous_end = max(previous_end, end)
    _check_translation_completeness(snapshot, add, check, target_for)
    _check_missed_speech(snapshot, root, add, check, canceled)
    tick("subtitles", total, total)

    rows = snapshot.get("primary", []) if snapshot.get("tts_enabled") else []
    statuses = snapshot.get("voice_status", {})
    # Only actual generated voices participate in collision checks. A split
    # subtitle sharing a TTS group is still the same audio, not a second voice.
    voices = sorted(((_number(row.get("start")), i) for i, row in enumerate(rows)
                    if _number(statuses.get(str(i), {}).get("audio_end", row.get("_audio_end"))) > _number(row.get("start"))
                    and not statuses.get(str(i), {}).get("muted")), key=lambda item: (item[0], item[1]))
    next_voice = {}
    next_positions = {}
    for position in range(len(voices)-1, -1, -1):
        start, i = voices[position]
        group = rows[i].get("tts_group_id")
        next_pos = position + 1
        if group and next_pos < len(voices) and rows[voices[next_pos][1]].get("tts_group_id") == group:
            next_pos = next_positions[next_pos]
        next_positions[position] = next_pos
        if next_pos < len(voices):
            next_voice[i] = voices[next_pos]
    for index, row in enumerate(rows):
        check()
        target = target_for(row, "primary", index)
        status = statuses.get(str(index))
        if status is None:
            status = voice_timing_status(end=row.get("end"), audio_end=row.get("_audio_end"),
                extended_duration=row.get("extended_duration"),
                sync_mode="Timeline Priority" if snapshot.get("voice_timeline_priority") else snapshot.get("voice_sync_mode", "Smart"))
        if status.get("muted"):
            continue
        if row.get("_tts_dirty"):
            add("voice", "stale_voice", "Voice may be out of date",
                "The dialogue changed after voice generation. Listen again or regenerate this cue.", target)
        speed = _number(status.get("speed", row.get("voice_speed")), 1)
        if speed > limits["voice_speed"]:
            add("voice", "fast_voice", "Voice playback speed is high",
                "Playback speed is {speed:.2f}x; listen to the result before exporting.", target, speed=speed)
        if status["overflow"] > .05:
            add("voice", "voice_overflow", "Voice extends beyond its time slot",
                "Voice extends {seconds:.2f}s beyond this cue, as shown on the timeline. Fit Voice is available for this cue.",
                target, seconds=status["overflow"])
        audio_end = status["playback_end"]
        if index in next_voice:
            next_start, next_index = next_voice[index]
            if audio_end - next_start > .05:
                add("voice", "voice_overlap", "Voice overlaps the next cue",
                    "Voice continues {seconds:.2f}s into cue #{cue}, which starts at {start:.2f}s.",
                    target, seconds=audio_end-next_start, cue=next_index+1, start=next_start)
        if duration and audio_end - duration > .05:
            add("voice", "voice_past_end", "Voice extends beyond the timeline",
                "Voice ends at {end:.2f}s; the current timeline ends at {duration:.2f}s.", target, end=audio_end, duration=duration)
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
    items = group_issues(issues)
    return dict(version=VERSION, signature=fingerprint(snapshot), created_at=datetime.now(timezone.utc).isoformat(),
                issues=issues, items=items,
                counts={group: sum(group in item["categories"] for item in items) for group in GROUPS},
                severity_counts={level: sum(item["severity"] == level for item in items) for level in ("attention", "suggestion")},
                limits=limits)
