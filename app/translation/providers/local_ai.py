"""Local AI subtitle translation provider (Index-Translate-2B via llama.cpp).

Runs an owned, long-lived ``llama-server.exe`` loopback process. No Python
llama_cpp dependency; runtime binaries and GGUF models are managed separately
by Manage Resources.
"""
from __future__ import annotations

import atexit
import os
import re
import socket
import subprocess
import threading
import time
from pathlib import Path

import requests

try:
    from runtime_paths import join_root, subprocess_hidden_kwargs, subprocess_text_kwargs, workspace_root
except ModuleNotFoundError:  # pragma: no cover - package import fallback
    from app.runtime_paths import join_root, subprocess_hidden_kwargs, subprocess_text_kwargs, workspace_root

try:
    from services import local_translate_resources as resources
except ModuleNotFoundError:  # pragma: no cover - package import fallback
    from app.services import local_translate_resources as resources

from ..errors import TranslationProviderError, TranslationValidationError
from ..srt_utils import parse_numbered_line_items, validate_texts

PROVIDER_ID = "local_ai"
DISPLAY_NAME = "Local AI (Index-Translate-2B)"

_LANG_NAMES = {
    "zh": "Chinese",
    "zh-cn": "Chinese",
    "zh-hans": "Chinese",
    "zh-tw": "Traditional Chinese",
    "zh-hant": "Traditional Chinese",
    "yue": "Cantonese",
    "vi": "Vietnamese",
    "en": "English",
    "ja": "Japanese",
    "ko": "Korean",
    "es": "Spanish",
    "th": "Thai",
    "fr": "French",
    "de": "German",
    "ru": "Russian",
    "id": "Indonesian",
    "pt": "Portuguese",
    "it": "Italian",
    "ar": "Arabic",
    "hi": "Hindi",
}

_PLACEHOLDER_CLEAN_RE = re.compile(r"\{\{\s*(?:context_guidance|style_clause)\s*\}\}")
_OUTPUT_CONTRACT_RE = re.compile(
    r'IMPORTANT: Output ONLY the translation\. Do NOT think, explain, or comment\.'
    r'(?: No greetings, no analysis, no markdown(?:, no prefix like "Assistant:" or "Translation:")?\.)?'
    r' Return EXACTLY numbered lines, one per input item(?::|\. Nothing else\.)'
    r'|Format: N\. translated text|Never merge, omit, reorder, or split cue numbers\.',
    re.IGNORECASE,
)
_THINK_BLOCK_RE = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)
_ECHOED_SPEAKER_RE = re.compile(r"^\[[^\]]+\]\s*:?\s*")

_vram_cache_lock = threading.Lock()
_vram_cache_value: int | None = None
_vram_cache_loaded = False


def _query_nvidia_vram_mb() -> int | None:
    global _vram_cache_value, _vram_cache_loaded
    with _vram_cache_lock:
        if _vram_cache_loaded:
            return _vram_cache_value
        vram: int | None = None
        try:
            result = subprocess.run(
                ["nvidia-smi", "--query-gpu=memory.total", "--format=csv,noheader,nounits"],
                capture_output=True,
                timeout=2,
                **subprocess_text_kwargs(),
            )
            if result.returncode == 0 and (result.stdout or "").strip():
                first_line = result.stdout.strip().splitlines()[0].strip()
                vram = int(float(first_line))
        except Exception:
            vram = None
        _vram_cache_value = vram
        _vram_cache_loaded = True
        return vram


def _language_name(code: str) -> str:
    raw = str(code or "").strip()
    if not raw:
        return raw
    return _LANG_NAMES.get(raw.lower(), raw)


def _sanitize_prompt_text(text: str) -> str:
    value = _PLACEHOLDER_CLEAN_RE.sub("", str(text or ""))
    return "\n".join(
        line for line in value.splitlines()
        if not _OUTPUT_CONTRACT_RE.fullmatch(line.strip())
    ).strip()


def _strip_think_tags(text: str) -> str:
    cleaned = _THINK_BLOCK_RE.sub("", str(text or ""))
    cleaned = re.sub(r"</?think>", "", cleaned, flags=re.IGNORECASE)
    return cleaned.strip()


