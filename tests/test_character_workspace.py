import os
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
import sys
import subprocess
import textwrap
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
for directory in (ROOT, ROOT / "app", ROOT / "ui"):
    sys.path.insert(0, str(directory))

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QLineEdit, QMessageBox, QWidget
from PySide6.QtWidgets import QProgressDialog

from services.character_workspace import (
    apply_speaker_overrides, cue_key, guidance, load_workspace, save_workspace,
    prepare_guidance,
    analyze_characters,
)
from services.project_service import ProjectService
from ui.controllers.character_controller import CharacterController, CharacterAnalysisWorker
from ui.widgets.character_editor import CharacterEditor, CueModel
from ui.controllers.subtitle_controller import SubtitleController

APP = QApplication.instance() or QApplication([])


@pytest.mark.parametrize(("speakers", "context"), [(True, False), (False, True), (True, True)])
def test_analysis_worker_runs_only_selected_tasks_in_order(tmp_path, speakers, context):
    cues = [{"start": 1, "end": 2, "text": "Hello"}]
    audio = tmp_path / "audio.wav"
    audio.touch()
    turns = [{"start": 1, "end": 2, "speaker": "SPEAKER_00"}]
    events, results = [], []

    def diarize(*args):
        events.append("speakers")
        return turns

    def analyze(rows, *args):
        events.append("context")
        assert bool(rows[0].get("speaker")) == speakers
        return {"profiles": {}, "context": "A university conversation."}

    worker = CharacterAnalysisWorker(cues, "", str(audio), speakers, context, "en", "vi", "", None)
    worker.completed.connect(lambda *values: results.append(values))
    with patch("services.speaker_diarization_service.SpeakerDiarizationService.diarize", side_effect=diarize), \
         patch("ui.controllers.character_controller.analyze_characters", side_effect=analyze):
        worker.run()
    assert events == (["speakers"] if speakers else []) + (["context"] if context else [])
    assert results[0][2] == ""


def test_manual_context_is_preserved_when_workflow_runs_again(tmp_path):
    data = {"context": "User's corrected setting", "profiles": {}, "edited": True, "stale": True}
    save_workspace(str(tmp_path), data)
    with patch("services.character_workspace.analyze_characters") as analyze:
        assert prepare_guidance(str(tmp_path), [{"text": "Hello"}], "en", "vi") == data["context"]
        analyze.assert_not_called()


def test_character_analysis_parses_fenced_json_and_filters_unknown_speakers():
    from translation import TranslationOrchestrator
    provider = MagicMock()
    provider.is_configured.return_value = True
    provider.generate_text.return_value = (
        'Here is the result.\n```json\n{"context":"Campus conversation","profiles":'
        '{"SPEAKER_00":{"name":"Senior","role":"Student","relations":{"SPEAKER_99":{"self":"I"}}},'
        '"SPEAKER_99":{"name":"Invented"}}}\n```'
    )
    with patch.object(TranslationOrchestrator, "_resolve_ai_provider", return_value=("openai", provider)):
        data = analyze_characters([{"text": "Hello", "speaker": "SPEAKER_00"}], "en", "vi")
    assert set(data["profiles"]) == {"SPEAKER_00"}
    assert data["profiles"]["SPEAKER_00"]["relations"] == {}
    assert data["context"] == "Campus conversation"


def test_profile_roundtrip_preserves_two_way_rules_and_manual_speakers(tmp_path):
    cues = [{"start": 1, "end": 2, "text": "Hello", "speaker": "SPEAKER_00"}]
    data = {
        "context": "University dialogue", "edited": True, "stale": True,
        "profiles": {
            "SPEAKER_00": {"name": "Senior", "relations": {"SPEAKER_01": {"self": "anh", "address": "em"}}},
            "SPEAKER_01": {"name": "Junior", "relations": {"SPEAKER_00": {"self": "em", "address": "anh"}}},
        },
        "speaker_overrides": {cue_key(cues[0]): "SPEAKER_01"},
    }
    save_workspace(str(tmp_path), data)
    restored = load_workspace(str(tmp_path))
    assert restored == data
    assert "self=anh, address=em" in guidance(restored)
    assert "self=em, address=anh" in ProjectService.load_dialogue_context(str(tmp_path))
    assert apply_speaker_overrides(deepcopy(cues), restored)[0]["speaker"] == "SPEAKER_01"
    unrelated = [dict(cues[0], text="Different dialogue")]
    assert apply_speaker_overrides(unrelated, restored)[0]["speaker"] == "SPEAKER_00"
    assert load_workspace(str(tmp_path / "other"))["profiles"] == {}


