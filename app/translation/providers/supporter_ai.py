"""CapCap AI (Supporter) subtitle translation provider.

This provider only calls the Supporter subtitle-translation endpoints.  It
reuses the existing Supporter activation session (device id + credential),
never follows redirects, and never retries requests automatically.
"""
from __future__ import annotations

from datetime import datetime
import http.client
import json
import re
import socket
import threading
import urllib.error
import urllib.request

if __package__ and __package__.startswith("app."):
    from app.services.supporter_client import (
        SupporterClient,
        SupporterError,
        _NoRedirect,
        supporter_client,
    )
    from app.services.usage_telemetry import APP_VERSION
else:
    try:
        from services.supporter_client import (
            SupporterClient,
            SupporterError,
            _NoRedirect,
            supporter_client,
        )
        from services.usage_telemetry import APP_VERSION
    except ImportError:  # pragma: no cover - package import fallback
        from app.services.supporter_client import (
            SupporterClient,
            SupporterError,
            _NoRedirect,
            supporter_client,
        )
        from app.services.usage_telemetry import APP_VERSION

from ..errors import TranslationProviderError
from ..prompt_context import active_translation_preset
from ..prompt_loader import render_preset_prompt

PROVIDER_ID = "supporter_ai"
DISPLAY_NAME = "CapCap AI (Supporter)"

MAX_LANG_CHARS = 64
MAX_TEXTS = 40
MAX_TEXTS_CHARS = 6000
MAX_REQUEST_BYTES = 128 * 1024  # Entire encoded JSON body, matching the bridge.
MAX_RESPONSE_BYTES = 1024 * 1024
REQUEST_TIMEOUT = 60.0

_CODE_RE = re.compile(r"[A-Z_]{1,80}\Z")

_QUOTA_FIELDS = ("limit", "used", "remaining", "reset_at", "enabled")


def _valid_code(value):
    return isinstance(value, str) and bool(_CODE_RE.fullmatch(value))


def _clean_quota(value):
    if not isinstance(value, dict):
        raise SupporterError("INVALID_RESPONSE", "Invalid translation quota response.")
    result = {}
    for field in ("limit", "used", "remaining"):
        item = value.get(field)
        if type(item) is not int or item < 0:
            raise SupporterError("INVALID_RESPONSE", "Invalid translation quota response.")
        result[field] = item
    enabled = value.get("enabled")
    if type(enabled) is not bool:
        raise SupporterError("INVALID_RESPONSE", "Invalid translation quota response.")
    result["enabled"] = enabled
    reset_at = value.get("reset_at")
    if not isinstance(reset_at, str) or not reset_at.strip() or len(reset_at) > 64:
        raise SupporterError("INVALID_RESPONSE", "Invalid translation quota response.")
    try:
        datetime.fromisoformat(reset_at.strip().replace("Z", "+00:00"))
    except ValueError:
        raise SupporterError("INVALID_RESPONSE", "Invalid translation quota response.") from None
    result["reset_at"] = reset_at
    return result


def _error_details(raw):
    try:
        data = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeError, AttributeError):
        return None, "", None
    if not isinstance(data, dict):
        return None, "", None
    code = None
    for key in ("code", "error"):
        candidate = data.get(key)
        if _valid_code(candidate):
            code = candidate
            break
    message = data.get("error")
    if not isinstance(message, str):
        message = ""
    quota = None
    if "quota" in data and data.get("quota") is not None:
        try:
            quota = _clean_quota(data.get("quota"))
        except SupporterError:
            quota = None
    return code, message, quota


def _http_error(status, raw, secret=""):
    code, message, quota = _error_details(raw)
    if secret and message:
        message = message.replace(secret, "[redacted]")
    if not code:
        code = {
            403: "DEVICE_INACTIVE",
            413: "TRANSLATION_REQUEST_TOO_LARGE",
            429: "TRANSLATION_LIMIT",
            503: "TRANSLATION_DISABLED",
        }.get(status, "SERVICE_UNAVAILABLE")
    error = SupporterError(code, message or code)
    error.status_code = status
    if quota is not None:
        error.quota = quota
    return error


