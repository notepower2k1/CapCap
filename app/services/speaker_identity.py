"""Local cross-episode voice suggestions, independent of diarization labels."""
from collections import defaultdict
from copy import deepcopy
import hashlib
import json
import math
from pathlib import Path
import threading

from runtime_paths import bundle_root, join_root, models_path

MODEL_NAME = "3dspeaker_speech_eres2net_base_sv_zh-cn_3dspeaker_16k.onnx"
MODEL_SHA256 = "1a331345f04805badbb495c775a6ddffcdd1a732567d5ec8b3d5749e3c7a5e4b"
MODEL_URL = "https://github.com/k2-fsa/sherpa-onnx/releases/download/speaker-recongition-models/" + MODEL_NAME
MODEL_ID = "eres2net-3dspeaker-v1:" + MODEL_SHA256
DIMENSION = 512
MAX_SAMPLES = 6
_MODEL_LOCK = threading.Lock()


def normalized(vector):
    if not isinstance(vector, (list, tuple)) or len(vector) != DIMENSION:
        raise ValueError("Invalid voice sample vector.")
    if any(type(value) not in (int, float) or not math.isfinite(value) for value in vector):
        raise ValueError("Invalid voice sample vector.")
    norm = math.sqrt(sum(float(value) ** 2 for value in vector))
    if norm < 1e-8:
        raise ValueError("Empty voice sample vector.")
    return [float(value) / norm for value in vector]


def valid_sample(sample):
    try:
        return (isinstance(sample, dict) and sample.get("model") == MODEL_ID
                and isinstance(sample.get("fingerprint"), str) and len(sample["fingerprint"]) == 64
                and type(sample.get("seconds")) in (int, float) and math.isfinite(sample["seconds"])
                and 2 <= sample["seconds"] <= 30 and bool(normalized(sample.get("vector"))))
    except (ValueError, TypeError, OverflowError):
        return False


def enroll_samples(series, mapping, samples):
    """Call only after the user explicitly confirms the mapping and publishes."""
    data = deepcopy(series)
    for speaker, character in mapping.items():
        sample = samples.get(speaker)
        if not valid_sample(sample):
            continue
        old = data["characters"][character].get("voice_samples", [])
        old = [item for item in old if valid_sample(item) and item["fingerprint"] != sample["fingerprint"]]
        data["characters"][character]["voice_samples"] = (old + [deepcopy(sample)])[-MAX_SAMPLES:]
    return data


def suggest_by_voice(samples, series):
    references = {character: [normalized(sample["vector"]) for sample in profile.get("voice_samples", [])
                              if valid_sample(sample)] for character, profile in series["characters"].items()}
    references = {character: vectors for character, vectors in references.items() if vectors}
    results = {}
    for speaker, sample in samples.items():
        if not valid_sample(sample):
            continue
        if not references:
            results[speaker] = {"status": "no_reference", "character": "", "score": 0.0}
            continue
        query = normalized(sample["vector"])
        ranked = sorted(((max(sum(a * b for a, b in zip(query, reference)) for reference in vectors), character)
                         for character, vectors in references.items()), reverse=True)
        score, character = ranked[0]
        margin = score - ranked[1][0] if len(ranked) > 1 else score
        # Scores are similarity measures, not calibrated probabilities.
        status = ("good" if score >= .72 and margin >= .10 and sample["seconds"] >= 4 else
                  "review" if score >= .50 else
                  "new" if score < .35 and sample["seconds"] >= 4 and len(references) == len(series["characters"]) else "unknown")
        results[speaker] = {"status": status, "character": character if status in ("good", "review") else "",
                            "score": round(score, 4), "margin": round(margin, 4)}
    # One voice can play multiple characters, or diarization may split one
    # voice. Keep both suggestions visible but do not label them as certain.
    grouped = defaultdict(list)
    for speaker, result in results.items():
        if result["character"]:
            grouped[result["character"]].append(speaker)
    for speakers in grouped.values():
        if len(speakers) > 1:
            for speaker in speakers:
                results[speaker]["status"] = "review"
    return results


def clean_intervals(cues):
    """Map timeline cues to original media, then remove cross-speaker overlaps."""
    from services.character_workspace import speaker_of
    from app.subtitle_timing import baseline
    spans = []
    for cue in cues:
        speaker = speaker_of(cue)
        if not speaker:
            continue
        completed = baseline(cue)
        start, end = (completed["media_start"], completed["media_end"]) if completed else (cue.get("start"), cue.get("end"))
        try:
            start, end = float(start), float(end)
        except (TypeError, ValueError):
            continue
        if math.isfinite(start + end) and 0 <= start < end:
            spans.append((start, end, speaker))
    grouped = defaultdict(list)
    for start, end, speaker in spans:
        grouped[speaker].append((start, end))
    result = {}
    for speaker, ranges in grouped.items():
        merged = []
        for start, end in sorted(ranges):
            if merged and start <= merged[-1][1]:
                merged[-1] = (merged[-1][0], max(end, merged[-1][1]))
            else:
                merged.append((start, end))
        clean = []
        for start, end in merged:
            pieces = [(start, end)]
            for other_start, other_end, other in spans:
                if other == speaker or other_end <= start or other_start >= end:
                    continue
                pieces = [(a, min(b, other_start)) for a, b in pieces if a < other_start] + [
                    (max(a, other_end), b) for a, b in pieces if b > other_end]
            clean.extend((a + .08, b - .08) for a, b in pieces if b - a >= 1.16)
        # Use multiple excerpts, at most 4 x 6 s per speaker.
        result[speaker] = [(a, min(b, a + 6)) for a, b in sorted(clean, key=lambda r: r[1] - r[0], reverse=True)[:4]]
    return result