def test_clearing_manual_context_clears_guidance_used_by_translation(tmp_path):
    save_workspace(str(tmp_path), {"context": "Old rules", "profiles": {}})
    cleared = {"context": "", "profiles": {}, "edited": True}
    save_workspace(str(tmp_path), cleared)
    assert load_workspace(str(tmp_path)) == cleared
    assert ProjectService.load_dialogue_context(str(tmp_path)) == ""


def test_manual_guidance_write_failure_is_reported_to_caller(tmp_path):
    original_write = ProjectService._write_json_atomically

    def fail_guidance(path, payload):
        if Path(path).name == "dialogue_context.json":
            raise OSError("Disk full")
        original_write(path, payload)

    with patch.object(ProjectService, "_write_json_atomically", side_effect=fail_guidance):
        with pytest.raises(OSError, match="Disk full"):
            save_workspace(str(tmp_path), {"context": "New rules", "profiles": {}})


def editor_for(tmp_path, translations=None):
    gui = QWidget()
    gui.workspace_root = str(tmp_path)
    gui.project_service = ProjectService(str(tmp_path))
    gui.current_project_state = gui.project_service.ensure_project(str(tmp_path / "source.mp4"))
    gui.current_segments = [
        {"start": 1.0, "end": 2.0, "text": "Hello", "speaker": "SPEAKER_00"},
        {"start": 3.0, "end": 4.0, "text": "Goodbye", "speaker": "SPEAKER_01"},
        {"start": 5.0, "end": 6.0, "text": "Again", "speaker": "SPEAKER_00"},
    ]
    gui.current_translated_segments = deepcopy(gui.current_segments) if translations is None else translations
    gui.video_path_edit = QLineEdit()
    gui._speaker_voice_assignments = lambda: gui.current_project_state.settings.get("speaker_voice_assignments", {})
    gui._speaker_timeline_color_hex = lambda _: "#83befc"
    gui._voice_display_entries = lambda **_: [("Voice One", "piper:one")]
    gui.highlight_timeline_speaker = MagicMock()
    gui.get_source_language_code = lambda: "en"
    gui.get_target_language_code = lambda: "vi"
    for name in ("_sync_segment_models_from_current_segments", "_refresh_speaker_subtitle_colors_if_needed",
                 "persist_current_timeline_project_data", "refresh_ui_state", "get_active_segments"):
        setattr(gui, name, MagicMock())
    gui.timeline = MagicMock()
    controller = CharacterController(gui)
    dialog = CharacterEditor(controller)
    return gui, controller, dialog


def test_editor_filters_and_moves_only_selected_source_cues(tmp_path):
    gui, controller, dialog = editor_for(tmp_path)
    assert not dialog.dirty()
    dialog.people.setCurrentRow(2)
    assert dialog.proxy.rowCount() == 2
    assert not dialog.dirty()
    dialog.table.selectRow(1)
    dialog.target.setCurrentIndex(dialog.target.findData("SPEAKER_01"))
    dialog.move_selected()
    assert [row["speaker"] for row in dialog.cues] == ["SPEAKER_00", "SPEAKER_01", "SPEAKER_01"]
    assert dialog.workspace["stale"]
    assert dialog.save()
    assert gui.current_segments[2]["speaker"] == "SPEAKER_01"
    assert gui.current_translated_segments[2]["speaker"] == "SPEAKER_01"
    assert controller.workspace()["speaker_overrides"][cue_key(gui.current_segments[2])] == "SPEAKER_01"
    assert gui.current_project_state.settings["translation_signature"] == ""
    dialog.reject()
    gui.deleteLater()


