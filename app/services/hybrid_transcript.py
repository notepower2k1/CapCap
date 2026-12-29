from __future__ import annotations

from collections import deque
from copy import deepcopy
import difflib
import json
import os
from pathlib import Path
import re
from typing import Any
import unicodedata

from .project_service import ProjectService

GROUP_ORDER: tuple[str, ...] = (
    "conflict",
    "stt_only",
    "ocr_only_speech",
    "ocr_only_screen",
    "agreed",
)

_VALID_SOURCES = frozenset({"ocr", "stt"})
_VALID_CHOICES = frozenset(
    {
        "ocr_text_stt_timing",
        "use_ocr",
        "use_stt",
        "custom",
        "skip",
        "skip_screen_text",
    }
)


_CJK_SPAN = r"\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff"
_CJK_RE = re.compile(rf"[{_CJK_SPAN}]")
_CJK_SPACE_RE = re.compile(rf"(?<=[{_CJK_SPAN}])\s+|\s+(?=[{_CJK_SPAN}])")


def _is_ocr_noise_cue(text: str, *, cjk_dominant: bool) -> bool:
    """Return True if an OCR cue is empty or non-CJK edge garbage in CJK-dominant video."""
    norm = _normalize_text(text)
    if not norm:
        return True
    if cjk_dominant and not _CJK_RE.search(text):
        tokens = re.findall(r"[A-Za-z0-9]+", norm)
        if not tokens:
            return True
        real_words = [tok for tok in tokens if len(tok) >= 3 and tok.isalpha()]
        if not real_words:
            return True
        max_word_len = max(len(w) for w in real_words)
        junk_ratio = sum(1 for tok in tokens if len(tok) <= 1 or tok.isdigit()) / len(tokens)
        if junk_ratio >= 0.5 and max_word_len < 4:
            return True
        if (
            len(tokens) >= 3
            and sum(1 for tok in tokens if len(tok) <= 2 or tok.isdigit()) / len(tokens) > 0.5
            and max_word_len < 4
        ):
            return True
    return False


def _normalize_text(text: str) -> str:
    """Normalize text via NFKC, casefold, and punctuation removal."""
    normalized = unicodedata.normalize("NFKC", str(text or "")).casefold()
    stripped = re.sub(r"[^\w\s]+", " ", normalized, flags=re.UNICODE)
    collapsed = " ".join(stripped.split())
    return _CJK_SPACE_RE.sub("", collapsed)


def text_similarity(a: str, b: str) -> float:
    """Return normalized similarity in [0.0, 1.0] for CJK and Latin text."""
    na = _normalize_text(a)
    nb = _normalize_text(b)
    if not na or not nb:
        return 0.0
    if na == nb:
        return 1.0
    return difflib.SequenceMatcher(None, na, nb).ratio()


def _clean_segments(segments: list[dict] | None) -> list[dict]:
    """Filter, sanitize timestamps/text, deep-copy, and sort cue dicts."""
    cleaned: list[dict] = []
    for seg in segments or ():
        if not isinstance(seg, dict):
            continue
        text = str(seg.get("text", "")).strip()
        if not text:
            continue
        start = float(seg.get("start", 0.0) or 0.0)
        end = max(start, float(seg.get("end", start) or start))
        item = deepcopy(seg)
        item["start"] = start
        item["end"] = end
        item["text"] = text
        cleaned.append(item)
    cleaned.sort(key=lambda s: (s["start"], s["end"]))
    return cleaned


def dedupe_ocr_segments(segments: list[dict], *, max_gap: float = 0.35) -> list[dict]:
    """Merge consecutive near-identical OCR cues separated by at most max_gap."""
    cleaned = _clean_segments(segments)
    if not cleaned:
        return []
    merged: list[dict] = [cleaned[0]]
    for curr in cleaned[1:]:
        prev = merged[-1]
        if curr["start"] - prev["end"] <= max_gap:
            if (
                _normalize_text(curr["text"]) == _normalize_text(prev["text"])
                or text_similarity(curr["text"], prev["text"]) >= 0.94
            ):
                prev["end"] = max(prev["end"], curr["end"])
                if len(curr["text"]) > len(prev["text"]):
                    prev["text"] = curr["text"]
                continue
        merged.append(curr)
    return merged