def _build_inst_trans_prompt(
    *,
    source_texts: list[str],
    source_speakers: list[str] | None,
    src_lang: str,
    target_lang: str,
    style_instruction: str = "",
    custom_system_prompt: str = "",
    context_guidance: str = "",
    retry_reminder: bool = False,
) -> str:
    src_name = _language_name(src_lang)
    tgt_name = _language_name(target_lang)
    count = len(source_texts)

    requirements = [
        f"- Translate every numbered line from 1 to {count}. Keep the exact same numbering (1., 2., ..., {count}.) and exact line count ({count} lines).",
        "- Do NOT merge, skip, reorder, explain, or output <think> tags. Output ONLY the numbered translated lines.",
    ]

    speakers = list(source_speakers or [])
    has_speaker_tags = any(str(spk or "").strip() for spk in speakers[:count])
    if has_speaker_tags:
        requirements.append(
            "- Lines may include a leading [SPEAKER_XX] tag for speaker identity only. "
            "Use it for tone and pronouns, and do NOT echo the [SPEAKER_XX] tag in the output."
        )

    sanitized_custom = _sanitize_prompt_text(custom_system_prompt)
    if sanitized_custom:
        requirements.append(sanitized_custom)

    raw_context = str(context_guidance or "").strip()
    if raw_context and raw_context != "__SKIP__":
        requirements.append(raw_context)

    sanitized_style = _sanitize_prompt_text(style_instruction)
    if sanitized_style:
        requirements.append(sanitized_style)

    if retry_reminder:
        requirements.append(
            f"- CRITICAL: Your previous output had the wrong line count. Return EXACTLY {count} lines numbered 1. through {count}."
        )

    source_lines = []
    for idx, text in enumerate(source_texts):
        line_text = " ".join(str(text or "").splitlines()).strip()
        spk = str(speakers[idx] or "").strip() if idx < len(speakers) else ""
        if spk:
            source_lines.append(f"{idx + 1}. [{spk}] {line_text}")
        else:
            source_lines.append(f"{idx + 1}. {line_text}")

    req_block = "\n".join(requirements)
    source_block = "\n".join(source_lines)
    return (
        f"Translate the following numbered subtitle lines from {src_name} into natural {tgt_name}.\n"
        f"1. 【硬性要求】\n"
        f"{req_block}\n"
        f"2. 【注意】\n"
        f"- Keep subtitle phrasing natural, concise, and faithful to the original meaning.\n\n"
        f"【源文】\n"
        f"{source_block}"
    )