def test_character_list_counts_include_all_and_unassigned_dialogue(tmp_path):
    gui, controller, dialog = editor_for(tmp_path)
    assert dialog.people.item(0).text().endswith("(3)")
    assert dialog.people.item(1).text().endswith("(0)")
    dialog.cues[1]["speaker"] = ""
    dialog.rebuild_people()
    assert dialog.people.item(0).text().endswith("(3)")
    assert dialog.people.item(1).text().endswith("(1)")
    dialog.move_indexes([1], "SPEAKER_00")
    assert dialog.people.item(1).text().endswith("(0)")
    assert dialog.people.item(2).text().endswith("(3)")
    with patch.object(QMessageBox, "question", return_value=QMessageBox.Discard):
        dialog.reject()
    gui.deleteLater()


def test_analysis_choices_survive_busy_and_ocr_availability_refresh(tmp_path):
    gui, controller, dialog = editor_for(tmp_path)
    dialog.reject()
    gui.get_transcription_engine = lambda: "whisper"
    panel = controller.build_panel()
    gui.speaker_diarization_cb.setChecked(True)
    gui.character_context_cb.setChecked(True)
    controller.busy = True
    controller.refresh()
    assert not gui.speaker_diarization_cb.isEnabled()
    assert gui.speaker_diarization_cb.isChecked()
    assert gui.character_context_cb.isChecked()
    controller.busy = False
    gui.get_transcription_engine = lambda: "ocr"
    controller.refresh()
    assert gui.speaker_diarization_cb.isEnabled()
    assert gui.speaker_diarization_cb.isChecked()
    saved = gui.project_service.load_project(str(Path(gui.current_project_state.project_root) / "project.json"))
    assert saved.settings["character_analysis_options"] == {"speakers": True, "context": True}
    gui.get_transcription_engine = lambda: "whisper"
    controller.refresh()
    assert gui.speaker_diarization_cb.isEnabled()
    assert gui.speaker_diarization_cb.isChecked()
    from ui.utils.performance_config import restore
    restore(gui, {"controls": {"speaker_diarization_cb": False, "character_context_cb": False}}, refresh=False)
    assert gui.speaker_diarization_cb.isChecked()
    assert gui.character_context_cb.isChecked()
    panel.deleteLater()
    gui.deleteLater()


def test_bulk_speaker_moves_keep_native_proxy_and_selection_valid():
    # Exercise deferred Qt painting in a child process: this regression used to
    # terminate Python with a Qt6Core access violation after the third bulk move.
    script = textwrap.dedent('''
        import os
        if os.name == "nt":
            import ctypes
            ctypes.windll.kernel32.SetErrorMode(0x0002 | 0x8000)
        os.environ["QT_QPA_PLATFORM"] = "offscreen"
        import runpy
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        from PySide6.QtTest import QAbstractItemModelTester
        ns = runpy.run_path("tests/test_character_workspace.py")
        with tempfile.TemporaryDirectory() as tmp:
            gui, controller, old = ns["editor_for"](Path(tmp))
            old.reject()
            gui.current_segments = [
                {"start": i, "end": i + .8, "text": f"Line {i}", "speaker": f"SPEAKER_{i % 4:02d}"}
                for i in range(209)
            ]
            original = [dict(cue) for cue in gui.current_segments]
            gui.current_translated_segments = [dict(cue, text=f"Translated {i}")
                                               for i, cue in enumerate(original)]
            dialog = ns["CharacterEditor"](controller)
            testers = [QAbstractItemModelTester(model, QAbstractItemModelTester.FailureReportingMode.Fatal)
                       for model in (dialog.model, dialog.proxy)]
            dialog.table.setSortingEnabled(True)
            dialog.show()
            for step in range(12):
                dialog.search.setText("Line 1" if step % 3 == 0 else "")
                dialog.people.setCurrentRow(2 + step % 4)
                source = dialog.selected
                affected = [i for i, cue in enumerate(dialog.cues) if cue["speaker"] == source]
                target = f"SPEAKER_{(step + 1) % 4:02d}"
                dialog.table.selectAll()
                ns["APP"].processEvents()
                with patch.object(dialog, "destination", return_value=target):
                    dialog.move_all()
                ns["APP"].processEvents()
                assert all(dialog.cues[i]["speaker"] == target for i in affected)
                assert gui.current_segments == original
                if step % 4 == 3:
                    dialog.restore()
                    ns["APP"].processEvents()
                    assert dialog.cues == original
            with patch.object(ns["QMessageBox"], "question", return_value=ns["QMessageBox"].Discard):
                dialog.reject()
        print("bulk move regression passed")
    ''')
    result = subprocess.run([sys.executable, "-X", "faulthandler", "-c", script],
                            cwd=ROOT, capture_output=True, text=True, timeout=45)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "bulk move regression passed" in result.stdout