def _merge_intervals(
    intervals: list[tuple[float, float]] | tuple[tuple[float, float], ...],
    gap: float = 0.0,
) -> list[tuple[float, float]]:
    """Sort and merge positive-length intervals within gap."""
    valid: list[tuple[float, float]] = []
    for item in intervals or ():
        try:
            s, e = float(item[0]), float(item[1])
        except (TypeError, ValueError, IndexError):
            continue
        if e > s:
            valid.append((s, e))
    if not valid:
        return []
    valid.sort(key=lambda pair: (pair[0], pair[1]))
    merged: list[tuple[float, float]] = [valid[0]]
    for s, e in valid[1:]:
        prev_s, prev_e = merged[-1]
        if s <= prev_e + gap:
            merged[-1] = (prev_s, max(prev_e, e))
        else:
            merged.append((s, e))
    return merged


def _active_runs_to_spans(
    active: Any,
    step: int,
    sr: int,
    base_t: float = 0.0,
) -> list[tuple[float, float]]:
    """Convert a boolean frame-activity array into time-offset (start, end) spans."""
    spans: list[tuple[float, float]] = []
    run_start: int | None = None
    for idx, is_active in enumerate(active):
        if is_active and run_start is None:
            run_start = idx
        elif not is_active and run_start is not None:
            spans.append((base_t + run_start * step / sr, base_t + idx * step / sr))
            run_start = None
    if run_start is not None:
        spans.append((base_t + run_start * step / sr, base_t + len(active) * step / sr))
    return spans


def _speech_rms_threshold(rms_values: Any) -> float:
    """Estimate a speech-activity RMS threshold from the 10th-percentile noise floor."""
    import numpy as np

    arr = np.asarray(rms_values, dtype="float32")
    noise_floor = float(np.percentile(arr, 10)) if arr.size else 0.0
    return max(0.012, min(0.06, noise_floor * 2.2))


def _extract_audio_speech_intervals(
    audio_path: str,
    frame_ms: int = 30,
) -> list[tuple[float, float]]:
    """Detect active speech spans from an audio file using frame RMS."""
    if not audio_path or not os.path.isfile(audio_path) or os.path.getsize(audio_path) <= 0:
        return []
    try:
        import numpy as np
        import soundfile as sf

        with sf.SoundFile(audio_path) as f:
            sr = int(f.samplerate or 0)
            if sr <= 0 or len(f) <= 0:
                return []
            step = max(1, int(sr * frame_ms / 1000))

            rms_chunks: list[Any] = []
            tail = np.array([], dtype=np.float32)
            for block in f.blocks(blocksize=step * 1024, dtype="float32", always_2d=False):
                if getattr(block, "ndim", 1) > 1:
                    block = block.mean(axis=1)
                if tail.size:
                    buf = np.concatenate([tail, block])
                else:
                    buf = block
                n_frames = len(buf) // step
                if n_frames > 0:
                    frames = buf[: n_frames * step].reshape(n_frames, step)
                    rms_chunks.append(np.sqrt(np.mean(frames ** 2, axis=1)))
                consumed = n_frames * step
                tail = buf[consumed:].copy() if consumed < len(buf) else np.array([], dtype=np.float32)

        if not rms_chunks:
            return []
        rms = np.concatenate(rms_chunks)
        thresh = _speech_rms_threshold(rms)
        active = rms >= thresh

        raw_spans = _active_runs_to_spans(active, step, sr)
        merged = _merge_intervals(raw_spans, gap=0.25)
        return [(s, e) for s, e in merged if (e - s) >= 0.12]
    except Exception:
        return []


