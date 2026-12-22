"""Persist editable character profiles and turn them into translation guidance."""

from copy import deepcopy
import json
import hashlib
from pathlib import Path

from services.project_service import ProjectService


def speaker_of(cue):
    return str(cue.get("speaker") or cue.get("metadata", {}).get("speaker") or "").strip()


def load_workspace(project_root):
    path = Path(project_root) / "analysis" / "characters.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("profiles"), dict):
            return data
    except (OSError, ValueError):
        pass
    return {"profiles": {}, "context": ProjectService.load_dialogue_context(project_root), "stale": False}


def save_workspace(project_root, workspace):
    path = Path(project_root) / "analysis" / "characters.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    ProjectService._write_json_atomically(str(path), workspace)
    # An empty, manually reviewed workspace must clear the previous guidance too.
    # Unlike optional provider replies, it is an explicit replacement.
    ProjectService._write_json_atomically(
        ProjectService.dialogue_context_path(project_root), {"text": guidance(workspace)}
    )


def guidance(workspace):
    lines = [workspace.get("context", "").strip()]
    memory = workspace.get("series_memory", {})
    if isinstance(memory, dict) and str(memory.get("guidance") or "").strip():
        lines.append("### Reviewed series terminology and rules\n" + memory["guidance"].strip())
    if isinstance(memory, dict) and memory.get("shared_only"):
        return "\n".join(line for line in lines if line.strip())
    profiles = workspace.get("profiles", {})
    for speaker, profile in profiles.items():
        lines.append(f"[{speaker}] {profile.get('name', speaker)} — {profile.get('gender', '')}. "
                     f"{profile.get('role', '')}. {profile.get('description', '')}")
        for other, rule in profile.get("relations", {}).items():
            name = profiles.get(other, {}).get("name", other)
            lines.append(f"[{speaker}] → [{other}] {name}: self={rule.get('self', '')}, "
                         f"address={rule.get('address', '')}. {rule.get('relationship', '')}")
    return "\n".join(line for line in lines if line.strip())


def source_signature(cues, source_language, target_language):
    data = [(cue.get("original_text") or cue.get("text") or "", speaker_of(cue)) for cue in cues]
    return hashlib.sha256(json.dumps([source_language, target_language, data], ensure_ascii=False).encode()).hexdigest()


def cue_key(cue):
    value = [round(float(cue.get("start", 0)), 3), round(float(cue.get("end", 0)), 3),
             cue.get("original_text") or cue.get("text") or ""]
    return hashlib.sha256(json.dumps(value, ensure_ascii=False).encode()).hexdigest()


def apply_speaker_overrides(cues, workspace):
    overrides = workspace.get("speaker_overrides", {})
    for cue in cues:
        key = cue_key(cue)
        if key in overrides:
            cue["speaker"] = overrides[key]
            cue.setdefault("metadata", {})["speaker"] = overrides[key]
    return cues


def prepare_guidance(project_root, cues, source_language, target_language):
    workspace = load_workspace(project_root)
    signature = source_signature(cues, source_language, target_language)
    if workspace.get("edited"):
        print("[Characters] Using manually reviewed character guidance.")
    elif workspace.get("source_signature") != signature or workspace.get("stale") or not workspace.get("context"):
        workspace = analyze_characters(cues, source_language, target_language)
        save_workspace(project_root, workspace)
    return guidance(workspace) or "__SKIP__"


def with_speakers(workspace, cues):
    data = deepcopy(workspace)
    for speaker in dict.fromkeys(speaker_of(cue) for cue in cues):
        if speaker:
            data["profiles"].setdefault(speaker, {"name": speaker, "relations": {}})
    return data


def load_context_revisions(project_root, cues):
    try:
        data = json.loads((Path(project_root) / 'analysis' / 'translation_context.json').read_text(encoding='utf-8'))
        same_workspace = data.get('workspace_signature', '') == load_workspace(project_root).get('source_signature', '')
        return data if same_workspace and data.get('source_digest') == source_signature(cues, '', '') else {}
    except (OSError, ValueError, TypeError, AttributeError):
        return {}


