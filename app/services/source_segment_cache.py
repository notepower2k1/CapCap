"""Bounded, project-local, cross-process-safe reusable cache for V1/A1 segments."""
from __future__ import annotations

from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import time
from uuid import uuid4

if os.name == "nt":
    import msvcrt
else:
    import fcntl


SEGMENT_CACHE_VERSION = 1
DEFAULT_SEGMENT_CACHE_DIRNAME = "segments"
DEFAULT_MAX_BYTES = 512 * 1024 * 1024  # 512 MiB
DEFAULT_MAX_ENTRIES = 256
DEFAULT_STALE_TMP_SECONDS = 3600.0
DEFAULT_LOCK_TIMEOUT = 0.2

_ALLOWED_KINDS = frozenset({"video", "audio"})
_ALLOWED_SUFFIXES = frozenset({".mp4", ".wav"})
_LOCK_FILENAME = ".cache.lock"
_MANAGED_RE = re.compile(r"^seg_(video|audio)_[0-9a-f]{24}\.(mp4|wav)$")
_STALE_TMP_RE = re.compile(r"^\.seg_(video|audio)_[0-9a-f]{24}\.\d+\.[0-9a-f]{32}\.tmp\.(mp4|wav)$")


def _norm_float(value: float, fmt: str) -> str:
    num = float(value)
    if num == 0.0:
        num = 0.0  # Collapse -0.0 into 0.0.
    return format(num, fmt)


def build_segment_key(
    track: str,
    codec_version: str,
    source_signature: tuple | list,
    source_start: float | None,
    speed: float,
    count: int,
    settings: tuple | list,
) -> list:
    """Return a canonical JSON-serializable key excluding destination timeline time."""
    if source_start is None:
        origin: str | list[str] = "gap"
        speed_key = "gap"
    else:
        origin = ["src", _norm_float(source_start, ".9f")]
        speed_key = _norm_float(speed, ".12g")
    return [
        SEGMENT_CACHE_VERSION,
        str(track),
        str(codec_version),
        list(source_signature),
        origin,
        speed_key,
        int(count),
        _to_jsonable(settings),
    ]


def _to_jsonable(value):
    if isinstance(value, (list, tuple)):
        return [_to_jsonable(item) for item in value]
    if isinstance(value, dict):
        return {str(k): _to_jsonable(v) for k, v in sorted(value.items())}
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    return str(value)


def _digest_key(key) -> str:
    payload = json.dumps(key, separators=(",", ":"), ensure_ascii=True).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()[:24]


def _touch_mtime(path: Path, now_ns: int | None = None) -> None:
    try:
        stamp = time.time_ns() if now_ns is None else int(now_ns)
        os.utime(path, ns=(stamp, stamp))
    except OSError:
        pass


