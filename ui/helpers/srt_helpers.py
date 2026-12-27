import html
import os
import re


_TIMESTAMP_TOKEN = r"\d{1,2}:\d{2}(?::\d{2})?[,\.]\d{1,3}"
_TIMESTAMP_PATTERN = _TIMESTAMP_TOKEN
_TIME_RANGE_RE = re.compile(rf"^\s*({_TIMESTAMP_TOKEN})\s*(?:-->|->|—>|- >)\s*({_TIMESTAMP_TOKEN})\s*$")

_VTT_TIMESTAMP_TOKEN = r"(?:\d{1,3}:)?\d{1,2}:\d{2}[.,]\d{1,3}"
_VTT_TIME_RANGE_RE = re.compile(
    rf"^\s*({_VTT_TIMESTAMP_TOKEN})\s*-->\s*({_VTT_TIMESTAMP_TOKEN})(?:\s+.*)?\s*$"
)
_VTT_INLINE_TIMESTAMP_RE = re.compile(rf"<{_VTT_TIMESTAMP_TOKEN}>")
_VTT_INLINE_TAG_RE = re.compile(
    r"</?(?:c|v|b|i|u|ruby|rt|lang)(?:\.[^\s>]+)?(?:\s+[^>]*)?>",
    re.IGNORECASE,
)

_ASS_DEFAULT_COLUMNS = [
    "Layer", "Start", "End", "Style", "Name",
    "MarginL", "MarginR", "MarginV", "Effect", "Text",
]
_ASS_TIMESTAMP_RE = re.compile(r"^(\d+):(\d{1,2}):(\d{1,2})(?:[.,](\d{1,3}))?$")


def parse_srt_to_segments(srt_text):
    is_valid, segments, _error = validate_srt_text(srt_text)
    if not is_valid:
        return []
    return segments


def validate_srt_text(srt_text, expected_len=None, strict_indexing: bool = False):
    segments = []
    normalized_text = _normalize_srt_text(srt_text)
    if not normalized_text:
        return False, segments, "SRT content is empty."

    blocks = [block.strip() for block in re.split(r"\n\s*\n", normalized_text) if block.strip()]
    if not blocks:
        return False, segments, "SRT content is empty."

    for block_index, block in enumerate(blocks, start=1):
        lines = [line.rstrip() for line in block.split("\n")]
        if not lines:
            return False, [], f"Subtitle block {block_index} is incomplete."

        if _TIME_RANGE_RE.match(lines[0]):
            timestamp_line = lines[0]
            text = "\n".join(lines[1:]).strip()
        else:
            if len(lines) < 2:
                return False, [], f"Subtitle block {block_index} is incomplete."
            raw_idx = lines[0].strip()
            clean_idx = raw_idx.lstrip("#").rstrip(".")
            if not clean_idx.isdigit():
                return False, [], f"Subtitle block {block_index} is missing a numeric index (line 1: '{lines[0]}')."
            if strict_indexing:
                expected_index = str(block_index)
                if raw_idx != expected_index:
                    return False, [], f"Subtitle block {block_index} should use index {expected_index}."
            timestamp_line = lines[1]
            text = "\n".join(lines[2:]).strip()

        time_match = _TIME_RANGE_RE.match(timestamp_line)
        if not time_match:
            return False, [], f"Subtitle block {block_index} has an invalid time range: '{timestamp_line}'. Expected format: '00:00:00,000 --> 00:00:00,000'."

        try:
            start = _timestamp_to_seconds(time_match.group(1))
            end = _timestamp_to_seconds(time_match.group(2))
        except ValueError as exc:
            return False, [], f"Subtitle block {block_index} has an invalid timestamp: {exc}"

        if end < start:
            return False, [], f"Subtitle block {block_index} ends before it starts ({format_timestamp(start)} --> {format_timestamp(end)})."
        if end == start:
            end = round(start + 0.1, 3)

        if not text:
            return False, [], f"Subtitle block {block_index} is missing subtitle text."

        segments.append({"start": start, "end": end, "text": text})

    if expected_len is not None and len(segments) != int(expected_len):
        return False, [], f"SRT segment count mismatch. Expected {int(expected_len)}, got {len(segments)}."

    return True, segments, ""


