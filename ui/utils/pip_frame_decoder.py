"""Lightweight background frame decoder for live PiP preview overlays."""
from __future__ import annotations

from collections import OrderedDict
import os
import shutil
import subprocess
import threading

from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QImage


FPS_QUANT = 15
_MAX_FRAME_CACHE = 32
_MAX_CONTAINERS = 4
_MAX_SEEK_DECODE_FRAMES = 360
_SEQUENTIAL_ADVANCE_WINDOW_S = 3.0

try:
    from av.error import EOFError as _AvEOFError
except Exception:
    _AvEOFError = None


def apply_chroma_key_to_image(image: QImage, chroma_key: dict | None) -> QImage:
    """Return a chroma-keyed copy of ``image`` matching FFmpeg ``colorkey``."""
    if image is None or getattr(image, "isNull", lambda: True)():
        return image
    if not (isinstance(chroma_key, dict) and chroma_key.get("enabled")):
        return image
    try:
        import numpy as np
    except Exception:
        return image

    mode = str(chroma_key.get("mode") or "green").strip().lower()
    if mode == "black":
        kr, kg, kb = 0.0, 0.0, 0.0
    elif mode == "custom":
        raw = str(chroma_key.get("color") or "#00ff00").strip()
        if raw.lower().startswith("0x"):
            raw = raw[2:]
        elif raw.startswith("#"):
            raw = raw[1:]
        if len(raw) != 6:
            raw = "00FF00"
        try:
            value = int(raw, 16)
        except ValueError:
            value = 0x00FF00
        kr = ((value >> 16) & 0xFF) / 255.0
        kg = ((value >> 8) & 0xFF) / 255.0
        kb = (value & 0xFF) / 255.0
    else:
        kr, kg, kb = 0.0, 1.0, 0.0

    try:
        similarity = float(chroma_key.get("similarity", 0.18))
    except (TypeError, ValueError):
        similarity = 0.18
    try:
        blend = float(chroma_key.get("blend", 0.08))
    except (TypeError, ValueError):
        blend = 0.08
    similarity = max(0.01, min(0.50, similarity))
    blend = max(0.0, min(0.30, blend))

    rgba_img = image.convertToFormat(QImage.Format_RGBA8888)
    width = int(rgba_img.width())
    height = int(rgba_img.height())
    if width <= 0 or height <= 0:
        return image
    bytes_per_line = int(rgba_img.bytesPerLine())
    buffer = np.frombuffer(
        rgba_img.constBits(), dtype=np.uint8, count=bytes_per_line * height
    ).reshape(height, bytes_per_line)
    pixels = buffer[:, : width * 4].reshape(height, width, 4).astype(np.float32)

    r = pixels[..., 0] / 255.0
    g = pixels[..., 1] / 255.0
    b = pixels[..., 2] / 255.0
    dist = np.sqrt(((r - kr) ** 2 + (g - kg) ** 2 + (b - kb) ** 2) / 3.0)

    multiplier = np.ones_like(dist)
    multiplier[dist <= similarity] = 0.0
    if blend > 1e-4:
        band = (dist > similarity) & (dist < similarity + blend)
        multiplier[band] = (dist[band] - similarity) / blend

    out = pixels.astype(np.uint8)
    out[..., 3] = np.clip(pixels[..., 3] * multiplier, 0.0, 255.0).astype(np.uint8)
    out = np.ascontiguousarray(out)
    return QImage(
        out.data, width, height, width * 4, QImage.Format_RGBA8888
    ).copy()