def test_context_actions_require_transcript_even_for_speaker_detection(tmp_path):
    gui, controller, dialog = editor_for(tmp_path)
    dialog.reject()
    original = deepcopy(gui.current_segments)
    gui.current_segments = []
    gui.get_transcription_engine = lambda: "whisper"
    gui.ensure_current_project = lambda: gui.current_project_state
    panel = controller.build_panel()
    assert not gui.speaker_diarization_cb.isChecked()
    assert not gui.character_context_cb.isChecked()
    assert not controller.run_button.isEnabled()
    assert not controller.open_button.isEnabled()
    assert not controller.prerequisite_hint.isHidden()
    assert gui.speaker_diarization_cb.isEnabled()
    assert gui.character_context_cb.isEnabled()
    gui.speaker_diarization_cb.setChecked(True)
    assert not controller.run_button.isEnabled()
    with patch.object(QMessageBox, "information") as notice, \
         patch("ui.controllers.character_controller.CharacterAnalysisWorker") as worker:
        controller.run(speakers=True, context=False)
        worker.assert_not_called()
        notice.assert_called_once()
    with patch.object(QMessageBox, "information") as notice:
        controller.open_editor()
        notice.assert_called_once()
    gui.current_segments = [{"start": 0, "end": 1, "text": "  "}]
    controller.refresh()
    assert not controller.run_button.isEnabled()
    # Imported/cached transcript data suffices; no workflow completion flag is required.
    gui.current_segments = original
    controller.refresh()
    assert controller.run_button.isEnabled()
    assert controller.open_button.isEnabled()
    assert controller.prerequisite_hint.isHidden()
    gui.current_segments = []
    controller.refresh()
    assert not controller.run_button.isEnabled()
    assert not controller.open_button.isEnabled()
    panel.deleteLater()
    gui.deleteLater()


def test_editor_searches_original_and_translation_with_speaker_filter_and_full_details(tmp_path):
    translations = [
        {"start": 1.0, "end": 2.0, "text": "Xin chào"},
        {"start": 3.0, "end": 4.0, "text": "Tạm biệt"},
        {"start": 5.0, "end": 6.0, "text": ""},
    ]
    gui, controller, dialog = editor_for(tmp_path, translations)
    assert not dialog.table.isColumnHidden(4)
    dialog.search.setText("  CHÀO  ")
    assert dialog.proxy.rowCount() == 1
    dialog.table.selectRow(0)
    assert dialog.original_detail.toPlainText() == "Hello"
    assert dialog.translated_detail.toPlainText() == "Xin chào"
    assert not dialog.translation_panel.isHidden()
    assert dialog.model.data(dialog.model.index(0, 4), Qt.ToolTipRole) == "Xin chào"
    dialog.people.setCurrentRow(3)
    assert dialog.proxy.rowCount() == 0  # The greeting belongs to the other speaker.
    assert dialog.original_detail.toPlainText() == ""
    assert dialog.translation_panel.isHidden()
    dialog.people.setCurrentRow(0)
    dialog.search.setText("chao")
    assert dialog.proxy.rowCount() == 0  # Accents are significant.
    dialog.search.setText("AGAIN")
    assert dialog.proxy.rowCount() == 1
    dialog.table.selectRow(0)
    assert dialog.original_detail.toPlainText() == "Again"
    assert dialog.translation_panel.isHidden()
    assert not dialog.dirty()
    assert gui.current_translated_segments == translations
    dialog.reject()
    gui.deleteLater()


