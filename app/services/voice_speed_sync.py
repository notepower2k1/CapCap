"""Global voice speaking-rate calibration and per-speaker base-speed sync.

Measures each voice on a shared calibration sentence at speed=1.0, trims
leading/trailing silence, caches the measured units/sec globally under
models/voice_speed_cache.json, and computes safe speedup multipliers so
slower voices match the chosen baseline before global speed or Fit Voice.
"""

from __future__ import annotations

import array
import hashlib
import json
import math
import os
import re
import statistics
import tempfile
import wave
from pathlib import Path
from typing import Callable

from runtime_paths import models_path, temp_path

CALIBRATION_VERSION = "v1"
CALIBRATION_TEXT_VI = (
    "Hôm nay thời tiết rất dễ chịu, chúng ta cùng kiểm tra tốc độ đọc "
    "tự nhiên của từng giọng nói nhé."
)
CALIBRATION_TEXT_DEFAULT = (
    "Today the weather is quite pleasant, let us check the natural "
    "speaking speed of each voice."
)

MIN_BASE_SPEED = 0.5
MAX_BASE_SPEED = 2.0
AUTO_MIN_MULTIPLIER = 1.0
AUTO_MAX_MULTIPLIER = 1.30
DEFAULT_SYNC_MODE = "auto"


def calibration_text_for_language(language: str = "vi") -> str:
    code = str(language or "vi").strip().lower().split("-")[0]
    if code == "vi":
        return CALIBRATION_TEXT_VI
    return CALIBRATION_TEXT_DEFAULT


def clamp_base_speed(value, *, default: float = 1.0) -> float:
    try:
        numeric = float(value)
    except (TypeError, ValueError):
        numeric = float(default)
    if not math.isfinite(numeric):
        numeric = float(default)
    return round(max(MIN_BASE_SPEED, min(MAX_BASE_SPEED, numeric)), 2)


def count_spoken_units(text: str) -> int:
    tokens = [tok for tok in re.split(r"\s+", str(text or "").strip()) if re.search(r"\w", tok)]
    return max(1, len(tokens))


def default_cache_path() -> Path:
    return Path(models_path("voice_speed_cache.json"))


def _file_quick_hash(path: str | Path) -> str:
    target = Path(path)
    if not target.is_file():
        return ""
    stat = target.stat()
    digest = hashlib.sha1()
    digest.update(f"{stat.st_size}:{int(stat.st_mtime_ns)}".encode("utf-8"))
    with target.open("rb") as handle:
        head = handle.read(65536)
        digest.update(head)
        if stat.st_size > 65536:
            handle.seek(max(0, stat.st_size - 65536))
            digest.update(handle.read(65536))
    return digest.hexdigest()[:16]


def voice_cache_key(voice_name: str, *, target_language: str = "vi") -> str:
    raw = str(voice_name or "").strip()
    lang = str(target_language or "vi").strip().lower().split("-")[0] or "vi"
    parts = [CALIBRATION_VERSION, f"lang={lang}", f"voice={raw}"]
    lower = raw.lower()
    if lower.startswith("omnivoice:"):
        try:
            from engines.omnivoice_tts import voice_fingerprint
            parts.append("ov=" + str(voice_fingerprint(raw)))
        except Exception:
            pass
    elif lower.startswith("vieneu_clone:"):
        try:
            from vieneu_tts import list_vieneu_cloned_voices
            for entry in list_vieneu_cloned_voices():
                if str(entry.get("id") or "") == raw:
                    ref_audio = str(entry.get("ref_audio") or "")
                    ref_text = str(entry.get("ref_text") or "")
                    parts.append("ref=" + _file_quick_hash(ref_audio))
                    parts.append("txt=" + hashlib.sha1(ref_text.encode("utf-8")).hexdigest()[:12])
                    break
        except Exception:
            pass
    return hashlib.sha1("|".join(parts).encode("utf-8")).hexdigest()


def is_paid_remote_voice(voice_name: str) -> bool:
    return str(voice_name or "").strip().lower().startswith("elevenlabs:")


