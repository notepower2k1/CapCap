"""Comprehensive tests for Series Consistency, Cross-Series Find & Replace, Backups/Restore, and UI integration."""
from copy import deepcopy
import json
import os
from pathlib import Path
import sys
from unittest.mock import MagicMock, patch

import pytest

ROOT = Path(__file__).resolve().parents[1]
for directory in (ROOT, ROOT / "app", ROOT / "ui"):
    sys.path.insert(0, str(directory))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QMessageBox, QTableWidgetItem, QWidget

from services.character_workspace import guidance, load_workspace, save_workspace
from services.gui_project_bridge import GUIProjectBridge
from services.project_service import ProjectService
from services.series_consistency import (
    apply_series_replace,
    check_series_consistency,
    list_replace_backups,
    preview_series_replace,
    replace_text,
    restore_replace_backup,
)
from services.series_memory import (
    SeriesMemoryStore,
    apply_memory,
    binding_for,
    normalize_aliases,
    publish_profiles,
    suggest_links,
)
from subtitle_builder import generate_srt
from ui.controllers.character_controller import CharacterController
from ui.widgets.series_memory_dialog import SeriesMemoryDialog

APP = QApplication.instance() or QApplication([])


def _build_series(tmp_path):
    store = SeriesMemoryStore(tmp_path)
    series = store.create("Kiếm Đạo Trường Sinh", "vi")
    seed_cues = [
        {"start": 0.0, "end": 1.5, "text": "你好学长", "speaker": "SPEAKER_00"},
        {"start": 2.0, "end": 3.5, "text": "走吧", "speaker": "SPEAKER_01"},
    ]
    seed_workspace = {
        "context": "Seed episode",
        "profiles": {
            "SPEAKER_00": {
                "name": "Lâm Phong",
                "gender": "nam",
                "role": "đệ tử ngoại môn",
                "relations": {},
            },
            "SPEAKER_01": {
                "name": "Minh",
                "gender": "nam",
                "role": "bạn đồng hành",
                "relations": {},
            },
        },
    }
    series, mapping = publish_profiles(
        series, seed_workspace, {}, create_speakers=list(seed_workspace["profiles"])
    )
    lam_id = mapping["SPEAKER_00"]
    minh_id = mapping["SPEAKER_01"]
    series["characters"][lam_id]["aliases"] = ["Anh Phong", "Phong ca"]
    series["notes"] = "Giữ nhất quán tên nhân vật."
    series["glossary"] = [
        {"source": "学长", "translation": "đàn anh", "aliases": ["huynh trưởng"]},
        {"source": "师妹", "translation": "đàn em"},
    ]
    saved = store.save(series, expected_revision=series["revision"])
    return store, saved, {"lam": lam_id, "minh": minh_id}, seed_cues


def _create_disk_episode(
    tmp_path: Path,
    video_name: str,
    transcript_rows: list[dict],
    translated_rows: list[dict],
    *,
    mode: str = "subtitle",
    source_language: str = "zh",
    target_language: str = "vi",
    series: dict | None = None,
    mapping: dict | None = None,
    workspace: dict | None = None,
    with_srt: bool = True,
    settings: dict | None = None,
):
    video_path = tmp_path / video_name
    video_path.write_bytes(f"VIDEO:{video_name}".encode("utf-8"))
    project_service = ProjectService(str(tmp_path))
    bridge = GUIProjectBridge(project_service)
    state = project_service.ensure_project(
        str(video_path),
        mode=mode,
        input_language=source_language,
        target_language=target_language,
    )
    base_models = bridge.persist_transcription(state, deepcopy(transcript_rows))
    srt_path = os.path.join(state.project_root, "subtitle", "translated.srt") if with_srt else ""
    models = bridge.persist_translation(
        state, base_models, deepcopy(translated_rows), srt_path=srt_path
    )
    if with_srt:
        generate_srt(models, srt_path)
    if workspace is not None:
        save_workspace(state.project_root, deepcopy(workspace))
    if series is not None and mapping is not None:
        binding = binding_for(series, mapping, transcript_rows, source_language, target_language)
        state.set_setting("series_memory_binding", binding)
    for key, value in (settings or {}).items():
        state.set_setting(key, deepcopy(value))
    project_service.save_project(state)
    return project_service.load_project(project_service.project_file(state.project_root)), srt_path, video_path


def _make_gui_host(
    tmp_path: Path,
    state,
    transcript_rows: list[dict],
    translated_rows: list[dict],
    srt_path: str = "",
    *,
    source_language: str = "zh",
    target_language: str = "vi",
):
    gui = QWidget()
    gui.workspace_root = str(tmp_path)
    gui.project_service = ProjectService(str(tmp_path))
    gui.current_project_state = state
    gui.current_segments = deepcopy(transcript_rows)
    gui.current_translated_segments = deepcopy(translated_rows)
    gui.last_translated_srt_path = srt_path
    gui.get_source_language_code = lambda: source_language
    gui.get_target_language_code = lambda: target_language
    gui.get_transcription_engine = lambda: "whisper"
    gui._speaker_voice_assignments = lambda: gui.current_project_state.settings.get(
        "speaker_voice_assignments", {}
    )
    gui.result_review_controller = MagicMock()
    gui.refresh_ui_state = MagicMock()
    gui.persist_current_timeline_project_data = MagicMock()
    gui.sync_segment_editor_rows = MagicMock()
    gui.schedule_live_subtitle_preview_refresh = MagicMock()

    def _persist_translation_project_data(rows, out_srt=""):
        bridge = GUIProjectBridge(gui.project_service)
        ctx = bridge.load_context(gui.current_project_state)
        base_models = ctx["current_segment_models"] or ctx["current_translated_segment_models"]
        models = bridge.persist_translation(
            gui.current_project_state,
            base_models,
            deepcopy(rows),
            srt_path=out_srt,
        )
        if out_srt:
            generate_srt(models, out_srt)
        # Simulate real GUI recomputing translation_signature during persist.
        gui.current_project_state.set_setting("translation_signature", "recomputed-translation-sig")

    gui.persist_translation_project_data = _persist_translation_project_data
    controller = CharacterController(gui)
    return gui, controller


