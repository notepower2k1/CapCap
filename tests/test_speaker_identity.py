"""Voice enrollment and suggestions; automated tests do not download models."""
from copy import deepcopy
import hashlib
import json
import math
import os
from pathlib import Path
import sys
import threading
import time
from unittest.mock import MagicMock, patch
from uuid import uuid4

import numpy as np
import pytest
import soundfile as sf

ROOT = Path(__file__).resolve().parents[1]
for directory in (ROOT, ROOT / "app", ROOT / "ui"):
    sys.path.insert(0, str(directory))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from services import speaker_identity as identity
from services.series_memory import SeriesMemoryStore
from test_series_memory import APP, WORKSPACE, make_dialog, saved_series
from ui.widgets.series_memory_dialog import NEW_CHARACTER
from PySide6.QtWidgets import QMessageBox


def vector(axis=0):
    result = [0.] * identity.DIMENSION
    result[axis] = 1.
    return result


def sample(axis=0, *, key="sample", seconds=6, embedding=None):
    return dict(model=identity.MODEL_ID, vector=embedding or vector(axis), seconds=seconds, clips=2,
                fingerprint=hashlib.sha256(key.encode()).hexdigest())


def library():
    a, b = uuid4().hex, uuid4().hex
    return {"characters": {a: {"voice_samples": [sample(0)]}, b: {"voice_samples": [sample(1)]}}}, a, b


def test_voice_matches_follow_identity_when_local_speaker_numbers_change():
    series, a, b = library()
    result = identity.suggest_by_voice({"SPEAKER_00": sample(1), "SPEAKER_01": sample(0)}, series)
    assert result["SPEAKER_00"]["character"] == b
    assert result["SPEAKER_01"]["character"] == a
    assert all(item["status"] == "good" for item in result.values())


def test_ambiguous_and_short_matches_need_review_and_unknown_voice_is_new_candidate():
    series, a, b = library()
    close = [0.] * identity.DIMENSION
    close[0], close[1] = .72, math.sqrt(1 - .72 ** 2)
    result = identity.suggest_by_voice({"ambiguous": sample(embedding=close), "short": sample(0, seconds=2.5),
                                       "different": sample(2)}, series)
    assert result["ambiguous"]["status"] == "review"
    assert result["short"]["status"] == "review"
    assert result["different"]["status"] == "new"
    assert not result["different"]["character"]
    # One actor or diarization fragments must not be presented as two certain identities.
    result = identity.suggest_by_voice({"A": sample(0), "B": sample(0)}, series)
    assert result["A"]["status"] == result["B"]["status"] == "review"


def test_absent_references_do_not_invent_new_characters():
    assert identity.suggest_by_voice({"A": sample()}, {"characters": {}})["A"]["status"] == "no_reference"
    series, a, b = library()
    series["characters"][b].pop("voice_samples")
    assert identity.suggest_by_voice({"A": sample(2)}, series)["A"]["status"] == "unknown"


@pytest.mark.parametrize("bad", [dict(vector=[0.] * 512), dict(vector=[float("nan")] * 512),
    dict(vector=[1., 2.]), dict(seconds=float("inf")), dict(seconds=1), dict(model="different-model")])
def test_invalid_or_incompatible_samples_are_rejected(bad):
    value = dict(sample(), **bad)
    assert not identity.valid_sample(value)
    assert identity.suggest_by_voice({"A": value}, {"characters": {}}) == {}


def test_enrollment_is_deduplicated_bounded_and_does_not_mutate_library():
    series, a, _ = library()
    original = deepcopy(series)
    for index in range(10):
        series = identity.enroll_samples(series, {"A": a}, {"A": sample(key=str(index))})
    assert len(series["characters"][a]["voice_samples"]) == identity.MAX_SAMPLES
    unchanged = identity.enroll_samples(series, {"A": a}, {"A": sample(key="9")})
    assert unchanged == series
    assert len(original["characters"][a]["voice_samples"]) == 1


