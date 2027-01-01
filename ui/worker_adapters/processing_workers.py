import hashlib
import math
import os
import shutil
import subprocess
import sys
import traceback
from contextlib import nullcontext
from pathlib import Path

from PySide6.QtCore import QThread, Signal

try:
    from dotenv import load_dotenv
    load_dotenv()
except Exception:
    pass

APP_PATH = os.path.join(os.path.dirname(__file__), "..", "..", "app")
if APP_PATH not in sys.path:
    sys.path.insert(0, APP_PATH)

from runtime_paths import bin_path, subprocess_hidden_kwargs
from services import EngineRuntime, ResourceDownloadService


def _normalizer_signature(dictionary) -> str:
    """Return the project pronunciation dictionary cache fingerprint."""
    try:
        from tts_processor import normalizer_dictionary_fingerprint
        return normalizer_dictionary_fingerprint(dictionary)
    except Exception:
        return ""


def _get_voice_preview_utils():
    """Robustly resolve voice_preview_utils across source and frozen environments."""
    try:
        from app.utils import voice_preview_utils as _vpu
        return _vpu
    except (ImportError, ModuleNotFoundError):
        pass

    try:
        from utils import voice_preview_utils as _vpu
        return _vpu
    except (ImportError, ModuleNotFoundError):
        pass

    import importlib.util
    from runtime_paths import bundle_root, join_root
    candidates = [
        os.path.join(bundle_root(), "app", "utils", "voice_preview_utils.py"),
        os.path.join(bundle_root(), "utils", "voice_preview_utils.py"),
        os.path.join(join_root("app", "utils", "voice_preview_utils.py")),
        os.path.join(os.path.dirname(__file__), "..", "..", "app", "utils", "voice_preview_utils.py"),
    ]
    for cand in candidates:
        if os.path.isfile(cand):
            try:
                spec = importlib.util.spec_from_file_location("capcap_voice_preview_utils", cand)
                mod = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(mod)
                return mod
            except Exception:
                continue

    raise ImportError("Cannot resolve voice_preview_utils module in source or frozen bundle")


class VocalSeparationWorker(QThread):
    finished = Signal(str, str, str)
    progress = Signal(int, str)

    def __init__(self, audio_path, output_dir):
        super().__init__()
        self.audio_path = audio_path
        self.output_dir = output_dir

    def run(self):
        try:
            def _on_progress(pct: int, msg: str):
                self.progress.emit(pct, msg)

            engine = EngineRuntime()
            vocal_path, music_path = engine.separate_vocals(
                self.audio_path, self.output_dir, on_progress=_on_progress
            )
            if vocal_path and music_path:
                self.finished.emit(vocal_path, music_path, "")
            else:
                self.finished.emit("", "", "Failed to separate audio stems.")
        except ImportError as exc:
            self.finished.emit("", "", str(exc))
        except Exception as exc:
            self.finished.emit("", "", f"Unexpected error: {str(exc)}")


class ExtractionWorker(QThread):
    finished = Signal(bool, str)

    def __init__(self, video_path, audio_output_path):
        super().__init__()
        self.video_path = video_path
        self.audio_output_path = audio_output_path

    def run(self):
        try:
            engine = EngineRuntime()
            success = engine.extract_audio(self.video_path, self.audio_output_path)
            self.finished.emit(success, self.audio_output_path)
        except Exception as exc:
            self.finished.emit(False, str(exc))


class TranscriptionWorker(QThread):
    finished = Signal(list, str)
    progress = Signal(int, str)

    def __init__(self, audio_path, model_path, language, engine_name: str = "whisper", *, asr_options=None):
        super().__init__()
        self.audio_path = audio_path
        self.model_path = model_path
        self.language = language
        self.engine_name = str(engine_name or "whisper").strip().lower()
        self.asr_options = dict(asr_options) if isinstance(asr_options, dict) else asr_options

    def run(self):
        try:
            def _on_progress(percent: int, message: str):
                self.progress.emit(int(percent), str(message))

            engine = EngineRuntime()
            if self.engine_name == "capcut":
                segments = engine.transcribe_audio_capcut(self.audio_path, language=self.language, on_progress=_on_progress)
            elif self.engine_name == "sensevoice":
                from runtime_paths import models_path
                sensevoice_model_dir = models_path("sensevoice")
                segments = engine.transcribe_audio_sensevoice(self.audio_path, sensevoice_model_dir, language=self.language)
            else:
                try:
                    from asr_options import normalize_asr_options
                except ImportError:
                    from app.asr_options import normalize_asr_options
                asr_options = normalize_asr_options(self.asr_options)
                segments = engine.transcribe_audio(
                    self.audio_path,
                    self.model_path,
                    language=self.language,
                    on_progress=_on_progress,
                    asr_options=asr_options,
                )
            from services.speech_timing import SpeechTiming

            self.finished.emit(SpeechTiming(self.audio_path).align(segments), "")
        except Exception as exc:
            details = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__)).strip()
            print(f"Transcription Thread Error:\n{details}")
            self.finished.emit([], details or str(exc))


class AlternateRangeTranscriptionWorker(QThread):
    """One-shot alternate-engine transcription for a timeline selection."""
    # Do not shadow QThread.finished.  The native signal is needed to retain
    # and safely dispose of the worker only after run() has actually exited.
    completed = Signal(list, str)
    progress = Signal(int, str)

    def __init__(
        self,
        video_path,
        start,
        end,
        engine_name,
        model_path="",
        language="auto",
        *,
        ocr_region="bottom",
        ocr_fps=None,
        ocr_backend="rapidocr",
        asr_options=None,
        existing_audio_path="",
        ocr_quality=None,
        full_video=False,
    ):
        super().__init__()
        self.video_path, self.start_time, self.end_time = video_path, float(start), float(end)
        self.engine_name = str(engine_name or "whisper").strip().lower()
        self.model_path, self.language = model_path, language
        self.ocr_region = str(ocr_region or "bottom")
        self.ocr_fps = float(ocr_fps) if ocr_fps is not None else None
        self.ocr_backend = str(ocr_backend or "rapidocr").strip().lower()
        self.asr_options = dict(asr_options) if isinstance(asr_options, dict) else asr_options
        self.existing_audio_path = str(existing_audio_path or "")
        self.ocr_quality = str(ocr_quality).strip().lower() if ocr_quality else None
        self.full_video = bool(full_video)

    def _prepare_audio_slice(self) -> tuple[str, bool]:
        import tempfile
        from uuid import uuid4

        has_existing = (
            bool(self.existing_audio_path)
            and os.path.isfile(self.existing_audio_path)
            and os.path.getsize(self.existing_audio_path) > 0
        )
        if self.full_video and has_existing:
            return self.existing_audio_path, False

        if not self.full_video and has_existing:
            tmp_wav = ""
            try:
                import soundfile as sf

                info = sf.info(self.existing_audio_path)
                if info.samplerate > 0 and info.frames > 0:
                    start_frame = max(0, int(self.start_time * info.samplerate))
                    stop_frame = min(info.frames, int(self.end_time * info.samplerate))
                    if stop_frame > start_frame:
                        data, sr = sf.read(
                            self.existing_audio_path,
                            start=start_frame,
                            stop=stop_frame,
                            dtype="float32",
                        )
                        if getattr(data, "ndim", 1) > 1:
                            data = data.mean(axis=1)
                        fd, tmp_wav = tempfile.mkstemp(prefix="capcap_range_", suffix=".wav")
                        os.close(fd)
                        sf.write(tmp_wav, data, sr)
                        return tmp_wav, True
            except Exception:
                if tmp_wav:
                    try:
                        os.remove(tmp_wav)
                    except OSError:
                        pass

        temp_audio = os.path.join(tempfile.gettempdir(), f"capcap_range_{uuid4().hex[:8]}.wav")
        ffmpeg = bin_path("ffmpeg", "ffmpeg.exe")
        if self.full_video:
            cmd = [
                ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
                "-i", self.video_path,
                "-vn", "-ac", "1", "-ar", "16000", temp_audio,
            ]
        else:
            cmd = [
                ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-ss", str(self.start_time),
                "-t", str(max(0.1, self.end_time - self.start_time)), "-i", self.video_path,
                "-vn", "-ac", "1", "-ar", "16000", temp_audio,
            ]
        try:
            subprocess.run(cmd, check=True, **subprocess_hidden_kwargs())
        except Exception:
            try:
                os.remove(temp_audio)
            except OSError:
                pass
            raise
        return temp_audio, True

    def run(self):
        temp_audio = ""
        delete_temp_audio = False
        segments = []
        try:
            if self.isInterruptionRequested():
                self.completed.emit([], "canceled")
                return

            engine = EngineRuntime()
            if self.engine_name == "ocr":
                prev_ocr_quality = os.environ.get("OCR_QUALITY")
                if self.ocr_quality:
                    os.environ["OCR_QUALITY"] = self.ocr_quality
                try:
                    def _on_ocr_prog(pct: int, msg: str = "", detail: str = ""):
                        self.progress.emit(int(pct), str(detail or msg or "Running OCR..."))

                    segments = engine.transcribe_video_ocr(
                        self.video_path,
                        region=self.ocr_region,
                        fps=self.ocr_fps,
                        start_seconds=None if self.full_video else self.start_time,
                        end_seconds=None if self.full_video else self.end_time,
                        language=self.language,
                        ocr_backend=self.ocr_backend,
                        on_progress=_on_ocr_prog,
                    )
                finally:
                    if self.ocr_quality:
                        if prev_ocr_quality is None:
                            os.environ.pop("OCR_QUALITY", None)
                        else:
                            os.environ["OCR_QUALITY"] = prev_ocr_quality

                if self.isInterruptionRequested():
                    self.completed.emit([], "canceled")
                    return
            else:
                self.progress.emit(10, "Preparing audio...")
                work_audio, delete_temp_audio = self._prepare_audio_slice()
                if delete_temp_audio:
                    temp_audio = work_audio

                if self.isInterruptionRequested():
                    self.completed.emit([], "canceled")
                    return

                self.progress.emit(30, f"Transcribing with {self.engine_name}...")

                def _on_audio_prog(pct: int, msg: str = ""):
                    self.progress.emit(
                        int(30 + (pct / 100.0) * 55),
                        str(msg or f"{self.engine_name}..."),
                    )

                if self.engine_name == "sensevoice":
                    from runtime_paths import models_path
                    sensevoice_model_dir = models_path("sensevoice")
                    segments = engine.transcribe_audio_sensevoice(
                        work_audio,
                        sensevoice_model_dir,
                        language=self.language,
                        on_progress=_on_audio_prog,
                    )
                elif self.engine_name == "capcut":
                    segments = engine.transcribe_audio_capcut(
                        work_audio,
                        language=self.language,
                        on_progress=_on_audio_prog,
                    )
                else:
                    try:
                        from asr_options import normalize_asr_options
                    except ImportError:
                        from app.asr_options import normalize_asr_options
                    asr_options = normalize_asr_options(self.asr_options)
                    segments = engine.transcribe_audio(
                        work_audio,
                        self.model_path,
                        language=self.language,
                        asr_options=asr_options,
                        on_progress=_on_audio_prog,
                    )

                if self.isInterruptionRequested():
                    self.completed.emit([], "canceled")
                    return

                self.progress.emit(85, "Aligning subtitle timing...")
                from services.speech_timing import SpeechTiming

                segments = SpeechTiming(work_audio).align(segments)
                if not self.full_video:
                    for segment in segments:
                        for item in (segment, *(segment.get("words") or [])):
                            item["start"] = float(item.get("start", 0.0)) + self.start_time
                            item["end"] = float(item.get("end", 0.0)) + self.start_time

            source_tag = "ocr" if self.engine_name == "ocr" else "stt"
            segments = list(segments or [])
            for seg in segments:
                if isinstance(seg, dict):
                    seg.setdefault("source", source_tag)

            self.progress.emit(100, "Complete.")
            self.completed.emit(segments, "")
        except Exception as exc:
            self.completed.emit([], str(exc))
        finally:
            if delete_temp_audio and temp_audio:
                try:
                    os.remove(temp_audio)
                except OSError:
                    pass