class LocalAIRuntime:
    """Thread-safe owner of a single local ``llama-server.exe`` process."""

    def __init__(self):
        self._lock = threading.Lock()
        self._responses_lock = threading.Lock()
        self._active_responses: set[requests.Response] = set()
        self.process: subprocess.Popen | None = None
        self._log = None
        self._key = None
        self.url = ""
        self.log_path: Path | None = None

    def close(self) -> None:
        self.cancel_pending()
        with self._lock:
            self._close_unlocked()

    def _close_unlocked(self) -> None:
        process, self.process = self.process, None
        if process and process.poll() is None:
            try:
                process.terminate()
                process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                try:
                    process.kill()
                    process.wait(timeout=3)
                except Exception:
                    pass
            except Exception:
                pass
        if self._log is not None:
            try:
                self._log.close()
            except Exception:
                pass
            self._log = None
        self._key = None
        self.url = ""

    def cancel_pending(self) -> None:
        with self._responses_lock:
            responses = list(self._active_responses)
        for response in responses:
            try:
                response.close()
            except Exception:
                pass

    def ensure_server(
        self,
        *,
        binary: Path,
        model: Path,
        backend: str,
        cuda_dir: Path | None,
        slots: int,
    ) -> str:
        slots = max(1, int(slots))
        model_mtime_ns = model.stat().st_mtime_ns
        cuda_str = str(cuda_dir.resolve()) if cuda_dir is not None else ""
        key = (
            str(binary.resolve()),
            str(model.resolve()),
            backend,
            slots,
            model_mtime_ns,
            cuda_str,
        )
        with self._lock:
            if self.process is not None and self.process.poll() is None and self._key == key and self.url:
                return self.url
            self._close_unlocked()

            with socket.socket() as listener:
                listener.bind(("127.0.0.1", 0))
                port = listener.getsockname()[1]

            url = f"http://127.0.0.1:{port}"
            logs_dir = Path(join_root("logs"))
            logs_dir.mkdir(parents=True, exist_ok=True)
            self.log_path = logs_dir / "local-ai-translate.log"
            self._log = self.log_path.open("ab", buffering=0)

            is_gpu = backend in ("cuda", "vulkan")
            ngl = "99" if is_gpu else "0"
            flash_attn = "on" if is_gpu else "auto"
            ctx_size = max(4096, slots * 4096)
            threads = max(1, min(8, (os.cpu_count() or 2) - 1))

            # Do NOT pass --cache-reuse (Qwen3.5 Gated DeltaNet does not support it).
            args = [
                str(binary),
                "-m", str(model.resolve()),
                "--host", "127.0.0.1",
                "--port", str(port),
                "--no-webui",
                "-ngl", ngl,
                "-fa", flash_attn,
                "-np", str(slots),
                "-c", str(ctx_size),
                "-t", str(threads),
            ]

            env = dict(os.environ)
            path_parts = [str(binary.parent)]
            if cuda_dir is not None:
                path_parts.append(str(cuda_dir))
            env["PATH"] = os.pathsep.join(path_parts) + os.pathsep + env.get("PATH", "")

            session = requests.Session()
            session.trust_env = False
            try:
                self.process = subprocess.Popen(
                    args,
                    cwd=str(binary.parent),
                    env=env,
                    stdout=self._log,
                    stderr=subprocess.STDOUT,
                    **subprocess_hidden_kwargs(),
                )
                deadline = time.monotonic() + 45.0
                while time.monotonic() < deadline:
                    if self.process is None or self.process.poll() is not None:
                        raise RuntimeError("llama-server.exe exited before becoming ready.")
                    try:
                        resp = session.get(f"{url}/health", timeout=1.0)
                        if resp.status_code == 200:
                            self.url = url
                            self._key = key
                            print(
                                f"[LocalAI] llama-server ready; backend={backend}; slots={slots}; "
                                f"ctx={ctx_size}; pid={self.process.pid}; log={self.log_path}",
                                flush=True,
                            )
                            return self.url
                    except requests.RequestException:
                        pass
                    time.sleep(0.15)
                raise RuntimeError("Timed out waiting for llama-server.exe /health (45s).")
            except Exception as exc:
                tail = ""
                if self.log_path and self.log_path.is_file():
                    try:
                        tail = self.log_path.read_text(encoding="utf-8", errors="replace")[-3000:]
                    except OSError:
                        tail = ""
                self._close_unlocked()
                detail = f"{exc}\n{tail}".strip() if tail else str(exc)
                raise TranslationProviderError(
                    f"Local AI (llama.cpp) failed to start: {detail}"
                ) from exc
            finally:
                session.close()

    def chat_completion(
        self,
        *,
        url: str,
        payload: dict,
        timeout: int,
        is_canceled=None,
    ) -> dict:
        if is_canceled and is_canceled():
            raise InterruptedError("Translation canceled by user.")
        session = requests.Session()
        session.trust_env = False
        response: requests.Response | None = None
        stop_event = threading.Event()
        canceled_event = threading.Event()

        def _watch_cancel():
            while not stop_event.wait(0.15):
                try:
                    if is_canceled and is_canceled():
                        canceled_event.set()
                        if response is not None:
                            try:
                                response.close()
                            except Exception:
                                pass
                        return
                except Exception:
                    pass

        watcher = None
        if callable(is_canceled):
            watcher = threading.Thread(target=_watch_cancel, name="LocalAI-CancelWatch", daemon=True)
            watcher.start()

        try:
            response = session.post(
                f"{url}/v1/chat/completions",
                json=payload,
                timeout=(10, max(10, int(timeout or 600))),
                stream=True,
            )
            with self._responses_lock:
                self._active_responses.add(response)
            if canceled_event.is_set() or (is_canceled and is_canceled()):
                canceled_event.set()
                response.close()
                raise InterruptedError("Translation canceled by user.")
            chunks: list[bytes] = []
            for chunk in response.iter_content(chunk_size=65536):
                if canceled_event.is_set() or (is_canceled and is_canceled()):
                    canceled_event.set()
                    raise InterruptedError("Translation canceled by user.")
                if chunk:
                    chunks.append(chunk)
            status_code = response.status_code
            body_bytes = b"".join(chunks)
            if status_code >= 400:
                body_text = body_bytes.decode("utf-8", errors="replace")[:1000]
                raise TranslationProviderError(
                    f"Local AI server returned HTTP {status_code}: {body_text}"
                )
            import json
            return json.loads(body_bytes.decode("utf-8"))
        except InterruptedError:
            raise
        except Exception as exc:
            if canceled_event.is_set() or (is_canceled and is_canceled()):
                raise InterruptedError("Translation canceled by user.") from None
            if isinstance(exc, TranslationProviderError):
                raise
            raise TranslationProviderError(f"Local AI request failed: {exc}") from exc
        finally:
            stop_event.set()
            if watcher is not None:
                watcher.join(timeout=1.0)
            if response is not None:
                with self._responses_lock:
                    self._active_responses.discard(response)
                try:
                    response.close()
                except Exception:
                    pass
            session.close()


