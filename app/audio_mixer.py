import math
import os
import shutil
import subprocess
import threading
import uuid
import wave

import numpy as np
import soundfile as sf

from runtime_paths import bin_path, subprocess_hidden_kwargs, subprocess_text_kwargs


def _ffmpeg_path():
    return bin_path("ffmpeg", "ffmpeg.exe")


def _ffprobe_path():
    return bin_path("ffmpeg", "ffprobe.exe")


_AUDIO_CHANNELS_CACHE: dict[tuple[str, int, int], int] = {}


def _probe_audio_channels(path: str) -> int:
    """Return the source channel count for an audio/container file, or 0."""
    if not path:
        return 0
    try:
        channels = int(sf.info(path).channels)
        if channels > 0:
            return channels
    except Exception:
        pass
    cache_key = None
    try:
        st = os.stat(path)
        cache_key = (
            os.path.normcase(os.path.abspath(path)),
            int(st.st_mtime_ns),
            int(st.st_size),
        )
    except OSError:
        cache_key = None
    if cache_key is not None:
        cached = _AUDIO_CHANNELS_CACHE.get(cache_key)
        if cached is not None:
            return cached
    ffprobe = _ffprobe_path()
    if not ffprobe or not os.path.isfile(ffprobe):
        ffprobe = shutil.which("ffprobe") or ""
    if not ffprobe:
        ffmpeg = _ffmpeg_path()
        if ffmpeg:
            sibling = os.path.join(
                os.path.dirname(ffmpeg),
                os.path.basename(ffmpeg).replace("ffmpeg", "ffprobe"),
            )
            if os.path.isfile(sibling):
                ffprobe = sibling
    if not ffprobe:
        return 0
    try:
        result = subprocess.run(
            [
                ffprobe,
                "-v", "error",
                "-select_streams", "a:0",
                "-show_entries", "stream=channels",
                "-of", "csv=p=0",
                path,
            ],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
            **subprocess_hidden_kwargs(),
        )
        lines = str(result.stdout or "").strip().splitlines()
        if not lines:
            return 0
        channels = int(lines[0].strip())
        if channels > 0:
            if cache_key is not None:
                _AUDIO_CHANNELS_CACHE[cache_key] = channels
            return channels
    except Exception:
        pass
    return 0


def _subprocess_run_kwargs() -> dict:
    kwargs = {}
    if os.name == "nt":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        startupinfo = subprocess.STARTUPINFO()
        startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        kwargs["startupinfo"] = startupinfo
    return kwargs


def _probe_wav_duration_seconds(wav_path: str) -> float:
    if not wav_path or not os.path.exists(wav_path):
        return 0.0
    try:
        info = sf.info(wav_path)
        return max(0.0, float(info.duration))
    except Exception:
        pass
    try:
        with wave.open(wav_path, "rb") as wav_file:
            frame_rate = wav_file.getframerate() or 16000
            frame_count = wav_file.getnframes()
        return max(0.0, float(frame_count) / float(frame_rate))
    except Exception:
        return 0.0


def _probe_audio_duration_ms(path: str) -> int:
    """Return audio duration in milliseconds without loading the file into RAM."""
    if not path or not os.path.exists(path):
        return 0
    try:
        info = sf.info(path)
        if info.samplerate and info.samplerate > 0:
            return max(0, int(round(info.frames * 1000.0 / float(info.samplerate))))
    except Exception:
        pass
    try:
        ffprobe = ""
        ffmpeg = _ffmpeg_path()
        if ffmpeg:
            sibling = os.path.join(os.path.dirname(ffmpeg), "ffprobe.exe")
            if os.path.isfile(sibling):
                ffprobe = sibling
        if not ffprobe:
            try:
                candidate = bin_path("ffmpeg", "ffprobe.exe")
                if candidate and os.path.isfile(candidate):
                    ffprobe = candidate
            except Exception:
                pass
        if not ffprobe:
            ffprobe = "ffprobe"
        result = subprocess.run(
            [
                ffprobe,
                "-v", "error",
                "-show_entries", "format=duration",
                "-of", "default=noprint_wrappers=1:nokey=1",
                path,
            ],
            capture_output=True,
            timeout=15,
            **subprocess_hidden_kwargs(),
        )
        if result.returncode != 0:
            return 0
        raw = result.stdout
        if isinstance(raw, (bytes, bytearray)):
            raw = bytes(raw).decode("utf-8", errors="replace")
        text = str(raw or "").strip()
        if not text:
            return 0
        seconds = float(text.splitlines()[0].strip())
        if not math.isfinite(seconds) or seconds <= 0.0:
            return 0
        return int(round(seconds * 1000.0))
    except Exception:
        return 0


def _read_exact(stream, nbytes: int) -> bytes:
    """Read exactly ``nbytes`` bytes from a binary stream unless EOF arrives first."""
    remaining = max(0, int(nbytes))
    if remaining <= 0:
        return b""
    chunks = []
    while remaining > 0:
        chunk = stream.read(remaining)
        if not chunk:
            break
        chunks.append(chunk)
        remaining -= len(chunk)
    if not chunks:
        return b""
    if len(chunks) == 1:
        return chunks[0]
    return b"".join(chunks)


def _mix_stream_threshold() -> int:
    raw = os.environ.get("CAPCAP_MIX_STREAM_THRESHOLD")
    if raw is None or not str(raw).strip():
        return 4_000_000
    try:
        return max(0, int(float(str(raw).strip())))
    except (TypeError, ValueError):
        return 4_000_000


class _StreamingTrackReader:
    """Sequential bounded-memory float32 reader for one audio track.

    WAV/FLAC/OGG files already at the target sample rate are read directly via
    SoundFile.  Container files (MP4/AAC/MP3) or sample-rate mismatches are
    decoded and resampled by a single FFmpeg child process streaming f32le PCM
    over a pipe.
    """

    def __init__(
        self,
        path: str,
        sample_rate: int,
        channels: int,
        *,
        seek_s: float = 0.0,
        loop: bool = False,
        track_duration_s: float = 0.0,
    ):
        self.path = str(path or "")
        self.sample_rate = int(sample_rate)
        self.channels = int(channels)
        self._ffmpeg_channels = self.channels
        self.loop = bool(loop)
        self.track_duration_s = max(0.0, float(track_duration_s or 0.0))
        self._closed = False
        self._sf = None
        self._frames = 0
        self._proc = None
        self._stdout = None

        seek_s = max(0.0, float(seek_s or 0.0))
        handle = None
        try:
            handle = sf.SoundFile(self.path)
        except Exception:
            handle = None
        source_channels = 0
        if handle is not None:
            try:
                source_channels = int(handle.channels)
            except Exception:
                source_channels = 0
            try:
                if int(handle.samplerate) == self.sample_rate:
                    self._sf = handle
                    self._frames = int(handle.frames)
                    seek_frame = min(
                        max(0, int(round(seek_s * self.sample_rate))),
                        max(0, self._frames),
                    )
                    if self.loop and self._frames > 0 and seek_frame >= self._frames:
                        seek_frame %= self._frames
                    try:
                        self._sf.seek(seek_frame)
                    except Exception:
                        pass
                    return
            except Exception:
                pass
            try:
                handle.close()
            except Exception:
                pass
        elif self.channels == 2:
            source_channels = _probe_audio_channels(self.path)
        if self.channels == 2 and source_channels == 1:
            self._ffmpeg_channels = 1
        self._start_ffmpeg(seek_s)

    def _start_ffmpeg(self, seek_s: float) -> None:
        args = [_ffmpeg_path(), "-nostdin", "-v", "error"]
        if seek_s > 0.001:
            args.extend(["-ss", f"{seek_s:.6f}"])
        args.extend([
            "-i", self.path,
            "-map", "0:a:0",
            "-vn", "-sn", "-dn",
            "-ac", str(self._ffmpeg_channels),
            "-ar", str(self.sample_rate),
            "-f", "f32le",
            "pipe:1",
        ])
        self._proc = subprocess.Popen(
            args,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            **subprocess_hidden_kwargs(),
        )
        self._stdout = self._proc.stdout

    def _stop_ffmpeg(self) -> None:
        stdout = self._stdout
        proc = self._proc
        self._stdout = None
        self._proc = None
        if stdout is not None:
            try:
                stdout.close()
            except Exception:
                pass
        if proc is not None:
            try:
                if proc.poll() is None:
                    proc.terminate()
            except Exception:
                pass
            try:
                proc.wait(timeout=5)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
                try:
                    proc.wait(timeout=5)
                except Exception:
                    pass

    def _restart_ffmpeg(self) -> None:
        self._stop_ffmpeg()
        self._start_ffmpeg(0.0)

    def _fit_channels(self, data: np.ndarray) -> np.ndarray:
        arr = np.asarray(data, dtype=np.float32)
        if arr.ndim == 1:
            arr = arr.reshape(-1, 1)
        if arr.ndim != 2 or arr.shape[0] == 0:
            return np.zeros((0, self.channels), dtype=np.float32)
        source_channels = arr.shape[1]
        if self.channels == 1:
            if source_channels == 1:
                return np.ascontiguousarray(arr[:, :1], dtype=np.float32)
            return np.mean(arr, axis=1, dtype=np.float32).reshape(-1, 1)
        if source_channels == 1:
            return np.repeat(arr, 2, axis=1).astype(np.float32, copy=False)
        if source_channels == 2:
            return arr
        return np.ascontiguousarray(arr[:, :2], dtype=np.float32)

    def _empty(self) -> np.ndarray:
        if self.channels == 1:
            return np.empty(0, dtype=np.float32)
        return np.empty((0, self.channels), dtype=np.float32)

    def _finish(self, parts: list[np.ndarray]) -> np.ndarray:
        if not parts:
            return self._empty()
        if len(parts) == 1:
            out = parts[0]
        else:
            out = np.concatenate(parts, axis=0)
        out = np.asarray(out, dtype=np.float32)
        if self.channels == 1:
            return out.reshape(-1)
        return out

    def read(self, n_frames: int) -> np.ndarray:
        n_frames = max(0, int(n_frames))
        if self._closed or n_frames == 0:
            return self._empty()

        if self._sf is not None:
            parts: list[np.ndarray] = []
            got = 0
            wrapped = False
            try:
                while got < n_frames:
                    need = n_frames - got
                    try:
                        data = self._sf.read(need, dtype="float32", always_2d=True)
                    except Exception:
                        break
                    if data is None or len(data) == 0:
                        if self.loop and self._frames > 0 and not wrapped:
                            try:
                                self._sf.seek(0)
                            except Exception:
                                break
                            wrapped = True
                            continue
                        break
                    wrapped = False
                    arr = self._fit_channels(data)
                    if len(arr) == 0:
                        break
                    parts.append(arr)
                    got += len(arr)
            except Exception:
                pass
            return self._finish(parts)

        parts = []
        got = 0
        empty_restarts = 0
        frame_bytes = self._ffmpeg_channels * 4
        try:
            while got < n_frames:
                if self._stdout is None:
                    break
                need = n_frames - got
                try:
                    raw = _read_exact(self._stdout, need * frame_bytes)
                except Exception:
                    break
                frames = len(raw) // frame_bytes
                if frames <= 0:
                    if self.loop and empty_restarts < 1:
                        empty_restarts += 1
                        try:
                            self._restart_ffmpeg()
                        except Exception:
                            break
                        continue
                    break
                empty_restarts = 0
                usable = raw[: frames * frame_bytes]
                arr = (
                    np.frombuffer(usable, dtype="<f4")
                    .reshape(-1, self._ffmpeg_channels)
                    .astype(np.float32, copy=True)
                )
                if self._ffmpeg_channels != self.channels:
                    arr = self._fit_channels(arr)
                parts.append(arr)
                got += frames
        except Exception:
            pass
        return self._finish(parts)

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        handle = self._sf
        self._sf = None
        if handle is not None:
            try:
                handle.close()
            except Exception:
                pass
        self._stop_ffmpeg()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        self.close()
        return False


