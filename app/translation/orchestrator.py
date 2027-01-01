import concurrent.futures
from contextvars import copy_context
import math
import os
import re
import threading
import time

try:
    from dotenv import load_dotenv
    load_dotenv()
except Exception:
    pass

from .context_analyzer import (
    RollingContextLedger,
    build_rolling_context_guidance,
    learn_dialogue_context,
    update_ledger_from_batch,
)
from .batch_cache import TranslationBatchCache
from .errors import TranslationConfigError, TranslationValidationError, translation_failure_reason
from .models import TranslationResult
from .prompt_loader import render_prompt
from .prompt_context import active_translation_preset
from .sample_translations import is_onboarding_sample_project, resolve_sample_translations
from .providers import (
    BingWebTranslatorProvider,
    BrowserBridgePolisherProvider,
    GoogleWebTranslatorProvider,
    LocalAITranslationProvider,
    OpenAICompatiblePolisherProvider,
    SupporterTranslationProvider,
)
from .srt_utils import clone_with_texts, parse_srt, split_text_batches, to_srt, validate_texts


TRANSLATION_ONLY_PROVIDERS = frozenset({"google", "bing", "supporter_ai", "local_ai"})
OPENAI_COMPATIBLE_API_PROVIDERS = {
    "google_ai_studio": (
        "Google AI Studio (Gemini)",
        "GOOGLE_AI_STUDIO",
        "https://generativelanguage.googleapis.com/v1beta/openai/",
        "gemini-3.8-flash",
    ),
    "openai": ("OpenAI (ChatGPT)", "OPENAI", "https://api.openai.com/v1/", "gpt-4o-mini"),
    "deepseek": ("DeepSeek", "DEEPSEEK", "https://api.deepseek.com/v1", "deepseek-chat"),
    "grok": ("xAI (Grok)", "GROK", "https://api.x.ai/v1", "grok-3-mini"),
    "openrouter": (
        "OpenRouter",
        "OPENROUTER",
        "https://openrouter.ai/api/v1",
        "google/gemini-2.5-flash",
    ),
    "custom_openai": ("Custom OpenAI-Compatible", "CUSTOM_OPENAI", "", ""),
}
ANALYSIS_CAPABLE_PROVIDERS = (
    "browser_ai",
    "google_ai_studio",
    "openai",
    "deepseek",
    "grok",
    "openrouter",
    "custom_openai",
    "ollama",
)


def _normalize_provider_id(value: str) -> str:
    normalized = str(value or "").strip().lower()
    if normalized == "gemini":
        return "google_ai_studio"
    if normalized == "chatgpt":
        return "openai"
    if normalized == "xai":
        return "grok"
    if normalized in {"gemini_web", "chatgpt_web"}:
        return "browser_ai"
    return normalized


def resolve_analysis_provider(override_provider: str = "", settings=None) -> str:
    override = _normalize_provider_id(override_provider)
    if override and override not in TRANSLATION_ONLY_PROVIDERS and override != "same":
        return override
    dedicated_value = os.getenv("CAPCAP_ANALYSIS_PROVIDER") or (
        settings.value("analysis_provider", "") if settings is not None else ""
    ) or ""
    dedicated = _normalize_provider_id(dedicated_value)
    if dedicated == "same":
        dedicated = ""
    if dedicated in ANALYSIS_CAPABLE_PROVIDERS:
        return dedicated
    if override and override != "same":
        return override
    fallback = (
        os.getenv("OPENAI_PROVIDER")
        or os.getenv("AI_POLISHER_PROVIDER")
        or (settings.value("translation_provider", "") if settings is not None else "")
        or "google_ai_studio"
    )
    return _normalize_provider_id(fallback)


class AIBatchTranslationError(Exception):
    """The full-context recovery batches could not be completed."""


