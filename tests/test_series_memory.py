"""Cross-episode identity, snapshot isolation, persistence and UI contracts."""
from copy import deepcopy
import os
from pathlib import Path
import sys
from unittest.mock import MagicMock, patch

import pytest

ROOT = Path(__file__).resolve().parents[1]
for directory in (ROOT, ROOT / "app", ROOT / "ui"):
    sys.path.insert(0, str(directory))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QRect, Qt, QTimer
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox, QTableWidgetItem, QWidget
from services.character_workspace import guidance, load_workspace, save_workspace, with_speakers
from services.project_service import ProjectService
from services.series_memory import SeriesMemoryStore, applied_guidance, apply_memory, binding_for, current_mapping, publish_profiles, speaker_readiness, suggest_links
from ui.controllers.character_controller import CharacterController
from ui.widgets.series_memory_dialog import NEW_CHARACTER, SeriesMemoryDialog, fit_choice_message_box

APP = QApplication.instance() or QApplication([])
CUES = [dict(start=0, end=1, text="Hello junior", speaker="SPEAKER_00"),
        dict(start=2, end=3, text="Hello senior", speaker="SPEAKER_01")]
WORKSPACE = {"context": "Episode one at school", "profiles": {
    "SPEAKER_00": {"name": "Minh", "gender": "nam", "role": "sinh viên năm ba",
                   "relations": {"SPEAKER_01": {"self": "anh", "address": "em", "relationship": "đàn em"}}},
    "SPEAKER_01": {"name": "Hà", "gender": "nữ", "role": "sinh viên năm nhất",
                   "relations": {"SPEAKER_00": {"self": "em", "address": "anh", "relationship": "đàn anh"}}},
}}


def saved_series(tmp_path):
    store = SeriesMemoryStore(tmp_path)
    series = store.create("Chuyện sân trường", "vi")
    series, mapping = publish_profiles(series, WORKSPACE, {}, create_speakers=list(WORKSPACE["profiles"]))
    series["notes"] = "Giữ nguyên tên nhân vật giữa các tập."
    series["glossary"] = [{"source": "学长", "translation": "đàn anh"}]
    return store, store.save(series, expected_revision=1), mapping


def test_unicode_roundtrip_and_cross_episode_ids_are_remapped_explicitly(tmp_path):
    store, series, mapping = saved_series(tmp_path)
    other = with_speakers({"context": "Episode two on a train", "profiles": {}}, CUES)
    reversed_map = {"SPEAKER_00": mapping["SPEAKER_01"], "SPEAKER_01": mapping["SPEAKER_00"]}
    binding = binding_for(series, reversed_map, CUES, "zh", "vi")
    applied = apply_memory(other, store.load(series["id"]), binding, CUES, "zh", "vi")
    assert applied["profiles"]["SPEAKER_00"]["name"] == "Hà"
    assert applied["profiles"]["SPEAKER_00"]["relations"]["SPEAKER_01"]["self"] == "em"
    assert applied["profiles"]["SPEAKER_01"]["relations"]["SPEAKER_00"]["self"] == "anh"
    assert applied["context"] == other["context"]
    assert "学长 -> đàn anh" in guidance(applied)
    assert all(character not in ("SPEAKER_00", "SPEAKER_01") for character in series["characters"])
    assert "series_memory" not in other
    assert store.list()[0]["name"] == "Chuyện sân trường"


def test_series_changes_and_deletion_do_not_change_project_snapshots(tmp_path):
    store, series, mapping = saved_series(tmp_path)
    binding = binding_for(series, mapping, CUES, "en", "vi")
    applied = apply_memory(WORKSPACE, series, binding, CUES, "en", "vi")
    original = deepcopy(applied)
    series["notes"] = "New common rules"
    series["characters"][mapping["SPEAKER_00"]]["name"] = "New name"
    revised = store.save(series, expected_revision=series["revision"])
    assert applied == original
    store.delete(series["id"], expected_revision=revised["revision"])
    assert applied == original
    assert "Giữ nguyên tên" in guidance(applied)


def test_mapping_is_not_inferred_from_speaker_numbers_and_stale_links_are_rejected(tmp_path):
    _, series, mapping = saved_series(tmp_path)
    assert current_mapping({}, series, CUES, "en", "vi") == {}
    binding = binding_for(series, mapping, CUES, "en", "vi")
    changed = deepcopy(CUES)
    changed[0]["speaker"] = "SPEAKER_01"
    assert current_mapping(binding, series, changed, "en", "vi") == {}
    with pytest.raises(ValueError, match="speaker labels changed"):
        apply_memory(WORKSPACE, series, binding, changed, "en", "vi")
    with pytest.raises(ValueError, match="different target language"):
        binding_for(series, mapping, CUES, "en", "ja")