def test_registry_persists_enrollment_without_leaking_vectors_into_prompt(tmp_path):
    store, series, mapping = saved_series(tmp_path)
    series = identity.enroll_samples(series, mapping, {"SPEAKER_00": sample()})
    stored = store.save(series, expected_revision=series["revision"])
    assert store.load(series["id"])["characters"][mapping["SPEAKER_00"]]["voice_samples"] == [sample()]
    stored["characters"][mapping["SPEAKER_00"]]["voice_samples"][0]["vector"] = [1.]
    with pytest.raises(ValueError, match="voice samples"):
        store.save(stored, expected_revision=stored["revision"])


def test_clean_sampling_removes_overlap_and_uses_original_media_time():
    cues = [{"start": 0, "end": 10, "speaker": "A"}, {"start": 4, "end": 6, "speaker": "B"},
            {"start": 10, "end": 11, "speaker": "A"}, {"start": 12, "end": 18, "speaker": "B"}]
    spans = identity.clean_intervals(cues)
    assert all(b <= 4 or a >= 6 for a, b in spans["A"])
    assert spans["B"] == [(12.08, 17.92)]
    cues = [{"start": 100, "end": 106, "speaker": "A", "_completed_timing": {
        "start": 100, "end": 106, "media_start": 20, "media_end": 26}}]
    assert identity.clean_intervals(cues)["A"] == [(20.08, 25.92)]


def fake_extraction(tmp_path, *, silence=False):
    audio, model = tmp_path / "original.wav", tmp_path / "model.onnx"
    data = np.zeros(16000 * 9, dtype=np.float32) if silence else .2 * np.sin(np.arange(16000 * 9) * .2)
    sf.write(audio, data, 16000)
    model.write_bytes(b"model")
    extractor = MagicMock()
    extractor.is_ready.return_value = True
    extractor.compute.return_value = vector()
    return audio, model, extractor


def test_extraction_uses_cache_and_invalidates_when_speaker_labels_change(tmp_path):
    audio, model, extractor = fake_extraction(tmp_path)
    cues = [{"start": 0, "end": 4, "speaker": "A"}, {"start": 4, "end": 9, "speaker": "A"}]
    service = identity.SpeakerIdentityService()
    with patch.object(service, "model_path", return_value=model), \
         patch.object(identity, "MODEL_SHA256", hashlib.sha256(b"model").hexdigest()), \
         patch("sherpa_onnx.SpeakerEmbeddingExtractor", return_value=extractor) as factory:
        first = service.extract(audio, cues, str(tmp_path))
        assert "A" in first
        assert identity.valid_sample(first["A"])
        second = service.extract(audio, cues, str(tmp_path))
        assert second == first
        assert factory.call_count == 1
        service.extract(audio, [dict(cue, speaker="B") for cue in cues], str(tmp_path))
        assert factory.call_count == 2


def test_silence_and_too_short_audio_are_not_enrolled(tmp_path):
    audio, model, extractor = fake_extraction(tmp_path, silence=True)
    service = identity.SpeakerIdentityService()
    with patch.object(service, "model_path", return_value=model), \
         patch.object(identity, "MODEL_SHA256", hashlib.sha256(b"model").hexdigest()), \
         patch("sherpa_onnx.SpeakerEmbeddingExtractor", return_value=extractor):
        assert service.extract(audio, [{"start": 0, "end": 6, "speaker": "A"}], str(tmp_path)) == {}
    extractor.compute.assert_not_called()
    assert service.extract(audio, [{"start": 0, "end": .5, "speaker": "A"}], str(tmp_path)) == {}