def _atomic_write_wav(output_wav_path: str, data: np.ndarray, sample_rate: int = 16000, *, subtype: str = "PCM_16") -> str:
    os.makedirs(os.path.dirname(os.path.abspath(output_wav_path)) or ".", exist_ok=True)
    part_path = f"{output_wav_path}.{uuid.uuid4().hex[:8]}.part.wav"
    try:
        if (
            subtype == "PCM_16"
            and isinstance(data, np.ndarray)
            and data.size > 0
            and np.issubdtype(data.dtype, np.floating)
        ):
            peak = float(np.max(np.abs(data)))
            if math.isfinite(peak) and peak > 0.999:
                data = data * (0.999 / peak)
        sf.write(part_path, data, sample_rate, format="WAV", subtype=subtype)
        info = sf.info(part_path)
        if info.frames < 0:
            raise RuntimeError(f"Generated WAV file is invalid: {part_path}")
        os.replace(part_path, output_wav_path)
        return output_wav_path
    finally:
        if os.path.exists(part_path):
            try:
                os.remove(part_path)
            except OSError:
                pass


def change_pcm_speed(
    pcm: np.ndarray,
    sample_rate: int = 16000,
    speed_ratio: float = 1.0,
) -> np.ndarray:
    """Change playback speed of 1D float32 mono PCM audio using PyAV atempo filter graph.
    Preserves pitch and flushes graph completely.
    """
    ratio = max(0.01, float(speed_ratio))
    if abs(ratio - 1.0) < 0.001 or len(pcm) == 0:
        return pcm.copy()

    try:
        import av
        from fractions import Fraction

        # Build chained atempo filter ratios (each must be 0.5 <= r <= 2.0)
        r = ratio
        sub_ratios = []
        while r < 0.5 or r > 2.0:
            if r < 0.5:
                sub_ratios.append(0.5)
                r /= 0.5
            else:
                sub_ratios.append(2.0)
                r /= 2.0
        sub_ratios.append(r)

        graph = av.filter.Graph()
        source = graph.add_abuffer(
            sample_rate=sample_rate,
            format="flt",
            layout="mono",
            time_base=Fraction(1, sample_rate),
        )
        prev_node = source
        for sub_r in sub_ratios:
            tempo_node = graph.add("atempo", f"{sub_r:.6f}")
            prev_node.link_to(tempo_node)
            prev_node = tempo_node
        sink = graph.add("abuffersink")
        prev_node.link_to(sink)
        graph.configure()

        out_parts = []
        chunk_size = 2048
        pts = 0
        mono_pcm = pcm.astype(np.float32)
        for i in range(0, len(mono_pcm), chunk_size):
            chunk = mono_pcm[i : i + chunk_size]
            frame = av.AudioFrame(format="flt", layout="mono", samples=len(chunk))
            frame.sample_rate = sample_rate
            frame.pts = pts
            pts += len(chunk)
            frame.planes[0].update(chunk.tobytes())
            source.push(frame)
            while True:
                try:
                    of = sink.pull()
                    out_parts.append(of.to_ndarray().flatten().astype(np.float32))
                except (av.FFmpegError, EOFError, StopIteration):
                    break

        source.push(None)
        while True:
            try:
                of = sink.pull()
                out_parts.append(of.to_ndarray().flatten().astype(np.float32))
            except (av.FFmpegError, EOFError, StopIteration):
                break

        if out_parts:
            return np.concatenate(out_parts)
        return np.empty(0, dtype=np.float32)
    except Exception:
        pass

    # Fallback to FFmpeg CLI pipe with atempo to preserve pitch (never resample!)
    try:
        ffmpeg = _ffmpeg_path()
        if os.path.exists(ffmpeg):
            filter_chain = _build_atempo_filter(ratio)
            cmd = [
                ffmpeg,
                "-y",
                "-loglevel", "error",
                "-f", "f32le",
                "-ar", str(sample_rate),
                "-ac", "1",
                "-i", "pipe:0",
                "-filter:a", filter_chain,
                "-f", "f32le",
                "pipe:1",
            ]
            proc = subprocess.run(
                cmd,
                input=pcm.astype(np.float32).tobytes(),
                capture_output=True,
                **subprocess_hidden_kwargs(),
            )
            if proc.returncode == 0 and proc.stdout:
                return np.frombuffer(proc.stdout, dtype=np.float32).copy()
    except Exception:
        pass

    raise RuntimeError(f"Failed to change PCM speed by ratio {ratio}: atempo processing failed")


def ffprobe_wav_duration(wav_path: str) -> float:
    """Return the actual duration of a wav file via ffprobe.

    Uses ffprobe's `format=duration` for the most accurate reading —
    important for segment preview/regenerate flows where the wav
    may have been re-encoded and the wave header is stale. Returns
    0.0 if ffprobe is missing or the call fails.
    """
    ffprobe = _ffprobe_path()
    if not os.path.exists(ffprobe):
        return 0.0
    try:
        out = subprocess.run(
            [
                ffprobe, "-v", "error",
                "-show_entries", "format=duration",
                "-of", "default=noprint_wrappers=1:nokey=1",
                wav_path,
            ],
            capture_output=True, timeout=10,
            **subprocess_text_kwargs(),
        )
        if out.returncode != 0:
            return 0.0
        return max(0.0, float(out.stdout.strip()))
    except (ValueError, subprocess.TimeoutExpired, OSError):
        return 0.0


def _build_atempo_filter(speed_ratio: float) -> str:
    ratio = max(0.01, float(speed_ratio))
    filters = []
    while ratio < 0.5 or ratio > 2.0:
        if ratio < 0.5:
            filters.append("atempo=0.5")
            ratio /= 0.5
        else:
            filters.append("atempo=2.0")
            ratio /= 2.0
    filters.append(f"atempo={ratio:.6f}")
    return ",".join(filters)


def fit_wav_to_duration(
    *,
    input_wav_path: str,
    output_wav_path: str,
    target_duration_seconds: float,
    mode: str = "off",
    smart_min_ratio: float = 0.77,
    smart_max_ratio: float = 1.15,
) -> str:
    mode_key = (mode or "off").strip().lower()
    if mode_key == "force fit":
        mode_key = "force"
    if mode_key not in {"smart", "force", "timeline"}:
        return input_wav_path
    if not os.path.exists(input_wav_path):
        raise FileNotFoundError(f"Input wav not found: {input_wav_path}")

    source_duration = _probe_wav_duration_seconds(input_wav_path)
    target_duration = max(0.0, float(target_duration_seconds))
    if source_duration <= 0.0 or target_duration <= 0.0:
        return input_wav_path

    fit_ratio = target_duration / source_duration

    # In-process native execution via SoundFile + change_pcm_speed
    try:
        data, sr = sf.read(input_wav_path, dtype="float32")
        mono = np.mean(data, axis=1) if data.ndim == 2 else data

        if mode_key == "timeline":
            if source_duration <= target_duration:
                return input_wav_path
            target_samples = max(1, int(round(target_duration * sr)))
            speed_ratio = min(1.6, source_duration / target_duration)
            try:
                sped = change_pcm_speed(mono, sample_rate=sr, speed_ratio=speed_ratio)
                if sped is None or len(sped) == 0:
                    sped = mono
            except Exception:
                sped = mono
            if len(sped) > target_samples:
                out_pcm = np.array(sped[:target_samples], copy=True)
                fade_n = min(int(round(0.015 * sr)), len(out_pcm))
                if fade_n > 1:
                    out_pcm[-fade_n:] *= np.linspace(1.0, 0.0, fade_n, dtype=np.float32)
            elif len(sped) < target_samples:
                out_pcm = np.pad(sped, (0, target_samples - len(sped)))
            else:
                out_pcm = sped
            return _atomic_write_wav(output_wav_path, out_pcm, sample_rate=sr)

        elif mode_key == "smart":
            if abs(fit_ratio - 1.0) < 0.02:
                return input_wav_path
            if fit_ratio < 1.0:
                if fit_ratio < smart_min_ratio:
                    return input_wav_path
                atempo_ratio = 1.0 / fit_ratio
                out_pcm = change_pcm_speed(mono, sample_rate=sr, speed_ratio=atempo_ratio)
                return _atomic_write_wav(output_wav_path, out_pcm, sample_rate=sr)
            else:
                target_samples = max(1, int(round(target_duration * sr)))
                out_pcm = mono[:target_samples]
                return _atomic_write_wav(output_wav_path, out_pcm, sample_rate=sr)

        else:
            # force mode
            if abs(fit_ratio - 1.0) < 0.02:
                return input_wav_path
            if fit_ratio > 1.0 and fit_ratio > smart_max_ratio:
                return input_wav_path
            atempo_ratio = 1.0 / fit_ratio
            out_pcm = change_pcm_speed(mono, sample_rate=sr, speed_ratio=atempo_ratio)
            return _atomic_write_wav(output_wav_path, out_pcm, sample_rate=sr)
    except Exception:
        pass

    # Fallback to FFmpeg CLI
    ffmpeg = _ffmpeg_path()
    if not os.path.exists(ffmpeg):
        raise FileNotFoundError(f"FFmpeg not found at {ffmpeg}")

    os.makedirs(os.path.dirname(output_wav_path) or ".", exist_ok=True)
    part_path = f"{output_wav_path}.{uuid.uuid4().hex[:8]}.part.wav"

    if mode_key == "timeline":
        if source_duration <= target_duration:
            return input_wav_path
        cmd = [
            ffmpeg, "-y", "-i", input_wav_path,
            "-t", str(target_duration),
            "-ac", "1",
            part_path,
        ]
    elif mode_key == "smart":
        if abs(fit_ratio - 1.0) < 0.02:
            return input_wav_path
        if fit_ratio < 1.0:
            if fit_ratio < smart_min_ratio:
                return input_wav_path
            atempo_ratio = 1.0 / fit_ratio
            filter_chain = _build_atempo_filter(atempo_ratio)
            cmd = [
                ffmpeg, "-y", "-i", input_wav_path,
                "-filter:a", filter_chain,
                "-ac", "1",
                part_path,
            ]
        else:
            cmd = [
                ffmpeg, "-y", "-i", input_wav_path,
                "-t", str(target_duration),
                "-ac", "1",
                part_path,
            ]
    else:
        if abs(fit_ratio - 1.0) < 0.02:
            return input_wav_path
        if fit_ratio > 1.0 and fit_ratio > smart_max_ratio:
            return input_wav_path
        filter_chain = _build_atempo_filter(1.0 / fit_ratio)
        cmd = [
            ffmpeg, "-y", "-i", input_wav_path,
            "-filter:a", filter_chain,
            "-ac", "1",
            part_path,
        ]

    try:
        proc = subprocess.run(cmd, capture_output=True, **subprocess_text_kwargs())
        if proc.returncode != 0:
            raise RuntimeError(f"FFmpeg fit failed:\n{proc.stderr or proc.stdout}")
        os.replace(part_path, output_wav_path)
        return output_wav_path
    finally:
        if os.path.exists(part_path):
            try:
                os.remove(part_path)
            except OSError:
                pass


