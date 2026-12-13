"""Cross-episode consistency checking, Find & Replace, and backup/restore for Series Memory."""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
import unicodedata
from uuid import uuid4

from services.character_workspace import load_workspace
from services.gui_project_bridge import GUIProjectBridge, uses_original_subtitles
from services.project_service import ProjectService
from services.series_memory import normalize_aliases
from subtitle_builder import generate_srt


_GENERIC_LOCAL_NAME_RE = re.compile(
    r"(?:speaker|character|nhân vật)[\s_\-]*\d+|unknown|unassigned",
    re.IGNORECASE,
)
_WORD_TOKEN_RE = re.compile(r"[^\W\d_]+", re.UNICODE)
_BACKUP_SETTING_KEYS = (
    "voice_signature",
    "translation_signature",
    "character_voice_dirty_cues",
    "queue_processing_ready",
)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _safe_id(value: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9_-]", "", str(value or ""))
    if not cleaned:
        raise ValueError("Invalid identifier.")
    return cleaned


def _norm_path(path: str) -> str:
    raw = str(path or "").strip()
    return os.path.normcase(os.path.abspath(raw)) if raw else ""


def _is_cjk_char(ch: str) -> bool:
    if not ch:
        return False
    code = ord(ch[0])
    return (
        0x3040 <= code <= 0x30FF
        or 0x3400 <= code <= 0x4DBF
        or 0x4E00 <= code <= 0x9FFF
    )


def build_search_pattern(
    query: str,
    *,
    match_case: bool = False,
    whole_word: bool = True,
) -> re.Pattern:
    """Compile a search regex respecting whole-word boundaries for non-CJK scripts."""
    q = str(query or "")
    if not q.strip():
        raise ValueError("Enter text to search.")
    pattern_text = re.escape(q)
    if whole_word:
        if re.match(r"\w", q[0], re.UNICODE) and not _is_cjk_char(q[0]):
            pattern_text = r"(?<!\w)" + pattern_text
        if re.match(r"\w", q[-1], re.UNICODE) and not _is_cjk_char(q[-1]):
            pattern_text = pattern_text + r"(?!\w)"
    flags = re.UNICODE | (0 if match_case else re.IGNORECASE)
    return re.compile(pattern_text, flags)


def replace_text(
    text: str,
    query: str,
    replacement: str,
    *,
    match_case: bool = False,
    whole_word: bool = True,
) -> tuple[str, int]:
    """Replace occurrences of query in text and return ``(updated_text, count)``."""
    pattern = build_search_pattern(query, match_case=match_case, whole_word=whole_word)
    replacement_text = str(replacement or "")
    return pattern.subn(lambda _m: replacement_text, str(text or ""))