def test_partial_episode_does_not_erase_known_profiles_or_unmapped_relationships(tmp_path):
    _, series, mapping = saved_series(tmp_path)
    episode = {"profiles": {"NEW_00": {"name": "", "role": "", "relations": {}}}}
    updated, _ = publish_profiles(series, episode, {"NEW_00": mapping["SPEAKER_00"]})
    assert updated == series
    episode["profiles"]["NEW_00"]["role"] = "new role"
    updated, _ = publish_profiles(series, episode, {"NEW_00": mapping["SPEAKER_00"]})
    assert updated["characters"][mapping["SPEAKER_00"]]["role"] == "new role"
    assert updated["characters"][mapping["SPEAKER_00"]]["relations"] == series["characters"][mapping["SPEAKER_00"]]["relations"]


def test_conflicting_fragments_cannot_silently_overwrite_same_character(tmp_path):
    store, series, mapping = saved_series(tmp_path)
    before = store.path(series["id"]).read_bytes()
    with pytest.raises(ValueError, match="profiles conflict"):
        publish_profiles(series, WORKSPACE, {speaker: mapping["SPEAKER_00"] for speaker in WORKSPACE["profiles"]})
    assert store.path(series["id"]).read_bytes() == before


def test_compatible_fragments_can_share_one_stable_character(tmp_path):
    _, series, mapping = saved_series(tmp_path)
    profiles = {"profiles": {"A": {"name": "Minh"}, "B": {"role": "sinh viên năm ba"}}}
    updated, result = publish_profiles(series, profiles, {"A": mapping["SPEAKER_00"], "B": mapping["SPEAKER_00"]})
    assert result["A"] == result["B"]
    assert updated["characters"][result["A"]]["name"] == "Minh"


def test_atomic_write_failure_and_stale_revision_preserve_previous_memory(tmp_path):
    store, series, _ = saved_series(tmp_path)
    stale = deepcopy(series)
    series["notes"] = "New revision"
    revised = store.save(series, expected_revision=series["revision"])
    before = store.path(series["id"]).read_bytes()
    with pytest.raises(ValueError, match="changed"):
        store.save(stale, expected_revision=stale["revision"])
    with pytest.raises(ValueError, match="changed"):
        store.delete(stale["id"], expected_revision=stale["revision"])
    with patch.object(ProjectService, "_write_json_atomically", side_effect=OSError("disk full")):
        with pytest.raises(OSError):
            store.save(revised, expected_revision=revised["revision"])
    assert store.path(series["id"]).read_bytes() == before


def test_store_lock_prevents_two_windows_from_publishing_simultaneously(tmp_path):
    store, series, _ = saved_series(tmp_path)
    with store._write_lock():
        with pytest.raises(ValueError, match="another window"):
            SeriesMemoryStore(tmp_path).save(series, expected_revision=series["revision"])


@pytest.mark.parametrize("bad_id", ["../project", "../../outside", "", "not-a-uuid"])
def test_invalid_ids_cannot_address_other_files(tmp_path, bad_id):
    store = SeriesMemoryStore(tmp_path)
    with pytest.raises(ValueError, match="Invalid series ID"):
        store.load(bad_id)


def test_corrupt_record_and_duplicate_terminology_are_rejected(tmp_path):
    store, series, _ = saved_series(tmp_path)
    (store.directory / "invalid.json").write_text("{", encoding="utf-8")
    assert len(store.list()) == 1
    series["glossary"] = [{"source": "Term", "translation": "A"}, {"source": "term", "translation": "B"}]
    with pytest.raises(ValueError, match="only once"):
        store.save(series, expected_revision=series["revision"])


def make_dialog(tmp_path, *, video="episode.mp4", workspace=None, language="vi"):
    gui = QWidget()
    gui.workspace_root = str(tmp_path)
    gui.project_service = ProjectService(str(tmp_path))
    gui.current_project_state = gui.project_service.ensure_project(str(tmp_path / video))
    gui.current_segments = deepcopy(CUES)
    gui.current_translated_segments = deepcopy(CUES)
    gui.get_source_language_code = lambda: "en"
    gui.get_target_language_code = lambda: language
    gui.get_transcription_engine = lambda: "whisper"
    gui._speaker_voice_assignments = lambda: gui.current_project_state.settings.get("speaker_voice_assignments", {})
    gui.refresh_ui_state = MagicMock()
    save_workspace(gui.current_project_state.project_root, deepcopy(workspace or WORKSPACE))
    controller = CharacterController(gui)
    dialog = SeriesMemoryDialog(controller)
    return gui, controller, dialog


