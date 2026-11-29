"""Build and stage the Windows Nemotron payload for CapCap's installer."""

import hashlib
import shutil
import subprocess
import sys
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))

from services.speaker_diarization_service import (  # noqa: E402
    MODEL_DIR, MODEL_NAME, MODEL_SHA256, MODEL_SIZE, MODEL_URL, RUNTIME_DIR, RUNTIME_FILES,
)

BUILD = ROOT / "temp" / "nemotron_build"
RUNTIME = ROOT / "bin" / RUNTIME_DIR
MODEL = ROOT / "models" / MODEL_DIR / MODEL_NAME
NEMO_VERSION = "v0.3.0"
SENTENCEPIECE_VERSION = "v0.2.1"


def _run(*args: str | Path) -> None:
    subprocess.run([str(arg) for arg in args], check=True)


def _checkout(repository: str, version: str, directory: Path) -> None:
    if not directory.exists():
        _run("git", "-c", "core.longpaths=true", "clone", "--depth", "1", "--branch", version, repository, directory)
    state = subprocess.check_output(
        ["git", "-C", str(directory), "describe", "--tags", "--exact-match", "HEAD"], text=True,
    ).strip()
    if state != version:
        raise RuntimeError(f"{directory} is at {state}, expected {version}.")


def _verify_model(path: Path) -> bool:
    if not path.is_file():
        return False
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest() == MODEL_SHA256


def stage_model(source: Path | None = None) -> None:
    if _verify_model(MODEL):
        return
    MODEL.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=MODEL.parent, delete=False) as temporary:
        path = Path(temporary.name)
    try:
        if source is not None:
            shutil.copyfile(source, path)
        else:
            print(f"Downloading {MODEL_NAME}...", flush=True)
            with urlopen(MODEL_URL, timeout=60) as response, path.open("wb") as output:
                shutil.copyfileobj(response, output)
        if not _verify_model(path):
            raise RuntimeError(f"{MODEL_NAME} failed its SHA-256 check.")
        path.replace(MODEL)
    finally:
        path.unlink(missing_ok=True)


def stage_runtime(device: str, source: Path) -> None:
    files = (*RUNTIME_FILES, "ggml-cuda.dll") if device == "cuda" else RUNTIME_FILES
    for filename in files:
        if not (source / filename).is_file():
            raise FileNotFoundError(source / filename)
    destination = RUNTIME / device
    destination.mkdir(parents=True, exist_ok=True)
    for filename in files:
        shutil.copy2(source / filename, destination / filename)


def stage_licenses(nemo: Path, sentencepiece: Path) -> None:
    destination = RUNTIME / "licenses"
    destination.mkdir(parents=True, exist_ok=True)
    files = {
        "NeMo-Speech.cpp-LICENSE": nemo / "LICENSE",
        "NeMo-Speech.cpp-NOTICE": nemo / "NOTICE",
        "NeMo-Speech.cpp-THIRD_PARTY_NOTICES.md": nemo / "THIRD_PARTY_NOTICES.md",
        "ggml-LICENSE": nemo / "llama.cpp" / "LICENSE",
        "SentencePiece-LICENSE": sentencepiece / "LICENSE",
        "absl-LICENSE": sentencepiece / "third_party" / "absl" / "LICENSE",
        "protobuf-lite-LICENSE": sentencepiece / "third_party" / "protobuf-lite" / "LICENSE",
        "darts-clone-LICENSE": sentencepiece / "third_party" / "darts_clone" / "LICENSE",
    }
    for name, source in files.items():
        shutil.copy2(source, destination / name)


def payload_present(root: Path) -> bool:
    model = root / "models" / MODEL_DIR / MODEL_NAME
    runtime = root / "bin" / RUNTIME_DIR
    return (
        (runtime / "licenses" / "NeMo-Speech.cpp-LICENSE").is_file()
        and model.is_file()
        and model.stat().st_size == MODEL_SIZE
        and all((runtime / device / filename).is_file() for device in ("cpu", "cuda") for filename in RUNTIME_FILES)
        and (runtime / "cuda" / "ggml-cuda.dll").is_file()
    )


def main() -> None:
    if sys.platform != "win32":
        raise SystemExit("Build the Nemotron installer payload on Windows.")
    missing = [tool for tool in ("git", "cmake", "ninja", "cl", "nvcc") if shutil.which(tool) is None]
    if missing:
        raise SystemExit("Use an x64 Visual Studio Developer Prompt with CUDA 12.8. Missing: " + ", ".join(missing))
    cuda_version = subprocess.check_output(["nvcc", "--version"], text=True)
    if "release 12.8," not in cuda_version:
        raise SystemExit("Select CUDA Toolkit 12.8 to build against CapCap's bundled-stack CUDA libraries.")

    BUILD.mkdir(parents=True, exist_ok=True)
    nemo, sentencepiece = BUILD / "nemo", BUILD / "sentencepiece"
    _checkout("https://github.com/NVIDIA/NeMo-Speech.cpp.git", NEMO_VERSION, nemo)
    _checkout("https://github.com/google/sentencepiece.git", SENTENCEPIECE_VERSION, sentencepiece)
    _run("git", "-C", nemo, "-c", "core.longpaths=true", "submodule", "update", "--init", "--depth", "1", "llama.cpp")

    spm_build = BUILD / "spm_build"
    _run(
        "cmake", "-S", sentencepiece, "-B", spm_build, "-G", "Ninja", "-DCMAKE_BUILD_TYPE=Release",
        "-DSPM_ENABLE_SHARED=OFF", "-DSPM_ENABLE_TCMALLOC=OFF",
    )
    _run("cmake", "--build", spm_build, "--parallel", "6", "--target", "sentencepiece-static")
    for device in ("cpu", "cuda"):
        runtime_build = BUILD / f"{device}_build"
        args = [
            "cmake", "--preset", f"{device}-diar", "-S", nemo, "-B", runtime_build,
            "-DGGML_NATIVE=OFF", "-DGGML_OPENMP=OFF", "-DNEMO_SPEECH_BUILD_MIC_CAPTURE=OFF",
            f"-DSENTENCEPIECE_INCLUDE_DIR={(sentencepiece / 'src').as_posix()}",
            f"-DSENTENCEPIECE_LIB={(spm_build / 'src' / 'sentencepiece.lib').as_posix()}",
        ]
        if device == "cuda":
            # Embed Turing machine code and forward-compatible PTX for newer GPUs.
            args.extend(("-DCMAKE_CUDA_ARCHITECTURES=75", "-DCMAKE_CUDA_FLAGS=--compress-mode=size", "-DGGML_CUDA_NCCL=OFF"))
        _run(*args)
        _run("cmake", "--build", runtime_build, "--parallel", "6", "--target", "nemo_speech_cli")
        stage_runtime(device, runtime_build / "bin")

    stage_licenses(nemo, sentencepiece)
    stage_model()
    print(f"Nemotron payload ready under {RUNTIME} and {MODEL.parent}.")


if __name__ == "__main__":
    main()
