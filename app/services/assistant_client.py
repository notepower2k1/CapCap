"""Blocking streaming client for the CapCap supporter assistant."""
from __future__ import annotations

import http.client
import json
import re
import socket
import threading
import time
import urllib.error
import urllib.request

from .supporter_client import SupporterClient, SupporterError, _NoRedirect
from .usage_telemetry import APP_VERSION

MAX_QUESTION_CHARS = 500
MAX_HISTORY_ITEMS = 3
MAX_HISTORY_ANSWER_CHARS = 4000
MAX_HELP_IDS = 5
MAX_HELP_ID_CHARS = 200
MAX_LINE_BYTES = 65536
MAX_STREAM_BYTES = 1024 * 1024
MAX_ANSWER_CHARS = 4000
SERVER_DEADLINE_SECONDS = 25.0
REQUEST_TIMEOUT = SERVER_DEADLINE_SECONDS
STREAM_DEADLINE_SECONDS = 30.0

_CODE_RE = re.compile(r"[A-Z_]{1,80}\Z")


def search_help_ids(question, lang, limit=5):
    """Load the help-catalog search lazily so the client has no UI import cost."""
    from ui.help.assistant_search import search_help_ids as _search
    return _search(question, lang, limit=limit)


def _valid_code(value):
    return isinstance(value, str) and bool(_CODE_RE.fullmatch(value))


def _clean_help_id(value, *, strict):
    if not isinstance(value, str):
        if strict:
            raise SupporterError("INVALID_HELP_IDS", "Invalid help IDs.")
        return None
    value = value.strip()
    if not value or len(value) > MAX_HELP_ID_CHARS:
        if strict:
            raise SupporterError("INVALID_HELP_IDS", "Invalid help IDs.")
        return None
    return value


def _normalize_help_ids(value, *, strict):
    if value is None:
        return []
    if isinstance(value, (str, bytes)) or not isinstance(value, (list, tuple)):
        if strict:
            raise SupporterError("INVALID_HELP_IDS", "Invalid help IDs.")
        return []
    result = []
    for item in value:
        cleaned = _clean_help_id(item, strict=strict)
        if cleaned is not None and cleaned not in result:
            result.append(cleaned)
    return result


def _clean_history(history):
    if history is None:
        return []
    if isinstance(history, (str, bytes)) or not isinstance(history, (list, tuple)):
        raise SupporterError("INVALID_HISTORY", "Invalid assistant history.")
    result = []
    for item in list(history)[-MAX_HISTORY_ITEMS:]:
        if not isinstance(item, dict):
            raise SupporterError("INVALID_HISTORY", "Invalid assistant history.")
        question = item.get("question")
        answer = item.get("answer")
        if not isinstance(question, str) or not isinstance(answer, str):
            raise SupporterError("INVALID_HISTORY", "Invalid assistant history.")
        if len(question) > MAX_QUESTION_CHARS or len(answer) > MAX_HISTORY_ANSWER_CHARS:
            raise SupporterError("INVALID_HISTORY", "Assistant history is too long.")
        result.append({"question": question, "answer": answer})
    return result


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


