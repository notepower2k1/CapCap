"""Project-local checkpoints of validated AI batches; never cache provider failures."""
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path

from .context_updates import BatchLines
from .prompt_context import active_translation_preset
from .prompt_loader import prompt_directory
from .srt_utils import validate_texts


def digest(value):
    encoded = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def translation_settings():
    """Non-secret generation settings, also used by the final translation cache."""
    keys = (
        "OPENAI_PROVIDER", "AI_POLISHER_PROVIDER", "OPENAI_MODEL", "OPENAI_BASE_URL",
        "GOOGLE_AI_STUDIO_MODEL", "GOOGLE_AI_STUDIO_BASE_URL", "OLLAMA_MODEL",
        "DEEPSEEK_MODEL", "DEEPSEEK_BASE_URL", "GROK_MODEL", "GROK_BASE_URL",
        "OPENROUTER_MODEL", "OPENROUTER_BASE_URL", "CUSTOM_OPENAI_MODEL", "CUSTOM_OPENAI_BASE_URL",
        "CAPCAP_BROWSER_AI_PLATFORM", "CAPCAP_BROWSER_AI_TEMP_CHAT",
        "CAPCAP_BROWSER_AI_GEMINI_ACCOUNT", "CAPCAP_BROWSER_AI_GEMINI_MODEL", "CAPCAP_BROWSER_AI_CHATGPT_MODEL",
        "CAPCAP_LOCAL_AI_MODEL_VARIANT", "CAPCAP_LOCAL_AI_DEVICE",
        "CAPCAP_AUTO_TRANSLATION_CONTEXT",
    )
    directory = prompt_directory()
    templates = {path.name: path.read_text(encoding="utf-8")
                 for path in sorted(directory.iterdir()) if path.suffix in (".md", ".json")}
    return {"version": 1, "preset": active_translation_preset(), "templates": digest(templates),
            "environment": {key: os.getenv(key, "") for key in keys}}


class TranslationBatchCache:
    def __init__(self, project_root, *, source_texts, source_speakers, provider_type, polisher,
                 src_lang, target_lang, style_instruction, custom_system_prompt, context_guidance):
        identity = {
            "settings": translation_settings(), "source": source_texts, "speakers": source_speakers,
            "provider": provider_type, "source_language": src_lang, "target_language": target_lang,
            "style": style_instruction, "custom_prompt": custom_system_prompt, "context": context_guidance,
            "context_updates": getattr(polisher, "supports_context_updates", False) is True,
        }
        if provider_type == "supporter_ai":
            # Earlier versions could drop instructions before sending the same cached inputs.
            identity["prompt_format"] = "full-context-v1"
        for name in ("provider_id", "platform", "model_name", "base_url", "temporary_chat"):
            value = getattr(polisher, name, None)
            if isinstance(value, (str, bool, int)):
                identity[name] = value
        self.signature = digest(identity)
        self.directory = Path(project_root) / "translation" / "batch_cache" / self.signature

    def batch_key(self, number, offset, options):
        keys = ("source_texts", "translated_texts", "source_speakers", "src_lang", "target_lang",
                "style_instruction", "custom_system_prompt", "context_guidance", "max_tokens",
                "_base_context_guidance", "_batch_context_guidance", "context_tracking")
        return digest({"number": number, "offset": offset, **{key: options.get(key) for key in keys}})

    def _read(self, name):
        path = self.directory / f"{name}.json"
        try:
            envelope = json.loads(path.read_text(encoding="utf-8"))
            payload = envelope["payload"]
            if isinstance(payload, dict) and envelope.get("checksum") == digest(payload):
                return payload
            raise ValueError("invalid checkpoint checksum")
        except FileNotFoundError:
            return None
        except (OSError, ValueError, KeyError, TypeError) as exc:
            print(f"[Translation Cache] Ignoring unreadable checkpoint {name[:12]}: {type(exc).__name__}", flush=True)
            return None

    def _write(self, name, payload):
        from services.project_service import ProjectService
        try:
            self.directory.mkdir(parents=True, exist_ok=True)
            ProjectService._write_json_atomically(str(self.directory / f"{name}.json"),
                                                  {"payload": payload, "checksum": digest(payload)}, compact=True)
        except (OSError, ValueError, TypeError) as exc:
            # A full/read-only disk must not throw away a successfully translated batch.
            print(f"[Translation Cache] Checkpoint save failed {name[:12]}: {type(exc).__name__}", flush=True)

    def load_context(self):
        saved = self._read("context")
        value = saved.get("text") if saved else None
        return value if isinstance(value, str) and value.strip() else None

    def save_context(self, text):
        if isinstance(text, str) and text.strip():
            self._write("context", {"text": text})

    @staticmethod
    def _plan_signature(batch_size):
        keys = ("CAPCAP_AI_TRANSLATION_CONTEXT_TOKENS", "CAPCAP_AI_TRANSLATION_MAX_OUTPUT_TOKENS",
                "CAPCAP_AI_TRANSLATION_BATCH_TOKENS", "CAPCAP_AI_TRANSLATION_MAX_CHARS",
                "CAPCAP_AI_TRANSLATION_MAX_SEGMENTS", "CAPCAP_OLLAMA_MAX_SEGMENTS",
                "CAPCAP_LOCAL_AI_BATCH_SIZE")
        return digest([batch_size, {key: os.getenv(key, "") for key in keys}])

    def uses_ordered_plan(self, batch_size):
        saved = self._read("plan")
        return bool(saved and saved.get("ordered") == self._plan_signature(batch_size))

    def save_ordered_plan(self, batch_size):
        self._write("plan", {"ordered": self._plan_signature(batch_size)})

    def load_batch(self, key, *, count, tracker, number):
        saved = self._read(key)
        if not saved:
            return None
        lines, warnings, provider = saved.get("lines"), saved.get("warnings"), saved.get("provider")
        if (not isinstance(lines, list) or not validate_texts(lines, count)
                or not isinstance(warnings, list) or not all(isinstance(w, str) for w in warnings)
                or not isinstance(provider, str)):
            return None
        result = BatchLines(lines)
        result.context_updates = saved.get("context_updates", [])
        result.context_error = saved.get("context_error", "")
        if not isinstance(result.context_updates, list) or not isinstance(result.context_error, str):
            return None
        if tracker is not None:
            record = saved.get("context_record")
            if (not isinstance(record, dict) or type(record.get("version")) is not int
                    or type(record.get("offset")) is not int
                    or not isinstance(record.get("texts"), list) or len(record["texts"]) != count
                    or not isinstance(record.get("speakers"), list) or len(record["speakers"]) != count):
                return None
            # Preserve the version originally used by this batch. Registering it
            # as current would incorrectly clear the tracker's review warnings.
            with tracker.lock:
                tracker.sent[number] = deepcopy(record)
        return result, warnings, provider

    def save_batch(self, key, result, *, tracker, number):
        lines, warnings, provider = result
        record = None
        if tracker is not None:
            with tracker.lock:
                record = deepcopy(tracker.sent.get(number))
        self._write(key, {"lines": list(lines), "warnings": warnings, "provider": provider,
                          "context_updates": getattr(lines, "context_updates", []),
                          "context_error": getattr(lines, "context_error", ""), "context_record": record})