# ---------------------------------------------------------------------------
# 1. Schema & Aliases (SeriesMemoryStore, suggest_links, publish_profiles, apply_memory)
# ---------------------------------------------------------------------------


def test_aliases_roundtrip_survive_publish_and_suggest_links(tmp_path):
    store, series, char_ids, _ = _build_series(tmp_path)
    loaded = store.load(series["id"])
    assert loaded["characters"][char_ids["lam"]]["aliases"] == ["Anh Phong", "Phong ca"]
    assert loaded["glossary"][0]["aliases"] == ["huynh trưởng"]

    # New episode updates role without passing aliases; existing aliases must survive.
    ep2_workspace = {
        "profiles": {
            "SPK_A": {"name": "Anh Phong", "role": "trưởng lão", "relations": {}},
            "SPK_B": {"name": "Minh", "role": "đệ tử", "relations": {}},
        }
    }
    suggestions = suggest_links(ep2_workspace, loaded)
    assert suggestions == {"SPK_A": char_ids["lam"], "SPK_B": char_ids["minh"]}

    published, updated_map = publish_profiles(
        loaded, ep2_workspace, {"SPK_A": char_ids["lam"]}
    )
    assert updated_map == {"SPK_A": char_ids["lam"]}
    assert published["characters"][char_ids["lam"]]["aliases"] == ["Anh Phong", "Phong ca"]
    assert published["characters"][char_ids["lam"]]["role"] == "trưởng lão"

    # Ambiguous alias across two characters must NOT be auto-suggested.
    ambiguous = deepcopy(loaded)
    ambiguous["characters"][char_ids["minh"]]["aliases"] = ["Anh Phong"]
    ambiguous_suggestions = suggest_links(ep2_workspace, ambiguous)
    assert "SPK_A" not in ambiguous_suggestions
    assert ambiguous_suggestions == {"SPK_B": char_ids["minh"]}


def test_validate_rejects_duplicate_and_conflicting_aliases(tmp_path):
    assert normalize_aliases("Anh Phong, anh phong; Phong ca\n  ", exclude="Lâm Phong") == [
        "Anh Phong",
        "Phong ca",
    ]
    store, series, char_ids, _ = _build_series(tmp_path)
    lam_id = char_ids["lam"]

    bad_dup_char = deepcopy(series)
    bad_dup_char["characters"][lam_id]["aliases"] = ["Anh Phong", "anh phong"]
    with pytest.raises(ValueError, match="Duplicate character alias"):
        store.save(bad_dup_char, expected_revision=series["revision"])

    bad_canon_conflict = deepcopy(series)
    bad_canon_conflict["characters"][lam_id]["aliases"] = ["lâm phong"]
    with pytest.raises(ValueError, match="Duplicate character alias"):
        store.save(bad_canon_conflict, expected_revision=series["revision"])

    bad_char_type = deepcopy(series)
    bad_char_type["characters"][lam_id]["aliases"] = ["  "]
    with pytest.raises(ValueError, match="Invalid series character aliases"):
        store.save(bad_char_type, expected_revision=series["revision"])

    bad_dup_term = deepcopy(series)
    bad_dup_term["glossary"][0]["aliases"] = ["huynh trưởng", "Huynh Trưởng"]
    with pytest.raises(ValueError, match="Duplicate or conflicting terminology alias"):
        store.save(bad_dup_term, expected_revision=series["revision"])

    bad_term_conflict = deepcopy(series)
    bad_term_conflict["glossary"][0]["aliases"] = ["Đàn Anh"]
    with pytest.raises(ValueError, match="Duplicate or conflicting terminology alias"):
        store.save(bad_term_conflict, expected_revision=series["revision"])

    bad_term_type = deepcopy(series)
    bad_term_type["glossary"][0]["aliases"] = "not-a-list"
    with pytest.raises(ValueError, match="Invalid series terminology aliases"):
        store.save(bad_term_type, expected_revision=series["revision"])


def test_apply_memory_emits_glossary_aliases_and_preserves_plain_entries(tmp_path):
    _, series, char_ids, cues = _build_series(tmp_path)
    ep_workspace = {
        "context": "Tập 2",
        "profiles": {
            "SPEAKER_00": {"name": "", "relations": {}},
            "SPEAKER_01": {"name": "", "relations": {}},
        },
    }
    mapping = {"SPEAKER_00": char_ids["lam"], "SPEAKER_01": char_ids["minh"]}
    binding = binding_for(series, mapping, cues, "zh", "vi")
    applied = apply_memory(ep_workspace, series, binding, cues, "zh", "vi")
    text = applied["series_memory"]["guidance"]
    assert "学长 -> đàn anh (huynh trưởng)" in text
    assert "师妹 -> đàn em" in text
    assert "师妹 -> đàn em (" not in text
    assert "学长 -> đàn anh (huynh trưởng)" in guidance(applied)


# ---------------------------------------------------------------------------
# 2. Name & Terminology Consistency Checker (check_series_consistency)
# ---------------------------------------------------------------------------