def change_wav_speed(
    *,
    input_wav_path: str,
    output_wav_path: str,
    speed_ratio: float,
) -> str:
    if not os.path.exists(input_wav_path):
        raise FileNotFoundError(f"Input wav not found: {input_wav_path}")

    ratio = max(0.01, float(speed_ratio))
    if abs(ratio - 1.0) < 0.02:
        return input_wav_path

    # Try in-process PyAV atempo first
    try:
        data, sr = sf.read(input_wav_path, dtype="float32")
        mono = np.mean(data, axis=1) if data.ndim == 2 else data
        speed_data = change_pcm_speed(mono, sample_rate=sr, speed_ratio=ratio)
        return _atomic_write_wav(output_wav_path, speed_data, sample_rate=sr)
    except Exception:
        pass

    # Fallback to FFmpeg CLI if PyAV fails
    ffmpeg = _ffmpeg_path()
    if not os.path.exists(ffmpeg):
        raise FileNotFoundError(f"FFmpeg not found at {ffmpeg}")

    os.makedirs(os.path.dirname(output_wav_path) or ".", exist_ok=True)
    filter_chain = _build_atempo_filter(ratio)
    part_path = f"{output_wav_path}.{uuid.uuid4().hex[:8]}.part.wav"
    cmd = [
        ffmpeg,
        "-y",
        "-i", input_wav_path,
        "-filter:a", filter_chain,
        "-ac", "1",
        part_path,
    ]
    try:
        proc = subprocess.run(cmd, capture_output=True, **subprocess_text_kwargs())
        if proc.returncode != 0:
            raise RuntimeError(f"FFmpeg speed adjustment failed:\n{proc.stderr or proc.stdout}")
        os.replace(part_path, output_wav_path)
        return output_wav_path
    finally:
        if os.path.exists(part_path):
            try:
                os.remove(part_path)
            except OSError:
                pass


def trim_tts_boundary_silence(*, input_wav_path: str, output_wav_path: str) -> str:
    """Trim only confidently silent outer edges, retaining 120 ms padding.

    Use per-channel peaks, not averaged/RMS loudness: quiet syllables, breath
    and opposite-phase stereo must not be mistaken for dead air. Natural
    pauses shorter than 350 ms, internal pauses, all-silent/very quiet clips
    and uncertain/unreadable files are retained. Provider audio is immutable.
    """
    from app.tts_audio_policy import (
        BOUNDARY_SILENCE_DB, BOUNDARY_MIN_SILENCE_SECONDS, BOUNDARY_PADDING_SECONDS,
    )
    if not os.path.isfile(input_wav_path) or os.path.realpath(input_wav_path) == os.path.realpath(output_wav_path):
        return input_wav_path
    try:
        info = sf.info(input_wav_path)
        data, sr = sf.read(input_wav_path, dtype="float64", always_2d=True)
        if sr <= 0 or not len(data) or not np.isfinite(data).all():
            return input_wav_path
        peaks = np.max(np.abs(data), axis=1)
        threshold = 10. ** (BOUNDARY_SILENCE_DB / 20.)
        if np.max(peaks) < threshold * 10:
            return input_wav_path  # low-volume/whisper recordings: leave intact
        block = max(1, round(sr * .01))
        starts = np.arange(0, len(data), block)
        active = np.flatnonzero(np.maximum.reduceat(peaks, starts) > threshold)
        if not len(active):
            return input_wav_path
        first, last = int(starts[active[0]]), min(len(data), int(starts[active[-1]]) + block)
        if last - first < round(sr * .08):
            return input_wav_path  # isolated click/tiny signal is not reliable speech
        padding = round(sr * BOUNDARY_PADDING_SECONDS)
        minimum = round(sr * BOUNDARY_MIN_SILENCE_SECONDS)
        begin = max(0, first - padding) if first >= minimum else 0
        end = min(len(data), last + padding) if len(data) - last >= minimum else len(data)
        if begin == 0 and end == len(data):
            return input_wav_path
        result = _atomic_write_wav(output_wav_path, data[begin:end], sample_rate=sr, subtype=info.subtype)
        print(f"[TTS Cleanup] {os.path.basename(input_wav_path)}: removed start={begin / sr:.3f}s, "
              f"end={(len(data) - end) / sr:.3f}s; kept {BOUNDARY_PADDING_SECONDS:.2f}s edge padding")
        return result
    except Exception:
        # Cleanup is optional; decoding/writing trouble must never lose speech.
        return input_wav_path


def trim_trailing_silence(
    *,
    input_wav_path: str,
    output_wav_path: str,
    silence_threshold: float = -40.0,
    min_silence_duration: float = 0.5,
) -> str:
    """Remove trailing silence from a wav file using in-memory PCM energy detection.
    Keeps audio up to the last detected sound, plus 100ms padding.
    Returns output_wav_path if trimming was applied, or input_wav_path if no trailing silence.
    """
    if not os.path.exists(input_wav_path):
        return input_wav_path

    # Try in-process SoundFile / NumPy first
    try:
        data, sr = sf.read(input_wav_path, dtype="float32")
        mono = np.mean(data, axis=1) if data.ndim == 2 else data

        threshold_amp = 10.0 ** (float(silence_threshold) / 20.0)
        block_size = int(sr * 0.01)  # 10ms block
        if block_size > 0 and len(mono) >= block_size:
            num_blocks = len(mono) // block_size
            blocks = mono[: num_blocks * block_size].reshape(num_blocks, block_size)
            rms = np.sqrt(np.mean(blocks ** 2, axis=1))
            active_indices = np.where(rms > threshold_amp)[0]

            if len(active_indices) > 0:
                last_active_block = active_indices[-1]
                last_sound_sample = min(len(mono), (last_active_block + 1) * block_size)
                trailing_silence_duration = (len(mono) - last_sound_sample) / float(sr)

                if trailing_silence_duration >= min_silence_duration:
                    padding_samples = int(0.1 * sr)
                    trim_end = min(len(mono), last_sound_sample + padding_samples)
                    trimmed_pcm = data[:trim_end] if data.ndim == 2 else mono[:trim_end]
                    return _atomic_write_wav(output_wav_path, trimmed_pcm, sample_rate=sr)
            return input_wav_path
    except Exception:
        pass

    # Fallback to FFmpeg CLI silencedetect
    ffmpeg = _ffmpeg_path()
    if not os.path.exists(ffmpeg):
        return input_wav_path
    os.makedirs(os.path.dirname(output_wav_path) or ".", exist_ok=True)
    detect_cmd = [
        ffmpeg, "-y", "-i", input_wav_path,
        "-af", f"silencedetect=noise={silence_threshold}dB:d={min_silence_duration}",
        "-f", "null", "-",
    ]
    try:
        proc = subprocess.run(
            detect_cmd, capture_output=True, timeout=60,
            **subprocess_text_kwargs(),
        )
    except subprocess.TimeoutExpired:
        return input_wav_path
    if proc.returncode != 0:
        return input_wav_path

    last_end = 0.0
    for line in proc.stderr.splitlines():
        if "silence_end" in line:
            try:
                parts = line.split()
                for i, p in enumerate(parts):
                    if p == "silence_end":
                        last_end = float(parts[i + 1])
                        break
            except (ValueError, IndexError):
                continue
    if last_end <= 0.0:
        return input_wav_path

    padding = 0.1
    trim_to = last_end + padding
    part_path = f"{output_wav_path}.{uuid.uuid4().hex[:8]}.part.wav"
    cmd = [
        ffmpeg, "-y", "-i", input_wav_path,
        "-t", str(trim_to),
        "-ac", "1",
        part_path,
    ]
    try:
        proc = subprocess.run(cmd, capture_output=True, **subprocess_text_kwargs())
        if proc.returncode != 0:
            return input_wav_path
        os.replace(part_path, output_wav_path)
        return output_wav_path
    finally:
        if os.path.exists(part_path):
            try:
                os.remove(part_path)
            except OSError:
                pass


def _require_pydub():
    try:
        ffmpeg = _ffmpeg_path()
        ffprobe = _ffprobe_path()
        ffmpeg_dir = os.path.dirname(ffmpeg)
        if ffmpeg_dir and os.path.isdir(ffmpeg_dir):
            current_path = os.environ.get("PATH", "")
            path_entries = current_path.split(os.pathsep) if current_path else []
            normalized_dir = os.path.normcase(os.path.normpath(ffmpeg_dir))
            normalized_entries = {
                os.path.normcase(os.path.normpath(entry))
                for entry in path_entries
                if entry
            }
            if normalized_dir not in normalized_entries:
                os.environ["PATH"] = ffmpeg_dir + os.pathsep + current_path if current_path else ffmpeg_dir

        from pydub import AudioSegment
        # Point pydub to our bundled ffmpeg to avoid PATH warnings on Windows.
        if os.path.exists(ffmpeg):
            AudioSegment.converter = ffmpeg
            AudioSegment.ffmpeg = ffmpeg
        if os.path.exists(ffprobe):
            AudioSegment.ffprobe = ffprobe
    except Exception as e:
        raise ImportError(
            "Missing dependency 'pydub'.\n"
            "Please run:\n"
            "python -m pip install pydub\n"
            f"Original error: {e}"
        ) from e


def _merge_ducking_ranges(
    *,
    segments: list,
    audio_length_ms: int,
    attack_ms: int,
    release_ms: int,
) -> list[tuple[int, int]]:
    ranges: list[tuple[int, int]] = []
    for seg in segments or []:
        try:
            start_ms = int(max(0.0, float(seg.get("start", 0.0))) * 1000.0)
            end_ms = int(max(0.0, float(seg.get("end", 0.0))) * 1000.0)
        except (TypeError, ValueError, AttributeError):
            continue
        if end_ms <= start_ms:
            continue
        duck_start = max(0, start_ms - max(0, attack_ms))
        duck_end = min(audio_length_ms, end_ms + max(0, release_ms))
        if duck_end <= duck_start:
            continue
        if not ranges or duck_start > ranges[-1][1]:
            ranges.append((duck_start, duck_end))
        else:
            prev_start, prev_end = ranges[-1]
            ranges[-1] = (prev_start, max(prev_end, duck_end))
    return ranges