def test_cached_samples_survive_readonly_cache_and_cancel_does_not_publish(tmp_path):
    audio, model, extractor = fake_extraction(tmp_path)
    service = identity.SpeakerIdentityService()
    cues = [{"start": 0, "end": 6, "speaker": "A"}]
    with patch.object(service, "model_path", return_value=model), \
         patch.object(identity, "MODEL_SHA256", hashlib.sha256(b"model").hexdigest()), \
         patch("sherpa_onnx.SpeakerEmbeddingExtractor", return_value=extractor), \
         patch("services.project_service.ProjectService._write_json_atomically", side_effect=OSError("read-only")):
        assert "A" in service.extract(audio, cues, str(tmp_path))
    with pytest.raises(InterruptedError):
        service.extract(audio, cues, str(tmp_path), is_canceled=lambda: True)
    assert not (tmp_path / "analysis" / "speaker_voiceprints.json").exists()


def test_ui_prefills_by_voice_and_never_overwrites_a_manual_selection(tmp_path):
    _, series, mapping = saved_series(tmp_path)
    series = identity.enroll_samples(series, mapping, {"SPEAKER_00": sample(0), "SPEAKER_01": sample(1)})
    store = SeriesMemoryStore(tmp_path)
    series = store.save(series, expected_revision=series["revision"])
    gui, _, dialog = make_dialog(tmp_path)
    dialog.selector.setCurrentIndex(dialog.selector.findData(series["id"]))
    dialog.voice.completed({"SPEAKER_00": sample(1), "SPEAKER_01": sample(0)}, "")
    assert dialog.combos["SPEAKER_00"].currentData() == mapping["SPEAKER_01"]
    assert dialog.combos["SPEAKER_01"].currentData() == mapping["SPEAKER_00"]
    dialog.combos["SPEAKER_00"].setCurrentIndex(dialog.combos["SPEAKER_00"].findData(mapping["SPEAKER_00"]))
    dialog.voice.refresh()
    assert dialog.combos["SPEAKER_00"].currentData() == mapping["SPEAKER_00"]
    dialog.accept()
    gui.close()


def test_fresh_voice_samples_can_suggest_new_links_after_speaker_redetection(tmp_path):
    from services.series_memory import binding_for
    store, series, mapping = saved_series(tmp_path)
    series = store.save(identity.enroll_samples(series, mapping, {"SPEAKER_00": sample(0), "SPEAKER_01": sample(1)}),
                        expected_revision=series["revision"])
    gui, controller, initial = make_dialog(tmp_path)
    initial.accept()
    old_cues = deepcopy(gui.current_segments)
    controller.set_series_binding(binding_for(series, mapping, old_cues, "en", "vi"))
    gui.current_segments[0]["speaker"], gui.current_segments[1]["speaker"] = "SPEAKER_01", "SPEAKER_00"
    from ui.widgets.series_memory_dialog import SeriesMemoryDialog
    dialog = SeriesMemoryDialog(controller)
    assert dialog.stale_binding
    assert all(not combo.currentData() for combo in dialog.combos.values())
    dialog.voice.completed({"SPEAKER_00": sample(1), "SPEAKER_01": sample(0)}, "")
    assert dialog.combos["SPEAKER_00"].currentData() == mapping["SPEAKER_01"]
    assert dialog.combos["SPEAKER_01"].currentData() == mapping["SPEAKER_00"]
    assert dialog.suggested_links  # still requires confirmation, not silently applied
    dialog.accept()
    gui.close()


def test_possible_new_character_and_voice_are_only_saved_by_explicit_update(tmp_path):
    store, series, mapping = saved_series(tmp_path)
    series = identity.enroll_samples(series, mapping, {"SPEAKER_00": sample(0), "SPEAKER_01": sample(1)})
    series = store.save(series, expected_revision=series["revision"])
    before = store.path(series["id"]).read_bytes()
    workspace = deepcopy(WORKSPACE)
    workspace["profiles"]["SPEAKER_01"]["name"] = "New person"
    gui, controller, dialog = make_dialog(tmp_path, workspace=workspace)
    dialog.selector.setCurrentIndex(dialog.selector.findData(series["id"]))
    dialog.voice.completed({"SPEAKER_00": sample(0), "SPEAKER_01": sample(2, key="new")}, "")
    assert dialog.combos["SPEAKER_01"].currentData() == NEW_CHARACTER
    assert store.path(series["id"]).read_bytes() == before
    with patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
        dialog.publish()
    saved = store.load(series["id"])
    assert len(saved["characters"]) == 3
    character = dialog.combos["SPEAKER_01"].currentData()
    assert saved["characters"][character]["voice_samples"][0]["fingerprint"] == sample(2, key="new")["fingerprint"]
    assert "series_memory" not in controller.workspace()
    dialog.accept()
    gui.close()