def test_consistency_checker_glossary_mismatch_and_accepted_variants(tmp_path):
    _, series, char_ids, _ = _build_series(tmp_path)
    transcript = [
        {"start": 0.0, "end": 1.5, "text": "你好学长", "speaker": "SPEAKER_00"},
        {"start": 2.0, "end": 3.5, "text": "学长请进", "speaker": "SPEAKER_00"},
        {"start": 4.0, "end": 5.5, "text": "谢谢学长", "speaker": "SPEAKER_00"},
    ]
    translated = [
        {"start": 0.0, "end": 1.5, "text": "Chào tiền bối"},
        {"start": 2.0, "end": 3.5, "text": "Mời huynh trưởng vào"},
        {"start": 4.0, "end": 5.5, "text": "Cảm ơn đàn anh"},
    ]
    _create_disk_episode(
        tmp_path,
        "ep1.mp4",
        transcript,
        translated,
        series=series,
        mapping={"SPEAKER_00": char_ids["lam"]},
        workspace={"profiles": {"SPEAKER_00": {"name": "Lâm Phong", "relations": {}}}},
    )

    result = check_series_consistency(str(tmp_path), series)
    assert result["linked_episodes"] == 1
    assert result["checked_episodes"] == 1
    glossary_findings = [f for f in result["findings"] if f["kind"] == "glossary_mismatch"]
    assert len(glossary_findings) == 1
    assert glossary_findings[0]["cue_index"] == 0
    assert glossary_findings[0]["target_type"] == "glossary"
    assert glossary_findings[0]["target_key"] == "学长"
    assert glossary_findings[0]["canonical"] == "đàn anh"


def test_consistency_checker_detects_local_drift_and_variants_without_false_positives(tmp_path):
    store, series, char_ids, _ = _build_series(tmp_path)
    # Remove "Phong ca" from accepted aliases so episode-local drift is flagged,
    # while keeping "Anh Phong" as an accepted alias.
    series["characters"][char_ids["lam"]]["aliases"] = ["Anh Phong"]
    series = store.save(series, expected_revision=series["revision"])

    transcript = [
        {"start": 0.0, "end": 1.0, "text": "一", "speaker": "SPEAKER_00"},
        {"start": 1.0, "end": 2.0, "text": "二", "speaker": "SPEAKER_00"},
        {"start": 2.0, "end": 3.0, "text": "三", "speaker": "SPEAKER_00"},
        {"start": 3.0, "end": 4.0, "text": "四", "speaker": "SPEAKER_01"},
        {"start": 4.0, "end": 5.0, "text": "五", "speaker": "SPEAKER_00"},
    ]
    translated = [
        {"start": 0.0, "end": 1.0, "text": "Phong ca đi đâu vậy?"},
        {"start": 1.0, "end": 2.0, "text": "Lam Phong đang tới."},
        {"start": 2.0, "end": 3.0, "text": "Lâm Phog nói đúng."},
        {"start": 3.0, "end": 4.0, "text": "Tôi tự hỏi mình nên làm gì."},
        {"start": 4.0, "end": 5.0, "text": "Anh Phong đã về rồi."},
    ]
    _create_disk_episode(
        tmp_path,
        "ep_drift.mp4",
        transcript,
        translated,
        series=series,
        mapping={"SPEAKER_00": char_ids["lam"], "SPEAKER_01": char_ids["minh"]},
        workspace={
            "profiles": {
                "SPEAKER_00": {"name": "Phong ca", "relations": {}},
                "SPEAKER_01": {"name": "Minh", "relations": {}},
            }
        },
    )

    result = check_series_consistency(str(tmp_path), series)
    findings = result["findings"]

    drift = [f for f in findings if f["kind"] == "character_variant"]
    assert len(drift) == 1
    assert drift[0]["cue_index"] == 0
    assert drift[0]["found_text"] == "Phong ca"
    assert drift[0]["canonical"] == "Lâm Phong"
    assert drift[0]["target_key"] == char_ids["lam"]

    variants = [f for f in findings if f["kind"] == "name_variant"]
    assert {(f["cue_index"], f["found_text"], f["canonical"]) for f in variants} == {
        (1, "Lam Phong", "Lâm Phong"),
        (2, "Lâm Phog", "Lâm Phong"),
    }
    # Lowercase "mình" (cue 3) and accepted alias "Anh Phong" (cue 4) must NOT be flagged.
    assert all(f["cue_index"] not in (3, 4) for f in findings)


def test_consistency_checker_scopes_to_linked_series_only(tmp_path):
    store, series_a, char_ids_a, _ = _build_series(tmp_path)
    other_series = store.create("Bộ khác", "vi")

    transcript = [{"start": 0.0, "end": 1.0, "text": "你好学长", "speaker": "SPEAKER_00"}]
    translated = [{"start": 0.0, "end": 1.0, "text": "Chào Lam Phong"}]

    ep_a, _, _ = _create_disk_episode(
        tmp_path,
        "ep_series_a.mp4",
        transcript,
        translated,
        series=series_a,
        mapping={"SPEAKER_00": char_ids_a["lam"]},
        workspace={"profiles": {"SPEAKER_00": {"name": "Lâm Phong", "relations": {}}}},
    )
    # Unlinked episode in same workspace
    _create_disk_episode(
        tmp_path,
        "ep_unlinked.mp4",
        transcript,
        translated,
        workspace={"profiles": {"SPEAKER_00": {"name": "Lâm Phong", "relations": {}}}},
    )
    # Episode linked to another series
    _create_disk_episode(
        tmp_path,
        "ep_series_b.mp4",
        transcript,
        translated,
        series=other_series,
        mapping={},
        workspace={"profiles": {}},
    )

    result = check_series_consistency(str(tmp_path), series_a)
    assert result["linked_episodes"] == 1
    assert result["checked_episodes"] == 1
    assert result["findings"]
    assert {f["project_root"] for f in result["findings"]} == {ep_a.project_root}


# ---------------------------------------------------------------------------
# 3. Find & Replace, Preview, Partial Selection, Safety, Open Episode & Backup/Restore
# ---------------------------------------------------------------------------