def _apply_timeline_ducking(
    *,
    background_audio,
    ducking_ranges: list[tuple[int, int]],
    duck_amount_db: float,
    attack_ms: int,
    release_ms: int,
):
    if not ducking_ranges:
        return background_audio

    processed = background_audio
    for duck_start, duck_end in ducking_ranges:
        clip = processed[duck_start:duck_end]
        if len(clip) <= 0:
            continue

        attenuated = clip + float(duck_amount_db)
        fade_in_ms = min(max(0, attack_ms), len(attenuated))
        fade_out_ms = min(max(0, release_ms), len(attenuated))
        if fade_in_ms > 0:
            attenuated = attenuated.fade(from_gain=0.0, to_gain=float(duck_amount_db), start=0, duration=fade_in_ms)
        if fade_out_ms > 0:
            fade_out_start = max(0, len(attenuated) - fade_out_ms)
            attenuated = attenuated.fade(
                from_gain=float(duck_amount_db),
                to_gain=0.0,
                start=fade_out_start,
                duration=fade_out_ms,
            )
        processed = processed[:duck_start] + attenuated + processed[duck_end:]
    return processed


def _resample_audio(data: np.ndarray, orig_sr: int, target_sr: int) -> np.ndarray:
    """Resample 1D float32 audio data to target_sr using best available method."""
    if orig_sr == target_sr:
        return data
    try:
        import soxr
        return soxr.resample(data, orig_sr, target_sr)
    except Exception:
        try:
            from scipy import signal
            gcd = int(np.gcd(orig_sr, target_sr))
            up = target_sr // gcd
            down = orig_sr // gcd
            return signal.resample_poly(data, up, down).astype(np.float32)
        except Exception:
            num_samples = max(1, int(round(len(data) * target_sr / orig_sr)))
            x_old = np.linspace(0, 1, len(data), endpoint=False)
            x_new = np.linspace(0, 1, num_samples, endpoint=False)
            return np.interp(x_new, x_old, data).astype(np.float32)


def _read_audio_to_mono_float32(wav_path: str, target_sr: int = 16000) -> tuple[np.ndarray, int]:
    """Read any audio file to 1D float32 numpy array at target_sr (16000Hz)."""
    try:
        data, sr = sf.read(wav_path, dtype="float32", always_2d=False)
        if data.ndim > 1:
            data = np.mean(data, axis=-1)
        if sr != target_sr:
            data = _resample_audio(data, sr, target_sr)
        return data.astype(np.float32), target_sr
    except Exception:
        _require_pydub()
        from pydub import AudioSegment
        clip = AudioSegment.from_file(wav_path).set_frame_rate(target_sr).set_channels(1)
        samples = np.array(clip.get_array_of_samples(), dtype=np.float32)
        if clip.sample_width == 2:
            samples /= 32768.0
        elif clip.sample_width == 4:
            samples /= 2147483648.0
        elif clip.sample_width == 1:
            samples = (samples - 128.0) / 128.0
        return samples.astype(np.float32), target_sr


def _read_stereo_audio(path, sample_rate):
    try:
        samples, rate = sf.read(path, dtype="float32", always_2d=True)
        if samples.shape[1] == 2:
            if rate == sample_rate:
                return samples
            return np.column_stack([_resample_audio(channel, rate, sample_rate) for channel in samples.T])
        if samples.shape[1] == 1:
            mono = _resample_audio(samples[:, 0], rate, sample_rate)
            return np.repeat(mono[:, None], 2, axis=1)
    except (OSError, RuntimeError):
        pass

    if _probe_audio_channels(path) == 1:
        result = subprocess.run(
            [_ffmpeg_path(), "-nostdin", "-v", "error", "-i", path, "-map", "0:a:0",
             "-vn", "-sn", "-dn", "-ac", "1", "-ar", str(sample_rate), "-f", "f32le", "pipe:1"],
            capture_output=True, check=True, **subprocess_hidden_kwargs(),
        )
        mono = np.frombuffer(result.stdout, dtype="<f4")
        return np.repeat(mono[:, None], 2, axis=1)

    result = subprocess.run(
        [_ffmpeg_path(), "-nostdin", "-v", "error", "-i", path, "-map", "0:a:0",
         "-vn", "-sn", "-dn", "-ac", "2", "-ar", str(sample_rate), "-f", "f32le", "pipe:1"],
        capture_output=True, check=True, **subprocess_hidden_kwargs(),
    )
    return np.frombuffer(result.stdout, dtype="<f4").reshape(-1, 2)


def _voice_track_sample_rate(paths):
    rate = 0
    for path in paths:
        if not path:
            continue
        try:
            rate = max(rate, sf.info(path).samplerate)
        except (OSError, RuntimeError):
            continue
    return rate or 16000


DEFAULT_TTS_TARGET_DBFS = -18.0


def normalize_tts_clip_loudness(
    clip_data: np.ndarray,
    *,
    target_dbfs: float = DEFAULT_TTS_TARGET_DBFS,
    min_gain_db: float = -12.0,
    max_gain_db: float = 10.0,
    peak_limit: float = 0.95,
    silence_threshold_dbfs: float = -40.0,
) -> np.ndarray:
    """Level a mono float32 TTS clip to ``target_dbfs`` using active-speech RMS.

    Ignores quiet regions below ``silence_threshold_dbfs`` so trailing silence
    never inflates background noise, clamps gain, and caps peak amplitude.
    """
    if clip_data is None or clip_data.size == 0:
        return clip_data
    data = np.asarray(clip_data, dtype=np.float32)
    threshold = 10.0 ** (float(silence_threshold_dbfs) / 20.0)
    active = data[np.abs(data) >= threshold]
    if active.size < max(1, int(data.size * 0.01)):
        return data
    rms = float(np.sqrt(np.mean(np.square(active, dtype=np.float64))))
    if rms <= 1e-6:
        return data
    current_dbfs = 20.0 * float(np.log10(rms))
    gain_db = max(float(min_gain_db), min(float(max_gain_db), float(target_dbfs) - current_dbfs))
    scaled = data * np.float32(10.0 ** (gain_db / 20.0))
    peak = float(np.max(np.abs(scaled)))
    limit = max(0.1, min(1.0, float(peak_limit)))
    if peak > limit:
        scaled = scaled * np.float32(limit / peak)
    return scaled


def _build_voice_track_streaming(
    *,
    segments: list,
    tts_wav_paths: list,
    output_wav_path: str,
    target_sr: int,
    linear_gain: float,
    balance_loudness: bool,
    total_samples: int,
) -> str:
    """Bounded-memory streaming placement for long dubbed timelines."""
    os.makedirs(os.path.dirname(os.path.abspath(output_wav_path)) or ".", exist_ok=True)
    tmp_path = f"{output_wav_path}.tmp_{os.getpid()}_{threading.get_ident()}.wav"
    window_frames = max(1, int(target_sr) * 30)
    est_bytes = max(0, int(total_samples)) * 2
    wav_format = "RF64" if est_bytes >= 3_800_000_000 else "WAV"

    entries = []
    for original_idx, (seg, wav_path) in enumerate(zip(segments, tts_wav_paths)):
        start_ms = int(float(seg.get("start", 0.0)) * 1000)
        start_sample = max(0, int(start_ms * target_sr / 1000))
        entries.append((start_sample, original_idx, seg, wav_path))
    entries.sort(key=lambda item: (item[0], item[1]))

    out_sf = None
    flushed_samples = 0
    buf = np.zeros(0, dtype=np.float32)
    success = False
    try:
        try:
            out_sf = sf.SoundFile(
                tmp_path,
                mode="w",
                samplerate=target_sr,
                channels=1,
                subtype="PCM_16",
                format=wav_format,
            )
        except Exception:
            if wav_format != "WAV":
                out_sf = sf.SoundFile(
                    tmp_path,
                    mode="w",
                    samplerate=target_sr,
                    channels=1,
                    subtype="PCM_16",
                    format="WAV",
                )
            else:
                raise

        def _write_clipped(frames: np.ndarray) -> None:
            if frames is None or len(frames) == 0:
                return
            for offset in range(0, len(frames), window_frames):
                part = np.array(frames[offset:offset + window_frames], dtype=np.float32, copy=True)
                np.clip(part, -1.0, 1.0, out=part)
                out_sf.write(part)

        def _write_zeros(count: int) -> None:
            remaining = max(0, int(count))
            while remaining > 0:
                n = min(remaining, window_frames)
                out_sf.write(np.zeros(n, dtype=np.float32))
                remaining -= n

        def _flush_until(target_sample: int) -> None:
            nonlocal flushed_samples, buf
            if target_sample < flushed_samples:
                target_sample = flushed_samples
            available_end = flushed_samples + len(buf)
            if target_sample <= available_end:
                n = target_sample - flushed_samples
                if n > 0:
                    _write_clipped(buf[:n])
                    if n < len(buf):
                        buf = np.ascontiguousarray(buf[n:], dtype=np.float32)
                    else:
                        buf = np.zeros(0, dtype=np.float32)
                    flushed_samples += n
                return
            if len(buf) > 0:
                _write_clipped(buf)
                flushed_samples += len(buf)
                buf = np.zeros(0, dtype=np.float32)
            pad = target_sample - flushed_samples
            _write_zeros(pad)
            flushed_samples += pad

        for start_sample, original_idx, seg, wav_path in entries:
            if not wav_path or not os.path.exists(wav_path):
                continue
            start_ms = int(float(seg.get("start", 0.0)) * 1000)
            end_ms = int(float(seg.get("end", 0.0)) * 1000)
            max_len = max(0, end_ms - start_ms)

            clip_data, _ = _read_audio_to_mono_float32(wav_path, target_sr=target_sr)
            if clip_data.size == 0:
                continue

            if balance_loudness:
                clip_data = normalize_tts_clip_loudness(clip_data)

            if linear_gain != 1.0:
                clip_data = clip_data * linear_gain

            clip_len_ms = int(round(len(clip_data) * 1000.0 / target_sr))

            if max_len > 0 and clip_len_ms < max_len:
                gap_ms = max_len - clip_len_ms
                clip_end_ms = start_ms + clip_len_ms
                if original_idx + 1 < len(segments):
                    next_start_ms = int(float(segments[original_idx + 1].get("start", 0.0)) * 1000)
                    next_gap = next_start_ms - clip_end_ms
                    if 0 < next_gap <= 20:
                        overlap_ms = 10
                        extend_ms = min(next_gap + overlap_ms, clip_len_ms)
                        fade_samples = int(extend_ms * target_sr / 1000)
                        if 0 < fade_samples <= len(clip_data):
                            fade_curve = np.linspace(1.0, 0.0, fade_samples, endpoint=True, dtype=np.float32)
                            clip_data[-fade_samples:] *= fade_curve
                        gap_ms = 0
                if gap_ms > 0:
                    fade_ms = min(gap_ms, 50)
                    fade_samples = int(fade_ms * target_sr / 1000)
                    if 0 < fade_samples <= len(clip_data):
                        fade_curve = np.linspace(1.0, 0.0, fade_samples, endpoint=True, dtype=np.float32)
                        clip_data[-fade_samples:] *= fade_curve

            _flush_until(start_sample)
            if len(buf) < len(clip_data):
                buf = np.pad(buf, (0, len(clip_data) - len(buf)))
            buf[:len(clip_data)] += clip_data

        if len(buf) > 0:
            _write_clipped(buf)
            flushed_samples += len(buf)
            buf = np.zeros(0, dtype=np.float32)
        if flushed_samples < total_samples:
            pad = total_samples - flushed_samples
            _write_zeros(pad)
            flushed_samples += pad

        try:
            out_sf.close()
        finally:
            out_sf = None
        os.replace(tmp_path, output_wav_path)
        success = True
        return output_wav_path
    finally:
        if out_sf is not None:
            try:
                out_sf.close()
            except Exception:
                pass
        if not success and os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass


