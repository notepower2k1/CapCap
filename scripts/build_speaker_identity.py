"""Stage the verified speaker matching model for source and frozen builds."""
import hashlib
from pathlib import Path
import shutil
import sys
from tempfile import NamedTemporaryFile
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))

from services.speaker_identity import MODEL_NAME, MODEL_SHA256, MODEL_URL


def payload_present(root):
    path = Path(root) / "models" / "speaker_identity" / MODEL_NAME
    return _verified(path)


def _verified(path):
    if not path.is_file():
        return False
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest() == MODEL_SHA256


def stage_model(root=ROOT, *, source=None):
    root = Path(root)
    destination = root / "models" / "speaker_identity" / MODEL_NAME
    if _verified(destination):
        return destination
    candidate = Path(source) if source is not None else root / "models" / "pyannote" / MODEL_NAME
    destination.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=destination.parent, delete=False) as temporary:
        staged = Path(temporary.name)
    try:
        if _verified(candidate):
            shutil.copyfile(candidate, staged)
        else:
            print(f"Downloading bundled speaker matching model: {MODEL_NAME}", flush=True)
            with urlopen(MODEL_URL, timeout=60) as response, staged.open("wb") as output:
                shutil.copyfileobj(response, output)
        if not _verified(staged):
            raise ValueError("Speaker matching model failed its SHA-256 check.")
        staged.replace(destination)
    finally:
        staged.unlink(missing_ok=True)
    return destination