def test_ui_updates_shared_memory_without_applying_changes_to_episode(tmp_path):
    _, series, _ = saved_series(tmp_path)
    gui, controller, dialog = make_dialog(tmp_path)
    original = controller.workspace()
    dialog.selector.setCurrentIndex(dialog.selector.findData(series["id"]))
    dialog.notes.setPlainText("Shared names")
    dialog.terms.setRowCount(1)
    dialog.terms.setItem(0, 0, QTableWidgetItem("Senior"))
    dialog.terms.setItem(0, 1, QTableWidgetItem("đàn anh"))
    with patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
        dialog.publish()
    assert len(dialog.series["characters"]) == 2
    assert controller.workspace() == original
    assert "series_memory" not in controller.workspace()
    assert gui.current_project_state.settings["series_memory_binding"]["speaker_map"]
    dialog.apply()
    assert dialog.result() == QDialog.Accepted
    saved = load_workspace(gui.current_project_state.project_root)
    assert "Shared names" in guidance(saved)
    assert "Senior -> đàn anh" in ProjectService.load_dialogue_context(gui.current_project_state.project_root)
    assert gui.current_project_state.settings["translation_signature"] == ""
    gui.close()


def test_ui_new_series_copies_profiles_and_uses_them_in_one_action(tmp_path):
    gui, controller, dialog = make_dialog(tmp_path)
    assert not dialog.optional_toggle.isChecked()
    assert dialog.optional_panel.isHidden()
    with patch.object(dialog, "choose_series_action", return_value="create"), \
         patch("ui.widgets.series_memory_dialog.QInputDialog.getText", return_value=("My series", True)):
        dialog.create_series()
    series = dialog.store.list()[0]
    assert len(series["characters"]) == 2
    assert series["notes"] == ""
    assert "context" not in series
    assert series["revision"] == 1
    assert controller.workspace()["series_memory"]["id"] == series["id"]
    assert controller.workspace()["context"] == WORKSPACE["context"]
    assert len(gui.current_project_state.settings["series_memory_binding"]["speaker_map"]) == 2
    assert not dialog.suggested_links
    dialog.optional_toggle.setChecked(True)
    assert not dialog.optional_panel.isHidden()
    dialog.accept()
    gui.close()


def test_create_choice_existing_does_not_create_or_apply_any_memory(tmp_path):
    store, series, _ = saved_series(tmp_path)
    before = store.path(series["id"]).read_bytes()
    gui, controller, dialog = make_dialog(tmp_path)
    with patch.object(dialog, "choose_series_action", return_value="existing"), \
         patch("ui.widgets.series_memory_dialog.QInputDialog.getText") as name:
        dialog.create_series()
    name.assert_not_called()
    assert len(store.list()) == 1
    assert store.path(series["id"]).read_bytes() == before
    assert dialog.selector.currentData() == series["id"]
    assert "series_memory" not in controller.workspace()
    dialog.accept()
    gui.close()


def test_creating_another_series_never_overwrites_previous_series(tmp_path):
    store, original, _ = saved_series(tmp_path)
    before = store.path(original["id"]).read_bytes()
    gui, controller, dialog = make_dialog(tmp_path)
    dialog.selector.setCurrentIndex(dialog.selector.findData(original["id"]))
    with patch.object(dialog, "choose_series_action", return_value="create"), \
         patch("ui.widgets.series_memory_dialog.QInputDialog.getText", return_value=("Independent series", True)):
        dialog.create_series()
    assert len(store.list()) == 2
    assert store.path(original["id"]).read_bytes() == before
    assert controller.workspace()["series_memory"]["id"] != original["id"]
    assert set(dialog.series["characters"]).isdisjoint(original["characters"])
    dialog.accept()
    gui.close()


@pytest.mark.parametrize("choice", [None, "create"])
def test_cancelled_series_creation_leaves_library_and_project_untouched(tmp_path, choice):
    store, series, _ = saved_series(tmp_path)
    before = store.path(series["id"]).read_bytes()
    gui, controller, dialog = make_dialog(tmp_path)
    with patch.object(dialog, "choose_series_action", return_value=choice), \
         patch("ui.widgets.series_memory_dialog.QInputDialog.getText", return_value=("", False)):
        dialog.create_series()
    assert len(store.list()) == 1
    assert store.path(series["id"]).read_bytes() == before
    assert "series_memory" not in controller.workspace()
    dialog.accept()
    gui.close()