def build_voice_track_from_srt_segments(
    *,
    segments: list,
    tts_wav_paths: list,
    output_wav_path: str,
    total_duration_ms: int | None = None,
    gain_db: float = 0.0,
    balance_loudness: bool = True,
) -> str:
    """
    Build a single voice track by placing each segment wav at its start time.

    Uses an in-place float32 numpy buffer to achieve O(N) performance and avoid
    large-scale memory reallocations on multi-hour media.
    segments: list of dicts {start: seconds, end: seconds, text: str}
    tts_wav_paths: list of wav paths aligned to segments index
    """
    if len(segments) != len(tts_wav_paths):
        raise ValueError("segments and tts_wav_paths length mismatch")

    target_sr = _voice_track_sample_rate(tts_wav_paths)
    linear_gain = 10.0 ** (gain_db / 20.0) if gain_db else 1.0

    if total_duration_ms is not None:
        init_duration_ms = max(0, int(total_duration_ms))
    else:
        max_end = 0.0
        for seg in segments:
            max_end = max(max_end, float(seg.get("end", 0.0)))
        init_duration_ms = int(max_end * 1000) + 500

    total_samples = int(init_duration_ms * target_sr / 1000)
    if total_samples > _mix_stream_threshold():
        return _build_voice_track_streaming(
            segments=segments,
            tts_wav_paths=tts_wav_paths,
            output_wav_path=output_wav_path,
            target_sr=target_sr,
            linear_gain=linear_gain,
            balance_loudness=balance_loudness,
            total_samples=total_samples,
        )
    base_buffer = np.zeros(max(0, total_samples), dtype=np.float32)

    for idx, (seg, wav_path) in enumerate(zip(segments, tts_wav_paths)):
        if not wav_path or not os.path.exists(wav_path):
            continue
        start_ms = int(float(seg.get("start", 0.0)) * 1000)
        end_ms = int(float(seg.get("end", 0.0)) * 1000)
        max_len = max(0, end_ms - start_ms)

        clip_data, _ = _read_audio_to_mono_float32(wav_path, target_sr=target_sr)
        if clip_data.size == 0:
            continue

        if balance_loudness:
            clip_data = normalize_tts_clip_loudness(clip_data)

        if linear_gain != 1.0:
            clip_data = clip_data * linear_gain

        clip_len_ms = int(round(len(clip_data) * 1000.0 / target_sr))

        if max_len > 0 and clip_len_ms < max_len:
            gap_ms = max_len - clip_len_ms
            clip_end_ms = start_ms + clip_len_ms
            if idx + 1 < len(segments):
                next_start_ms = int(float(segments[idx + 1].get("start", 0.0)) * 1000)
                next_gap = next_start_ms - clip_end_ms
                if 0 < next_gap <= 20:
                    overlap_ms = 10
                    extend_ms = min(next_gap + overlap_ms, clip_len_ms)
                    fade_samples = int(extend_ms * target_sr / 1000)
                    if 0 < fade_samples <= len(clip_data):
                        fade_curve = np.linspace(1.0, 0.0, fade_samples, endpoint=True, dtype=np.float32)
                        clip_data[-fade_samples:] *= fade_curve
                    gap_ms = 0
            if gap_ms > 0:
                fade_ms = min(gap_ms, 50)
                fade_samples = int(fade_ms * target_sr / 1000)
                if 0 < fade_samples <= len(clip_data):
                    fade_curve = np.linspace(1.0, 0.0, fade_samples, endpoint=True, dtype=np.float32)
                    clip_data[-fade_samples:] *= fade_curve

        start_sample = max(0, int(start_ms * target_sr / 1000))
        end_sample = start_sample + len(clip_data)

        if end_sample > base_buffer.size:
            pad_size = max(end_sample - base_buffer.size, target_sr)
            base_buffer = np.pad(base_buffer, (0, pad_size))

        base_buffer[start_sample:end_sample] += clip_data

    peak = float(np.max(np.abs(base_buffer))) if base_buffer.size else 0.0
    if peak > 1.0:
        base_buffer = (base_buffer / peak) * 0.999

    os.makedirs(os.path.dirname(output_wav_path) or ".", exist_ok=True)
    sf.write(output_wav_path, base_buffer, target_sr, subtype="PCM_16")
    return output_wav_path


def mix_voice_with_background(
    *,
    background_wav_path: str,
    voice_wav_path: str,
    output_wav_path: str,
    background_gain_db: float = 0.0,
    voice_gain_db: float = 0.0,
    ducking_mode: str = "off",
    ducking_segments: list | None = None,
    ducking_amount_db: float = 0.0,
    ducking_threshold: float = 0.015,
    ducking_ratio: float = 10.0,
    ducking_attack_ms: float = 15.0,
    ducking_release_ms: float = 350.0,
) -> str:
    if not os.path.exists(background_wav_path):
        raise FileNotFoundError(f"Background file not found: {background_wav_path}")
    if not os.path.exists(voice_wav_path):
        raise FileNotFoundError(f"Voice file not found: {voice_wav_path}")

    mode_key = str(ducking_mode or "off").strip().lower()
    if mode_key in {"timeline", "segments", "subtitle"}:
        _require_pydub()
        from pydub import AudioSegment

        bg = AudioSegment.from_file(background_wav_path).set_frame_rate(16000).set_channels(1)
        vc = AudioSegment.from_file(voice_wav_path).set_frame_rate(16000).set_channels(1)

        if background_gain_db:
            bg = bg + background_gain_db
        if voice_gain_db:
            vc = vc + voice_gain_db

        if len(vc) > len(bg):
            bg = bg + AudioSegment.silent(duration=(len(vc) - len(bg)), frame_rate=16000)
        elif len(bg) > len(vc):
            vc = vc + AudioSegment.silent(duration=(len(bg) - len(vc)), frame_rate=16000)

        ducking_ranges = _merge_ducking_ranges(
            segments=list(ducking_segments or []),
            audio_length_ms=len(bg),
            attack_ms=int(max(0.0, float(ducking_attack_ms))),
            release_ms=int(max(0.0, float(ducking_release_ms))),
        )
        ducked_bg = _apply_timeline_ducking(
            background_audio=bg,
            ducking_ranges=ducking_ranges,
            duck_amount_db=float(ducking_amount_db),
            attack_ms=int(max(0.0, float(ducking_attack_ms))),
            release_ms=int(max(0.0, float(ducking_release_ms))),
        )

        mixed = ducked_bg.overlay(vc)
        os.makedirs(os.path.dirname(output_wav_path) or ".", exist_ok=True)
        mixed.export(output_wav_path, format="wav")
        return output_wav_path

    if mode_key in {"auto", "duck", "ducking", "sidechain"}:
        ffmpeg = _ffmpeg_path()
        if not os.path.exists(ffmpeg):
            raise FileNotFoundError(f"FFmpeg not found at {ffmpeg}")

        os.makedirs(os.path.dirname(output_wav_path) or ".", exist_ok=True)
        bg_volume = f"volume={float(background_gain_db):+.2f}dB"
        voice_volume = f"volume={float(voice_gain_db):+.2f}dB"
        filter_complex = (
            f"[0:a]{bg_volume}[bg];"
            f"[1:a]{voice_volume},asplit=2[vc_sc][vc_mix];"
            f"[bg][vc_sc]sidechaincompress="
            f"threshold={max(0.0001, float(ducking_threshold)):.4f}:"
            f"ratio={max(1.0, float(ducking_ratio)):.2f}:"
            f"attack={max(0.0, float(ducking_attack_ms)):.1f}:"
            f"release={max(0.0, float(ducking_release_ms)):.1f}:"
            f"makeup=1[ducked];"
            "[ducked][vc_mix]amix=inputs=2:duration=longest:dropout_transition=0:normalize=0[mixed]"
        )
        cmd = [
            ffmpeg,
            "-y",
            "-i",
            background_wav_path,
            "-i",
            voice_wav_path,
            "-filter_complex",
            filter_complex,
            "-map",
            "[mixed]",
            "-ar",
            "16000",
            "-ac",
            "1",
            output_wav_path,
        ]
        proc = subprocess.run(cmd, capture_output=True, **subprocess_text_kwargs())
        if proc.returncode != 0:
            raise RuntimeError(f"FFmpeg ducking mix failed:\n{proc.stderr or proc.stdout}")
        return output_wav_path

    _require_pydub()
    from pydub import AudioSegment

    bg = AudioSegment.from_file(background_wav_path).set_frame_rate(16000).set_channels(1)
    vc = AudioSegment.from_file(voice_wav_path).set_frame_rate(16000).set_channels(1)

    if background_gain_db:
        bg = bg + background_gain_db
    if voice_gain_db:
        vc = vc + voice_gain_db

    # Ensure output covers the longer one
    if len(vc) > len(bg):
        bg = bg + AudioSegment.silent(duration=(len(vc) - len(bg)), frame_rate=16000)
    elif len(bg) > len(vc):
        vc = vc + AudioSegment.silent(duration=(len(bg) - len(vc)), frame_rate=16000)

    mixed = bg.overlay(vc)
    os.makedirs(os.path.dirname(output_wav_path) or ".", exist_ok=True)
    mixed.export(output_wav_path, format="wav")
    return output_wav_path


