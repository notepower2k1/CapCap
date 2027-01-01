from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
from typing import Any

from core.models import Segment, coerce_segments
from core.state import ProjectState
from ocr_quality import ocr_quality


class ProjectService:
    _ARTIFACT_WRITE_CACHE: dict[str, tuple[str, int, int]] = {}

    def __init__(self, workspace_root: str):
        self.workspace_root = workspace_root
        self.projects_root = os.path.join(workspace_root, "projects")

    def ensure_project(
        self,
        video_path: str,
        *,
        mode: str = "subtitle",
        translator_ai: bool = True,
        translator_style: str = "",
        input_language: str = "auto",
        target_language: str = "vi",
    ) -> ProjectState:
        os.makedirs(self.projects_root, exist_ok=True)
        project_id = self._build_project_id(video_path)
        project_root = os.path.join(self.projects_root, project_id)
        self._ensure_project_dirs(project_root)
 
        state_path = self.project_file(project_root)
        if os.path.exists(state_path):
            with open(state_path, "r", encoding="utf-8") as handle:
                raw_data = json.load(handle)
            state = ProjectState.from_dict(raw_data)
            dirty = (
                not raw_data.get("project_uuid")
                or state.input_video != video_path
                or state.mode != mode
                or state.translator_ai != translator_ai
                or state.translator_style != translator_style
                or state.input_language != input_language
                or state.target_language != target_language
            )
            state.input_video = video_path
            state.mode = mode
            state.translator_ai = translator_ai
            state.translator_style = translator_style
            state.input_language = input_language
            state.target_language = target_language
            if dirty:
                self.save_project(state)
            return state
 
        state = ProjectState(
            project_id=project_id,
            project_root=project_root,
            input_video=video_path,
            input_language=input_language,
            target_language=target_language,
            mode=mode,
            translator_ai=translator_ai,
            translator_style=translator_style,
        )
        self.save_project(state)
        return state

    def load_project(self, state_path: str) -> ProjectState:
        with open(state_path, "r", encoding="utf-8") as handle:
            return ProjectState.from_dict(json.load(handle))

    def save_project(self, state: ProjectState) -> str:
        self._ensure_project_dirs(state.project_root)
        state.touch()
        state_path = self.project_file(state.project_root)
        self._write_json_atomically(state_path,state.to_dict())
        return state_path

    @staticmethod
    def _write_json_atomically(path, payload, *, compact=False):
        # Queue cancellation can terminate a worker between writes. Publish a
        # complete JSON atomically so the previous saved project remains readable.
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(mode="w",encoding="utf-8",dir=os.path.dirname(path),prefix=".project-",suffix=".tmp",delete=False) as handle:
                temporary = handle.name
                # Avoid one Python/file-wrapper write per JSON token. Large
                # timelines and word timestamps otherwise block the UI on
                # hundreds of thousands of tiny writes during autosave.
                handle.write(json.dumps(payload, ensure_ascii=False,
                    indent=None if compact else 2, separators=(",", ":") if compact else None))
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary,path)
        finally:
            if temporary and os.path.exists(temporary):
                os.unlink(temporary)

    @classmethod
    def _write_json_if_changed(cls, path, payload, *, compact=False) -> bool:
        serialized = json.dumps(
            payload,
            ensure_ascii=False,
            indent=None if compact else 2,
            separators=(",", ":") if compact else None,
        )
        digest = hashlib.sha1(serialized.encode("utf-8")).hexdigest()
        key = os.path.normcase(os.path.abspath(path))
        cached = cls._ARTIFACT_WRITE_CACHE.get(key)
        if cached is not None and cached[0] == digest:
            try:
                st = os.stat(path)
                if st.st_mtime_ns == cached[1] and st.st_size == cached[2]:
                    return False
            except OSError:
                pass
        if compact:
            cls._write_json_atomically(path, payload, compact=True)
        else:
            cls._write_json_atomically(path, payload)
        try:
            st = os.stat(path)
            cls._ARTIFACT_WRITE_CACHE[key] = (digest, int(st.st_mtime_ns), int(st.st_size))
        except OSError:
            pass
        return True

    def save_json_artifact(
        self,
        state: ProjectState,
        artifact_name: str,
        relative_path: str,
        payload: Any,
        *,
        save: bool = True,
        compact: bool = False,
    ) -> str:
        output_path = os.path.join(state.project_root, relative_path)
        os.makedirs(os.path.dirname(output_path), exist_ok=True)
        self._write_json_if_changed(output_path, payload, compact=compact)
        state.set_artifact(artifact_name, output_path)
        if save:
            self.save_project(state)
        return output_path

    def save_segment_artifact(
        self,
        state: ProjectState,
        artifact_name: str,
        relative_path: str,
        segments: list[Segment],
        *,
        save: bool = True,
        compact: bool = True,
    ) -> str:
        return self.save_json_artifact(
            state,
            artifact_name,
            relative_path,
            [segment.to_dict() for segment in coerce_segments(segments)],
            save=save,
            compact=compact,
        )

    @staticmethod
    def dialogue_context_path(project_root: str) -> str:
        if not isinstance(project_root, str) or not project_root:
            return ""
        return os.path.join(project_root, "analysis", "dialogue_context.json")

    @classmethod
    def save_dialogue_context(cls, project_root: str, context: str) -> bool:
        path = cls.dialogue_context_path(project_root)
        text = context.strip()
        if not path or not text or text == "__SKIP__":
            return False
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            cls._write_json_atomically(path, {"text": text})
        except OSError as exc:
            print(f"[Translation] Could not save dialogue context: {exc}")
            return False
        return True

    @classmethod
    def load_dialogue_context(cls, project_root: str) -> str:
        path = cls.dialogue_context_path(project_root)
        try:
            with open(path, encoding="utf-8") as handle:
                payload = json.load(handle)
        except (OSError, ValueError):
            return ""
        text = payload.get("text") if isinstance(payload, dict) else None
        return text.strip() if isinstance(text, str) else ""

    def load_json_artifact(self, state: ProjectState, artifact_name: str, default=None):
        path = state.artifacts.get(artifact_name, "")
        if not path or not os.path.exists(path):
            return default
        with open(path, "r", encoding="utf-8") as handle:
            return json.load(handle)

    def load_segment_artifact(self, state: ProjectState, artifact_name: str) -> list[Segment]:
        payload = self.load_json_artifact(state, artifact_name, default=[])
        return coerce_segments(payload or [])

    def update_step(self, state: ProjectState, step_name: str, status: str, *, save: bool = True) -> ProjectState:
        state.set_step_status(step_name, status)
        if save:
            self.save_project(state)
        return state

    def update_artifact(self, state: ProjectState, artifact_name: str, path: str, *, save: bool = True) -> ProjectState:
        state.set_artifact(artifact_name, path)
        if save:
            self.save_project(state)
        return state

    def project_file(self, project_root: str) -> str:
        return os.path.join(project_root, "project.json")

    def build_path(self, state: ProjectState, *parts: str) -> str:
        return os.path.join(state.project_root, *parts)

    def _ensure_project_dirs(self, project_root: str) -> None:
        for relative_dir in (
            "source",
            "analysis",
            "translation",
            os.path.join("audio", "separated"),
            os.path.join("audio", "tts_segments"),
            "subtitle",
            os.path.join("preview", "cache"),
            "export",
            "logs",
        ):
            os.makedirs(os.path.join(project_root, relative_dir), exist_ok=True)

    def _build_project_id(self, video_path: str) -> str:
        video_name = os.path.splitext(os.path.basename(video_path))[0] or "project"
        slug = re.sub(r"[^a-zA-Z0-9]+", "_", video_name).strip("_").lower() or "project"
        digest = hashlib.sha1(os.path.abspath(video_path).encode("utf-8")).hexdigest()[:8]
        return f"{slug}_{digest}"

    def _hash_payload(self, payload: Any) -> str:
        serialized = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        return hashlib.sha1(serialized.encode("utf-8")).hexdigest()

    def _file_signature(self, path: str) -> dict[str, Any]:
        normalized = str(path or "").strip()
        if not normalized:
            return {"path": "", "exists": False}
        try:
            stat = os.stat(normalized)
            return {
                "path": os.path.abspath(normalized),
                "exists": True,
                "size": int(stat.st_size),
                "mtime_ns": int(getattr(stat, "st_mtime_ns", int(stat.st_mtime * 1_000_000_000))),
            }
        except OSError:
            return {"path": os.path.abspath(normalized), "exists": False}

    def build_translation_signature(
        self,
        source_segments,
        *,
        src_lang: str = "auto",
        target_lang: str = "vi",
        enable_polish: bool = True,
        optimize_subtitles: bool = False,
        style_instruction: str = "",
    ) -> str:
        payload = {
            # Translation behavior includes the contextual-reasoning prompt.
            # Bump this when prompt semantics change so projects do not reuse
            # older, literal translations from the cache.
            "translation_prompt_version": 3,
            "src_lang": str(src_lang or "auto").strip().lower(),
            "target_lang": str(target_lang or "vi").strip().lower(),
            "enable_polish": bool(enable_polish),
            "optimize_subtitles": bool(optimize_subtitles),
            "style_instruction": str(style_instruction or "").strip(),
            "segments": [
                {
                    "start": round(float((seg or {}).get("start", 0.0) or 0.0), 3),
                    "end": round(float((seg or {}).get("end", 0.0) or 0.0), 3),
                    "text": str((seg or {}).get("source_text") or (seg or {}).get("text") or "").strip(),
                }
                for seg in list(source_segments or [])
            ],
        }
        return self._hash_payload(payload)

    def build_voice_signature(
        self,
        segments,
        *,
        audio_handling_mode: str = "fast",
        voice_name: str = "",
        voice_speed: float = 1.0,
        timing_sync_mode: str = "off",
        auto_extend_video: bool = False,
        background_path: str = "",
        original_volume: int = 50,
        dub_volume: int = 100,
        normalizer_signature: str = "",
        model_id: str | None = None,
        language_code: str | None = None,
        balance_loudness: bool = True,
    ) -> str:
        from app.tts_audio_policy import BOUNDARY_TRIM_VERSION
        safe_voice_speed = max(0.5, min(2.0, float(voice_speed or 1.0)))
        segments = list(segments or [])
        def _segment_voice_text(seg) -> str:
            current = dict(seg or {})
            subtitle_text = str(current.get("text") or "").strip()
            if bool(current.get("voice_edited")):
                edited_text = str(current.get("tts_text") or current.get("dubbing_vi") or "").strip()
                if edited_text:
                    return edited_text
            return subtitle_text
        segments_payload = []
        for seg in segments:
            current_seg = seg or {}
            segment_payload = {
                "start": round(float(current_seg.get("start", 0.0) or 0.0), 3),
                "end": round(float(current_seg.get("end", 0.0) or 0.0), 3),
                "text": _segment_voice_text(current_seg),
                "group_id": str(current_seg.get("tts_group_id") or "").strip(),
                # Per-speaker selections are resolved onto the segment by
                # the editor.  They must participate in this signature so
                # an assignment change cannot reuse an old voice track.
                "voice_name": str(current_seg.get("voice_name") or "").strip(),
                "voice_speed": 1.0 if current_seg.get("_auto_fit_applied") else round(
                    float(current_seg.get("voice_speed", 1.0) or 1.0), 3
                ),
            }
            try:
                base_spd = float(current_seg.get("speaker_base_speed", 1.0))
            except (TypeError, ValueError):
                base_spd = 1.0
            base_spd = max(0.5, min(2.0, base_spd))
            if abs(base_spd - 1.0) >= 0.005:
                segment_payload["speaker_base_speed"] = round(base_spd, 3)
            segments_payload.append(segment_payload)
        payload = {
            "audio_handling_mode": str(audio_handling_mode or "fast").strip().lower(),
            "tts_boundary_trim_version": BOUNDARY_TRIM_VERSION,
            "tts_clip_cache_version": 2,
            "voice_track_format": "native-sample-rate",
            "voice_name": str(voice_name or "").strip(),
            "voice_speed": round(safe_voice_speed, 3),
            "timing_sync_mode": str(timing_sync_mode or "off").strip().lower(),
            # Voice generation produces the standalone TS1 track.  Original,
            # Music, and per-track volume values belong to the later mix
            # stage and must not invalidate/re-run TTS when only the mix is
            # edited. Keep the parameters in the API for old callers.
            # The pronunciation dictionary changes generated audio without
            # changing the subtitle text.  Include its fingerprint so a
            # project edit invalidates the existing voice-track cache.
            "normalizer_signature": str(normalizer_signature or "").strip(),
            "segments": segments_payload,
        }
        if not bool(balance_loudness):
            payload["tts_loudness_balance"] = False
        voice_names = list(dict.fromkeys(
            [str(voice_name or "").strip()]
            + [str((seg or {}).get("voice_name") or "").strip() for seg in segments]
        ))
        from vietnamese_tts_context import cache_tag
        context_versions = [
            cache_tag(_segment_voice_text(seg), str((seg or {}).get("voice_name") or voice_name))
            for seg in segments
        ]
        if any(context_versions):
            payload["tts_context_versions"] = context_versions
        from .reading_rhythm import prefers_reading_rhythm
        if prefers_reading_rhythm(timing_sync_mode):
            payload["auto_extend_video"] = bool(auto_extend_video)
        omni_voices = [name for name in voice_names if name.startswith("omnivoice:")]
        if omni_voices:
            from engines.omnivoice_tts import voice_fingerprint
            payload["omnivoice"] = {name: voice_fingerprint(name) for name in omni_voices}
            payload["omnivoice_language"] = str(language_code or "").lower()
        if any(self._is_elevenlabs_voice(name) for name in voice_names if name):
            if model_id:
                payload["elevenlabs_model_id"] = str(model_id).strip()
            if language_code:
                payload["elevenlabs_language_code"] = str(language_code).strip().lower()
        return self._hash_payload(payload)

    @staticmethod
    def _is_elevenlabs_voice(voice_name: str) -> bool:
        raw = str(voice_name or "").strip()
        if raw.lower().startswith("elevenlabs:"):
            return True
        try:
            from app.utils.voice_preview_utils import voice_provider
        except (ImportError, ModuleNotFoundError):
            try:
                from utils.voice_preview_utils import voice_provider
            except (ImportError, ModuleNotFoundError):
                return False
        try:
            return voice_provider(raw) == "elevenlabs"
        except Exception:
            return False

    def build_extraction_signature(self, video_path: str) -> str:
        return self._hash_payload(
            {
                "video": self._file_signature(video_path),
            }
        )

    def build_ocr_transcription_signature(self, video_path: str, *, region: str = "bottom", language: str = "auto") -> str:
        """Fingerprint all inputs that affect video-subtitle OCR output."""
        backend = str(os.getenv("OCR_BACKEND") or "rapidocr").strip().lower()
        quality = ocr_quality()
        # Keep the original signature for existing standard and Windows OCR projects.
        extra = {"quality": quality} if backend == "rapidocr" and quality != "standard" else {}
        return self._hash_payload(
            {
                # OCR text filtering and temporal merging are part of the
                # transcription result, not just a display concern.
                "version": 8,
                "video": self._file_signature(video_path),
                "region": str(region or "bottom").strip().lower(),
                "subtitle_rect": str(os.getenv("OCR_SUBTITLE_RECT") or "").strip(),
                "crop_ratio": str(os.getenv("OCR_CROP_RATIO") or "0.25").strip(),
                "sampling_fps": str(os.getenv("OCR_SAMPLING_FPS") or "auto").strip().lower(),
                "backend": backend,
                **extra,
                "language": str(language or "auto").strip().lower(),
            }
        )

    def build_separation_signature(self, extracted_audio_path: str, *, audio_handling_mode: str = "fast") -> str:
        return self._hash_payload(
            {
                "version": 2,
                "audio_handling_mode": str(audio_handling_mode or "fast").strip().lower(),
                "extracted_audio": self._file_signature(extracted_audio_path),
            }
        )

    def build_transcription_signature(
        self,
        audio_path: str,
        *,
        whisper_model: str,
        source_language: str = "auto",
        audio_handling_mode: str = "fast",
    ) -> str:
        return self._hash_payload(
            {
                "audio": self._file_signature(audio_path),
                "whisper_model": str(whisper_model or "").strip(),
                "source_language": str(source_language or "auto").strip().lower(),
                "audio_handling_mode": str(audio_handling_mode or "fast").strip().lower(),
            }
        )