def test_editor_hides_translation_when_none_exists(tmp_path):
    gui, controller, dialog = editor_for(tmp_path, [])
    assert dialog.table.isColumnHidden(4)
    dialog.table.selectRow(1)
    assert dialog.original_detail.toPlainText() == "Goodbye"
    assert dialog.translation_panel.isHidden()
    dialog.reject()
    gui.deleteLater()


def test_dialogue_translation_matches_timing_when_cue_counts_differ():
    cues = [{"start": i, "end": i + 1, "text": str(i)} for i in (1, 3, 5)]
    model = CueModel(cues, {}, translated=[
        {"start": 3, "end": 4, "text": "Matched second"},
        {"start": 8, "end": 9, "text": "Unrelated"},
    ])
    assert model.translations == ["", "Matched second", ""]


def test_completion_closes_progress_without_canceling_saved_analysis(tmp_path):
    gui, controller, dialog = editor_for(tmp_path)
    dialog.reject()
    worker = SimpleNamespace(isInterruptionRequested=lambda: False, requestInterruption=MagicMock())
    gui.character_analysis_thread = worker
    controller.dialog = QProgressDialog(gui)
    controller.dialog.canceled.connect(controller.cancel)
    controller.finished(controller.root(), False, worker,
                        {"workspace": {"profiles": {}, "context": "Saved AI result"}, "turns": []},
                        deepcopy(gui.current_segments), "")
    worker.requestInterruption.assert_not_called()
    assert controller.workspace()["context"] == "Saved AI result"
    gui.deleteLater()


def test_selected_retranslation_keeps_other_cues_and_pending_updates(tmp_path):
    gui, controller, dialog = editor_for(tmp_path)
    dialog.reject()
    gui.current_project_state.set_setting("character_translation_dirty_cues", [0, 1, 2])
    gui.format_to_srt = lambda rows: rows
    gui.on_translation_finished = MagicMock()
    translator = SubtitleController(gui)
    translator._selected_translation_finished([2], "1\n00:00:05,000 --> 00:00:06,000\nNew text\n", "", "")
    merged, error, _notice = gui.on_translation_finished.call_args.args
    assert not error
    assert [cue["text"] for cue in merged] == ["Hello", "Goodbye", "New text"]
    assert merged[0]["speaker"] == "SPEAKER_00"
    assert gui.current_project_state.settings["character_translation_dirty_cues"] == [0, 1]
    assert gui.current_project_state.settings["translation_signature"] == ""
    gui.deleteLater()


def test_editor_discard_does_not_change_project_and_merge_removes_both_directions(tmp_path):
    gui, controller, dialog = editor_for(tmp_path)
    dialog.people.setCurrentRow(2)
    dialog.fields["role"].setText("Senior")
    dialog.profile_changed()
    with patch.object(QMessageBox, "question", return_value=QMessageBox.Discard):
        dialog.reject()
    assert controller.workspace()["profiles"] == {}
    second = CharacterEditor(controller)
    second.people.setCurrentRow(2)
    with patch.object(second, "destination", return_value="SPEAKER_01"), \
         patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
        second.merge_person()
    assert set(second.workspace["profiles"]) == {"SPEAKER_01"}
    assert all(cue["speaker"] == "SPEAKER_01" for cue in second.cues)
    second.restore()
    assert {cue["speaker"] for cue in second.cues} == {"SPEAKER_00", "SPEAKER_01"}
    second.reject()
    gui.deleteLater()