def test_replace_matching_rules_and_literal_backslash(tmp_path):
    # Default: whole_word=True, match_case=False
    assert replace_text("minh và Minh, cùng BìnhMinh", "Minh", "Lâm")[1] == 2
    assert replace_text("minh và Minh, cùng BìnhMinh", "Minh", "Lâm")[0] == "Lâm và Lâm, cùng BìnhMinh"
    assert replace_text("Hà gặp Hàn", "Hà", "Hải") == ("Hải gặp Hàn", 1)

    # match_case=True
    assert replace_text("Minh và minh", "Minh", "Lâm", match_case=True) == ("Lâm và minh", 1)

    # CJK query matches inside Chinese text even with whole_word=True
    assert replace_text("你好学长!", "学长", "师兄", whole_word=True) == ("你好师兄!", 1)

    # Literal backslash replacement must not trigger regex group errors
    assert replace_text("Chào Minh", "Minh", r"A\1B") == (r"Chào A\1B", 1)

    _, series, char_ids, _ = _build_series(tmp_path)
    state, _, _ = _create_disk_episode(
        tmp_path,
        "ep_backslash.mp4",
        [{"start": 0.0, "end": 1.0, "text": "一", "speaker": "SPEAKER_00"}],
        [{"start": 0.0, "end": 1.0, "text": "Chào Minh"}],
        series=series,
        mapping={"SPEAKER_00": char_ids["minh"]},
    )
    preview = preview_series_replace(str(tmp_path), series["id"], "Minh", r"A\1B")
    assert preview["total_matches"] == 1
    result = apply_series_replace(str(tmp_path), preview)
    assert result["updated_projects"] == 1
    ctx = GUIProjectBridge(ProjectService(str(tmp_path))).load_context(
        ProjectService(str(tmp_path)).load_project(
            os.path.join(state.project_root, "project.json")
        )
    )
    assert ctx["current_translated_segments"][0]["text"] == r"Chào A\1B"


def test_partial_cue_selection_leaves_other_cues_episodes_and_sources_untouched(tmp_path):
    _, series, char_ids, _ = _build_series(tmp_path)
    t_ep1 = [
        {"start": 0.0, "end": 1.0, "text": "一", "speaker": "SPEAKER_00"},
        {"start": 1.0, "end": 2.0, "text": "二", "speaker": "SPEAKER_00"},
    ]
    tr_ep1 = [
        {"start": 0.0, "end": 1.0, "text": "Lam Phong đi trước."},
        {"start": 1.0, "end": 2.0, "text": "Lam Phong ở lại."},
    ]
    t_ep2 = [{"start": 0.0, "end": 1.0, "text": "三", "speaker": "SPEAKER_00"}]
    tr_ep2 = [{"start": 0.0, "end": 1.0, "text": "Lam Phong xuất hiện."}]

    ep1, ep1_srt, ep1_vid = _create_disk_episode(
        tmp_path, "ep1.mp4", t_ep1, tr_ep1, series=series, mapping={"SPEAKER_00": char_ids["lam"]}
    )
    ep2, ep2_srt, ep2_vid = _create_disk_episode(
        tmp_path, "ep2.mp4", t_ep2, tr_ep2, series=series, mapping={"SPEAKER_00": char_ids["lam"]}
    )

    ep1_vid_bytes = ep1_vid.read_bytes()
    ep2_vid_bytes = ep2_vid.read_bytes()
    ep1_transcript_bytes = Path(ep1.artifacts["transcript_segments"]).read_bytes()
    ep2_transcript_bytes = Path(ep2.artifacts["transcript_segments"]).read_bytes()
    ep2_trans_bytes = Path(ep2.artifacts["translation_final"]).read_bytes()
    ep2_srt_bytes = Path(ep2_srt).read_bytes()

    preview = preview_series_replace(str(tmp_path), series["id"], "Lam Phong", "Lâm Phong")
    assert preview["total_episodes"] == 2
    assert preview["total_cues"] == 3

    res = apply_series_replace(
        str(tmp_path),
        preview,
        selected_cues_by_project={ep1.project_root: [0]},
    )
    assert res["updated_projects"] == 1
    assert res["updated_cues"] == 1

    ps = ProjectService(str(tmp_path))
    ep1_ctx = GUIProjectBridge(ps).load_context(ps.load_project(ps.project_file(ep1.project_root)))
    assert ep1_ctx["current_translated_segments"][0]["text"] == "Lâm Phong đi trước."
    assert ep1_ctx["current_translated_segments"][1]["text"] == "Lam Phong ở lại."
    assert "Lâm Phong đi trước." in Path(ep1_srt).read_text(encoding="utf-8")
    assert "Lam Phong ở lại." in Path(ep1_srt).read_text(encoding="utf-8")

    assert Path(ep2.artifacts["translation_final"]).read_bytes() == ep2_trans_bytes
    assert Path(ep2_srt).read_bytes() == ep2_srt_bytes
    assert ep1_vid.read_bytes() == ep1_vid_bytes
    assert ep2_vid.read_bytes() == ep2_vid_bytes
    assert Path(ep1.artifacts["transcript_segments"]).read_bytes() == ep1_transcript_bytes
    assert Path(ep2.artifacts["transcript_segments"]).read_bytes() == ep2_transcript_bytes