def _extract_audio_speech_intervals_for_spans(
    audio_path: str,
    spans: list[tuple[float, float]],
    frame_ms: int = 30,
) -> list[tuple[float, float]]:
    """Detect active speech spans only around requested (start, end) windows."""
    if (
        not spans
        or not audio_path
        or not os.path.isfile(audio_path)
        or os.path.getsize(audio_path) <= 0
    ):
        return []
    try:
        import numpy as np
        import soundfile as sf

        use_full_scan = False
        raw_spans: list[tuple[float, float]] = []
        with sf.SoundFile(audio_path) as f:
            sr = int(f.samplerate or 0)
            total_frames = int(len(f) or 0)
            if sr <= 0 or total_frames <= 0:
                return []
            duration = total_frames / float(sr)
            if duration <= 60.0:
                use_full_scan = True
            else:
                step = max(1, int(sr * frame_ms / 1000))
                win_frames = min(total_frames, max(step, int(0.5 * sr)))
                max_pos = max(0, total_frames - win_frames)
                sample_positions = np.unique(
                    np.linspace(0, max_pos, num=min(20, max_pos + 1), dtype=int)
                )

                sample_rms: list[Any] = []
                for pos in sample_positions:
                    f.seek(int(pos))
                    chunk = f.read(win_frames, dtype="float32", always_2d=False)
                    if getattr(chunk, "ndim", 1) > 1:
                        chunk = chunk.mean(axis=1)
                    n_blocks = len(chunk) // step
                    if n_blocks == 0:
                        continue
                    blocks = chunk[: n_blocks * step].reshape(n_blocks, step)
                    sample_rms.append(np.sqrt(np.mean(blocks ** 2, axis=1)))

                thresh = _speech_rms_threshold(np.concatenate(sample_rms)) if sample_rms else 0.012

                merged_spans = _merge_intervals(spans, gap=0.4)
                padded_spans = _merge_intervals(
                    [
                        (max(0.0, s - 0.15), min(duration, e + 0.15))
                        for s, e in merged_spans
                    ],
                    gap=0.0,
                )

                for win_s, win_e in padded_spans:
                    start_frame = max(0, min(total_frames, int(win_s * sr)))
                    end_frame = max(start_frame, min(total_frames, int(round(win_e * sr))))
                    if end_frame <= start_frame:
                        continue
                    f.seek(start_frame)
                    samples = f.read(end_frame - start_frame, dtype="float32", always_2d=False)
                    if getattr(samples, "ndim", 1) > 1:
                        samples = samples.mean(axis=1)
                    n_frames = len(samples) // step
                    if n_frames == 0:
                        continue
                    frames = samples[: n_frames * step].reshape(n_frames, step)
                    rms = np.sqrt(np.mean(frames ** 2, axis=1))
                    active = rms >= thresh
                    raw_spans.extend(
                        _active_runs_to_spans(active, step, sr, base_t=start_frame / sr)
                    )

        if use_full_scan:
            return _extract_audio_speech_intervals(audio_path, frame_ms=frame_ms)

        merged = _merge_intervals(raw_spans, gap=0.25)
        return [(s, e) for s, e in merged if (e - s) >= 0.12]
    except Exception:
        return []


def detect_speech_intervals(
    *,
    speaker_turns: list[Any] | None = None,
    stt_segments: list[dict] | None = None,
    audio_path: str = "",
    frame_ms: int = 30,
    query_spans: list[tuple[float, float]] | None = None,
) -> list[tuple[float, float]]:
    """Combine speaker turns, non-empty STT segments, and WAV RMS speech intervals."""
    all_intervals: list[tuple[float, float]] = []

    for turn in speaker_turns or ():
        try:
            if isinstance(turn, dict):
                s = float(turn.get("start", 0.0) or 0.0)
                e = float(turn.get("end", 0.0) or 0.0)
            else:
                s = float(turn[0])
                e = float(turn[1])
        except (TypeError, ValueError, IndexError):
            continue
        if e > s:
            all_intervals.append((s, e))

    for seg in stt_segments or ():
        if not isinstance(seg, dict) or not str(seg.get("text", "")).strip():
            continue
        s = float(seg.get("start", 0.0) or 0.0)
        e = float(seg.get("end", 0.0) or 0.0)
        if e > s:
            all_intervals.append((s, e))

    if audio_path:
        if query_spans is not None:
            all_intervals.extend(
                _extract_audio_speech_intervals_for_spans(
                    audio_path,
                    query_spans,
                    frame_ms=frame_ms,
                )
            )
        else:
            all_intervals.extend(_extract_audio_speech_intervals(audio_path, frame_ms=frame_ms))

    return _merge_intervals(all_intervals, gap=0.1)


