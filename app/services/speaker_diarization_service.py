from __future__ import annotations

from collections import defaultdict
import math
import os
from pathlib import Path
import subprocess
import tempfile

from runtime_paths import bin_path, bundle_root, models_path, subprocess_text_kwargs


MODEL_DIR = "nemotron_diarization"
MODEL_NAME = "Nemotron-3-Diarization.q8_0.gguf"
MODEL_REPO = "https://huggingface.co/nvidia/Nemotron-3-Diarization"
MODEL_REVISION = "f667ed73aee57d40cc39428eb768b4fd87a0a29e"
MODEL_URL = f"{MODEL_REPO}/resolve/{MODEL_REVISION}/{MODEL_NAME}"
MODEL_SHA256 = "08456d9e22cd9a323c0364d98375f3746d6e68507ebb705cd46438c534c7a3a1"
MODEL_SIZE = 107_012_128
RUNTIME_DIR = "nemo_diarization"
RUNTIME_FILES = (
    "nemo-speech.exe",
    "nemo_speech_asr.dll",
    "ggml.dll",
    "ggml-base.dll",
    "ggml-cpu.dll",
)
PRESET = "v3-offline"
MULTI_SPEAKER_CHUNK_SECONDS = 300.0
MULTI_SPEAKER_MIN_EMBED_SECONDS = 0.8
MULTI_SPEAKER_MAX_WINDOW_SECONDS = 8.0
MULTI_SPEAKER_CLUSTER_THRESHOLD = 0.50
DIARIZATION_MODES = ("standard", "multi", "gender_2")
GENDER_F0_THRESHOLD_HZ = 165.0
GENDER_SOFT_MALE_MAX_HZ = 140.0
GENDER_SOFT_FEMALE_MIN_HZ = 190.0


def classify_soft_gender(median_f0: float | None) -> str:
    """Return a conservative vocal-pitch gender hint, or 'unknown' in the overlap band."""
    if median_f0 is None:
        return "unknown"
    try:
        hz = float(median_f0)
    except (TypeError, ValueError):
        return "unknown"
    if hz < GENDER_SOFT_MALE_MAX_HZ:
        return "male"
    if hz > GENDER_SOFT_FEMALE_MIN_HZ:
        return "female"
    return "unknown"