def test_disk_apply_marks_tts_dirty_siblings_regenerates_srt_and_clears_queue_ready(tmp_path):
    _, series, char_ids, _ = _build_series(tmp_path)
    transcript = [
        {"start": 0.0, "end": 1.0, "text": "一", "speaker": "SPEAKER_00"},
        {"start": 1.0, "end": 2.0, "text": "二", "speaker": "SPEAKER_00"},
        {"start": 2.0, "end": 3.0, "text": "三", "speaker": "SPEAKER_01"},
    ]
    translated = [
        {
            "start": 0.0,
            "end": 1.0,
            "text": "Lam Phong chào bạn.",
            "tts_group_id": "grp-1",
            "_wav_path": "audio/tts_segments/seg0.wav",
            "voice_edited": True,
            "metadata": {"pre_speed_ratio": 1.15, "_tts_dirty": False},
        },
        {
            "start": 1.0,
            "end": 2.0,
            "text": "Câu cùng nhóm TTS.",
            "tts_group_id": "grp-1",
            "_wav_path": "audio/tts_segments/seg1.wav",
            "voice_edited": True,
            "metadata": {"pre_speed_ratio": 1.15, "_tts_dirty": False},
        },
        {
            "start": 2.0,
            "end": 3.0,
            "text": "Câu khác nhóm.",
            "tts_group_id": "grp-2",
            "_wav_path": "audio/tts_segments/seg2.wav",
            "metadata": {"_tts_dirty": False},
        },
    ]
    ep, srt_path, _ = _create_disk_episode(
        tmp_path,
        "ep_tts.mp4",
        transcript,
        translated,
        mode="both",
        series=series,
        mapping={"SPEAKER_00": char_ids["lam"], "SPEAKER_01": char_ids["minh"]},
        settings={
            "voice_signature": "voice-sig-123",
            "character_voice_dirty_cues": [5],
            "queue_processing_ready": True,
        },
    )

    preview = preview_series_replace(str(tmp_path), series["id"], "Lam Phong", "Lâm Phong")
    res = apply_series_replace(str(tmp_path), preview)
    assert res["updated_projects"] == 1
    assert res["updated_cues"] == 1

    ps = ProjectService(str(tmp_path))
    reloaded = ps.load_project(ps.project_file(ep.project_root))
    assert reloaded.settings["voice_signature"] == ""
    assert reloaded.settings["character_voice_dirty_cues"] == [0, 1, 5]
    assert reloaded.settings["queue_processing_ready"] is False

    raw_final = json.loads(Path(reloaded.artifacts["translation_final"]).read_text(encoding="utf-8"))
    for idx in (0, 1):
        meta = raw_final[idx]["metadata"]
        assert meta.get("_tts_dirty") is True
        assert "_wav_path" not in meta
        assert "pre_speed_ratio" not in meta
    assert raw_final[2]["metadata"].get("_tts_dirty") is False
    assert raw_final[2]["metadata"].get("_wav_path") == "audio/tts_segments/seg2.wav"

    srt_text = Path(srt_path).read_text(encoding="utf-8")
    assert "Lâm Phong chào bạn." in srt_text
    assert "Lam Phong chào bạn." not in srt_text


def test_running_project_protection_via_busy_roots_and_processing_queue(tmp_path):
    _, series, char_ids, _ = _build_series(tmp_path)
    t_rows = [{"start": 0.0, "end": 1.0, "text": "一", "speaker": "SPEAKER_00"}]
    tr_rows = [{"start": 0.0, "end": 1.0, "text": "Lam Phong tới rồi."}]

    ep_busy, _, _ = _create_disk_episode(
        tmp_path, "ep_busy.mp4", t_rows, tr_rows, series=series, mapping={"SPEAKER_00": char_ids["lam"]}
    )
    ep_queue, _, ep_queue_vid = _create_disk_episode(
        tmp_path, "ep_queue.mp4", t_rows, tr_rows, series=series, mapping={"SPEAKER_00": char_ids["lam"]}
    )

    (tmp_path / "processing_queue.json").write_text(
        json.dumps({"jobs": [{"video": str(ep_queue_vid), "status": "running"}]}),
        encoding="utf-8",
    )

    ep_busy_before = Path(ep_busy.artifacts["translation_final"]).read_bytes()
    ep_queue_before = Path(ep_queue.artifacts["translation_final"]).read_bytes()

    preview = preview_series_replace(
        str(tmp_path),
        series["id"],
        "Lam Phong",
        "Lâm Phong",
        busy_project_roots=[ep_busy.project_root],
    )
    assert len(preview["episodes"]) == 2
    assert all(ep["is_running"] is True for ep in preview["episodes"])

    res = apply_series_replace(
        str(tmp_path),
        preview,
        busy_project_roots=[ep_busy.project_root],
    )
    assert res["updated_projects"] == 0
    assert len(res["skipped"]) == 2
    assert all(item["reason"] == "Project is currently running." for item in res["skipped"])
    assert Path(ep_busy.artifacts["translation_final"]).read_bytes() == ep_busy_before
    assert Path(ep_queue.artifacts["translation_final"]).read_bytes() == ep_queue_before