def _classify_cluster(
    ocr_text: str,
    stt_text: str,
    similarity: float,
    start: float,
    end: float,
    speech_intervals: list[tuple[float, float]],
    *,
    match_threshold: float,
    primary_source: str,
) -> tuple[str, str, bool]:
    """Classify a cluster into one of the 5 alignment groups."""
    if ocr_text and stt_text:
        if similarity >= match_threshold:
            return "agreed", "ocr_text_stt_timing", False
        default = "use_ocr" if primary_source == "ocr" else "use_stt"
        return "conflict", default, True

    if stt_text:
        return "stt_only", "use_stt", True

    speech_overlap = sum(
        max(0.0, min(end, sp_e) - max(start, sp_s))
        for sp_s, sp_e in speech_intervals
    )
    dur = max(0.01, end - start)
    if speech_overlap > 0.08 or (speech_overlap / dur) >= 0.25:
        return "ocr_only_speech", "use_ocr", True
    return "ocr_only_screen", "skip_screen_text", False


def compare_ocr_and_stt(
    ocr_segments: list[dict],
    stt_segments: list[dict],
    *,
    speaker_turns: list[Any] | None = None,
    audio_path: str = "",
    tolerance: float = 0.30,
    match_threshold: float = 0.78,
    primary_source: str = "ocr",
) -> dict[str, Any]:
    """Align OCR and STT cues into bipartite clusters across 5 review groups."""
    ocr = dedupe_ocr_segments(ocr_segments)
    stt = _clean_segments(stt_segments)

    all_cues = ocr + stt
    cjk_dominant = bool(all_cues) and (
        sum(1 for seg in all_cues if _CJK_RE.search(seg["text"]))
        >= max(3, int(len(all_cues) * 0.5))
    )
    ocr = [seg for seg in ocr if not _is_ocr_noise_cue(seg["text"], cjk_dominant=cjk_dominant)]

    prefix_max_end: list[float] = []
    running_max = float("-inf")
    for st in stt:
        running_max = max(running_max, st["end"])
        prefix_max_end.append(running_max)

    pos_ov_by_ocr: list[list[tuple[int, float, float, float]]] = [[] for _ in range(len(ocr))]
    pos_ov_by_stt: list[list[tuple[int, float, float, float]]] = [[] for _ in range(len(stt))]
    stt_start = 0
    for i, o in enumerate(ocr):
        dur_o = max(0.05, o["end"] - o["start"])
        while stt_start < len(stt) and prefix_max_end[stt_start] <= o["start"]:
            stt_start += 1
        for j in range(stt_start, len(stt)):
            st = stt[j]
            if st["start"] >= o["end"]:
                break
            ov = min(o["end"], st["end"]) - max(o["start"], st["start"])
            if ov > 0:
                dur_s = max(0.05, st["end"] - st["start"])
                cov_o = ov / dur_o
                cov_s = ov / dur_s
                pos_ov_by_ocr[i].append((j, ov, cov_o, cov_s))
                pos_ov_by_stt[j].append((i, ov, cov_o, cov_s))

    ocr_adj: list[set[int]] = [set() for _ in range(len(ocr))]
    stt_adj: list[set[int]] = [set() for _ in range(len(stt))]

    for i, candidates in enumerate(pos_ov_by_ocr):
        if not candidates:
            continue
        best_j, _best_ov, best_cov_o, best_cov_s = max(
            candidates, key=lambda x: (x[1], max(x[2], x[3]))
        )
        if best_cov_o >= 0.30 or best_cov_s >= 0.30:
            ocr_adj[i].add(best_j)
            stt_adj[best_j].add(i)
        for j, _ov, _cov_o, cov_s in candidates:
            if cov_s >= 0.50:
                ocr_adj[i].add(j)
                stt_adj[j].add(i)

    for j, candidates in enumerate(pos_ov_by_stt):
        if not candidates:
            continue
        best_i, _best_ov, best_cov_o, best_cov_s = max(
            candidates, key=lambda x: (x[1], max(x[2], x[3]))
        )
        if best_cov_s >= 0.30 or best_cov_o >= 0.30:
            ocr_adj[best_i].add(j)
            stt_adj[j].add(best_i)
        for i, _ov, cov_o, _cov_s in candidates:
            if cov_o >= 0.50:
                ocr_adj[i].add(j)
                stt_adj[j].add(i)

    if tolerance > 0:
        fallback_candidates: list[tuple[float, float, int, int]] = []
        tol_start = 0
        for i, o in enumerate(ocr):
            if ocr_adj[i]:
                continue
            while tol_start < len(stt) and prefix_max_end[tol_start] < o["start"] - tolerance:
                tol_start += 1
            for j in range(tol_start, len(stt)):
                st = stt[j]
                if stt_adj[j]:
                    continue
                if st["start"] - o["end"] > tolerance:
                    break
                gap = max(o["start"], st["start"]) - min(o["end"], st["end"])
                if gap <= tolerance:
                    sim = text_similarity(o["text"], st["text"])
                    if gap <= min(tolerance, 0.15) or sim >= 0.45:
                        fallback_candidates.append((gap, -sim, i, j))
        fallback_candidates.sort()
        for _gap, _neg_sim, i, j in fallback_candidates:
            if not ocr_adj[i] and not stt_adj[j]:
                ocr_adj[i].add(j)
                stt_adj[j].add(i)

    visited_ocr: set[int] = set()
    visited_stt: set[int] = set()
    components: list[tuple[list[int], list[int]]] = []

    for i in range(len(ocr)):
        if i in visited_ocr:
            continue
        ocr_idxs: list[int] = []
        stt_idxs: list[int] = []
        queue: deque[tuple[str, int]] = deque([("ocr", i)])
        visited_ocr.add(i)
        while queue:
            kind, idx = queue.popleft()
            if kind == "ocr":
                ocr_idxs.append(idx)
                for j in sorted(ocr_adj[idx]):
                    if j not in visited_stt:
                        visited_stt.add(j)
                        queue.append(("stt", j))
            else:
                stt_idxs.append(idx)
                for next_i in sorted(stt_adj[idx]):
                    if next_i not in visited_ocr:
                        visited_ocr.add(next_i)
                        queue.append(("ocr", next_i))
        components.append((ocr_idxs, stt_idxs))

    for j in range(len(stt)):
        if j not in visited_stt:
            components.append(([], [j]))

    def _component_sort_key(comp: tuple[list[int], list[int]]) -> tuple[float, float]:
        cues = [ocr[i] for i in comp[0]] + [stt[j] for j in comp[1]]
        return (min(c["start"] for c in cues), min(c["end"] for c in cues))

    components.sort(key=_component_sort_key)

    ocr_only_spans = [
        (min(ocr[i]["start"] for i in oi), max(ocr[i]["end"] for i in oi))
        for oi, si in components
        if oi and not si
    ]
    if not ocr_only_spans:
        speech_intervals = []
    else:
        speech_intervals = detect_speech_intervals(
            speaker_turns=speaker_turns,
            stt_segments=stt,
            audio_path=audio_path,
            query_spans=ocr_only_spans,
        )

    clusters: list[dict[str, Any]] = []
    for k, (ocr_idxs, stt_idxs) in enumerate(components):
        ocr_cues = [deepcopy(ocr[i]) for i in sorted(ocr_idxs)]
        stt_cues = [deepcopy(stt[j]) for j in sorted(stt_idxs)]
        all_cues = (*ocr_cues, *stt_cues)
        start = min(c["start"] for c in all_cues)
        end = max(c["end"] for c in all_cues)
        ocr_text = " ".join(c["text"].strip() for c in ocr_cues).strip()
        stt_text = " ".join(c["text"].strip() for c in stt_cues).strip()
        similarity = round(text_similarity(ocr_text, stt_text), 4) if (ocr_text and stt_text) else 0.0

        group, default_choice, needs_review = _classify_cluster(
            ocr_text,
            stt_text,
            similarity,
            start,
            end,
            speech_intervals,
            match_threshold=match_threshold,
            primary_source=primary_source,
        )
        clusters.append(
            {
                "id": f"c{k}",
                "group": group,
                "start": start,
                "end": end,
                "ocr_text": ocr_text,
                "stt_text": stt_text,
                "ocr_cues": ocr_cues,
                "stt_cues": stt_cues,
                "similarity": similarity,
                "default_choice": default_choice,
                "needs_review": needs_review,
            }
        )

    counts = {g: sum(1 for c in clusters if c["group"] == g) for g in GROUP_ORDER}
    return {
        "version": 1,
        "primary_source": primary_source,
        "counts": counts,
        "total_clusters": len(clusters),
        "clusters": clusters,
    }