class TranslationWorker(QThread):
    finished = Signal(str, str, str)
    batch_ready = Signal(int, list)
    progress = Signal(int, int)
    status_changed = Signal(str, str)
    dialogue_context_saved = Signal()

    def __init__(
        self,
        srt_text,
        model_path,
        src_lang,
        target_lang,
        enable_polish,
        provider: str = "",
        batch_size: int = None,
        custom_prompt: str = "",
        segments=None,
        context_guidance: str = "",
        parent=None,
        *,
        project_root: str = "",
    ):
        super().__init__(parent)
        self.srt_text = srt_text
        self.model_path = model_path
        self.src_lang = src_lang
        self.target_lang = target_lang
        self.enable_polish = enable_polish
        self.provider = str(provider or "").strip()
        self.batch_size = int(batch_size) if batch_size and int(batch_size) > 0 else None
        self.custom_prompt = str(custom_prompt or "").strip()
        self.segments = segments
        self.context_guidance = str(context_guidance or "").strip()
        self.project_root = project_root
        self._is_canceled = False

    def cancel(self):
        self._is_canceled = True

    def run(self):
        try:
            try:
                from translation import TranslationOrchestrator
                orch = TranslationOrchestrator()
                effective_provider = self.provider or orch._resolve_ai_provider()[0]
                print(f"[Translate] Using AI: {orch._describe_ai_provider(effective_provider)}")
                translate_kwargs = {
                    "src_lang": self.src_lang,
                    "target_lang": self.target_lang,
                    "enable_polish": self.enable_polish,
                    "is_canceled": lambda: self._is_canceled,
                }
                if self.provider:
                    translate_kwargs["override_provider"] = self.provider
                if self.batch_size:
                    translate_kwargs["polish_batch_size"] = self.batch_size
                if self.custom_prompt:
                    translate_kwargs["custom_system_prompt"] = self.custom_prompt
                if self.context_guidance:
                    translate_kwargs["context_guidance"] = self.context_guidance
                if self.project_root:
                    from services.project_service import ProjectService

                    def save_context(context):
                        if ProjectService.save_dialogue_context(self.project_root, context):
                            self.dialogue_context_saved.emit()

                    translate_kwargs["dialogue_context_callback"] = save_context
                    translate_kwargs["project_root"] = self.project_root

                total_cues = len(self.segments) if self.segments else 0
                if not total_cues and self.srt_text:
                    from translation.srt_utils import parse_srt
                    total_cues = len(parse_srt(self.srt_text))
                completed_cues = set()

                def on_batch(start_idx, batch_segments):
                    if self._is_canceled:
                        return
                    self.batch_ready.emit(int(start_idx), list(batch_segments or []))
                    if total_cues > 0:
                        completed_cues.update(range(max(0, int(start_idx)),
                            min(total_cues, int(start_idx) + len(batch_segments or []))))
                        self.progress.emit(len(completed_cues), total_cues)

                translate_kwargs["batch_callback"] = on_batch
                translate_kwargs["status_callback"] = lambda prov, msg: self.status_changed.emit(str(prov or ""), str(msg or ""))

                if self.segments:
                    result = orch.translate_segments(
                        segments=self.segments,
                        **translate_kwargs,
                    )
                else:
                    result = orch.translate_srt(
                        self.srt_text,
                        **translate_kwargs,
                    )
                if self._is_canceled or (not result.success and result.errors == ["canceled"]):
                    self.finished.emit("", "canceled", "")
                    return
                if not result.success:
                    raise RuntimeError("; ".join(result.errors) or "Translation failed.")
                translated_srt = orch.result_to_srt(result)
                prov_str = str(result.primary_provider or "").lower()
                if result.used_fallback:
                    if "original" in prov_str:
                        fallback_notice = "KEEP_ORIGINAL_FALLBACK\n" + "\n".join(result.warnings or [])
                    elif "bing-web" in prov_str or ("bing" in prov_str and "google" not in prov_str):
                        fallback_notice = "BING_FALLBACK\n" + "\n".join(result.warnings or [])
                    elif "google-web" in prov_str:
                        fallback_notice = "\n".join(result.warnings or [])
                    else:
                        fallback_notice = ""
                else:
                    fallback_notice = ""
            except Exception:
                raise
            self.finished.emit(translated_srt, "", fallback_notice)
        except Exception as exc:
            if self._is_canceled or isinstance(exc, InterruptedError):
                self.finished.emit("", "canceled", "")
                return
            print(f"Translation Thread Error: {exc}")
            self.finished.emit("", str(exc), "")


class ContextExtractionWorker(QThread):
    """Analyze dialogue context and character address rules in a non-blocking background thread."""
    context_ready = Signal(str)
    failed = Signal(str)

    def __init__(
        self,
        segments,
        src_lang: str,
        target_lang: str,
        provider: str = "",
        parent=None,
        user_guidance: str = "",
        existing_context: str = "",
    ):
        super().__init__(parent)
        self.segments = segments
        self.src_lang = str(src_lang or "zh-Hans")
        self.target_lang = str(target_lang or "vi")
        self.provider = str(provider or "")
        self.user_guidance = str(user_guidance or "").strip()
        self.existing_context = str(existing_context or "").strip()

    def run(self):
        try:
            from translation import TranslationOrchestrator
            orch = TranslationOrchestrator()
            segments_to_analyze = self.segments
            if isinstance(segments_to_analyze, str) and segments_to_analyze.strip():
                from translation.srt_utils import parse_srt
                segments_to_analyze = parse_srt(segments_to_analyze)
            elif isinstance(segments_to_analyze, list):
                segments_to_analyze = [
                    seg.to_original_subtitle_dict() if hasattr(seg, "to_original_subtitle_dict")
                    else (seg if isinstance(seg, dict) else getattr(seg, "__dict__", {}))
                    for seg in segments_to_analyze
                ]
            context = orch.extract_dialogue_context(
                segments=segments_to_analyze,
                src_lang=self.src_lang,
                target_lang=self.target_lang,
                override_provider=self.provider,
                user_guidance=self.user_guidance,
                existing_context=self.existing_context,
            )
            self.context_ready.emit(context or "")
        except Exception as exc:
            self.failed.emit(str(exc))


