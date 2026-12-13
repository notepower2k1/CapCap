"""Explicit, portable character/terminology snapshots shared between episodes."""
from copy import deepcopy
from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import unicodedata
from uuid import UUID, uuid4

from services.character_workspace import source_signature
from services.project_service import ProjectService


PROFILE_FIELDS = ("name", "gender", "role", "description")
RELATION_FIELDS = ("self", "address", "relationship")
PRONUNCIATION_KEY_FIELDS = ("acronym", "original", "word", "source", "text", "key")
PRONUNCIATION_VALUE_FIELDS = (
    "transliteration",
    "pronunciation",
    "vietnamese_pronunciation",
    "replacement",
    "value",
)


def language_key(language):
    return str(language or "").strip().lower().replace("_", "-").split("-", 1)[0]


def _norm_key(value):
    return " ".join(unicodedata.normalize("NFKC", str(value or "")).casefold().split())


def normalize_aliases(values, *, exclude="") -> list[str]:
    if values is None:
        return []
    if isinstance(values, str):
        raw_items = re.split(r"[,;\n]+", values)
    else:
        raw_items = list(values)
    excluded = _norm_key(exclude)
    result = []
    seen = set()
    for item in raw_items:
        text = str(item or "").strip()
        if not text:
            continue
        key = _norm_key(text)
        if not key or key == excluded or key in seen:
            continue
        seen.add(key)
        result.append(text)
    return result


def _id(value):
    try:
        return UUID(str(value)).hex
    except (ValueError, TypeError, AttributeError) as exc:
        raise ValueError("Invalid series ID.") from exc