def test_suggestions_use_unique_names_and_exclude_generic_speaker_labels(tmp_path):
    _, series, mapping = saved_series(tmp_path)
    assert suggest_links(WORKSPACE, series) == mapping
    duplicate = deepcopy(series)
    duplicate["characters"][mapping["SPEAKER_01"]]["name"] = "Minh"
    assert suggest_links(WORKSPACE, duplicate) == {}
    generic = deepcopy(series)
    generic["characters"][mapping["SPEAKER_00"]]["name"] = "SPEAKER_00"
    assert suggest_links({"profiles": {"OTHER_ID": {"name": "SPEAKER_00"}}}, generic) == {}


def test_name_suggestions_need_confirmation_and_saved_links_do_not_ask_again(tmp_path):
    store, series, mapping = saved_series(tmp_path)
    before = store.path(series["id"]).read_bytes()
    gui, controller, dialog = make_dialog(tmp_path)
    dialog.selector.setCurrentIndex(dialog.selector.findData(series["id"]))
    assert dialog.suggested_links == mapping
    with patch.object(QMessageBox, "question", return_value=QMessageBox.No):
        dialog.apply()
    assert "series_memory" not in controller.workspace()
    assert dialog.suggested_links == mapping
    with patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
        dialog.apply()
    assert controller.workspace()["series_memory"]["id"] == series["id"]
    assert store.path(series["id"]).read_bytes() == before
    reopened = SeriesMemoryDialog(controller)
    assert reopened.selector.currentData() == series["id"]
    assert not reopened.suggested_links
    with patch.object(QMessageBox, "question") as question:
        reopened.apply()
    question.assert_not_called()
    gui.close()


def test_use_does_not_publish_new_characters_without_explicit_update(tmp_path):
    store, series, _ = saved_series(tmp_path)
    before = store.path(series["id"]).read_bytes()
    workspace = deepcopy(WORKSPACE)
    workspace["profiles"]["SPEAKER_01"]["name"] = "Another character"
    gui, controller, dialog = make_dialog(tmp_path, workspace=workspace)
    dialog.selector.setCurrentIndex(dialog.selector.findData(series["id"]))
    combo = dialog.combos["SPEAKER_01"]
    combo.setCurrentIndex(combo.findData(NEW_CHARACTER))
    with patch.object(dialog, "show_error") as error:
        dialog.apply()
    assert error.called
    assert store.path(series["id"]).read_bytes() == before
    assert "series_memory" not in controller.workspace()
    with patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
        dialog.publish()
    assert len(store.load(series["id"])["characters"]) == 3
    assert "series_memory" not in controller.workspace()
    published = store.path(series["id"]).read_bytes()
    dialog.apply()
    assert controller.workspace()["profiles"]["SPEAKER_01"]["name"] == "Another character"
    assert store.path(series["id"]).read_bytes() == published
    gui.close()


def test_series_choice_defaults_to_existing_and_cancel_has_no_side_effects(tmp_path):
    saved_series(tmp_path)
    gui, _, dialog = make_dialog(tmp_path)

    def choose_default():
        box = APP.activeModalWidget()
        assert isinstance(box, QMessageBox)
        assert box.buttonRole(box.defaultButton()) == QMessageBox.AcceptRole
        box.defaultButton().click()

    QTimer.singleShot(0, choose_default)
    assert dialog.choose_series_action() == "existing"
    QTimer.singleShot(0, lambda: APP.activeModalWidget().escapeButton().click())
    assert dialog.choose_series_action() is None
    dialog.accept()
    gui.close()


def test_ui_new_episode_does_not_reuse_speaker_numbers_and_applies_reviewed_mapping(tmp_path):
    _, series, mapping = saved_series(tmp_path)
    empty = with_speakers({"context": "A different episode", "profiles": {}}, CUES)
    gui, controller, dialog = make_dialog(tmp_path, workspace=empty)
    dialog.selector.setCurrentIndex(dialog.selector.findData(series["id"]))
    assert all(not combo.currentData() for combo in dialog.combos.values())
    dialog.combos["SPEAKER_00"].setCurrentIndex(dialog.combos["SPEAKER_00"].findData(mapping["SPEAKER_01"]))
    dialog.combos["SPEAKER_01"].setCurrentIndex(dialog.combos["SPEAKER_01"].findData(mapping["SPEAKER_00"]))
    dialog.apply()
    applied = controller.workspace()
    assert applied["profiles"]["SPEAKER_00"]["name"] == "Hà"
    assert applied["profiles"]["SPEAKER_01"]["name"] == "Minh"
    assert [cue["speaker"] for cue in gui.current_segments] == ["SPEAKER_00", "SPEAKER_01"]
    restored = SeriesMemoryDialog(controller)
    assert restored.combos["SPEAKER_00"].currentData() == mapping["SPEAKER_01"]
    restored.detach()
    assert "series_memory" not in controller.workspace()
    assert controller.workspace()["profiles"]["SPEAKER_00"]["name"] == "Hà"
    assert gui.current_project_state.settings["series_memory_binding"] == {}
    gui.close()