def test_ocr_mode_runs_speaker_detection_worker(tmp_path):
    gui, controller, dialog = editor_for(tmp_path)
    dialog.reject()
    gui.current_segments = [{"start": 0, "end": 1, "text": "OCR line"}]
    gui.get_transcription_engine = lambda: "ocr"
    gui.ensure_current_project = lambda: gui.current_project_state
    gui._detected_speaker_ids = lambda: []
    panel = controller.build_panel()
    with patch("ui.controllers.character_controller.CharacterAnalysisWorker") as worker_cls:
        controller.run(speakers=True, context=False)
    worker_cls.assert_called_once()
    assert worker_cls.call_args.args[3] is True
    if controller.dialog is not None:
        controller.dialog.close()
        controller.dialog.deleteLater()
    panel.deleteLater()
    gui.deleteLater()


def test_multi_speaker_mode_checkbox_enable_persist_and_forward(tmp_path):
    from i18n import t

    gui, controller, dialog = editor_for(tmp_path)
    dialog.reject()
    gui.get_transcription_engine = lambda: "whisper"
    gui.ensure_current_project = lambda: gui.current_project_state
    gui._detected_speaker_ids = lambda: []
    panel = controller.build_panel()

    layout = panel.layout()
    assert layout.itemAt(0).widget() is gui.speaker_diarization_cb
    assert layout.itemAt(1).layout() is not None
    assert layout.itemAt(1).layout().itemAt(1).widget() is gui.speaker_diarization_mode_combo
    assert layout.itemAt(2).widget() is gui.character_context_cb

    combo = gui.speaker_diarization_mode_combo
    assert not gui.speaker_diarization_cb.isChecked()
    assert not combo.isEnabled()
    assert not controller.diarization_mode_label.isEnabled()

    gui.speaker_diarization_cb.setChecked(True)
    assert combo.isEnabled()
    assert controller.diarization_mode_label.isEnabled()

    project_file = str(Path(gui.current_project_state.project_root) / "project.json")
    combo.setCurrentIndex(combo.findData("multi"))
    saved = gui.project_service.load_project(project_file)
    assert saved.settings["character_analysis_options"] == {
        "speakers": True, "context": False, "diarization_mode": "multi",
    }

    combo.setCurrentIndex(combo.findData("gender_2"))
    saved = gui.project_service.load_project(project_file)
    assert saved.settings["character_analysis_options"] == {
        "speakers": True, "context": False, "diarization_mode": "gender_2",
    }

    with patch("ui.controllers.character_controller.CharacterAnalysisWorker") as worker_cls:
        controller.run(speakers=True, context=False)
    worker_cls.assert_called_once()
    assert worker_cls.call_args.kwargs["diarization_mode"] == "gender_2"
    assert worker_cls.call_args.kwargs["project_root"] == controller.root()

    combo.setCurrentIndex(combo.findData("standard"))
    saved = gui.project_service.load_project(project_file)
    assert saved.settings["character_analysis_options"] == {
        "speakers": True, "context": False,
    }

    worker = SimpleNamespace(
        isInterruptionRequested=lambda: False,
        requestInterruption=MagicMock(),
        audio=str(Path(gui.current_project_state.project_root) / "source" / "extracted_audio.wav"),
        diarization_mode="gender_2",
    )
    gui.character_analysis_thread = worker
    controller.finished(
        controller.root(), True, worker,
        {"workspace": None, "turns": [
            {"start": 0.0, "end": 1.0, "speaker": "SPEAKER_00", "gender": "male"},
            {"start": 1.0, "end": 2.0, "speaker": "SPEAKER_01", "gender": "female"},
        ]},
        deepcopy(gui.current_segments), "",
    )
    profiles = controller.workspace()["profiles"]
    assert profiles["SPEAKER_00"]["name"] == t("Male voice")
    assert profiles["SPEAKER_00"]["gender"] == "male"
    assert profiles["SPEAKER_01"]["name"] == t("Female voice")
    assert profiles["SPEAKER_01"]["gender"] == "female"
    if controller.dialog is not None:
        controller.dialog.close()
        controller.dialog.deleteLater()
    panel.deleteLater()
    gui.deleteLater()