class SeriesMemoryStore:
    def __init__(self, workspace_root):
        self.directory = Path(workspace_root) / "series_memory"

    def path(self, series_id):
        return self.directory / f"{_id(series_id)}.json"

    def list(self):
        result = []
        for path in self.directory.glob("*.json"):
            try:
                result.append(self.load(path.stem))
            except (OSError, ValueError, TypeError):
                print("[Series Memory] Ignoring unreadable record.", flush=True)
        return sorted(result, key=lambda item: item["name"].casefold())

    def load(self, series_id):
        data = json.loads(self.path(series_id).read_text(encoding="utf-8"))
        return self._validate(data, series_id)

    @staticmethod
    def _validate(data, series_id):
        if (not isinstance(data, dict) or data.get("version") != 1
                or data.get("id") != _id(series_id) or type(data.get("revision")) is not int
                or not isinstance(data.get("name"), str) or not data["name"].strip()
                or not isinstance(data.get("target_language"), str) or not language_key(data["target_language"])
                or not isinstance(data.get("notes"), str) or not isinstance(data.get("glossary"), list)
                or not isinstance(data.get("characters"), dict)):
            raise ValueError("Invalid series memory.")
        seen_terms = set()
        for term in data["glossary"]:
            if not isinstance(term, dict) or any(not isinstance(term.get(k), str) or not term[k].strip()
                                                  for k in ("source", "translation")):
                raise ValueError("Invalid series terminology.")
            key = term["source"].strip().casefold()
            if key in seen_terms:
                raise ValueError("Each original term must appear only once.")
            seen_terms.add(key)
            if "aliases" in term:
                aliases = term["aliases"]
                if not isinstance(aliases, list) or any(not isinstance(a, str) or not a.strip() for a in aliases):
                    raise ValueError("Invalid series terminology aliases.")
                alias_keys = {_norm_key(a) for a in aliases}
                if len(alias_keys) != len(aliases) or _norm_key(term["translation"]) in alias_keys:
                    raise ValueError("Duplicate or conflicting terminology alias.")
        for character, profile in data["characters"].items():
            if _id(character) != character or not isinstance(profile, dict):
                raise ValueError("Invalid series character.")
            if any(not isinstance(profile.get(key, ""), str) for key in PROFILE_FIELDS):
                raise ValueError("Invalid series character profile.")
            if "aliases" in profile:
                aliases = profile["aliases"]
                if not isinstance(aliases, list) or any(not isinstance(a, str) or not a.strip() for a in aliases):
                    raise ValueError("Invalid series character aliases.")
                alias_keys = {_norm_key(a) for a in aliases}
                canon_key = _norm_key(profile.get("name", ""))
                if len(alias_keys) != len(aliases) or (canon_key and canon_key in alias_keys):
                    raise ValueError("Duplicate character alias.")
            samples = profile.get("voice_samples", [])
            if "voice_samples" in profile:
                from services.speaker_identity import MAX_SAMPLES, valid_sample
                if not isinstance(samples, list) or len(samples) > MAX_SAMPLES or not all(valid_sample(sample) for sample in samples):
                    raise ValueError("Invalid series voice samples.")
            relations = profile.get("relations", {})
            if not isinstance(relations, dict):
                raise ValueError("Invalid series relations.")
            for other, rule in relations.items():
                if other not in data["characters"] or other == character or not isinstance(rule, dict):
                    raise ValueError("Invalid series relation target.")
                if any(not isinstance(rule.get(key, ""), str) for key in RELATION_FIELDS):
                    raise ValueError("Invalid series addressing rule.")
        if "pronunciation_dictionary" in data and data["pronunciation_dictionary"] is not None:
            pron_dict = data["pronunciation_dictionary"]
            if not isinstance(pron_dict, dict):
                raise ValueError("Invalid series pronunciation dictionary.")
            for bucket in ("acronyms", "non_vietnamese_words"):
                if bucket not in pron_dict:
                    continue
                entries = pron_dict[bucket]
                if not isinstance(entries, list):
                    raise ValueError("Invalid series pronunciation dictionary.")
                for entry in entries:
                    if not isinstance(entry, dict):
                        raise ValueError("Invalid series pronunciation dictionary.")
                    has_key = any(
                        isinstance(entry.get(field), str) and entry[field].strip()
                        for field in PRONUNCIATION_KEY_FIELDS
                    )
                    has_value = any(
                        isinstance(entry.get(field), str) and entry[field].strip()
                        for field in PRONUNCIATION_VALUE_FIELDS
                    )
                    if not has_key or not has_value:
                        raise ValueError("Invalid series pronunciation dictionary.")
        return data

    def create(self, name, target_language):
        data = self._new_record(name, target_language)
        return self.save(data, expected_revision=0)

    @staticmethod
    def _new_record(name, target_language):
        return dict(version=1, id=uuid4().hex, revision=0, name=str(name).strip(),
                    target_language=language_key(target_language), notes="", glossary=[], characters={})

    def create_from_workspace(self, name, target_language, workspace, *, voice_samples=None):
        data, mapping = publish_profiles(self._new_record(name, target_language), workspace, {},
                                          create_speakers=list(workspace.get("profiles", {})))
        if voice_samples:
            from services.speaker_identity import enroll_samples
            data = enroll_samples(data, mapping, voice_samples)
        return self.save(data, expected_revision=0), mapping

    def save(self, data, *, expected_revision):
        data = deepcopy(data)
        self._validate(data, data.get("id"))
        with self._write_lock():
            path = self.path(data["id"])
            current = self.load(data["id"]) if path.exists() else None
            revision = current["revision"] if current else 0
            if revision != expected_revision:
                raise ValueError("Series memory changed. Reopen it before saving.")
            data["name"] = data["name"].strip()
            data["revision"] = revision + 1
            ProjectService._write_json_atomically(str(path), data)
        print(f'[Series Memory] Saved id={data["id"]} revision={data["revision"]} characters={len(data["characters"])}', flush=True)
        return data

    def delete(self, series_id, *, expected_revision):
        with self._write_lock():
            if self.load(series_id)["revision"] != expected_revision:
                raise ValueError("Series memory changed. Reopen it before saving.")
            self.path(series_id).unlink()

    @contextmanager
    def _write_lock(self):
        self.directory.mkdir(parents=True, exist_ok=True)
        with (self.directory / ".write.lock").open("a+b") as handle:
            handle.seek(0, 2)
            if not handle.tell():
                handle.write(b"0")
                handle.flush()
            handle.seek(0)
            try:
                if os.name == "nt":
                    import msvcrt
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError as exc:
                raise ValueError("Series memory is being saved by another window. Try again.") from exc
            try:
                yield
            finally:
                handle.seek(0)
                if os.name == "nt":
                    msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    fcntl.flock(handle, fcntl.LOCK_UN)


