import json
import math
import os
import re

_SPEAKER_PREFIX_RE = re.compile(
    r"^\s*\[(?:SPEAKER_[^\]]*|Speaker\s+[^\]]*)\]\s*:?\s*",
    re.IGNORECASE,
)
_PUNCT_AND_SPACE_RE = re.compile(r"[\s，。！？,.!?…~～、：:;；\"'“”‘’]+")


def is_onboarding_sample_project(project_root: str = "") -> bool:
    """Return True when project_root belongs to the bundled _onboarding_sample project."""
    root = str(project_root or "").strip()
    if not root:
        return False
    project_file = os.path.join(root, "project.json")
    if not os.path.isfile(project_file):
        return False
    try:
        with open(project_file, "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError, TypeError):
        return False
    if not isinstance(data, dict):
        return False
    input_video = str(data.get("input_video") or "").strip()
    if not input_video:
        return False
    parent_dir = os.path.basename(os.path.dirname(os.path.normpath(input_video))).lower()
    return parent_dir == "_onboarding_sample"


def _normalize_cue_key(text: str) -> str:
    """Strip speaker tags, punctuation, and whitespace for resilient cue matching."""
    cleaned = _SPEAKER_PREFIX_RE.sub("", str(text or ""))
    cleaned = _PUNCT_AND_SPACE_RE.sub("", cleaned)
    return cleaned.lower()


def normalize_sample_target_lang(target_lang: str) -> str:
    """Normalize supported sample bundle target language codes to 'vi', 'en', or ''."""
    normalized = str(target_lang or "").strip().lower().replace("_", "-")
    if normalized in ("vi", "vi-vn", "vietnamese"):
        return "vi"
    if normalized in ("en", "en-us", "en-gb", "english"):
        return "en"
    return ""


def _resolve_sample_asset_file(asset_file: str | None = None) -> str:
    if asset_file:
        return str(asset_file)
    try:
        import runtime_paths
    except ImportError:
        from app import runtime_paths
    return runtime_paths.asset_path("sample", "sample_translations.json")


def _build_engine_map(entries: list, lang: str) -> dict[str, str]:
    mapping: dict[str, str] = {}
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        key = _normalize_cue_key(entry.get("source", ""))
        translated = str(entry.get(lang) or "").strip()
        if key and translated:
            mapping[key] = translated
    return mapping


def resolve_sample_translations(
    source_texts: list[str],
    target_lang: str,
    *,
    asset_file: str | None = None,
) -> list[str] | None:
    """Resolve pre-translated lines for the onboarding sample project when matched."""
    lang = normalize_sample_target_lang(target_lang)
    if not lang or not source_texts:
        return None

    json_path = _resolve_sample_asset_file(asset_file)
    if not json_path or not os.path.isfile(json_path):
        return None

    try:
        with open(json_path, "r", encoding="utf-8") as handle:
            payload = json.load(handle)
    except (OSError, ValueError, TypeError):
        return None

    if not isinstance(payload, dict):
        return None

    engine_lists: list[tuple[list, dict[str, str]]] = []
    combined_map: dict[str, str] = {}
    for engine_key in ("ocr", "sensevoice"):
        raw_entries = payload.get(engine_key)
        entries = raw_entries if isinstance(raw_entries, list) else []
        eng_map = _build_engine_map(entries, lang)
        engine_lists.append((entries, eng_map))
        combined_map.update(eng_map)

    source_keys = [_normalize_cue_key(line) for line in source_texts]

    for entries, eng_map in engine_lists:
        if len(source_keys) == len(entries) and entries:
            if all(key and key in eng_map for key in source_keys):
                return [eng_map[key] for key in source_keys]

    if all(key and key in combined_map for key in source_keys):
        return [combined_map[key] for key in source_keys]

    for entries, eng_map in engine_lists:
        if len(source_keys) != len(entries) or not entries:
            continue
        threshold = math.ceil(len(entries) * 0.7)
        matches = 0
        resolved: list[str] = []
        valid = True
        for idx, key in enumerate(source_keys):
            entry = entries[idx] if isinstance(entries[idx], dict) else {}
            entry_key = _normalize_cue_key(entry.get("source", ""))
            entry_text = str(entry.get(lang) or "").strip()

            if key and (key == entry_key or key in eng_map or key in combined_map):
                matches += 1

            if key and key == entry_key and entry_text:
                line = entry_text
            elif key and key in eng_map:
                line = eng_map[key]
            elif key and key in combined_map:
                line = combined_map[key]
            else:
                line = entry_text

            if not line:
                valid = False
                break
            resolved.append(line)

        if valid and matches >= threshold:
            return resolved

    return None