def test_worker_reports_clear_error_when_source_video_has_no_audio(tmp_path):
    from i18n import t

    video_file = tmp_path / "silent.mp4"
    video_file.write_bytes(b"fake video")
    missing_wav = tmp_path / "missing.wav"
    captured = []
    worker = CharacterAnalysisWorker(
        cues=[{"start": 0, "end": 1, "text": "OCR line"}],
        video=str(video_file),
        audio=str(missing_wav),
        speakers=True,
        context=False,
        source_lang="zh",
        target_lang="vi",
        provider="",
        parent=None,
    )
    worker.completed.connect(lambda result, rows, error: captured.append((result, rows, error)))
    with patch("video_processor._has_audio_stream", return_value=False):
        worker.run()
    assert len(captured) == 1
    result, _rows, error = captured[0]
    assert result is None
    assert t("The source video has no audio track for speaker detection. Assign speaker labels manually instead.") in error


def test_panel_summary_shows_colored_characters_and_unassigned_count(tmp_path):
    from i18n import t
    from ui.views.editor.timeline_palette import UNASSIGNED_SUBTITLE_FILL

    gui, controller, dialog = editor_for(tmp_path)
    dialog.reject()
    gui.get_transcription_engine = lambda: "whisper"
    gui.current_segments[1]["speaker"] = ""
    gui.current_segments[1].setdefault("metadata", {})["speaker"] = ""
    panel = controller.build_panel()
    assert controller.summary.textFormat() == Qt.RichText
    text = controller.summary.text()
    assert gui._speaker_timeline_color_hex("SPEAKER_00") in text
    assert t("Unassigned") in text
    assert "(1)" in text
    assert UNASSIGNED_SUBTITLE_FILL in text
    assert f"color:{UNASSIGNED_SUBTITLE_FILL};" in text

    gui.current_segments[1]["speaker"] = "SPEAKER_01"
    gui.current_segments[1].setdefault("metadata", {})["speaker"] = "SPEAKER_01"
    controller.refresh()
    text = controller.summary.text()
    assert t("Unassigned") not in text
    assert UNASSIGNED_SUBTITLE_FILL not in text
    panel.deleteLater()
    gui.deleteLater()


def test_character_editor_colors_match_timeline_across_list_table_and_dropdown(tmp_path):
    from ui.views.editor.timeline_palette import UNASSIGNED_SUBTITLE_FILL

    gui, controller, dialog = editor_for(tmp_path)
    speaker_color = gui._speaker_timeline_color_hex("SPEAKER_00")
    unassigned_item = dialog.people.item(1)
    assert unassigned_item.foreground().color().name() == UNASSIGNED_SUBTITLE_FILL
    assert not unassigned_item.icon().isNull()
    speaker_item = dialog.people.item(2)
    assert speaker_item.foreground().color().name() == speaker_color
    assert not speaker_item.icon().isNull()
    assert dialog.model.data(dialog.model.index(0, 1), Qt.ForegroundRole).name() == speaker_color
    assert not dialog.model.data(dialog.model.index(0, 1), Qt.DecorationRole).isNull()
    assert not dialog.target.itemIcon(0).isNull()
    dialog.reject()
    gui.deleteLater()