class OllamaStatusWorker(QThread):
    """Probe the local Ollama server without blocking the Settings dialog."""
    finished = Signal(bool, str)

    def __init__(self, base_url: str):
        super().__init__()
        self.base_url = str(base_url or "http://localhost:11434/v1")

    def run(self):
        try:
            import requests

            endpoint = self.base_url.rstrip("/")
            if endpoint.endswith("/v1"):
                endpoint = endpoint[:-3]
            response = requests.get(f"{endpoint}/api/tags", timeout=2.5)
            response.raise_for_status()
            self.finished.emit(True, "Connected")
        except Exception as exc:
            self.finished.emit(False, f"Not connected: {exc}")


class OcrTranslatorCaptureWorker(QThread):
    """One-shot OCR capture used by the editor utility, never by ASR."""
    finished = Signal(str, str)

    def __init__(self, video_path, position_seconds, normalized_rect):
        super().__init__()
        self.video_path = video_path
        self.position_seconds = float(position_seconds or 0.0)
        self.normalized_rect = tuple(normalized_rect or ())

    def run(self):
        try:
            from ocr_processor import extract_ocr_text_from_video_region
            text = extract_ocr_text_from_video_region(
                self.video_path, self.position_seconds, self.normalized_rect
            )
            self.finished.emit(text, "")
        except Exception as exc:
            self.finished.emit("", str(exc))


class OcrTranslatorTranslationWorker(QThread):
    """Translate a captured OCR value with the configured app provider."""
    finished = Signal(str, str)

    def __init__(self, text, source_lang, target_lang):
        super().__init__()
        self.text = str(text or "")
        self.source_lang = str(source_lang or "auto")
        self.target_lang = str(target_lang or "vi")

    def run(self):
        try:
            engine = EngineRuntime()
            selected_provider = str(os.getenv("OPENAI_PROVIDER") or "google").strip().lower()
            print(f"[OCR Translator] Translating with selected provider: {selected_provider}")
            result = engine.translate_segments(
                [{"start": 0.0, "end": 1.0, "text": self.text}],
                src_lang=self.source_lang,
                target_lang=self.target_lang,
                # This utility must follow the same selected cloud/API
                # provider as the main translation pipeline.  Passing False
                # bypasses it and always takes the Google fallback path.
                enable_polish=True,
                optimize_subtitles=False,
                style_instruction="[mode=ocr_capture]",
            )
            first = (result or [None])[0]
            if isinstance(first, dict):
                translated = first.get("text", "")
                actual_provider = first.get("provider", "")
            else:
                translated = getattr(first, "text", "")
                actual_provider = getattr(first, "provider", "")
            translated = str(translated or "").strip()
            if not translated:
                raise RuntimeError("The translator returned no text.")
            actual_provider = str(actual_provider or selected_provider).strip()
            print(f"[OCR Translator] Translation completed using: {actual_provider}")
            self.finished.emit(translated, "")
        except Exception as exc:
            self.finished.emit("", str(exc))


class RewriteTranslationWorker(QThread):
    finished = Signal(str, str)
    batch_ready = Signal(int, list)
    progress = Signal(int, int)

    def __init__(self, source_segments, translated_segments, src_lang, style_instruction="", parent=None):
        super().__init__(parent)
        self.source_segments = source_segments
        self.translated_segments = translated_segments
        self.src_lang = src_lang
        self.style_instruction = style_instruction

    def run(self):
        try:
            engine = EngineRuntime()
            try:
                from translation import TranslationOrchestrator
                orch = TranslationOrchestrator()
                provider_type, polisher = orch._resolve_ai_provider()
                print(f"[Rewrite] Using AI: {orch._describe_ai_provider(provider_type)}")
            except Exception:
                pass

            total_cues = len(self.source_segments) if self.source_segments else 0

            def on_batch(start_idx, batch_segments):
                self.batch_ready.emit(int(start_idx), list(batch_segments or []))
                if total_cues > 0:
                    completed = min(total_cues, int(start_idx) + len(batch_segments or []))
                    self.progress.emit(completed, total_cues)

            rewritten_segments = engine.rewrite_translation_segments(
                self.source_segments,
                self.translated_segments,
                src_lang=self.src_lang,
                style_instruction=self.style_instruction,
                batch_callback=on_batch,
            )
            from translation.srt_utils import to_srt

            self.finished.emit(to_srt(rewritten_segments), "")
        except Exception as exc:
            print(f"Rewrite Thread Error: {exc}")
            self.finished.emit("", str(exc))


class RuntimeAssetsWorker(QThread):
    finished = Signal(str, str)
    progress = Signal(int, str)  # percent (0-100) or -1 for indeterminate, message

    def __init__(self, workspace_root, whisper_model_name="medium", demucs_model_name="htdemucs"):
        super().__init__()
        self.workspace_root = workspace_root
        self.whisper_model_name = whisper_model_name
        self.demucs_model_name = demucs_model_name

    def run(self):
        try:
            details = []

            self.progress.emit(5, "Checking bundled runtime assets...")
            ffmpeg_path = Path(bin_path("ffmpeg", "ffmpeg.exe"))
            if not ffmpeg_path.exists():
                raise FileNotFoundError(f"Bundled FFmpeg is missing: {ffmpeg_path}")
            details.append(f"FFmpeg ready: {ffmpeg_path}")
            self.progress.emit(12, "FFmpeg is ready.")

            mpv_path = Path(bin_path("mpv", "libmpv-2.dll"))
            if not mpv_path.exists():
                alt_mpv_path = Path(bin_path("mpv", "mpv-2.dll"))
                if not alt_mpv_path.exists():
                    raise FileNotFoundError(f"Bundled libmpv is missing: {mpv_path}")
                mpv_path = alt_mpv_path
            details.append(f"libmpv ready: {mpv_path}")
            self.progress.emit(20, "Preview runtime is ready.")

            from whisper_processor import load_whisper_model

            whisper_cache_dir = Path(self.workspace_root) / "models" / "faster_whisper"
            whisper_cache_dir.mkdir(parents=True, exist_ok=True)
            cached = any(
                p.is_dir() and self.whisper_model_name in p.name.lower()
                for p in whisper_cache_dir.glob("models--*")
            )
            if cached:
                self.progress.emit(35, f"Loading Whisper model: {self.whisper_model_name} ...")
            else:
                self.progress.emit(-1, f"Downloading Whisper model: {self.whisper_model_name} ...")
            load_whisper_model(self.whisper_model_name)
            details.append(f"Whisper model ready: {self.whisper_model_name}")

            self.progress.emit(80, f"Whisper model ready: {self.whisper_model_name}")
            from demucs.pretrained import get_model

            try:
                self.progress.emit(-1, f"Downloading Demucs model: {self.demucs_model_name} ...")
                get_model(self.demucs_model_name)
                details.append(f"Demucs model ready: {self.demucs_model_name}")
            except Exception as demucs_exc:
                warning = f"Demucs preload skipped: {demucs_exc}"
                print(f"RuntimeAssetsWorker Warning: {warning}")
                details.append(warning)

            self.progress.emit(100, "All models ready.")
            self.finished.emit("\n".join(details), "")
        except Exception as exc:
            details = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__)).strip()
            print(f"RuntimeAssetsWorker Error:\n{details}")
            self.finished.emit("", details or str(exc))


class ResourceDownloadWorker(QThread):
    finished = Signal(str, str)
    progress = Signal(int, str)

    def __init__(self, workspace_root, resource_id):
        super().__init__()
        self.workspace_root = workspace_root
        self.resource_id = resource_id

    def run(self):
        try:
            service = ResourceDownloadService(self.workspace_root)
            service.download_resource(self.resource_id, progress_cb=self.progress.emit)
            self.finished.emit(self.resource_id, "")
        except Exception as exc:
            details = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__)).strip()
            print(f"ResourceDownloadWorker Error:\n{details}")
            self.finished.emit(self.resource_id, details or str(exc))