def read_subtitle_file_text(file_path: str) -> tuple[str, str]:
    with open(file_path, "rb") as handle:
        raw = handle.read()

    if raw.startswith(b"\xff\xfe") or raw.startswith(b"\xfe\xff"):
        return raw.decode("utf-16"), "utf-16"

    # BOM-less UTF-16 text contains null bytes; only use UTF-16 in that case
    # so even-length GB18030/CP1252 files are never mis-decoded as UTF-16.
    if b"\x00" in raw and len(raw) % 2 == 0:
        even_nulls = sum(1 for idx in range(0, len(raw), 2) if raw[idx] == 0)
        odd_nulls = sum(1 for idx in range(1, len(raw), 2) if raw[idx] == 0)
        encoding = "utf-16-be" if even_nulls > odd_nulls else "utf-16-le"
        try:
            return raw.decode(encoding), encoding
        except UnicodeDecodeError:
            pass

    for encoding in ("utf-8-sig", "gb18030", "shift_jis", "cp1252", "latin-1"):
        try:
            return raw.decode(encoding), encoding
        except UnicodeDecodeError:
            continue
    return raw.decode("latin-1", errors="replace"), "latin-1"


def _clean_vtt_cue_text(raw_text: str) -> str:
    text = str(raw_text or "")
    text = _VTT_INLINE_TIMESTAMP_RE.sub("", text)
    text = _VTT_INLINE_TAG_RE.sub("", text)
    text = html.unescape(text)
    return text.strip()


def parse_vtt_to_segments(vtt_text: str) -> tuple[bool, list[dict], str]:
    segments = []
    normalized_text = _normalize_srt_text(vtt_text).lstrip("\ufeff")
    if not normalized_text:
        return False, [], "VTT content contains no valid subtitle cues."

    blocks = [block for block in re.split(r"\n\s*\n", normalized_text) if block.strip()]
    for block in blocks:
        lines = [line.rstrip() for line in block.split("\n")]
        if not lines:
            continue
        first_line = lines[0].strip().lstrip("\ufeff")
        first_upper = first_line.upper()
        if first_upper.startswith("WEBVTT"):
            continue
        if first_upper.startswith(("NOTE", "STYLE", "REGION")):
            continue

        timestamp_idx = -1
        time_match = None
        for idx, line in enumerate(lines):
            candidate = _VTT_TIME_RANGE_RE.match(line)
            if candidate:
                timestamp_idx = idx
                time_match = candidate
                break
        if timestamp_idx < 0 or time_match is None:
            continue

        try:
            start = _timestamp_to_seconds(time_match.group(1))
            end = _timestamp_to_seconds(time_match.group(2))
        except ValueError:
            continue
        if end < start:
            continue
        if end == start:
            end = round(start + 0.1, 3)

        raw_text = "\n".join(lines[timestamp_idx + 1:])
        text = _clean_vtt_cue_text(raw_text)
        if not text:
            continue
        segments.append({"start": start, "end": end, "text": text})

    if not segments:
        return False, [], "VTT content contains no valid subtitle cues."
    return True, segments, ""


def _ass_timestamp_to_seconds(value: str) -> float:
    raw = str(value or "").strip()
    match = _ASS_TIMESTAMP_RE.match(raw)
    if not match:
        raise ValueError(f"Invalid ASS timestamp '{raw}'")
    hours = int(match.group(1))
    minutes = int(match.group(2))
    seconds = int(match.group(3))
    fraction = match.group(4) or ""
    frac_seconds = int(fraction) / (10 ** len(fraction)) if fraction else 0.0
    return round(hours * 3600 + minutes * 60 + seconds + frac_seconds, 3)