class PipFrameDecoder(QObject):
    """Decode PiP preview frames away from the GUI thread.

    Frames are requested by media time, quantized to ``FPS_QUANT`` buckets,
    and cached as thread-safe ``QImage`` objects. Only one daemon worker
    thread is used and pending requests are coalesced per source path.
    """

    frameReady = Signal(str, int, object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._lock = threading.RLock()
        self._cond = threading.Condition(self._lock)
        self._container_lock = threading.RLock()
        self._frame_cache: OrderedDict[tuple[str, int, int], QImage] = OrderedDict()
        self._containers: OrderedDict[str, dict] = OrderedDict()
        self._pending: dict[str, tuple[str, int, int]] = {}
        self._thread: threading.Thread | None = None
        self._stop = False

    @staticmethod
    def _normalize_path(source_path: str) -> str:
        return os.path.normcase(os.path.abspath(str(source_path)))

    def request_frame(
        self, source_path: str, media_time_s: float, max_width: int = 420
    ) -> QImage | None:
        path = str(source_path or "").strip()
        if not path or not os.path.isfile(path):
            return None
        try:
            norm_path = self._normalize_path(path)
        except Exception:
            return None
        try:
            max_w = max(64, int(max_width))
        except (TypeError, ValueError):
            max_w = 420
        try:
            bucket = int(round(max(0.0, float(media_time_s)) * FPS_QUANT))
        except (TypeError, ValueError):
            bucket = 0
        key = (norm_path, bucket, max_w)
        with self._cond:
            if self._stop:
                return None
            cached = self._frame_cache.get(key)
            if cached is not None:
                self._frame_cache.move_to_end(key)
                return cached
            # Coalesce any older unstarted request for this source so fast
            # scrubbing always decodes the latest requested frame.
            self._pending[norm_path] = (path, bucket, max_w)
            thread = self._thread
            if thread is None or not thread.is_alive():
                self._stop = False
                thread = threading.Thread(
                    target=self._worker_loop,
                    name="PipFrameDecoder",
                    daemon=True,
                )
                self._thread = thread
                thread.start()
            self._cond.notify_all()
        return None

    def _worker_loop(self):
        while True:
            with self._cond:
                while not self._pending and not self._stop:
                    self._cond.wait(timeout=0.5)
                if self._stop:
                    break
                if not self._pending:
                    continue
                norm_path = next(iter(self._pending))
                source_path, bucket, max_w = self._pending.pop(norm_path)
            image = self._decode_frame(source_path, bucket, max_w)
            if image is None or image.isNull():
                continue
            with self._cond:
                if self._stop:
                    break
                key = (norm_path, bucket, max_w)
                self._frame_cache[key] = image
                self._frame_cache.move_to_end(key)
                while len(self._frame_cache) > _MAX_FRAME_CACHE:
                    self._frame_cache.popitem(last=False)
            try:
                self.frameReady.emit(norm_path, bucket, image)
            except RuntimeError:
                break

    def _decode_frame(
        self, source_path: str, quant_bucket: int, max_w: int
    ) -> QImage | None:
        if not source_path or not os.path.isfile(source_path):
            return None
        target_s = quant_bucket / float(FPS_QUANT)
        image = self._decode_with_pyav(source_path, target_s, max_w)
        if image is not None and not image.isNull():
            return image
        return self._decode_with_ffmpeg(source_path, target_s, max_w)

    def _decode_with_pyav(
        self, source_path: str, target_s: float, max_w: int
    ) -> QImage | None:
        try:
            import av  # noqa: F401
            import numpy as np
        except Exception:
            return None
        try:
            norm_path = self._normalize_path(source_path)
        except Exception:
            return None
        with self._container_lock:
            try:
                state = self._get_container_locked(norm_path, source_path)
            except Exception:
                self._evict_container_locked(norm_path)
                return None
            try:
                return self._decode_pyav_frame(state, target_s, max_w, np)
            except Exception:
                self._evict_container_locked(norm_path)
                return None

    def _get_container_locked(self, norm_path: str, source_path: str):
        state = self._containers.get(norm_path)
        if state is not None:
            self._containers.move_to_end(norm_path)
            return state
        import av

        container = av.open(source_path)
        try:
            stream = container.streams.video[0]
        except Exception:
            try:
                container.close()
            except Exception:
                pass
            raise
        state = {
            "container": container,
            "stream": stream,
            "decoder": None,
            "last_frame": None,
            "last_t": None,
        }
        self._containers[norm_path] = state
        while len(self._containers) > _MAX_CONTAINERS:
            _, old_entry = self._containers.popitem(last=False)
            try:
                old_entry["container"].close()
            except Exception:
                pass
        return state

    def _evict_container_locked(self, norm_path: str):
        entry = self._containers.pop(norm_path, None)
        if entry is not None:
            try:
                entry["container"].close()
            except Exception:
                pass

    @staticmethod
    def _is_eof_error(exc: Exception) -> bool:
        if isinstance(exc, EOFError):
            return True
        if _AvEOFError is not None and isinstance(exc, _AvEOFError):
            return True
        return type(exc).__name__ == "EOFError"

    def _decode_pyav_frame(self, state, target_s: float, max_w: int, np):
        container = state["container"]
        stream = state["stream"]
        try:
            time_base = float(stream.time_base)
        except Exception:
            time_base = 0.0
        if not (time_base > 0.0):
            time_base = 1.0 / 24.0

        last_frame = state.get("last_frame")
        last_t = state.get("last_t")
        decoder_iter = state.get("decoder")

        chosen = None
        if (last_frame is not None and last_t is not None
                and abs(last_t - target_s) <= (0.5 / float(FPS_QUANT))):
            # Path A: exact/near frame reuse (no seek, no decode).
            chosen = last_frame
        elif (decoder_iter is not None and last_t is not None
                and target_s > last_t
                and (target_s - last_t) <= _SEQUENTIAL_ADVANCE_WINDOW_S):
            # Path B: sequential forward advance (no seek).
            best_frame = last_frame
            best_diff = abs(last_t - target_s)
            fallback_frame = last_frame
            reached = False
            cap_hit = False
            for _ in range(_MAX_SEEK_DECODE_FRAMES):
                try:
                    frame = next(decoder_iter)
                except Exception as exc:
                    if self._is_eof_error(exc):
                        state["decoder"] = None
                        break
                    raise
                pts = getattr(frame, "pts", None)
                if pts is None:
                    if fallback_frame is None:
                        fallback_frame = frame
                    continue
                try:
                    frame_t = float(pts * time_base)
                except Exception:
                    continue
                state["last_frame"] = frame
                state["last_t"] = frame_t
                diff = abs(frame_t - target_s)
                if diff < best_diff:
                    best_diff = diff
                    best_frame = frame
                if frame_t >= target_s - 1e-4:
                    reached = True
                    break
            if not reached and state["decoder"] is not None:
                cap_hit = True
            if cap_hit and best_diff > 0.5:
                return None
            chosen = best_frame if best_frame is not None else fallback_frame
        else:
            # Path C: seek (first decode, backward seek, large jump, or
            # exhausted iterator).
            target_ts = int(max(0.0, target_s) / time_base)
            container.seek(target_ts, stream=stream, any_frame=False, backward=True)
            decoder_iter = container.decode(stream)
            state["decoder"] = decoder_iter
            state["last_frame"] = None
            state["last_t"] = None
            best_frame = None
            best_diff = float("inf")
            fallback_frame = None
            reached = False
            cap_hit = False
            for _ in range(_MAX_SEEK_DECODE_FRAMES):
                try:
                    frame = next(decoder_iter)
                except Exception as exc:
                    if self._is_eof_error(exc):
                        state["decoder"] = None
                        break
                    raise
                pts = getattr(frame, "pts", None)
                if pts is None:
                    if fallback_frame is None:
                        fallback_frame = frame
                    continue
                try:
                    frame_t = float(pts * time_base)
                except Exception:
                    continue
                state["last_frame"] = frame
                state["last_t"] = frame_t
                diff = abs(frame_t - target_s)
                if diff < best_diff:
                    best_diff = diff
                    best_frame = frame
                if frame_t >= target_s - 1e-4:
                    reached = True
                    break
            if not reached and state["decoder"] is not None:
                cap_hit = True
            if cap_hit and best_diff > 0.5:
                return None
            chosen = best_frame if best_frame is not None else fallback_frame
        if chosen is None:
            return None

        width = int(getattr(chosen, "width", 0) or 0)
        height = int(getattr(chosen, "height", 0) or 0)
        if width <= 0 or height <= 0:
            return None
        scale = min(1.0, float(max_w) / float(width))
        tw = int(round(width * scale))
        if tw > max_w:
            tw = int(max_w)
        tw = max(2, tw - (tw % 2))
        th = int(round(tw * height / float(width)))
        th = max(2, th - (th % 2))
        try:
            array = chosen.to_ndarray(width=tw, height=th, format="rgb24")
        except TypeError:
            array = chosen.reformat(width=tw, height=th, format="rgb24").to_ndarray()
        rgb = np.ascontiguousarray(array)
        if rgb.ndim != 3 or rgb.shape[0] <= 0 or rgb.shape[1] <= 0:
            return None
        out_h = int(rgb.shape[0])
        out_w = int(rgb.shape[1])
        return QImage(
            rgb.data, out_w, out_h, out_w * 3, QImage.Format_RGB888
        ).copy()

    def _decode_with_ffmpeg(
        self, source_path: str, target_s: float, max_w: int
    ) -> QImage | None:
        try:
            from app.runtime_paths import bin_path, subprocess_hidden_kwargs
        except ImportError:
            try:
                from runtime_paths import bin_path, subprocess_hidden_kwargs
            except Exception:
                return None
        except Exception:
            return None
        try:
            ffmpeg = bin_path("ffmpeg", "ffmpeg.exe")
        except Exception:
            ffmpeg = ""
        if not ffmpeg or not os.path.isfile(ffmpeg):
            ffmpeg = shutil.which("ffmpeg") or ""
        if not ffmpeg:
            return None
        command = [
            ffmpeg,
            "-nostdin",
            "-v",
            "error",
            "-ss",
            f"{max(0.0, float(target_s)):.4f}",
            "-i",
            source_path,
            "-frames:v",
            "1",
            "-vf",
            f"scale=min(iw\\,{max(2, int(max_w))}):-2",
            "-f",
            "image2pipe",
            "-vcodec",
            "png",
            "-",
        ]
        try:
            proc = subprocess.run(
                command,
                capture_output=True,
                timeout=5,
                **subprocess_hidden_kwargs(),
            )
        except Exception:
            return None
        if proc.returncode != 0 or not proc.stdout:
            return None
        image = QImage.fromData(bytes(proc.stdout))
        return image if not image.isNull() else None

    def clear(self):
        with self._cond:
            self._frame_cache.clear()
            self._pending.clear()
        with self._container_lock:
            self._close_containers_locked()

    def _close_containers_locked(self):
        while self._containers:
            _norm_path, entry = self._containers.popitem(last=False)
            try:
                entry["container"].close()
            except Exception:
                pass

    def close(self):
        with self._cond:
            self._stop = True
            self._cond.notify_all()
        thread = self._thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=1.0)
        self._thread = None
        with self._cond:
            self._frame_cache.clear()
            self._pending.clear()
        with self._container_lock:
            self._close_containers_locked()
