from __future__ import annotations

import math
import os
from pathlib import Path
import subprocess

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

    @classmethod
    def cache_key(cls) -> str:
        values = ["nemotron-3", PRESET, os.getenv("CAPCAP_DEVICE", "cuda").lower(), str(cls._cuda_directory())]
        for path in (cls.model_path(), cls._executable("cpu"), cls._executable("cuda")):
            try:
                stat = path.stat()
                values.append(f"{path}|{stat.st_size}|{stat.st_mtime_ns}")
            except OSError:
                values.append(str(path))
        return "|".join(values)

    def diarize(self, audio_path: str, *, progress_callback=None) -> list[dict]:
        if not audio_path or not Path(audio_path).is_file():
            raise RuntimeError("Speaker diarization needs an extracted audio file.")
        if not self.has_model():
            raise RuntimeError(f"Nemotron model is missing or incomplete: {self.model_path()}")

        if progress_callback:
            progress_callback(0, 1)

        cuda_directory = self._cuda_directory()
        if os.getenv("CAPCAP_DEVICE", "cuda").strip().lower() != "cpu" and cuda_directory:
            try:
                turns = self._run(audio_path, "cuda", cuda_directory)
            except RuntimeError as error:
                print(f"[Diarization] {error} Retrying Nemotron on CPU.")
            else:
                if progress_callback:
                    progress_callback(1, 1)
                return turns

        turns = self._run(audio_path, "cpu")
        if progress_callback:
            progress_callback(1, 1)
        return turns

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