def parse_ass_to_segments(ass_text: str) -> tuple[bool, list[dict], str]:
    segments = []
    normalized_text = _normalize_srt_text(ass_text).lstrip("\ufeff")
    if not normalized_text:
        return False, [], "ASS/SSA content contains no valid Dialogue cues."

    lines = normalized_text.split("\n")
    has_events_section = any(line.strip().lower() == "[events]" for line in lines)
    if has_events_section:
        events_lines = []
        in_events = False
        for line in lines:
            stripped = line.strip()
            if stripped.startswith("[") and stripped.endswith("]"):
                in_events = stripped.lower() == "[events]"
                continue
            if in_events:
                events_lines.append(line)
    else:
        events_lines = lines

    columns = list(_ASS_DEFAULT_COLUMNS)
    for raw_line in events_lines:
        line = raw_line.strip()
        if not line:
            continue
        lower_line = line.lower()
        if lower_line.startswith("format:"):
            header = line.split(":", 1)[1]
            parsed_columns = [part.strip() for part in header.split(",")]
            if any(parsed_columns):
                columns = parsed_columns
            continue
        if not lower_line.startswith("dialogue:"):
            continue

        payload = line.split(":", 1)[1].lstrip(" \t")
        fields = payload.split(",", max(0, len(columns) - 1))
        column_map = {name.strip().lower(): idx for idx, name in enumerate(columns)}
        start_idx = column_map.get("start", 1)
        end_idx = column_map.get("end", 2)
        text_idx = column_map.get("text", 9)
        if max(start_idx, end_idx, text_idx) >= len(fields):
            continue

        raw_text = fields[text_idx]
        if re.search(r"\{\\p[1-9]\d*", raw_text):
            continue
        try:
            start = _ass_timestamp_to_seconds(fields[start_idx])
            end = _ass_timestamp_to_seconds(fields[end_idx])
        except ValueError:
            continue
        if end < start:
            continue
        if end == start:
            end = round(start + 0.1, 3)

        text = raw_text.replace("\\N", "\n").replace("\\n", "\n").replace("\\h", " ")
        text = re.sub(r"\{[^}]*\}", "", text).strip()
        if not text:
            continue
        segments.append({"start": start, "end": end, "text": text})

    if not segments:
        return False, [], "ASS/SSA content contains no valid Dialogue cues."
    return True, segments, ""


def parse_subtitle_file(file_path: str, validate_srt_fn=None) -> tuple[bool, list[dict], str, str]:
    text, _encoding = read_subtitle_file_text(file_path)
    ext = os.path.splitext(str(file_path or ""))[1].lower()
    fmt = {".vtt": "vtt", ".ass": "ass", ".ssa": "ass", ".srt": "srt"}.get(ext)
    if not fmt:
        normalized = str(text or "").replace("\r\n", "\n").replace("\r", "\n")
        stripped = normalized.lstrip("\ufeff \t\r\n")
        lower_text = normalized.lower()
        if stripped.startswith("WEBVTT"):
            fmt = "vtt"
        elif (
            "[script info]" in lower_text
            or "\ndialogue:" in lower_text
            or stripped.lower().startswith("dialogue:")
        ):
            fmt = "ass"
        else:
            fmt = "srt"

    if fmt == "vtt":
        is_valid, segments, parse_error = parse_vtt_to_segments(text)
    elif fmt == "ass":
        is_valid, segments, parse_error = parse_ass_to_segments(text)
    else:
        validator = validate_srt_fn or validate_srt_text
        is_valid, segments, parse_error = validator(text)
    return is_valid, segments, parse_error, fmt


def normalize_imported_srt_segments(segments) -> tuple[list[dict], bool]:
    normalized = []
    reordered = False
    prev_start = None
    for seg in list(segments or []):
        item = dict(seg or {})
        start = float(item.get("start", 0.0) or 0.0)
        end = float(item.get("end", start) or start)
        if end <= start:
            end = round(start + 0.1, 3)
        item["start"] = start
        item["end"] = end
        if prev_start is not None and start < prev_start:
            reordered = True
        prev_start = start
        normalized.append(item)
    if reordered:
        normalized.sort(key=lambda s: float(s.get("start", 0.0) or 0.0))
    return normalized, reordered


