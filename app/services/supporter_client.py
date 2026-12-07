"""Single-use Supporter activation; credentials stay in Windows-protected storage."""
from __future__ import annotations

import ctypes
import json
import os
from pathlib import Path
import re
import secrets
import tempfile
import threading
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import datetime, timezone

from .usage_telemetry import APP_VERSION

DEFAULT_ENDPOINT = "https://capcap-3al.pages.dev"
ENTITLEMENTS = frozenset(("early_access", "updates", "priority_support", "feature_voting"))


class SupporterError(Exception):
    def __init__(self, code, message=""):
        self.code = code
        super().__init__(message or code)


def _dpapi(data: bytes, *, decrypt=False) -> bytes:
    if os.name != "nt":
        raise SupporterError("SECURE_STORAGE", "Windows secure storage is required.")
    from ctypes import wintypes

    class Blob(ctypes.Structure):
        _fields_ = [("size", wintypes.DWORD), ("data", ctypes.POINTER(ctypes.c_ubyte))]

    crypt = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    function = crypt.CryptUnprotectData if decrypt else crypt.CryptProtectData
    function.argtypes = [ctypes.POINTER(Blob), ctypes.c_void_p, ctypes.c_void_p,
                         ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(Blob)]
    function.restype = wintypes.BOOL
    kernel.LocalFree.argtypes = [ctypes.c_void_p]
    kernel.LocalFree.restype = ctypes.c_void_p
    buffer = ctypes.create_string_buffer(data)
    incoming = Blob(len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_ubyte)))
    outgoing = Blob()
    if not function(ctypes.byref(incoming), None, None, None, None, 1, ctypes.byref(outgoing)):
        raise SupporterError("SECURE_STORAGE", "Cannot access Windows-protected activation data.")
    try:
        return ctypes.string_at(outgoing.data, outgoing.size)
    finally:
        kernel.LocalFree(outgoing.data)