class AssistantClient:
    def __init__(self, supporter_client):
        self.supporter = supporter_client
        # Reuse the Supporter endpoint validation rules (HTTPS, or localhost HTTP).
        validated = SupporterClient(endpoint=getattr(supporter_client, "endpoint", None))
        self.endpoint = validated.endpoint
        self._lock = threading.Lock()
        self._cancel_gen = 0
        self._active_connections = set()
        self._active_responses = set()

    def _is_canceled(self, gen):
        if gen is None:
            return False
        with self._lock:
            return self._cancel_gen != gen

    def cancel(self):
        with self._lock:
            self._cancel_gen += 1
            connections = list(self._active_connections)
            responses = list(self._active_responses)
        for response in responses:
            _abort_response(response)
        for conn in connections:
            _abort_connection(conn)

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

    def _payload(self, question, lang, help_ids, history):
        if not isinstance(question, str) or not question.strip() or len(question) > MAX_QUESTION_CHARS:
            raise SupporterError("INVALID_QUESTION", "Question is empty or too long.")
        if not isinstance(lang, str) or lang not in ("vi", "en"):
            raise SupporterError("INVALID_LANG", "Unsupported assistant language.")

        cleaned_history = _clean_history(history)
        provided = _normalize_help_ids(help_ids, strict=True)
        combined = list(provided)
        if not combined:
            def search(text):
                if not isinstance(text, str) or not text.strip():
                    return []
                try:
                    return _normalize_help_ids(search_help_ids(text, lang, limit=MAX_HELP_IDS), strict=False)
                except Exception:
                    return []

            combined = search(question)
            if not combined and cleaned_history:
                combined = search(cleaned_history[-1]["question"])
        combined = combined[:MAX_HELP_IDS]
        return {
            "question": question,
            "lang": lang,
            "help_ids": combined,
            "history": cleaned_history,
        }

    @staticmethod
    def _error_from_body(raw):
        try:
            data = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeError, AttributeError):
            return None
        if not isinstance(data, dict):
            return None
        for key in ("code", "error"):
            candidate = data.get(key)
            if _valid_code(candidate):
                return candidate
        return None

    @staticmethod
    def _event_code(value):
        if _valid_code(value):
            return value
        raise SupporterError("INVALID_RESPONSE", "Invalid assistant response.")

    @staticmethod
    def _terminal(event, answer):
        remaining = event.get("remaining_today")
        limit = event.get("daily_limit")
        help_ids = event.get("help_ids")
        if type(remaining) is not int or type(limit) is not int or remaining < 0 or limit < 0:
            raise SupporterError("INVALID_RESPONSE", "Invalid assistant response.")
        if not isinstance(help_ids, list):
            raise SupporterError("INVALID_RESPONSE", "Invalid assistant response.")
        cleaned = []
        for item in help_ids:
            value = _clean_help_id(item, strict=False)
            if value is None:
                raise SupporterError("INVALID_RESPONSE", "Invalid assistant response.")
            cleaned.append(value)
        return {
            "remaining_today": remaining,
            "daily_limit": limit,
            "help_ids": cleaned,
            "answer": answer,
        }

    @staticmethod
    def _set_read_timeout(response, timeout):
        try:
            sock = response.fp.raw._sock
            sock.settimeout(max(0.05, timeout))
        except Exception:
            pass

    def _read_stream(self, response, on_delta, *, cancel_gen=None):
        chunks = []
        answer_length = 0
        total_bytes = 0
        deadline = time.monotonic() + STREAM_DEADLINE_SECONDS
        while True:
            if self._is_canceled(cancel_gen):
                raise SupporterError("CANCELED", "Assistant request canceled.")
            remaining_time = deadline - time.monotonic()
            if remaining_time <= 0:
                raise SupporterError("NETWORK", "Assistant response timed out.")
            self._set_read_timeout(response, min(REQUEST_TIMEOUT, remaining_time))
            try:
                raw_line = response.readline(MAX_LINE_BYTES + 1)
            except (OSError, http.client.HTTPException, ValueError):
                if self._is_canceled(cancel_gen):
                    raise SupporterError("CANCELED", "Assistant request canceled.") from None
                raise SupporterError("NETWORK", "Cannot read assistant response.") from None
            if self._is_canceled(cancel_gen):
                raise SupporterError("CANCELED", "Assistant request canceled.")
            if not raw_line:
                break
            total_bytes += len(raw_line)
            if len(raw_line) > MAX_LINE_BYTES or total_bytes > MAX_STREAM_BYTES:
                raise SupporterError("INVALID_RESPONSE", "Assistant response too large.")
            try:
                line = raw_line.decode("utf-8").strip()
            except UnicodeError:
                raise SupporterError("INVALID_RESPONSE", "Invalid assistant response.") from None
            if not line:
                continue
            try:
                event = json.loads(line)
            except ValueError:
                raise SupporterError("INVALID_RESPONSE", "Invalid assistant response.") from None
            if not isinstance(event, dict):
                raise SupporterError("INVALID_RESPONSE", "Invalid assistant response.")
            if "error" in event:
                raise SupporterError(self._event_code(event.get("error")))
            if "code" in event and "delta" not in event and "done" not in event:
                raise SupporterError(self._event_code(event.get("code")))
            if "delta" in event:
                delta = event.get("delta")
                if not isinstance(delta, str):
                    raise SupporterError("INVALID_RESPONSE", "Invalid assistant response.")
                answer_length += len(delta)
                if answer_length > MAX_ANSWER_CHARS:
                    raise SupporterError("INVALID_RESPONSE", "Assistant response too large.")
                chunks.append(delta)
                if on_delta is not None:
                    on_delta(delta)
            if event.get("done") is True:
                answer = "".join(chunks)
                if not answer.strip():
                    raise SupporterError("INVALID_RESPONSE", "Assistant returned an empty answer.")
                return self._terminal(event, answer)
        raise SupporterError("INVALID_RESPONSE", "Assistant response ended before completion.")

    def ask(self, question, lang, help_ids, history, on_delta):
        with self._lock:
            gen = self._cancel_gen
        if on_delta is not None and not callable(on_delta):
            raise SupporterError("INVALID_CALLBACK", "Invalid response callback.")
        payload = self._payload(question, lang, help_ids, history)
        token, device_id = self._credentials()
        if self._is_canceled(gen):
            raise SupporterError("CANCELED", "Assistant request canceled.")
        body = json.dumps({
            "device_id": device_id,
            "app_version": APP_VERSION,
            **payload,
        }, ensure_ascii=False).encode("utf-8")
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/x-ndjson, application/json",
            "User-Agent": f"CapCap/{APP_VERSION}",
            "Authorization": "Bearer " + token,
        }
        request = urllib.request.Request(
            self.endpoint + "/api/licenses/assistant",
            data=body,
            headers=headers,
            method="POST",
        )
        local_conns = []

        def track_connection(conn):
            canceled = False
            with self._lock:
                local_conns.append(conn)
                self._active_connections.add(conn)
                canceled = self._cancel_gen != gen
            if canceled:
                _abort_connection(conn)

        opener = urllib.request.build_opener(
            _NoRedirect,
            _TrackingHTTPHandler(track_connection),
            _TrackingHTTPSHandler(track_connection),
        )
        response = None
        try:
            try:
                response = opener.open(request, timeout=REQUEST_TIMEOUT)
            except urllib.error.HTTPError as exc:
                if self._is_canceled(gen):
                    try:
                        exc.close()
                    except Exception:
                        pass
                    raise SupporterError("CANCELED", "Assistant request canceled.") from None
                try:
                    raw = exc.read(32768)
                except (OSError, ValueError, http.client.HTTPException):
                    raw = b""
                finally:
                    try:
                        exc.close()
                    except Exception:
                        pass
                code = self._error_from_body(raw) or "SERVICE_UNAVAILABLE"
                raise SupporterError(code) from None
            except (OSError, ValueError, UnicodeError, urllib.error.URLError, http.client.HTTPException):
                if self._is_canceled(gen):
                    raise SupporterError("CANCELED", "Assistant request canceled.") from None
                raise SupporterError("NETWORK", "Cannot connect to the assistant service.") from None

            with self._lock:
                self._active_responses.add(response)
            if self._is_canceled(gen):
                _abort_response(response)
                raise SupporterError("CANCELED", "Assistant request canceled.")
            with response:
                return self._read_stream(response, on_delta, cancel_gen=gen)
        finally:
            with self._lock:
                if response is not None:
                    self._active_responses.discard(response)
                for conn in local_conns:
                    self._active_connections.discard(conn)
