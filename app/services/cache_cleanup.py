"""Size- and age-based cache cleanup that strictly protects the active project."""
from __future__ import annotations

from dataclasses import dataclass, field
import os
from pathlib import Path
import shutil
import time


_PROTECTED_FILENAMES = frozenset({".gitkeep"})


def _elevenlabs_cache_name() -> str:
    try:
        from app.engines.elevenlabs_tts import CACHE_FILE_NAME
        return str(CACHE_FILE_NAME or "")
    except Exception:
        return ""


@dataclass(frozen=True)
class CacheEntry:
    path: Path
    size_bytes: int
    mtime: float
    group: str
    protected: bool = False


@dataclass(frozen=True)
class StorageItem:
    label: str
    group: str  # "project" | "cache"
    path: Path
    size_bytes: int
    protected: bool = False


def scan_storage_breakdown(
    workspace_root: str | Path,
    *,
    active_project_id: str = "",
) -> list[StorageItem]:
    """Return existing projects and cache buckets sorted largest-first (read-only)."""
    root = Path(workspace_root).resolve()
    active_id = str(active_project_id or "").strip()
    items: list[StorageItem] = []

    projects_dir = root / "projects"
    if projects_dir.is_dir():
        try:
            proj_resolved = projects_dir.resolve()
            if proj_resolved.is_relative_to(root):
                for child in projects_dir.iterdir():
                    if child.name in _PROTECTED_FILENAMES or child.is_symlink():
                        continue
                    try:
                        if not child.resolve().is_relative_to(proj_resolved):
                            continue
                        size, _mtime = _entry_stats(child)
                    except OSError:
                        continue
                    is_active = bool(active_id and child.name == active_id)
                    items.append(
                        StorageItem(
                            label=child.name,
                            group="project",
                            path=child,
                            size_bytes=size,
                            protected=is_active,
                        )
                    )
        except OSError:
            pass

    cache_entries = scan_cache_entries(root, active_project_id=active_id)
    bucket_sizes: dict[tuple[str, bool], tuple[int, Path]] = {}
    temp_dir = root / "temp"
    for entry in cache_entries:
        if entry.group == "projects":
            key = (f"temp/projects/{entry.path.name}", entry.protected)
            target_path = entry.path
        elif entry.group in {"launcher_thumbs", "timeline_thumbnails", "timeline_visuals", "voices"}:
            key = (f"temp/{entry.group}", entry.protected)
            target_path = temp_dir / entry.group if entry.group != "voices" else entry.path
        else:
            key = (f"temp/{entry.path.name}", entry.protected)
            target_path = entry.path
        prev_size, _prev_path = bucket_sizes.get(key, (0, target_path))
        bucket_sizes[key] = (prev_size + entry.size_bytes, target_path)

    for (label, protected), (size, target_path) in bucket_sizes.items():
        if size <= 0:
            continue
        items.append(
            StorageItem(
                label=label,
                group="cache",
                path=target_path,
                size_bytes=size,
                protected=protected,
            )
        )

    items.sort(key=lambda item: (-item.size_bytes, item.group, item.label.lower()))
    return items


@dataclass
class CacheCleanupReport:
    total_bytes_before: int = 0
    protected_bytes: int = 0
    removed_bytes: int = 0
    remaining_bytes: int = 0
    removed_paths: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)


def _entry_stats(path: Path) -> tuple[int, float]:
    if path.is_file():
        st = path.stat()
        return int(st.st_size), float(st.st_mtime)
    total = 0
    latest = float(path.stat().st_mtime)
    for root, _dirs, files in os.walk(path):
        for fname in files:
            fpath = Path(root) / fname
            try:
                if fpath.is_symlink():
                    continue
                st = fpath.stat()
                total += int(st.st_size)
                if st.st_mtime > latest:
                    latest = float(st.st_mtime)
            except OSError:
                continue
    return total, latest