def _validate_language(value, name):
    if not isinstance(value, str) or not value.strip() or len(value.strip()) > MAX_LANG_CHARS:
        raise SupporterError("INVALID_LANGUAGE", f"Invalid {name}.")
    return value.strip()


def _validate_texts(texts):
    if isinstance(texts, (str, bytes)) or not isinstance(texts, (list, tuple)):
        raise SupporterError("INVALID_TEXTS", "Invalid subtitle texts.")
    if not 1 <= len(texts) <= MAX_TEXTS:
        raise SupporterError("INVALID_TEXTS", "Translation requires between 1 and 40 subtitle texts.")
    cleaned = []
    total = 0
    for text in texts:
        if not isinstance(text, str) or not text.strip():
            raise SupporterError("INVALID_TEXTS", "Subtitle texts must be non-blank strings.")
        total += len(text)
        if len(text) > MAX_TEXTS_CHARS or total > MAX_TEXTS_CHARS:
            raise SupporterError("INVALID_TEXTS", "Subtitle texts exceed the 6000 character limit.")
        cleaned.append(text)
    return cleaned


def _validate_optional_text(value, name):
    if value is None:
        return ""
    if not isinstance(value, str):
        raise SupporterError("INVALID_REQUEST", f"Invalid {name}.")
    return value.strip()


_PLACEHOLDER_CLEAN_RE = re.compile(r"\{\{\s*(?:context_guidance|style_clause)\s*\}\}")
# Remove only the bundled line-output boilerplate. Free-form instructions
# may also mention formatting, and must not be dropped wholesale.
_OUTPUT_CONTRACT_RE = re.compile(
    r'IMPORTANT: Output ONLY the translation\. Do NOT think, explain, or comment\.'
    r'(?: No greetings, no analysis, no markdown(?:, no prefix like "Assistant:" or "Translation:")?\.)?'
    r' Return EXACTLY numbered lines, one per input item(?::|\. Nothing else\.)'
    r'|Format: N\. translated text|Never merge, omit, reorder, or split cue numbers\.',
    re.IGNORECASE,
)


def _sanitize_prompt_text(text):
    """Keep approved translation/style rules, dropping numbered-output contracts.

    The Supporter service already owns the JSON response contract.  Sending a
    second numbered-line contract can make the upstream model break that
    structured output.
    """
    value = _PLACEHOLDER_CLEAN_RE.sub("", str(text or ""))
    return "\n".join(
        line for line in value.splitlines()
        if not _OUTPUT_CONTRACT_RE.fullmatch(line.strip())
    ).strip()


def _approved_prompt_guidance(custom_system_prompt, src_lang, target_lang):
    """Use the entire selected prompt, including instructions outside headings."""
    prompt = str(custom_system_prompt or "").strip()
    if not prompt:
        prompt = render_preset_prompt(
            active_translation_preset() or "general_default",
            source_lang=src_lang,
            target_lang=target_lang,
            style_clause="",
            context_guidance="",
        )
    return _sanitize_prompt_text(prompt)


class _TrackingHTTPHandler(urllib.request.HTTPHandler):
    def __init__(self, track_fn):
        super().__init__()
        self._track_fn = track_fn

    def http_open(self, req):
        def factory(host, **kwargs):
            conn = http.client.HTTPConnection(host, **kwargs)
            self._track_fn(conn)
            return conn

        return self.do_open(factory, req)


class _TrackingHTTPSHandler(urllib.request.HTTPSHandler):
    def __init__(self, track_fn):
        super().__init__()
        self._track_fn = track_fn

    def https_open(self, req):
        def factory(host, **kwargs):
            conn = http.client.HTTPSConnection(host, **kwargs)
            self._track_fn(conn)
            return conn

        return self.do_open(factory, req, context=self._context)


def _abort_socket(sock):
    if sock is None:
        return
    try:
        sock.shutdown(socket.SHUT_RDWR)
    except (OSError, AttributeError, ValueError):
        pass
    real_close = getattr(sock, "_real_close", None)
    if callable(real_close):
        try:
            real_close()
            return
        except (OSError, AttributeError, ValueError):
            pass
    try:
        sock.close()
    except (OSError, AttributeError, ValueError):
        pass