class TimelineWaveformWorker(QThread):
    # Do not shadow QThread.finished. The native signal is needed to retain
    # and safely dispose of the worker only after run() has actually exited.
    completed = Signal(object, object, float, str)

    def __init__(self, request_signature, video_path, audio_path, temp_audio_path, duration_s: float = 0.0):
        super().__init__()
        self._cancelled = False
        self.request_signature = request_signature
        self.video_path = str(video_path or "").strip()
        self.audio_path = str(audio_path or "").strip()
        self.temp_audio_path = str(temp_audio_path or "").strip()
        self.duration_s = max(0.0, float(duration_s or 0.0))

    def requestInterruption(self):
        self._cancelled = True
        try:
            super().requestInterruption()
        except Exception:
            pass

    def isInterruptionRequested(self) -> bool:
        if getattr(self, "_cancelled", False):
            return True
        try:
            return super().isInterruptionRequested()
        except Exception:
            return False

    def run(self):
        try:
            if self.isInterruptionRequested():
                return
            max_visual_dur = float(os.environ.get(
                "CAPCAP_MAX_VISUAL_DURATION",
                os.environ.get("CAPCAP_TIMELINE_VISUALS_MAX_DURATION", 28800.0),
            ))
            if self.duration_s > max_visual_dur:
                self.completed.emit(self.request_signature, [], self.duration_s, "")
                return

            source_media = (self.audio_path if self.audio_path and os.path.exists(self.audio_path) else "") or self.video_path
            if not source_media or not os.path.exists(source_media):
                self.completed.emit(self.request_signature, [], 0.0, "")
                return

            if self.isInterruptionRequested():
                return

            # Try native in-process streaming waveform first
            try:
                from app.media_decode import build_waveform, has_audio_stream
                audio_status = has_audio_stream(source_media)
                if self.isInterruptionRequested():
                    return
                if audio_status is False:
                    self.completed.emit(self.request_signature, [], float(self.duration_s), "")
                    return
                if audio_status is True:
                    wf, dur = build_waveform(source_media, is_cancelled=self.isInterruptionRequested)
                    if self.isInterruptionRequested():
                        return
                    dur_s = max(dur, self.duration_s)
                    self.completed.emit(self.request_signature, wf or [], dur_s, "")
                    return
            except Exception:
                pass

            if self.isInterruptionRequested():
                return

            audio_path = self.audio_path if self.audio_path and os.path.exists(self.audio_path) else ""
            if not audio_path and self.video_path and os.path.exists(self.video_path):
                temp_audio = self.temp_audio_path
                if temp_audio and not os.path.exists(temp_audio):
                    if self.isInterruptionRequested():
                        return
                    os.makedirs(os.path.dirname(temp_audio), exist_ok=True)
                    ffmpeg = os.path.join(bin_path("ffmpeg"), "ffmpeg.exe")
                    subprocess.run(
                        [
                            ffmpeg,
                            "-y",
                            "-loglevel",
                            "error",
                            "-i",
                            self.video_path,
                            "-vn",
                            "-af",
                            "aresample=async=1",
                            "-acodec",
                            "pcm_s16le",
                            "-ar",
                            "16000",
                            "-ac",
                            "1",
                            temp_audio,
                        ],
                        check=True,
                        timeout=300,
                        **subprocess_hidden_kwargs(),
                    )
                if temp_audio and os.path.exists(temp_audio):
                    audio_path = temp_audio

            if self.isInterruptionRequested():
                return

            if not audio_path or not os.path.exists(audio_path):
                self.completed.emit(self.request_signature, [], 0.0, "")
                return

            probed_duration_s = 0.0
            try:
                import soundfile as sf
                audio_info = sf.info(audio_path)
                if audio_info.samplerate and audio_info.samplerate > 0:
                    probed_duration_s = max(0.0, float(audio_info.frames) / float(audio_info.samplerate))
            except Exception:
                probed_duration_s = 0.0
            if probed_duration_s <= 0.0:
                try:
                    from video_processor import get_video_duration
                    probed_duration_s = max(0.0, float(get_video_duration(audio_path) or 0.0))
                except Exception:
                    probed_duration_s = 0.0
            if probed_duration_s > max_visual_dur:
                self.completed.emit(self.request_signature, [], probed_duration_s, "")
                return

            from audio_mixer import _require_pydub

            _require_pydub()
            from pydub import AudioSegment
            import numpy as np

            if self.isInterruptionRequested():
                return

            audio = AudioSegment.from_file(audio_path).set_channels(1)
            duration_s = max(0.0, len(audio) / 1000.0)
            if duration_s > max_visual_dur:
                self.completed.emit(self.request_signature, [], duration_s, "")
                return

            if self.isInterruptionRequested():
                return

            samples = np.array(audio.get_array_of_samples(), dtype=np.float32)

            if not samples.size:
                self.completed.emit(self.request_signature, [], duration_s, "")
                return

            samples = samples.astype(np.float32)
            peak = float(np.max(np.abs(samples))) if samples.size else 0.0
            if peak <= 0.0:
                self.completed.emit(self.request_signature, [], duration_s, "")
                return
            samples /= max(1.0, peak)

            if self.isInterruptionRequested():
                return

            # Build a lightweight envelope: fixed number of buckets regardless of video length.
            # This keeps the timeline readable without the FFT cost of a full spectrum view.
            # Keep this compact enough for instant drawing, but retain enough
            # peaks for long source videos to look like a real waveform.
            # These values are computed once in the background, never while
            # playback is running.
            bucket_count = int(min(1200, max(240, round(duration_s * 12.0))))
            chunk_size = max(256, int(np.ceil(samples.size / max(1, bucket_count))))
            waveform = []
            for start in range(0, samples.size, chunk_size):
                if self.isInterruptionRequested():
                    return
                chunk = samples[start:start + chunk_size]
                if not chunk.size:
                    waveform.append(0.0)
                    continue
                abs_chunk = np.abs(chunk)
                peak_value = float(np.max(abs_chunk)) if abs_chunk.size else 0.0
                rms_value = float(np.sqrt(np.mean(np.square(chunk)))) if chunk.size else 0.0
                value = max(peak_value, rms_value * 1.15)
                waveform.append(min(1.0, max(0.03, value ** 0.85)))

            if self.isInterruptionRequested():
                return
            self.completed.emit(self.request_signature, waveform, duration_s, "")
        except Exception as exc:
            details = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__)).strip()
            self.completed.emit(self.request_signature, [], 0.0, details or str(exc))


class TimelineWaveformWindowWorker(QThread):
    # Do not shadow QThread.finished. The native signal is needed to retain
    # and safely dispose of the worker only after run() has actually exited.
    completed = Signal(object, float, float, object, str)

    def __init__(self, request_signature, video_path, start_s: float, end_s: float, bucket_count: int = 600):
        super().__init__()
        self._cancelled = False
        self.request_signature = request_signature
        self.video_path = str(video_path or "").strip()
        self.start_s = max(0.0, float(start_s or 0.0))
        self.end_s = max(self.start_s, float(end_s or 0.0))
        self.bucket_count = max(16, int(bucket_count or 600))

    def requestInterruption(self):
        self._cancelled = True
        try:
            super().requestInterruption()
        except Exception:
            pass

    def isInterruptionRequested(self) -> bool:
        if getattr(self, "_cancelled", False):
            return True
        try:
            return super().isInterruptionRequested()
        except Exception:
            return False

    def run(self):
        try:
            if self.isInterruptionRequested():
                return
            if not self.video_path or not os.path.exists(self.video_path) or self.end_s <= self.start_s:
                self.completed.emit(self.request_signature, self.start_s, self.end_s, [], "")
                return

            from app.media_decode import build_waveform_window

            if self.isInterruptionRequested():
                return
            samples, win_start, win_end = build_waveform_window(
                self.video_path,
                self.start_s,
                self.end_s,
                bucket_count=self.bucket_count,
            )
            if self.isInterruptionRequested():
                return
            self.completed.emit(
                self.request_signature,
                float(win_start),
                float(win_end),
                list(samples or []),
                "",
            )
        except Exception as exc:
            details = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__)).strip()
            self.completed.emit(self.request_signature, self.start_s, self.end_s, [], details or str(exc))