def load_speed_cache(cache_path: str | Path | None = None) -> dict[str, dict]:
    path = Path(cache_path) if cache_path is not None else default_cache_path()
    if not path.is_file():
        return {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        entries = payload.get("voices") if isinstance(payload, dict) else None
        if isinstance(entries, dict):
            return {str(k): dict(v) for k, v in entries.items() if isinstance(v, dict)}
    except Exception:
        pass
    return {}


def save_speed_cache(entries: dict[str, dict], cache_path: str | Path | None = None) -> None:
    path = Path(cache_path) if cache_path is not None else default_cache_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {"version": CALIBRATION_VERSION, "voices": entries}
    tmp_file = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=str(path.parent),
            prefix=".voice_speed_cache_",
            suffix=".tmp",
            delete=False,
        ) as handle:
            tmp_file = handle.name
            json.dump(payload, handle, ensure_ascii=False, indent=2)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_file, path)
    finally:
        if tmp_file and os.path.exists(tmp_file):
            try:
                os.remove(tmp_file)
            except OSError:
                pass


def get_cached_voice_speed(
    voice_name: str,
    *,
    target_language: str = "vi",
    cache_path: str | Path | None = None,
) -> dict | None:
    raw = str(voice_name or "").strip()
    if not raw:
        return None
    cache = load_speed_cache(cache_path)
    entry = cache.get(voice_cache_key(raw, target_language=target_language))
    if not isinstance(entry, dict):
        return None
    try:
        rate = float(entry.get("units_per_sec", 0.0) or 0.0)
    except (TypeError, ValueError):
        return None
    return dict(entry) if rate > 0.0 else None


def measure_active_speech_duration(
    wav_path: str | Path,
    *,
    threshold_ratio: float = 0.03,
    window_ms: int = 20,
) -> float:
    """Measure WAV duration after trimming leading and trailing silence."""
    target = Path(wav_path)
    if not target.is_file():
        raise FileNotFoundError(f"Calibration WAV not found: {target}")
    with wave.open(str(target), "rb") as handle:
        channels = max(1, int(handle.getnchannels() or 1))
        sample_width = int(handle.getsampwidth() or 0)
        sample_rate = int(handle.getframerate() or 0)
        frame_count = int(handle.getnframes() or 0)
        if sample_rate <= 0 or frame_count <= 0:
            raise ValueError(f"Invalid calibration WAV: {target}")
        total_duration = frame_count / float(sample_rate)
        if sample_width != 2:
            return total_duration
        raw = handle.readframes(frame_count)
    samples = array.array("h")
    samples.frombytes(raw)
    if not samples:
        return total_duration
    peak = max(abs(samples[i]) for i in range(0, len(samples), max(1, channels)))
    if peak <= 0:
        return total_duration
    threshold = max(150, int(round(peak * float(threshold_ratio))))
    win_frames = max(1, int(sample_rate * (window_ms / 1000.0)))
    step = win_frames * channels
    first_active = -1
    last_active = -1
    for start in range(0, len(samples), step):
        end = min(len(samples), start + step)
        active = False
        for i in range(start, end, channels):
            if abs(samples[i]) >= threshold:
                active = True
                break
        if active:
            if first_active < 0:
                first_active = start // channels
            last_active = end // channels
    if first_active < 0 or last_active <= first_active:
        return total_duration
    active_duration = (last_active - first_active) / float(sample_rate)
    return max(0.05, min(total_duration, active_duration))


def compute_voice_speed_rate(wav_path: str | Path, text: str) -> dict:
    duration_s = measure_active_speech_duration(wav_path)
    units = count_spoken_units(text)
    return {
        "duration_s": round(duration_s, 3),
        "units": units,
        "units_per_sec": round(units / duration_s, 3),
    }