_runtime = LocalAIRuntime()
atexit.register(_runtime.close)


def unload_local_ai() -> None:
    _runtime.close()


class LocalAITranslationProvider:
    """Orchestrator-compatible offline translation provider (Index-Translate-2B)."""

    provider_id = PROVIDER_ID
    display_name = DISPLAY_NAME
    supports_context_updates = False

    def __init__(self, workspace: str | Path | None = None):
        self._workspace = str(workspace) if workspace is not None else ""

    def _ws(self) -> str:
        return self._workspace or workspace_root()

    @staticmethod
    def _variant() -> str:
        return os.getenv("CAPCAP_LOCAL_AI_MODEL_VARIANT", "auto").strip().lower() or "auto"

    @staticmethod
    def _device() -> str:
        return os.getenv("CAPCAP_LOCAL_AI_DEVICE", "auto").strip().lower() or "auto"

    @staticmethod
    def configured_batch_size() -> int:
        raw = os.getenv("CAPCAP_LOCAL_AI_BATCH_SIZE", "20").strip()
        try:
            value = int(raw)
        except (ValueError, TypeError):
            value = 20
        return max(5, min(40, value))

    @property
    def model_name(self) -> str:
        status = resources.local_ai_status(self._ws(), variant=self._variant(), device=self._device())
        variant = status.get("model_variant")
        if variant and variant != "custom":
            return f"Index-Translate-2B ({variant.upper()})"
        if variant == "custom":
            return "Index-Translate-2B (Custom)"
        configured = self._variant()
        if configured in resources.MODELS:
            return f"Index-Translate-2B ({configured.upper()})"
        return "Index-Translate-2B"

    def effective_slots(self, backend: str | None = None) -> int:
        raw = os.getenv("CAPCAP_LOCAL_AI_SLOTS", "auto").strip().lower()
        if raw in ("1", "2", "4"):
            return int(raw)
        resolved_backend = backend
        if resolved_backend is None:
            resolved_backend = resources.local_ai_status(
                self._ws(), variant=self._variant(), device=self._device()
            ).get("backend")
        if resolved_backend == "cpu":
            return 1
        vram_mb = _query_nvidia_vram_mb()
        if vram_mb is None:
            return 2
        if vram_mb <= 4096:
            return 1
        if vram_mb <= 7500:
            return 2
        return 4

    def is_configured(self) -> bool:
        return bool(
            resources.local_ai_status(self._ws(), variant=self._variant(), device=self._device()).get("ready")
        )

    def cancel_pending(self) -> None:
        _runtime.cancel_pending()

    @staticmethod
    def _parse_response(raw_content: str, *, expected_count: int, source_speakers: list[str] | None) -> list[str]:
        cleaned = _strip_think_tags(raw_content)
        numbered_items = parse_numbered_line_items(cleaned)
        expected_ids = list(range(1, expected_count + 1))
        actual_ids = [number for number, _line in numbered_items]
        if actual_ids != expected_ids:
            raise TranslationValidationError(
                f"Local AI returned incomplete or misaligned lines: expected IDs 1..{expected_count}, got {actual_ids[:8]}..."
            )
        lines: list[str] = []
        speakers = list(source_speakers or [])
        for idx, (_number, text) in enumerate(numbered_items):
            value = text.strip()
            if idx < len(speakers) and str(speakers[idx] or "").strip():
                stripped = _ECHOED_SPEAKER_RE.sub("", value).strip()
                if stripped:
                    value = stripped
            lines.append(value)
        if not validate_texts(lines, expected_count):
            raise TranslationValidationError(
                f"Local AI returned invalid subtitle lines: expected {expected_count}, got {len(lines)}"
            )
        return lines

    def polish_batch(
        self,
        *,
        source_texts: list[str],
        translated_texts: list[str] | None = None,
        source_speakers: list[str] | None = None,
        src_lang: str,
        target_lang: str,
        style_instruction: str = "",
        custom_system_prompt: str = "",
        context_guidance: str = "",
        timeout: int = 600,
        max_tokens: int = 2048,
        is_canceled=None,
        batch_number: int = 1,
        total_batches: int = 1,
        start_offset: int = 0,
        total_cues: int = 0,
        **kwargs,
    ) -> tuple[list[str], list[str], str]:
        if translated_texts is not None:
            raise TranslationProviderError(
                "Local AI (Index-Translate-2B) only supports subtitle translation, not rewriting or polishing."
            )
        if is_canceled and is_canceled():
            raise InterruptedError("Translation canceled by user.")
        sources = list(source_texts or [])
        if not sources:
            return [], [], self.provider_id

        status = resources.local_ai_status(self._ws(), variant=self._variant(), device=self._device())
        if not status.get("ready"):
            raise TranslationProviderError(status.get("summary") or "Local AI is not installed or ready.")

        backend = str(status["backend"])
        binary = Path(status["runtime_path"])
        model = Path(status["model_path"])
        cuda_dir = Path(status["cuda_dir"]) if status.get("cuda_dir") else None
        slots = self.effective_slots(backend=backend)
        url = _runtime.ensure_server(
            binary=binary,
            model=model,
            backend=backend,
            cuda_dir=cuda_dir,
            slots=slots,
        )

        effective_max_tokens = max(256, int(max_tokens or 2048))
        warnings: list[str] = []
        last_validation_error: TranslationValidationError | None = None

        for attempt in range(2):
            if is_canceled and is_canceled():
                raise InterruptedError("Translation canceled by user.")
            retry_reminder = attempt == 1
            temperature = 0.0 if retry_reminder else 0.1
            prompt = _build_inst_trans_prompt(
                source_texts=sources,
                source_speakers=source_speakers,
                src_lang=src_lang,
                target_lang=target_lang,
                style_instruction=style_instruction,
                custom_system_prompt=custom_system_prompt,
                context_guidance=context_guidance,
                retry_reminder=retry_reminder,
            )
            payload = {
                "model": "index-translate",
                "messages": [{"role": "user", "content": prompt}],
                "temperature": temperature,
                "max_tokens": effective_max_tokens,
                "cache_prompt": True,
            }
            data = _runtime.chat_completion(
                url=url,
                payload=payload,
                timeout=timeout,
                is_canceled=is_canceled,
            )
            choices = data.get("choices") or []
            if not choices or not isinstance(choices[0], dict):
                raise TranslationProviderError("Local AI returned an empty completion response.")
            message = choices[0].get("message") or {}
            content = str(message.get("content") or "")
            try:
                lines = self._parse_response(
                    content,
                    expected_count=len(sources),
                    source_speakers=source_speakers,
                )
                return lines, warnings, self.provider_id
            except TranslationValidationError as exc:
                last_validation_error = exc
                if attempt == 0:
                    print(
                        f"[LocalAI] Batch {batch_number}/{total_batches} line-count/validation mismatch "
                        f"({exc}); retrying once with temperature=0.0...",
                        flush=True,
                    )
                    continue
        assert last_validation_error is not None
        raise last_validation_error
