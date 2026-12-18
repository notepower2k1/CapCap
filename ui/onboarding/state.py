from __future__ import annotations

import os
import shutil

try:
    import runtime_paths
except ImportError:
    from app import runtime_paths

ONBOARDING_COMPLETED_KEY = "onboarding/completed"
ONBOARDING_ROLE_KEY = "onboarding/role"  # "", "beginner", "experienced"
ONBOARDING_LAUNCHER_ACTIVE_KEY = "onboarding/launcher_active"
ONBOARDING_EDITOR_PENDING_KEY = "onboarding/editor_pending"


def _as_bool(value, default: bool = False) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized in {"1", "true", "yes", "on"}:
            return True
        if normalized in {"0", "false", "no", "off", ""}:
            return False
    return default


def get_onboarding_settings(settings=None):
    if settings is not None:
        return settings
    from PySide6.QtCore import QSettings

    return QSettings("CapCap", "VideoTranslatorGUI")


def get_onboarding_role(settings=None) -> str:
    store = get_onboarding_settings(settings)
    raw = str(store.value(ONBOARDING_ROLE_KEY, "") or "").strip().lower()
    if raw in {"beginner", "experienced"}:
        return raw
    return ""


def is_onboarding_completed(settings=None) -> bool:
    store = get_onboarding_settings(settings)
    return _as_bool(store.value(ONBOARDING_COMPLETED_KEY, False), False)


def should_show_welcome_onboarding(settings=None, *, has_recent_projects: bool = False) -> bool:
    store = get_onboarding_settings(settings)
    return (
        not get_onboarding_role(store)
        and not is_onboarding_completed(store)
        and not has_recent_projects
    )


def mark_experienced_user(settings=None) -> None:
    store = get_onboarding_settings(settings)
    store.setValue(ONBOARDING_ROLE_KEY, "experienced")
    store.setValue(ONBOARDING_COMPLETED_KEY, True)
    store.setValue(ONBOARDING_LAUNCHER_ACTIVE_KEY, False)
    store.setValue(ONBOARDING_EDITOR_PENDING_KEY, False)


def start_beginner_onboarding(settings=None) -> None:
    store = get_onboarding_settings(settings)
    store.setValue(ONBOARDING_ROLE_KEY, "beginner")
    store.setValue(ONBOARDING_COMPLETED_KEY, False)
    store.setValue(ONBOARDING_LAUNCHER_ACTIVE_KEY, True)


def dismiss_onboarding(settings=None, *, mark_completed: bool = True) -> None:
    store = get_onboarding_settings(settings)
    store.setValue(ONBOARDING_LAUNCHER_ACTIVE_KEY, False)
    store.setValue(ONBOARDING_EDITOR_PENDING_KEY, False)
    if mark_completed:
        store.setValue(ONBOARDING_COMPLETED_KEY, True)


def is_launcher_onboarding_active(settings=None) -> bool:
    store = get_onboarding_settings(settings)
    return _as_bool(store.value(ONBOARDING_LAUNCHER_ACTIVE_KEY, False), False)


def set_editor_onboarding_pending(pending: bool, settings=None) -> None:
    store = get_onboarding_settings(settings)
    store.setValue(ONBOARDING_EDITOR_PENDING_KEY, bool(pending))


def consume_editor_onboarding_pending(settings=None) -> bool:
    store = get_onboarding_settings(settings)
    pending = _as_bool(store.value(ONBOARDING_EDITOR_PENDING_KEY, False), False)
    if pending:
        store.setValue(ONBOARDING_EDITOR_PENDING_KEY, False)
        return True
    return False


def sample_video_asset_path() -> str:
    return runtime_paths.asset_path("sample", "sample_video.mp4")


def prepare_onboarding_sample_video(workspace_dir: str | None = None) -> str:
    src = sample_video_asset_path()
    if not src or not os.path.isfile(src):
        return ""
    base_dir = workspace_dir or runtime_paths.workspace_root()
    dest = os.path.join(base_dir, "projects", "_onboarding_sample", "sample_video.mp4")
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    if not os.path.isfile(dest) or os.path.getsize(dest) != os.path.getsize(src):
        shutil.copy2(src, dest)
    return os.path.normpath(dest)


def _safe_check(fn) -> bool:
    try:
        return bool(fn())
    except Exception:
        return False


def summarize_core_resources(service) -> dict:
    checks = (
        (
            "sensevoice",
            "SenseVoice ASR",
            lambda: service.is_resource_installed("sensevoice:model")
            and service.is_sensevoice_runtime_ready(),
        ),
        (
            "ocr",
            "RapidOCR",
            lambda: service.is_resource_installed("ocr:engine"),
        ),
        (
            "voice",
            "Default Vietnamese Voice",
            lambda: service.is_resource_installed("voice:pack"),
        ),
    )
    items: list[dict] = []
    missing_labels: list[str] = []
    for item_id, label, check_fn in checks:
        ready = _safe_check(check_fn)
        items.append({"id": item_id, "label": label, "ready": ready})
        if not ready:
            missing_labels.append(label)
    return {
        "all_ready": all(item["ready"] for item in items),
        "items": items,
        "missing_labels": missing_labels,
    }