def compute_speed_multipliers(
    rates: dict[str, float],
    *,
    mode: str = DEFAULT_SYNC_MODE,
    reference_key: str = "",
    max_multiplier: float = AUTO_MAX_MULTIPLIER,
) -> dict[str, float]:
    """Compute base-speed speedup multipliers for each key (never slowing down)."""
    clean = {
        k: float(v)
        for k, v in (rates or {}).items()
        if isinstance(v, (int, float)) and math.isfinite(float(v)) and float(v) > 0.0
    }
    if not clean:
        return {}
    if len(clean) == 1:
        only_key = next(iter(clean))
        return {only_key: 1.0}

    sorted_values = sorted(clean.values())
    normalized_mode = str(mode or DEFAULT_SYNC_MODE).strip().lower()
    if normalized_mode == "reference" and reference_key in clean:
        target = clean[reference_key]
    elif normalized_mode == "fastest":
        target = sorted_values[-1]
    elif normalized_mode == "median":
        target = float(statistics.median(sorted_values))
    else:
        # "auto": match the faster voice when comparing 2 voices; for 3+
        # voices pick the upper-middle real voice (nearest-rank P75 floor) so
        # one ultra-fast outlier cannot pull the target upward.
        if len(sorted_values) <= 2:
            target = sorted_values[-1]
        else:
            target = sorted_values[int(math.floor(0.75 * (len(sorted_values) - 1)))]

    cap = max(AUTO_MIN_MULTIPLIER, min(MAX_BASE_SPEED, float(max_multiplier)))
    result: dict[str, float] = {}
    for key, rate in clean.items():
        if rate >= target - 1e-6:
            result[key] = 1.0
        else:
            ratio = min(cap, max(AUTO_MIN_MULTIPLIER, target / rate))
            # Avoid noisy 1.01x adjustments that offer no audible change.
            result[key] = 1.0 if abs(ratio - 1.0) < 0.02 else round(ratio, 2)
    return result


def measure_voices_speed(
    voices: list[str],
    *,
    target_language: str = "vi",
    cache_path: str | Path | None = None,
    work_dir: str | Path | None = None,
    synthesize_fn: Callable[..., object] | None = None,
    normalizer_dictionary: dict | None = None,
    force_refresh: bool = False,
    on_progress: Callable[[str, int, int], None] | None = None,
    is_cancelled: Callable[[], bool] | None = None,
) -> dict[str, dict]:
    """Measure speaking rates for a list of voice IDs, reusing the global cache."""
    unique_voices: list[str] = []
    for raw in voices or []:
        name = str(raw or "").strip()
        if name and name not in unique_voices:
            unique_voices.append(name)
    if not unique_voices:
        return {}

    cache = load_speed_cache(cache_path)
    cache_dirty = False
    results: dict[str, dict] = {}
    text = calibration_text_for_language(target_language)
    base_dir = Path(work_dir) if work_dir is not None else Path(temp_path("voice_speed_calibration"))
    base_dir.mkdir(parents=True, exist_ok=True)
    runtime = None
    total = len(unique_voices)

    for idx, voice_name in enumerate(unique_voices):
        if is_cancelled and is_cancelled():
            break
        key = voice_cache_key(voice_name, target_language=target_language)
        cached = cache.get(key)
        if not force_refresh and isinstance(cached, dict) and float(cached.get("units_per_sec", 0.0) or 0.0) > 0.0:
            results[voice_name] = dict(cached)
            if on_progress:
                on_progress(voice_name, idx + 1, total)
            continue
        if is_paid_remote_voice(voice_name):
            continue
        if on_progress:
            on_progress(voice_name, idx, total)
        wav_path = base_dir / f"cal_{key[:16]}.wav"
        try:
            if synthesize_fn is not None:
                synthesize_fn(
                    text=text,
                    wav_path=str(wav_path),
                    voice=voice_name,
                    speed=1.0,
                    tmp_dir=str(base_dir),
                    normalizer_dictionary=normalizer_dictionary,
                    language_code=target_language,
                )
            else:
                if runtime is None:
                    from services.engine_runtime import EngineRuntime
                    runtime = EngineRuntime()
                kwargs = {
                    "text": text,
                    "wav_path": str(wav_path),
                    "voice": voice_name,
                    "speed": 1.0,
                    "tmp_dir": str(base_dir),
                    "normalizer_dictionary": normalizer_dictionary,
                }
                if voice_name.lower().startswith("omnivoice:"):
                    kwargs["language_code"] = target_language
                runtime.synthesize_segment(**kwargs)
            metrics = compute_voice_speed_rate(wav_path, text)
            entry = {
                "voice": voice_name,
                "language": str(target_language or "vi").strip().lower().split("-")[0] or "vi",
                **metrics,
            }
            cache[key] = entry
            cache_dirty = True
            results[voice_name] = dict(entry)
        finally:
            try:
                if wav_path.is_file():
                    wav_path.unlink()
            except OSError:
                pass
        if on_progress:
            on_progress(voice_name, idx + 1, total)

    if cache_dirty:
        save_speed_cache(cache, cache_path)
    return results