def analyze_characters(cues, source_language, target_language, provider="", progress=None, is_canceled=None):
    from translation import TranslationOrchestrator
    from translation.video_summary import _read_json_reply

    def generate(rows, generate_text, *, progress, is_canceled):
        sample = rows if len(rows) <= 300 else [rows[i * (len(rows) - 1) // 299] for i in range(300)]
        transcript = [
            {"speaker": speaker_of(cue), "text": str(cue.get("original_text") or cue.get("text") or "")}
            for cue in sample
        ]
        # Build conservative acoustic pitch hints per speaker (only clear male/female F0 bands).
        gender_votes: dict[str, dict[str, int]] = {}
        for cue in rows:
            spk = speaker_of(cue)
            raw_g = str(cue.get("speaker_gender") or (cue.get("metadata") or {}).get("speaker_gender") or "").strip().lower()
            if spk and raw_g in ("male", "female"):
                counts = gender_votes.setdefault(spk, {})
                counts[raw_g] = counts.get(raw_g, 0) + 1
        pitch_hints = {}
        for spk, counts in gender_votes.items():
            if counts.get("male", 0) > counts.get("female", 0):
                pitch_hints[spk] = "low_pitch_hint_male"
            elif counts.get("female", 0) > counts.get("male", 0):
                pitch_hints[spk] = "high_pitch_hint_female"
        user_payload = (
            {"dialogue": transcript, "voice_pitch_hints": pitch_hints}
            if pitch_hints else transcript
        )
        progress("Analyzing characters and context", 0, 1)
        reply = generate_text(
            system_msg=(
                f"Analyze this {source_language} dialogue for translation into {target_language}. "
                "Return ONLY one valid JSON object (no prose, no explanations, no trailing commas). "
                "Use straight ASCII double quotes \" for JSON syntax and single quotes '...' inside string values. "
                "The JSON object has context (string) and profiles (object keyed by the provided speaker IDs). "
                "Each profile has name, gender, role, description (strings), and relations (object keyed by other speaker IDs). "
                "Each relation has self (how the speaker refers to themself), address (how they call the other person), "
                "and relationship (string). Write all values in the target language. "
                "Speaker tags and voice_pitch_hints (if provided) are fallible acoustic hints (pitch can mislead on children, "
                "shouting, or music); always prioritize dialogue evidence over pitch hints. Mark uncertain or merged identities in description. "
                "If no speaker IDs are provided, use SPEAKER_00, SPEAKER_01, etc. for distinct characters. "
                "Do not invent identities, genders or relationships without dialogue evidence. Use empty strings when unknown. "
                "Include both directions of each evidenced relationship."
            ),
            user_msg=json.dumps(user_payload, ensure_ascii=False),
            max_tokens=5000, timeout=180,
        )
        data = _read_json_reply(reply, expected_key="profiles")
        if not isinstance(data, dict) or not isinstance(data.get("context"), str) or not isinstance(data.get("profiles"), dict):
            raise ValueError("Invalid character analysis response.")
        profiles = {}
        allowed = {speaker_of(cue) for cue in rows} - {""}
        for speaker, profile in data["profiles"].items():
            if not isinstance(profile, dict) or (allowed and speaker not in allowed):
                continue
            clean = {key: str(profile.get(key) or "") for key in ("name", "gender", "role", "description")}
            clean["relations"] = {}
            relations = profile.get("relations", {})
            if isinstance(relations, dict):
                for other, rule in relations.items():
                    if isinstance(rule, dict) and (not allowed or other in allowed):
                        clean["relations"][other] = {key: str(rule.get(key) or "") for key in ("self", "address", "relationship")}
            profiles[speaker] = clean
        progress("Character analysis complete", 1, 1)
        return {
            "context": data["context"], "profiles": profiles, "stale": False,
            "source_signature": source_signature(rows, source_language, target_language),
        }

    return TranslationOrchestrator()._run_video_analysis(
        generate, cues, provider, progress or (lambda *args: None), is_canceled or (lambda: False),
        json_reply_key="profiles",
    )