class SourceSegmentCache:
    """Manage reusable encoded segments inside ``<cache_dir>/segments``.

    All cache operations degrade gracefully on I/O, locking, or permission
    errors so cache failures never break rendering or touch unrelated files.
    """

    def __init__(
        self,
        cache_dir: str | Path,
        *,
        max_bytes: int = DEFAULT_MAX_BYTES,
        max_entries: int = DEFAULT_MAX_ENTRIES,
        stale_tmp_seconds: float = DEFAULT_STALE_TMP_SECONDS,
        lock_timeout: float = DEFAULT_LOCK_TIMEOUT,
    ) -> None:
        self.base_dir = Path(cache_dir)
        self.root = self.base_dir / DEFAULT_SEGMENT_CACHE_DIRNAME
        self.max_bytes = max(0, int(max_bytes))
        self.max_entries = max(0, int(max_entries))
        self.stale_tmp_seconds = max(0.0, float(stale_tmp_seconds))
        self.lock_timeout = max(0.0, float(lock_timeout))

    def entry_path(self, kind: str, suffix: str, key) -> Path:
        if kind not in _ALLOWED_KINDS:
            raise ValueError(f"Unsupported segment kind: {kind}")
        if suffix not in _ALLOWED_SUFFIXES:
            raise ValueError(f"Unsupported segment suffix: {suffix}")
        digest = _digest_key(key)
        return self.root / f"seg_{kind}_{digest}{suffix}"

    def _ensure_safe_root(self) -> Path | None:
        try:
            if self.base_dir.is_symlink() or self.root.is_symlink():
                return None
            self.root.mkdir(parents=True, exist_ok=True)
            base_resolved = self.base_dir.resolve()
            root_resolved = self.root.resolve()
            if not root_resolved.is_relative_to(base_resolved):
                return None
            return root_resolved
        except OSError:
            return None

    @staticmethod
    def _is_safe_file(path: Path, root_resolved: Path) -> bool:
        try:
            if path.is_symlink() or not path.is_file():
                return False
            return path.resolve().is_relative_to(root_resolved)
        except OSError:
            return False

    @contextmanager
    def _lock(self):
        root_resolved = self._ensure_safe_root()
        fd: int | None = None
        locked = False
        if root_resolved is not None:
            lock_path = self.root / _LOCK_FILENAME
            try:
                if not lock_path.is_symlink():
                    fd = os.open(str(lock_path), os.O_CREAT | os.O_RDWR)
                    if os.name == "nt" and os.fstat(fd).st_size == 0:
                        os.write(fd, b"\0")
                    deadline = time.monotonic() + self.lock_timeout
                    while True:
                        try:
                            if os.name == "nt":
                                os.lseek(fd, 0, os.SEEK_SET)
                                msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                            else:
                                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                            locked = True
                            break
                        except OSError:
                            if time.monotonic() >= deadline:
                                break
                            time.sleep(0.01)
            except OSError:
                if fd is not None:
                    try:
                        os.close(fd)
                    except OSError:
                        pass
                    fd = None
        try:
            yield root_resolved if locked else None
        finally:
            if fd is not None:
                if locked:
                    try:
                        if os.name == "nt":
                            os.lseek(fd, 0, os.SEEK_SET)
                            msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
                        else:
                            fcntl.flock(fd, fcntl.LOCK_UN)
                    except OSError:
                        pass
                try:
                    os.close(fd)
                except OSError:
                    pass

    def materialize(self, kind: str, suffix: str, key, target: Path) -> bool:
        """Link (or copy as fallback) a cached segment to ``target``.

        Returns True on cache hit, False on miss or any cache error.
        """
        target = Path(target)
        try:
            cached = self.entry_path(kind, suffix, key)
        except ValueError:
            return False
        with self._lock() as root_resolved:
            if root_resolved is None:
                return False
            if not self._is_safe_file(cached, root_resolved):
                return False
            try:
                size = cached.stat().st_size
            except OSError:
                return False
            if size <= 0:
                try:
                    cached.unlink(missing_ok=True)
                except OSError:
                    pass
                return False
            try:
                target.unlink(missing_ok=True)
            except OSError:
                pass
            try:
                os.link(cached, target)
            except OSError:
                try:
                    shutil.copy2(cached, target)
                except OSError:
                    try:
                        target.unlink(missing_ok=True)
                    except OSError:
                        pass
                    return False
            _touch_mtime(cached)
            return True

    def store(self, kind: str, suffix: str, key, source: Path) -> bool:
        """Publish an encoded segment file into the cache, preferring hardlink."""
        if self.max_bytes <= 0 or self.max_entries <= 0:
            return False
        source = Path(source)
        try:
            stat = source.stat()
            if not source.is_file() or source.is_symlink() or stat.st_size <= 0 or stat.st_size > self.max_bytes:
                return False
            cached = self.entry_path(kind, suffix, key)
        except (OSError, ValueError):
            return False

        needs_copy_fallback = False
        with self._lock() as root_resolved:
            if root_resolved is None:
                return False
            try:
                if not cached.resolve().is_relative_to(root_resolved):
                    return False
            except OSError:
                return False
            if cached.is_symlink():
                return False
            if cached.is_file():
                try:
                    if cached.stat().st_size > 0:
                        _touch_mtime(cached)
                        return True
                    cached.unlink(missing_ok=True)
                except OSError:
                    return False

            try:
                os.link(source, cached)
                _touch_mtime(cached)
                return True
            except FileExistsError:
                if self._is_safe_file(cached, root_resolved):
                    _touch_mtime(cached)
                    return True
                return False
            except OSError:
                needs_copy_fallback = True

        if not needs_copy_fallback:
            return False

        # Cross-volume or hardlink-unsupported fallback: copy outside the lock,
        # then publish under the lock.
        digest = _digest_key(key)
        tmp = self.root / f".seg_{kind}_{digest}.{os.getpid()}.{uuid4().hex}.tmp{suffix}"
        try:
            try:
                shutil.copyfile(source, tmp)
            except OSError:
                return False
            with self._lock() as root_resolved:
                if root_resolved is None:
                    return False
                try:
                    os.link(tmp, cached)
                except FileExistsError:
                    pass
                except OSError:
                    try:
                        os.replace(tmp, cached)
                    except OSError:
                        return False
                if self._is_safe_file(cached, root_resolved):
                    _touch_mtime(cached)
                    return True
                return False
        finally:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass

    def prune(self, *, now: float | None = None) -> int:
        """Remove stale temp files and LRU-evict managed segments to enforce bounds."""
        removed = 0
        current_time = time.time() if now is None else float(now)

        with self._lock() as root_resolved:
            if root_resolved is None:
                return 0
            entries: list[tuple[int, str, Path, int]] = []
            total_bytes = 0
            try:
                children = list(self.root.iterdir())
            except OSError:
                return 0

            for child in children:
                name = child.name
                if name == _LOCK_FILENAME:
                    continue
                if _STALE_TMP_RE.match(name):
                    if not self._is_safe_file(child, root_resolved):
                        continue
                    try:
                        if current_time - child.stat().st_mtime >= self.stale_tmp_seconds:
                            child.unlink(missing_ok=True)
                            removed += 1
                    except OSError:
                        continue
                    continue
                if not _MANAGED_RE.match(name):
                    continue
                if not self._is_safe_file(child, root_resolved):
                    continue
                try:
                    stat = child.stat()
                except OSError:
                    continue
                entries.append((stat.st_mtime_ns, name, child, stat.st_size))
                total_bytes += stat.st_size

            if total_bytes <= self.max_bytes and len(entries) <= self.max_entries:
                return removed

            entries.sort(key=lambda item: (item[0], item[1]))
            remaining = len(entries)
            for _, name, path, size in entries:
                if total_bytes <= self.max_bytes and remaining <= self.max_entries:
                    break
                try:
                    if not self._is_safe_file(path, root_resolved):
                        continue
                    path.unlink(missing_ok=True)
                    total_bytes -= size
                    remaining -= 1
                    removed += 1
                except OSError:
                    continue
        return removed