class TimelineThumbnailWorker(QThread):
    # Do not shadow QThread.finished. The native signal is needed to retain
    # and safely dispose of the worker only after run() has actually exited.
    completed = Signal(object, object, str)
    batch_ready = Signal(object, object)

    def __init__(self, request_signature, video_path, duration_s, thumb_dir, *, timestamps=None, width: int = 180, keyframe_only: bool = False):
        super().__init__()
        self.request_signature = request_signature
        self.video_path = str(video_path or "").strip()
        self.duration_s = max(0.0, float(duration_s or 0.0))
        self.thumb_dir = str(thumb_dir or "").strip()
        self.timestamps = list(timestamps) if timestamps is not None else None
        self.width = max(64, int(width or 180))
        self.keyframe_only = bool(keyframe_only)
        self._cancelled = False

    def requestInterruption(self):
        self._cancelled = True
        try:
            super().requestInterruption()
        except Exception:
            pass

    def isInterruptionRequested(self) -> bool:
        if getattr(self, "_cancelled", False):
            return True
        try:
            return super().isInterruptionRequested()
        except Exception:
            return False

    def run(self):
        emitted = False
        try:
            if self.isInterruptionRequested():
                self.completed.emit(self.request_signature, [], "interrupted")
                emitted = True
                return
            max_visual_dur = float(os.environ.get("CAPCAP_TIMELINE_VISUALS_MAX_DURATION", 28800.0))
            if self.duration_s > max_visual_dur:
                self.completed.emit(self.request_signature, [], "")
                emitted = True
                return

            if not self.video_path or not os.path.exists(self.video_path) or self.duration_s <= 0.0:
                self.completed.emit(self.request_signature, [], "")
                emitted = True
                return

            if self.timestamps is not None:
                timestamps = [
                    min(max(0.0, self.duration_s - 0.05), max(0.0, float(t)))
                    for t in self.timestamps
                ]
                if not timestamps:
                    self.completed.emit(self.request_signature, [], "")
                    emitted = True
                    return
                thumb_width = self.width
            else:
                # Adapt density to media length: short clips need frequent visual
                # landmarks, while long videos use a lightweight overview base
                # supplemented on-demand by viewport detail thumbnails.
                if self.duration_s <= 60.0:
                    interval_s = max(2.0, self.duration_s / 12.0)
                    thumb_count = max(1, min(120, int(math.ceil(self.duration_s / interval_s))))
                    thumb_width = 180
                elif self.duration_s <= 300.0:
                    interval_s = max(5.0, self.duration_s / 30.0)
                    thumb_count = max(1, min(120, int(math.ceil(self.duration_s / interval_s))))
                    thumb_width = 180
                else:
                    interval_s = max(15.0, self.duration_s / 40.0)
                    thumb_count = max(1, min(48, int(math.ceil(self.duration_s / interval_s))))
                    thumb_width = 160
                if self.duration_s <= 1.0:
                    timestamps = [0.0]
                else:
                    timestamps = [
                        min(self.duration_s - 0.05, max(0.0, idx * interval_s))
                        for idx in range(thumb_count)
                    ]

            os.makedirs(self.thumb_dir, exist_ok=True)
            digest = hashlib.md5(
                f"{self.video_path}|{self.request_signature}".encode("utf-8", errors="replace")
            ).hexdigest()[:16]

            # Try native in-process thumbnail decoding first
            try:
                import numpy as np
                from app.media_decode import iter_video_thumbnails
                from PySide6.QtGui import QImage

                thumbnails = []
                for idx, (actual_pts, rgb) in enumerate(
                    iter_video_thumbnails(
                        self.video_path,
                        timestamps,
                        width=thumb_width,
                        keyframe_only=self.keyframe_only,
                    )
                ):
                    if self.isInterruptionRequested():
                        self.completed.emit(self.request_signature, [], "interrupted")
                        emitted = True
                        return
                    h, w, _ = rgb.shape
                    rgb_contig = np.ascontiguousarray(rgb)
                    image = QImage(rgb_contig.data, w, h, w * 3, QImage.Format_RGB888).copy()
                    thumbnails.append((float(actual_pts), image))
                    if len(thumbnails) % 12 == 0:
                        self.batch_ready.emit(self.request_signature, list(thumbnails))

                if self.isInterruptionRequested():
                    self.completed.emit(self.request_signature, [], "interrupted")
                    emitted = True
                    return
                if thumbnails:
                    self.completed.emit(self.request_signature, thumbnails, "")
                    emitted = True
                    return
            except Exception:
                pass

            # Fallback to FFmpeg CLI if native decoding is unavailable
            ffmpeg_candidates = [
                bin_path("ffmpeg", "ffmpeg.exe"),
                bin_path("ffmpeg.exe"),
                shutil.which("ffmpeg"),
                shutil.which("ffmpeg.exe"),
            ]
            ffmpeg_path = ""
            for candidate in ffmpeg_candidates:
                if candidate and os.path.isfile(candidate):
                    ffmpeg_path = candidate
                    break

            if not ffmpeg_path:
                self.completed.emit(self.request_signature, [], "")
                emitted = True
                return

            startupinfo = None
            creationflags = 0
            if os.name == "nt":
                startupinfo = subprocess.STARTUPINFO()
                startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
                creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)

            thumbnails = []
            for idx, timestamp_s in enumerate(timestamps):
                if self.isInterruptionRequested():
                    self.completed.emit(self.request_signature, [], "interrupted")
                    emitted = True
                    return
                output_path = os.path.join(self.thumb_dir, f"{digest}_{idx:02d}.jpg")
                if not os.path.exists(output_path):
                    cmd = [
                        ffmpeg_path,
                        "-y",
                        "-ss",
                        f"{timestamp_s:.3f}",
                        "-i",
                        self.video_path,
                        "-frames:v",
                        "1",
                        "-q:v",
                        "4",
                        "-vf",
                        f"scale={thumb_width}:-1:force_original_aspect_ratio=decrease",
                        output_path,
                    ]
                    try:
                        subprocess.run(
                            cmd,
                            stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL,
                            check=False,
                            timeout=20,
                            startupinfo=startupinfo,
                            creationflags=creationflags,
                        )
                    except Exception:
                        continue
                if os.path.exists(output_path) and os.path.getsize(output_path) > 0:
                    thumbnails.append((float(timestamp_s), output_path))

            self.completed.emit(self.request_signature, thumbnails, "")
            emitted = True
        except Exception as exc:
            details = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__)).strip()
            self.completed.emit(self.request_signature, [], details or str(exc))
            emitted = True
        finally:
            if not emitted:
                self.completed.emit(self.request_signature, [], "interrupted" if self.isInterruptionRequested() else "")


class PrepareWorkflowWorker(QThread):
    finished = Signal(str, str)
    step_started = Signal(str)
    progress = Signal(int, str)

    def __init__(
        self,
        workspace_root,
        video_path,
        mode,
        audio_handling_mode,
        source_language,
        target_language,
        translator_ai,
        optimize_subtitles,
        translator_style,
        whisper_model_name,
        transcription_engine="whisper",
        speaker_diarization=False,
        speaker_diarization_num_speakers=-1,
        skip_translation=False,
        prefetch_voice_name="",
        prefetch_voice_speed=1.0,
        remote_api_url="",
        remote_api_token="",
        force_remote_api=False,
        force_transcription=False,
        asr_options=None,
        subtitle_presentation=None,
        analyze_dialogue_context=None,
        reuse_saved_analysis=False,
        before_remote_request=None,
    ):
        super().__init__()
        self.workspace_root = workspace_root
        self.video_path = video_path
        self.mode = mode
        self.audio_handling_mode = audio_handling_mode
        self.source_language = source_language
        self.target_language = str(target_language or "vi").strip().lower()
        self.translator_ai = translator_ai
        self.optimize_subtitles = False
        self.translator_style = translator_style
        self.whisper_model_name = whisper_model_name
        self.transcription_engine = transcription_engine
        self.speaker_diarization = bool(speaker_diarization)
        self.speaker_diarization_num_speakers = int(speaker_diarization_num_speakers or -1)
        self.skip_translation = skip_translation
        self.prefetch_voice_name = prefetch_voice_name
        self.prefetch_voice_speed = float(prefetch_voice_speed or 1.0)
        self.remote_api_url = str(remote_api_url or "").strip()
        self.remote_api_token = str(remote_api_token or "").strip()
        self.force_remote_api = bool(force_remote_api)
        self.force_transcription = bool(force_transcription)
        self.subtitle_presentation = subtitle_presentation
        self.analyze_dialogue_context = analyze_dialogue_context
        self.reuse_saved_analysis = bool(reuse_saved_analysis)
        self.before_remote_request = before_remote_request
        self.asr_options = dict(asr_options) if isinstance(asr_options, dict) else asr_options

    def run(self):
        try:
            from runtime_profile import is_remote_profile
            if str(self.transcription_engine or "whisper").strip().lower() in {"sensevoice", "capcut", "ocr"}:
                asr_options = None
            else:
                try:
                    from asr_options import normalize_asr_options
                except ImportError:
                    from app.asr_options import normalize_asr_options
                asr_options = normalize_asr_options(self.asr_options)
            prefetch_voice_provider = _get_voice_preview_utils().voice_provider
            prefetch_is_elevenlabs = bool(
                self.prefetch_voice_name
                and prefetch_voice_provider(self.prefetch_voice_name) == "elevenlabs"
            )
            self.elevenlabs_model_id = (
                str(os.getenv("ELEVENLABS_MODEL") or "eleven_turbo_v2_5").strip()
                if prefetch_is_elevenlabs
                else None
            )
            if self.force_remote_api or is_remote_profile():
                from remote_api import remote_api_post
                old_url = os.environ.get("CAPCAP_REMOTE_API_URL")
                old_token = os.environ.get("CAPCAP_REMOTE_API_TOKEN")
                try:
                    if self.remote_api_url:
                        os.environ["CAPCAP_REMOTE_API_URL"] = self.remote_api_url
                    if self.remote_api_token:
                        os.environ["CAPCAP_REMOTE_API_TOKEN"] = self.remote_api_token
                    prepare_payload = {
                        "workspace_root": self.workspace_root,
                        "video_path": self.video_path,
                        "source_language": self.source_language,
                        "target_language": self.target_language,
                        "mode": self.mode,
                        "audio_handling_mode": self.audio_handling_mode,
                        "translator_ai": self.translator_ai,
                        "optimize_subtitles": self.optimize_subtitles,
                        "translator_style": self.translator_style,
                        "whisper_model_name": self.whisper_model_name,
                        "transcription_engine": self.transcription_engine,
                        "speaker_diarization": self.speaker_diarization,
                        "analyze_dialogue_context": self.analyze_dialogue_context,
                        "reuse_saved_analysis": self.reuse_saved_analysis,
                        "speaker_diarization_num_speakers": self.speaker_diarization_num_speakers,
                        "skip_translation": self.skip_translation,
                        "force_transcription": self.force_transcription,
                        "prefetch_voice_name": self.prefetch_voice_name,
                        "prefetch_voice_speed": self.prefetch_voice_speed,
                        "asr_options": asr_options,
                    }
                    if self.elevenlabs_model_id:
                        prepare_payload["elevenlabs_model_id"] = self.elevenlabs_model_id
                    if self.subtitle_presentation is not None:
                        prepare_payload["subtitle_presentation"] = self.subtitle_presentation
                    if callable(self.before_remote_request):
                        self.before_remote_request()
                    response = remote_api_post(
                        "/v1/prepare",
                        prepare_payload,
                        timeout=(15, None) if self.force_remote_api else 3600,
                        retries=1 if self.force_remote_api else 3,
                    )
                    self.finished.emit(str(response.get("project_state_path", "")), "")
                finally:
                    if old_url is None:
                        os.environ.pop("CAPCAP_REMOTE_API_URL", None)
                    else:
                        os.environ["CAPCAP_REMOTE_API_URL"] = old_url
                    if old_token is None:
                        os.environ.pop("CAPCAP_REMOTE_API_TOKEN", None)
                    else:
                        os.environ["CAPCAP_REMOTE_API_TOKEN"] = old_token
            else:
                from workflows.prepare_workflow import PrepareWorkflow
                workflow = PrepareWorkflow(self.workspace_root)
                workflow_kwargs = dict(
                    source_language=self.source_language,
                    **({"subtitle_presentation": self.subtitle_presentation} if self.subtitle_presentation is not None else {}),
                    target_language=self.target_language,
                    mode=self.mode,
                    audio_handling_mode=self.audio_handling_mode,
                    translator_ai=self.translator_ai,
                    optimize_subtitles=self.optimize_subtitles,
                    translator_style=self.translator_style,
                    whisper_model_name=self.whisper_model_name,
                    transcription_engine=self.transcription_engine,
                    speaker_diarization=self.speaker_diarization,
                    analyze_dialogue_context=self.analyze_dialogue_context,
                    reuse_saved_analysis=self.reuse_saved_analysis,
                    speaker_diarization_num_speakers=self.speaker_diarization_num_speakers,
                    skip_translation=self.skip_translation,
                    force_transcription=self.force_transcription,
                    asr_options=asr_options,
                    prefetch_voice_name=self.prefetch_voice_name,
                    prefetch_voice_speed=self.prefetch_voice_speed,
                    step_callback=lambda s, m="", p=None: (
                        self.step_started.emit(str(s)),
                        self.progress.emit(int(p), str(m)) if p is not None else None
                    ),
                )
                if self.elevenlabs_model_id:
                    workflow_kwargs["elevenlabs_model_id"] = self.elevenlabs_model_id
                project_state = workflow.run(self.video_path, **workflow_kwargs)
                state_path = os.path.join(project_state.project_root, "project.json")
                self.finished.emit(state_path, "")
        except Exception as exc:
            self.finished.emit("", str(exc))