def _weighted_median_hz(samples: list[tuple[float, float]]) -> float:
    ordered = sorted(samples, key=lambda item: item[0])
    total = sum(weight for _, weight in ordered)
    if total <= 0:
        return float(ordered[len(ordered) // 2][0])
    cumulative = 0.0
    for value, weight in ordered:
        cumulative += weight
        if cumulative >= total / 2.0:
            return float(value)
    return float(ordered[-1][0])


class SpeakerDiarizationService:
    """Detect speaker turns locally with the bundled Nemotron model."""

    @staticmethod
    def model_path() -> Path:
        path = Path(models_path(MODEL_DIR, MODEL_NAME))
        bundled = Path(bundle_root(), "models", MODEL_DIR, MODEL_NAME)
        for candidate in (path, bundled):
            try:
                if candidate.stat().st_size == MODEL_SIZE:
                    return candidate
            except OSError:
                continue
        return path

    @classmethod
    def has_model(cls) -> bool:
        try:
            return cls.model_path().stat().st_size == MODEL_SIZE
        except OSError:
            return False

    @staticmethod
    def _executable(device: str) -> Path:
        return Path(bin_path(RUNTIME_DIR, device, "nemo-speech.exe"))

    @staticmethod
    def _cuda_directory() -> Path | None:
        for folder in ("cuda12_fw", "cuda12_fw_new"):
            directory = Path(bin_path(folder, "cublas64_12.dll")).parent
            if all(
                (directory / dll).is_file()
                for dll in ("cublas64_12.dll", "cublasLt64_12.dll", "cudart64_12.dll")
            ):
                return directory
        return None

    @staticmethod
    def normalize_mode(mode: str = "", *, multi_speaker: bool = False) -> str:
        value = str(mode or "").strip().lower()
        if value in DIARIZATION_MODES:
            return value
        return "multi" if multi_speaker else "standard"

    @classmethod
    def cache_key(cls, *, mode: str = "", multi_speaker: bool = False) -> str:
        resolved = cls.normalize_mode(mode, multi_speaker=multi_speaker)
        values = ["nemotron-3", PRESET, os.getenv("CAPCAP_DEVICE", "cuda").lower(), str(cls._cuda_directory())]
        for path in (cls.model_path(), cls._executable("cpu"), cls._executable("cuda")):
            try:
                stat = path.stat()
                values.append(f"{path}|{stat.st_size}|{stat.st_mtime_ns}")
            except OSError:
                values.append(str(path))
        key = "|".join(values)
        if resolved == "standard":
            return key
        try:
            from services.speaker_identity import MODEL_ID
        except ImportError:
            from .speaker_identity import MODEL_ID
        if resolved == "multi":
            return f"{key}|multi-v1|{MODEL_ID}|{MULTI_SPEAKER_CLUSTER_THRESHOLD}"
        return f"{key}|gender2-v1|{MODEL_ID}|{MULTI_SPEAKER_CLUSTER_THRESHOLD}|{GENDER_F0_THRESHOLD_HZ}"

    def diarize(
        self,
        audio_path: str,
        *,
        progress_callback=None,
        mode: str = "",
        multi_speaker: bool = False,
        project_root: str = "",
        is_canceled=None,
    ) -> list[dict]:
        if not audio_path or not Path(audio_path).is_file():
            raise RuntimeError("Speaker diarization needs an extracted audio file.")
        if not self.has_model():
            raise RuntimeError(f"Nemotron model is missing or incomplete: {self.model_path()}")

        resolved = self.normalize_mode(mode, multi_speaker=multi_speaker)
        if resolved in ("multi", "gender_2"):
            return self._diarize_multi_speaker(
                audio_path,
                progress_callback=progress_callback,
                project_root=project_root,
                is_canceled=is_canceled,
                group_by_gender=(resolved == "gender_2"),
            )

        if progress_callback:
            progress_callback(0, 1)
        turns = self._run_nemotron(audio_path)
        self._attach_soft_gender_hints(audio_path, turns)
        if progress_callback:
            progress_callback(1, 1)
        return turns

    def _attach_soft_gender_hints(self, audio_path: str, turns: list[dict]) -> None:
        """Populate conservative F0-based gender hints ('male'|'female'|'unknown') on turns."""
        if not turns or not audio_path or not Path(audio_path).is_file():
            return
        try:
            import numpy as np
            import soundfile as sf

            f0_by_speaker: dict[str, list[tuple[float, float]]] = defaultdict(list)
            with sf.SoundFile(str(audio_path)) as source_audio:
                sr = int(source_audio.samplerate)
                for turn in turns:
                    speaker = str(turn.get("speaker") or "").strip()
                    if not speaker:
                        continue
                    start = float(turn.get("start", 0.0))
                    end = float(turn.get("end", start))
                    dur = end - start
                    if dur < 0.5:
                        continue
                    source_audio.seek(min(len(source_audio), max(0, int(start * sr))))
                    data = source_audio.read(max(0, int(dur * sr)), dtype="float32", always_2d=True)
                    mono = np.ascontiguousarray(data.mean(axis=1), dtype=np.float32)
                    if len(mono) < int(0.5 * sr):
                        continue
                    f0 = self._estimate_voiced_f0(mono, sr)
                    if f0 is not None:
                        f0_by_speaker[speaker].append((float(f0), dur))
            speaker_gender = {
                spk: classify_soft_gender(_weighted_median_hz(samples))
                for spk, samples in f0_by_speaker.items()
            }
            for turn in turns:
                speaker = str(turn.get("speaker") or "").strip()
                turn["gender"] = speaker_gender.get(speaker, "unknown")
        except Exception as exc:
            print(f"[Diarization] Soft gender hint skipped: {exc}")

    def _run_nemotron(self, audio_path: str) -> list[dict]:
        cuda_directory = self._cuda_directory()
        if os.getenv("CAPCAP_DEVICE", "cuda").strip().lower() != "cpu" and cuda_directory:
            try:
                return self._run(audio_path, "cuda", cuda_directory)
            except RuntimeError as error:
                print(f"[Diarization] {error} Retrying Nemotron on CPU.")
        return self._run(audio_path, "cpu")

    @staticmethod
    def _estimate_voiced_f0(samples, samplerate: int) -> float | None:
        import numpy as np

        if samplerate <= 0:
            return None
        samples = np.asarray(samples, dtype=np.float32).reshape(-1)
        frame_len = int(round(0.030 * samplerate))
        hop = max(1, int(round(0.015 * samplerate)))
        if frame_len <= 0 or len(samples) < frame_len:
            return None
        lag_min = max(2, int(samplerate / 360.0))
        lag_max = min(frame_len - 2, int(samplerate / 70.0))
        if lag_max <= lag_min:
            return None
        window = np.hanning(frame_len).astype(np.float32)
        nfft = 1 << (2 * frame_len - 1).bit_length()
        global_rms = float(np.sqrt(np.mean(samples * samples)))
        if global_rms < 0.005:
            return None
        frame_rms_floor = max(0.008, 0.2 * global_rms)

        last_offset = len(samples) - frame_len
        offsets = list(range(0, last_offset + 1, hop))
        if len(offsets) > 200:
            offsets = [int(round(i * last_offset / 199)) for i in range(200)]

        f0_values = []
        for offset in offsets:
            frame = samples[offset:offset + frame_len]
            rms = float(np.sqrt(np.mean(frame * frame)))
            if rms < frame_rms_floor:
                continue
            centered = (frame - float(np.mean(frame))) * window
            spec = np.fft.rfft(centered, n=nfft)
            ac = np.fft.irfft(spec.real * spec.real + spec.imag * spec.imag, n=nfft)[:frame_len]
            energy = float(ac[0])
            if energy <= 1e-9:
                continue
            norm_ac = ac / energy
            segment = norm_ac[lag_min:lag_max + 1]
            rel = int(np.argmax(segment))
            peak_val = float(segment[rel])
            if peak_val < 0.45:
                continue
            lag = lag_min + rel
            if lag_min < lag < lag_max:
                y0 = float(norm_ac[lag - 1])
                y1 = float(norm_ac[lag])
                y2 = float(norm_ac[lag + 1])
                denom = y0 - 2.0 * y1 + y2
                if abs(denom) > 1e-9:
                    delta = max(-0.5, min(0.5, 0.5 * (y0 - y2) / denom))
                    lag = lag + delta
            f0 = float(samplerate) / float(lag)
            if 70.0 <= f0 <= 360.0:
                f0_values.append(f0)
        if len(f0_values) < 3:
            return None
        return float(np.median(f0_values))

    def _diarize_multi_speaker(
        self,
        audio_path: str,
        *,
        progress_callback=None,
        project_root: str = "",
        is_canceled=None,
        group_by_gender: bool = False,
    ) -> list[dict]:
        import numpy as np
        import soundfile as sf

        canceled = is_canceled if callable(is_canceled) else (lambda: False)
        with sf.SoundFile(audio_path) as source_audio:
            samplerate = source_audio.samplerate
            duration = len(source_audio) / float(samplerate)

        tagged_turns: list[dict] = []
        if duration <= MULTI_SPEAKER_CHUNK_SECONDS + 30.0:
            total_steps = 2
            if canceled():
                raise InterruptedError("Canceled")
            if progress_callback:
                progress_callback(0, 2)
            raw_turns = self._run_nemotron(audio_path)
            for turn in raw_turns:
                tagged_turns.append({
                    "chunk_idx": 0,
                    "local_speaker": turn["speaker"],
                    "start": float(turn["start"]),
                    "end": float(turn["end"]),
                })
        else:
            chunks: list[list[float]] = []
            chunk_start = 0.0
            while chunk_start < duration:
                chunk_end = min(duration, chunk_start + MULTI_SPEAKER_CHUNK_SECONDS)
                chunks.append([chunk_start, chunk_end])
                chunk_start = chunk_end
            if len(chunks) > 1 and chunks[-1][1] - chunks[-1][0] < 30.0:
                chunks[-2][1] = chunks[-1][1]
                chunks.pop()
            total_steps = len(chunks) + 1
            with tempfile.TemporaryDirectory() as temp_dir:
                for chunk_idx, (c_start, c_end) in enumerate(chunks):
                    if canceled():
                        raise InterruptedError("Canceled")
                    if progress_callback:
                        progress_callback(chunk_idx, total_steps)
                    chunk_path = str(Path(temp_dir) / f"chunk_{chunk_idx}.wav")
                    with sf.SoundFile(audio_path) as chunk_source:
                        chunk_source.seek(int(c_start * samplerate))
                        data = chunk_source.read(
                            max(0, int((c_end - c_start) * samplerate)),
                            dtype="float32",
                            always_2d=True,
                        )
                    sf.write(chunk_path, data, samplerate, subtype="PCM_16")
                    for turn in self._run_nemotron(chunk_path):
                        tagged_turns.append({
                            "chunk_idx": chunk_idx,
                            "local_speaker": turn["speaker"],
                            "start": c_start + float(turn["start"]),
                            "end": min(duration, c_start + float(turn["end"])),
                        })

        if not tagged_turns:
            if progress_callback:
                progress_callback(1, 1)
            return []

        if canceled():
            raise InterruptedError("Canceled")
        try:
            from services.speaker_identity import SpeakerIdentityService, _MODEL_LOCK, normalized
        except ImportError:
            from .speaker_identity import SpeakerIdentityService, _MODEL_LOCK, normalized

        embedded_indices: list[int] = []
        vectors: list[list[float]] = []
        turn_f0s: dict[int, float] = {}
        import sherpa_onnx
        with _MODEL_LOCK:
            model = SpeakerIdentityService().ensure_model(project_root)
            config = sherpa_onnx.SpeakerEmbeddingExtractorConfig(
                model=str(model), num_threads=2, provider="cpu",
            )
            extractor = sherpa_onnx.SpeakerEmbeddingExtractor(config)
            with sf.SoundFile(audio_path) as source_audio:
                for index, turn in enumerate(tagged_turns):
                    if canceled():
                        raise InterruptedError("Canceled")
                    start = float(turn["start"])
                    end = float(turn["end"])
                    turn_duration = end - start
                    if turn_duration < MULTI_SPEAKER_MIN_EMBED_SECONDS:
                        continue
                    source_audio.seek(min(len(source_audio), int(start * samplerate)))
                    data = source_audio.read(
                        max(0, int(turn_duration * samplerate)),
                        dtype="float32",
                        always_2d=True,
                    )
                    data = np.ascontiguousarray(data.mean(axis=1), dtype=np.float32)
                    if len(data) < int(0.5 * samplerate):
                        continue
                    if float(np.sqrt(np.mean(data * data))) < 0.003:
                        continue
                    f0 = self._estimate_voiced_f0(data, samplerate)
                    if f0 is not None:
                        turn_f0s[index] = f0
                    turn_vectors = []
                    windows = np.array_split(
                        data,
                        max(1, math.ceil(turn_duration / MULTI_SPEAKER_MAX_WINDOW_SECONDS)),
                    )
                    for window in windows:
                        if canceled():
                            raise InterruptedError("Canceled")
                        stream = extractor.create_stream()
                        stream.accept_waveform(
                            samplerate,
                            np.ascontiguousarray(window, dtype=np.float32),
                        )
                        stream.input_finished()
                        if extractor.is_ready(stream):
                            turn_vectors.append(normalized(extractor.compute(stream)))
                    if turn_vectors:
                        vector = normalized(np.mean(turn_vectors, axis=0).tolist())
                        embedded_indices.append(index)
                        vectors.append(vector)

        result = self._cluster_turn_embeddings(
            tagged_turns,
            embedded_indices,
            vectors,
            group_by_gender=group_by_gender,
            turn_f0s=turn_f0s,
        )
        if progress_callback:
            progress_callback(total_steps, total_steps)
        return result

    @staticmethod
    def _cluster_turn_embeddings(
        tagged_turns,
        embedded_indices,
        vectors,
        *,
        threshold: float = MULTI_SPEAKER_CLUSTER_THRESHOLD,
        group_by_gender: bool = False,
        turn_f0s=None,
        f0_threshold_hz: float = GENDER_F0_THRESHOLD_HZ,
    ) -> list[dict]:
        if not tagged_turns:
            return []
        if not embedded_indices:
            if group_by_gender:
                return [
                    {
                        "start": round(float(turn["start"]), 4),
                        "end": round(float(turn["end"]), 4),
                        "speaker": "SPEAKER_00",
                        "gender": "male",
                    }
                    for turn in sorted(tagged_turns, key=lambda turn: turn["start"])
                ]
            multi_chunk = len({turn["chunk_idx"] for turn in tagged_turns}) > 1
            return [
                {
                    "start": round(float(turn["start"]), 4),
                    "end": round(float(turn["end"]), 4),
                    "speaker": "SPEAKER_00" if multi_chunk else turn["local_speaker"],
                }
                for turn in sorted(tagged_turns, key=lambda turn: turn["start"])
            ]

        if len(embedded_indices) == 1:
            raw_labels = [0]
        else:
            import numpy as np
            import sherpa_onnx
            clustering = sherpa_onnx.FastClustering(
                sherpa_onnx.FastClusteringConfig(num_clusters=-1, threshold=threshold)
            )
            raw_labels = [
                int(label)
                for label in clustering(np.asarray(vectors, dtype=np.float32))
            ]

        turn_clusters: dict[int, int] = {}
        for index, label in zip(embedded_indices, raw_labels):
            turn_clusters[index] = label

        cluster_weights: dict[tuple, dict[int, float]] = defaultdict(lambda: defaultdict(float))
        for index, label in turn_clusters.items():
            turn = tagged_turns[index]
            key = (turn["chunk_idx"], turn["local_speaker"])
            cluster_weights[key][label] += max(0.0, float(turn["end"]) - float(turn["start"]))
        dominant = {
            key: max(weights.items(), key=lambda item: (item[1], -item[0]))[0]
            for key, weights in cluster_weights.items()
        }

        embedded_midpoints = [
            (
                index,
                (float(tagged_turns[index]["start"]) + float(tagged_turns[index]["end"])) / 2.0,
            )
            for index in embedded_indices
        ]

        ordered_indices = sorted(range(len(tagged_turns)), key=lambda i: tagged_turns[i]["start"])
        for index in range(len(tagged_turns)):
            if index in turn_clusters:
                continue
            turn = tagged_turns[index]
            key = (turn["chunk_idx"], turn["local_speaker"])
            if key in dominant:
                turn_clusters[index] = dominant[key]
                continue
            midpoint = (float(turn["start"]) + float(turn["end"])) / 2.0
            nearest_index = min(
                embedded_midpoints,
                key=lambda item: (abs(item[1] - midpoint), item[0]),
            )[0]
            turn_clusters[index] = turn_clusters[nearest_index]

        if group_by_gender:
            import numpy as np

            f0_by_cluster: dict[int, list[tuple[float, float]]] = defaultdict(list)
            if turn_f0s:
                for index, cluster in turn_clusters.items():
                    f0 = turn_f0s.get(index)
                    if f0 is None:
                        continue
                    turn = tagged_turns[index]
                    duration = max(0.0, float(turn["end"]) - float(turn["start"]))
                    f0_by_cluster[cluster].append((float(f0), duration))

            def weighted_median(values):
                ordered = sorted(values, key=lambda item: item[0])
                total = sum(weight for _, weight in ordered)
                if total <= 0:
                    return float(ordered[len(ordered) // 2][0])
                cumulative = 0.0
                for value, weight in ordered:
                    cumulative += weight
                    if cumulative >= total / 2.0:
                        return float(value)
                return float(ordered[-1][0])

            cluster_gender: dict[int, str] = {}
            for cluster, samples_f0 in f0_by_cluster.items():
                median_f0 = weighted_median(samples_f0)
                cluster_gender[cluster] = "male" if median_f0 < f0_threshold_hz else "female"

            cluster_vectors: dict[int, list] = defaultdict(list)
            for k, index in enumerate(embedded_indices):
                cluster_vectors[turn_clusters[index]].append(
                    np.asarray(vectors[k], dtype=np.float32)
                )

            def unit_mean(items):
                if not items:
                    return None
                mean = np.mean(np.stack(items), axis=0)
                norm = float(np.linalg.norm(mean))
                if norm < 1e-8:
                    return None
                return mean / norm

            male_vectors = []
            female_vectors = []
            for cluster, gender in cluster_gender.items():
                mean = unit_mean(cluster_vectors.get(cluster))
                if mean is None:
                    continue
                if gender == "male":
                    male_vectors.append(mean)
                else:
                    female_vectors.append(mean)
            male_centroid = unit_mean(male_vectors)
            female_centroid = unit_mean(female_vectors)

            for cluster in sorted(set(turn_clusters.values())):
                if cluster in cluster_gender:
                    continue
                embedding = unit_mean(cluster_vectors.get(cluster))
                gender = None
                if embedding is not None:
                    if male_centroid is not None and female_centroid is not None:
                        male_sim = float(np.dot(embedding, male_centroid))
                        female_sim = float(np.dot(embedding, female_centroid))
                        gender = "male" if male_sim >= female_sim else "female"
                    elif male_centroid is not None:
                        sim = float(np.dot(embedding, male_centroid))
                        gender = "male" if sim >= 0.35 else "female"
                    elif female_centroid is not None:
                        sim = float(np.dot(embedding, female_centroid))
                        gender = "female" if sim >= 0.35 else "male"
                cluster_gender[cluster] = gender or "male"

            return [
                {
                    "start": round(float(tagged_turns[index]["start"]), 4),
                    "end": round(float(tagged_turns[index]["end"]), 4),
                    "speaker": "SPEAKER_00" if cluster_gender[turn_clusters[index]] == "male" else "SPEAKER_01",
                    "gender": cluster_gender[turn_clusters[index]],
                }
                for index in ordered_indices
            ]

        first_appearance: dict[int, float] = {}
        for index in ordered_indices:
            cluster = turn_clusters[index]
            start = float(tagged_turns[index]["start"])
            if cluster not in first_appearance or start < first_appearance[cluster]:
                first_appearance[cluster] = start
        ordered_clusters = sorted(
            first_appearance,
            key=lambda cluster: (first_appearance[cluster], cluster),
        )
        cluster_to_speaker = {
            cluster: f"SPEAKER_{new_id:02d}"
            for new_id, cluster in enumerate(ordered_clusters)
        }
        soft_gender_by_cluster: dict[int, str] = {}
        if turn_f0s:
            f0_by_cluster: dict[int, list[tuple[float, float]]] = defaultdict(list)
            for index, cluster in turn_clusters.items():
                f0 = turn_f0s.get(index)
                if f0 is None:
                    continue
                turn = tagged_turns[index]
                duration = max(0.0, float(turn["end"]) - float(turn["start"]))
                f0_by_cluster[cluster].append((float(f0), duration))
            for cluster, samples_f0 in f0_by_cluster.items():
                soft_gender_by_cluster[cluster] = classify_soft_gender(_weighted_median_hz(samples_f0))
        return [
            {
                "start": round(float(tagged_turns[index]["start"]), 4),
                "end": round(float(tagged_turns[index]["end"]), 4),
                "speaker": cluster_to_speaker[turn_clusters[index]],
                **({"gender": soft_gender_by_cluster.get(turn_clusters[index], "unknown")} if turn_f0s else {}),
            }
            for index in ordered_indices
        ]

    def _run(self, audio_path: str, device: str, cuda_directory: Path | None = None) -> list[dict]:
        executable = self._executable(device)
        if not executable.is_file():
            raise RuntimeError(f"Nemotron {device.upper()} runtime is missing: {executable}")

        env = os.environ.copy()
        if cuda_directory is not None:
            env["PATH"] = os.pathsep.join((str(cuda_directory), env.get("PATH", "")))
        command = [
            str(executable), "--quiet", "diarize", os.path.abspath(audio_path),
            "--model", str(self.model_path()), "--device", "cuda:0" if device == "cuda" else "cpu",
            "--preset", PRESET, "--format", "rttm", "--recording-id", "capcap",
        ]
        try:
            result = subprocess.run(command, env=env, capture_output=True, **subprocess_text_kwargs())
        except OSError as error:
            raise RuntimeError(f"Could not start Nemotron {device.upper()}: {error}") from error
        if result.returncode != 0:
            details = result.stderr.strip() or result.stdout.strip()
            raise RuntimeError(f"Nemotron {device.upper()} failed ({result.returncode}): {details[-1500:]}")
        turns = self._parse_rttm(result.stdout)
        print(f"[Diarization] Nemotron {PRESET} on {device.upper()}: {len(turns)} speaker turn(s).")
        return turns

    @staticmethod
    def _parse_rttm(output: str) -> list[dict]:
        turns = []
        for line in output.splitlines():
            fields = line.split()
            if not fields or fields[0] != "SPEAKER":
                continue
            try:
                start = float(fields[3])
                duration = float(fields[4])
                prefix, index = fields[7].rsplit("_", 1)
                speaker = int(index) - 1
                if prefix != "speaker" or speaker < 0 or start < 0 or duration < 0 or not math.isfinite(start + duration):
                    raise ValueError
            except (IndexError, ValueError) as error:
                raise RuntimeError(f"Invalid Nemotron RTTM turn: {line}") from error
            if duration >= 0.05:
                turns.append({
                    "start": start,
                    "end": start + duration,
                    "speaker": f"SPEAKER_{speaker:02d}",
                })
        return sorted(turns, key=lambda turn: turn["start"])
