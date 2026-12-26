"""Asynchronous Supporter subtitle-translation quota status helpers.

The Supporter translation provider is only used for subtitle translation.  The
quota lookup is always performed off the GUI thread and results from an older
selection are ignored so switching providers cannot leave stale guidance behind.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import importlib
import sys
import threading

from PySide6.QtCore import QObject, Signal

try:
    from i18n import t
except ImportError:  # pragma: no cover - package import fallback
    from ui.i18n import t


SUPPORTER_AI_PROVIDER_ID = "supporter_ai"
SUPPORTER_AI_DISPLAY_NAME = "CapCap AI (Supporter)"
VIETNAM_TZ = timezone(timedelta(hours=7))

INACTIVE_CODES = frozenset(
    {
        "SUPPORTER_REQUIRED",
        "DEVICE_INACTIVE",
        "INVALID_DEVICE_SESSION",
        "DEVICE_MISMATCH",
        "INVALID_KEY",
        "KEY_UNAVAILABLE",
        "KEY_ALREADY_ACTIVATED",
        "INVALID_ENDPOINT",
        "SECURE_STORAGE",
    }
)

_TONES = {
    "muted": "#94a3b8",
    "ok": "#34d399",
    "warn": "#fbbf24",
    "error": "#f87171",
}


def _quota_getter():
    """Resolve get_translation_quota, honoring patches on either import alias."""
    module_names = (
        "translation.providers.supporter_ai",
        "app.translation.providers.supporter_ai",
    )
    loaded = []
    for name in module_names:
        module = sys.modules.get(name)
        if module is not None:
            loaded.append(module)
    if not loaded:
        last_error = None
        for name in module_names:
            try:
                loaded.append(importlib.import_module(name))
                break
            except ImportError as exc:
                last_error = exc
        if not loaded:
            raise last_error or ImportError("Supporter translation provider is unavailable.")
    provider_modules = set(module_names)
    for module in loaded:
        getter = getattr(module, "get_translation_quota", None)
        if getter is None:
            continue
        getter_module = str(getattr(getter, "__module__", "") or "")
        if getter_module and getter_module not in provider_modules and getter_module != getattr(module, "__name__", ""):
            return getter
        if hasattr(getter, "mock_calls"):
            return getter
    for module in loaded:
        getter = getattr(module, "get_translation_quota", None)
        if getter is not None:
            return getter
    raise ImportError("Supporter translation provider is unavailable.")


def _coerce_nonnegative_int(value):
    if value is None or isinstance(value, bool):
        return None
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    return number if number >= 0 else None


def format_reset_time(value):
    """Format an ISO reset timestamp in the weekly quota timezone (UTC+7)."""
    if not isinstance(value, str) or not value.strip():
        return ""
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return ""
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    try:
        localized = parsed.astimezone(VIETNAM_TZ)
    except (OverflowError, ValueError):
        return ""
    return localized.strftime("%d/%m/%Y %H:%M")


def _quota_numbers(quota):
    """Return (remaining, limit, used), clamping lowered/over-limit quotas to 0."""
    limit = _coerce_nonnegative_int(quota.get("limit"))
    used = _coerce_nonnegative_int(quota.get("used"))
    raw_remaining = quota.get("remaining")
    remaining = None
    if raw_remaining is not None and not isinstance(raw_remaining, bool):
        try:
            remaining = max(0, int(raw_remaining))
        except (TypeError, ValueError):
            remaining = None
    if limit is not None and used is not None:
        remaining = max(0, limit - used)
    return remaining, limit, used


def _quota_line(quota):
    if not isinstance(quota, dict):
        return ""
    remaining, limit, _used = _quota_numbers(quota)
    if remaining is None:
        return ""
    if limit is not None:
        parts = [t("Remaining: {remaining} / {limit} characters", remaining=remaining, limit=limit)]
    else:
        parts = [t("Remaining: {remaining} characters", remaining=remaining)]
    reset = format_reset_time(quota.get("reset_at"))
    if reset:
        parts.append(t("Next reset: {time} (UTC+7)", time=reset))
    return " · ".join(parts)


def quota_error_text(code, quota=None):
    """Return localized guidance for a quota/translation error code."""
    normalized = str(code or "").strip().upper()
    line = _quota_line(quota) if isinstance(quota, dict) else ""
    if normalized == "TRANSLATION_DISABLED":
        message = t(
            "CapCap AI subtitle translation is currently disabled. "
            "Select another provider or try again later."
        )
    elif normalized in INACTIVE_CODES:
        message = t(
            "Your Supporter key is inactive or could not be verified. "
            "Open Supporter to activate or refresh your key."
        )
    elif normalized == "NETWORK":
        message = t(
            "Cannot check the Supporter translation quota. "
            "Check your internet connection and try again."
        )
    elif normalized == "TRANSLATION_LIMIT":
        message = t(
            "The weekly CapCap AI translation limit has been reached. "
            "Wait for the next reset or choose another provider."
        )
    elif normalized == "TRANSLATION_BUSY":
        message = t(
            "CapCap AI translation is busy right now. Please try again in a moment."
        )
    else:
        message = t(
            "CapCap AI translation is unavailable right now. Please try again later."
        )
    return f"{line}\n{message}" if line else message


def quota_success_text(quota):
    """Return localized text for a quota dict, including disabled guidance."""
    if not isinstance(quota, dict):
        return "", "error"
    line = _quota_line(quota)
    enabled = quota.get("enabled")
    if enabled is False:
        disabled = t(
            "CapCap AI subtitle translation is currently disabled. "
            "Select another provider or try again later."
        )
        return (f"{line}\n{disabled}" if line else disabled), "warn"
    if not line:
        return quota_error_text("INVALID_RESPONSE"), "error"
    remaining, _limit, _used = _quota_numbers(quota)
    tone = "warn" if remaining == 0 else "ok"
    return line, tone


class SupporterQuotaMonitor(QObject):
    """Fetch and display Supporter translation quota without blocking Qt."""

    _finished = Signal(int, object)

    def __init__(self, label, parent=None):
        super().__init__(parent)
        self.label = label
        self._token = 0
        self._closed = False
        self._finished.connect(self._apply)
        try:
            self.label.setWordWrap(True)
        except AttributeError:
            pass
        self.set_message("", "muted")

    def set_message(self, message, tone="muted"):
        text_value = str(message or "")
        try:
            self.label.setText(text_value)
            color = _TONES.get(tone, _TONES["muted"])
            self.label.setStyleSheet(f"color: {color}; font-size: 11px;")
            self.label.setVisible(bool(text_value))
        except RuntimeError:
            pass

    def show_idle(self):
        self._token += 1
        self.set_message("", "muted")

    def refresh(self):
        if self._closed:
            return
        self._token += 1
        token = self._token
        self.set_message(t("Checking Supporter translation quota…"), "muted")

        def worker():
            result = {"quota": None, "code": "", "error": ""}
            try:
                get_translation_quota = _quota_getter()
                quota = get_translation_quota()
                if isinstance(quota, dict) and isinstance(quota.get("quota"), dict):
                    quota = quota.get("quota")
                result["quota"] = quota
            except Exception as exc:
                result["code"] = str(getattr(exc, "code", "") or "").strip().upper()
                result["quota"] = getattr(exc, "quota", None)
                result["error"] = str(exc)
            try:
                self._finished.emit(token, result)
            except RuntimeError:
                pass

        threading.Thread(
            target=worker,
            name="CapCap-SupporterTranslationQuota",
            daemon=True,
        ).start()

    def shutdown(self):
        self._closed = True
        self._token += 1

    def _apply(self, token, result):
        if self._closed or token != self._token:
            return
        result = result if isinstance(result, dict) else {}
        code = str(result.get("code") or "").strip().upper()
        quota = result.get("quota")
        if code:
            self.set_message(quota_error_text(code, quota if isinstance(quota, dict) else None), "warn")
            return
        message, tone = quota_success_text(quota)
        self.set_message(message, tone)