def test_ui_rejects_stale_transcript_and_language_mismatch(tmp_path):
    _, series, _ = saved_series(tmp_path)
    gui, controller, dialog = make_dialog(tmp_path, language="ja")
    dialog.selector.setCurrentIndex(dialog.selector.findData(series["id"]))
    before = controller.workspace()
    with patch.object(dialog, "show_error") as error:
        dialog.apply()
    assert error.called
    assert controller.workspace() == before
    gui.current_segments[0]["text"] = "changed while open"
    with pytest.raises(ValueError, match="Transcript changed"):
        dialog.check_project()
    gui.close()


def test_ui_button_respects_transcript_and_workflow_prerequisites(tmp_path):
    gui, controller, dialog = make_dialog(tmp_path)
    panel = controller.build_panel()
    assert controller.series_button.isEnabled()
    gui.current_segments = []
    controller.refresh()
    assert not controller.series_button.isEnabled()
    gui.current_segments = deepcopy(CUES)
    controller.busy = True
    controller.refresh()
    assert not controller.series_button.isEnabled()
    dialog.accept()
    panel.close()
    gui.close()


def test_explicit_series_context_is_used_when_automatic_analysis_is_off(tmp_path):
    from workflows.prepare_workflow import PrepareWorkflow
    store, series, mapping = saved_series(tmp_path)
    video = tmp_path / "episode.mp4"
    video.touch()
    workflow = PrepareWorkflow(str(tmp_path))
    state = workflow.project_service.ensure_project(str(video))
    binding = binding_for(series, mapping, CUES, "en", "vi")
    workspace = apply_memory(WORKSPACE, series, binding, CUES, "en", "vi")
    save_workspace(state.project_root, workspace)
    assert applied_guidance(workspace, CUES, "en", "ja") == ""
    changed = deepcopy(CUES)
    changed[0]["text"] = "different episode"
    assert applied_guidance(workspace, changed, "en", "vi") == ""
    with patch.dict(os.environ, {"CAPCAP_RUNTIME_PROFILE": "local"}), \
         patch("workflows.prepare_workflow.ResourceDownloadService.validate_pipeline_runtime", return_value=[]), \
         patch("workflows.prepare_workflow.ResourceDownloadService.validate_ocr_runtime", return_value=[]), \
         patch("workflows.prepare_workflow.subprocess.run"), \
         patch("services.character_workspace.analyze_characters") as analyze, \
         patch.object(workflow.engine_runtime, "transcribe_video_ocr", return_value=CUES), \
         patch.object(workflow.engine_runtime, "translate_segments", return_value=CUES) as translate:
        workflow.run(str(video), source_language="en", transcription_engine="ocr", analyze_dialogue_context=False)
        assert "学长 -> đàn anh" in translate.call_args.kwargs["context_guidance"]
        assert "self=anh, address=em" in translate.call_args.kwargs["context_guidance"]
        analyze.assert_not_called()


def test_readiness_counts_dialogue_labels_in_metadata_and_ignores_empty_rows():
    rows = [{"text": "one", "metadata": {"speaker": "A"}}, {"original_text": "two", "speaker": "B"},
            {"text": "missing"}, {"text": " "}]
    assert speaker_readiness(rows, {"A": "known"}) == {
        "total": 3, "missing": 1, "speakers": {"A", "B"}, "unlinked": {"B"}}


def test_missing_labels_can_apply_shared_rules_without_character_rules(tmp_path):
    _, series, _ = saved_series(tmp_path)
    gui, controller, initial = make_dialog(tmp_path)
    initial.accept()
    for cue in gui.current_segments:
        cue.pop("speaker", None)
    dialog = SeriesMemoryDialog(controller)
    dialog.selector.setCurrentIndex(dialog.selector.findData(series["id"]))
    assert not dialog.detection_button.isHidden()
    with patch.object(dialog, "choose_readiness_action", return_value="shared") as choice, \
         patch.object(QMessageBox, "question") as confirmation:
        dialog.apply()
    assert choice.call_args.args[0]["missing"] == 2
    confirmation.assert_not_called()
    workspace = controller.workspace()
    assert workspace["series_memory"]["shared_only"]
    assert workspace["profiles"] == WORKSPACE["profiles"]  # kept for future editing
    context = ProjectService.load_dialogue_context(controller.root())
    assert "学长 -> đàn anh" in context
    assert "[SPEAKER_00]" not in context
    assert "self=anh" not in context
    assert gui.current_project_state.settings["series_memory_binding"]["speaker_map"] == {}
    gui.close()