def binding_for(series, mapping, cues, source_language, target_language):
    if language_key(series["target_language"]) != language_key(target_language):
        raise ValueError("Series memory uses a different target language.")
    if any(character not in series["characters"] for character in mapping.values()):
        raise ValueError("A linked series character no longer exists.")
    return {"series_id": series["id"], "speaker_map": dict(mapping),
            "source_signature": source_signature(cues, source_language, target_language)}


def current_mapping(binding, series, cues, source_language, target_language):
    if not isinstance(binding, dict) or binding.get("series_id") != series["id"]:
        return {}
    mapping = binding.get("speaker_map", {})
    if not isinstance(mapping, dict):
        return {}
    try:
        expected = binding_for(series, mapping, cues, source_language, target_language)
    except ValueError:
        return {}
    return dict(mapping) if binding.get("source_signature") == expected["source_signature"] else {}


def suggest_links(workspace, series):
    """Suggest unique names only; the caller must obtain user confirmation."""
    names = {}
    for character, profile in series["characters"].items():
        for raw in [profile.get("name"), *(profile.get("aliases") or ())]:
            key = _norm_key(raw)
            if key:
                bucket = names.setdefault(key, [])
                if character not in bucket:
                    bucket.append(character)
    suggestions = {}
    for speaker, profile in workspace.get("profiles", {}).items():
        key = _norm_key(profile.get("name"))
        generic = re.fullmatch(r"(?:speaker|character|nhân vật)[\s_\-]*\d+|unknown|unassigned|chưa xác định", key)
        if not key or key == _norm_key(speaker) or generic:
            continue
        matches = names.get(key, [])
        if len(matches) == 1:
            suggestions[speaker] = matches[0]
    return suggestions


def speaker_readiness(cues, mapping):
    """Inspect actual dialogue labels, including labels assigned manually."""
    from services.character_workspace import speaker_of
    dialogue = [cue for cue in cues if str(cue.get("original_text") or cue.get("text") or "").strip()]
    speakers = {speaker_of(cue) for cue in dialogue} - {""}
    return {"total": len(dialogue), "missing": sum(not speaker_of(cue) for cue in dialogue),
            "speakers": speakers, "unlinked": speakers - set(mapping)}


def publish_profiles(series, workspace, mapping, *, create_speakers=()):
    """Copy only explicitly selected profiles; never equate cross-video speaker IDs."""
    updated, mapping = deepcopy(series), dict(mapping)
    profiles = workspace.get("profiles", {})
    for speaker in create_speakers:
        if speaker not in profiles:
            raise ValueError("A project character no longer exists.")
        mapping[speaker] = uuid4().hex
        updated["characters"][mapping[speaker]] = {"relations": {}}
    contributions = {}
    for speaker, character in mapping.items():
        if speaker not in profiles or character not in updated["characters"]:
            raise ValueError("A linked character no longer exists.")
        profile = profiles[speaker]
        fields = {key: str(profile.get(key) or "").strip() for key in PROFILE_FIELDS}
        # Empty fields from a new episode must not erase established knowledge.
        fields = {key: value for key, value in fields.items() if value}
        dest = contributions.setdefault(character, {})
        for key, value in fields.items():
            if key in dest and dest[key] != value:
                raise ValueError("Linked project profiles conflict. Save them separately or merge the characters first.")
            dest[key] = value
        for other, rule in profile.get("relations", {}).items():
            target = mapping.get(other)
            if target and target != character:
                relation = {key: str(rule.get(key) or "").strip() for key in RELATION_FIELDS if rule.get(key)}
                field = "relation:" + target
                combined = dest.setdefault(field, {})
                for key, value in relation.items():
                    if key in combined and combined[key] != value:
                        raise ValueError("Linked project addressing rules conflict.")
                    combined[key] = value
    for character, values in contributions.items():
        dest = updated["characters"][character]
        for key, value in values.items():
            if key.startswith("relation:"):
                dest.setdefault("relations", {}).setdefault(key.removeprefix("relation:"), {}).update(value)
            else:
                dest[key] = value
    return updated, mapping


