from __future__ import annotations

import os
import json

from services.segment_service import SegmentService


def uses_original_subtitles(state):
    return bool(state and (
        getattr(state, "settings", {}).get("use_original_subtitles") is True
        or getattr(state, "steps", {}).get("translate_raw") == "skipped"
    ))


def mark_tts_skipped(state):
    state.set_setting("tts_skipped", True)
    state.set_step_status("generate_tts", "skipped")
    state.set_step_status("mix_audio", "skipped")


class GUIProjectBridge:
    def __init__(self, project_service):
        self.project_service = project_service
        self.segment_service = SegmentService()

    def ensure_project(
        self,
        *,
        video_path: str,
        mode: str,
        translator_ai: bool,
        input_language: str,
        target_language: str = "vi",
    ):
        if not video_path or not os.path.exists(video_path):
            return None
        return self.project_service.ensure_project(
            video_path,
            mode=mode,
            translator_ai=translator_ai,
            input_language=input_language,
            target_language=target_language,
        )

    def update_step(self, state, step_name: str, status: str, *, save: bool = True):
        if not state:
            return None
        return self.project_service.update_step(state, step_name, status, save=save)

    def update_artifact(self, state, artifact_name: str, path: str, *, save: bool = True):
        if not state or not path:
            return None
        return self.project_service.update_artifact(state, artifact_name, path, save=save)

    def dict_segments_to_models(self, segments, *, translated: bool = False):
        return self.segment_service.segment_dicts_to_models(segments, translated=translated)

    def persist_transcription(self, state, raw_segments, srt_path: str = "", *, save: bool = True):
        if not state:
            return []
        segment_models = self.segment_service.transcript_dicts_to_models(raw_segments)
        self.project_service.save_json_artifact(
            state,
            "transcript_raw",
            os.path.join("analysis", "transcript_raw.json"),
            raw_segments,
            save=False,
            compact=True,
        )
        self.project_service.save_segment_artifact(
            state,
            "transcript_segments",
            os.path.join("analysis", "transcript_segments.json"),
            segment_models,
            save=False,
            compact=True,
        )
        if srt_path:
            self.update_artifact(state, "subtitle_original_srt", srt_path, save=False)
        self.update_step(state, "transcribe", "done", save=False)
        if save:
            self.project_service.save_project(state)
        return segment_models

    def persist_translation(self, state, base_models, translated_segments, srt_path: str = "", *, save: bool = True):
        if not state:
            return []
        try:
            from core.models import coerce_segments
        except ImportError:
            from app.core.models import coerce_segments
        if uses_original_subtitles(state):
            if not translated_segments:
                return []
            state.set_setting("use_original_subtitles", False)
        models = self.segment_service.apply_translations(base_models, translated_segments)
        serialized_models = [segment.to_dict() for segment in coerce_segments(models)]

        self.project_service.save_json_artifact(
            state,
            "translation_final",
            os.path.join("translation", "translation_final.json"),
            serialized_models,
            save=False,
            compact=True,
        )
        if any(model.refined_translation for model in models):
            self.project_service.save_json_artifact(
                state,
                "translation_refined",
                os.path.join("translation", "translation_refined.json"),
                serialized_models,
                save=False,
                compact=True,
            )
            self.update_step(state, "refine_translation", "done", save=False)
        else:
            self.project_service.save_json_artifact(
                state,
                "translation_raw",
                os.path.join("translation", "translation_raw.json"),
                serialized_models,
                save=False,
                compact=True,
            )
            self.update_step(state, "refine_translation", "skipped", save=False)
        if srt_path:
            self.update_artifact(state, "subtitle_translated_srt", srt_path, save=False)
        self.update_step(state, "translate_raw", "done", save=False)
        if save:
            self.project_service.save_project(state)
        return models

    def load_context(self, state):
        context = {
            "artifacts": {},
            "last_original_srt_path": "",
            "last_translated_srt_path": "",
            "last_extracted_audio": "",
            "last_vocals_path": "",
            "last_music_path": "",
            "last_voice_vi_path": "",
            "last_mixed_vi_path": "",
            "current_segments": [],
            "current_translated_segments": [],
            "current_segment_models": [],
            "current_translated_segment_models": [],
        }
        if not state:
            return context

        context["artifacts"] = dict(state.artifacts)
        context["last_original_srt_path"] = state.artifacts.get("subtitle_original_srt") or state.artifacts.get("srt_original") or ""
        context["last_translated_srt_path"] = state.artifacts.get("subtitle_translated_srt") or state.artifacts.get("srt_translated") or ""
        context["last_extracted_audio"] = state.artifacts.get("extracted_audio") or state.artifacts.get("audio_extracted") or ""
        context["last_vocals_path"] = state.artifacts.get("vocals", "")
        context["last_music_path"] = state.artifacts.get("music", "")
        context["last_voice_vi_path"] = state.artifacts.get("voice_vi", "")
        context["last_mixed_vi_path"] = state.artifacts.get("mixed_vi", "")

        transcript_json = state.artifacts.get("transcript_segments")
        if transcript_json and os.path.exists(transcript_json):
            transcript_models = self.project_service.load_segment_artifact(state, "transcript_segments")
            context["current_segment_models"] = transcript_models
            context["current_segments"] = [segment.to_original_subtitle_dict() for segment in transcript_models]

        translation_json = state.artifacts.get("translation_final")
        if uses_original_subtitles(state):
            context["last_translated_srt_path"] = ""
        elif translation_json and os.path.exists(translation_json):
            translation_models = self.project_service.load_segment_artifact(state, "translation_final")
            # Repair projects written before flat ``speaker`` metadata was
            # retained during translation persistence.  Speaker identity is
            # visualization/TTS metadata, so match the stable cue order from
            # the transcript and save the repaired project artifact once.
            repaired_speakers = False
            for index, translation_model in enumerate(translation_models):
                if index >= len(context["current_segment_models"]):
                    break
                if translation_model.metadata.get("speaker"):
                    continue
                source_speaker = str(
                    context["current_segment_models"][index].metadata.get("speaker", "") or ""
                ).strip()
                if source_speaker:
                    translation_model.metadata["speaker"] = source_speaker
                    repaired_speakers = True
            if repaired_speakers:
                self.project_service.save_segment_artifact(
                    state,
                    "translation_final",
                    os.path.join("translation", "translation_final.json"),
                    translation_models,
                )
            context["current_translated_segment_models"] = translation_models
            context["current_translated_segments"] = [segment.to_subtitle_dict() for segment in translation_models]

            # Older SRT/editor refreshes dropped speed metadata while keeping
            # the processed WAV path. Recover only the exact same audio asset;
            # never overwrite a saved manual speed or use unrelated old TTS.
            voice_json = state.artifacts.get("voice_segments", "")
            if voice_json and os.path.isfile(voice_json):
                try:
                    with open(voice_json, encoding="utf-8") as handle:
                        voice_segments = json.load(handle)
                    by_wav = {
                        os.path.normcase(os.path.normpath(seg["_wav_path"])): seg
                        for seg in voice_segments if isinstance(seg, dict) and seg.get("_wav_path")
                    }
                    from collections import Counter
                    wav_counts = Counter(os.path.normcase(os.path.normpath(item["_wav_path"])) for item in voice_segments
                                         if isinstance(item, dict) and item.get("_wav_path"))
                    for model, seg in zip(translation_models, context["current_translated_segments"]):
                        wav = seg.get("_wav_path")
                        voice = by_wav.get(os.path.normcase(os.path.normpath(wav))) if wav else None
                        texts = {str(seg.get(key, "") or "").strip() for key in ("text", "tts_text", "dubbing_vi")} - {""}
                        voice_texts = {str((voice or {}).get(key, "") or "").strip() for key in ("text", "tts_text", "dubbing_vi")} - {""}
                        unique_voice = wav and wav_counts.get(os.path.normcase(os.path.normpath(wav))) == 1
                        if voice and unique_voice and "_completed_timing" not in seg and "start" in voice and "end" in voice and texts.intersection(voice_texts):
                            from app.subtitle_timing import capture, KEY
                            checkpoint = dict(voice)
                            capture([checkpoint], state.settings.get("video_time_warps") or [])
                            seg[KEY] = checkpoint[KEY]
                            model.metadata[KEY] = dict(checkpoint[KEY])
                        if not voice or "voice_speed" in seg:
                            continue
                        for key in ("voice_speed", "_auto_fit_applied"):
                            if key not in seg and key in voice:
                                seg[key] = voice[key]
                                model.metadata[key] = voice[key]
                except (OSError, ValueError, TypeError):
                    # A missing/unreadable voice artifact must not block loading.
                    pass

        return context