def translation_digest(segments) -> str:
    """Return a canonical SHA-256 digest over cue timings and subtitle texts."""
    canonical = [
        [
            round(float((s or {}).get("start", 0.0) or 0.0), 3),
            round(float((s or {}).get("end", 0.0) or 0.0), 3),
            str((s or {}).get("text", "") or ""),
        ]
        for s in (segments or [])
    ]
    payload = json.dumps(canonical, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _running_queue_project_roots(workspace_root: str, project_service: ProjectService) -> set[str]:
    queue_path = Path(workspace_root) / "processing_queue.json"
    if not queue_path.is_file():
        return set()
    try:
        payload = json.loads(queue_path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return set()
    if isinstance(payload, dict):
        jobs = payload.get("jobs", [])
    elif isinstance(payload, list):
        jobs = payload
    else:
        return set()
    running: set[str] = set()
    for job in jobs:
        if isinstance(job, dict) and job.get("status") == "running" and job.get("video"):
            project_root = os.path.join(
                project_service.projects_root,
                project_service._build_project_id(job["video"]),
            )
            norm = _norm_path(project_root)
            if norm:
                running.add(norm)
    return running


def linked_series_projects(
    workspace_root: str,
    series_id: str,
    *,
    open_project_root: str = "",
    open_segments=None,
    open_translated_segments=None,
    busy_project_roots=None,
) -> list[dict]:
    """Discover and load all workspace projects linked to ``series_id``."""
    project_service = ProjectService(str(workspace_root))
    if not os.path.isdir(project_service.projects_root):
        return []
    open_norm = _norm_path(open_project_root)
    busy_norms = {_norm_path(p) for p in (busy_project_roots or ()) if p} | _running_queue_project_roots(
        str(workspace_root),
        project_service,
    )
    bridge = GUIProjectBridge(project_service)
    episodes: list[dict] = []

    try:
        entries = os.listdir(project_service.projects_root)
    except OSError:
        return []

    for entry in entries:
        project_root = os.path.join(project_service.projects_root, entry)
        state_path = os.path.join(project_root, "project.json")
        if not os.path.isfile(state_path):
            continue
        try:
            state = project_service.load_project(state_path)
        except (OSError, ValueError, TypeError):
            continue
        raw_binding = state.settings.get("series_memory_binding", {})
        binding = raw_binding if isinstance(raw_binding, dict) else {}
        workspace = load_workspace(project_root)
        ws_memory = workspace.get("series_memory")
        ws_series_id = ws_memory.get("id") if isinstance(ws_memory, dict) else None
        if binding.get("series_id") != series_id and ws_series_id != series_id:
            continue

        norm_root = _norm_path(project_root)
        is_open = bool(open_norm and norm_root == open_norm)
        is_running = norm_root in busy_norms
        if is_open and open_translated_segments is not None:
            transcript = deepcopy(list(open_segments or []))
            translated = deepcopy(list(open_translated_segments or []))
        else:
            ctx = bridge.load_context(state)
            transcript = ctx["current_segments"]
            translated = ctx["current_translated_segments"]

        episode_name = os.path.basename(state.input_video) if state.input_video else os.path.basename(project_root)
        episodes.append(
            {
                "project_id": state.project_id or entry,
                "project_root": project_root,
                "episode_name": episode_name,
                "input_video": state.input_video,
                "is_open": is_open,
                "is_running": is_running,
                "uses_original": uses_original_subtitles(state),
                "binding": binding,
                "workspace": workspace,
                "transcript": transcript,
                "translated": translated,
                "translation_digest": translation_digest(translated),
            }
        )

    episodes.sort(key=lambda ep: (ep["episode_name"].casefold(), ep["project_root"]))
    return episodes


def _strip_accents(text: str) -> str:
    mapped = str(text or "").replace("đ", "d").replace("Đ", "D")
    normalized = unicodedata.normalize("NFKD", mapped)
    return "".join(ch for ch in normalized if unicodedata.category(ch) != "Mn")


def _edit_distance_le1(a: str, b: str) -> bool:
    if a == b:
        return True
    la, lb = len(a), len(b)
    if abs(la - lb) > 1:
        return False
    if la > lb:
        a, b = b, a
        la, lb = lb, la
    i = 0
    j = 0
    edits = 0
    while i < la and j < lb:
        if a[i] == b[j]:
            i += 1
            j += 1
        else:
            edits += 1
            if edits > 1:
                return False
            if la == lb:
                i += 1
            j += 1
    return True


def _match_cue_text(cue_list, cue_idx: int, start: float, end: float, *, same_length: bool = False) -> str:
    if not cue_list:
        return ""
    if same_length and 0 <= cue_idx < len(cue_list):
        cue = cue_list[cue_idx] or {}
        t_start = float(cue.get("start", 0.0) or 0.0)
        if abs(t_start - start) <= 0.5:
            return str(cue.get("original_text") or cue.get("text") or "")
    matched = []
    for cue in cue_list:
        if not isinstance(cue, dict):
            continue
        t_start = float(cue.get("start", 0.0) or 0.0)
        t_end = float(cue.get("end", 0.0) or 0.0)
        if min(end, t_end) - max(start, t_start) > 0.02:
            text = str(cue.get("original_text") or cue.get("text") or "").strip()
            if text:
                matched.append(text)
    return " ".join(matched)


def _make_finding(
    ep: dict,
    *,
    cue_index: int,
    start: float,
    end: float,
    kind: str,
    rule_label: str,
    canonical: str,
    found_text: str,
    target_type: str,
    target_key: str,
    subtitle_text: str,
    reason: str,
) -> dict:
    return {
        "project_root": ep["project_root"],
        "project_id": ep["project_id"],
        "episode_name": ep["episode_name"],
        "cue_index": cue_index,
        "start": start,
        "end": end,
        "kind": kind,
        "rule_label": rule_label,
        "canonical": canonical,
        "found_text": found_text,
        "target_type": target_type,
        "target_key": target_key,
        "subtitle_text": subtitle_text,
        "reason": reason,
    }


def _check_glossary_findings(ep: dict, glossary_rules: list[dict]) -> list[dict]:
    findings: list[dict] = []
    if not glossary_rules:
        return findings
    transcript = ep["transcript"]
    translated = ep["translated"]
    same_length = len(transcript) == len(translated)
    for cue_idx, cue in enumerate(translated):
        sub_text = str((cue or {}).get("text", "") or "")
        if not sub_text.strip():
            continue
        start = round(float((cue or {}).get("start", 0.0) or 0.0), 3)
        end = round(float((cue or {}).get("end", 0.0) or 0.0), 3)
        source_text = _match_cue_text(transcript, cue_idx, start, end, same_length=same_length)
        if not source_text:
            continue
        for rule in glossary_rules:
            if not rule["source_pattern"].search(source_text):
                continue
            if any(p.search(sub_text) for p in rule["accepted_patterns"]):
                continue
            findings.append(
                _make_finding(
                    ep,
                    cue_index=cue_idx,
                    start=start,
                    end=end,
                    kind="glossary_mismatch",
                    rule_label=rule["rule_label"],
                    canonical=rule["translation"],
                    found_text="",
                    target_type="glossary",
                    target_key=rule["source"],
                    subtitle_text=sub_text,
                    reason="Source mentions glossary term without using preferred translation or accepted variant.",
                )
            )
    return findings


def _check_local_character_drift(ep: dict, characters: dict) -> list[dict]:
    findings: list[dict] = []
    speaker_map = ep["binding"].get("speaker_map") or {}
    profiles = ep["workspace"].get("profiles") or {}
    seen: set[tuple[str, int, str, str]] = set()
    for speaker, char_id in speaker_map.items():
        local_name = str(((profiles.get(speaker)) or {}).get("name") or "").strip()
        profile = characters.get(char_id, {})
        if not isinstance(profile, dict):
            continue
        canonical = str(profile.get("name") or "").strip()
        if not canonical or not local_name or _GENERIC_LOCAL_NAME_RE.fullmatch(local_name.casefold()):
            continue
        aliases = normalize_aliases(profile.get("aliases"), exclude=canonical)
        accepted = {canonical.casefold(), *(a.casefold() for a in aliases)}
        if local_name.casefold() in accepted:
            continue
        local_pattern = build_search_pattern(local_name, match_case=False, whole_word=True)
        for cue_idx, cue in enumerate(ep["translated"]):
            sub_text = str((cue or {}).get("text", "") or "")
            match = local_pattern.search(sub_text)
            if not match:
                continue
            found = match.group(0)
            dedup_key = (ep["project_root"], cue_idx, found.casefold(), char_id)
            if dedup_key in seen:
                continue
            seen.add(dedup_key)
            findings.append(
                _make_finding(
                    ep,
                    cue_index=cue_idx,
                    start=round(float((cue or {}).get("start", 0.0) or 0.0), 3),
                    end=round(float((cue or {}).get("end", 0.0) or 0.0), 3),
                    kind="character_variant",
                    rule_label=f"{local_name} -> {canonical}",
                    canonical=canonical,
                    found_text=found,
                    target_type="character",
                    target_key=char_id,
                    subtitle_text=sub_text,
                    reason="Subtitle uses episode-local character name instead of series canonical name.",
                )
            )
    return findings


def _check_name_variants(ep: dict, character_rules: list[dict]) -> list[dict]:
    findings: list[dict] = []
    if not character_rules:
        return findings
    seen: set[tuple[str, int, str, str]] = set()
    for cue_idx, cue in enumerate(ep["translated"]):
        sub_text = str((cue or {}).get("text", "") or "")
        if not sub_text.strip():
            continue
        tokens = _WORD_TOKEN_RE.findall(sub_text)
        if not tokens:
            continue
        start = round(float((cue or {}).get("start", 0.0) or 0.0), 3)
        end = round(float((cue or {}).get("end", 0.0) or 0.0), 3)
        for rule in character_rules:
            n_words = rule["n_words"]
            if len(tokens) < n_words:
                continue
            for idx in range(len(tokens) - n_words + 1):
                window = tokens[idx : idx + n_words]
                if not window[0][0].isupper():
                    continue
                span = " ".join(window) if n_words >= 2 else window[0]
                if span.casefold() in rule["accepted"]:
                    continue
                span_ascii = _strip_accents(span).casefold()
                canon_ascii = rule["canon_ascii"]
                if span_ascii == canon_ascii or (
                    len(canon_ascii) >= 6 and _edit_distance_le1(span_ascii, canon_ascii)
                ):
                    dedup_key = (ep["project_root"], cue_idx, span.casefold(), rule["char_id"])
                    if dedup_key in seen:
                        continue
                    seen.add(dedup_key)
                    findings.append(
                        _make_finding(
                            ep,
                            cue_index=cue_idx,
                            start=start,
                            end=end,
                            kind="name_variant",
                            rule_label=rule["canonical"],
                            canonical=rule["canonical"],
                            found_text=span,
                            target_type="character",
                            target_key=rule["char_id"],
                            subtitle_text=sub_text,
                            reason="Possible spelling or diacritic variant of series character name.",
                        )
                    )
    return findings


def check_series_consistency(
    workspace_root: str,
    series: dict,
    *,
    open_project_root: str = "",
    open_segments=None,
    open_translated_segments=None,
    busy_project_roots=None,
) -> dict:
    """Scan linked series episodes for glossary mismatches and character name variants."""
    series_id = series["id"]
    episodes = linked_series_projects(
        workspace_root,
        series_id,
        open_project_root=open_project_root,
        open_segments=open_segments,
        open_translated_segments=open_translated_segments,
        busy_project_roots=busy_project_roots,
    )

    glossary_rules: list[dict] = []
    for term in series.get("glossary", []) or []:
        if not isinstance(term, dict):
            continue
        source = str(term.get("source") or "").strip()
        translation = str(term.get("translation") or "").strip()
        if not source or not translation:
            continue
        accepted_terms = [translation, *normalize_aliases(term.get("aliases"), exclude=translation)]
        glossary_rules.append(
            {
                "source": source,
                "translation": translation,
                "rule_label": f"{source} -> {translation}",
                "source_pattern": build_search_pattern(source, match_case=False, whole_word=True),
                "accepted_patterns": [
                    build_search_pattern(val, match_case=False, whole_word=True)
                    for val in accepted_terms
                ],
            }
        )

    characters = series.get("characters") or {}
    character_rules: list[dict] = []
    for char_id, profile in characters.items():
        if not isinstance(profile, dict):
            continue
        canonical = str(profile.get("name") or "").strip()
        if not canonical or (len(canonical) < 4 and len(canonical.split()) < 2):
            continue
        aliases = normalize_aliases(profile.get("aliases"), exclude=canonical)
        accepted = {canonical.casefold(), *(a.casefold() for a in aliases)}
        character_rules.append(
            {
                "char_id": char_id,
                "canonical": canonical,
                "accepted": accepted,
                "n_words": len(canonical.split()),
                "canon_ascii": _strip_accents(canonical).casefold(),
            }
        )

    checked_count = 0
    findings: list[dict] = []
    for ep in episodes:
        if ep["uses_original"] or not ep["translated"]:
            continue
        checked_count += 1
        findings.extend(_check_glossary_findings(ep, glossary_rules))
        findings.extend(_check_local_character_drift(ep, characters))
        findings.extend(_check_name_variants(ep, character_rules))

    return {
        "series_id": series_id,
        "linked_episodes": len(episodes),
        "checked_episodes": checked_count,
        "findings": findings,
    }


def _find_episode_matches(translated: list[dict], pattern: re.Pattern, replacement: str) -> list[dict]:
    matches: list[dict] = []
    for cue_idx, cue in enumerate(translated):
        old_text = str((cue or {}).get("text", "") or "")
        new_text, count = pattern.subn(lambda _m: replacement, old_text)
        if count > 0:
            matches.append(
                {
                    "cue_index": cue_idx,
                    "start": round(float((cue or {}).get("start", 0.0) or 0.0), 3),
                    "end": round(float((cue or {}).get("end", 0.0) or 0.0), 3),
                    "before": old_text,
                    "after": new_text,
                    "count": count,
                }
            )
    return matches


def preview_series_replace(
    workspace_root: str,
    series_id: str,
    query: str,
    replacement: str,
    *,
    match_case: bool = False,
    whole_word: bool = True,
    open_project_root: str = "",
    open_segments=None,
    open_translated_segments=None,
    busy_project_roots=None,
) -> dict:
    """Preview cross-episode Find & Replace matches without modifying any project."""
    pattern = build_search_pattern(query, match_case=match_case, whole_word=whole_word)
    replacement_text = str(replacement or "")
    episodes = linked_series_projects(
        workspace_root,
        series_id,
        open_project_root=open_project_root,
        open_segments=open_segments,
        open_translated_segments=open_translated_segments,
        busy_project_roots=busy_project_roots,
    )

    episode_previews: list[dict] = []
    for ep in episodes:
        if ep["uses_original"] or not ep["translated"]:
            continue
        matches = _find_episode_matches(ep["translated"], pattern, replacement_text)
        if not matches:
            continue
        episode_previews.append(
            {
                "project_id": ep["project_id"],
                "project_root": ep["project_root"],
                "episode_name": ep["episode_name"],
                "input_video": ep["input_video"],
                "is_open": ep["is_open"],
                "is_running": ep["is_running"],
                "translation_digest": ep["translation_digest"],
                "matches": matches,
                "match_count": sum(m["count"] for m in matches),
                "cue_count": len(matches),
            }
        )

    return {
        "series_id": series_id,
        "query": str(query),
        "replacement": replacement_text,
        "match_case": bool(match_case),
        "whole_word": bool(whole_word),
        "episodes": episode_previews,
        "total_matches": sum(ep["match_count"] for ep in episode_previews),
        "total_cues": sum(ep["cue_count"] for ep in episode_previews),
        "total_episodes": len(episode_previews),
    }


def _backup_dir(workspace_root: str, series_id: str) -> Path:
    return Path(workspace_root) / "series_memory" / "backups" / _safe_id(series_id)


def _write_text_atomically(path: str, content: str) -> None:
    parent = os.path.dirname(os.path.abspath(path))
    os.makedirs(parent, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=parent,
            prefix=".series-restore-",
            suffix=".tmp",
            delete=False,
        ) as handle:
            temporary = handle.name
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        if temporary and os.path.exists(temporary):
            os.unlink(temporary)


def _collect_pre_files(state, project_root: str) -> list[dict]:
    if state is None:
        candidates = [
            os.path.join(project_root, "translation", "translation_final.json"),
            os.path.join(project_root, "translation", "translation_refined.json"),
            os.path.join(project_root, "translation", "translation_raw.json"),
        ]
    else:
        candidates = [
            state.artifacts.get("translation_final") or "",
            os.path.join(project_root, "translation", "translation_final.json"),
            state.artifacts.get("translation_refined") or "",
            os.path.join(project_root, "translation", "translation_refined.json"),
            state.artifacts.get("translation_raw") or "",
            os.path.join(project_root, "translation", "translation_raw.json"),
            state.artifacts.get("subtitle_translated_srt") or state.artifacts.get("srt_translated") or "",
        ]
    seen: set[str] = set()
    files: list[dict] = []
    for raw_path in candidates:
        path = str(raw_path or "").strip()
        if not path:
            continue
        norm = _norm_path(path)
        if norm in seen:
            continue
        seen.add(norm)
        if os.path.isfile(path):
            files.append(
                {
                    "path": path,
                    "existed": True,
                    "content": Path(path).read_text(encoding="utf-8"),
                }
            )
        else:
            files.append(
                {
                    "path": path,
                    "existed": False,
                    "content": None,
                }
            )
    return files


def _capture_pre_settings(state) -> tuple[dict, dict]:
    if state is None:
        return {}, {}
    values = {k: deepcopy(state.settings.get(k)) for k in _BACKUP_SETTING_KEYS}
    present = {k: (k in state.settings) for k in _BACKUP_SETTING_KEYS}
    return values, present


def _prune_manual_highlights(seg: dict, new_text: str) -> None:
    new_lower = str(new_text or "").casefold()
    highlights = seg.get("manual_highlights")
    if isinstance(highlights, list):
        seg["manual_highlights"] = [
            phrase
            for phrase in highlights
            if isinstance(phrase, str) and phrase and phrase.casefold() in new_lower
        ]
    meta = seg.get("metadata")
    if isinstance(meta, dict) and isinstance(meta.get("manual_highlights"), list):
        meta["manual_highlights"] = [
            phrase
            for phrase in meta["manual_highlights"]
            if isinstance(phrase, str) and phrase and phrase.casefold() in new_lower
        ]


def _apply_disk_episode(
    project_service: ProjectService,
    bridge: GUIProjectBridge,
    state,
    ctx: dict,
    matches: list[dict],
) -> str:
    updated = deepcopy(ctx["current_translated_segments"])
    existing_models = ctx.get("current_translated_segment_models") or []
    replacements_by_idx = {m["cue_index"]: m["after"] for m in matches}

    for idx, seg in enumerate(updated):
        if existing_models and idx < len(existing_models):
            if existing_models[idx].refined_translation:
                seg["polished"] = True
                seg["refined_translation"] = existing_models[idx].refined_translation
        if idx not in replacements_by_idx:
            if existing_models and idx < len(existing_models) and existing_models[idx].voice_file:
                seg.setdefault("voice_file", existing_models[idx].voice_file)
            continue
        new_text = replacements_by_idx[idx]
        seg["text"] = new_text
        seg["subtitle_vi"] = new_text
        seg["final_text"] = new_text
        seg["tts_text"] = new_text
        if seg.get("polished"):
            seg["refined_translation"] = new_text
        seg.pop("dubbing_vi", None)
        _prune_manual_highlights(seg, new_text)

    changed_indices = set(replacements_by_idx)
    dirty_group_ids = {
        str((updated[idx] or {}).get("tts_group_id") or "").strip()
        for idx in changed_indices
        if 0 <= idx < len(updated)
    } - {""}
    dirty_indices = set(changed_indices)
    if dirty_group_ids:
        for idx, seg in enumerate(updated):
            gid = str((seg or {}).get("tts_group_id") or "").strip()
            if gid and gid in dirty_group_ids:
                dirty_indices.add(idx)

    for idx in dirty_indices:
        if not (0 <= idx < len(updated)):
            continue
        seg = updated[idx]
        seg["_tts_dirty"] = True
        seg["voice_edited"] = False
        seg.pop("_wav_path", None)
        seg.pop("pre_speed_ratio", None)
        meta = seg.get("metadata")
        if isinstance(meta, dict):
            meta["_tts_dirty"] = True
            meta.pop("_wav_path", None)
            meta.pop("pre_speed_ratio", None)

    srt_path = state.artifacts.get("subtitle_translated_srt") or state.artifacts.get("srt_translated") or ""
    has_existing_srt = bool(srt_path and os.path.isfile(srt_path))
    base_models = ctx["current_segment_models"] or existing_models
    models = bridge.persist_translation(
        state,
        base_models,
        updated,
        srt_path=srt_path if has_existing_srt else "",
    )
    if has_existing_srt:
        generate_srt(models, srt_path)

    state.set_setting("voice_signature", "")
    existing_dirty = state.settings.get("character_voice_dirty_cues")
    merged_dirty = set()
    if isinstance(existing_dirty, list):
        for item in existing_dirty:
            try:
                merged_dirty.add(int(item))
            except (TypeError, ValueError):
                pass
    merged_dirty.update(dirty_indices)
    state.set_setting("character_voice_dirty_cues", sorted(merged_dirty))
    if state.mode in {"voice", "both"} and state.settings.get("queue_processing_ready") is True:
        state.set_setting("queue_processing_ready", False)
    project_service.save_project(state)

    return translation_digest([model.to_subtitle_dict() for model in models])


def apply_series_replace(
    workspace_root: str,
    preview: dict,
    selected_cues_by_project=None,
    *,
    selected_project_roots=None,
    open_project_root: str = "",
    open_translated_segments=None,
    open_apply_callback=None,
    busy_project_roots=None,
) -> dict:
    """Apply previewed replacements with running/changed checks and atomic backups."""
    series_id = preview["series_id"]
    pattern = build_search_pattern(
        preview["query"],
        match_case=bool(preview.get("match_case", False)),
        whole_word=bool(preview.get("whole_word", True)),
    )
    replacement_text = str(preview.get("replacement", "") or "")
    selected_cues_norms = None
    if selected_cues_by_project is not None:
        selected_cues_norms = {
            _norm_path(p): {int(i) for i in (cues or [])}
            for p, cues in selected_cues_by_project.items()
            if p and cues
        }
        selected_norms = set(selected_cues_norms.keys())
    elif selected_project_roots is not None:
        selected_norms = {_norm_path(p) for p in selected_project_roots if p}
    else:
        selected_norms = None

    project_service = ProjectService(str(workspace_root))
    bridge = GUIProjectBridge(project_service)
    open_norm = _norm_path(open_project_root)
    busy_norms = {_norm_path(p) for p in (busy_project_roots or ()) if p} | _running_queue_project_roots(
        str(workspace_root),
        project_service,
    )

    skipped: list[dict] = []
    targets: list[dict] = []

    for ep_preview in preview.get("episodes", []) or []:
        project_root = ep_preview["project_root"]
        norm_root = _norm_path(project_root)
        episode_name = ep_preview.get("episode_name") or os.path.basename(project_root)
        project_id = ep_preview.get("project_id", "")

        if selected_norms is not None and norm_root not in selected_norms:
            continue

        if norm_root in busy_norms or ep_preview.get("is_running"):
            skipped.append(
                {
                    "project_root": project_root,
                    "project_id": project_id,
                    "episode_name": episode_name,
                    "reason": "Project is currently running.",
                }
            )
            continue

        is_open = bool(open_norm and norm_root == open_norm)
        state_path = project_service.project_file(project_root)
        state = None
        if os.path.isfile(state_path):
            try:
                state = project_service.load_project(state_path)
            except (OSError, ValueError, TypeError):
                state = None

        if is_open:
            if open_apply_callback is None:
                skipped.append(
                    {
                        "project_root": project_root,
                        "project_id": project_id,
                        "episode_name": episode_name,
                        "reason": "Open project apply callback is unavailable.",
                    }
                )
                continue
            if open_translated_segments is not None:
                current_open = list(open_translated_segments)
                if translation_digest(current_open) != ep_preview.get("translation_digest"):
                    skipped.append(
                        {
                            "project_root": project_root,
                            "project_id": project_id,
                            "episode_name": episode_name,
                            "reason": "Open project changed since preview.",
                        }
                    )
                    continue
                matches = _find_episode_matches(current_open, pattern, replacement_text)
                pre_translated = deepcopy(current_open)
            else:
                matches = deepcopy(ep_preview.get("matches") or [])
                ctx = bridge.load_context(state) if state is not None else {}
                pre_translated = deepcopy(ctx.get("current_translated_segments") or [])
            if selected_cues_norms is not None:
                allowed_cues = selected_cues_norms.get(norm_root, set())
                matches = [m for m in matches if m["cue_index"] in allowed_cues]
            if not matches:
                continue
            pre_settings, pre_settings_present = _capture_pre_settings(state)
            targets.append(
                {
                    "is_open": True,
                    "state": state,
                    "ctx": None,
                    "matches": matches,
                    "cue_replacements": {m["cue_index"]: m["after"] for m in matches},
                    "entry": {
                        "project_id": project_id,
                        "project_root": project_root,
                        "episode_name": episode_name,
                        "is_open": True,
                        "pre_digest": ep_preview.get("translation_digest", ""),
                        "post_apply_digest": "",
                        "pre_translated": pre_translated,
                        "pre_settings": pre_settings,
                        "pre_settings_present": pre_settings_present,
                        "pre_artifacts": deepcopy(state.artifacts) if state is not None else {},
                        "pre_steps": deepcopy(state.steps) if state is not None else {},
                        "pre_files": _collect_pre_files(state, project_root),
                        "matches": matches,
                    },
                }
            )
            continue

        if state is None:
            skipped.append(
                {
                    "project_root": project_root,
                    "project_id": project_id,
                    "episode_name": episode_name,
                    "reason": "Project file could not be loaded.",
                }
            )
            continue

        ctx = bridge.load_context(state)
        translated = ctx["current_translated_segments"]
        if translation_digest(translated) != ep_preview.get("translation_digest"):
            skipped.append(
                {
                    "project_root": project_root,
                    "project_id": project_id,
                    "episode_name": episode_name,
                    "reason": "Project changed on disk since preview.",
                }
            )
            continue

        matches = _find_episode_matches(translated, pattern, replacement_text)
        if selected_cues_norms is not None:
            allowed_cues = selected_cues_norms.get(norm_root, set())
            matches = [m for m in matches if m["cue_index"] in allowed_cues]
        if not matches:
            continue
        pre_settings, pre_settings_present = _capture_pre_settings(state)
        targets.append(
            {
                "is_open": False,
                "state": state,
                "ctx": ctx,
                "matches": matches,
                "entry": {
                    "project_id": project_id,
                    "project_root": project_root,
                    "episode_name": episode_name,
                    "is_open": False,
                    "pre_digest": ep_preview.get("translation_digest", ""),
                    "post_apply_digest": "",
                    "pre_translated": deepcopy(translated),
                    "pre_settings": pre_settings,
                    "pre_settings_present": pre_settings_present,
                    "pre_artifacts": deepcopy(state.artifacts),
                    "pre_steps": deepcopy(state.steps),
                    "pre_files": _collect_pre_files(state, project_root),
                    "matches": matches,
                },
            }
        )

    if not targets:
        return {
            "backup_id": "",
            "backup_path": "",
            "updated_projects": 0,
            "updated_cues": 0,
            "skipped": skipped,
        }

    backup_dir = _backup_dir(workspace_root, series_id)
    backup_dir.mkdir(parents=True, exist_ok=True)
    backup_id = f"{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}_{uuid4().hex[:8]}"
    backup_path = backup_dir / f"{backup_id}.json"
    backup_payload = {
        "version": 1,
        "backup_id": backup_id,
        "series_id": series_id,
        "query": str(preview["query"]),
        "replacement": replacement_text,
        "match_case": bool(preview.get("match_case", False)),
        "whole_word": bool(preview.get("whole_word", True)),
        "created_at": _utc_now_iso(),
        "restored_at": "",
        "episodes": [target["entry"] for target in targets],
    }
    ProjectService._write_json_atomically(str(backup_path), backup_payload)

    updated_projects = 0
    updated_cues = 0
    mutated_entries: list[dict] = []
    for target in targets:
        entry = target["entry"]
        try:
            if target["is_open"]:
                post_digest = str(open_apply_callback(target["cue_replacements"]) or "")
            else:
                post_digest = _apply_disk_episode(
                    project_service,
                    bridge,
                    target["state"],
                    target["ctx"],
                    target["matches"],
                )
        except Exception as exc:
            skipped.append(
                {
                    "project_root": entry["project_root"],
                    "project_id": entry["project_id"],
                    "episode_name": entry["episode_name"],
                    "reason": str(exc) or "Failed to apply replacements.",
                }
            )
            continue

        entry["post_apply_digest"] = post_digest
        mutated_entries.append(entry)
        updated_projects += 1
        updated_cues += len(target["matches"])

    if updated_projects == 0:
        if backup_path.exists():
            backup_path.unlink()
        return {
            "backup_id": "",
            "backup_path": "",
            "updated_projects": 0,
            "updated_cues": 0,
            "skipped": skipped,
        }

    backup_payload["episodes"] = mutated_entries
    ProjectService._write_json_atomically(str(backup_path), backup_payload)
    print(
        f"[Series Replace] series={series_id} backup={backup_id} "
        f"updated_projects={updated_projects} updated_cues={updated_cues} skipped={len(skipped)}",
        flush=True,
    )
    return {
        "backup_id": backup_id,
        "backup_path": str(backup_path),
        "updated_projects": updated_projects,
        "updated_cues": updated_cues,
        "skipped": skipped,
    }


def list_replace_backups(workspace_root: str, series_id: str) -> list[dict]:
    """List available Series Replace backups for ``series_id``, newest first."""
    backup_dir = _backup_dir(workspace_root, series_id)
    if not backup_dir.is_dir():
        return []
    backups: list[dict] = []
    for path in backup_dir.glob("*.json"):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError):
            continue
        if not isinstance(data, dict) or not data.get("backup_id"):
            continue
        item = dict(data)
        item["backup_path"] = str(path)
        item["episode_count"] = len(data.get("episodes") or [])
        backups.append(item)
    backups.sort(key=lambda b: (str(b.get("created_at") or ""), str(b.get("backup_id") or "")), reverse=True)
    return backups


def _restore_disk_episode(project_service: ProjectService, entry: dict) -> None:
    for item in entry.get("pre_files") or []:
        fpath = str(item.get("path") or "").strip()
        if not fpath:
            continue
        if item.get("existed"):
            _write_text_atomically(fpath, str(item.get("content") or ""))
        elif os.path.exists(fpath):
            os.unlink(fpath)

    project_root = entry["project_root"]
    state = project_service.load_project(project_service.project_file(project_root))
    pre_settings = entry.get("pre_settings") or {}
    pre_present = entry.get("pre_settings_present")
    for key in _BACKUP_SETTING_KEYS:
        if isinstance(pre_present, dict):
            if pre_present.get(key):
                state.settings[key] = deepcopy(pre_settings.get(key))
            else:
                state.settings.pop(key, None)
        elif key in pre_settings and pre_settings[key] is not None:
            state.settings[key] = deepcopy(pre_settings[key])
        else:
            state.settings.pop(key, None)
    if isinstance(entry.get("pre_artifacts"), dict):
        state.artifacts = deepcopy(entry["pre_artifacts"])
    if isinstance(entry.get("pre_steps"), dict):
        state.steps = deepcopy(entry["pre_steps"])
    project_service.save_project(state)


def restore_replace_backup(
    workspace_root: str,
    series_id: str,
    backup_id: str,
    *,
    open_project_root: str = "",
    open_translated_segments=None,
    open_restore_callback=None,
    busy_project_roots=None,
) -> dict:
    """Restore pre-apply files and project settings from a recorded backup."""
    backup_path = _backup_dir(workspace_root, series_id) / f"{_safe_id(backup_id)}.json"
    if not backup_path.is_file():
        raise FileNotFoundError("Replace backup not found.")
    backup_data = json.loads(backup_path.read_text(encoding="utf-8"))
    if not isinstance(backup_data, dict) or not isinstance(backup_data.get("episodes"), list):
        raise ValueError("Invalid replace backup.")

    project_service = ProjectService(str(workspace_root))
    bridge = GUIProjectBridge(project_service)
    open_norm = _norm_path(open_project_root)
    busy_norms = {_norm_path(p) for p in (busy_project_roots or ()) if p} | _running_queue_project_roots(
        str(workspace_root),
        project_service,
    )

    restored_projects = 0
    skipped: list[dict] = []

    for entry in backup_data["episodes"]:
        project_root = entry.get("project_root", "")
        norm_root = _norm_path(project_root)
        episode_name = entry.get("episode_name") or os.path.basename(project_root)
        project_id = entry.get("project_id", "")

        if norm_root in busy_norms:
            skipped.append(
                {
                    "project_root": project_root,
                    "project_id": project_id,
                    "episode_name": episode_name,
                    "reason": "Project is currently running.",
                }
            )
            continue

        is_open = bool(open_norm and norm_root == open_norm)
        if is_open and open_translated_segments is not None:
            current_digest = translation_digest(open_translated_segments)
        else:
            state_path = project_service.project_file(project_root)
            if not os.path.isfile(state_path):
                skipped.append(
                    {
                        "project_root": project_root,
                        "project_id": project_id,
                        "episode_name": episode_name,
                        "reason": "Project file no longer exists.",
                    }
                )
                continue
            state = project_service.load_project(state_path)
            ctx = bridge.load_context(state)
            current_digest = translation_digest(ctx["current_translated_segments"])

        if current_digest != entry.get("post_apply_digest"):
            skipped.append(
                {
                    "project_root": project_root,
                    "project_id": project_id,
                    "episode_name": episode_name,
                    "reason": "Project was edited after this replacement.",
                }
            )
            continue

        if is_open:
            if open_restore_callback is None:
                skipped.append(
                    {
                        "project_root": project_root,
                        "project_id": project_id,
                        "episode_name": episode_name,
                        "reason": "Open project restore callback is unavailable.",
                    }
                )
                continue
            open_restore_callback(entry)
            restored_projects += 1
        else:
            _restore_disk_episode(project_service, entry)
            restored_projects += 1

    if restored_projects > 0:
        backup_data["restored_at"] = _utc_now_iso()
        ProjectService._write_json_atomically(str(backup_path), backup_data)

    print(
        f"[Series Replace Restore] series={series_id} backup={backup_id} "
        f"restored_projects={restored_projects} skipped={len(skipped)}",
        flush=True,
    )
    return {
        "backup_id": backup_id,
        "backup_path": str(backup_path),
        "restored_projects": restored_projects,
        "restored_at": backup_data.get("restored_at", ""),
        "skipped": skipped,
    }