def extract_subtitle_text_entries(srt_text):
    entries = []
    normalized_text = _normalize_srt_text(srt_text)
    if not normalized_text:
        return entries
    blocks = [block.strip() for block in re.split(r"\n\s*\n", normalized_text) if block.strip()]
    for block in blocks:
        lines = [line.rstrip() for line in block.splitlines()]
        if not lines:
            continue
        if len(lines) >= 3 and " --> " in lines[1]:
            text = "\n".join(lines[2:]).strip()
        elif len(lines) >= 2 and lines[0].strip().isdigit():
            text = "\n".join(lines[1:]).strip()
        else:
            text = "\n".join(lines).strip()
        entries.append(text)
    return entries


def format_timestamp(seconds):
    total_ms = int(seconds * 1000)
    ms = total_ms % 1000
    total_seconds = total_ms // 1000
    sec = total_seconds % 60
    total_minutes = total_seconds // 60
    mins = total_minutes % 60
    hrs = total_minutes // 60
    return f"{hrs:02d}:{mins:02d}:{sec:02d},{ms:03d}"


def format_segments_to_srt(segments, max_gap_ms: float = 100.0):
    lines = []
    max_gap_s = max_gap_ms / 1000.0
    for idx, seg in enumerate(segments):
        start = format_timestamp(seg["start"])
        end_s = float(seg.get("end", 0.0) or 0.0)
        if idx + 1 < len(segments):
            next_start = float(segments[idx + 1].get("start", 0.0))
            gap = next_start - end_s
            if 0 < gap <= max_gap_s:
                end_s = next_start
        end = format_timestamp(end_s)
        lines.append(f"{idx + 1}")
        lines.append(f"{start} --> {end}")
        lines.append(f"{seg['text'].strip()}\n")
    return "\n".join(lines)


def _timestamp_to_seconds(value):
    raw_value = str(value or "").strip().replace(",", ".")
    parts = raw_value.split(":")
    if len(parts) == 3:
        hrs, mins, secs = parts
    elif len(parts) == 2:
        hrs = 0
        mins, secs = parts
    else:
        raise ValueError(raw_value or "<empty>")
    try:
        return int(hrs) * 3600 + int(mins) * 60 + float(secs)
    except (ValueError, TypeError) as exc:
        raise ValueError(f"Invalid timestamp '{raw_value}': {exc}")


def _normalize_srt_text(srt_text):
    return str(srt_text or "").replace("\r\n", "\n").replace("\r", "\n").strip()