class VoiceOverWorker(QThread):
    finished = Signal(str, str, object, str)
    progress = Signal(str)  # New signal for progress messages
    segment_ready = Signal(int, str, int)

    def __init__(self, workspace_root, segments, output_dir, background_path, audio_handling_mode, voice_name, voice_speed, timing_sync_mode, original_volume, dub_volume, project_state_path="", project_temp_dir="", ai_rewrite_dubbing=False, dubbing_style_instruction="", source_language="auto", elevenlabs_model_id=None, target_language=None, balance_loudness=True):
        super().__init__()
        self.workspace_root = workspace_root
        self.segments = segments
        self.output_dir = output_dir
        self.background_path = background_path
        self.audio_handling_mode = audio_handling_mode
        self.voice_name = voice_name
        self.voice_speed = voice_speed
        self.timing_sync_mode = timing_sync_mode
        self.original_volume = original_volume
        self.dub_volume = dub_volume
        self.project_state_path = project_state_path
        self.project_temp_dir = project_temp_dir
        self.ai_rewrite_dubbing = ai_rewrite_dubbing
        self.dubbing_style_instruction = dubbing_style_instruction
        self.source_language = source_language
        self.target_language = target_language
        self.elevenlabs_model_id = elevenlabs_model_id
        self.balance_loudness = bool(balance_loudness)
        self.reading_rhythm_options = None
        self.reading_rhythm_fit = None
        self.failed_segment_indices = []
        self._is_cancelled = False
        self.workflow = None

    def stop(self):
        self._is_cancelled = True
        wf = getattr(self, "workflow", None)
        if wf is not None and hasattr(wf, "cancel"):
            wf.cancel()

    def run(self):
        try:
            from runtime_profile import is_remote_profile
            voice_provider = _get_voice_preview_utils().voice_provider
            selected_voice_names = [str(self.voice_name or "").strip()]
            selected_voice_names.extend(
                str((segment or {}).get("voice_name") or "").strip()
                for segment in list(self.segments or [])
                if isinstance(segment, dict)
            )
            uses_elevenlabs = any(
                voice_provider(name) == "elevenlabs"
                for name in dict.fromkeys(name for name in selected_voice_names if name)
            )
            if uses_elevenlabs:
                self.elevenlabs_model_id = str(
                    self.elevenlabs_model_id or os.getenv("ELEVENLABS_MODEL") or "eleven_turbo_v2_5"
                ).strip()
            else:
                self.elevenlabs_model_id = None
            print(f"[VoiceOverWorker DEBUG] Starting with voice_name='{self.voice_name}'")
            self.progress.emit(f"[VoiceOverWorker DEBUG] voice_name='{self.voice_name}'")

            if is_remote_profile():
                from remote_api import remote_api_post
                voice_payload = {
                    "workspace_root": self.workspace_root,
                    "segments": self.segments,
                    "output_dir": self.output_dir,
                    "background_path": self.background_path,
                    "audio_handling_mode": self.audio_handling_mode,
                    "voice_name": self.voice_name,
                    "voice_speed": self.voice_speed,
                    "timing_sync_mode": self.timing_sync_mode,
                    "original_volume": self.original_volume,
                    "dub_volume": self.dub_volume,
                    "project_state_path": self.project_state_path,
                    "project_temp_dir": self.project_temp_dir,
                    "ai_rewrite_dubbing": self.ai_rewrite_dubbing,
                    "dubbing_style_instruction": self.dubbing_style_instruction,
                    "source_language": self.source_language,
                    "balance_loudness": self.balance_loudness,
                }
                if uses_elevenlabs:
                    voice_payload["elevenlabs_model_id"] = self.elevenlabs_model_id
                    voice_payload["target_language"] = self.target_language
                if any(name.startswith("omnivoice:") for name in selected_voice_names):
                    voice_payload["target_language"] = self.target_language
                response = remote_api_post(
                    "/v1/voice",
                    voice_payload,
                    timeout=3600,
                )
                result = response.get("result", {})
            else:
                from workflows.voice_workflow import VoiceWorkflow
                workflow = VoiceWorkflow(self.workspace_root)
                self.workflow = workflow
                workflow_kwargs = dict(
                    segments=self.segments,
                    output_dir=self.output_dir,
                    background_path=self.background_path,
                    audio_handling_mode=self.audio_handling_mode,
                    voice_name=self.voice_name,
                    voice_speed=float(self.voice_speed),
                    timing_sync_mode=self.timing_sync_mode,
                    original_volume=int(self.original_volume),
                    dub_volume=int(self.dub_volume),
                    project_state_path=self.project_state_path,
                    project_temp_dir=self.project_temp_dir,
                    ai_rewrite_dubbing=self.ai_rewrite_dubbing,
                    dubbing_style_instruction=self.dubbing_style_instruction,
                    source_language=self.source_language,
                    balance_loudness=self.balance_loudness,
                    on_progress=self.progress.emit,
                    on_segment_ready=self.segment_ready.emit,
                    is_cancelled=lambda: getattr(self, "_is_cancelled", False),
                )
                if uses_elevenlabs:
                    workflow_kwargs["elevenlabs_model_id"] = self.elevenlabs_model_id
                    workflow_kwargs["target_language"] = self.target_language
                if any(name.startswith("omnivoice:") for name in selected_voice_names):
                    workflow_kwargs["target_language"] = self.target_language
                result = workflow.run(**workflow_kwargs)
            self.failed_segment_indices = list(result.get("failed_segments") or [])
            if self._is_cancelled:
                return
            voice_track = result.get("voice_track", "")
            voices = result.get("segments", [])
            if self.reading_rhythm_options is not None and voice_track and voices:
                voice_track = self._fit_reading_rhythm(voice_track, voices)
            if not self._is_cancelled:
                self.finished.emit(voice_track, result.get("mixed_path", ""), voices, "")
        except Exception as exc:
            if self._is_cancelled:
                return
            print(f"[VoiceOverWorker ERROR] {str(exc)}")
            self.finished.emit("", "", [], str(exc))

    def _fit_reading_rhythm(self, voice_track, voices):
        from services.reading_rhythm import fit_reading_rhythm
        from services.voice_edit_service import merge_generated_voice_segments
        from video_processor import get_video_duration

        options = self.reading_rhythm_options
        source_path = options["source_path"]
        duration = float(get_video_duration(source_path) or 0) if source_path else 0.0
        rows = options["subtitles"]
        merge_generated_voice_segments(rows, voices)
        fit = fit_reading_rhythm(rows, voices, duration, options["warps"], auto_extend=options["auto_extend"])
        voice_track = fit.rebuild_voice(voice_track, balance_loudness=self.balance_loudness)
        self.reading_rhythm_fit = fit
        return voice_track