class ProtectedStore:
    def __init__(self, folder=None):
        self.folder = Path(folder or os.environ.get("CAPCAP_SUPPORTER_DIR") or
                           (Path(os.environ.get("LOCALAPPDATA", Path.home())) / "CapCap" / "supporter"))
        self.path = self.folder / "activation.bin"

    def load(self):
        if not self.path.exists():
            return {}
        try:
            raw = self.path.read_bytes()
            if len(raw) > 65536 or not raw.startswith(b"CCSP1"):
                raise ValueError("Invalid activation data")
            result = json.loads(_dpapi(raw[5:], decrypt=True).decode("utf-8"))
            if not isinstance(result, dict):
                raise ValueError("Invalid activation data")
            return result
        except SupporterError:
            raise
        except (OSError, ValueError, UnicodeError) as exc:
            raise SupporterError("SECURE_STORAGE", "Cannot read protected activation data.") from exc

    def save(self, state):
        try:
            protected = b"CCSP1" + _dpapi(json.dumps(state, ensure_ascii=False).encode("utf-8"))
            self.folder.mkdir(parents=True, exist_ok=True)
            temporary = None
            try:
                with tempfile.NamedTemporaryFile(dir=self.folder, prefix="activation-", delete=False) as handle:
                    temporary = Path(handle.name)
                    handle.write(protected)
                    handle.flush()
                    os.fsync(handle.fileno())
                temporary.replace(self.path)
            finally:
                if temporary and temporary.exists():
                    temporary.unlink()
        except SupporterError:
            raise
        except OSError as exc:
            raise SupporterError("SECURE_STORAGE", "Cannot save protected activation data.") from exc


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class SupporterClient:
    def __init__(self, endpoint=None, store=None, transport=None):
        self.endpoint = (endpoint or os.environ.get("CAPCAP_SUPPORTER_API") or DEFAULT_ENDPOINT).rstrip("/")
        parsed = urllib.parse.urlsplit(self.endpoint)
        if (parsed.username or parsed.password or parsed.query or parsed.fragment or parsed.path not in ("", "/")
                or not parsed.hostname or (parsed.scheme != "https" and not
                (parsed.scheme == "http" and parsed.hostname in ("localhost", "127.0.0.1", "::1")))):
            raise SupporterError("INVALID_ENDPOINT", "Invalid Supporter API origin.")
        self.store = store or ProtectedStore()
        self.transport = transport or self._request
        self._lock = threading.RLock()

    def _state(self):
        state = self.store.load()
        if state and state.get("endpoint") != self.endpoint:
            raise SupporterError("INVALID_ENDPOINT", "Activation belongs to a different API origin.")
        return state

    def _request(self, path, payload, token=""):
        headers = {"Content-Type": "application/json", "Accept": "application/json", "User-Agent": f"CapCap/{APP_VERSION}"}
        if token:
            headers["Authorization"] = "Bearer " + token
        request = urllib.request.Request(self.endpoint + "/api/licenses/" + path,
                                         data=json.dumps(payload).encode("utf-8"), headers=headers, method="POST")
        try:
            with urllib.request.build_opener(_NoRedirect).open(request, timeout=8) as response:
                result = json.loads(response.read(32769).decode("utf-8"))
                if not isinstance(result, dict):
                    raise ValueError("Invalid response")
                return result
        except urllib.error.HTTPError as exc:
            code = "SERVICE_UNAVAILABLE"
            try:
                data = json.loads(exc.read(32768).decode("utf-8"))
                candidate = data.get("code", "")
                if isinstance(candidate, str) and re.fullmatch(r"[A-Z_]{1,80}", candidate):
                    code = candidate
            except (ValueError, UnicodeError, AttributeError):
                pass
            raise SupporterError(code) from None
        except (OSError, ValueError, UnicodeError, urllib.error.URLError):
            raise SupporterError("NETWORK", "Cannot connect to the Supporter service.") from None

    @staticmethod
    def _clean_reply(reply, device_id):
        try:
            uuid.UUID(reply["id"])
            if reply.get("device_id") != device_id or type(reply.get("active")) is not bool:
                raise ValueError("Invalid response")
            expiry = datetime.fromisoformat(reply["expires_at"].replace("Z", "+00:00"))
            if expiry.tzinfo is None:
                raise ValueError("Timezone required")
            return {key: reply.get(key) for key in
                    ("id", "key_hint", "label", "source", "active", "status", "activated_at", "expires_at", "device_id", "server_time")} | {
                        "entitlements": [item for item in reply.get("entitlements", []) if item in ENTITLEMENTS]}
        except (KeyError, ValueError, TypeError, AttributeError):
            raise SupporterError("INVALID_RESPONSE", "Invalid activation response.") from None

    def cached_status(self):
        try:
            with self._lock:
                state = self._state()
                result = dict(state.get("status") or {})
                result["configured"] = bool(state.get("credential"))
                result["verified"] = False
                result["entitlements"] = []  # Online grants always require server verification.
                if result.get("expires_at"):
                    expiry = datetime.fromisoformat(result["expires_at"].replace("Z", "+00:00"))
                    if expiry <= datetime.now(timezone.utc):
                        result.update(active=False, status="expired", entitlements=[])
                return result
        except (SupporterError, ValueError, TypeError, AttributeError) as exc:
            return {"configured": False, "active": False, "status": "storage_error", "error_code": getattr(exc,"code","SECURE_STORAGE"), "verified": False}

    def activate(self, raw_key):
        key = raw_key.strip().upper()
        if not re.fullmatch(r"CCSP-[A-F0-9]{48}", key):
            raise SupporterError("INVALID_KEY", "Invalid Supporter key.")
        with self._lock:
            state = self._state()
            device_id = state.get("device_id") or str(uuid.uuid4())
            pending = state.get("pending") or {}
            if pending.get("key") != key:
                pending = {"key": key, "secret": secrets.token_urlsafe(32)}
            state.update(endpoint=self.endpoint, device_id=device_id, pending=pending)
            # Save BEFORE the HTTP request: even a lost response can be retried safely.
            self.store.save(state)
            reply = self._clean_reply(self.transport("activate", {"key": key, "device_id": device_id,
                "device_secret": pending["secret"], "app_version": APP_VERSION}), device_id)
            state["credential"] = f"CCDV.{reply['id']}.{pending['secret']}"
            state["status"] = reply
            state.pop("pending", None)
            self.store.save(state)
            return reply | {"configured": True, "verified": True}

    def refresh(self):
        with self._lock:
            state = self._state()
            token = state.get("credential")
            if not token:
                return {"configured": False, "active": False, "status": "unconfigured", "verified": False}
            reply = self._clean_reply(self.transport("status", {"device_id": state["device_id"], "app_version": APP_VERSION}, token), state["device_id"])
            state["status"] = reply
            self.store.save(state)
            return reply | {"configured": True, "verified": True}

    def forget(self):
        with self._lock:
            state = self._state()
            self.store.save({"endpoint": self.endpoint, "device_id": state.get("device_id") or str(uuid.uuid4())})
        return {"configured": False, "active": False, "status": "unconfigured", "verified": False}


_client = None


def supporter_client():
    global _client
    if _client is None:
        _client = SupporterClient()
    return _client