def test_concurrent_edit_protection_skips_modified_disk_and_open_episodes(tmp_path):
    _, series, char_ids, _ = _build_series(tmp_path)
    t_rows = [{"start": 0.0, "end": 1.0, "text": "一", "speaker": "SPEAKER_00"}]
    tr_rows = [{"start": 0.0, "end": 1.0, "text": "Lam Phong đang tới."}]

    ep_disk, _, _ = _create_disk_episode(
        tmp_path, "ep_disk.mp4", t_rows, tr_rows, series=series, mapping={"SPEAKER_00": char_ids["lam"]}
    )
    ep_open, _, _ = _create_disk_episode(
        tmp_path, "ep_open.mp4", t_rows, tr_rows, series=series, mapping={"SPEAKER_00": char_ids["lam"]}
    )
    open_translated = deepcopy(tr_rows)

    preview = preview_series_replace(
        str(tmp_path),
        series["id"],
        "Lam Phong",
        "Lâm Phong",
        open_project_root=ep_open.project_root,
        open_segments=t_rows,
        open_translated_segments=open_translated,
    )
    assert preview["total_episodes"] == 2

    # Concurrent edit on disk episode and open episode after preview.
    ps = ProjectService(str(tmp_path))
    bridge = GUIProjectBridge(ps)
    ctx = bridge.load_context(ep_disk)
    edited_disk = deepcopy(ctx["current_translated_segments"])
    edited_disk[0]["text"] = "Lam Phong vừa chỉnh sửa thủ công."
    bridge.persist_translation(ep_disk, ctx["current_segment_models"], edited_disk)
    open_translated[0]["text"] = "Lam Phong bản đang mở mới."

    res = apply_series_replace(
        str(tmp_path),
        preview,
        open_project_root=ep_open.project_root,
        open_translated_segments=open_translated,
        open_apply_callback=lambda _repl: "",
    )
    assert res["updated_projects"] == 0
    reasons = {item["project_root"]: item["reason"] for item in res["skipped"]}
    assert reasons[ep_disk.project_root] == "Project changed on disk since preview."
    assert reasons[ep_open.project_root] == "Open project changed since preview."

    disk_after = bridge.load_context(ps.load_project(ps.project_file(ep_disk.project_root)))
    assert disk_after["current_translated_segments"][0]["text"] == "Lam Phong vừa chỉnh sửa thủ công."
    assert open_translated[0]["text"] == "Lam Phong bản đang mở mới."


def test_open_episode_live_integration_and_restore_with_character_controller(tmp_path):
    _, series, char_ids, _ = _build_series(tmp_path)
    transcript = [
        {"start": 0.0, "end": 1.0, "text": "一", "speaker": "SPEAKER_00"},
        {"start": 1.0, "end": 2.0, "text": "二", "speaker": "SPEAKER_00"},
    ]
    translated = [
        {
            "start": 0.0,
            "end": 1.0,
            "text": "Lam Phong lên đường.",
            "subtitle_vi": "Lam Phong lên đường.",
            "final_text": "Lam Phong lên đường.",
            "dubbing_vi": "dub old",
            "tts_group_id": "grp-open",
            "_wav_path": "audio/tts_segments/o0.wav",
            "pre_speed_ratio": 1.1,
            "voice_edited": True,
            "manual_highlights": ["Lam Phong", "đường"],
        },
        {
            "start": 1.0,
            "end": 2.0,
            "text": "Chúc may mắn.",
            "tts_group_id": "grp-open",
            "_wav_path": "audio/tts_segments/o1.wav",
            "pre_speed_ratio": 1.2,
            "voice_edited": True,
        },
    ]
    ep_state, srt_path, _ = _create_disk_episode(
        tmp_path,
        "ep_live.mp4",
        transcript,
        translated,
        mode="both",
        series=series,
        mapping={"SPEAKER_00": char_ids["lam"]},
        settings={
            "voice_signature": "v-sig",
            "translation_signature": "t-sig",
            "character_voice_dirty_cues": [9],
            "queue_processing_ready": True,
        },
    )
    gui, controller = _make_gui_host(tmp_path, ep_state, transcript, translated, srt_path)

    preview = preview_series_replace(
        str(tmp_path),
        series["id"],
        "Lam Phong",
        "Lâm Phong",
        open_project_root=controller.root(),
        open_segments=gui.current_segments,
        open_translated_segments=gui.current_translated_segments,
    )
    res = apply_series_replace(
        str(tmp_path),
        preview,
        open_project_root=controller.root(),
        open_translated_segments=gui.current_translated_segments,
        open_apply_callback=controller.apply_open_episode_translations,
    )
    assert res["updated_projects"] == 1
    assert res["updated_cues"] == 1
    backup_id = res["backup_id"]

    # Live UI segments & TTS dirty state mutated
    cue0 = gui.current_translated_segments[0]
    cue1 = gui.current_translated_segments[1]
    assert cue0["text"] == "Lâm Phong lên đường."
    assert cue0["subtitle_vi"] == "Lâm Phong lên đường."
    assert cue0["final_text"] == "Lâm Phong lên đường."
    assert cue0["tts_text"] == "Lâm Phong lên đường."
    assert "dubbing_vi" not in cue0
    assert cue0["manual_highlights"] == ["đường"]
    for cue in (cue0, cue1):
        assert cue["_tts_dirty"] is True
        assert cue["voice_edited"] is False
        assert "_wav_path" not in cue
        assert "pre_speed_ratio" not in cue

    assert gui.result_review_controller.changed.call_count == 1
    assert gui.current_project_state.settings["voice_signature"] == ""
    assert gui.current_project_state.settings["queue_processing_ready"] is False
    assert gui.current_project_state.settings["character_voice_dirty_cues"] == [0, 9]
    assert "Lâm Phong lên đường." in Path(srt_path).read_text(encoding="utf-8")

    # Restore backup and verify live UI, disk files, settings, and Result Review staleness
    restored = restore_replace_backup(
        str(tmp_path),
        series["id"],
        backup_id,
        open_project_root=controller.root(),
        open_translated_segments=gui.current_translated_segments,
        open_restore_callback=controller.restore_open_episode_translations,
    )
    assert restored["restored_projects"] == 1
    assert gui.current_translated_segments == translated
    assert gui.result_review_controller.changed.call_count == 2

    reloaded = ProjectService(str(tmp_path)).load_project(
        ProjectService(str(tmp_path)).project_file(ep_state.project_root)
    )
    assert reloaded.settings["voice_signature"] == "v-sig"
    assert reloaded.settings["translation_signature"] == "t-sig"
    assert reloaded.settings["queue_processing_ready"] is True
    assert reloaded.settings["character_voice_dirty_cues"] == [9]
    assert "Lam Phong lên đường." in Path(srt_path).read_text(encoding="utf-8")
    assert "Lâm Phong lên đường." not in Path(srt_path).read_text(encoding="utf-8")
    gui.close()