def test_first_episode_create_enrolls_samples_in_one_action(tmp_path):
    gui, controller, dialog = make_dialog(tmp_path)
    dialog.voice.completed({"SPEAKER_00": sample(0), "SPEAKER_01": sample(1)}, "")
    with patch.object(dialog, "choose_series_action", return_value="create"), \
         patch("ui.widgets.series_memory_dialog.QInputDialog.getText", return_value=("Series", True)):
        dialog.create_series()
    series = dialog.store.list()[0]
    assert all(profile.get("voice_samples") for profile in series["characters"].values())
    dialog.accept()
    gui.close()


@pytest.mark.parametrize("close_early", [False, True])
def test_background_extraction_keeps_manual_choice_and_cancels_cleanly(tmp_path, close_early):
    from PySide6.QtCore import QTimer
    store, series, mapping = saved_series(tmp_path)
    series = identity.enroll_samples(series, mapping, {"SPEAKER_00": sample(0), "SPEAKER_01": sample(1)})
    series = store.save(series, expected_revision=series["revision"])
    with patch.object(QTimer, "singleShot"):
        gui, controller, dialog = make_dialog(tmp_path)
    dialog.selector.setCurrentIndex(dialog.selector.findData(series["id"]))
    audio = Path(controller.root()) / "source" / "extracted_audio.wav"
    sf.write(audio, np.ones(32000) * .1, 16000)
    gui.current_project_state.set_artifact("extracted_audio", str(audio))
    release, entered = threading.Event(), threading.Event()
    before = store.path(series["id"]).read_bytes()

    def extract(*args, **kwargs):
        entered.set()
        assert release.wait(3)
        if kwargs["is_canceled"]():
            raise InterruptedError("canceled")
        return {"SPEAKER_00": sample(1), "SPEAKER_01": sample(0)}

    with patch.object(identity.SpeakerIdentityService, "extract", side_effect=extract):
        dialog.voice.start()
        worker = dialog.voice.worker
        assert entered.wait(2)
        assert dialog.voice.busy
        assert not dialog.publish_button.isEnabled()
        combo = dialog.combos["SPEAKER_00"]
        combo.setCurrentIndex(combo.findData(mapping["SPEAKER_00"]))
        dialog.link_changed("SPEAKER_00")
        if close_early:
            dialog.accept()
        release.set()
        assert worker.wait(3000)
        deadline = time.monotonic() + 2
        while dialog.voice.busy and time.monotonic() < deadline:
            APP.processEvents()
        APP.processEvents()
    assert combo.currentData() == mapping["SPEAKER_00"]
    assert store.path(series["id"]).read_bytes() == before
    if close_early:
        assert not dialog.voice.samples
    else:
        assert dialog.voice.samples
        assert dialog.combos["SPEAKER_01"].currentData() == mapping["SPEAKER_00"]
    dialog.accept()
    gui.close()


def test_voice_matching_resource_uses_official_checksum_and_existing_model(tmp_path):
    from services.resource_download_service import ResourceDownloadService
    service = ResourceDownloadService(str(tmp_path))
    with patch.object(identity.SpeakerIdentityService, "model_path", return_value=tmp_path / "missing.onnx"):
        assert not service.is_resource_installed("speaker_identity:model")
    with patch.object(service, "_download_file") as download:
        service.download_resource("speaker_identity:model")
    assert download.call_args.args[0] == identity.MODEL_URL
    assert download.call_args.kwargs["sha256"] == identity.MODEL_SHA256