def _default_choice_for_cluster(cluster: dict[str, Any], primary_source: str) -> str:
    """Return cluster's default_choice or infer a safe default from its group."""
    default = cluster.get("default_choice")
    if default in _VALID_CHOICES:
        return default
    group = cluster.get("group", "")
    if group == "agreed":
        return "ocr_text_stt_timing"
    if group == "conflict":
        return "use_ocr" if primary_source == "ocr" else "use_stt"
    if group == "stt_only":
        return "use_stt"
    if group == "ocr_only_speech":
        return "use_ocr"
    if group == "ocr_only_screen":
        return "skip_screen_text"
    return "skip"


def _resolve_cluster_choice(
    cluster: dict[str, Any],
    choices: dict[str, str],
    custom_texts: dict[str, str],
    preset: str,
    primary_source: str,
) -> str:
    """Resolve and validate the merge choice for a single cluster."""
    cid = str(cluster.get("id", ""))
    ocr_cues = cluster.get("ocr_cues") or []
    stt_cues = cluster.get("stt_cues") or []
    group = cluster.get("group", "")
    default_choice = _default_choice_for_cluster(cluster, primary_source)

    if cid in choices:
        choice = choices[cid]
    elif cid in custom_texts and str(custom_texts[cid] or "").strip():
        choice = "custom"
    elif preset == "prefer_ocr":
        if group == "agreed":
            choice = "ocr_text_stt_timing" if stt_cues else "use_ocr"
        elif group == "conflict":
            choice = "use_ocr"
        elif group == "ocr_only_screen":
            choice = "skip_screen_text"
        else:
            choice = default_choice
    elif preset == "prefer_stt":
        if group in {"agreed", "conflict"}:
            choice = "use_stt"
        elif group == "ocr_only_screen":
            choice = "skip_screen_text"
        else:
            choice = default_choice
    else:
        choice = default_choice

    if choice not in _VALID_CHOICES:
        choice = default_choice if default_choice in _VALID_CHOICES else "skip"

    if choice == "ocr_text_stt_timing":
        if not ocr_cues and stt_cues:
            return "use_stt"
        if ocr_cues and not stt_cues:
            return "use_ocr"
        if not ocr_cues and not stt_cues:
            return "skip"
    elif choice == "use_ocr" and not ocr_cues:
        return "use_stt" if stt_cues else "skip"
    elif choice == "use_stt" and not stt_cues:
        return "use_ocr" if ocr_cues else "skip"

    return choice