def test_missing_labels_can_cancel_without_changing_project_or_library(tmp_path):
    store, series, _ = saved_series(tmp_path)
    gui, controller, initial = make_dialog(tmp_path)
    initial.accept()
    for cue in gui.current_segments:
        cue["speaker"] = ""
    dialog = SeriesMemoryDialog(controller)
    dialog.selector.setCurrentIndex(dialog.selector.findData(series["id"]))
    original, library = controller.workspace(), store.path(series["id"]).read_bytes()
    with patch.object(dialog, "choose_readiness_action", return_value="review"):
        dialog.apply()
    assert controller.workspace() == original
    assert store.path(series["id"]).read_bytes() == library
    dialog.accept()
    gui.close()


def test_partial_labels_allow_explicit_use_of_selected_characters(tmp_path):
    _, series, _ = saved_series(tmp_path)
    gui, controller, initial = make_dialog(tmp_path)
    initial.accept()
    gui.current_segments[1]["speaker"] = ""
    dialog = SeriesMemoryDialog(controller)
    dialog.selector.setCurrentIndex(dialog.selector.findData(series["id"]))
    with patch.object(dialog, "choose_readiness_action", return_value="selected") as choice, \
         patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
        dialog.apply()
    assert choice.call_args.args[0]["missing"] == 1
    assert set(gui.current_project_state.settings["series_memory_binding"]["speaker_map"]) == {"SPEAKER_00"}
    assert not controller.workspace()["series_memory"]["shared_only"]
    gui.close()


def test_unlinked_speakers_require_explicit_choice_before_applying(tmp_path):
    _, series, _ = saved_series(tmp_path)
    gui, controller, dialog = make_dialog(tmp_path)
    dialog.selector.setCurrentIndex(dialog.selector.findData(series["id"]))
    dialog.combos["SPEAKER_01"].setCurrentIndex(0)
    with patch.object(dialog, "choose_readiness_action", return_value="review") as choice:
        dialog.apply()
    assert choice.call_args.args[0]["unlinked"] == {"SPEAKER_01"}
    assert "series_memory" not in controller.workspace()
    dialog.accept()
    gui.close()


def test_detect_action_uses_existing_speaker_worker_without_context_analysis(tmp_path):
    _, series, _ = saved_series(tmp_path)
    gui, controller, initial = make_dialog(tmp_path)
    initial.accept()
    gui.current_segments = [dict(text="Hello", start=0, end=1)]
    dialog = SeriesMemoryDialog(controller)
    dialog.selector.setCurrentIndex(dialog.selector.findData(series["id"]))
    with patch.object(dialog, "choose_readiness_action", return_value="detect"), \
         patch.object(controller, "run") as run:
        dialog.apply()
        APP.processEvents()
    run.assert_called_once_with(speakers=True, context=False)
    assert "series_memory" not in controller.workspace()
    gui.close()


def test_ocr_readiness_offers_manual_labels_and_disables_empty_shared_rules(tmp_path):
    store, series, _ = saved_series(tmp_path)
    series["notes"], series["glossary"] = "", []
    store.save(series, expected_revision=series["revision"])
    gui, controller, initial = make_dialog(tmp_path)
    initial.accept()
    gui.get_transcription_engine = lambda: "ocr"
    gui.current_segments = [dict(text="OCR text", start=0, end=1)]
    dialog = SeriesMemoryDialog(controller)
    dialog.selector.setCurrentIndex(dialog.selector.findData(series["id"]))
    assert not dialog.detection_button.isHidden()

    def inspect_message():
        from i18n import t
        box = APP.activeModalWidget()
        labels = {button.text(): button for button in box.buttons()}
        assert t("Detect speakers for this episode") in labels
        assert not labels[t("Only terminology and shared rules")].isEnabled()
        labels[t("Edit speaker labels")].click()

    with patch.object(controller, "open_editor") as edit:
        QTimer.singleShot(0, inspect_message)
        dialog.apply()
        APP.processEvents()
    edit.assert_called_once()
    assert "series_memory" not in controller.workspace()
    gui.close()