class FinalExportWorker(QThread):
    finished = Signal(str, str)
    progress = Signal(int, str)
    live_frame = Signal(bytes, float, float)

    def __init__(self, workspace_root, video_path, output_path, mode, srt_path="", ass_path="", audio_path="", subtitle_style=None, output_quality="source", output_fps="source", output_ratio="source", output_scale_mode="fit", output_fill_focus_x=0.5, output_fill_focus_y=0.5, video_filter_state=None, original_audio_gain_db=0.0, project_state_path="", project_temp_dir="", video_quality="medium", parent=None, *, audio_quality=None, strip_source_metadata: bool = False, trailer_dub_path: str = "", audio_mix_job=None, enable_live_preview: bool = True):
        super().__init__(parent)
        self.workspace_root = workspace_root
        self.video_path = video_path
        self.output_path = output_path
        self.mode = mode
        self.srt_path = srt_path
        self.ass_path = ass_path
        self.audio_path = audio_path
        self.subtitle_style = subtitle_style or {}
        self.output_quality = output_quality
        self.output_fps = output_fps
        self.output_ratio = output_ratio
        self.output_scale_mode = output_scale_mode
        self.output_fill_focus_x = output_fill_focus_x
        self.output_fill_focus_y = output_fill_focus_y
        self.video_filter_state = video_filter_state or {}
        self.original_audio_gain_db = float(original_audio_gain_db or 0.0)
        self.project_state_path = project_state_path
        self.project_temp_dir = project_temp_dir
        self.video_quality = video_quality
        self.audio_quality = audio_quality
        self.strip_source_metadata = bool(strip_source_metadata)
        self.trailer_dub_path = str(trailer_dub_path or "")
        self.audio_mix_job = audio_mix_job
        self.enable_live_preview = bool(enable_live_preview)
        self.was_canceled = False
        self.state_persisted_by_worker = False

    def run(self):
        try:
            ran_audio_mix = False
            if self.audio_mix_job and self.mode in ("voice", "both"):
                ran_audio_mix = True
                if self.isInterruptionRequested():
                    raise InterruptedError("Export canceled")
                self.progress.emit(1, "Mixing timeline audio...")
                try:
                    from ui.controllers.preview_controller import run_export_audio_mix_job
                except ImportError:
                    from controllers.preview_controller import run_export_audio_mix_job
                mixed = run_export_audio_mix_job(
                    self.audio_mix_job,
                    on_progress=lambda pct: self.progress.emit(
                        min(10, 1 + int(pct * 0.09)), f"Mixing timeline audio ({pct}%)..."
                    ),
                    is_cancelled=self.isInterruptionRequested,
                )
                self.audio_path = mixed
            from runtime_profile import is_remote_profile
            if ran_audio_mix:
                self.progress.emit(10, "Starting video export...")
            else:
                self.progress.emit(0, "Sending export request to backend...")
            if is_remote_profile():
                from remote_api import remote_api_post
                response = remote_api_post(
                    "/v1/export",
                    {
                        "workspace_root": self.workspace_root,
                        "video_path": self.video_path,
                        "output_path": self.output_path,
                        "mode": self.mode,
                        "srt_path": self.srt_path,
                        "ass_path": self.ass_path,
                        "audio_path": self.audio_path,
                        "subtitle_style": self.subtitle_style,
                        "output_quality": self.output_quality,
                        "output_fps": self.output_fps,
                        "output_ratio": self.output_ratio,
                        "output_scale_mode": self.output_scale_mode,
                        "output_fill_focus_x": self.output_fill_focus_x,
                        "output_fill_focus_y": self.output_fill_focus_y,
                        "video_filter_state": self.video_filter_state,
                        "original_audio_gain_db": self.original_audio_gain_db,
                        "project_state_path": self.project_state_path,
                        "project_temp_dir": self.project_temp_dir,
                        "video_quality": self.video_quality,
                        "audio_quality": self.audio_quality,
                        "strip_source_metadata": self.strip_source_metadata,
                    },
                    timeout=18000,
                )
                self.progress.emit(100, "Export complete.")
                self.finished.emit(str(response.get("output_path", "")), "")
            else:
                from workflows.export_workflow import ExportWorkflow
                workflow = ExportWorkflow(self.workspace_root)
                try:
                    from video_processor import export_live_preview_scope
                except ImportError:
                    try:
                        from app.video_processor import export_live_preview_scope
                    except ImportError:
                        export_live_preview_scope = None
                live_callback = self.live_frame.emit if self.enable_live_preview else None
                live_scope = (
                    export_live_preview_scope(live_callback)
                    if callable(export_live_preview_scope)
                    else nullcontext()
                )
                with live_scope:
                    output_path = workflow.run(
                        video_path=self.video_path,
                        output_path=self.output_path,
                        mode=self.mode,
                        srt_path=self.srt_path,
                        ass_path=self.ass_path,
                        audio_path=self.audio_path,
                        subtitle_style=self.subtitle_style,
                        output_quality=self.output_quality,
                        output_fps=self.output_fps,
                        output_ratio=self.output_ratio,
                        output_scale_mode=self.output_scale_mode,
                        output_fill_focus_x=self.output_fill_focus_x,
                        output_fill_focus_y=self.output_fill_focus_y,
                        video_filter_state=self.video_filter_state,
                        original_audio_gain_db=self.original_audio_gain_db,
                        project_state_path=self.project_state_path,
                        project_temp_dir=self.project_temp_dir,
                        on_progress=(
                            lambda pct, msg: self.progress.emit(
                                100 if pct >= 100 else max(10, int(10 + pct * 0.90)), msg
                            )
                        ) if ran_audio_mix else self.progress.emit,
                        video_quality=self.video_quality,
                        audio_quality=self.audio_quality,
                        strip_source_metadata=self.strip_source_metadata,
                        is_canceled=self.isInterruptionRequested,
                        trailer_dub_path=self.trailer_dub_path,
                    )
                self.state_persisted_by_worker = bool(self.project_state_path)
                self.finished.emit(output_path, "")
        except InterruptedError:
            self.was_canceled = True
            self.finished.emit("", "Export canceled")
        except Exception as exc:
            self.finished.emit("", str(exc))


class SegmentAudioPreviewWorker(QThread):
    finished = Signal(int, str, str)

    def __init__(self, workspace_root, index, text, voice_name, voice_speed, temp_dir="", cache_temp_dir="", normalizer_dictionary=None, target_language=None):
        super().__init__()
        self.workspace_root = workspace_root
        self.index = index
        self.text = text
        self.voice_name = voice_name
        self.voice_speed = voice_speed
        self.temp_dir = temp_dir
        self.cache_temp_dir = cache_temp_dir
        self.normalizer_dictionary = dict(normalizer_dictionary or {})
        self.target_language = target_language

    def run(self):
        try:
            engine = EngineRuntime()
            preview_temp_dir = self.temp_dir or os.path.join(self.workspace_root, "temp", "segment_audio_preview")
            os.makedirs(preview_temp_dir, exist_ok=True)
            cache_temp_dir = self.cache_temp_dir or preview_temp_dir
            os.makedirs(cache_temp_dir, exist_ok=True)

            _vpu = _get_voice_preview_utils()
            clamp_requested_speed = _vpu.clamp_requested_speed
            load_manifest = _vpu.load_manifest
            provider_native_speed = _vpu.provider_native_speed
            save_manifest = _vpu.save_manifest
            segment_cache_key = _vpu.segment_cache_key
            voice_provider = _vpu.voice_provider
            is_valid_non_silent_wav = _vpu.is_valid_non_silent_wav

            requested_speed = clamp_requested_speed(float(self.voice_speed))
            v_provider = voice_provider(self.voice_name)
            is_elevenlabs = v_provider == "elevenlabs"
            language_code = str(self.target_language or "").strip().lower().split("-", 1)[0].split("_", 1)[0] or None
            model_id = (
                str(os.getenv("ELEVENLABS_MODEL") or "eleven_turbo_v2_5").strip()
                if is_elevenlabs
                else None
            )
            provider_speed = provider_native_speed(
                provider=v_provider,
                requested_speed=requested_speed,
            )
            residual_speed = (requested_speed / provider_speed) if provider_speed > 0.0 else requested_speed
            cache_key = segment_cache_key(
                text=self.text,
                voice_name=self.voice_name,
                provider_speed=provider_speed,
                normalizer_signature=_normalizer_signature(self.normalizer_dictionary),
                model_id=model_id,
                language_code=language_code if v_provider in {"elevenlabs", "omnivoice"} else None,
            )
            base_wav_path = os.path.join(cache_temp_dir, f"seg_{self.index:04d}_{cache_key[:16]}_base.wav")
            staging_wav_path = base_wav_path
            if is_elevenlabs:
                staging_wav_path = os.path.join(cache_temp_dir, f"seg_{self.index:04d}_{cache_key[:16]}_work.wav")
                try:
                    if os.path.exists(staging_wav_path):
                        os.remove(staging_wav_path)
                except OSError:
                    pass
            synthesize_kwargs = dict(
                text=self.text,
                wav_path=staging_wav_path,
                voice=self.voice_name,
                speed=provider_speed,
                tmp_dir=cache_temp_dir,
                normalizer_dictionary=self.normalizer_dictionary,
            )
            if v_provider == "omnivoice":
                synthesize_kwargs["language_code"] = language_code
            if is_elevenlabs:
                synthesize_kwargs["language_code"] = language_code
                synthesize_kwargs["model_id"] = model_id
            engine.synthesize_segment(**synthesize_kwargs)
            if is_elevenlabs:
                if not is_valid_non_silent_wav(staging_wav_path):
                    raise RuntimeError("ElevenLabs returned empty or silent segment audio.")
                os.replace(staging_wav_path, base_wav_path)

            manifest = load_manifest(cache_temp_dir)
            manifest_segments = dict(manifest.get("segments", {}) or {})
            manifest_by_cache_key = dict(manifest.get("by_cache_key", {}) or {})
            manifest_entry = {
                "cache_key": cache_key,
                "wav_path": base_wav_path,
                "text": self.text,
                "voice_name": self.voice_name,
                "provider_speed": provider_speed,
            }
            if is_elevenlabs:
                manifest_entry["synthesis_succeeded"] = True
                manifest_entry["model_id"] = model_id
                manifest_entry["language_code"] = language_code
            manifest_segments[str(self.index)] = manifest_entry
            manifest_by_cache_key[cache_key] = dict(manifest_entry)
            manifest["segments"] = manifest_segments
            manifest["by_cache_key"] = manifest_by_cache_key
            save_manifest(cache_temp_dir, manifest)

            from app.tts_audio_policy import BOUNDARY_TRIM_VERSION
            trimmed = engine.trim_tts_boundary_silence(
                input_wav_path=base_wav_path,
                output_wav_path=os.path.join(preview_temp_dir, f"segment_{self.index}_boundary_v{BOUNDARY_TRIM_VERSION}.wav"),
            )
            processed_wav_path = str(trimmed) if isinstance(trimmed, (str, os.PathLike)) and os.path.isfile(trimmed) else base_wav_path
            wav_path = os.path.join(preview_temp_dir, f"segment_{self.index}_{os.getpid()}.wav")
            if abs(residual_speed - 1.0) >= 0.02:
                output = engine.change_wav_speed(
                    input_wav_path=processed_wav_path,
                    output_wav_path=wav_path,
                    speed_ratio=residual_speed,
                )
            else:
                output = processed_wav_path
            self.finished.emit(self.index, output, "")
        except Exception as exc:
            details = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__)).strip()
            self.finished.emit(self.index, "", details or str(exc))