def mix_original_with_dub(
    *,
    original_wav_path: str,
    dub_wav_path: str,
    output_wav_path: str,
    original_gain_db: float = 0.0,
    dub_gain_db: float = 0.0,
) -> str:
    """Mix original audio (A1) with dub audio (A2) at specified gain levels."""
    if not os.path.exists(original_wav_path):
        raise FileNotFoundError(f"Original file not found: {original_wav_path}")
    if not os.path.exists(dub_wav_path):
        raise FileNotFoundError(f"Dub file not found: {dub_wav_path}")

    _require_pydub()
    from pydub import AudioSegment

    original = AudioSegment.from_file(original_wav_path).set_frame_rate(16000).set_channels(1)
    dub = AudioSegment.from_file(dub_wav_path).set_frame_rate(16000).set_channels(1)

    if original_gain_db:
        original = original + original_gain_db
    if dub_gain_db:
        dub = dub + dub_gain_db

    if len(dub) > len(original):
        original = original + AudioSegment.silent(duration=(len(dub) - len(original)), frame_rate=16000)
    elif len(original) > len(dub):
        dub = dub + AudioSegment.silent(duration=(len(original) - len(dub)), frame_rate=16000)

    mixed = original.overlay(dub)
    os.makedirs(os.path.dirname(output_wav_path) or ".", exist_ok=True)
    mixed.export(output_wav_path, format="wav")
    return output_wav_path


def build_ducking_windows(
    segments,
    *,
    attack_s: float = 0.15,
    release_s: float = 0.30,
) -> list[tuple[float, float]]:
    """Return sorted, merged ducking windows in seconds from subtitle segments."""
    intervals: list[tuple[float, float]] = []
    for seg in segments or []:
        if not isinstance(seg, dict):
            continue
        try:
            start = float(seg.get("start", 0.0) or 0.0)
            end = float(seg.get("end", start) or start)
        except (TypeError, ValueError):
            continue
        audio_end = seg.get("_audio_end")
        if not audio_end:
            metadata = seg.get("metadata")
            if isinstance(metadata, dict):
                audio_end = metadata.get("_audio_end")
        if audio_end:
            try:
                audio_end_value = float(audio_end)
            except (TypeError, ValueError):
                audio_end_value = float("nan")
            if math.isfinite(audio_end_value):
                end = max(end, audio_end_value)
        if not math.isfinite(start) or not math.isfinite(end) or end <= start:
            continue
        intervals.append((start, end))
    intervals.sort(key=lambda item: (item[0], item[1]))
    merge_gap = max(0.0, float(attack_s) + float(release_s))
    merged: list[tuple[float, float]] = []
    for start, end in intervals:
        if merged and start <= merged[-1][1] + merge_gap:
            prev_start, prev_end = merged[-1]
            merged[-1] = (prev_start, max(prev_end, end))
        else:
            merged.append((start, end))
    return merged


def apply_ducking_envelope_np(
    audio,
    sample_rate: int,
    *,
    track_start_s: float = 0.0,
    duck_windows: list[tuple[float, float]],
    duck_db: float = -10.0,
    attack_s: float = 0.15,
    release_s: float = 0.30,
):
    """Apply a smooth piecewise-linear ducking envelope to mono/stereo audio."""
    if audio is None or len(audio) == 0 or not duck_windows or float(duck_db) >= -0.1 or sample_rate <= 0:
        return audio
    duck_db = max(-30.0, min(0.0, float(duck_db)))
    duck_gain = float(10.0 ** (duck_db / 20.0))
    env = np.ones(len(audio), dtype=np.float32)
    n_samples = len(audio)
    duration = n_samples / float(sample_rate)
    attack = max(0.0, float(attack_s))
    release = max(0.0, float(release_s))

    def _index(seconds: float) -> int:
        return max(0, min(n_samples, int(round(seconds * sample_rate))))

    for w_start, w_end in duck_windows:
        r_start = float(w_start) - float(track_start_s)
        r_end = float(w_end) - float(track_start_s)
        a_start = r_start - attack
        d_end = r_end + release
        if d_end <= 0.0 or a_start >= duration:
            continue
        # Attack ramp: 1.0 -> duck_gain over [a_start, r_start].
        if r_start > a_start:
            i0, i1 = _index(a_start), _index(r_start)
            if i1 > i0:
                t = np.arange(i0, i1, dtype=np.float64) / float(sample_rate)
                frac = np.clip((t - a_start) / (r_start - a_start), 0.0, 1.0)
                ramp = 1.0 + (duck_gain - 1.0) * frac
                env[i0:i1] = np.minimum(env[i0:i1], ramp.astype(np.float32))
        # Hold region: duck_gain over [r_start, r_end].
        i0, i1 = _index(r_start), _index(max(r_start, r_end))
        if i1 > i0:
            env[i0:i1] = np.minimum(env[i0:i1], duck_gain)
        # Release ramp: duck_gain -> 1.0 over [r_end, d_end].
        if d_end > r_end:
            i0, i1 = _index(r_end), _index(d_end)
            if i1 > i0:
                t = np.arange(i0, i1, dtype=np.float64) / float(sample_rate)
                frac = np.clip((t - r_end) / (d_end - r_end), 0.0, 1.0)
                ramp = duck_gain + (1.0 - duck_gain) * frac
                env[i0:i1] = np.minimum(env[i0:i1], ramp.astype(np.float32))

    if audio.ndim == 2:
        result = audio * env[:, None]
    else:
        result = audio * env
    return result.astype(np.float32)


def _build_track_warp_info(warps: list, effective_source_duration_s: float) -> dict:
    """Precompile time-warp plan and cut points for one source audio track."""
    from app.services.time_warp_service import TimeWarpService

    norm_warps = TimeWarpService.normalize_warps(warps)
    warp_plan = TimeWarpService.compile_plan(norm_warps)
    source_duration_s = max(0.0, float(effective_source_duration_s or 0.0))
    warped_duration_s = TimeWarpService.media_to_timeline_time(source_duration_s, warp_plan)
    cut_times = {0.0, warped_duration_s}
    shift = 0.0
    for warp in sorted(norm_warps, key=lambda w: float(w.get("media_start", w.get("time", 0.0)))):
        added = float(warp.get("duration", 0.0))
        if added <= 0:
            continue
        if warp.get("type", "freeze") == "slow":
            media_start = float(warp.get("media_start", warp.get("time", 0.0)))
            media_end = float(warp.get("media_end", media_start))
            start = media_start + shift
            end = start + max(0.001, media_end - media_start) + added
        else:
            start = float(warp.get("time", 0.0)) + shift
            end = start + added
        cut_times.update(t for t in (start, end) if 0.0 < t < warped_duration_s)
        shift += added
    return {
        "norm_warps": norm_warps,
        "warp_plan": warp_plan,
        "warped_duration_s": max(0.0, float(warped_duration_s)),
        "cut_times": tuple(sorted(cut_times)),
    }


def _render_warped_track_chunk(
    info: dict,
    warp_info: dict,
    ov_start: int,
    ov_end: int,
    sample_rate: int,
    channels: int,
    *,
    is_cancelled=None,
) -> np.ndarray:
    """Render one bounded-memory chunk for a time-warped track."""
    from app.services.time_warp_service import TimeWarpService

    n_out = max(0, int(ov_end - ov_start))
    if channels == 1:
        out_data = np.zeros((n_out,), dtype=np.float32)
        empty_clip = np.empty(0, dtype=np.float32)
    else:
        out_data = np.zeros((n_out, channels), dtype=np.float32)
        empty_clip = np.empty((0, channels), dtype=np.float32)
    if n_out <= 0:
        return out_data

    track_start_frame = int(info["track_start_frame"])
    plan = warp_info["warp_plan"]
    cut_times = warp_info["cut_times"]
    tl_start_s = (ov_start - track_start_frame) / float(sample_rate)
    tl_end_s = (ov_end - track_start_frame) / float(sample_rate)
    if tl_end_s <= tl_start_s:
        return out_data

    sub_cuts = [float(tl_start_s)]
    for cut in cut_times:
        cut_val = float(cut)
        if tl_start_s < cut_val < tl_end_s:
            sub_cuts.append(cut_val)
    sub_cuts.append(float(tl_end_s))
    sub_cuts = sorted(set(sub_cuts))
    if len(sub_cuts) < 2:
        return out_data

    endpoints = [TimeWarpService.timeline_to_media_time(t, plan) for t in sub_cuts]
    m_min = max(0.0, min(endpoints))
    m_max = max(0.0, max(endpoints)) + 2.0 / float(sample_rate)
    want_frames = int(math.ceil(max(0.0, m_max - m_min) * sample_rate)) + 4
    trim_offset_s = 0.0 if info.get("loop") else float(info.get("source_start_s", 0.0))

    clip = empty_clip
    reader = None
    try:
        reader = _StreamingTrackReader(
            info["path"],
            sample_rate,
            channels,
            seek_s=trim_offset_s + m_min,
        )
        clip = reader.read(max(0, want_frames))
    except Exception:
        clip = empty_clip
    finally:
        if reader is not None:
            try:
                reader.close()
            except Exception:
                pass
    clip = np.asarray(clip, dtype=np.float32)
    if clip.ndim == 0 or clip.size == 0:
        clip = empty_clip

    frame_offset = ov_start - track_start_frame
    for sub_s, sub_e in zip(sub_cuts, sub_cuts[1:]):
        if is_cancelled and is_cancelled():
            raise InterruptedError("Export canceled")
        if sub_e <= sub_s:
            continue
        out_lo = int(round(sub_s * sample_rate)) - frame_offset
        out_hi = int(round(sub_e * sample_rate)) - frame_offset
        out_lo = max(0, min(n_out, out_lo))
        out_hi = max(0, min(n_out, out_hi))
        if out_hi <= out_lo:
            continue
        src_s = TimeWarpService.timeline_to_media_time(sub_s, plan) - m_min
        src_e = TimeWarpService.timeline_to_media_time(sub_e, plan) - m_min
        src_start = max(0, int(round(src_s * sample_rate)))
        src_end = max(0, int(round(src_e * sample_rate)))
        clip_seg = clip[src_start:src_end]
        count = out_hi - out_lo
        if count <= 0 or len(clip_seg) == 0:
            continue
        positions = np.linspace(0, len(clip_seg) - 1, count)
        frames = np.arange(len(clip_seg))
        if channels == 1:
            if clip_seg.ndim > 1:
                clip_seg = clip_seg.reshape(-1)
            out_data[out_lo:out_hi] = np.interp(positions, frames, clip_seg)
        else:
            if clip_seg.ndim == 1:
                clip_seg = clip_seg.reshape(-1, 1)
            if clip_seg.shape[1] == 1:
                clip_seg = np.repeat(clip_seg, 2, axis=1)
            out_data[out_lo:out_hi, :] = np.column_stack([
                np.interp(positions, frames, channel) for channel in clip_seg.T[:channels]
            ])
    return out_data


