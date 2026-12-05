"""Bundled voice matching must work without an existing user model/download."""
import hashlib
import io
from pathlib import Path
import sys
from unittest.mock import patch

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "app")]

from scripts import build_speaker_identity as bundle
from services import speaker_identity as identity


@pytest.fixture
def model(monkeypatch):
    content = b"verified model fixture"
    monkeypatch.setattr(bundle, "MODEL_SHA256", hashlib.sha256(content).hexdigest())
    return content


def test_reuses_legacy_model_offline_and_stages_it_in_frozen_bundle(tmp_path, model):
    legacy = tmp_path / "models/pyannote" / bundle.MODEL_NAME
    legacy.parent.mkdir(parents=True)
    legacy.write_bytes(model)
    with patch.object(bundle, "urlopen", side_effect=AssertionError("Unexpected download")):
        source = bundle.stage_model(tmp_path)
        internal = tmp_path / "dist/CapCap/_internal"
        target = bundle.stage_model(internal, source=source)
        assert bundle.payload_present(internal)
        assert target.read_bytes() == model
        assert bundle.stage_model(internal) == target


def test_missing_model_is_downloaded_and_verified_at_build_time(tmp_path, model):
    with patch.object(bundle, "urlopen", return_value=io.BytesIO(model)) as download:
        destination = bundle.stage_model(tmp_path)
    assert download.call_args.args == (bundle.MODEL_URL,)
    assert destination.read_bytes() == model
    assert bundle.payload_present(tmp_path)


def test_invalid_download_never_replaces_existing_model(tmp_path, model):
    target = tmp_path / "models/speaker_identity" / bundle.MODEL_NAME
    target.parent.mkdir(parents=True)
    target.write_bytes(b"old invalid model")
    with patch.object(bundle, "urlopen", return_value=io.BytesIO(b"bad download")):
        with pytest.raises(ValueError, match="SHA-256"):
            bundle.stage_model(tmp_path)
    assert target.read_bytes() == b"old invalid model"
    assert list(target.parent.iterdir()) == [target]
    assert not bundle.payload_present(tmp_path)


def test_runtime_finds_bundled_model_on_a_fresh_install(tmp_path, monkeypatch):
    internal = tmp_path / "_internal"
    target = internal / "models/speaker_identity" / identity.MODEL_NAME
    target.parent.mkdir(parents=True)
    with target.open("wb") as handle:
        handle.truncate(39_593_761)
    user_models = tmp_path / "empty_user_models"
    monkeypatch.setattr(identity, "models_path", lambda *parts: str(user_models.joinpath(*parts)))
    monkeypatch.setattr(identity, "bundle_root", lambda: str(internal))
    assert identity.SpeakerIdentityService.model_path() == target


def test_installer_stages_model_even_when_reusing_the_application_binary(tmp_path, monkeypatch):
    from scripts import build_installer as installer

    dist = tmp_path / "dist/CapCap"
    dist.mkdir(parents=True)
    (dist / "CapCap.exe").write_bytes(b"existing executable")
    monkeypatch.setattr(installer, "ROOT_DIR", tmp_path)
    monkeypatch.setattr(installer, "DIST_APP_DIR", dist)
    monkeypatch.setattr(sys, "argv", ["build_installer.py"])
    with patch.object(installer, "payload_present", return_value=True), \
         patch.object(installer, "build_app") as build, \
         patch.object(installer, "stage_speaker_identity", return_value=tmp_path / "model.onnx") as stage, \
         patch.object(installer, "ensure_vc_redist", return_value=False):
        installer.build_installer()
    build.assert_not_called()
    assert stage.call_args_list[0].args == (tmp_path,)
    assert stage.call_args_list[1].args == (dist / "_internal",)
    assert stage.call_args_list[1].kwargs == {"source": tmp_path / "model.onnx"}