def _abort_connection(conn):
    if conn is None:
        return
    _abort_socket(getattr(conn, "sock", None))


def _abort_response(response):
    if response is None:
        return
    try:
        raw = getattr(getattr(response, "fp", None), "raw", None)
        _abort_socket(getattr(raw, "_sock", None))
    except (OSError, AttributeError, ValueError):
        pass


class SupporterTranslationClient:
    """Blocking JSON client for the two Supporter translation endpoints."""

    def __init__(self, supporter):
        self.supporter = supporter
        # Reuse the Supporter endpoint validation rules (HTTPS, or localhost HTTP).
        validated = SupporterClient(endpoint=getattr(supporter, "endpoint", None))
        self.endpoint = validated.endpoint
        self.last_quota = None

    def _credentials(self):
        supporter = self.supporter
        lock = getattr(supporter, "_lock", None)

        def read():
            state = supporter._state()
            if not isinstance(state, dict):
                raise SupporterError("SUPPORTER_REQUIRED", "Supporter activation is required.")
            token = state.get("credential")
            device_id = state.get("device_id")
            if not isinstance(token, str) or not token.strip():
                raise SupporterError("SUPPORTER_REQUIRED", "Supporter activation is required.")
            if not isinstance(device_id, str) or not device_id.strip():
                raise SupporterError("SUPPORTER_REQUIRED", "Supporter activation is required.")
            return token, device_id

        if lock is not None:
            with lock:
                return read()
        return read()

    def _post(self, path, payload, *, is_canceled=None):
        check_canceled = is_canceled if callable(is_canceled) else None
        if check_canceled and check_canceled():
            raise InterruptedError("Translation canceled by user.")
        token, device_id = self._credentials()
        body = json.dumps({
            "device_id": device_id,
            "app_version": APP_VERSION,
            **payload,
        }, ensure_ascii=False).encode("utf-8")
        if len(body) > MAX_REQUEST_BYTES:
            raise SupporterError("TRANSLATION_REQUEST_TOO_LARGE", "Translation request exceeds 128 KiB.")
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": f"CapCap/{APP_VERSION}",
            "Authorization": "Bearer " + token,
        }
        request = urllib.request.Request(
            self.endpoint + path,
            data=body,
            headers=headers,
            method="POST",
        )
        lock = threading.Lock()
        active_connections = set()
        active_responses = set()
        stop_event = threading.Event()
        canceled_event = threading.Event()

        def abort_active():
            with lock:
                connections = list(active_connections)
                responses = list(active_responses)
            for response in responses:
                _abort_response(response)
            for conn in connections:
                _abort_connection(conn)

        def track_connection(conn):
            with lock:
                active_connections.add(conn)
                should_abort = canceled_event.is_set()
            if should_abort:
                _abort_connection(conn)

        watcher = None
        if check_canceled:
            def watch():
                while not stop_event.wait(0.15):
                    try:
                        if check_canceled():
                            canceled_event.set()
                            abort_active()
                            return
                    except Exception:
                        pass

            watcher = threading.Thread(target=watch, name="SupporterAI-CancelWatch", daemon=True)
            watcher.start()

        opener = urllib.request.build_opener(
            _NoRedirect,
            _TrackingHTTPHandler(track_connection),
            _TrackingHTTPSHandler(track_connection),
        )
        response = None
        try:
            if check_canceled and (canceled_event.is_set() or check_canceled()):
                canceled_event.set()
                raise InterruptedError("Translation canceled by user.")
            try:
                response = opener.open(request, timeout=REQUEST_TIMEOUT)
            except urllib.error.HTTPError as exc:
                if check_canceled and (canceled_event.is_set() or check_canceled()):
                    try:
                        exc.close()
                    except Exception:
                        pass
                    raise InterruptedError("Translation canceled by user.") from None
                try:
                    raw = exc.read(32768)
                except (OSError, ValueError, http.client.HTTPException):
                    raw = b""
                finally:
                    try:
                        exc.close()
                    except Exception:
                        pass
                raise _http_error(exc.code, raw, token) from None
            except (OSError, ValueError, UnicodeError, urllib.error.URLError, http.client.HTTPException):
                if check_canceled and (canceled_event.is_set() or check_canceled()):
                    raise InterruptedError("Translation canceled by user.") from None
                raise SupporterError(
                    "NETWORK", "Cannot connect to the CapCap AI (Supporter) translation service."
                ) from None
            with lock:
                active_responses.add(response)
            if check_canceled and (canceled_event.is_set() or check_canceled()):
                canceled_event.set()
                _abort_response(response)
                raise InterruptedError("Translation canceled by user.")
            with response:
                try:
                    raw = response.read(MAX_RESPONSE_BYTES + 1)
                except (OSError, ValueError, http.client.HTTPException):
                    if check_canceled and (canceled_event.is_set() or check_canceled()):
                        raise InterruptedError("Translation canceled by user.") from None
                    raise SupporterError(
                        "NETWORK", "Cannot read the CapCap AI (Supporter) translation response."
                    ) from None
            if check_canceled and (canceled_event.is_set() or check_canceled()):
                raise InterruptedError("Translation canceled by user.")
        finally:
            stop_event.set()
            if watcher is not None:
                watcher.join(timeout=1.0)
            with lock:
                if response is not None:
                    active_responses.discard(response)
                active_connections.clear()
        if len(raw) > MAX_RESPONSE_BYTES:
            raise SupporterError("INVALID_RESPONSE", "CapCap AI (Supporter) response is too large.")
        try:
            data = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeError):
            raise SupporterError("INVALID_RESPONSE", "Invalid CapCap AI (Supporter) response.") from None
        if not isinstance(data, dict):
            raise SupporterError("INVALID_RESPONSE", "Invalid CapCap AI (Supporter) response.")
        if data.get("ok") is not True:
            code, message, quota = _error_details(raw)
            if token and message:
                message = message.replace(token, "[redacted]")
            if not code:
                code = "INVALID_RESPONSE"
            error = SupporterError(code, message or code)
            if quota is not None:
                error.quota = quota
            raise error
        quota = _clean_quota(data.get("quota"))
        self.last_quota = quota
        return data, quota

    def get_translation_quota(self):
        _data, quota = self._post("/api/licenses/translation-quota", {})
        return quota

    def translate(self, *, source_lang, target_lang, texts, context="", style="", is_canceled=None):
        source_lang = _validate_language(source_lang, "source language")
        target_lang = _validate_language(target_lang, "target language")
        cleaned_texts = _validate_texts(texts)
        context = _validate_optional_text(context, "context")
        style = _validate_optional_text(style, "style")
        payload = {
            "source_lang": source_lang,
            "target_lang": target_lang,
            "texts": cleaned_texts,
        }
        if context:
            payload["context"] = context
        if style:
            payload["style"] = style
        data, _quota = self._post("/api/licenses/translate", payload, is_canceled=is_canceled)
        translations = data.get("translations")
        if (not isinstance(translations, list)
                or len(translations) != len(cleaned_texts)
                or any(not isinstance(item, str) or not item.strip() for item in translations)):
            raise SupporterError("INVALID_RESPONSE", "Invalid CapCap AI (Supporter) translations.")
        return translations