def merge_hybrid_clusters(
    clusters: list[dict[str, Any]],
    choices: dict[str, str] | None = None,
    *,
    custom_texts: dict[str, str] | None = None,
    preset: str = "balanced",
    primary_source: str = "ocr",
) -> dict[str, Any]:
    """Merge aligned clusters according to explicit choices, custom texts, and preset."""
    choice_map = dict(choices or {})
    custom_map = dict(custom_texts or {})
    segments: list[dict[str, Any]] = []
    screen_text_segments: list[dict[str, Any]] = []
    skipped_count = 0

    for cluster in clusters or ():
        cid = str(cluster.get("id", ""))
        ocr_cues = cluster.get("ocr_cues") or []
        stt_cues = cluster.get("stt_cues") or []
        choice = _resolve_cluster_choice(cluster, choice_map, custom_map, preset, primary_source)

        if choice == "ocr_text_stt_timing":
            if len(stt_cues) == 1 and len(ocr_cues) == 1:
                stt_cue = stt_cues[0]
                ocr_cue = ocr_cues[0]
                cue: dict[str, Any] = {
                    "start": float(stt_cue["start"]),
                    "end": float(stt_cue["end"]),
                    "text": str(ocr_cue["text"]).strip(),
                    "source": "hybrid",
                }
                speaker = stt_cue.get("speaker") if stt_cue.get("speaker") is not None else ocr_cue.get("speaker")
                if speaker is not None:
                    cue["speaker"] = deepcopy(speaker)
                if "words" in stt_cue:
                    cue["words"] = deepcopy(stt_cue["words"])
                elif "words" in ocr_cue:
                    cue["words"] = deepcopy(ocr_cue["words"])
                segments.append(cue)
            else:
                ocr_text = str(cluster.get("ocr_text") or "").strip()
                if not ocr_text:
                    ocr_text = " ".join(str(c.get("text", "")).strip() for c in ocr_cues).strip()
                segments.append(
                    {
                        "start": float(stt_cues[0]["start"]),
                        "end": float(stt_cues[-1]["end"]),
                        "text": ocr_text,
                        "source": "hybrid",
                    }
                )
        elif choice == "use_ocr":
            for c in ocr_cues:
                cue = deepcopy(c)
                cue["source"] = "hybrid_ocr"
                segments.append(cue)
        elif choice == "use_stt":
            for c in stt_cues:
                cue = deepcopy(c)
                cue["source"] = "hybrid_stt"
                segments.append(cue)
        elif choice == "custom":
            text = str(custom_map.get(cid, "")).strip()
            if text:
                segments.append(
                    {
                        "start": float(cluster["start"]),
                        "end": float(cluster["end"]),
                        "text": text,
                        "source": "manual",
                    }
                )
            else:
                skipped_count += 1
        elif choice in {"skip", "skip_screen_text"}:
            skipped_count += 1
            for c in ocr_cues:
                cue = deepcopy(c)
                cue["kind"] = "screen_text"
                cue["source"] = "ocr"
                screen_text_segments.append(cue)

    segments.sort(key=lambda s: (float(s["start"]), float(s["end"])))
    screen_text_segments.sort(key=lambda s: (float(s["start"]), float(s["end"])))

    return {
        "segments": segments,
        "screen_text_segments": screen_text_segments,
        "summary": {
            "dialogue_count": len(segments),
            "screen_text_count": len(screen_text_segments),
            "skipped_count": skipped_count,
        },
    }