class SpeakerIdentityService:
    @staticmethod
    def model_path():
        candidates = [Path(models_path("speaker_identity", MODEL_NAME)),
                      Path(bundle_root(), "models", "speaker_identity", MODEL_NAME),
                      Path(models_path("pyannote", MODEL_NAME))]
        for path in candidates:
            if path.is_file() and path.stat().st_size == 39_593_761:
                return path
        return candidates[0]

    def ensure_model(self, project_root="", *, progress=lambda *_: None) -> Path:
        model = self.model_path()
        if not model.is_file():
            from services.resource_download_service import ResourceDownloadService
            progress("download", 0, 1)
            model = Path(join_root("models", "speaker_identity", MODEL_NAME))
            base_dir = (str(Path(project_root).parent.parent)
                        if project_root else str(Path(models_path("speaker_identity")).parent.parent))
            ResourceDownloadService(base_dir)._download_file(
                MODEL_URL, str(model), lambda percent, *_: progress("download", percent, 100),
                "Downloading speaker matching model...", sha256=MODEL_SHA256)
        with model.open("rb") as source_model:
            if hashlib.file_digest(source_model, "sha256").hexdigest() != MODEL_SHA256:
                raise ValueError("Speaker matching model is incomplete. Download it again.")
        return model

    def extract(self, audio_path, cues, project_root, *, progress=lambda *_: None, is_canceled=lambda: False):
        import numpy as np
        import soundfile as sf
        from services.project_service import ProjectService

        intervals = clean_intervals(cues)
        audio = Path(audio_path)
        if not audio.is_file():
            raise ValueError("Original audio is unavailable. Extract audio or run Transcript first.")
        stat = audio.stat()
        source = [str(audio.resolve()), stat.st_size, stat.st_mtime_ns, intervals, MODEL_ID, "pooled-v2"]
        signature = hashlib.sha256(json.dumps(source, sort_keys=True).encode()).hexdigest()
        path = Path(project_root) / "analysis" / "speaker_voiceprints.json"
        try:
            cached = json.loads(path.read_text(encoding="utf-8"))
            if cached.get("signature") == signature and isinstance(cached.get("samples"), dict):
                samples = cached["samples"]
                if all(valid_sample(sample) for sample in samples.values()):
                    progress("cache", len(samples), len(intervals))
                    return samples
        except (OSError, ValueError, TypeError, AttributeError):
            pass
        if not any(sum(b - a for a, b in spans) >= 2 for spans in intervals.values()):
            return {}
        with _MODEL_LOCK:
            if is_canceled():
                raise InterruptedError("canceled")
            model = self.ensure_model(project_root, progress=progress)
            import sherpa_onnx
            config = sherpa_onnx.SpeakerEmbeddingExtractorConfig(model=str(model), num_threads=2, provider="cpu")
            if not config.validate():
                raise RuntimeError("Invalid speaker matching model configuration.")
            extractor = sherpa_onnx.SpeakerEmbeddingExtractor(config)
            samples = {}
            with sf.SoundFile(str(audio)) as source_audio:
                for index, (speaker, spans) in enumerate(sorted(intervals.items()), 1):
                    if is_canceled():
                        raise InterruptedError("canceled")
                    vectors, excerpts, seconds, used = [], [], 0., []
                    for start, end in spans:
                        source_audio.seek(min(len(source_audio), int(start * source_audio.samplerate)))
                        data = source_audio.read(int((end - start) * source_audio.samplerate), dtype="float32", always_2d=True)
                        data = np.ascontiguousarray(data.mean(axis=1))
                        if len(data) < source_audio.samplerate or float(np.sqrt(np.mean(data * data))) < .003:
                            continue
                        excerpts.append(data)
                        seconds += len(data) / source_audio.samplerate
                        used.append((start, end))
                    if excerpts and seconds >= 2:
                        # Short dialogue lines alone are poor identity samples.
                        # Pool clean excerpts into 2..8 s windows first.
                        pooled = np.ascontiguousarray(np.concatenate(excerpts))
                        for window in np.array_split(pooled, max(1, math.ceil(seconds / 8))):
                            if is_canceled():
                                raise InterruptedError("canceled")
                            stream = extractor.create_stream()
                            stream.accept_waveform(source_audio.samplerate, np.ascontiguousarray(window))
                            stream.input_finished()
                            if extractor.is_ready(stream):
                                vectors.append(normalized(extractor.compute(stream)))
                    if vectors:
                        # Disagreeing excerpts may be a merged diarization identity.
                        center = normalized(np.mean(vectors, axis=0).tolist())
                        consistency = min(sum(a * b for a, b in zip(vector, center)) for vector in vectors)
                        if consistency >= .60:
                            fingerprint = hashlib.sha256(json.dumps([source[:3], used, MODEL_ID, "pooled-v2"]).encode()).hexdigest()
                            samples[speaker] = {"model": MODEL_ID, "vector": [round(v, 7) for v in center],
                                                "seconds": round(seconds, 3), "clips": len(excerpts),
                                                "fingerprint": fingerprint}
                    progress("extract", index, len(intervals))
        if is_canceled():
            raise InterruptedError("canceled")
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            ProjectService._write_json_atomically(str(path), {"signature": signature, "samples": samples}, compact=True)
        except OSError as exc:
            print(f"[Series Voice] Cache save failed: {type(exc).__name__}", flush=True)
        print(f"[Series Voice] Extracted {len(samples)}/{len(intervals)} voice profiles.", flush=True)
        return samples