def get_translation_quota():
    """Return the active Supporter translation quota dict or raise SupporterError."""
    return SupporterTranslationClient(supporter_client()).get_translation_quota()


def format_supporter_error(error):
    """Turn a Supporter/provider failure into a clear, user-facing message."""
    code = getattr(error, "code", None)
    if not code:
        cause = getattr(error, "__cause__", None)
        code = getattr(cause, "code", None)
    quota = getattr(error, "quota", None)
    friendly = {
        "SUPPORTER_REQUIRED": "Supporter activation is required",
        "DEVICE_INACTIVE": "this Supporter device is inactive",
        "TRANSLATION_LIMIT": "weekly translation limit reached",
        "TRANSLATION_REQUEST_TOO_LARGE": "request exceeds 128 KiB. Shorten the prompt or saved context",
        "TRANSLATION_CONTEXT_TOO_LONG": "model context window exceeded. Shorten the prompt or saved context",
        "TRANSLATION_BUSY": "translation service is busy, try again shortly",
        "TRANSLATION_DISABLED": "subtitle translation is disabled",
        "NETWORK": "cannot connect to the translation service",
        "INVALID_RESPONSE": "invalid response from the translation service",
        "SERVICE_UNAVAILABLE": "service is temporarily unavailable",
        "INVALID_TEXTS": "invalid subtitle texts",
        "INVALID_LANGUAGE": "invalid language",
        "INVALID_REQUEST": "invalid translation request",
    }.get(code)
    if friendly:
        message = f"CapCap AI (Supporter): {friendly}"
        if code == "TRANSLATION_LIMIT" and isinstance(quota, dict) and quota.get("reset_at"):
            message += f" (resets at {quota['reset_at']})"
        return f"{message} ({code})."
    detail = str(error).strip()
    if code:
        return f"CapCap AI (Supporter): {detail or code} ({code})."
    return f"CapCap AI (Supporter): {detail or type(error).__name__}."