def apply_memory(workspace, series, binding, cues, source_language, target_language, *, shared_only=False):
    mapping = current_mapping(binding, series, cues, source_language, target_language)
    if (binding.get("series_id") != series["id"] or mapping != binding.get("speaker_map", {})
            or binding.get("source_signature") != source_signature(cues, source_language, target_language)):
        raise ValueError("Transcript or speaker labels changed. Review the character links again.")
    if language_key(series["target_language"]) != language_key(target_language):
        raise ValueError("Series memory uses a different target language.")
    data = deepcopy(workspace)
    profiles = data.setdefault("profiles", {})
    for speaker, character in mapping.items():
        if speaker not in profiles:
            raise ValueError("A project character no longer exists.")
        source = series["characters"][character]
        dest = profiles[speaker]
        for key in PROFILE_FIELDS:
            if source.get(key):
                dest[key] = source[key]
        for other, target in mapping.items():
            rule = source.get("relations", {}).get(target)
            if speaker != other and rule:
                dest.setdefault("relations", {})[other] = deepcopy(rule)
    common = []
    if series["notes"].strip():
        common.append(series["notes"].strip())
    for term in series["glossary"]:
        aliases = term.get("aliases") or []
        if aliases:
            common.append(f'{term["source"]} -> {term["translation"]} ({", ".join(aliases)})')
        else:
            common.append(f'{term["source"]} -> {term["translation"]}')
    data["series_memory"] = {"id": series["id"], "name": series["name"], "revision": series["revision"],
                             "guidance": "\n".join(common), "source_signature": binding["source_signature"],
                             "target_language": language_key(target_language), "shared_only": shared_only}
    return data


def applied_guidance(workspace, cues, source_language, target_language):
    """An explicitly reviewed snapshot can be used without running AI analysis."""
    memory = workspace.get("series_memory", {})
    if (not isinstance(memory, dict)
            or memory.get("source_signature") != source_signature(cues, source_language, target_language)
            or memory.get("target_language") != language_key(target_language)):
        return ""
    from services.character_workspace import guidance
    return guidance(workspace)


def resolve_project_pronunciation_dictionary(workspace_root, state) -> tuple[dict, str]:
    """Resolve merged series + project pronunciation dictionary and series name."""
    raw_settings = getattr(state, "settings", {}) if state is not None else {}
    settings = raw_settings if isinstance(raw_settings, dict) else {}
    raw_project_dict = settings.get("normalizer_dictionary")
    project_dict = dict(raw_project_dict) if isinstance(raw_project_dict, dict) else {}

    series_id = ""
    binding = settings.get("series_memory_binding", {})
    if isinstance(binding, dict):
        series_id = str(binding.get("series_id") or "").strip()
    if not series_id and state is not None and getattr(state, "project_root", ""):
        ws_path = Path(state.project_root) / "analysis" / "character_workspace.json"
        try:
            ws = json.loads(ws_path.read_text(encoding="utf-8"))
            if isinstance(ws, dict):
                series_mem = ws.get("series_memory") or {}
                if isinstance(series_mem, dict):
                    series_id = str(series_mem.get("id") or "").strip()
        except (OSError, ValueError, TypeError):
            series_id = ""

    series_dict, series_name = {}, ""
    if series_id and workspace_root:
        try:
            series = SeriesMemoryStore(workspace_root).load(series_id)
            raw_series_dict = series.get("pronunciation_dictionary")
            series_dict = dict(raw_series_dict) if isinstance(raw_series_dict, dict) else {}
            series_name = str(series.get("name", "") or "")
        except (OSError, ValueError, TypeError):
            series_dict, series_name = {}, ""

    try:
        from tts_processor import merge_normalizer_dictionaries
    except ImportError:
        from app.tts_processor import merge_normalizer_dictionaries

    return merge_normalizer_dictionaries(series_dict, project_dict), series_name