def test_backup_restore_safety_reverts_atomically_and_skips_post_apply_edits(tmp_path):
    _, series, char_ids, _ = _build_series(tmp_path)
    t_rows = [{"start": 0.0, "end": 1.0, "text": "一", "speaker": "SPEAKER_00"}]
    tr_rows = [{"start": 0.0, "end": 1.0, "text": "Lam Phong mở cửa."}]

    ep, srt_path, _ = _create_disk_episode(
        tmp_path,
        "ep_backup.mp4",
        t_rows,
        tr_rows,
        mode="voice",
        series=series,
        mapping={"SPEAKER_00": char_ids["lam"]},
        settings={
            "voice_signature": "orig-voice-sig",
            "translation_signature": "orig-trans-sig",
            "character_voice_dirty_cues": [3],
            "queue_processing_ready": True,
        },
    )
    pre_final_bytes = Path(ep.artifacts["translation_final"]).read_bytes()
    pre_srt_bytes = Path(srt_path).read_bytes()

    preview = preview_series_replace(str(tmp_path), series["id"], "Lam Phong", "Lâm Phong")
    res = apply_series_replace(str(tmp_path), preview)
    assert res["updated_projects"] == 1
    backup_id = res["backup_id"]

    restored = restore_replace_backup(str(tmp_path), series["id"], backup_id)
    assert restored["restored_projects"] == 1
    assert Path(ep.artifacts["translation_final"]).read_bytes() == pre_final_bytes
    assert Path(srt_path).read_bytes() == pre_srt_bytes

    ps = ProjectService(str(tmp_path))
    reloaded = ps.load_project(ps.project_file(ep.project_root))
    assert reloaded.settings["voice_signature"] == "orig-voice-sig"
    assert reloaded.settings["translation_signature"] == "orig-trans-sig"
    assert reloaded.settings["character_voice_dirty_cues"] == [3]
    assert reloaded.settings["queue_processing_ready"] is True
    backups = list_replace_backups(str(tmp_path), series["id"])
    assert backups[0]["backup_id"] == backup_id
    assert backups[0]["restored_at"]

    # Apply again, then manually edit on disk -> restore must skip instead of clobbering.
    preview2 = preview_series_replace(str(tmp_path), series["id"], "Lam Phong", "Lâm Phong")
    res2 = apply_series_replace(str(tmp_path), preview2)
    bridge = GUIProjectBridge(ps)
    ctx = bridge.load_context(ps.load_project(ps.project_file(ep.project_root)))
    manual = deepcopy(ctx["current_translated_segments"])
    manual[0]["text"] = "Bản chỉnh sửa tay sau khi thay thế."
    bridge.persist_translation(
        ps.load_project(ps.project_file(ep.project_root)),
        ctx["current_segment_models"],
        manual,
        srt_path=srt_path,
    )
    generate_srt(manual, srt_path)

    restored2 = restore_replace_backup(str(tmp_path), series["id"], res2["backup_id"])
    assert restored2["restored_projects"] == 0
    assert restored2["skipped"][0]["reason"] == "Project was edited after this replacement."
    ctx_after = bridge.load_context(ps.load_project(ps.project_file(ep.project_root)))
    assert ctx_after["current_translated_segments"][0]["text"] == "Bản chỉnh sửa tay sau khi thay thế."


def test_update_series_memory_updates_series_json_only_without_rewriting_episodes(tmp_path):
    store, series, char_ids, _ = _build_series(tmp_path)
    t_rows = [{"start": 0.0, "end": 1.0, "text": "你好学长", "speaker": "SPEAKER_00"}]
    tr_rows = [{"start": 0.0, "end": 1.0, "text": "Chào Lam Phong"}]

    ep1, ep1_srt, _ = _create_disk_episode(
        tmp_path,
        "ep1.mp4",
        t_rows,
        tr_rows,
        series=series,
        mapping={"SPEAKER_00": char_ids["lam"]},
        workspace={"profiles": {"SPEAKER_00": {"name": "Lâm Phong", "relations": {}}}},
    )
    ep2, ep2_srt, _ = _create_disk_episode(
        tmp_path,
        "ep2.mp4",
        t_rows,
        tr_rows,
        series=series,
        mapping={"SPEAKER_00": char_ids["lam"]},
        workspace={"profiles": {"SPEAKER_00": {"name": "Lâm Phong", "relations": {}}}},
    )
    ep1_bytes = (Path(ep1.artifacts["translation_final"]).read_bytes(), Path(ep1_srt).read_bytes())
    ep2_bytes = (Path(ep2.artifacts["translation_final"]).read_bytes(), Path(ep2_srt).read_bytes())

    gui, controller = _make_gui_host(tmp_path, ep2, t_rows, tr_rows, ep2_srt)
    dialog = SeriesMemoryDialog(controller)
    dialog.selector.setCurrentIndex(dialog.selector.findData(series["id"]))
    dialog.notes.setPlainText("Quy tắc mới không sửa tập cũ")
    assert dialog.add_accepted_variant("character", char_ids["lam"], "Lam Phong") is True

    with patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
        dialog.publish()

    saved_series = store.load(series["id"])
    assert saved_series["revision"] == series["revision"] + 1
    assert saved_series["notes"] == "Quy tắc mới không sửa tập cũ"
    assert "Lam Phong" in saved_series["characters"][char_ids["lam"]]["aliases"]

    assert (Path(ep1.artifacts["translation_final"]).read_bytes(), Path(ep1_srt).read_bytes()) == ep1_bytes
    assert (Path(ep2.artifacts["translation_final"]).read_bytes(), Path(ep2_srt).read_bytes()) == ep2_bytes
    assert gui.current_translated_segments == tr_rows
    dialog.accept()
    gui.close()