class SupporterTranslationProvider:
    """Orchestrator-compatible provider backed by the Supporter translation API."""

    provider_id = PROVIDER_ID
    display_name = DISPLAY_NAME
    model_name = ""
    supports_context_updates = False

    def __init__(self, supporter=None):
        self._supporter = supporter

    def is_configured(self):
        # Activation and device state are verified by the service on request so
        # the UI receives the precise SUPPORTER_REQUIRED/DEVICE_INACTIVE code.
        return True

    def _client(self):
        return SupporterTranslationClient(self._supporter or supporter_client())

    def get_translation_quota(self):
        return self._client().get_translation_quota()

    @staticmethod
    def _compose_style(style_instruction, custom_system_prompt, src_lang="", target_lang="vi"):
        style = str(style_instruction or "").strip()
        guidance = _approved_prompt_guidance(custom_system_prompt, src_lang, target_lang)
        return "\n\n".join(filter(None, (style, guidance)))

    @staticmethod
    def _compose_context(context_guidance, source_speakers, count):
        raw = str(context_guidance or "").strip()
        base = "" if raw == "__SKIP__" else raw
        speaker_lines = []
        if source_speakers:
            for index, speaker in enumerate(list(source_speakers)[:count], 1):
                label = str(speaker or "").strip()
                if label:
                    speaker_lines.append(f"{index}: {label}")
        speaker_block = ""
        if speaker_lines:
            speaker_block = "Speaker tags by cue number:\n" + "\n".join(speaker_lines)
        return "\n\n".join(filter(None, (base, speaker_block)))

    def polish_batch(
        self,
        *,
        source_texts,
        translated_texts=None,
        source_speakers=None,
        src_lang,
        target_lang,
        style_instruction="",
        custom_system_prompt="",
        context_guidance="",
        timeout=120,
        is_canceled=None,
        **batch_options,
    ):
        if translated_texts is not None:
            raise TranslationProviderError(
                "CapCap AI (Supporter) only supports subtitle translation, not rewriting or polishing."
            )
        if is_canceled and is_canceled():
            raise InterruptedError("Translation canceled by user.")
        cleaned_texts = _validate_texts(list(source_texts or []))
        _validate_language(src_lang, "source language")
        _validate_language(target_lang, "target language")
        style = self._compose_style(
            style_instruction, custom_system_prompt, src_lang=src_lang, target_lang=target_lang
        )
        context = self._compose_context(context_guidance, source_speakers, len(cleaned_texts))
        translations = self._client().translate(
            source_lang=src_lang,
            target_lang=target_lang,
            texts=cleaned_texts,
            context=context,
            style=style,
            is_canceled=is_canceled,
        )
        if is_canceled and is_canceled():
            raise InterruptedError("Translation canceled by user.")
        return translations, [], self.provider_id