def test_ready_manual_labels_need_no_speaker_detection(tmp_path):
    _, series, mapping = saved_series(tmp_path)
    gui, controller, dialog = make_dialog(tmp_path)
    dialog.selector.setCurrentIndex(dialog.selector.findData(series["id"]))
    for speaker, character in mapping.items():
        dialog.combos[speaker].setCurrentIndex(dialog.combos[speaker].findData(character))
        dialog.link_changed(speaker)
    with patch.object(dialog, "choose_readiness_action") as readiness, \
         patch.object(controller, "run") as detection:
        dialog.apply()
    readiness.assert_not_called()
    detection.assert_not_called()
    assert controller.workspace()["series_memory"]["id"] == series["id"]
    gui.close()


@pytest.mark.parametrize("screen_width, orientation", [(800, Qt.Vertical), (1920, Qt.Horizontal)])
def test_choice_popup_preserves_full_vietnamese_button_labels(screen_width, orientation):
    from PySide6.QtWidgets import QDialogButtonBox, QLabel
    from PySide6.QtGui import QFontDatabase
    from views.editor_stylesheet import EDITOR_STYLESHEET
    from i18n import t
    import i18n

    # Offscreen Windows Qt does not discover system fonts automatically.
    for font in ("segoeui.ttf", "arial.ttf"):
        path = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts" / font
        if path.is_file():
            QFontDatabase.addApplicationFont(str(path))
    message = QMessageBox()
    message.setStyleSheet(EDITOR_STYLESHEET)
    message.setText("Chọn cách xử lý các câu chưa có nhãn người nói.")
    with patch.object(i18n, "_current_language", "vi"):
        buttons = [message.addButton(t(key), QMessageBox.ActionRole) for key in (
            "Detect speakers for this episode", "Edit speaker labels", "Use selected characters only",
            "Only terminology and shared rules", "Back to character selection")]
    screen = MagicMock()
    screen.availableGeometry.return_value = QRect(0, 0, screen_width, 1080)
    with patch.object(message, "screen", return_value=screen):
        fit_choice_message_box(message)
    with patch.object(i18n, "_current_language", "vi"):
        message.show()
        APP.processEvents()
    box = message.findChild(QDialogButtonBox)
    assert box.orientation() == orientation
    for button in buttons:
        assert button.width() >= button.fontMetrics().horizontalAdvance(button.text()) + 36
        assert message.rect().contains(button.mapTo(message, button.rect().topLeft()))
        assert message.rect().contains(button.mapTo(message, button.rect().bottomRight()))
    assert message.findChild(QLabel, "qt_msgbox_label").wordWrap()
    message.close()


@pytest.mark.parametrize("speakers, expected_actions", [(set(), 3), ({"SPEAKER_00"}, 4)])
def test_speaker_check_popup_balances_actions_in_two_columns(tmp_path, speakers, expected_actions):
    _, series, _ = saved_series(tmp_path)
    gui, _, dialog = make_dialog(tmp_path)
    dialog.selector.setCurrentIndex(dialog.selector.findData(series["id"]))
    observations = []

    def inspect():
        box = APP.activeModalWidget()
        actions = [button for button in box.buttons() if button is not box.escapeButton()]
        positions = [button.mapTo(box, button.rect().topLeft()) for button in actions]
        observations.append((actions, positions, box.escapeButton().mapTo(box, box.escapeButton().rect().topLeft()).y()))
        box.escapeButton().click()

    QTimer.singleShot(0, inspect)
    result = dialog.choose_readiness_action(
        {"missing": 1, "total": 2, "speakers": speakers, "unlinked": set()}, has_common=True)
    assert result == "review"
    actions, positions, _ = observations[0]
    assert len(actions) == expected_actions
    assert positions[0].y() == positions[1].y()
    assert positions[0].x() < positions[1].x()
    assert actions[0].width() == actions[1].width()
    for button in actions:
        assert button.width() >= button.fontMetrics().horizontalAdvance(button.text()) + 28
    assert observations[0][2] > max(pos.y() for pos in observations[0][1])
    dialog.accept()
    gui.close()


@pytest.mark.parametrize("label, expected", [
    ("Detect speakers for this episode", "detect"),
    ("Edit speaker labels", "edit"),
    ("Use selected characters only", "selected"),
    ("Only terminology and shared rules", "shared"),
    ("Back to character selection", "review"),
    (None, "review"),
])
def test_speaker_grid_actions_and_escape_keep_their_behavior(tmp_path, label, expected):
    from PySide6.QtTest import QTest
    from i18n import t
    _, series, _ = saved_series(tmp_path)
    gui, _, dialog = make_dialog(tmp_path)
    dialog.selector.setCurrentIndex(dialog.selector.findData(series["id"]))

    def select():
        popup = APP.activeModalWidget()
        if label is None:
            QTest.keyClick(popup, Qt.Key_Escape)
        else:
            next(button for button in popup.buttons() if button.text() == t(label)).click()

    QTimer.singleShot(0, select)
    assert dialog.choose_readiness_action(
        {"missing": 1, "total": 2, "speakers": {"SPEAKER_00"}, "unlinked": set()}, has_common=True) == expected
    dialog.accept()
    gui.close()