def test_save_editor_syncs_translated_speakers_even_when_source_unchanged_and_clears_unmatched(tmp_path):
    from workflows.prepare_workflow import PrepareWorkflow

    gui, controller, dialog = editor_for(tmp_path)
    dialog.reject()
    gui.current_segments[0]["speaker"] = "SPEAKER_01"
    gui.current_segments[0].setdefault("metadata", {})["speaker"] = "SPEAKER_01"
    gui.current_translated_segments[0]["speaker"] = ""
    gui.current_translated_segments[0].setdefault("metadata", {})["speaker"] = ""
    dialog = CharacterEditor(controller)
    assert dialog.save()
    assert gui.current_translated_segments[0]["speaker"] == "SPEAKER_01"
    assert gui.current_translated_segments[0]["metadata"]["speaker"] == "SPEAKER_01"
    gui._sync_segment_models_from_current_segments.assert_called()
    gui.timeline.set_segments.assert_called()
    dialog.reject()
    gui.deleteLater()

    cues = [
        {"start": 0.0, "end": 1.0, "text": "A", "speaker": "SPEAKER_00",
         "metadata": {"speaker": "SPEAKER_00"}},
        {"start": 1.0, "end": 2.0, "text": "B", "speaker": "SPEAKER_01",
         "metadata": {"speaker": "SPEAKER_01"}},
    ]
    turns = [{"start": 0.0, "end": 1.0, "speaker": "SPEAKER_00"}]
    labeled = PrepareWorkflow._apply_speaker_labels(cues, turns, clear_unmatched=True)
    assert labeled[0]["speaker"] == "SPEAKER_00"
    assert labeled[1]["speaker"] == ""
    assert labeled[1]["metadata"]["speaker"] == ""
    assert cues[1]["speaker"] == "SPEAKER_01"
    cleared = PrepareWorkflow._apply_speaker_labels(cues, [], clear_unmatched=True)
    assert [cue["speaker"] for cue in cleared] == ["", ""]
    assert all(cue["metadata"]["speaker"] == "" for cue in cleared)
    preserved = PrepareWorkflow._apply_speaker_labels(cues, [])
    assert [cue["speaker"] for cue in preserved] == ["SPEAKER_00", "SPEAKER_01"]


def test_combined_analyze_reuses_up_to_date_speakers_for_same_audio_and_mode(tmp_path):
    from services.speaker_diarization_service import SpeakerDiarizationService
    from workflows.prepare_workflow import PrepareWorkflow

    gui, controller, dialog = editor_for(tmp_path)
    dialog.reject()
    gui.get_transcription_engine = lambda: "whisper"
    gui.ensure_current_project = lambda: gui.current_project_state
    gui._detected_speaker_ids = lambda: ["SPEAKER_00"]
    panel = controller.build_panel()
    gui.speaker_diarization_cb.setChecked(True)
    gui.character_context_cb.setChecked(True)
    combo = gui.speaker_diarization_mode_combo

    state = gui.current_project_state
    root = controller.root()
    audio = Path(root) / "source" / "extracted_audio.wav"
    audio.parent.mkdir(parents=True, exist_ok=True)
    audio.write_bytes(b"audio")
    state.set_artifact("extracted_audio", str(audio))
    state.set_setting(
        "speaker_diarization_signature",
        PrepareWorkflow._speaker_diarization_signature(
            str(audio),
            SpeakerDiarizationService.cache_key(mode="standard"),
        ),
    )

    def cleanup_run():
        controller.busy = False
        if controller.dialog is not None:
            controller.dialog.close()
            controller.dialog.deleteLater()
            controller.dialog = None

    # Same audio and mode: reuse speaker labels, run context analysis only.
    with patch("ui.controllers.character_controller.CharacterAnalysisWorker") as worker_cls, \
         patch.object(QMessageBox, "question") as question:
        controller.run()
        question.assert_not_called()
        worker_cls.assert_called_once()
        assert worker_cls.call_args.args[3] is False
        assert worker_cls.call_args.args[4] is True
    cleanup_run()

    # Different diarization mode invalidates the saved signature.
    combo.setCurrentIndex(combo.findData("gender_2"))
    with patch("ui.controllers.character_controller.CharacterAnalysisWorker") as worker_cls, \
         patch.object(QMessageBox, "question", return_value=QMessageBox.Yes) as question:
        controller.run()
        question.assert_called_once()
        worker_cls.assert_called_once()
        assert worker_cls.call_args.args[3] is True
        assert worker_cls.call_args.args[4] is True
    cleanup_run()

    # Speakers-only run must still confirm and re-detect even for the saved mode.
    combo.setCurrentIndex(combo.findData("standard"))
    gui.character_context_cb.setChecked(False)
    with patch("ui.controllers.character_controller.CharacterAnalysisWorker") as worker_cls, \
         patch.object(QMessageBox, "question", return_value=QMessageBox.Yes) as question:
        controller.run()
        question.assert_called_once()
        worker_cls.assert_called_once()
        assert worker_cls.call_args.args[3] is True
        assert worker_cls.call_args.args[4] is False
    cleanup_run()
    panel.deleteLater()
    gui.deleteLater()
