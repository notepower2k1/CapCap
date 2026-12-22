"""Export bilingual subtitle scripts with resolved character/speaker names."""
from __future__ import annotations

import csv
import io
import os
from typing import Mapping, Sequence


SCRIPT_EXPORT_EXTENSIONS = ("txt", "csv", "md")


def resolve_script_export_path(file_path: str, selected_filter: str = "") -> tuple[str, str]:
    """Ensure a bilingual script save path ends with txt/csv/md.

    An explicit supported extension wins; otherwise infer the format from the
    selected file dialog filter and append it to the path that will be saved.
    """
    path = str(file_path or "")
    if not path:
        return "", "txt"
    ext = os.path.splitext(path)[1].lower().lstrip(".")
    if ext in SCRIPT_EXPORT_EXTENSIONS:
        return path, ext
    pattern = str(selected_filter or "").lower()
    if "csv" in pattern:
        ext = "csv"
    elif "md" in pattern:
        ext = "md"
    else:
        ext = "txt"
    return f"{path}.{ext}", ext


def _format_timestamp(seconds: float) -> str:
    total_ms = max(0, int(round(float(seconds or 0.0) * 1000.0)))
    hours, rem = divmod(total_ms, 3_600_000)
    minutes, rem = divmod(rem, 60_000)
    secs, _ms = divmod(rem, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}"


def _clean_text(value: object) -> str:
    return " ".join(str(value or "").replace("\r", " ").replace("\n", " ").split()).strip()


def _resolve_speaker(
    src_seg: Mapping | None,
    dst_seg: Mapping | None,
    speaker_names: Mapping[str, str] | None = None,
) -> str:
    for seg in (dst_seg, src_seg):
        if not isinstance(seg, Mapping):
            continue
        explicit = _clean_text(seg.get("speaker_name") or seg.get("character_name"))
        if explicit:
            return explicit
        speaker_id = _clean_text(seg.get("speaker") or seg.get("speaker_id"))
        if speaker_id:
            if speaker_names and speaker_id in speaker_names:
                mapped = _clean_text(speaker_names[speaker_id])
                if mapped:
                    return mapped
            return speaker_id
    return ""


def build_bilingual_script_rows(
    source_segments: Sequence[Mapping] | None,
    translated_segments: Sequence[Mapping] | None,
    speaker_names: Mapping[str, str] | None = None,
) -> list[dict[str, str]]:
    """Pair source and translated cues with timestamps and resolved speaker names."""
    src_list = list(source_segments or [])
    dst_list = list(translated_segments or [])
    count = max(len(src_list), len(dst_list))
    rows: list[dict[str, str]] = []
    for idx in range(count):
        src = src_list[idx] if idx < len(src_list) else None
        dst = dst_list[idx] if idx < len(dst_list) else None
        primary = dst if isinstance(dst, Mapping) else src
        start = _format_timestamp(primary.get("start", 0.0) if isinstance(primary, Mapping) else 0.0)
        end = _format_timestamp(primary.get("end", 0.0) if isinstance(primary, Mapping) else 0.0)
        rows.append(
            {
                "index": str(idx + 1),
                "start": start,
                "end": end,
                "speaker": _resolve_speaker(src, dst, speaker_names),
                "source": _clean_text(src.get("text", "") if isinstance(src, Mapping) else ""),
                "translation": _clean_text(dst.get("text", "") if isinstance(dst, Mapping) else ""),
            }
        )
    return rows


def format_bilingual_script(
    source_segments: Sequence[Mapping] | None,
    translated_segments: Sequence[Mapping] | None,
    *,
    fmt: str = "txt",
    speaker_names: Mapping[str, str] | None = None,
) -> str:
    """Format bilingual script rows as ``txt``, ``csv`` (with BOM), or ``md``."""
    rows = build_bilingual_script_rows(source_segments, translated_segments, speaker_names)
    kind = str(fmt or "txt").strip().lower().lstrip(".")
    if kind == "csv":
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(["#", "Start", "End", "Speaker", "Source", "Translation"])
        for row in rows:
            writer.writerow([row["index"], row["start"], row["end"], row["speaker"], row["source"], row["translation"]])
        return "\ufeff" + buf.getvalue()
    if kind == "md":
        lines = [
            "| # | Time | Speaker | Source | Translation |",
            "|---:|---|---|---|---|",
        ]
        for row in rows:
            esc = lambda s: s.replace("|", "\\|")
            lines.append(
                f"| {row['index']} | {row['start']}–{row['end']} | {esc(row['speaker'])} "
                f"| {esc(row['source'])} | {esc(row['translation'])} |"
            )
        return "\n".join(lines) + "\n"
    blocks: list[str] = []
    for row in rows:
        header = f"[{row['start']} - {row['end']}]"
        if row["speaker"]:
            header += f" {row['speaker']}:"
        body = [header]
        if row["source"]:
            body.append(f"  Gốc: {row['source']}")
        if row["translation"]:
            body.append(f"  Dịch: {row['translation']}")
        blocks.append("\n".join(body))
    return "\n\n".join(blocks) + ("\n" if blocks else "")