def diagnose_srt_timeline(imported_segments, base_segments, time_diff_threshold: float = 1.5) -> dict:
    base = list(base_segments or [])
    imported = list(imported_segments or [])
    base_count = len(base)
    imported_count = len(imported)
    count_match = (base_count == imported_count)
    count_diff = imported_count - base_count

    if base_count == 0 or imported_count == 0:
        return {
            "count_match": count_match,
            "base_count": base_count,
            "imported_count": imported_count,
            "count_diff": count_diff,
            "has_desync": False,
            "first_desync": None,
            "desync_cues": [],
            "summary": "No segments to compare." if not base_count and not imported_count else "One set of segments is empty.",
        }

    desync_cues = []
    first_desync = None
    common_len = min(base_count, imported_count)

    for i in range(common_len):
        b = base[i]
        imp = imported[i]
        b_start = float(b.get("start", 0.0) or 0.0)
        b_end = float(b.get("end", b_start) or b_start)
        imp_start = float(imp.get("start", 0.0) or 0.0)
        imp_end = float(imp.get("end", imp_start) or imp_start)

        diff = imp_start - b_start
        abs_diff = abs(diff)

        if abs_diff >= time_diff_threshold:
            # Diagnose reason
            reason = "timestamp_drift"
            hint = f"Thời gian bị lệch {abs_diff:.2f}s tại câu #{i + 1}."

            # Check if likely dropped cue in base (imported[i] matches base[i+1])
            if i + 1 < base_count:
                next_b_start = float(base[i + 1].get("start", 0.0) or 0.0)
                if abs(imp_start - next_b_start) <= 1.0:
                    reason = "dropped_cue"
                    hint = f"Có thể AI đã bỏ qua hoặc gộp câu #{i + 1} của bản gốc (bản dịch bị thiếu câu)."

            # Check if likely split cue (imported[i+1] matches within base[i] window)
            if reason != "dropped_cue" and i + 1 < imported_count:
                next_imp_start = float(imported[i + 1].get("start", 0.0) or 0.0)
                if next_imp_start < b_end + 0.5:
                    reason = "split_cue"
                    hint = f"Có thể AI đã tách câu #{i + 1} thành nhiều câu nhỏ (bản dịch bị thừa câu)."

            cue_info = {
                "index": i,
                "cue_number": i + 1,
                "base_start": b_start,
                "base_end": b_end,
                "base_timestamp": f"{format_timestamp(b_start)} --> {format_timestamp(b_end)}",
                "base_text": str(b.get("text", "") or "").strip(),
                "imported_start": imp_start,
                "imported_end": imp_end,
                "imported_timestamp": f"{format_timestamp(imp_start)} --> {format_timestamp(imp_end)}",
                "imported_text": str(imp.get("text", "") or "").strip(),
                "time_diff_seconds": round(diff, 3),
                "reason": reason,
                "hint": hint,
            }
            if first_desync is None:
                first_desync = cue_info
            if len(desync_cues) < 10:
                desync_cues.append(cue_info)

    if first_desync is None and not count_match:
        if imported_count < base_count:
            missing_idx = imported_count
            b = base[missing_idx]
            b_start = float(b.get("start", 0.0) or 0.0)
            b_end = float(b.get("end", b_start) or b_start)
            first_desync = {
                "index": missing_idx,
                "cue_number": missing_idx + 1,
                "base_start": b_start,
                "base_end": b_end,
                "base_timestamp": f"{format_timestamp(b_start)} --> {format_timestamp(b_end)}",
                "base_text": str(b.get("text", "") or "").strip(),
                "imported_start": 0.0,
                "imported_end": 0.0,
                "imported_timestamp": "--",
                "imported_text": "",
                "time_diff_seconds": 0.0,
                "reason": "truncated_end",
                "hint": f"File dịch bị thiếu {base_count - imported_count} câu ở phần cuối (dừng lại sau câu #{imported_count}).",
            }
            desync_cues.append(first_desync)
        else:
            extra_idx = base_count
            imp = imported[extra_idx]
            imp_start = float(imp.get("start", 0.0) or 0.0)
            imp_end = float(imp.get("end", imp_start) or imp_start)
            first_desync = {
                "index": extra_idx,
                "cue_number": extra_idx + 1,
                "base_start": 0.0,
                "base_end": 0.0,
                "base_timestamp": "--",
                "base_text": "",
                "imported_start": imp_start,
                "imported_end": imp_end,
                "imported_timestamp": f"{format_timestamp(imp_start)} --> {format_timestamp(imp_end)}",
                "imported_text": str(imp.get("text", "") or "").strip(),
                "time_diff_seconds": 0.0,
                "reason": "extra_cues_at_end",
                "hint": f"File dịch có thêm {imported_count - base_count} câu ở cuối video.",
            }
            desync_cues.append(first_desync)

    has_desync = (not count_match) or (first_desync is not None)

    if not has_desync:
        summary = f"Đồng bộ hoàn toàn ({base_count} câu)."
    elif not count_match:
        fd_text = f" Điểm lệch đầu tiên tại câu #{first_desync['cue_number']}." if first_desync else ""
        hint_text = f" Gợi ý: {first_desync['hint']}" if first_desync else ""
        summary = f"Lệch số lượng: Bản gốc {base_count} câu, file nhập {imported_count} câu ({count_diff:+d}).{fd_text}{hint_text}"
    else:
        summary = f"Số lượng khớp ({base_count} câu) nhưng lệch thời gian từ câu #{first_desync['cue_number']} ({first_desync['time_diff_seconds']:+.2f}s). {first_desync['hint']}"

    return {
        "count_match": count_match,
        "base_count": base_count,
        "imported_count": imported_count,
        "count_diff": count_diff,
        "has_desync": has_desync,
        "first_desync": first_desync,
        "desync_cues": desync_cues,
        "summary": summary,
    }