def scan_cache_entries(workspace_root: str | Path, *, active_project_id: str = "") -> list[CacheEntry]:
    """Scan ``workspace_root/temp`` safely without following symlinks outside it."""
    root = Path(workspace_root).resolve()
    temp_dir = root / "temp"
    if not temp_dir.exists():
        return []
    try:
        temp_resolved = temp_dir.resolve()
        if not temp_resolved.is_relative_to(root):
            return []
    except OSError:
        return []

    active_id = str(active_project_id or "").strip()
    keep_voice_cache = _elevenlabs_cache_name()
    entries: list[CacheEntry] = []

    def _add(target: Path, group: str, protected: bool) -> None:
        try:
            if target.is_symlink():
                return
            resolved = target.resolve()
            if not resolved.is_relative_to(temp_resolved):
                return
            size, mtime = _entry_stats(target)
        except OSError:
            return
        entries.append(CacheEntry(path=target, size_bytes=size, mtime=mtime, group=group, protected=protected))

    for child in sorted(temp_dir.iterdir(), key=lambda p: p.name):
        if child.name in _PROTECTED_FILENAMES:
            continue
        if child.name == keep_voice_cache and keep_voice_cache:
            _add(child, "voices", protected=True)
            continue
        if child.is_file() and child.suffix.lower() == ".log":
            continue
        if child.is_dir() and child.name == "projects":
            for proj_dir in sorted(child.iterdir(), key=lambda p: p.name):
                is_active = bool(active_id and proj_dir.name == active_id)
                _add(proj_dir, "projects", protected=is_active)
            continue
        if child.is_dir() and child.name in {"launcher_thumbs", "timeline_thumbnails", "timeline_visuals"}:
            for item in sorted(child.iterdir(), key=lambda p: p.name):
                if item.name in _PROTECTED_FILENAMES:
                    continue
                _add(item, child.name, protected=False)
            continue
        is_active_root = bool(active_id and child.name == active_id)
        _add(child, "temp", protected=is_active_root)

    return entries


def _remove_entry(entry: CacheEntry, temp_resolved: Path) -> None:
    resolved = entry.path.resolve()
    if not resolved.is_relative_to(temp_resolved):
        raise PermissionError(f"Refusing to delete outside temp: {entry.path}")
    if entry.path.is_dir():
        shutil.rmtree(entry.path)
    else:
        entry.path.unlink(missing_ok=True)


def cleanup_cache(
    workspace_root: str | Path,
    *,
    active_project_id: str = "",
    max_size_mb: float = 500.0,
    max_age_days: float = 14.0,
    dry_run: bool = False,
    now_ts: float | None = None,
) -> CacheCleanupReport:
    """Remove expired and over-budget cache entries while preserving active project data."""
    root = Path(workspace_root).resolve()
    temp_dir = root / "temp"
    entries = scan_cache_entries(root, active_project_id=active_project_id)
    report = CacheCleanupReport(
        total_bytes_before=sum(e.size_bytes for e in entries),
        protected_bytes=sum(e.size_bytes for e in entries if e.protected),
    )
    if not entries:
        return report

    now = float(time.time() if now_ts is None else now_ts)
    age_cutoff = (now - max(0.0, float(max_age_days)) * 86400.0) if float(max_age_days) > 0 else None
    max_bytes = int(max(0.0, float(max_size_mb)) * 1024 * 1024)

    removable = sorted((e for e in entries if not e.protected), key=lambda e: e.mtime)
    to_remove: list[CacheEntry] = []
    kept_bytes = report.total_bytes_before

    if age_cutoff is not None:
        still_kept: list[CacheEntry] = []
        for entry in removable:
            if entry.mtime < age_cutoff:
                to_remove.append(entry)
                kept_bytes -= entry.size_bytes
            else:
                still_kept.append(entry)
        removable = still_kept

    if max_bytes >= 0 and kept_bytes > max_bytes:
        for entry in removable:
            if kept_bytes <= max_bytes:
                break
            to_remove.append(entry)
            kept_bytes -= entry.size_bytes

    if dry_run:
        report.removed_bytes = sum(e.size_bytes for e in to_remove)
        report.removed_paths = [str(e.path) for e in to_remove]
        report.remaining_bytes = max(0, report.total_bytes_before - report.removed_bytes)
        return report

    temp_resolved = temp_dir.resolve()
    removed_total = 0
    for entry in to_remove:
        try:
            _remove_entry(entry, temp_resolved)
            removed_total += entry.size_bytes
            report.removed_paths.append(str(entry.path))
        except OSError as exc:
            report.errors.append(f"{entry.path}: {exc}")

    report.removed_bytes = removed_total
    report.remaining_bytes = max(0, report.total_bytes_before - removed_total)
    return report