# ---------------------------------------------------------------------------
# 4. UI Integration Test (SeriesMemoryDialog + SeriesConsistencyPanel)
# ---------------------------------------------------------------------------


def test_ui_consistency_panel_end_to_end_flow(tmp_path):
    store, series, char_ids, _ = _build_series(tmp_path)
    # Remove "Phong ca" / keep only "Anh Phong" so "Lam Phong" is flagged as name_variant.
    series["characters"][char_ids["lam"]]["aliases"] = ["Anh Phong"]
    series = store.save(series, expected_revision=series["revision"])

    t_ep1 = [
        {"start": 0.0, "end": 1.0, "text": "一", "speaker": "SPEAKER_00"},
        {"start": 1.0, "end": 2.0, "text": "二", "speaker": "SPEAKER_00"},
    ]
    tr_ep1 = [
        {"start": 0.0, "end": 1.0, "text": "Lam Phong xuất phát."},
        {"start": 1.0, "end": 2.0, "text": "Lam Phong quay lại."},
    ]
    t_ep2 = [{"start": 0.0, "end": 1.0, "text": "三", "speaker": "SPEAKER_00"}]
    tr_ep2 = [{"start": 0.0, "end": 1.0, "text": "Lam Phong mỉm cười."}]

    ep1, ep1_srt, _ = _create_disk_episode(
        tmp_path,
        "ep1_open.mp4",
        t_ep1,
        tr_ep1,
        mode="both",
        series=series,
        mapping={"SPEAKER_00": char_ids["lam"]},
        workspace={"profiles": {"SPEAKER_00": {"name": "Lâm Phong", "relations": {}}}},
    )
    ep2, ep2_srt, _ = _create_disk_episode(
        tmp_path,
        "ep2_disk.mp4",
        t_ep2,
        tr_ep2,
        mode="both",
        series=series,
        mapping={"SPEAKER_00": char_ids["lam"]},
        workspace={"profiles": {"SPEAKER_00": {"name": "Lâm Phong", "relations": {}}}},
    )

    gui, controller = _make_gui_host(tmp_path, ep1, t_ep1, tr_ep1, ep1_srt)
    dialog = SeriesMemoryDialog(controller)
    dialog.selector.setCurrentIndex(dialog.selector.findData(series["id"]))
    dialog.tabs.setCurrentIndex(1)
    panel = dialog.consistency_panel
    assert dialog.tabs.currentWidget() is panel

    # 1) Check consistency and select a "Lam Phong" finding
    panel.check_consistency()
    assert panel.consistency_table.rowCount() >= 3
    target_row = next(
        r
        for r in range(panel.consistency_table.rowCount())
        if panel.consistency_table.item(r, 0).data(Qt.UserRole).get("found_text") == "Lam Phong"
    )
    panel.consistency_table.selectRow(target_row)
    assert panel.use_in_replace_btn.isEnabled()
    assert panel.accept_variant_btn.isEnabled()

    # 2) Load into Find & Replace, then Accept as variant (updates draft only, not episodes)
    panel.load_selected_into_replace()
    assert panel.find_input.text() == "Lam Phong"
    assert panel.replace_input.text() == "Lâm Phong"

    ep1_srt_before = Path(ep1_srt).read_bytes()
    ep2_srt_before = Path(ep2_srt).read_bytes()
    panel.accept_selected_variant()
    assert dialog.shared_dirty() is True
    assert "Lam Phong" in dialog.draft()["characters"][char_ids["lam"]]["aliases"]
    assert Path(ep1_srt).read_bytes() == ep1_srt_before
    assert Path(ep2_srt).read_bytes() == ep2_srt_before
    assert gui.current_translated_segments == tr_ep1

    # 3) Preview replace, uncheck second cue in ep1, and apply
    panel.preview_replace()
    assert panel.replace_tree.topLevelItemCount() == 2
    ep1_item = next(
        panel.replace_tree.topLevelItem(i)
        for i in range(panel.replace_tree.topLevelItemCount())
        if panel.replace_tree.topLevelItem(i).data(0, Qt.UserRole) == ep1.project_root
    )
    assert ep1_item.childCount() == 2
    ep1_item.child(1).setCheckState(0, Qt.Unchecked)
    assert ep1_item.checkState(0) == Qt.PartiallyChecked
    selected = panel.selected_cues_by_project()
    assert selected[ep1.project_root] == [0]
    assert selected[ep2.project_root] == [0]

    with patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
        panel.apply_replace()

    assert gui.current_translated_segments[0]["text"] == "Lâm Phong xuất phát."
    assert gui.current_translated_segments[1]["text"] == "Lam Phong quay lại."
    ps = ProjectService(str(tmp_path))
    ep2_ctx = GUIProjectBridge(ps).load_context(ps.load_project(ps.project_file(ep2.project_root)))
    assert ep2_ctx["current_translated_segments"][0]["text"] == "Lâm Phong mỉm cười."
    assert panel.backup_combo.count() == 1
    assert panel.restore_backup_btn.isEnabled()

    # 4) Restore backup and verify both episodes cleanly revert
    with patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
        panel.restore_selected_backup()

    assert gui.current_translated_segments[0]["text"] == "Lam Phong xuất phát."
    assert gui.current_translated_segments[1]["text"] == "Lam Phong quay lại."
    ep2_ctx_after = GUIProjectBridge(ps).load_context(ps.load_project(ps.project_file(ep2.project_root)))
    assert ep2_ctx_after["current_translated_segments"][0]["text"] == "Lam Phong mỉm cười."
    assert "[" in panel.backup_combo.currentText()

    dialog.accept()
    gui.close()