def source_cache_path(project_root: str, source: str) -> Path:
    """Return path to per-source transcript cache JSON inside analysis/."""
    if source not in _VALID_SOURCES:
        raise ValueError(f"Unsupported transcript source: {source!r}")
    return Path(project_root) / "analysis" / f"transcript_{source}.json"


def save_source_transcript(
    project_root: str,
    source: str,
    segments: list[dict],
    *,
    engine: str = "",
    signature: str = "",
    extra: dict | None = None,
) -> str:
    """Atomically write per-source transcript cache JSON."""
    path = source_cache_path(project_root, source)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "version": 1,
        "source": source,
        "engine": str(engine or ""),
        "signature": str(signature or ""),
        "segments": deepcopy(list(segments or [])),
        "extra": deepcopy(dict(extra or {})),
    }
    ProjectService._write_json_atomically(str(path), payload)
    return str(path)


def load_source_transcript(project_root: str, source: str) -> dict[str, Any] | None:
    """Load per-source transcript cache JSON, returning None if missing or invalid."""
    path = source_cache_path(project_root, source)
    if not path.is_file():
        return None
    try:
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, json.JSONDecodeError, ValueError, TypeError):
        return None
    if not isinstance(data, dict) or not isinstance(data.get("segments"), list):
        return None
    return data


def hybrid_backup_path(project_root: str) -> Path:
    """Return path to the hybrid merge backup JSON inside analysis/."""
    return Path(project_root) / "analysis" / "hybrid_backup.json"


def save_hybrid_backup(
    project_root: str,
    *,
    pre_segments: list[dict],
    pre_translated_segments: list[dict] | None = None,
    pre_settings: dict | None = None,
) -> str:
    """Atomically write pre-merge project segments and settings backup."""
    path = hybrid_backup_path(project_root)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "version": 1,
        "pre_segments": deepcopy(list(pre_segments or [])),
        "pre_translated_segments": (
            deepcopy(list(pre_translated_segments))
            if pre_translated_segments is not None
            else None
        ),
        "pre_settings": deepcopy(dict(pre_settings or {})),
    }
    ProjectService._write_json_atomically(str(path), payload)
    return str(path)


def load_hybrid_backup(project_root: str) -> dict[str, Any] | None:
    """Load hybrid backup JSON, returning None if absent or invalid."""
    path = hybrid_backup_path(project_root)
    if not path.is_file():
        return None
    try:
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, json.JSONDecodeError, ValueError, TypeError):
        return None
    if not isinstance(data, dict) or not isinstance(data.get("pre_segments"), list):
        return None
    return data