class VoiceSamplePreviewWorker(QThread):
    finished = Signal(str, str)
    progress = Signal(str)

    def __init__(self, workspace_root, text, voice_name, voice_speed, temp_dir="", normalizer_dictionary=None, target_language=None):
        super().__init__()
        self.workspace_root = workspace_root
        self.text = text
        self.voice_name = voice_name
        self.voice_speed = voice_speed
        self.temp_dir = temp_dir
        self.normalizer_dictionary = dict(normalizer_dictionary or {})
        self.target_language = target_language

    def run(self):
        try:
            temp_dir = self.temp_dir or os.path.join(self.workspace_root, "temp", "voice_sample_preview")
            os.makedirs(temp_dir, exist_ok=True)
            vpu = _get_voice_preview_utils()
            v_provider = vpu.voice_provider(self.voice_name)
            is_elevenlabs = v_provider == "elevenlabs"
            language_code = str(self.target_language or "").strip().lower().split("-", 1)[0].split("_", 1)[0] or None
            model_id = (
                str(os.getenv("ELEVENLABS_MODEL") or "eleven_turbo_v2_5").strip()
                if is_elevenlabs
                else None
            )
            cache_seed = (
                f"{self.voice_name}|{self.voice_speed}|{_normalizer_signature(self.normalizer_dictionary)}|{self.text}"
            )
            if is_elevenlabs:
                cache_seed += f"|model={model_id}|language={language_code or ''}"
            if v_provider == "omnivoice":
                from engines.omnivoice_tts import voice_fingerprint
                cache_seed += f"|omnivoice={voice_fingerprint(self.voice_name)}|language={language_code or ''}"
            cache_seed = cache_seed.encode("utf-8", errors="replace")
            cache_key = hashlib.sha1(cache_seed).hexdigest()[:16]
            wav_path = os.path.join(temp_dir, f"voice_sample_{cache_key}.wav")
            base_wav_path = os.path.join(temp_dir, f"voice_sample_{cache_key}_base.wav")
            if abs(float(self.voice_speed) - 1.0) >= 0.02:
                if self._is_preview_audio_usable(wav_path) and (not is_elevenlabs or vpu.is_valid_non_silent_wav(wav_path)):
                    self.finished.emit(self._normalize_preview_wav(wav_path, temp_dir=temp_dir), "")
                    return
                self._remove_if_exists(wav_path)
            elif os.path.exists(base_wav_path):
                if self._is_preview_audio_usable(base_wav_path) and (not is_elevenlabs or vpu.is_valid_non_silent_wav(base_wav_path)):
                    self.finished.emit(self._normalize_preview_wav(base_wav_path, temp_dir=temp_dir), "")
                    return
                self._remove_if_exists(base_wav_path)
            engine = EngineRuntime()
            staging_base_wav_path = os.path.join(temp_dir, f"voice_sample_{cache_key}_base_work.wav")
            self._remove_if_exists(staging_base_wav_path)
            synthesize_kwargs = dict(
                text=self.text,
                wav_path=staging_base_wav_path,
                voice=self.voice_name,
                speed=1.0,
                tmp_dir=temp_dir,
                on_progress=self.progress.emit,
                normalizer_dictionary=self.normalizer_dictionary,
            )
            if v_provider == "omnivoice":
                synthesize_kwargs["language_code"] = language_code
            if is_elevenlabs:
                synthesize_kwargs["language_code"] = language_code
                synthesize_kwargs["model_id"] = model_id
            engine.synthesize_segment(**synthesize_kwargs)
            if not self._is_preview_audio_usable(staging_base_wav_path):
                raise RuntimeError("Generated voice preview audio is empty or invalid.")
            if is_elevenlabs and not vpu.is_valid_non_silent_wav(staging_base_wav_path):
                raise RuntimeError("ElevenLabs returned empty or silent voice preview audio.")
            os.replace(staging_base_wav_path, base_wav_path)
            speed_value = float(self.voice_speed)
            if abs(speed_value - 1.0) >= 0.02:
                self._remove_if_exists(wav_path)
                output = engine.change_wav_speed(
                    input_wav_path=base_wav_path,
                    output_wav_path=wav_path,
                    speed_ratio=speed_value,
                )
            else:
                output = base_wav_path
            if not self._is_preview_audio_usable(output):
                raise RuntimeError("Voice preview audio could not be prepared for playback.")
            output = self._normalize_preview_wav(output, temp_dir=temp_dir)
            if not self._is_preview_audio_usable(output):
                raise RuntimeError("Normalized voice preview audio is empty or invalid.")
            if is_elevenlabs and not vpu.is_valid_non_silent_wav(output):
                raise RuntimeError("Normalized ElevenLabs preview audio is empty or silent.")
            self.finished.emit(output, "")
        except Exception as exc:
            details = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__)).strip()
            self.finished.emit("", details or str(exc))

    def _normalize_preview_wav(self, wav_path: str, *, temp_dir: str) -> str:
        candidate = str(wav_path or "").strip()
        if not candidate or not os.path.exists(candidate):
            return candidate
        try:
            normalized_path = os.path.join(temp_dir, f"{Path(candidate).stem}_normalized.wav")
            ffmpeg_path = Path(bin_path("ffmpeg", "ffmpeg.exe"))
            if ffmpeg_path.exists():
                cmd = [
                    str(ffmpeg_path),
                    "-y",
                    "-loglevel",
                    "error",
                    "-i",
                    candidate,
                    "-vn",
                    "-c:a",
                    "pcm_s16le",
                    "-ar",
                    "16000",
                    "-ac",
                    "1",
                    normalized_path,
                ]
                proc = subprocess.run(
                    cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                    **subprocess_hidden_kwargs(),
                )
                if proc.returncode == 0 and self._is_preview_audio_usable(normalized_path):
                    return normalized_path
        except Exception:
            pass
        return candidate

    def _is_preview_audio_usable(self, audio_path: str) -> bool:
        candidate = str(audio_path or "").strip()
        if not candidate or not os.path.exists(candidate):
            return False
        if os.path.getsize(candidate) <= 44:
            return False
        ffprobe_path = Path(bin_path("ffmpeg", "ffprobe.exe"))
        if not ffprobe_path.exists():
            return True
        try:
            proc = subprocess.run(
                [str(ffprobe_path), "-v", "error", "-show_streams", candidate],
                capture_output=True,
                text=True, encoding="utf-8", errors="replace",
                **subprocess_hidden_kwargs(),
            )
            return proc.returncode == 0 and bool((proc.stdout or "").strip())
        except Exception:
            return False

    def _remove_if_exists(self, path: str) -> None:
        candidate = str(path or "").strip()
        if not candidate:
            return
        try:
            if os.path.exists(candidate):
                os.remove(candidate)
        except Exception:
            pass