def test_previous_detection_is_labeled_as_optional_rerun_and_hidden_when_complete(tmp_path):
    from i18n import t
    _, series, _ = saved_series(tmp_path)
    gui, _, initial = make_dialog(tmp_path)
    initial.accept()
    gui.current_project_state.set_setting("speaker_diarization_signature", "already-detected")
    gui.current_segments[1]["speaker"] = ""
    dialog = SeriesMemoryDialog(initial.controller)
    dialog.selector.setCurrentIndex(dialog.selector.findData(series["id"]))
    assert dialog.detection_button.text() == t("Detect speakers again")
    assert not dialog.detection_button.isHidden()
    assert "1/2" in dialog.requirements.text()
    observed = []

    def inspect():
        popup = APP.activeModalWidget()
        observed.extend(button.text() for button in popup.buttons())
        popup.escapeButton().click()

    QTimer.singleShot(0, inspect)
    dialog.choose_readiness_action({"missing": 1, "total": 2, "speakers": {"SPEAKER_00"}, "unlinked": set()}, has_common=True)
    assert t("Detect speakers again") in observed
    assert t("Detect speakers for this episode") not in observed
    dialog.accept()
    gui.current_segments[1]["speaker"] = "SPEAKER_01"
    complete = SeriesMemoryDialog(initial.controller)
    assert complete.detection_button.isHidden()
    complete.accept()
    gui.close()


def test_ui_series_pronunciation_dictionary_loads_edits_and_saves(tmp_path):
    from i18n import t

    store, series, _ = saved_series(tmp_path)
    gui, controller, dialog = make_dialog(tmp_path)
    dialog.selector.setCurrentIndex(dialog.selector.findData(series["id"]))

    assert dialog.tabs.isTabEnabled(2) is True
    assert dialog.shared_dirty() is False
    assert dialog.pron_acronyms.rowCount() == 0
    assert dialog.pron_words.rowCount() == 0

    dialog._add_pronunciation_row(dialog.pron_acronyms)
    dialog.pron_acronyms.item(0, 0).setText("CEO")
    dialog.pron_acronyms.item(0, 1).setText("xi i ô")
    dialog._add_pronunciation_row(dialog.pron_words)
    dialog.pron_words.item(0, 0).setText("Tokyo")
    dialog.pron_words.item(0, 1).setText("Tô ki ô")
    assert dialog.shared_dirty() is True

    with patch("tts_processor.reset_vietnamese_normalizer_cache") as mock_reset:
        dialog.save_pronunciation_btn.click()

    mock_reset.assert_called_once()
    assert gui._voiceover_force_refresh is True
    assert gui._pending_voice_signature == ""
    gui.refresh_ui_state.assert_called()
    assert dialog.status.text() == t("Series pronunciation dictionary saved.")

    saved = store.load(series["id"])
    assert saved["pronunciation_dictionary"] == {
        "acronyms": [{"acronym": "CEO", "transliteration": "xi i ô"}],
        "non_vietnamese_words": [{"original": "Tokyo", "transliteration": "Tô ki ô"}],
    }
    assert dialog.shared_dirty() is False

    # Reopen dialog and confirm saved rules populate tab 2 cleanly
    dialog.accept()
    reopened = SeriesMemoryDialog(controller)
    reopened.selector.setCurrentIndex(reopened.selector.findData(series["id"]))
    assert reopened.pron_acronyms.rowCount() == 1
    assert reopened.pron_acronyms.item(0, 0).text() == "CEO"
    assert reopened.pron_acronyms.item(0, 1).text() == "xi i ô"
    assert reopened.pron_words.rowCount() == 1
    assert reopened.pron_words.item(0, 0).text() == "Tokyo"
    assert reopened.pron_words.item(0, 1).text() == "Tô ki ô"
    assert reopened.shared_dirty() is False

    reopened.selector.setCurrentIndex(0)
    assert reopened.tabs.isTabEnabled(2) is False
    assert reopened.pron_acronyms.rowCount() == 0
    assert reopened.pron_words.rowCount() == 0
    reopened.accept()
    gui.close()