class TranslationOrchestrator:
    def __init__(self):
        self.google_web = GoogleWebTranslatorProvider()
        self.bing_web = BingWebTranslatorProvider()

    @staticmethod
    def _resolve_fallback_policy(provider_type: str) -> str:
        ptype = (provider_type or "").strip().lower()
        if ptype == "supporter_ai":
            return "stop"
        raw = os.getenv("CAPCAP_TRANSLATION_FALLBACK", "").strip().lower()
        if raw in {"google", "bing", "keep_original", "stop"}:
            return raw
        return "stop" if ptype == "local_ai" else "google"

    def translate_segments(
        self,
        *,
        segments: list[dict],
        src_lang: str = "zh-Hans",
        target_lang: str = "vi",
        enable_polish: bool = True,
        optimize_subtitles: bool = False,
        ms_batch_size: int = 50,
        polish_batch_size: int = 80,
        style_instruction: str = "",
        custom_system_prompt: str = "",
        context_guidance: str = "",
        override_provider: str = "",
        batch_callback=None,
        status_callback=None,
        is_canceled=None,
        dialogue_context_callback=None,
        use_speaker_tags: bool = True,
        project_root: str = "",
        cache_root: str = "",
    ) -> TranslationResult:
        if not segments:
            return TranslationResult(success=False, errors=["No segments to translate."], stage="input")

        if is_canceled and is_canceled():
            return TranslationResult(success=False, errors=["canceled"], stage="translate")

        try:
            source_texts = [str(s.get("text") or s.get("original_text") or "").strip() for s in segments]
            source_speakers = [
                str(s.get("metadata", {}).get("speaker") or s.get("speaker") or "").strip()
                for s in segments
            ]
            # Inspect if lines start with [SPEAKER_XX]:
            for idx, s in enumerate(segments):
                if not source_speakers[idx]:
                    txt = str(s.get("text") or "")
                    m = re.match(r"^\[(SPEAKER_\w+|Speaker \w+)\]\s*:?\s*(.*)$", txt, re.IGNORECASE)
                    if m:
                        source_speakers[idx] = m.group(1).strip()
            has_speakers = use_speaker_tags and any(bool(spk) for spk in source_speakers)
            unique_speakers = sorted(set(spk for spk in source_speakers if spk))
            labeled_count = sum(1 for spk in source_speakers if spk)
            normalized_src = self._normalize_source_language(src_lang)
            warnings = []
            optimize_subtitles = False
            configured_provider = (
                override_provider
                or os.getenv("OPENAI_PROVIDER")
                or os.getenv("AI_POLISHER_PROVIDER")
                or "gemini"
            ).strip().lower()
            supporter_selected = configured_provider == "supporter_ai"
            local_ai_selected = configured_provider == "local_ai"

            if is_onboarding_sample_project(project_root):
                sample_lines = resolve_sample_translations(source_texts, target_lang)
                if sample_lines is not None and validate_texts(sample_lines, len(segments)):
                    if status_callback:
                        try:
                            status_callback("Sample Translation (Built-in)", "")
                        except Exception:
                            pass
                    translated_segments = clone_with_texts(
                        segments, sample_lines, provider="sample_bundle", polished=True
                    )
                    if batch_callback:
                        try:
                            batch_callback(0, translated_segments)
                        except Exception:
                            pass
                    return TranslationResult(
                        success=True,
                        segments=translated_segments,
                        warnings=[],
                        stage="sample_bundle",
                        primary_provider="sample_bundle",
                    )
                if (not override_provider and not supporter_selected and not local_ai_selected) or str(override_provider).strip().lower() in (
                    "browser_ai",
                    "gemini_web",
                    "chatgpt_web",
                    "google_ai_studio",
                    "openai",
                    "ollama",
                    "local_ai",
                ):
                    override_provider = "google"
                    enable_polish = False

            if override_provider == "google":
                enable_polish = False
                ms_batch_size = polish_batch_size or ms_batch_size
            if str(override_provider or "").strip().lower() in ("supporter_ai", "local_ai"):
                enable_polish = True

            if enable_polish:
                provider_type, polisher = self._resolve_ai_provider(override_provider=override_provider)
                supporter_mode = (provider_type or "").strip().lower() == "supporter_ai"
                local_ai_mode = (provider_type or "").strip().lower() == "local_ai"
                if polisher.is_configured():
                    if status_callback:
                        try:
                            status_callback(self._describe_ai_provider(provider_type), "")
                        except Exception:
                            pass
                    completed_ai_segments = {}

                    def remember_ai_batch(start, cues):
                        for index, cue in enumerate(cues, start):
                            completed_ai_segments[index] = dict(cue)
                        if batch_callback:
                            batch_callback(start, cues)

                    try:
                        mode_label = self._describe_ai_provider(provider_type)
                        merged_style = str(style_instruction or "")
                        active_preset = active_translation_preset() or "general_default"

                        preset_info = active_preset
                        p_name = ""
                        try:
                            from .prompt_loader import load_translation_presets
                            for p in load_translation_presets():
                                if p.get("id") == active_preset:
                                    p_name = str(p.get("name", active_preset)).replace("→", "->")
                                    break
                        except Exception:
                            pass

                        if not custom_system_prompt:
                            preset_info = f"'{active_preset}' ({p_name})" if p_name else f"'{active_preset}'"
                        else:
                            label = f" ({p_name})" if p_name else ""
                            preset_info = f"'{active_preset}'{label} (Customized - {len(custom_system_prompt)} chars)"

                        auto_context_enabled = str(os.getenv("CAPCAP_AUTO_TRANSLATION_CONTEXT", "1")).strip().lower() not in ("0", "false", "no")
                        batch_cache = None
                        if cache_root or project_root:
                            try:
                                batch_cache = TranslationBatchCache(
                                    cache_root or project_root, source_texts=source_texts,
                                    source_speakers=source_speakers if has_speakers else None,
                                    provider_type=provider_type, polisher=polisher,
                                    src_lang=normalized_src, target_lang=target_lang,
                                    style_instruction=merged_style, custom_system_prompt=custom_system_prompt,
                                    context_guidance=context_guidance,
                                )
                            except (OSError, ValueError, TypeError) as cache_exc:
                                print(f"[Translation Cache] Disabled: {type(cache_exc).__name__}", flush=True)

                        print("=" * 60)
                        print(f"[AI Translation] Starting translation: cues={len(segments)}, language={normalized_src}->{target_lang}")
                        print(f"[AI Translation] Provider: {mode_label}")
                        print(f"[AI Translation] Prompt: {preset_info}")
                        if has_speakers:
                            print(
                                f"[AI Translation] Speaker Diarization: ENABLED "
                                f"({len(unique_speakers)} speakers: {', '.join(unique_speakers)} | {labeled_count}/{len(segments)} cues tagged)"
                            )
                        else:
                            print("[AI Translation] Speaker Diarization: DISABLED (No speaker tags found in transcript cues)")
                        auto_context_label = (
                            "ENABLED (Pass 1 active)" if auto_context_enabled else "DISABLED"
                        )
                        if supporter_mode and auto_context_enabled:
                            auto_context_label = (
                                "DISABLED (CapCap AI (Supporter): saved context only, no chat requests)"
                            )
                        elif local_ai_mode and auto_context_enabled:
                            auto_context_label = (
                                "DISABLED (Local AI (Index-Translate-2B): saved context only)"
                            )
                        print(f"[AI Translation] Auto Dialogue Context: {auto_context_label}")
                        print("=" * 60)
                        if (provider_type or "").strip().lower() == "ollama":
                            print(
                                "[AI Translation] ⚠️ LƯU Ý: Ollama chạy trực tiếp trên phần cứng máy tính (GPU/CPU/RAM). "
                                "Tốc độ xử lý phụ thuộc vào cấu hình máy; nếu vượt quá thời gian chờ (timeout), hệ thống sẽ tự động thất bại và chuyển sang Google Translate."
                            )

                        if context_guidance == "__SKIP__":
                            print("[AI Translation] Dialogue context & address rules explicitly skipped by user.")
                            context_guidance = ""
                        elif context_guidance and str(context_guidance).strip():
                            print(f"[AI Translation] Using user-provided dialogue context & address rules ({len(context_guidance.splitlines())} lines).")
                        elif auto_context_enabled:
                            if is_canceled and is_canceled():
                                raise InterruptedError("Translation canceled by user.")
                            context_guidance = batch_cache.load_context() if batch_cache else None
                            if context_guidance:
                                print("[Translation Cache] Reusing saved dialogue context.", flush=True)
                            elif supporter_mode:
                                context_guidance = ""
                                print(
                                    "[AI Translation] Automatic dialogue context learning is not available "
                                    "for CapCap AI (Supporter); no chat requests are sent."
                                )
                            elif local_ai_mode:
                                context_guidance = ""
                                print(
                                    "[AI Translation] Automatic dialogue context learning is skipped "
                                    "for Local AI (Index-Translate-2B); using saved context only."
                                )
                            else:
                                print("[AI Translation] Learning dialogue context & address rules from transcript...")
                                context_guidance = learn_dialogue_context(
                                    source_segments=segments,
                                    polisher=polisher,
                                    src_lang=normalized_src,
                                    target_lang=target_lang,
                                    max_cues=300,
                                )
                                if batch_cache:
                                    batch_cache.save_context(context_guidance)
                            if context_guidance:
                                if dialogue_context_callback:
                                    dialogue_context_callback(context_guidance)
                                print(f"[AI Translation] Learned dialogue context ({len(context_guidance.splitlines())} lines):")
                                for line in context_guidance.splitlines():
                                    if line.strip():
                                        print(f"  | {line}")
                        else:
                            context_guidance = ""

                        if is_canceled and is_canceled():
                            raise InterruptedError("Translation canceled by user.")

                        polisher.context_revisions = None
                        if context_guidance and getattr(polisher, 'supports_context_updates', False) is True:
                            from .context_updates import ContextRevisions
                            polisher.context_revisions = ContextRevisions(segments, context_guidance, project_root, dialogue_context_callback)
                            if not polisher.context_revisions.enabled:
                                polisher.context_revisions = None
                        translated_texts, providers_used, batch_warnings = self._run_ai_batches(
                            polisher=polisher,
                            provider_type=provider_type,
                            source_texts=source_texts,
                            translated_texts=None,
                            source_speakers=source_speakers if has_speakers else None,
                            src_lang=normalized_src,
                            target_lang=target_lang,
                            style_instruction=merged_style,
                            custom_system_prompt=custom_system_prompt,
                            context_guidance=context_guidance,
                            polish_batch_size=polish_batch_size or 0,
                            batch_callback=remember_ai_batch,
                            base_segments=segments,
                            is_canceled=is_canceled,
                            batch_cache=batch_cache,
                        )
                        warnings.extend(batch_warnings)

                        if not validate_texts(translated_texts, len(segments)):
                            raise TranslationValidationError("AI translator returned an invalid number of segments.")

                        print(f"[AI Translation] Success: completed via {', '.join(providers_used) or 'AI'}")
                        final_segments = clone_with_texts(segments, translated_texts, provider=provider_type, polished=True)
                        return TranslationResult(
                            success=True,
                            segments=final_segments,
                            warnings=warnings,
                            stage="ai_direct",
                            primary_provider=" -> ".join(providers_used) or provider_type,
                            used_fallback=bool(warnings),
                        )
                    except InterruptedError:
                        raise
                    except Exception as exc:
                        if supporter_mode:
                            from .providers.supporter_ai import format_supporter_error
                            msg = format_supporter_error(exc)
                            print(
                                f"[AI Translation] CapCap AI (Supporter) failed: {msg} "
                                f"(error_type={type(exc).__name__}, {exc})",
                                flush=True,
                            )
                            return TranslationResult(
                                success=False,
                                errors=[msg],
                                warnings=warnings,
                                stage="ai_direct",
                                primary_provider="supporter_ai",
                            )
                        fallback_policy = self._resolve_fallback_policy(provider_type)
                        reason = (str(exc).strip() or translation_failure_reason(exc)) if local_ai_mode else translation_failure_reason(exc)
                        if fallback_policy == "stop":
                            label = "Local AI" if local_ai_mode else (provider_type or "AI")
                            print(
                                f"[AI Translation] {label} failed: {reason} "
                                f"(error_type={type(exc).__name__})",
                                flush=True,
                            )
                            return TranslationResult(
                                success=False,
                                errors=[reason],
                                warnings=warnings,
                                stage="ai_direct",
                                primary_provider=provider_type,
                            )
                        remaining = len(segments) - len(completed_ai_segments)
                        scope = f"remaining {remaining} cues; kept_ai={len(completed_ai_segments)}" if completed_ai_segments else f"all {len(segments)} cues"
                        if fallback_policy == "keep_original":
                            msg = f"{reason}\nAI translation failed. Keeping original text for untranslated cues."
                            if completed_ai_segments:
                                msg += f" Kept {len(completed_ai_segments)} AI-translated cues; keeping original text for {remaining} remaining cues."
                            print(f"[AI Translation] WARNING: {msg} (error_type={type(exc).__name__}, {exc}); fallback_scope={scope}", flush=True)
                            warnings.append(msg)
                            if status_callback:
                                try:
                                    status_callback("Original text", msg)
                                except Exception:
                                    pass
                            return self._fallback_untranslated_segments(
                                segments=segments, source_texts=source_texts,
                                completed=completed_ai_segments,
                                normalized_src=normalized_src, target_lang=target_lang,
                                ms_batch_size=ms_batch_size, batch_callback=batch_callback,
                                warnings=warnings, status_callback=status_callback,
                                is_canceled=is_canceled,
                                fallback_mode="keep_original",
                            )
                        if fallback_policy == "bing":
                            msg = f"{reason}\nAI translation failed. Falling back to Bing Translator."
                            if completed_ai_segments:
                                msg += f" Kept {len(completed_ai_segments)} AI-translated cues; translating only {remaining} remaining cues."
                            print(f"[AI Translation] WARNING: {msg} (error_type={type(exc).__name__}, {exc}); fallback_scope={scope}", flush=True)
                            warnings.append(msg)
                            if status_callback:
                                try:
                                    status_callback("Bing Translator", msg)
                                except Exception:
                                    pass
                            if completed_ai_segments:
                                return self._fallback_untranslated_segments(
                                    segments=segments, source_texts=source_texts,
                                    completed=completed_ai_segments,
                                    normalized_src=normalized_src, target_lang=target_lang,
                                    ms_batch_size=ms_batch_size, batch_callback=batch_callback,
                                    warnings=warnings, status_callback=status_callback,
                                    is_canceled=is_canceled,
                                    fallback_mode="bing",
                                )
                            return self._run_bing_translate(
                                segments=segments,
                                source_texts=source_texts,
                                normalized_src=normalized_src,
                                target_lang=target_lang,
                                ms_batch_size=ms_batch_size,
                                batch_callback=batch_callback,
                                warnings=warnings,
                                is_fallback=True,
                                status_callback=status_callback,
                                is_canceled=is_canceled,
                            )
                        if isinstance(exc, AIBatchTranslationError):
                            msg = "AI batch translation failed. Falling back to Google Translate."
                        else:
                            msg = "AI Provider is unavailable. Falling back to Google Translate..."
                        msg = f"{reason}\n{msg}"
                        if completed_ai_segments:
                            msg += f" Kept {len(completed_ai_segments)} AI-translated cues; translating only {remaining} remaining cues."
                        print(f"[AI Translation] WARNING: {msg} (error_type={type(exc).__name__}, {exc}); fallback_scope={scope}", flush=True)
                        warnings.append(msg)
                        if status_callback:
                            try:
                                status_callback("Google Translate", msg)
                            except Exception:
                                pass
                        if completed_ai_segments:
                            return self._fallback_untranslated_segments(
                                segments=segments, source_texts=source_texts,
                                completed=completed_ai_segments,
                                normalized_src=normalized_src, target_lang=target_lang,
                                ms_batch_size=ms_batch_size, batch_callback=batch_callback,
                                warnings=warnings, status_callback=status_callback,
                                is_canceled=is_canceled,
                                fallback_mode="google",
                            )
                        return self._run_google_translate(
                            segments=segments,
                            source_texts=source_texts,
                            normalized_src=normalized_src,
                            target_lang=target_lang,
                            ms_batch_size=ms_batch_size,
                            batch_callback=batch_callback,
                            warnings=warnings,
                            status_callback=status_callback,
                            is_canceled=is_canceled,
                        )
                else:
                    if supporter_mode:
                        return TranslationResult(
                            success=False,
                            errors=["CapCap AI (Supporter): Supporter activation is required (SUPPORTER_REQUIRED)."],
                            warnings=warnings,
                            stage="ai_direct",
                            primary_provider="supporter_ai",
                        )
                    if local_ai_mode:
                        try:
                            try:
                                from services import local_translate_resources
                            except ModuleNotFoundError:
                                from app.services import local_translate_resources
                            from runtime_paths import workspace_root
                            detail = local_translate_resources.local_ai_status(
                                workspace_root(),
                                variant=os.getenv("CAPCAP_LOCAL_AI_MODEL_VARIANT", "auto"),
                                device=os.getenv("CAPCAP_LOCAL_AI_DEVICE", "auto"),
                            ).get("summary", "")
                        except Exception:
                            detail = ""
                        return TranslationResult(
                            success=False,
                            errors=[detail or "Local AI (Index-Translate-2B) is not installed or ready. Download the model and runtime in Manage Resources."],
                            warnings=warnings,
                            stage="ai_direct",
                            primary_provider="local_ai",
                        )
                    selected_provider = str(os.getenv("OPENAI_PROVIDER") or "google").strip().lower()
                    if selected_provider not in ("google", "bing"):
                        fallback_policy = self._resolve_fallback_policy(provider_type)
                        if fallback_policy == "stop":
                            return TranslationResult(
                                success=False,
                                errors=["AI API key or model is not configured."],
                                warnings=warnings,
                                stage="ai_direct",
                                primary_provider=provider_type,
                            )
                        if fallback_policy == "keep_original":
                            msg = "AI API key or model is not configured.\nAI Provider is unavailable. Keeping original text."
                            print(f"[AI Translation] WARNING: {msg}")
                            warnings.append(msg)
                            if status_callback:
                                try:
                                    status_callback("Original text", msg)
                                except Exception:
                                    pass
                            return self._fallback_untranslated_segments(
                                segments=segments,
                                source_texts=source_texts,
                                completed={},
                                normalized_src=normalized_src,
                                target_lang=target_lang,
                                ms_batch_size=ms_batch_size,
                                batch_callback=batch_callback,
                                warnings=warnings,
                                status_callback=status_callback,
                                is_canceled=is_canceled,
                                fallback_mode="keep_original",
                            )
                        if fallback_policy == "bing":
                            msg = "AI API key or model is not configured.\nAI Provider is unavailable. Falling back to Bing Translator."
                            print(f"[AI Translation] WARNING: {msg}")
                            warnings.append(msg)
                            if status_callback:
                                try:
                                    status_callback("Bing Translator", msg)
                                except Exception:
                                    pass
                            return self._run_bing_translate(
                                segments=segments,
                                source_texts=source_texts,
                                normalized_src=normalized_src,
                                target_lang=target_lang,
                                ms_batch_size=ms_batch_size,
                                batch_callback=batch_callback,
                                warnings=warnings,
                                is_fallback=True,
                                status_callback=status_callback,
                                is_canceled=is_canceled,
                            )
                        msg = "AI API key or model is not configured.\nAI Provider is unavailable. Falling back to Google Translate..."
                        print(f"[AI Translation] WARNING: {msg}")
                        warnings.append(msg)
                        if status_callback:
                            try:
                                status_callback("Google Translate", msg)
                            except Exception:
                                pass
                    elif selected_provider == "bing":
                        print("[AI Translation] Bing Translator selected.")
                        if status_callback:
                            try:
                                status_callback("Bing Translator", "")
                            except Exception:
                                pass
                    else:
                        print("[AI Translation] Google Translate selected.")
                        if status_callback:
                            try:
                                status_callback("Google Translate", "")
                            except Exception:
                                pass

            selected_provider = str(os.getenv("OPENAI_PROVIDER") or "google").strip().lower()

            # If Bing Translator is explicitly chosen
            if selected_provider == "bing" and override_provider != "google":
                return self._run_bing_translate(
                    segments=segments,
                    source_texts=source_texts,
                    normalized_src=normalized_src,
                    target_lang=target_lang,
                    ms_batch_size=ms_batch_size,
                    batch_callback=batch_callback,
                    warnings=warnings,
                    status_callback=status_callback,
                    is_canceled=is_canceled,
                )

            return self._run_google_translate(
                segments=segments,
                source_texts=source_texts,
                normalized_src=normalized_src,
                target_lang=target_lang,
                ms_batch_size=ms_batch_size,
                batch_callback=batch_callback,
                warnings=warnings,
                status_callback=status_callback,
                is_canceled=is_canceled,
            )
        except InterruptedError:
            return TranslationResult(success=False, errors=["canceled"], stage="translate")

    def _fallback_untranslated_segments(
        self, *, segments, source_texts, completed, normalized_src, target_lang,
        ms_batch_size, batch_callback, warnings, status_callback, is_canceled,
        fallback_mode: str = "google",
    ):
        """Keep validated AI cues at their original indices; fill only gaps."""
        merged = [completed.get(index) for index in range(len(segments))]
        index = 0
        while index < len(segments):
            if is_canceled and is_canceled():
                raise InterruptedError("Translation canceled by user.")
            if merged[index] is not None:
                index += 1
                continue
            start = index
            while index < len(segments) and merged[index] is None:
                index += 1

            def forward_batch(offset, cues):
                if batch_callback:
                    batch_callback(start + offset, cues)

            if fallback_mode == "keep_original":
                gap_cues = clone_with_texts(
                    segments[start:index], source_texts[start:index],
                    provider="original", polished=False,
                )
                if batch_callback:
                    batch_callback(start, gap_cues)
                merged[start:index] = gap_cues
            elif fallback_mode == "bing":
                fallback = self._run_bing_translate(
                    segments=segments[start:index], source_texts=source_texts[start:index],
                    normalized_src=normalized_src, target_lang=target_lang,
                    ms_batch_size=ms_batch_size, batch_callback=forward_batch,
                    warnings=warnings, is_fallback=True,
                    status_callback=status_callback, is_canceled=is_canceled,
                )
                if not fallback.success:
                    return fallback
                merged[start:index] = fallback.segments
            else:
                fallback = self._run_google_translate(
                    segments=segments[start:index], source_texts=source_texts[start:index],
                    normalized_src=normalized_src, target_lang=target_lang,
                    ms_batch_size=ms_batch_size, batch_callback=forward_batch,
                    warnings=warnings, status_callback=status_callback, is_canceled=is_canceled,
                )
                if not fallback.success:
                    return fallback
                merged[start:index] = fallback.segments

        providers = list(dict.fromkeys(cue.get("provider", "") for cue in merged))
        return TranslationResult(
            success=True, segments=merged, warnings=warnings, stage="translation",
            primary_provider=" -> ".join(provider for provider in providers if provider),
            used_fallback=True,
        )

    def _run_google_translate(
        self,
        *,
        segments: list[dict],
        source_texts: list[str],
        normalized_src: str,
        target_lang: str,
        ms_batch_size: int,
        batch_callback,
        warnings: list[str],
        status_callback=None,
        is_canceled=None,
    ) -> TranslationResult:
        print("=" * 60)
        print(f"[Translation] Starting Google web translate (batch_size={ms_batch_size})...")
        print("[Translation] Prompt: Google Web API (No custom prompt / No LLM)")
        print("[Translation] Speaker Diarization: DISABLED (Not supported by Google Translate)")
        print("=" * 60)
        if status_callback:
            try:
                status_callback("Google Translate", "")
            except Exception:
                pass
        google_failed = False
        try:
            translated_texts = []
            offset = 0
            for batch in split_text_batches(source_texts, ms_batch_size):
                if is_canceled and is_canceled():
                    raise InterruptedError("Translation canceled by user.")
                translated_batch = self.google_web.translate_batch(
                    batch,
                    src_lang=normalized_src,
                    target_lang=target_lang,
                )
                translated_texts.extend(translated_batch)
                self._emit_batch_callback(
                    batch_callback=batch_callback,
                    base_segments=segments,
                    start_idx=offset,
                    translated_texts=translated_batch,
                    provider="google-web",
                    polished=False,
                )
                offset += len(batch)

            if not validate_texts(translated_texts, len(segments)):
                raise TranslationValidationError("Google web translate returned an invalid number of segments.")

            print("[Translation] Success: Google web translate completed.")
            final_segments = clone_with_texts(segments, translated_texts, provider="google-web", polished=False)
            return TranslationResult(
                success=True,
                segments=final_segments,
                warnings=warnings,
                stage="translation",
                primary_provider="google-web",
                used_fallback=bool(warnings),
            )
        except InterruptedError:
            raise
        except Exception as exc:
            google_failed = True
            msg = f"Google web translate failed. Auto-falling back to Bing Translator... ({exc})"
            print(f"[Translation] WARNING: {msg}")
            warnings.append(msg)

        if google_failed:
            if status_callback:
                try:
                    status_callback("Bing Translator", "Google web translate error. Auto-falling back to Bing Translator...")
                except Exception:
                    pass
            return self._run_bing_translate(
                segments=segments,
                source_texts=source_texts,
                normalized_src=normalized_src,
                target_lang=target_lang,
                ms_batch_size=ms_batch_size,
                batch_callback=batch_callback,
                warnings=warnings,
                is_fallback=True,
                status_callback=status_callback,
                is_canceled=is_canceled,
            )

    def _run_bing_translate(
        self,
        *,
        segments: list[dict],
        source_texts: list[str],
        normalized_src: str,
        target_lang: str,
        ms_batch_size: int,
        batch_callback,
        warnings: list[str],
        is_fallback: bool = False,
        status_callback=None,
        is_canceled=None,
    ) -> TranslationResult:
        print("=" * 60)
        action = "Auto-fallback to Bing web translate" if is_fallback else "Starting Bing web translate"
        print(f"[Translation] {action} (batch_size={ms_batch_size})...")
        print("[Translation] Prompt: Bing Web API (No custom prompt / No LLM)")
        print("[Translation] Speaker Diarization: DISABLED (Not supported by Bing Translator)")
        print("=" * 60)
        if status_callback:
            try:
                status_callback("Bing Translator", "Auto-falling back to Bing Translator..." if is_fallback else "")
            except Exception:
                pass
        try:
            translated_texts = []
            offset = 0
            for batch in split_text_batches(source_texts, ms_batch_size):
                if is_canceled and is_canceled():
                    raise InterruptedError("Translation canceled by user.")
                translated_batch = self.bing_web.translate_batch(
                    batch,
                    src_lang=normalized_src,
                    target_lang=target_lang,
                )
                translated_texts.extend(translated_batch)
                self._emit_batch_callback(
                    batch_callback=batch_callback,
                    base_segments=segments,
                    start_idx=offset,
                    translated_texts=translated_batch,
                    provider="bing-web",
                    polished=False,
                )
                offset += len(batch)

            if not validate_texts(translated_texts, len(segments)):
                raise TranslationValidationError("Bing web translate returned an invalid number of segments.")

            print("[Translation] Success: Bing web translate completed.")
            final_segments = clone_with_texts(segments, translated_texts, provider="bing-web", polished=False)
            return TranslationResult(
                success=True,
                segments=final_segments,
                warnings=warnings,
                stage="translation",
                primary_provider="bing-web",
                used_fallback=bool(warnings) or is_fallback,
            )
        except InterruptedError:
            raise
        except Exception as exc:
            return TranslationResult(
                success=False,
                errors=[f"Bing web translate failed: {exc}"],
                warnings=warnings,
                stage="translation",
            )

    def rewrite_segments(
        self,
        source_segments: list[dict],
        translated_segments: list[dict],
        *,
        src_lang: str = "zh-Hans",
        target_lang: str = "vi",
        style_instruction: str = "",
        batch_callback=None,
    ) -> TranslationResult:
        if not source_segments:
            return TranslationResult(success=False, errors=["No source segments to rewrite."], stage="rewrite")
        if not translated_segments:
            return TranslationResult(success=False, errors=["No translated segments to rewrite."], stage="rewrite")
        if len(source_segments) != len(translated_segments):
            return TranslationResult(
                success=False,
                errors=["Source and translated subtitle counts do not match."],
                stage="rewrite",
            )

        provider_type, polisher = self._resolve_ai_provider()
        if provider_type == "supporter_ai":
            return TranslationResult(
                success=False,
                errors=["CapCap AI (Supporter) only supports subtitle translation, not rewriting."],
                stage="rewrite",
            )
        if provider_type == "local_ai":
            return TranslationResult(
                success=False,
                errors=["Local AI (Index-Translate-2B) only supports subtitle translation."],
                stage="rewrite",
            )
        if not polisher.is_configured():
            return TranslationResult(
                success=False,
                errors=[f"AI provider '{provider_type}' is not configured."],
                stage="rewrite",
            )

        source_texts = [s.get("source_text") or s.get("text") or "" for s in source_segments]
        translated_texts = [s.get("text") or "" for s in translated_segments]
        source_speakers = [
            str(s.get("metadata", {}).get("speaker") or s.get("speaker") or "").strip()
            for s in source_segments
        ]
        has_speakers = any(bool(spk) for spk in source_speakers)
        normalized_src = self._normalize_source_language(src_lang)

        try:
            env_batch_str = (os.getenv("CAPCAP_AI_TRANSLATION_MAX_SEGMENTS") or "").strip()
            if env_batch_str.isdigit() and int(env_batch_str) > 0:
                rewrite_batch_size = min(int(env_batch_str), len(source_texts))
            else:
                rewrite_batch_size = min(40, len(source_texts)) if provider_type == "ollama" else len(source_texts)
            rewritten_texts, providers_used, warnings = self._run_ai_batches(
                polisher=polisher,
                provider_type=provider_type,
                source_texts=source_texts,
                translated_texts=translated_texts,
                source_speakers=source_speakers if has_speakers else None,
                src_lang=normalized_src,
                target_lang=target_lang,
                style_instruction=style_instruction,
                polish_batch_size=rewrite_batch_size,
                batch_callback=batch_callback,
                base_segments=source_segments,
            )
            if not validate_texts(rewritten_texts, len(source_segments)):
                raise TranslationValidationError("AI rewrite returned an invalid number of segments.")

            final_segments = []
            for source_seg, rewritten_text in zip(source_segments, rewritten_texts):
                final_segments.append(
                    {
                        "start": source_seg["start"],
                        "end": source_seg["end"],
                        "text": (rewritten_text or "").strip(),
                        "source_text": source_seg.get("source_text") or source_seg.get("text", ""),
                        "provider": provider_type,
                        "polished": True,
                    }
                )
            return TranslationResult(
                success=True,
                segments=final_segments,
                warnings=warnings,
                stage="rewrite",
                primary_provider=" -> ".join(providers_used) or provider_type,
                used_fallback=bool(warnings),
            )
        except Exception as exc:
            return TranslationResult(success=False, errors=[str(exc)], stage="rewrite")

    def translate_srt(self, srt_content: str, **kwargs) -> TranslationResult:
        segments = parse_srt(srt_content)
        return self.translate_segments(segments=segments, **kwargs)

    def result_to_srt(self, result: TranslationResult) -> str:
        return to_srt(result.segments)

    def summarize_video(self, transcript, *, override_provider="", progress, is_canceled):
        from .video_summary import generate_video_summary

        return self._run_video_analysis(generate_video_summary, transcript, override_provider, progress, is_canceled,
                                        json_reply_key="summary")

    def shorten_subtitles(self, source, *, override_provider="", progress, is_canceled, batch_callback=None):
        from functools import partial
        from .subtitle_shortening import generate_subtitle_shortening

        generate = partial(generate_subtitle_shortening, batch_callback=batch_callback)
        return self._run_video_analysis(generate, source, override_provider, progress, is_canceled,
                                        json_reply_key="rewrites", reuse_conversation=True)

    def audit_subtitles(self, source, *, override_provider="", progress, is_canceled, batch_callback=None):
        from functools import partial
        from .ai_subtitle_qa import run_ai_subtitle_qa

        generate = partial(run_ai_subtitle_qa, batch_callback=batch_callback)
        return self._run_video_analysis(
            generate,
            source,
            override_provider,
            progress,
            is_canceled,
            json_reply_key="findings",
            reuse_conversation=True,
        )

    def suggest_video_hooks(self, summary, *, override_provider="", progress, is_canceled):
        from .video_summary import generate_video_hooks

        return self._run_video_analysis(generate_video_hooks, summary, override_provider, progress, is_canceled,
                                        json_reply_key="hooks")

    def write_video_recap(self, source, *, override_provider="", progress, is_canceled):
        from .video_recap import generate_video_recap

        return self._run_video_analysis(generate_video_recap, source, override_provider, progress, is_canceled,
                                        json_reply_key="segments")

    def _run_video_analysis(self, generate, source, override_provider, progress, is_canceled, *, json_reply_key,
                            reuse_conversation=False):
        effective_provider = resolve_analysis_provider(override_provider)
        if effective_provider in {"google", "bing"}:
            raise TranslationConfigError("Select an AI provider in Settings.")
        provider_type, provider = self._resolve_ai_provider(effective_provider)
        if provider_type == "supporter_ai":
            raise TranslationConfigError(
                "CapCap AI (Supporter) only supports subtitle translation. "
                "Select an AI provider for analysis in Settings."
            )
        if provider_type == "local_ai":
            raise TranslationConfigError(
                "Local AI (Index-Translate-2B) only supports subtitle translation. "
                "Select an AI provider for analysis in Settings."
            )
        if not provider.is_configured():
            raise TranslationConfigError(f"AI provider '{provider_type}' is not configured. Check Settings.")
        if isinstance(provider, BrowserBridgePolisherProvider):
            return provider.run_video_analysis(
                generate, source, progress=progress, is_canceled=is_canceled, json_reply_key=json_reply_key,
                **({"reuse_conversation": True} if reuse_conversation else {}),
            )
        return generate(source, provider.generate_text, progress=progress, is_canceled=is_canceled)

    def extract_dialogue_context(
        self,
        segments: list[dict],
        src_lang: str = "zh-Hans",
        target_lang: str = "vi",
        override_provider: str = "",
        user_guidance: str = "",
        existing_context: str = "",
    ) -> str:
        """Analyze dialogue context and character address rules without translating."""
        if not segments:
            return ""
        effective_provider = resolve_analysis_provider(override_provider)
        if effective_provider in {"google", "bing"}:
            raise TranslationConfigError("Select an AI provider in Settings.")
        provider_type, polisher = self._resolve_ai_provider(effective_provider)
        if provider_type == "supporter_ai":
            raise TranslationConfigError(
                "CapCap AI (Supporter) only supports subtitle translation. "
                "Select an AI provider for analysis in Settings."
            )
        if provider_type == "local_ai":
            raise TranslationConfigError(
                "Local AI (Index-Translate-2B) only supports subtitle translation. "
                "Select an AI provider for analysis in Settings."
            )
        if not polisher or not getattr(polisher, "is_configured", lambda: False)():
            raise TranslationConfigError(
                f"AI Provider '{provider_type}' is not configured. Please set API key or check Settings."
            )
        normalized_src = self._normalize_source_language(src_lang)
        return learn_dialogue_context(
            source_segments=segments,
            polisher=polisher,
            src_lang=normalized_src,
            target_lang=target_lang,
            max_cues=300,
            user_guidance=user_guidance,
            existing_context=existing_context,
            raise_on_error=True,
        )

    def _normalize_source_language(self, src_lang: str) -> str:
        mapping = {
            "auto": "zh-Hans",
            "zh": "zh-Hans",
            "zh-cn": "zh-Hans",
            "zh-hans": "zh-Hans",
            "ja": "ja",
            "ko": "ko",
            "en": "en",
            "vi": "vi",
        }
        key = (src_lang or "zh").strip().lower()
        return mapping.get(key, src_lang)

    def _resolve_ai_provider(self, override_provider: str = ""):
        # All selectable API providers use the same compatible client.  The
        # provider definition here is the only place needed to add another
        # OpenAI-compatible service in the future.
        configured_provider = (
            override_provider or os.getenv("OPENAI_PROVIDER") or os.getenv("AI_POLISHER_PROVIDER") or "gemini"
        ).strip().lower()
        if configured_provider in ("browser_ai", "gemini_web", "chatgpt_web"):
            if configured_provider == "gemini_web":
                platform = "gemini"
            elif configured_provider == "chatgpt_web":
                platform = "chatgpt"
            else:
                platform = os.getenv("CAPCAP_BROWSER_AI_PLATFORM", "gemini").strip().lower()
            return "browser_ai", BrowserBridgePolisherProvider(provider_id="browser_ai", platform=platform)
        if configured_provider == "supporter_ai":
            return "supporter_ai", SupporterTranslationProvider()
        if configured_provider == "local_ai":
            return "local_ai", LocalAITranslationProvider()

        provider_type = _normalize_provider_id(configured_provider)
        definitions = dict(OPENAI_COMPATIBLE_API_PROVIDERS)
        definitions["ollama"] = ("Ollama", "OPENAI", "http://localhost:11434/v1", "gemma4:31b-cloud")
        if provider_type not in definitions:
            provider_type = "google_ai_studio"
        display_name, env_prefix, base_url, default_model = definitions[provider_type]
        provider = OpenAICompatiblePolisherProvider(
            provider_id=provider_type,
            display_name=display_name,
            env_prefix=env_prefix,
            default_base_url=base_url,
            default_model=default_model,
        )
        if provider_type == "ollama":
            ollama_model = os.getenv("OLLAMA_MODEL", "").strip()
            if not ollama_model:
                ollama_model = os.getenv("OPENAI_MODEL", "").strip()
            if ollama_model:
                provider.model_name = ollama_model
            ollama_base_url = os.getenv("OLLAMA_BASE_URL", "").strip()
            if not ollama_base_url:
                ollama_base_url = os.getenv("OPENAI_BASE_URL", "").strip()
            if ollama_base_url:
                provider.base_url = ollama_base_url
            if not provider.api_key:
                provider.api_key = os.getenv("OLLAMA_API_KEY", "").strip() or "ollama"
        return provider_type, provider

    def _describe_ai_provider(self, provider_type: str) -> str:
        names = {
            provider_id: spec[0]
            for provider_id, spec in OPENAI_COMPATIBLE_API_PROVIDERS.items()
        }
        names.update({
            "ollama": "Ollama",
            "browser_ai": "Web Browser AI",
            "supporter_ai": "CapCap AI (Supporter)",
            "local_ai": "Local AI",
        })
        name = names.get(provider_type, "AI")
        try:
            model = getattr(self._resolve_ai_provider(provider_type)[1], "model_name", "")
        except Exception:
            model = ""
        return f"{name} ({model})" if model else name

    def _run_ai_batches(
        self,
        *,
        polisher,
        provider_type: str,
        source_texts: list[str],
        translated_texts: list[str] | None,
        source_speakers: list[str] | None = None,
        src_lang: str,
        target_lang: str,
        style_instruction: str,
        custom_system_prompt: str = "",
        context_guidance: str = "",
        polish_batch_size: int,
        batch_callback=None,
        base_segments: list[dict] | None = None,
        is_canceled=None,
        batch_cache=None,
    ) -> tuple[list[str], list[str], list[str]]:
        warnings = []
        providers_used = set()
        is_supporter = (provider_type or "").strip().lower() == "supporter_ai"
        is_local_ai = (provider_type or "").strip().lower() == "local_ai"

        # Modern cloud models benefit from enough neighbouring subtitle cues
        # to keep terminology, names, and tone consistent.  Do not rely only
        # on a cue count though: long subtitle files can still exceed a
        # provider's practical context/output budget.  The same boundaries
        # are used for source and draft text, preventing misaligned rewrites.
        force_ordered = (
            is_supporter
            or is_local_ai
            or bool(batch_cache and batch_cache.uses_ordered_plan(polish_batch_size))
        )
        batches, full_context_request = self._build_ai_batches(
            source_texts=source_texts,
            translated_texts=translated_texts,
            source_speakers=source_speakers,
            requested_max_segments=polish_batch_size,
            provider_type=provider_type,
            **({"force_ordered": True} if force_ordered else {}),
        )
        if not full_context_request:
            print(
                "[AI Translation] Batching: "
                f"segments={len(source_texts)}, requests={len(batches)}, "
                f"max_segments={max((len(source) for source, *_ in batches), default=0)}"
            )
        use_parallel = os.getenv("CAPCAP_TRANSLATION_PARALLEL_BATCHES", "0").strip().lower() in ("1", "true", "yes")
        worker_limit = 4
        if is_supporter:
            use_parallel = False
        elif is_local_ai:
            worker_limit = polisher.effective_slots()
            use_parallel = worker_limit > 1
        elif (provider_type or "").strip().lower() in ("browser_ai", "gemini_web", "chatgpt_web"):
            browser_workers = os.getenv("CAPCAP_BROWSER_AI_WORKERS", "1").strip()
            worker_limit = int(browser_workers) if browser_workers in ("1", "2", "3", "4") else 1
            use_parallel = worker_limit > 1
            polisher.parallel_batches = use_parallel
        mode = "full_context" if full_context_request else ("parallel" if use_parallel else "sequential")
        print(
            f"[AI Translation] Batch plan: mode={mode}, "
            f"batch_sizes={[len(batch[0]) for batch in batches]}, "
            f"max_tokens_per_batch={[batch[2] for batch in batches]}", flush=True,
        )

        try:
            if full_context_request or (len(batches) > 1 and use_parallel):
                return self._run_ai_batch_requests(
                    polisher=polisher,
                    batches=batches,
                    src_lang=src_lang,
                    target_lang=target_lang,
                    style_instruction=style_instruction,
                    custom_system_prompt=custom_system_prompt,
                    context_guidance=context_guidance,
                    max_workers=1 if full_context_request else min(len(batches), worker_limit),
                    batch_callback=batch_callback,
                    base_segments=base_segments,
                    provider_type=provider_type,
                    is_canceled=is_canceled,
                    batch_cache=batch_cache,
                )
            else:
                return self._run_ai_batches_sequential(
                    polisher=polisher,
                    batches=batches,
                    src_lang=src_lang,
                    target_lang=target_lang,
                    style_instruction=style_instruction,
                    custom_system_prompt=custom_system_prompt,
                    context_guidance=context_guidance,
                    batch_callback=batch_callback,
                    base_segments=base_segments,
                    provider_type=provider_type,
                    is_canceled=is_canceled,
                    batch_cache=batch_cache,
                )
        except InterruptedError:
            raise
        except TranslationValidationError as exc:
            if (not full_context_request or is_supporter
                    or (provider_type or "").strip().lower() in ("browser_ai", "gemini_web", "chatgpt_web")):
                raise
            print("[AI Translation] Full-context response incomplete. Retrying with ordered batches.")
            if batch_cache:
                batch_cache.save_ordered_plan(polish_batch_size)
            fallback_batches, _unused_full_context = self._build_ai_batches(
                source_texts=source_texts,
                translated_texts=translated_texts,
                source_speakers=source_speakers,
                requested_max_segments=polish_batch_size,
                force_ordered=True,
                provider_type=provider_type,
            )
            print(
                "[AI Translation] Ordered batch retry: "
                f"requests={len(fallback_batches)}, "
                f"max_segments={max((len(source) for source, *_ in fallback_batches), default=0)}"
            )
            try:
                if use_parallel:
                    recovered = self._run_ai_batch_requests(
                        polisher=polisher,
                        batches=fallback_batches,
                        src_lang=src_lang,
                        target_lang=target_lang,
                        style_instruction=style_instruction,
                        custom_system_prompt=custom_system_prompt,
                        context_guidance=context_guidance,
                        max_workers=min(len(fallback_batches), worker_limit),
                        batch_callback=batch_callback,
                        base_segments=base_segments,
                        provider_type=provider_type,
                        is_canceled=is_canceled,
                        batch_cache=batch_cache,
                    )
                else:
                    recovered = self._run_ai_batches_sequential(
                        polisher=polisher,
                        batches=fallback_batches,
                        src_lang=src_lang,
                        target_lang=target_lang,
                        style_instruction=style_instruction,
                        custom_system_prompt=custom_system_prompt,
                        context_guidance=context_guidance,
                        batch_callback=batch_callback,
                        base_segments=base_segments,
                        provider_type=provider_type,
                        is_canceled=is_canceled,
                        batch_cache=batch_cache,
                    )
                print("[AI Translation] Batch translation completed successfully.")
                return recovered
            except InterruptedError:
                raise
            except Exception as batch_exc:
                print(f"[AI Translation] AI batch translation failed. Falling back to Google Translate. ({batch_exc})")
                raise AIBatchTranslationError(str(batch_exc)) from batch_exc
        finally:
            if hasattr(polisher, "finish_session"):
                try:
                    polisher.finish_session()
                except Exception:
                    pass

    def _run_ai_batches_sequential(
        self,
        *,
        polisher,
        batches: list[tuple[list[str], list[str] | None, int, list[str] | None]],
        src_lang: str,
        target_lang: str,
        style_instruction: str,
        custom_system_prompt: str = "",
        context_guidance: str = "",
        batch_callback=None,
        base_segments: list[dict] | None = None,
        provider_type: str = "",
        is_canceled=None,
        batch_cache=None,
    ) -> tuple[list[str], list[str], list[str]]:
        """Execute batches sequentially, carrying forward confirmed pronouns and dialogue boundary cues."""
        warnings: list[str] = []
        providers_used: set[str] = set()
        translated_texts: list[str] = []
        if hasattr(polisher, "begin_batch_requests"):
            polisher.begin_batch_requests()

        is_ollama = (provider_type or "").strip().lower() == "ollama"
        is_local_ai = (provider_type or "").strip().lower() == "local_ai"
        try:
            if is_ollama:
                batch_timeout = int(os.getenv("CAPCAP_OLLAMA_TIMEOUT") or "3600")
            elif is_local_ai:
                batch_timeout = int(os.getenv("CAPCAP_LOCAL_AI_TIMEOUT") or "600")
            else:
                batch_timeout = int(os.getenv("CAPCAP_AI_TIMEOUT") or "300")
        except (ValueError, TypeError):
            batch_timeout = 3600 if is_ollama else (600 if is_local_ai else 300)

        ledger = RollingContextLedger(base_context=context_guidance)

        total_batches = len(batches)
        total_cues = sum(len(b[0]) for b in batches)
        offset = 0
        for idx, batch_item in enumerate(batches):
            if is_canceled and is_canceled():
                print("[AI Translation] Translation canceled by user.")
                raise InterruptedError("Translation canceled by user.")

            source_batch = batch_item[0]
            draft_batch = batch_item[1]
            max_tokens = batch_item[2]
            speaker_batch = batch_item[3] if len(batch_item) > 3 else None

            current_guidance = build_rolling_context_guidance(ledger)
            browser_context = {}
            if (provider_type or "").strip().lower() in ("browser_ai", "gemini_web", "chatgpt_web"):
                browser_context = {
                    "_base_context_guidance": context_guidance,
                    "_batch_context_guidance": build_rolling_context_guidance(ledger, include_base_context=False),
                }

            batch_result, batch_warnings, provider_name = self._translate_ai_batch(
                polisher=polisher,
                batch_number=idx + 1,
                total_batches=total_batches,
                start_offset=offset,
                total_cues=total_cues,
                source_texts=source_batch,
                translated_texts=draft_batch,
                source_speakers=speaker_batch,
                src_lang=src_lang,
                target_lang=target_lang,
                style_instruction=style_instruction,
                custom_system_prompt=custom_system_prompt,
                context_guidance=current_guidance,
                **browser_context,
                max_tokens=max_tokens,
                timeout=batch_timeout,
                is_canceled=is_canceled,
                batch_cache=batch_cache,
            )
            translated_texts.extend(batch_result)
            tracker = getattr(polisher, 'context_revisions', None)
            if tracker is not None and getattr(polisher, 'supports_context_updates', False) is True:
                tracker.commit(idx + 1, batch_result)
            warnings.extend(batch_warnings)
            if provider_name:
                providers_used.add(provider_name)

            if tracker is not None and getattr(polisher, 'supports_context_updates', False) is True:
                ledger.set_preceding_cues(list(zip(source_batch, batch_result))[-4:])
            else:
                update_ledger_from_batch(ledger, source_batch, batch_result)

            if batch_callback is not None and base_segments is not None:
                self._emit_batch_callback(
                    batch_callback=batch_callback,
                    base_segments=base_segments,
                    start_idx=offset,
                    translated_texts=batch_result,
                    provider=provider_name or provider_type,
                    polished=True,
                )
            offset += len(source_batch)

            if total_batches > 1:
                print(
                    f"[AI Translation] Completed batch {idx + 1}/{total_batches} "
                    f"({len(source_batch)} cues). Rolling memory: {len(ledger.confirmed_rules)} rules."
                )
                if idx + 1 < total_batches:
                    time.sleep(0.25)
                    if is_canceled and is_canceled():
                        print("[AI Translation] Translation canceled by user.")
                        raise InterruptedError("Translation canceled by user.")

        return translated_texts, sorted(providers_used), warnings

    @staticmethod
    def _translate_ai_batch(*, polisher, batch_number, total_batches, start_offset, total_cues=0,
                            batch_cache=None, **kwargs):
        trace = f"{os.getpid()}:{threading.get_ident()}"
        label = f"batch={batch_number}/{total_batches} cues={start_offset + 1}-{start_offset + len(kwargs['source_texts'])}"
        started = time.monotonic()
        is_canceled = kwargs.get("is_canceled")
        if is_canceled and is_canceled():
            raise InterruptedError("Translation canceled by user.")
        tracker = getattr(polisher, "context_revisions", None)
        cache_key = batch_cache.batch_key(batch_number, start_offset,
                                         dict(kwargs, context_tracking=tracker is not None)) if batch_cache else None
        if batch_cache:
            cached = batch_cache.load_batch(cache_key, count=len(kwargs["source_texts"]),
                                             tracker=tracker, number=batch_number)
            if cached is not None:
                print(f"[Translation Cache] HIT {label} returned_cues={len(cached[0])}", flush=True)
                record_cached = getattr(polisher, "record_cached_batch", None)
                if callable(record_cached):
                    try:
                        record_cached(batch_number=batch_number, total_batches=total_batches, start_offset=start_offset,
                                      count=len(cached[0]), total_cues=total_cues)
                    except Exception as progress_exc:
                        print(f"[Translation Cache] Progress update skipped: {type(progress_exc).__name__}", flush=True)
                return cached
        print(
            f"[AI Translation] Batch START trace={trace} {label} "
            f"context_chars={len(kwargs.get('context_guidance') or '')}\n", end="", flush=True,
        )
        try:
            polish_kwargs = dict(kwargs)
            try:
                import inspect
                sig = inspect.signature(polisher.polish_batch)
                if any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()) or "batch_number" in sig.parameters:
                    polish_kwargs.update({
                        "batch_number": batch_number,
                        "total_batches": total_batches,
                        "start_offset": start_offset,
                        "total_cues": total_cues,
                    })
            except Exception:
                pass
            result = polisher.polish_batch(**polish_kwargs)
            if not validate_texts(result[0], len(kwargs["source_texts"])):
                raise TranslationValidationError("AI batch returned incomplete or invalid subtitles.")
            if batch_cache:
                batch_cache.save_batch(cache_key, result, tracker=tracker, number=batch_number)
        except Exception as exc:
            print(
                f"[AI Translation] Batch ERROR trace={trace} {label} "
                f"elapsed={time.monotonic() - started:.2f}s error_type={type(exc).__name__}\n",
                end="", flush=True,
            )
            raise
        print(
            f"[AI Translation] Batch DONE trace={trace} {label} "
            f"elapsed={time.monotonic() - started:.2f}s returned_cues={len(result[0])}\n",
            end="", flush=True,
        )
        return result

    def _run_ai_batch_requests(
        self,
        *,
        polisher,
        batches,
        src_lang,
        target_lang,
        style_instruction,
        custom_system_prompt="",
        context_guidance="",
        max_workers,
        batch_callback=None,
        base_segments: list[dict] | None = None,
        provider_type: str = "",
        is_canceled=None,
        batch_cache=None,
    ):
        """Submit validated ordered batches and merge their results by index."""
        warnings = []
        providers_used = set()
        translated_texts_map = {}
        committed_context_batches = set()
        is_ollama = (provider_type or "").strip().lower() == "ollama"
        is_local_ai = (provider_type or "").strip().lower() == "local_ai"
        try:
            if is_ollama:
                batch_timeout = int(os.getenv("CAPCAP_OLLAMA_TIMEOUT") or "3600")
            elif is_local_ai:
                batch_timeout = int(os.getenv("CAPCAP_LOCAL_AI_TIMEOUT") or "600")
            else:
                batch_timeout = int(os.getenv("CAPCAP_AI_TIMEOUT") or "300")
        except (ValueError, TypeError):
            batch_timeout = 3600 if is_ollama else (600 if is_local_ai else 300)
        total_cues = sum(len(b[0]) for b in batches)
        if hasattr(polisher, "begin_batch_requests"):
            polisher.begin_batch_requests()
        executor = concurrent.futures.ThreadPoolExecutor(max_workers=max(1, max_workers))
        try:
            future_to_idx = {}
            next_submit, next_commit = 0, 0
            def submit(idx):
                batch_item = batches[idx]
                source_batch = batch_item[0]
                translated_batch = batch_item[1]
                max_tokens = batch_item[2]
                speaker_batch = batch_item[3] if len(batch_item) > 3 else None
                future = executor.submit(
                    copy_context().run,
                    self._translate_ai_batch,
                    polisher=polisher,
                    batch_number=idx + 1,
                    total_batches=len(batches),
                    start_offset=sum(len(batches[i][0]) for i in range(idx)),
                    total_cues=total_cues,
                    source_texts=source_batch,
                    translated_texts=translated_batch,
                    source_speakers=speaker_batch,
                    src_lang=src_lang,
                    target_lang=target_lang,
                    style_instruction=style_instruction,
                    custom_system_prompt=custom_system_prompt,
                    context_guidance=context_guidance,
                    max_tokens=max_tokens,
                    timeout=batch_timeout,
                    is_canceled=is_canceled,
                    batch_cache=batch_cache,
                )
                future_to_idx[future] = idx
                return future

            remaining = {submit(idx) for idx in range(min(max_workers, len(batches)))}
            next_submit = len(remaining)
            while remaining:
                if is_canceled and is_canceled():
                    for f in remaining:
                        f.cancel()
                    raise InterruptedError("Translation canceled by user.")
                done, remaining = concurrent.futures.wait(
                    remaining, timeout=0.25, return_when=concurrent.futures.FIRST_COMPLETED
                )
                batch_error = None
                for future in done:
                    if is_canceled and is_canceled():
                        for f in remaining:
                            f.cancel()
                        raise InterruptedError("Translation canceled by user.")
                    idx = future_to_idx[future]
                    try:
                        batch_result, batch_warnings, provider_name = future.result()
                        translated_texts_map[idx] = batch_result
                        warnings.extend(batch_warnings)
                        if provider_name:
                            providers_used.add(provider_name)
                        if batch_callback is not None and base_segments is not None:
                            start_offset = sum(len(batches[i][0]) for i in range(idx))
                            self._emit_batch_callback(
                                batch_callback=batch_callback,
                                base_segments=base_segments,
                                start_idx=start_offset,
                                translated_texts=batch_result,
                                provider=provider_name or provider_type,
                                polished=True,
                            )
                    except Exception as exc:
                        if isinstance(exc, InterruptedError):
                            raise
                        if isinstance(exc, TranslationValidationError) or batches[idx][1] is None:
                            batch_error = batch_error or exc
                            continue
                        warnings.append(f"Batch {idx + 1} AI polishing failed ({exc}); kept draft.")
                        translated_texts_map[idx] = batches[idx][1]
                if batch_error is not None:
                    raise batch_error
                tracker = getattr(polisher, 'context_revisions', None)
                while next_commit in translated_texts_map:
                    if tracker is not None and getattr(polisher, 'supports_context_updates', False) is True:
                        tracker.commit(next_commit + 1, translated_texts_map[next_commit])
                        committed_context_batches.add(next_commit)
                    next_commit += 1
                while len(remaining) < max_workers and next_submit < len(batches):
                    remaining.add(submit(next_submit))
                    next_submit += 1
        finally:
            try:
                # Keep context evidence from successful batches even if an earlier
                # batch failed or the user canceled while results were buffered.
                tracker = getattr(polisher, 'context_revisions', None)
                if tracker is not None and getattr(polisher, 'supports_context_updates', False) is True:
                    for idx in sorted(translated_texts_map.keys() - committed_context_batches):
                        tracker.commit(idx + 1, translated_texts_map[idx])
            finally:
                try:
                    if hasattr(polisher, "cancel_pending"):
                        polisher.cancel_pending()
                finally:
                    executor.shutdown(wait=False, cancel_futures=True)

        merged = []
        for idx in range(len(batches)):
            merged.extend(translated_texts_map[idx])
        return merged, sorted(providers_used), warnings

    @staticmethod
    def _build_ai_batches(
        *,
        source_texts: list[str],
        translated_texts: list[str] | None,
        source_speakers: list[str] | None = None,
        requested_max_segments: int = 0,
        force_ordered: bool = False,
        provider_type: str = "",
    ) -> tuple[list[tuple[list[str], list[str] | None, int, list[str] | None]], bool]:
        """Create ordered AI batches with both cue and prompt-size limits.

        Prefer one request for the full video whenever its estimated input and
        numbered response fit a conservative provider-independent budget.
        This gives the model full narrative context.  Longer videos fall back
        to ordered context-sized batches.  Environment values are optional
        escape hatches for self-hosted providers with smaller limits.
        """
        if translated_texts is not None and len(source_texts) != len(translated_texts):
            raise TranslationValidationError("Source and draft subtitle counts do not match.")

        is_supporter = (provider_type or "").strip().lower() == "supporter_ai"
        is_local_ai = (provider_type or "").strip().lower() == "local_ai"
        if is_local_ai:
            max_cues = (
                requested_max_segments
                if 5 <= requested_max_segments <= 40
                else LocalAITranslationProvider.configured_batch_size()
            )
            max_chars = 3500
            batches = []
            current_source = []
            current_drafts = [] if translated_texts is not None else None
            current_speakers = [] if source_speakers is not None else None
            current_chars = 0
            for index, raw_source in enumerate(source_texts):
                source = str(raw_source or "")
                if current_source and (
                    len(current_source) >= max_cues
                    or current_chars + len(source) > max_chars
                ):
                    batches.append((current_source, current_drafts, 2048, current_speakers))
                    current_source = []
                    current_drafts = [] if translated_texts is not None else None
                    current_speakers = [] if source_speakers is not None else None
                    current_chars = 0
                current_source.append(source)
                if current_drafts is not None:
                    current_drafts.append(str(translated_texts[index] or ""))
                if current_speakers is not None:
                    current_speakers.append(
                        source_speakers[index] if index < len(source_speakers) else ""
                    )
                current_chars += len(source)
            if current_source:
                batches.append((current_source, current_drafts, 2048, current_speakers))
            print(
                "[AI Translation] Local AI (Index-Translate-2B) batching: "
                f"segments={len(source_texts)}, requests={len(batches)}, "
                f"max_segments={max((len(batch[0]) for batch in batches), default=0)}, "
                f"max_chars_per_request={max_chars}"
            )
            return batches, False
        if is_supporter:
            # The Supporter translation API accepts at most 40 non-blank cues
            # and 6000 Unicode code points per request, and returns one
            # translation per source cue in order.
            cleaned_sources = []
            for text in source_texts:
                value = str(text or "")
                if not value.strip():
                    raise TranslationValidationError(
                        "CapCap AI (Supporter) requires non-blank subtitle texts."
                    )
                if len(value) > 6000:
                    raise TranslationValidationError(
                        "CapCap AI (Supporter) source text exceeds the 6000 character limit."
                    )
                cleaned_sources.append(value)
            batches = []
            current_source = []
            current_drafts = [] if translated_texts is not None else None
            current_speakers = [] if source_speakers is not None else None
            current_chars = 0
            for index, source in enumerate(cleaned_sources):
                if current_source and (
                    len(current_source) >= 40
                    or current_chars + len(source) > 6000
                ):
                    batches.append((current_source, current_drafts, 4096, current_speakers))
                    current_source = []
                    current_drafts = [] if translated_texts is not None else None
                    current_speakers = [] if source_speakers is not None else None
                    current_chars = 0
                current_source.append(source)
                if current_drafts is not None:
                    current_drafts.append(str(translated_texts[index] or ""))
                if current_speakers is not None:
                    current_speakers.append(
                        source_speakers[index] if index < len(source_speakers) else ""
                    )
                current_chars += len(source)
            if current_source:
                batches.append((current_source, current_drafts, 4096, current_speakers))
            print(
                "[AI Translation] CapCap AI (Supporter) batching: "
                f"segments={len(cleaned_sources)}, requests={len(batches)}, "
                f"max_segments={max((len(batch[0]) for batch in batches), default=0)}, "
                "max_chars_per_request=6000"
            )
            return batches, False

        def _env_int(name: str, default: int) -> int:
            try:
                return int(os.getenv(name, str(default)))
            except ValueError:
                return default

        def _estimate_tokens(text: str) -> int:
            # CJK glyphs commonly consume approximately one token each;
            # Latin-script text is generally less dense.  Using the larger
            # estimate keeps the automatic fallback conservative.
            text = str(text or "")
            cjk = sum(
                1 for char in text
                if "\u3400" <= char <= "\u9fff" or "\uf900" <= char <= "\ufaff"
            )
            return cjk + math.ceil((len(text) - cjk) / 3.5)

        source_token_estimate = sum(_estimate_tokens(text) for text in source_texts)
        draft_token_estimate = (
            sum(_estimate_tokens(text) for text in translated_texts)
            if translated_texts is not None else 0
        )
        input_tokens = source_token_estimate + draft_token_estimate + (12 * len(source_texts)) + 220
        # Realistic response token estimate: 1.5x source tokens + 3 tokens per line prefix/newline + 64 padding.
        # This provides a 25-30% conservative safety margin without artificially inflating token counts.
        response_tokens = max(512, math.ceil(max(source_token_estimate, draft_token_estimate) * 1.5) + (3 * len(source_texts)) + 64)

        is_ollama = (provider_type or "").strip().lower() == "ollama"
        is_gemini = (provider_type or "").strip().lower() in ("google_ai_studio", "gemini")
        is_browser_ai = (provider_type or "").strip().lower() in ("browser_ai", "gemini_web", "chatgpt_web")
        default_context_limit = 32000 if is_ollama else 64000
        if is_gemini:
            default_output_limit = 65536
        elif is_ollama:
            default_output_limit = 4096
        else:
            default_output_limit = 8192
        context_limit = max(4096, _env_int("CAPCAP_AI_TRANSLATION_CONTEXT_TOKENS", default_context_limit))
        output_limit = max(2048, _env_int("CAPCAP_AI_TRANSLATION_MAX_OUTPUT_TOKENS", default_output_limit))
        print(
            f"[AI Translation] Token budget: context_limit={context_limit}, output_limit={output_limit}, "
            f"estimated_input={input_tokens}, estimated_response={response_tokens}", flush=True,
        )

        # Smart full-context heuristic (for any language):
        # If estimated response fits safely in single request (<= 6000 tokens and <= 400 cues)
        # AND input tokens fit within context window (<= 48000 tokens),
        # ALWAYS prefer full-context single request for 100% narrative and pronoun consistency!
        safe_single_pass = (
            not force_ordered
            and input_tokens <= min(context_limit, 48000)
            and response_tokens <= min(output_limit, 6000)
            and len(source_texts) <= (30 if is_ollama else (120 if is_browser_ai else 400))
        )

        if safe_single_pass:
            print(
                "[AI Translation] Full-context single pass: "
                f"segments={len(source_texts)}, input~{input_tokens} tokens, output~{response_tokens} tokens."
            )
            # Give the full provider output limit so the model is never cut short.
            # For cloud APIs (8192/65536) this is free; for Ollama (4096) it is still safe.
            single_pass_tokens = output_limit
            return ([(
                list(source_texts),
                list(translated_texts) if translated_texts is not None else None,
                single_pass_tokens,
                list(source_speakers) if source_speakers is not None else None,
            )], True)

        # For long videos exceeding single-pass limits (> 3600 response tokens or > 280 cues):
        # Chunk dynamically by character and token budget (~1800 response tokens per batch,
        # which translates to roughly 80-120 lines depending on language/character density).
        default_batch_tokens = 700 if is_ollama else 1800
        default_max_chars = 4000 if is_ollama else 12000
        default_max_segments = 25 if is_ollama else ((requested_max_segments or 80) if is_browser_ai else (requested_max_segments or 0))

        max_batch_tokens = _env_int("CAPCAP_AI_TRANSLATION_BATCH_TOKENS", default_batch_tokens)
        max_chars = _env_int("CAPCAP_AI_TRANSLATION_MAX_CHARS", default_max_chars)
        max_chars = max(1500, max_chars // (2 if translated_texts is not None else 1))
        max_segments = _env_int("CAPCAP_AI_TRANSLATION_MAX_SEGMENTS", default_max_segments)
        if is_ollama:
            max_segments = _env_int("CAPCAP_OLLAMA_MAX_SEGMENTS", min(25, max_segments) if max_segments > 0 else 25)

        batches: list[tuple[list[str], list[str] | None, int, list[str] | None]] = []
        current_source: list[str] = []
        current_drafts: list[str] | None = [] if translated_texts is not None else None
        current_speakers: list[str] | None = [] if source_speakers is not None else None
        current_chars = 0
        current_response_tokens = 0
        for index, source in enumerate(source_texts):
            source = str(source or "")
            draft = str(translated_texts[index] or "") if translated_texts is not None else ""
            item_chars = len(source) + len(draft) + 16
            item_response_tokens = math.ceil(max(_estimate_tokens(source), _estimate_tokens(draft)) * 1.8) + 10
            if current_source and (
                (max_segments > 0 and len(current_source) >= max_segments)
                or current_chars + item_chars > max_chars
                or current_response_tokens + item_response_tokens > max_batch_tokens
            ):
                batches.append((
                    current_source,
                    current_drafts,
                    max(1024, min(output_limit, math.ceil(current_response_tokens * 2.5) + 256)),
                    current_speakers,
                ))
                current_source = []
                current_drafts = [] if translated_texts is not None else None
                current_speakers = [] if source_speakers is not None else None
                current_chars = 0
                current_response_tokens = 0
            current_source.append(source)
            if current_drafts is not None:
                current_drafts.append(draft)
            if current_speakers is not None:
                current_speakers.append(source_speakers[index] if index < len(source_speakers) else "")
            current_chars += item_chars
            current_response_tokens += item_response_tokens
        if current_source:
            batches.append((
                current_source,
                current_drafts,
                max(1024, min(output_limit, math.ceil(current_response_tokens * 2.5) + 256)),
                current_speakers,
            ))
        return batches, False

    def _emit_batch_callback(
        self,
        *,
        batch_callback,
        base_segments: list[dict],
        start_idx: int,
        translated_texts: list[str],
        provider: str,
        polished: bool,
    ) -> None:
        if batch_callback is None or not translated_texts:
            return
        try:
            batch_segments = clone_with_texts(
                list(base_segments[start_idx:start_idx + len(translated_texts)]),
                list(translated_texts),
                provider=provider,
                polished=polished,
            )
            batch_callback(start_idx, batch_segments)
        except Exception as exc:
            print(f"[Translation] Batch callback skipped: {exc}")
    def _maybe_optimize_subtitle_segments(
        self,
        *,
        polisher,
        provider_type: str,
        source_segments: list[dict],
        translated_segments: list[dict],
        src_lang: str,
        target_lang: str,
        warnings: list[str],
        style_instruction: str = "",
    ) -> list[dict]:
        if not translated_segments:
            return translated_segments
        try:
            print('[AI Subtitle Optimization] Starting subtitle optimization...')
            single_line = self._style_prefers_single_line(style_instruction)
            cleaned_style_instruction = self._strip_layout_markers(style_instruction)
            source_texts = [
                self._build_subtitle_optimization_source_text(seg, single_line=False)
                for seg in source_segments
            ]
            translated_texts = [seg.get('text') or '' for seg in translated_segments]
            style_clause = (
                f' Extra style instruction: {cleaned_style_instruction}'
                if cleaned_style_instruction else ''
            )
            optimization_instruction = render_prompt(
                'subtitle_optimization.instruction.md',
                style_clause=style_clause,
            )
            optimized_texts, providers_used, batch_warnings = self._run_ai_batches(
                polisher=polisher,
                provider_type=provider_type,
                source_texts=source_texts,
                translated_texts=translated_texts,
                src_lang=src_lang,
                target_lang=target_lang,
                style_instruction=optimization_instruction,
                polish_batch_size=len(source_texts),
            )
            warnings.extend(batch_warnings)
            normalized_texts = [
                self._normalize_optimized_subtitle_text(
                    text,
                    source_seg,
                    draft_text=(translated_seg.get('text') or ''),
                    single_line=False,
                )
                for text, source_seg, translated_seg in zip(optimized_texts, source_segments, translated_segments)
            ]
            if not validate_texts(normalized_texts, len(translated_segments)):
                raise TranslationValidationError('Subtitle optimization returned invalid text count.')
            print(f"[AI Subtitle Optimization] Success: completed via {' -> '.join(providers_used) or provider_type}")
            optimized_segments = clone_with_texts(translated_segments, normalized_texts, provider=provider_type, polished=True)
            if single_line:
                before_count = len(optimized_segments)
                optimized_segments = self._split_segments_for_single_line(
                    optimized_segments,
                    polisher=polisher,
                    provider_type=provider_type,
                    target_lang=target_lang,
                )
                print(f'[AI Subtitle Optimization] Single-line cue split: {before_count} -> {len(optimized_segments)} cues')
            return optimized_segments
        except Exception as exc:
            msg = f'Subtitle optimization skipped: {exc}'
            print(f'[AI Subtitle Optimization] WARNING: {msg}')
            warnings.append(msg)
            return translated_segments

    def _build_subtitle_optimization_source_text(self, seg: dict, *, single_line: bool = False) -> str:
        start = float(seg.get('start', 0.0) or 0.0)
        end = float(seg.get('end', 0.0) or 0.0)
        duration = max(0.6, end - start)
        max_cps = self._target_max_cps(duration, single_line=single_line)
        max_chars = self._target_max_chars(duration, single_line=single_line)
        max_lines = 1 if single_line else 2
        return (
            f"[duration={duration:.2f}s][max_cps={max_cps}][max_chars={max_chars}]"
            f"[max_lines={max_lines}] {seg.get('text') or ''}"
        )

    def _normalize_optimized_subtitle_text(self, text: str, seg: dict, *, draft_text: str = '', single_line: bool = False) -> str:
        cleaned = str(text or '').replace('<br/>', '\n').replace('<br />', '\n').replace('<br>', '\n')
        cleaned = '\n'.join(' '.join(part.split()) for part in cleaned.splitlines() if part.strip())
        draft = str(draft_text or '').replace('<br/>', '\n').replace('<br />', '\n').replace('<br>', '\n')
        draft = '\n'.join(' '.join(part.split()) for part in draft.splitlines() if part.strip())
        if not cleaned:
            cleaned = draft or str(seg.get('text') or '').strip()
        duration = max(0.6, float(seg.get('end', 0.0) or 0.0) - float(seg.get('start', 0.0) or 0.0))
        wrapped_cleaned = self._wrap_subtitle_text(cleaned, duration, single_line=single_line)
        wrapped_draft = self._wrap_subtitle_text(draft, duration, single_line=single_line) if draft else ''
        if wrapped_draft and self._should_keep_original_translation(wrapped_draft, wrapped_cleaned, duration, single_line=single_line):
            return wrapped_draft
        return wrapped_cleaned

    def _should_keep_original_translation(self, original_text: str, optimized_text: str, duration: float, *, single_line: bool = False) -> bool:
        original = str(original_text or '').strip()
        optimized = str(optimized_text or '').strip()
        if not original or not optimized or original == optimized:
            return False
        if not self._is_subtitle_readable(original, duration, single_line=single_line):
            return False
        overlap = self._token_overlap_ratio(original, optimized)
        length_delta = abs(len(original.replace('\n', ' ')) - len(optimized.replace('\n', ' ')))
        return overlap < 0.58 and length_delta >= 8

    def _is_subtitle_readable(self, text: str, duration: float, *, single_line: bool = False) -> bool:
        normalized = str(text or '').strip()
        if not normalized:
            return False
        lines = [line.strip() for line in normalized.splitlines() if line.strip()]
        if not lines:
            return False
        max_lines = 1 if single_line else 2
        if len(lines) > max_lines:
            return False
        max_chars = self._target_max_chars(duration, single_line=single_line)
        if any(len(line) > max_chars + 6 for line in lines):
            return False
        cps = len(' '.join(lines).replace(' ', '')) / max(duration, 0.6)
        return cps <= (self._target_max_cps(duration, single_line=single_line) + 1.5)

    def _token_overlap_ratio(self, left_text: str, right_text: str) -> float:
        left_tokens = re.findall(r'\w+', str(left_text or '').lower())
        right_tokens = re.findall(r'\w+', str(right_text or '').lower())
        if not left_tokens or not right_tokens:
            return 1.0
        left_set = set(left_tokens)
        right_set = set(right_tokens)
        common = len(left_set & right_set)
        return common / max(1, len(left_set | right_set))

    def _wrap_subtitle_text(self, text: str, duration: float, *, single_line: bool = False) -> str:
        normalized = ' '.join(str(text or '').replace('\n', ' \n ').split())
        normalized = normalized.replace(' \n ', '\n').strip()
        if not normalized:
            return ''
        existing_lines = [line.strip() for line in normalized.splitlines() if line.strip()]
        if single_line:
            compact = ' '.join(existing_lines).strip()
            return self._shorten_single_line_text(compact, duration)
        single = ' '.join(existing_lines).strip() if len(existing_lines) > 1 else existing_lines[0]
        max_line_chars = self._target_max_chars(duration, single_line=False)
        cps_limit = self._target_max_cps(duration, single_line=False)
        compact_single = ' '.join(single.split()).strip()
        if compact_single:
            compact_cps = len(compact_single.replace(' ', '')) / max(duration, 0.6)
            if len(compact_single) <= max_line_chars + 6 and compact_cps <= cps_limit + 0.8:
                return compact_single
        if len(existing_lines) > 1:
            if len(existing_lines) <= 2 and all(len(line) <= max_line_chars + 6 for line in existing_lines):
                return '\n'.join(existing_lines[:2])
        if len(single) <= max_line_chars or len(single.split()) < 3:
            return single
        words = single.split()
        target = len(single) / 2
        best_index = 1
        best_score = float('inf')
        for idx in range(1, len(words)):
            left = ' '.join(words[:idx]).strip()
            right = ' '.join(words[idx:]).strip()
            if not left or not right:
                continue
            score = abs(len(left) - target) + abs(len(right) - target)
            if len(left) > max_line_chars + 4 or len(right) > max_line_chars + 4:
                score += 12
            if score < best_score:
                best_score = score
                best_index = idx
        left = ' '.join(words[:best_index]).strip()
        right = ' '.join(words[best_index:]).strip()
        if not left or not right:
            return single
        return f'{left}\n{right}'

    def _shorten_single_line_text(self, text: str, duration: float) -> str:
        compact = ' '.join(str(text or '').split()).strip()
        if not compact:
            return ''
        max_chars = self._target_max_chars(duration, single_line=True)
        if len(compact) <= max_chars:
            return compact

        filler_words = {
            'thì', 'là', 'mà', 'đó', 'này', 'ấy', 'vậy', 'nha', 'nhé', 'đi', 'liền', 'ngay', 'rồi', 'đang', 'cũng'
        }
        filler_phrases = [
            'một cách', 'kiểu như', 'có thể nói là', 'thật sự là', 'về cơ bản', 'nói chung là'
        ]

        candidate = compact
        lowered = candidate.lower()
        for phrase in filler_phrases:
            if phrase in lowered:
                candidate = self._remove_phrase_case_insensitive(candidate, phrase)
                lowered = candidate.lower()
        filtered_words = [word for word in candidate.split() if word.lower() not in filler_words]
        candidate = ' '.join(filtered_words).strip() or candidate
        candidate = re.sub(r'\s+([,.;:!?])', r'\1', candidate)
        candidate = re.sub(r'([,.;:!?]){2,}', r'\1', candidate).strip(' ,;:')

        # Keep the full subtitle meaning in single-line mode.
        # We prefer a slightly longer one-line subtitle over trimming away content.
        return candidate or compact

    def _target_max_chars(self, duration: float, *, single_line: bool) -> int:
        if single_line:
            if duration <= 1.2:
                return 12
            if duration <= 1.8:
                return 16
            if duration <= 2.6:
                return 20
            if duration <= 3.4:
                return 24
            return 28
        if duration <= 1.4:
            return 18
        if duration <= 2.6:
            return 22
        if duration <= 4.0:
            return 26
        return 30

    def _target_max_cps(self, duration: float, *, single_line: bool) -> int:
        if single_line:
            if duration <= 1.2:
                return 10
            if duration <= 2.0:
                return 11
            if duration <= 3.2:
                return 12
            return 13
        return max(10, min(16, int(round(13 + min(duration, 4.0) * 0.75))))

    def _strip_layout_markers(self, style_instruction: str) -> str:
        text = str(style_instruction or '')
        text = text.replace('[subtitle_layout=single_line]', ' ')
        text = text.replace('|  |', '|')
        text = text.replace('||', '|')
        parts = [part.strip() for part in text.split('|') if part.strip()]
        return ' | '.join(parts)

    def _style_prefers_single_line(self, style_instruction: str) -> bool:
        normalized = str(style_instruction or '').strip().lower()
        return (
            '[subtitle_layout=single_line]' in normalized
            or 'single-line' in normalized
            or 'one line only' in normalized
            or 'netflix-style' in normalized
        )

    def _remove_phrase_case_insensitive(self, text: str, phrase: str) -> str:
        return re.sub(re.escape(phrase), '', text, flags=re.IGNORECASE).replace('  ', ' ').strip()

    def _split_segments_for_single_line(
        self,
        segments: list[dict],
        *,
        polisher=None,
        provider_type: str = "",
        target_lang: str = "vi",
        words_per_segment: int | None = None,
    ) -> list[dict]:
        split_segments: list[dict] = []
        for seg in segments or []:
            text = ' '.join(str(seg.get('text') or '').replace('\n', ' ').split()).strip()
            if not text:
                split_segments.append(dict(seg))
                continue
            start = float(seg.get('start', 0.0) or 0.0)
            end = float(seg.get('end', 0.0) or 0.0)
            duration = max(0.6, end - start)
            group_id = f"tts-{seg.get('id', len(split_segments) + 1)}-{int(round(start * 1000))}"
            chunks = self._split_text_into_single_line_chunks(
                text,
                duration,
                polisher=polisher,
                provider_type=provider_type,
                target_lang=target_lang,
                words_per_segment=words_per_segment,
            )
            if len(chunks) <= 1:
                updated = dict(seg)
                updated['text'] = chunks[0] if chunks else text
                updated['tts_group_id'] = group_id
                updated['tts_group_start'] = round(start, 3)
                updated['tts_group_end'] = round(end, 3)
                updated.pop('_audio_end', None)
                split_segments.append(updated)
                continue

            total_weight = sum(max(1, len(chunk.replace(' ', ''))) for chunk in chunks)
            cursor = start
            for idx, chunk in enumerate(chunks):
                updated = dict(seg)
                updated.pop('_audio_end', None)
                updated['text'] = chunk
                updated['tts_group_id'] = group_id
                updated['tts_group_start'] = round(start, 3)
                updated['tts_group_end'] = round(end, 3)
                if idx == len(chunks) - 1:
                    chunk_end = end
                else:
                    weight = max(1, len(chunk.replace(' ', '')))
                    share = duration * (weight / total_weight)
                    min_slice = 0.45
                    remaining_needed = min_slice * (len(chunks) - idx - 1)
                    max_end = end - remaining_needed
                    chunk_end = min(max_end, cursor + max(min_slice, share))
                updated['start'] = round(cursor, 3)
                updated['end'] = round(max(cursor + 0.2, chunk_end), 3)
                cursor = updated['end']
                split_segments.append(updated)
        return split_segments

    def _try_ai_split_single_line_chunks(
        self,
        text: str,
        duration: float,
        *,
        polisher=None,
        provider_type: str = "",
        target_lang: str = "vi",
        max_chars: int = 24,
    ) -> list[str] | None:
        if polisher is None or not hasattr(polisher, 'split_single_line_text'):
            return None
        if len(text.split()) <= 5:
            return None
        max_chunks = 2 if duration <= 1.6 else 3 if duration <= 3.4 else 4
        try:
            chunks = polisher.split_single_line_text(
                text=text,
                target_lang=target_lang,
                max_chars=max_chars,
                max_chunks=max_chunks,
            )
        except Exception:
            return None
        normalized = [self._normalize_ai_split_chunk(part) for part in chunks if self._normalize_ai_split_chunk(part)]
        if len(normalized) <= 1:
            return None
        original_key = self._normalized_chunk_key(text)
        candidate_key = self._normalized_chunk_key(' '.join(normalized))
        if original_key != candidate_key:
            return None
        if any(len(chunk.split()) <= 1 for chunk in normalized):
            return None
        return normalized

    def _normalize_ai_split_chunk(self, text: str) -> str:
        return ' '.join(str(text or '').replace('\n', ' ').split()).strip(' |,;')

    def _normalized_chunk_key(self, text: str) -> str:
        return re.sub(r'\W+', '', str(text or '').lower(), flags=re.UNICODE)

    def _split_text_into_single_line_chunks(
        self,
        text: str,
        duration: float,
        *,
        polisher=None,
        provider_type: str = "",
        target_lang: str = "vi",
        words_per_segment: int | None = None,
    ) -> list[str]:
        compact = ' '.join(str(text or '').replace('\n', ' ').split()).strip()
        if not compact:
            return []

        if words_per_segment is not None:
            limit = max(1, int(words_per_segment))
            words = compact.split()
            return [" ".join(words[index:index + limit]) for index in range(0, len(words), limit)]

        max_chars = max(18, self._target_max_chars(duration, single_line=True))
        if len(compact) <= max_chars or len(compact.split()) <= 4:
            return [compact]

        sentence_parts = [part.strip(' ,') for part in re.split(r'(?<=[,.;:!?])\s+', compact) if part.strip(' ,')]
        if len(sentence_parts) > 1:
            chunks: list[str] = []
            per_part_duration = max(0.6, duration / max(1, len(sentence_parts)))
            for part in sentence_parts:
                chunks.extend(self._split_text_into_single_line_chunks(part, per_part_duration))
            return chunks

        words = compact.split()
        if len(words) <= 5:
            return [compact]

        chunks: list[str] = []
        current: list[str] = []
        current_len = 0
        soft_limit = max(18, max_chars)
        for word in words:
            addition = len(word) if not current else len(word) + 1
            if current and current_len + addition > soft_limit and len(current) >= 3:
                chunks.append(' '.join(current).strip())
                current = [word]
                current_len = len(word)
            else:
                current.append(word)
                current_len += addition
        if current:
            chunks.append(' '.join(current).strip())

        return [chunk for chunk in chunks if chunk] or [compact]