def _apply_soft_limiter(buf: np.ndarray) -> np.ndarray:
    if buf.size:
        knee = np.float32(0.85)
        headroom = np.float32(0.14)
        abs_buf = np.abs(buf)
        over = abs_buf > knee
        if np.any(over):
            buf[over] = np.sign(buf[over]) * (
                knee + headroom * np.tanh((abs_buf[over] - knee) / headroom)
            )
    np.clip(buf, -1.0, 1.0, out=buf)
    return buf


def _mix_audio_tracks_streaming(
    *,
    normalized_tracks: list,
    output_wav_path: str,
    sample_rate: int,
    channels: int,
    prevent_clipping: bool,
    ducking_segments,
    ducking_amount_db: float,
    ducking_attack_s: float,
    ducking_release_s: float,
    est_max_end_ms: int,
    on_progress=None,
    is_cancelled=None,
    window_start_s: float | None = None,
    window_duration_s: float | None = None,
    precompiled_warps=None,
) -> str:
    windowed = window_start_s is not None and window_duration_s is not None
    if windowed:
        mix_start_frame = max(0, int(round(float(window_start_s) * sample_rate)))
        mix_total_frames = max(1, int(round(float(window_duration_s) * sample_rate)))
    else:
        mix_start_frame = 0
        mix_total_frames = max(1, int(est_max_end_ms * sample_rate / 1000))
    mix_end_frame = mix_start_frame + mix_total_frames
    chunk_frames = max(sample_rate, sample_rate * 10)

    est_bytes = mix_total_frames * channels * 2
    wav_format = "RF64" if est_bytes >= 3_800_000_000 else "WAV"

    duck_windows = (
        build_ducking_windows(ducking_segments, attack_s=ducking_attack_s, release_s=ducking_release_s)
        if (ducking_segments and float(ducking_amount_db) < -0.1)
        else []
    )

    track_infos = []
    for track_idx, (raw, path, volume, start_ms, end_ms, source_start_ms) in enumerate(normalized_tracks):
        probed_ms = _probe_audio_duration_ms(path)
        loop_flag = bool(raw.get("loop", False) and end_ms > start_ms)
        warps = raw.get("time_warps") or []
        warp_info = None
        if warps:
            if (
                precompiled_warps is not None
                and track_idx < len(precompiled_warps)
                and precompiled_warps[track_idx] is not None
            ):
                warp_info = precompiled_warps[track_idx]
            else:
                probed_dur_s = max(0.0, probed_ms / 1000.0)
                source_start_s = source_start_ms / 1000.0
                effective_source_s = (
                    probed_dur_s if loop_flag else max(0.0, probed_dur_s - source_start_s)
                )
                warp_info = _build_track_warp_info(warps, effective_source_s)
        track_start_frame = start_ms * sample_rate // 1000
        if end_ms > start_ms:
            track_end_ms = end_ms
        elif warp_info is not None:
            track_end_ms = start_ms + int(round(warp_info["warped_duration_s"] * 1000.0))
        else:
            track_end_ms = start_ms + max(0, probed_ms - source_start_ms)
        track_end_frame = track_end_ms * sample_rate // 1000
        if track_end_frame <= track_start_frame:
            continue
        track_infos.append({
            "path": path,
            "volume": float(volume),
            "track_start_frame": track_start_frame,
            "track_end_frame": track_end_frame,
            "source_start_s": source_start_ms / 1000.0,
            "loop": loop_flag,
            "probed_dur_s": max(0.0, probed_ms / 1000.0),
            "duck": bool(raw.get("duck", False)),
            "warps": warp_info,
        })

    os.makedirs(os.path.dirname(os.path.abspath(output_wav_path)) or ".", exist_ok=True)
    tmp_path = f"{output_wav_path}.tmp_{os.getpid()}_{threading.get_ident()}.wav"
    out_sf = None
    readers = [None] * len(track_infos)
    success = False
    has_audio = False
    try:
        try:
            out_sf = sf.SoundFile(
                tmp_path,
                mode="w",
                samplerate=sample_rate,
                channels=channels,
                subtype="PCM_16",
                format=wav_format,
            )
        except Exception:
            if wav_format != "WAV":
                out_sf = sf.SoundFile(
                    tmp_path,
                    mode="w",
                    samplerate=sample_rate,
                    channels=channels,
                    subtype="PCM_16",
                    format="WAV",
                )
            else:
                raise

        chunk_start = mix_start_frame
        processed = 0
        while chunk_start < mix_end_frame:
            if is_cancelled and is_cancelled():
                raise InterruptedError("Export canceled")
            chunk_end = min(chunk_start + chunk_frames, mix_end_frame)
            n_frames = chunk_end - chunk_start
            if channels == 1:
                mix_buf = np.zeros((n_frames,), dtype=np.float32)
            else:
                mix_buf = np.zeros((n_frames, channels), dtype=np.float32)

            for idx, info in enumerate(track_infos):
                t_start = info["track_start_frame"]
                t_end = info["track_end_frame"]
                if chunk_end <= t_start or chunk_start >= t_end:
                    continue
                ov_start = max(chunk_start, t_start)
                ov_end = min(chunk_end, t_end)
                if ov_end <= ov_start:
                    if chunk_end >= t_end and readers[idx] is not None:
                        try:
                            readers[idx].close()
                        except Exception:
                            pass
                        readers[idx] = None
                    continue

                warp_info = info.get("warps")
                if warp_info is not None:
                    chunk_data = _render_warped_track_chunk(
                        info,
                        warp_info,
                        ov_start,
                        ov_end,
                        sample_rate,
                        channels,
                        is_cancelled=is_cancelled,
                    )
                    got = len(chunk_data)
                else:
                    reader = readers[idx]
                    if reader is None:
                        seek_s = info["source_start_s"] + max(0.0, (chunk_start - t_start) / float(sample_rate))
                        if info["loop"] and info["probed_dur_s"] > 0.0:
                            seek_s = seek_s % info["probed_dur_s"]
                        try:
                            reader = _StreamingTrackReader(
                                info["path"],
                                sample_rate,
                                channels,
                                seek_s=seek_s,
                                loop=info["loop"],
                                track_duration_s=info["probed_dur_s"],
                            )
                        except Exception:
                            reader = None
                        readers[idx] = reader
                    if reader is None:
                        continue
                    want = ov_end - ov_start
                    chunk_data = reader.read(want)
                    got = len(chunk_data)
                    if chunk_end >= t_end:
                        try:
                            reader.close()
                        except Exception:
                            pass
                        readers[idx] = None
                if got > 0:
                    chunk_data = np.asarray(chunk_data, dtype=np.float32)
                    gain = info["volume"] / 100.0
                    if abs(gain - 1.0) > 0.001:
                        chunk_data = chunk_data * np.float32(gain)
                    if duck_windows and info["duck"]:
                        chunk_data = apply_ducking_envelope_np(
                            chunk_data,
                            sample_rate,
                            track_start_s=ov_start / float(sample_rate),
                            duck_windows=duck_windows,
                            duck_db=float(ducking_amount_db),
                            attack_s=ducking_attack_s,
                            release_s=ducking_release_s,
                        )
                    offset = ov_start - chunk_start
                    take = min(got, n_frames - offset)
                    if take > 0:
                        if channels == 1:
                            mono_chunk = chunk_data.reshape(-1) if chunk_data.ndim > 1 else chunk_data
                            mix_buf[offset:offset + take] += mono_chunk[:take]
                        else:
                            mix_buf[offset:offset + take, :] += chunk_data[:take]
                        has_audio = True

            if prevent_clipping:
                _apply_soft_limiter(mix_buf)
            else:
                np.clip(mix_buf, -1.0, 1.0, out=mix_buf)
            out_sf.write(mix_buf)
            processed += n_frames
            if callable(on_progress):
                on_progress(int(min(100, round(100.0 * processed / mix_total_frames))))
            chunk_start = chunk_end

        if not has_audio and not windowed:
            raise ValueError("Active audio tracks contain no audio.")
        try:
            out_sf.close()
        finally:
            out_sf = None
        os.replace(tmp_path, output_wav_path)
        success = True
        return output_wav_path
    finally:
        for idx, reader in enumerate(readers):
            if reader is not None:
                try:
                    reader.close()
                except Exception:
                    pass
                readers[idx] = None
        if out_sf is not None:
            try:
                out_sf.close()
            except Exception:
                pass
        if not success and os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass


def mix_audio_tracks(
    *,
    tracks: list[dict],
    output_wav_path: str,
    total_duration_ms: int | None = None,
    sample_rate: int = 16000,
    channels: int = 1,
    prevent_clipping: bool = True,
    ducking_segments=None,
    ducking_amount_db: float = 0.0,
    ducking_attack_s: float = 0.15,
    ducking_release_s: float = 0.30,
    on_progress=None,
    is_cancelled=None,
    window_start_s: float | None = None,
    window_duration_s: float | None = None,
) -> str:
    """Mix timeline audio tracks into one PCM WAV.

    Each track dictionary accepts ``path``, ``volume`` (percentage),
    ``muted``, ``start``/``end`` (seconds), ``source_start`` (seconds), and
    ``loop``, and ``time_warps`` for original source audio. This compositor is used
    by both preview and export so the track-volume controls have one meaning.
    A track with volume <= 0 or muted=True is skipped without opening its
    source file.  ``loop`` is useful for music beds that are shorter than the
    video; voice/original tracks should leave it false.
    """
    if channels not in (1, 2):
        raise ValueError("Timeline mixing supports mono or stereo.")
    normalized_tracks = []
    max_end_ms = max(0, int(total_duration_ms or 0))
    for raw in list(tracks or []):
        if not isinstance(raw, dict):
            continue
        path = str(raw.get("path", "") or "").strip()
        if not path or not os.path.exists(path):
            continue
        if bool(raw.get("muted", False)):
            continue
        try:
            volume = max(0.0, min(200.0, float(raw.get("volume", 100.0))))
        except (TypeError, ValueError):
            volume = 100.0
        if volume <= 0.0:
            continue
        try:
            start_ms = max(0, round(float(raw.get("start", 0.0) or 0.0) * 1000.0))
        except (TypeError, ValueError):
            start_ms = 0
        try:
            end_ms = max(0, round(float(raw.get("end", 0.0) or 0.0) * 1000.0))
        except (TypeError, ValueError):
            end_ms = 0
        try:
            source_start_ms = max(0, round(float(raw.get("source_start", 0.0) or 0.0) * 1000.0))
        except (TypeError, ValueError):
            source_start_ms = 0
        normalized_tracks.append((raw, path, volume, start_ms, end_ms, source_start_ms))

    if not normalized_tracks:
        raise ValueError("No active audio tracks to mix.")

    precompiled_warps = []
    est_max_end_ms = max_end_ms
    for raw, path, volume, start_ms, end_ms, source_start_ms in normalized_tracks:
        warps = raw.get("time_warps") or []
        probed_ms = None
        warp_info = None
        if warps:
            probed_ms = _probe_audio_duration_ms(path)
            loop_flag = bool(raw.get("loop", False) and end_ms > start_ms)
            probed_dur_s = max(0.0, probed_ms / 1000.0)
            source_start_s = source_start_ms / 1000.0
            effective_source_s = (
                probed_dur_s if loop_flag else max(0.0, probed_dur_s - source_start_s)
            )
            warp_info = _build_track_warp_info(warps, effective_source_s)
        precompiled_warps.append(warp_info)
        if end_ms > start_ms:
            track_end_ms = end_ms
        else:
            if probed_ms is None:
                probed_ms = _probe_audio_duration_ms(path)
            if warp_info is not None:
                track_end_ms = start_ms + int(round(warp_info["warped_duration_s"] * 1000.0))
            else:
                track_end_ms = start_ms + max(0, probed_ms - source_start_ms)
        if track_end_ms > est_max_end_ms:
            est_max_end_ms = track_end_ms

    windowed = window_start_s is not None and window_duration_s is not None
    if windowed or (
        int(est_max_end_ms * sample_rate / 1000) * channels > _mix_stream_threshold()
    ):
        return _mix_audio_tracks_streaming(
            normalized_tracks=normalized_tracks,
            output_wav_path=output_wav_path,
            sample_rate=sample_rate,
            channels=channels,
            prevent_clipping=prevent_clipping,
            ducking_segments=ducking_segments,
            ducking_amount_db=ducking_amount_db,
            ducking_attack_s=ducking_attack_s,
            ducking_release_s=ducking_release_s,
            est_max_end_ms=est_max_end_ms,
            on_progress=on_progress,
            is_cancelled=is_cancelled,
            window_start_s=window_start_s,
            window_duration_s=window_duration_s,
            precompiled_warps=precompiled_warps,
        )

    shape = () if channels == 1 else (2,)
    base_buffer = np.zeros((int(max_end_ms * sample_rate / 1000), *shape), dtype=np.float32)
    duck_windows = (
        build_ducking_windows(ducking_segments, attack_s=ducking_attack_s, release_s=ducking_release_s)
        if (ducking_segments and float(ducking_amount_db) < -0.1)
        else []
    )
    has_audio = False
    for raw, path, volume, start_ms, end_ms, source_start_ms in normalized_tracks:
        start_sample = start_ms * sample_rate // 1000
        audio = (_read_audio_to_mono_float32(path, target_sr=sample_rate)[0] if channels == 1
                 else _read_stereo_audio(path, sample_rate))
        loop = bool(raw.get("loop", False) and end_ms > start_ms)
        source_start_samples = source_start_ms * sample_rate // 1000
        if source_start_samples > 0 and not loop:
            if source_start_samples < len(audio):
                audio = audio[source_start_samples:]
            else:
                continue
        if len(audio) == 0:
            continue

        warps = raw.get("time_warps") or []
        if warps:
            from app.services.time_warp_service import TimeWarpService

            warps = TimeWarpService.normalize_warps(warps)
            plan = TimeWarpService.compile_plan(warps)

            # Only source audio is warped; dubbed files already follow timeline time.
            duration = TimeWarpService.media_to_timeline_time(len(audio) / sample_rate, plan)
            cut_times = {0.0, duration}
            shift = 0.0
            for warp in sorted(warps, key=lambda w: float(w.get("media_start", w.get("time", 0.0)))):
                added = float(warp.get("duration", 0.0))
                if added <= 0:
                    continue
                if warp.get("type", "freeze") == "slow":
                    media_start = float(warp.get("media_start", warp.get("time", 0.0)))
                    media_end = float(warp.get("media_end", media_start))
                    start = media_start + shift
                    end = start + max(0.001, media_end - media_start) + added
                else:
                    start = float(warp.get("time", 0.0)) + shift
                    end = start + added
                cut_times.update(t for t in (start, end) if 0.0 < t < duration)
                shift += added

            warped_audio = np.zeros((int(round(duration * sample_rate)), *shape), dtype=np.float32)
            cuts = sorted(cut_times)
            for start, end in zip(cuts, cuts[1:]):
                out_start, out_end = int(round(start * sample_rate)), int(round(end * sample_rate))
                src_start = int(round(TimeWarpService.timeline_to_media_time(start, plan) * sample_rate))
                src_end = int(round(TimeWarpService.timeline_to_media_time(end, plan) * sample_rate))
                clip = audio[src_start:src_end]
                count = out_end - out_start
                if count > 0 and len(clip) > 0:
                    positions = np.linspace(0, len(clip) - 1, count)
                    frames = np.arange(len(clip))
                    warped_audio[out_start:out_end] = (
                        np.interp(positions, frames, clip) if channels == 1 else
                        np.column_stack([np.interp(positions, frames, channel) for channel in clip.T])
                    )
            audio = warped_audio

        requested_samples = max(0, end_ms * sample_rate // 1000 - start_sample)
        if loop and requested_samples > 0 and len(audio) > 0:
            offset = source_start_samples % len(audio)
            first = audio[offset:offset + requested_samples]
            remaining = requested_samples - len(first)
            if remaining > 0:
                repeats, last = divmod(remaining, len(audio))
                middle = np.tile(audio, (repeats, 1) if shape else repeats) if repeats else audio[:0]
                audio = np.concatenate((first, middle, audio[:last]), axis=0)
            else:
                audio = first
        elif requested_samples > 0 and len(audio) > requested_samples:
            audio = audio[:requested_samples]

        linear_gain = float(volume / 100.0)
        if abs(linear_gain - 1.0) > 0.001:
            audio = audio * linear_gain
        if duck_windows and bool(raw.get("duck", False)):
            audio = apply_ducking_envelope_np(
                audio,
                sample_rate,
                track_start_s=start_ms / 1000.0,
                duck_windows=duck_windows,
                duck_db=float(ducking_amount_db),
                attack_s=ducking_attack_s,
                release_s=ducking_release_s,
            )

        render_end_ms = start_ms + int(len(audio) * 1000 / sample_rate)
        max_end_ms = max(max_end_ms, render_end_ms, end_ms)
        end_sample = start_sample + len(audio)
        required = max(end_sample, int(max_end_ms * sample_rate / 1000))
        if required > len(base_buffer):
            padding = [(0, required - len(base_buffer))] + [(0, 0)] * len(shape)
            base_buffer = np.pad(base_buffer, padding)
        base_buffer[start_sample:end_sample] += audio
        has_audio = True

    if not has_audio or max_end_ms <= 0:
        raise ValueError("Active audio tracks contain no audio.")
    base_buffer = base_buffer[:int(max_end_ms * sample_rate / 1000)]

    if prevent_clipping:
        _apply_soft_limiter(base_buffer)
    else:
        np.clip(base_buffer, -1.0, 1.0, out=base_buffer)

    return _atomic_write_wav(output_wav_path, base_buffer, sample_rate)


def mix_pcm_block(blocks: list[np.ndarray], gains: list[float], *, soft_limit: bool = False) -> np.ndarray:
    """Mix multiple 1D float32 PCM audio blocks using linear gains and output clipping [-1.0, 1.0].

    All input blocks must have the same length. Input blocks are never mutated in-place.
    When ``soft_limit`` is True, peaks above 0.85 are smoothly limited with tanh headroom
    instead of hard clipping.
    """
    if not blocks:
        return np.empty(0, dtype=np.float32)

    if len(blocks) != len(gains):
        raise ValueError(f"Count mismatch: {len(blocks)} blocks and {len(gains)} gains")

    block_len = len(blocks[0])
    for b in blocks[1:]:
        if len(b) != block_len:
            raise ValueError(f"Block length mismatch: expected {block_len}, got {len(b)}")

    out = np.zeros(block_len, dtype=np.float32)
    for block, gain in zip(blocks, gains):
        g = float(gain)
        if abs(g) < 1e-6:
            continue
        clean_block = np.nan_to_num(block, copy=True, nan=0.0, posinf=1.0, neginf=-1.0)
        out += clean_block * g

    if soft_limit:
        knee = 0.85
        headroom = 0.14
        abs_out = np.abs(out)
        mask = abs_out > knee
        if np.any(mask):
            out = out.copy()
            out[mask] = np.sign(out[mask]) * (knee + headroom * np.tanh((abs_out[mask] - knee) / headroom))
    np.clip(out, -1.0, 1.0, out=out)
    return out


def patch_audio_segment_inplace(
    output_wav_path: str,
    start_seconds: float,
    duration_seconds: float,
    new_segment_wav_path: str | None = None,
    target_sr: int | None = None,
    balance_loudness: bool = True,
) -> bool:
    """Patch a segment in a 16-bit PCM mono WAV file in-place without rewriting the entire file.

    - If new_segment_wav_path is None or empty: fills the duration with silence (0x00).
    - If new_segment_wav_path is provided: reads audio at target_sr, converts to 16-bit PCM,
      and writes it at the target byte offset.
    Returns True if successfully patched, False otherwise.
    """
    if not output_wav_path or not os.path.exists(output_wav_path):
        return False
    if duration_seconds <= 0 and not new_segment_wav_path:
        return False

    try:
        with wave.open(output_wav_path, "rb") as wav:
            if wav.getnchannels() != 1 or wav.getsampwidth() != 2:
                return False
            if target_sr is not None and target_sr != wav.getframerate():
                return False
            target_sr = wav.getframerate()
        with open(output_wav_path, "r+b") as f:
            # Locate the 'data' chunk in the RIFF WAV header
            f.seek(12)
            data_offset = -1
            data_size = 0
            while True:
                chunk_header = f.read(8)
                if len(chunk_header) < 8:
                    break
                chunk_id = chunk_header[:4]
                chunk_len = int.from_bytes(chunk_header[4:], "little")
                if chunk_id == b"data":
                    data_offset = f.tell()
                    data_size = chunk_len
                    break
                f.seek(chunk_len, 1)

            if data_offset < 0:
                # Fallback to standard 44-byte WAV header
                data_offset = 44

            byte_offset = data_offset + int(round(max(0.0, float(start_seconds)) * target_sr)) * 2

            if new_segment_wav_path and os.path.exists(new_segment_wav_path):
                clip_data, _ = _read_audio_to_mono_float32(new_segment_wav_path, target_sr=target_sr)
                if clip_data.size > 0:
                    if balance_loudness:
                        clip_data = normalize_tts_clip_loudness(clip_data)
                    pcm_int16 = np.clip(clip_data * 32767.0, -32768, 32767).astype(np.int16)
                    pcm_bytes = pcm_int16.tobytes()
                else:
                    target_bytes = int(round(float(duration_seconds) * target_sr)) * 2
                    pcm_bytes = b"\x00" * max(0, target_bytes)
            else:
                target_bytes = int(round(float(duration_seconds) * target_sr)) * 2
                pcm_bytes = b"\x00" * max(0, target_bytes)

            if pcm_bytes:
                f.seek(byte_offset)
                f.write(pcm_bytes)
                f.flush()
            return True
    except Exception as exc:
        print(f"[AudioMixer] patch_audio_segment_inplace error: {exc}")
        return False


