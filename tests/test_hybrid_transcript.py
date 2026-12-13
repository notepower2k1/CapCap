"""Unit, synthetic-audio alignment, and Qt UI integration tests for Hybrid OCR + STT."""

from __future__ import annotations

from copy import deepcopy
import os
from pathlib import Path
import sys
from types import MethodType
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[1]
for directory in (ROOT, ROOT / "app", ROOT / "ui"):
    if str(directory) not in sys.path:
        sys.path.insert(0, str(directory))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np
import pytest
import soundfile as sf
from PySide6.QtCore import QObject, QRectF, Signal
from PySide6.QtMultimedia import QMediaPlayer
from PySide6.QtWidgets import QApplication, QDialog, QFrame, QLineEdit, QMainWindow, QMessageBox, QPushButton, QWidget

from app.services.hybrid_transcript import (
    compare_ocr_and_stt,
    dedupe_ocr_segments,
    hybrid_backup_path,
    load_hybrid_backup,
    load_source_transcript,
    merge_hybrid_clusters,
    save_hybrid_backup,
    save_source_transcript,
    source_cache_path,
    text_similarity,
)
from app.services.project_service import ProjectService
from ui import i18n
from ui.controllers.subtitle_region_controller import SubtitleRegionController, _Scan, _identity
from ui.main_window import VideoTranslatorGUI
from ui.views.preview_panel import OcrRegionOverlay
from ui.widgets.hybrid_transcript_dialog import HybridTranscriptDialog


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def _write_synthetic_speech_wav(path: Path, *, duration: float = 7.0, sr: int = 16000) -> Path:
    """Create a 16 kHz mono WAV with clear sine speech bursts on [1.0, 2.0] and [5.0, 6.0] and silence elsewhere."""
    n_samples = int(round(duration * sr))
    samples = np.zeros(n_samples, dtype=np.float32)
    t_axis = np.arange(n_samples, dtype=np.float32) / float(sr)
    sine = 0.25 * np.sin(2.0 * np.pi * 440.0 * t_axis)

    for start_s, end_s in ((1.0, 2.0), (5.0, 6.0)):
        i0 = int(round(start_s * sr))
        i1 = int(round(end_s * sr))
        samples[i0:i1] = sine[i0:i1]

    sf.write(str(path), samples, sr)
    return path


class TestTextSimilarityAndOcrDedupe:
    def test_text_similarity_cjk_and_latin(self):
        assert text_similarity("你好世界", "你好，世界！") == 1.0

        sim_close = text_similarity("你好世界", "你好世界啊")
        sim_diff = text_similarity("你好世界", "完全不同")
        assert sim_close > 0.75
        assert sim_diff < 0.3
        assert sim_close > sim_diff

        assert text_similarity("Hello, world!", "hello world") == 1.0
        assert text_similarity("Xin chào, thế giới!", "Xin chào thế giới") == 1.0
        assert text_similarity("Xin chào", "Tạm biệt") < 0.4
        assert text_similarity("", "hello") == 0.0

    def test_dedupe_ocr_segments_collapses_consecutive_duplicates(self):
        raw = [
            {"start": 0.5, "end": 1.0, "text": "你好世界"},
            {"start": 1.1, "end": 1.6, "text": "你好世界！"},
            {"start": 1.8, "end": 2.3, "text": "你好世界"},
            # Gap > 0.35s should not merge
            {"start": 3.0, "end": 3.5, "text": "你好世界"},
            # Different text within gap should not merge
            {"start": 3.6, "end": 4.2, "text": "完全不同的台词"},
        ]
        deduped = dedupe_ocr_segments(raw, max_gap=0.35)
        assert len(deduped) == 3
        assert deduped[0]["start"] == 0.5
        assert deduped[0]["end"] == 2.3
        # Longer variant preserved during merge
        assert deduped[0]["text"] == "你好世界！"
        assert deduped[1] == {"start": 3.0, "end": 3.5, "text": "你好世界"}
        assert deduped[2] == {"start": 3.6, "end": 4.2, "text": "完全不同的台词"}


class TestCompareOcrAndStt:
    def test_five_group_alignment_with_real_audio_bursts(self, tmp_path):
        wav = _write_synthetic_speech_wav(tmp_path / "audio.wav")

        ocr_segments = [
            # [1.0, 2.0]: 1 OCR cue aligned to 2 STT cues (1-to-2 split + agreement)
            {"start": 1.0, "end": 2.0, "text": "Hello world today"},
            # [3.0, 4.0]: silent region -> ocr_only_screen
            {"start": 3.0, "end": 4.0, "text": "CHAPTER 1"},
            # [5.0, 6.0]: speech burst in WAV, missed by STT -> ocr_only_speech
            {"start": 5.0, "end": 6.0, "text": "Hidden speech line"},
            # [7.5, 8.5]: conflicting text with STT
            {"start": 7.5, "end": 8.5, "text": "Buy the blue car"},
        ]
        stt_segments = [
            {"start": 1.0, "end": 1.45, "text": "Hello"},
            {"start": 1.5, "end": 2.0, "text": "world today"},
            {"start": 7.5, "end": 8.5, "text": "Where is the train"},
            {"start": 10.0, "end": 11.0, "text": "Wait for me"},
        ]

        result = compare_ocr_and_stt(
            ocr_segments,
            stt_segments,
            audio_path=str(wav),
            primary_source="ocr",
        )

        assert result["total_clusters"] == 5
        assert result["counts"] == {
            "conflict": 1,
            "stt_only": 1,
            "ocr_only_speech": 1,
            "ocr_only_screen": 1,
            "agreed": 1,
        }

        by_group = {c["group"]: c for c in result["clusters"]}

        agreed = by_group["agreed"]
        assert len(agreed["ocr_cues"]) == 1
        assert len(agreed["stt_cues"]) == 2
        assert agreed["similarity"] == 1.0
        assert agreed["default_choice"] == "ocr_text_stt_timing"
        assert agreed["needs_review"] is False

        screen = by_group["ocr_only_screen"]
        assert screen["ocr_text"] == "CHAPTER 1"
        assert screen["default_choice"] == "skip_screen_text"
        assert screen["needs_review"] is False

        ocr_speech = by_group["ocr_only_speech"]
        assert ocr_speech["ocr_text"] == "Hidden speech line"
        assert ocr_speech["default_choice"] == "use_ocr"
        assert ocr_speech["needs_review"] is True

        conflict = by_group["conflict"]
        assert conflict["default_choice"] == "use_ocr"
        assert conflict["needs_review"] is True

        stt_only = by_group["stt_only"]
        assert stt_only["stt_text"] == "Wait for me"
        assert stt_only["default_choice"] == "use_stt"
        assert stt_only["needs_review"] is True

    def test_back_to_back_sentences_do_not_snowball_and_preserve_splits(self):
        ocr_segments = [
            {"start": 0.0, "end": 2.0, "text": "First sentence"},
            # 0.15s boundary overlap with STT[0], 2-to-1 split on STT[1]
            {"start": 1.85, "end": 3.0, "text": "Second part one"},
            {"start": 3.0, "end": 4.0, "text": "part two"},
            # 0.0s gap to next sentence, 1-to-2 split on STT[2..3]
            {"start": 4.0, "end": 6.0, "text": "Third line split"},
            {"start": 6.0, "end": 8.0, "text": "Fourth sentence"},
        ]
        stt_segments = [
            {"start": 0.0, "end": 2.0, "text": "First sentence"},
            {"start": 2.0, "end": 4.0, "text": "Second part one part two"},
            # 0.15s boundary overlap with OCR[2]
            {"start": 3.85, "end": 5.0, "text": "Third line"},
            {"start": 5.0, "end": 6.0, "text": "split"},
            {"start": 6.0, "end": 8.0, "text": "Fourth sentence"},
        ]

        result = compare_ocr_and_stt(ocr_segments, stt_segments)

        assert result["total_clusters"] == 4
        assert result["counts"]["agreed"] == 4
        assert result["counts"]["conflict"] == 0

        clusters = result["clusters"]
        assert [(len(c["ocr_cues"]), len(c["stt_cues"])) for c in clusters] == [
            (1, 1),
            (2, 1),
            (1, 2),
            (1, 1),
        ]
        assert [c["ocr_text"] for c in clusters] == [
            "First sentence",
            "Second part one part two",
            "Third line split",
            "Fourth sentence",
        ]

    def test_unmatched_tolerance_fallback_aligns_one_to_one_without_chaining(self):
        ocr_segments = [
            {"start": 0.0, "end": 1.0, "text": "Alpha line"},
            # Shifted 0.20s before STT[1], zero overlap, within default tolerance=0.30
            {"start": 1.2, "end": 2.0, "text": "Beta line"},
            {"start": 3.0, "end": 4.0, "text": "Gamma line"},
        ]
        stt_segments = [
            {"start": 0.0, "end": 1.0, "text": "Alpha line"},
            {"start": 2.2, "end": 3.0, "text": "Beta line"},
            {"start": 3.0, "end": 4.0, "text": "Gamma line"},
        ]

        result = compare_ocr_and_stt(ocr_segments, stt_segments, tolerance=0.30)

        assert result["total_clusters"] == 3
        assert result["counts"]["agreed"] == 3
        for cluster in result["clusters"]:
            assert len(cluster["ocr_cues"]) == 1
            assert len(cluster["stt_cues"]) == 1
        assert [c["ocr_text"] for c in result["clusters"]] == [
            "Alpha line",
            "Beta line",
            "Gamma line",
        ]

    def test_cjk_dominant_drops_ocr_edge_garbage_but_keeps_title_cards(self):
        ocr_segments = [
            {"start": 0.0, "end": 1.0, "text": "你好世界"},
            {"start": 1.5, "end": 2.5, "text": "今天天气很好"},
            {"start": 3.0, "end": 4.0, "text": "我们出发吧"},
            # OCR edge garbage overlapping genuine CJK STT dialogue
            {"start": 5.0, "end": 6.0, "text": "1"},
            {"start": 6.5, "end": 7.5, "text": "11"},
            {"start": 8.0, "end": 9.0, "text": "€"},
            {"start": 9.5, "end": 10.5, "text": "「"},
            {"start": 11.0, "end": 12.0, "text": "WAN 4"},
            {"start": 12.5, "end": 13.5, "text": "FL-1 L1"},
            # Real English title card should still be kept
            {"start": 15.0, "end": 16.0, "text": "CHAPTER 1"},
        ]
        stt_segments = [
            {"start": 0.0, "end": 1.0, "text": "你好世界"},
            {"start": 1.5, "end": 2.5, "text": "今天天气很好"},
            {"start": 3.0, "end": 4.0, "text": "我们出发吧"},
            {"start": 5.0, "end": 6.0, "text": "第一句台词"},
            {"start": 6.5, "end": 7.5, "text": "第二句台词"},
            {"start": 8.0, "end": 9.0, "text": "第三句台词"},
            {"start": 9.5, "end": 10.5, "text": "第四句台词"},
            {"start": 11.0, "end": 12.0, "text": "第五句台词"},
            {"start": 12.5, "end": 13.5, "text": "第六句台词"},
        ]

        result = compare_ocr_and_stt(ocr_segments, stt_segments)

        assert result["counts"] == {
            "conflict": 0,
            "stt_only": 6,
            "ocr_only_speech": 0,
            "ocr_only_screen": 1,
            "agreed": 3,
        }
        screen_clusters = [c for c in result["clusters"] if c["group"] == "ocr_only_screen"]
        assert [c["ocr_text"] for c in screen_clusters] == ["CHAPTER 1"]

    def test_compare_skips_wav_when_no_ocr_only_clusters(self, tmp_path):
        wav = _write_synthetic_speech_wav(tmp_path / "audio.wav")
        ocr_segments = [
            {"start": 1.0, "end": 2.0, "text": "Hello world"},
            {"start": 3.0, "end": 4.0, "text": "Second line"},
        ]
        stt_segments = [
            {"start": 1.0, "end": 2.0, "text": "Hello world"},
            {"start": 3.0, "end": 4.0, "text": "Second line"},
        ]

        with (
            patch("app.services.hybrid_transcript._extract_audio_speech_intervals") as mock_full_wav,
            patch("app.services.hybrid_transcript._extract_audio_speech_intervals_for_spans") as mock_span_wav,
        ):
            result = compare_ocr_and_stt(ocr_segments, stt_segments, audio_path=str(wav))

        assert result["counts"]["agreed"] == 2
        mock_full_wav.assert_not_called()
        mock_span_wav.assert_not_called()

    def test_dialogue_dense_audio_does_not_misclassify_spoken_ocr_as_screen_text(self, tmp_path):
        sr = 16000
        duration = 6.0
        n_samples = int(round(duration * sr))
        samples = np.zeros(n_samples, dtype=np.float32)
        t_axis = np.arange(n_samples, dtype=np.float32) / float(sr)
        tone = np.sin(2.0 * np.pi * 440.0 * t_axis)

        for start_s, end_s, amp in ((0.2, 3.8, 0.20), (4.0, 4.6, 0.08)):
            i0 = int(round(start_s * sr))
            i1 = int(round(end_s * sr))
            samples[i0:i1] = amp * tone[i0:i1]

        wav = tmp_path / "dense_dialogue.wav"
        sf.write(str(wav), samples, sr)

        ocr_segments = [
            {"start": 0.2, "end": 3.8, "text": "今天大家都在这里"},
            {"start": 4.0, "end": 4.6, "text": "学长好"},
            {"start": 5.0, "end": 5.6, "text": "CHAPTER 1"},
        ]
        stt_segments = [
            {"start": 0.2, "end": 3.8, "text": "今天大家都在这里"},
        ]

        result = compare_ocr_and_stt(
            ocr_segments,
            stt_segments,
            audio_path=str(wav),
            primary_source="ocr",
        )

        by_text = {c["ocr_text"]: c for c in result["clusters"]}
        assert by_text["学长好"]["group"] == "ocr_only_speech"
        assert by_text["CHAPTER 1"]["group"] == "ocr_only_screen"


class TestMergeAndCacheHelpers:
    def _build_clusters(self, tmp_path):
        wav = _write_synthetic_speech_wav(tmp_path / "speech.wav")
        ocr_segments = [
            {"start": 1.0, "end": 2.0, "text": "Hello world today"},
            {"start": 3.0, "end": 4.0, "text": "TITLE CARD"},
            {"start": 5.0, "end": 6.0, "text": "Spoken OCR line"},
            {"start": 7.5, "end": 8.5, "text": "Buy the blue car"},
        ]
        stt_segments = [
            {"start": 1.0, "end": 1.45, "text": "Hello"},
            {"start": 1.5, "end": 2.0, "text": "world today"},
            {"start": 7.5, "end": 8.5, "text": "Where is the train"},
            {"start": 10.0, "end": 11.0, "text": "Missed by OCR"},
        ]
        return compare_ocr_and_stt(ocr_segments, stt_segments, audio_path=str(wav))["clusters"]

    def test_merge_presets_and_overrides(self, tmp_path):
        clusters = self._build_clusters(tmp_path)
        by_group = {c["group"]: c for c in clusters}

        balanced = merge_hybrid_clusters(clusters, preset="balanced", primary_source="ocr")
        assert balanced["summary"] == {"dialogue_count": 4, "screen_text_count": 1, "skipped_count": 1}
        assert [s["text"] for s in balanced["segments"]] == [
            "Hello world today",
            "Spoken OCR line",
            "Buy the blue car",
            "Missed by OCR",
        ]
        assert balanced["segments"][0]["source"] == "hybrid"
        assert balanced["screen_text_segments"][0]["text"] == "TITLE CARD"
        assert balanced["screen_text_segments"][0]["kind"] == "screen_text"

        prefer_ocr = merge_hybrid_clusters(clusters, preset="prefer_ocr", primary_source="stt")
        assert [s["text"] for s in prefer_ocr["segments"]] == [
            "Hello world today",
            "Spoken OCR line",
            "Buy the blue car",
            "Missed by OCR",
        ]

        prefer_stt = merge_hybrid_clusters(clusters, preset="prefer_stt", primary_source="ocr")
        assert [s["text"] for s in prefer_stt["segments"]] == [
            "Hello",
            "world today",
            "Spoken OCR line",
            "Where is the train",
            "Missed by OCR",
        ]

        # Per-cluster choice + custom text override + screen text included when explicitly chosen
        choices = {
            by_group["conflict"]["id"]: "use_stt",
            by_group["ocr_only_screen"]["id"]: "use_ocr",
        }
        custom_texts = {by_group["stt_only"]["id"]: "Manually edited line"}
        custom_merged = merge_hybrid_clusters(clusters, choices, custom_texts=custom_texts, preset="balanced")
        assert custom_merged["screen_text_segments"] == []
        assert [s["text"] for s in custom_merged["segments"]] == [
            "Hello world today",
            "TITLE CARD",
            "Spoken OCR line",
            "Where is the train",
            "Manually edited line",
        ]
        assert custom_merged["segments"][-1]["source"] == "manual"
        starts = [s["start"] for s in custom_merged["segments"]]
        assert starts == sorted(starts)

    def test_source_cache_and_hybrid_backup_round_trip(self, tmp_path):
        project_root = str(tmp_path / "proj")
        assert load_source_transcript(project_root, "ocr") is None
        assert load_hybrid_backup(project_root) is None

        ocr_cues = [{"start": 0.0, "end": 1.0, "text": "Line 1"}]
        saved_path = save_source_transcript(
            project_root,
            "ocr",
            ocr_cues,
            engine="ocr",
            signature="sig-ocr",
            extra={"fps": 2.0},
        )
        assert Path(saved_path) == source_cache_path(project_root, "ocr")
        loaded = load_source_transcript(project_root, "ocr")
        assert loaded is not None
        assert loaded["source"] == "ocr"
        assert loaded["engine"] == "ocr"
        assert loaded["signature"] == "sig-ocr"
        assert loaded["segments"] == ocr_cues
        assert loaded["extra"] == {"fps": 2.0}

        # Corrupt cache file returns None safely
        source_cache_path(project_root, "stt").parent.mkdir(parents=True, exist_ok=True)
        source_cache_path(project_root, "stt").write_text("{broken json", encoding="utf-8")
        assert load_source_transcript(project_root, "stt") is None

        backup_path = save_hybrid_backup(
            project_root,
            pre_segments=ocr_cues,
            pre_translated_segments=[{"start": 0.0, "end": 1.0, "text": "Dòng 1"}],
            pre_settings={"translation_signature": "t-sig", "voice_signature": "v-sig"},
        )
        assert Path(backup_path) == hybrid_backup_path(project_root)
        backup = load_hybrid_backup(project_root)
        assert backup is not None
        assert backup["pre_segments"] == ocr_cues
        assert backup["pre_translated_segments"] == [{"start": 0.0, "end": 1.0, "text": "Dòng 1"}]
        assert backup["pre_settings"] == {"translation_signature": "t-sig", "voice_signature": "v-sig"}


class _DummyHybridHost(QWidget):
    def __init__(self, project_service: ProjectService, state, initial_segments, translated_segments):
        super().__init__()
        self.project_service = project_service
        self.current_project_state = state
        self.current_segments = deepcopy(initial_segments)
        self.current_translated_segments = deepcopy(translated_segments)
        self.set_position = MagicMock()
        self.add_timed_text_layers = MagicMock(return_value=1)
        self.result_review_controller = MagicMock()
        self.settings = MagicMock()
        self.settings.value.return_value = "rapidocr"

    def get_transcription_engine(self) -> str:
        return "ocr"

    def get_source_language_code(self) -> str:
        return "en"

    def get_whisper_model_name(self) -> str:
        return "small"


class TestHybridTranscriptDialogUI:
    def test_dialog_load_filter_edit_apply_and_restore(self, qapp, tmp_path):
        workspace = tmp_path / "workspace"
        video_file = tmp_path / "demo.mp4"
        video_file.write_bytes(b"fake-video")
        wav = _write_synthetic_speech_wav(tmp_path / "extracted.wav")

        service = ProjectService(str(workspace))
        state = service.ensure_project(str(video_file), input_language="en", target_language="vi")
        state.set_artifact("extracted_audio", str(wav))
        state.set_setting("translation_signature", "tr_sig_v1")
        state.set_setting("voice_signature", "vo_sig_v1")
        state.set_setting("hybrid_screen_text_cues", [])
        service.save_project(state)

        ocr_segments = [
            {"start": 1.0, "end": 2.0, "text": "Hello world today"},
            {"start": 3.0, "end": 4.0, "text": "CHAPTER 1"},
            {"start": 5.0, "end": 6.0, "text": "Hidden speech line"},
            {"start": 7.5, "end": 8.5, "text": "Buy the blue car"},
        ]
        stt_segments = [
            {"start": 1.0, "end": 1.45, "text": "Hello"},
            {"start": 1.5, "end": 2.0, "text": "world today"},
            {"start": 7.5, "end": 8.5, "text": "Where is the train"},
            {"start": 10.0, "end": 11.0, "text": "Wait for me"},
        ]
        translated_segments = [{"start": 1.0, "end": 2.0, "text": "Xin chào thế giới hôm nay"}]

        save_source_transcript(state.project_root, "ocr", ocr_segments, engine="ocr")
        save_source_transcript(state.project_root, "stt", stt_segments, engine="whisper")

        gui = _DummyHybridHost(service, state, ocr_segments, translated_segments)
        dialog = HybridTranscriptDialog(gui)
        try:
            # Auto-loaded opposite source (STT) and computed 5-group comparison
            assert dialog._opposite_loaded is True
            assert dialog.comparison is not None
            assert dialog.comparison["total_clusters"] == 5

            # Default filter is "conflict" (1 cluster: conflict)
            assert dialog.filter_combo.currentData() == "conflict"
            assert dialog.table.rowCount() == 1

            # Switch filters: "all" -> 5 rows, "ocr_only_screen" -> 1 row
            dialog.filter_combo.setCurrentIndex(dialog.filter_combo.findData("all"))
            assert dialog.table.rowCount() == 5

            dialog.filter_combo.setCurrentIndex(dialog.filter_combo.findData("ocr_only_screen"))
            assert dialog.table.rowCount() == 1
            assert dialog.table.item(0, 2).text() == "CHAPTER 1"

            # Back to "review" for preset, per-row decision, seek, and custom edit tests
            dialog.filter_combo.setCurrentIndex(dialog.filter_combo.findData("review"))
            assert dialog.table.rowCount() == 3

            # Apply preset "prefer_stt"
            dialog.preset_combo.setCurrentIndex(dialog.preset_combo.findData("prefer_stt"))
            dialog.apply_preset_btn.click()
            # Row 1 in chronological review list is conflict (c3 at 7.5-8.5)
            conflict_cid = dialog.table.item(1, 0).data(0x0100)  # Qt.UserRole
            assert dialog.table.cellWidget(1, 4) is None
            assert dialog.table.item(1, 4).data(0x0100) == "use_stt"

            # Per-row decision delegate change
            delegate = dialog.table.itemDelegateForColumn(4)
            idx = dialog.table.model().index(1, 4)
            editor = delegate.createEditor(dialog.table, None, idx)
            try:
                delegate.setEditorData(editor, idx)
                assert editor.currentData() == "use_stt"
                editor.setCurrentIndex(editor.findData("use_ocr"))
                delegate.setModelData(editor, dialog.table.model(), idx)
            finally:
                editor.deleteLater()
            assert dialog.choices[conflict_cid] == "use_ocr"
            assert dialog.table.item(1, 4).data(0x0100) == "use_ocr"

            # Play clip seeks via gui.set_position(ms) on selected row (row 0 = 5.0s)
            dialog.table.selectRow(0)
            dialog.play_clip_btn.click()
            gui.set_position.assert_called_with(5000)

            # Custom text edit overrides selected cluster
            selected_cid = dialog.table.item(0, 0).data(0x0100)
            dialog.custom_text_edit.setText("Edited speech cue")
            dialog.apply_custom_btn.click()
            assert dialog.custom_texts[selected_cid] == "Edited speech cue"
            assert dialog.choices[selected_cid] == "custom"

            # Add screen text as Text Layers button is enabled and forwards skipped screen cues
            assert dialog.add_screen_text_layers_btn.isEnabled() is True
            with patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
                dialog.add_screen_text_layers_btn.click()
            gui.add_timed_text_layers.assert_called_once()
            forwarded_cues = gui.add_timed_text_layers.call_args.args[0]
            assert len(forwarded_cues) == 1
            assert forwarded_cues[0]["text"] == "CHAPTER 1"
            assert "1" in dialog.run_status.text()

            # Apply to transcript -> writes backup, updates segments, invalidates signatures, notifies review
            assert dialog.restore_btn.isEnabled() is False
            with patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
                dialog.apply_btn.click()

            applied_texts = [seg["text"] for seg in gui.current_segments]
            assert "Edited speech cue" in applied_texts
            assert "CHAPTER 1" not in applied_texts
            assert state.settings["translation_signature"] == ""
            assert state.settings["voice_signature"] == ""
            assert len(state.settings["hybrid_screen_text_cues"]) == 1
            assert state.settings["hybrid_screen_text_cues"][0]["text"] == "CHAPTER 1"

            backup = load_hybrid_backup(state.project_root)
            assert backup is not None
            assert backup["pre_segments"] == ocr_segments
            assert backup["pre_translated_segments"] == translated_segments
            assert backup["pre_settings"]["translation_signature"] == "tr_sig_v1"
            assert backup["pre_settings"]["voice_signature"] == "vo_sig_v1"
            gui.result_review_controller.changed.assert_called_once()

            # Restore backup -> reverts current_segments, current_translated_segments, and settings
            assert dialog.restore_btn.isEnabled() is True
            with patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
                dialog.restore_btn.click()

            assert gui.current_segments == ocr_segments
            assert gui.current_translated_segments == translated_segments
            assert state.settings["translation_signature"] == "tr_sig_v1"
            assert state.settings["voice_signature"] == "vo_sig_v1"
            assert state.settings["hybrid_screen_text_cues"] == []
            assert gui.result_review_controller.changed.call_count == 2
        finally:
            dialog.close()
            gui.close()

    def test_play_clip_plays_range_auto_stops_toggles_and_releases_on_close(self, qapp, tmp_path):
        workspace = tmp_path / "workspace"
        video_file = tmp_path / "demo.mp4"
        video_file.write_bytes(b"fake-video")
        wav = _write_synthetic_speech_wav(tmp_path / "extracted.wav")

        service = ProjectService(str(workspace))
        state = service.ensure_project(str(video_file), input_language="en", target_language="vi")
        state.set_artifact("extracted_audio", str(wav))
        service.save_project(state)

        ocr_segments = [
            {"start": 1.0, "end": 2.0, "text": "Hello world today"},
            {"start": 5.0, "end": 6.0, "text": "Hidden speech line"},
        ]
        stt_segments = [
            {"start": 1.0, "end": 2.0, "text": "Hello world today"},
        ]
        save_source_transcript(state.project_root, "ocr", ocr_segments, engine="ocr")
        save_source_transcript(state.project_root, "stt", stt_segments, engine="whisper")

        gui = _DummyHybridHost(service, state, ocr_segments, [])
        dialog = HybridTranscriptDialog(gui)
        try:
            player_state = {"playback": QMediaPlayer.PlaybackState.StoppedState}

            def _play():
                player_state["playback"] = QMediaPlayer.PlaybackState.PlayingState

            def _pause():
                player_state["playback"] = QMediaPlayer.PlaybackState.PausedState

            def _stop():
                player_state["playback"] = QMediaPlayer.PlaybackState.StoppedState

            with (
                patch.object(
                    dialog._clip_player,
                    "mediaStatus",
                    return_value=QMediaPlayer.MediaStatus.LoadedMedia,
                ),
                patch.object(
                    dialog._clip_player,
                    "playbackState",
                    side_effect=lambda: player_state["playback"],
                ),
                patch.object(dialog._clip_player, "setPosition") as mock_set_pos,
                patch.object(dialog._clip_player, "play", side_effect=_play) as mock_play,
                patch.object(dialog._clip_player, "pause", side_effect=_pause) as mock_pause,
                patch.object(dialog._clip_player, "stop", side_effect=_stop) as mock_stop,
            ):
                # 1. Clicking play_clip_btn on row 0 (5.0-6.0) seeks main window + clip player, plays, updates UI
                dialog.filter_combo.setCurrentIndex(dialog.filter_combo.findData("review"))
                dialog.table.selectRow(0)
                dialog.play_clip_btn.click()

                gui.set_position.assert_called_with(5000)
                mock_set_pos.assert_called_once_with(5000)
                mock_play.assert_called_once()
                assert dialog.play_clip_btn.text() == i18n.t("Stop clip")
                assert dialog._clip_end_ms == 6120

                # 2. Reaching _clip_end_ms auto-pauses, clears _clip_end_ms, and resets button text
                dialog._on_clip_position_changed(6120)
                assert mock_pause.call_count == 1
                assert dialog._clip_end_ms is None
                assert dialog.play_clip_btn.text() == i18n.t("Play clip")

                # 3. Clicking play_clip_btn while playing same row toggles off playback
                dialog.play_clip_btn.click()
                assert mock_play.call_count == 2
                assert dialog.play_clip_btn.text() == i18n.t("Stop clip")

                dialog.play_clip_btn.click()
                assert mock_pause.call_count == 2
                assert dialog._clip_end_ms is None
                assert dialog.play_clip_btn.text() == i18n.t("Play clip")

                # 4. Rejecting/closing the dialog calls stop() on _clip_player
                dialog.reject()
                mock_stop.assert_called_once()
        finally:
            dialog.close()
            gui.close()

    def test_video_preview_toggle_and_debounced_frame_seek(self, qapp, tmp_path):
        workspace = tmp_path / "workspace"
        video_file = tmp_path / "demo.mp4"
        video_file.write_bytes(b"fake-video")
        wav = _write_synthetic_speech_wav(tmp_path / "extracted.wav")

        service = ProjectService(str(workspace))
        state = service.ensure_project(str(video_file), input_language="en", target_language="vi")
        state.set_artifact("extracted_audio", str(wav))
        service.save_project(state)

        ocr_segments = [
            {"start": 1.0, "end": 2.0, "text": "Hello world today"},
            {"start": 5.0, "end": 6.0, "text": "Hidden speech line"},
        ]
        stt_segments = [
            {"start": 1.0, "end": 2.0, "text": "Hello world today"},
        ]
        save_source_transcript(state.project_root, "ocr", ocr_segments, engine="ocr")
        save_source_transcript(state.project_root, "stt", stt_segments, engine="whisper")

        gui = _DummyHybridHost(service, state, ocr_segments, [])
        with patch.object(QMediaPlayer, "setSource") as mock_set_source:
            dialog = HybridTranscriptDialog(gui)
            try:
                qapp.processEvents()
                # Not shown yet -> setSource must NOT be called eagerly
                mock_set_source.assert_not_called()
                assert dialog._clip_player.videoOutput() is dialog.video_widget
                assert dialog.toggle_preview_btn.isChecked() is True
                assert dialog.toggle_preview_btn.text() == i18n.t("Hide video")

                dialog.show()
                qapp.processEvents()
                assert dialog.preview_panel.isVisible() is True

                # Toggle off and back on
                dialog.toggle_preview_btn.click()
                assert dialog.preview_panel.isVisible() is False
                assert dialog.toggle_preview_btn.text() == i18n.t("Show video")

                dialog.toggle_preview_btn.click()
                assert dialog.preview_panel.isVisible() is True
                assert dialog.toggle_preview_btn.text() == i18n.t("Hide video")

                # Debounced frame seek loads source once, then seeks to midpoint (5.5s -> 5500ms) & pauses
                dialog.filter_combo.setCurrentIndex(dialog.filter_combo.findData("review"))
                dialog.table.selectRow(0)
                with (
                    patch.object(
                        dialog._clip_player,
                        "mediaStatus",
                        return_value=QMediaPlayer.MediaStatus.LoadedMedia,
                    ),
                    patch.object(dialog._clip_player, "setPosition") as mock_set_pos,
                    patch.object(dialog._clip_player, "pause") as mock_pause,
                    patch.object(dialog._clip_player, "play") as mock_play,
                ):
                    dialog._clip_source_path = str(video_file)
                    dialog._seek_preview_frame_for_selected_cluster()

                    mock_set_pos.assert_called_once_with(5500)
                    mock_pause.assert_called_once()
                    mock_play.assert_not_called()
            finally:
                dialog.close()
                gui.close()


class _OverlayStub(QObject):
    edited = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._norm = QRectF(0.0, 0.75, 1.0, 0.25)
        self._drag_mode = ""
        self._requested_visible = False
        self.scan_status = ""
        self._is_suppressed = lambda: False
        self.set_editable = MagicMock()
        self.sync_to_view = MagicMock()
        self.hide = MagicMock()
        self.raise_ = MagicMock()
        self._update_button = MagicMock()
        self._save_rect = MagicMock()
        self.update = MagicMock()


class _SttHybridHost(_DummyHybridHost):
    def __init__(self, project_service: ProjectService, state, initial_segments, translated_segments):
        super().__init__(project_service, state, initial_segments, translated_segments)
        self.toggle_ocr_overlay_visibility = MagicMock()

    def get_transcription_engine(self) -> str:
        return "whisper"


class TestOcrRegionSttAndHybridUi:
    @pytest.mark.parametrize("engine", ["whisper", "sensevoice", "capcut"])
    def test_update_ocr_overlay_keeps_button_visible_across_stt_engines(self, qapp, monkeypatch, engine):
        monkeypatch.setenv("TRANSCRIPTION_ENGINE", engine)
        host = QWidget()
        overlay = _OverlayStub(host)
        btn = QPushButton(host)
        btn.setCheckable(True)
        host.ocr_region_overlay = overlay
        host.ocr_region_btn = btn
        host._ocr_overlay_visible = False
        host._alternate_ocr_range_pending = None
        host._update_ocr_overlay = MethodType(VideoTranslatorGUI._update_ocr_overlay, host)
        host.toggle_ocr_overlay_visibility = MethodType(VideoTranslatorGUI.toggle_ocr_overlay_visibility, host)

        try:
            host.show()
            VideoTranslatorGUI._update_ocr_overlay(host)
            assert btn.isVisible() is True
            assert btn.isChecked() is False
            overlay.hide.assert_called()

            VideoTranslatorGUI.toggle_ocr_overlay_visibility(host, True)
            assert host._ocr_overlay_visible is True
            assert btn.isVisible() is True
            assert btn.isChecked() is True
            overlay.set_editable.assert_called_with(True)
            overlay.sync_to_view.assert_called()
        finally:
            qapp.processEvents()
            host._update_ocr_overlay = None
            host.toggle_ocr_overlay_visibility = None
            host.close()
            host.deleteLater()
            qapp.processEvents()

    def test_subtitle_region_controller_done_respects_ocr_overlay_visibility_in_stt_mode(self, qapp, tmp_path):
        workspace = tmp_path / "workspace"
        video_file = tmp_path / "demo.mp4"
        video_file.write_bytes(b"fake-video")

        service = ProjectService(str(workspace))
        state = service.ensure_project(str(video_file), input_language="en", target_language="vi")
        service.save_project(state)

        host = QWidget()
        host.ocr_region_overlay = _OverlayStub(host)
        host.blur_find_btn = QPushButton(host)
        host.ocr_region_btn = QPushButton(host)
        host.video_path_edit = QLineEdit(str(video_file), host)
        host.current_project_state = state
        host.project_service = service
        host.get_transcription_engine = lambda: "whisper"
        host.log = MagicMock()
        host._ocr_overlay_visible = False

        ctrl = SubtitleRegionController(host)
        try:
            ctrl.identity = _identity(host)
            assert ctrl.identity is not None

            job_hidden = _Scan(ctrl.identity, None, ctrl.overlay._norm.getRect())
            ctrl.job = job_hidden
            ctrl.done(job_hidden, (0.1, 0.8, 0.8, 0.1), "")
            assert "detected" not in ctrl.cache
            assert ctrl.overlay._norm.getRect() == (0.0, 0.75, 1.0, 0.25)

            host._ocr_overlay_visible = True
            job_visible = _Scan(ctrl.identity, None, ctrl.overlay._norm.getRect())
            ctrl.job = job_visible
            ctrl.done(job_visible, (0.1, 0.8, 0.8, 0.1), "")
            assert ctrl.cache["detected"] == [0.1, 0.8, 0.8, 0.1]
            assert ctrl.overlay._norm.getRect() == pytest.approx((0.1, 0.8, 0.8, 0.1))
            assert state.settings["subtitle_region_v1"]["detected"] == [0.1, 0.8, 0.8, 0.1]
        finally:
            ctrl.cancel()
            ctrl.deleteLater()
            host.close()
            host.deleteLater()
            qapp.processEvents()

    def test_hybrid_dialog_displays_ocr_region_status_and_opens_editor_in_stt_mode(self, qapp, tmp_path, monkeypatch):
        monkeypatch.setattr(i18n, "_current_language", "en")
        monkeypatch.delenv("OCR_SUBTITLE_RECT", raising=False)
        workspace = tmp_path / "workspace"
        video_file = tmp_path / "demo.mp4"
        video_file.write_bytes(b"fake-video")

        service = ProjectService(str(workspace))
        state = service.ensure_project(str(video_file), input_language="en", target_language="vi")
        service.save_project(state)

        stt_segments = [{"start": 1.0, "end": 2.0, "text": "Hello world"}]
        gui = _SttHybridHost(service, state, stt_segments, [])
        dialogs = []
        try:
            dialog_default = HybridTranscriptDialog(gui)
            dialogs.append(dialog_default)
            assert dialog_default.opposite_source == "ocr"
            assert dialog_default.ocr_region_status_label.text() == "OCR region: Default (bottom 25%)"

            state.set_setting("subtitle_region_v1", {"detected": [0.1, 0.8, 0.8, 0.1]})
            dialog_detected = HybridTranscriptDialog(gui)
            dialogs.append(dialog_detected)
            assert dialog_detected.ocr_region_status_label.text() == (
                "OCR region: Auto-detected (x=10%, y=80%, 80%×10%)"
            )

            state.set_setting(
                "subtitle_region_v1",
                {"manual": [0.05, 0.7, 0.9, 0.2], "detected": [0.1, 0.8, 0.8, 0.1]},
            )
            dialog_manual = HybridTranscriptDialog(gui)
            dialogs.append(dialog_manual)
            assert dialog_manual.ocr_region_status_label.text() == (
                "OCR region: Manual (x=5%, y=70%, 90%×20%)"
            )

            dialog_manual.edit_ocr_region_btn.click()
            gui.toggle_ocr_overlay_visibility.assert_called_once_with(True)
            assert dialog_manual.result() == QDialog.Rejected
        finally:
            for dlg in dialogs:
                dlg.close()
                dlg.deleteLater()
            gui.close()
            gui.deleteLater()
            qapp.processEvents()

    @pytest.mark.parametrize("engine", ["capcut", "whisper", "sensevoice"])
    def test_real_ocr_region_overlay_sync_to_view_shows_in_stt_mode_when_toggled(self, qapp, monkeypatch, engine):
        monkeypatch.setenv("TRANSCRIPTION_ENGINE", engine)
        host = QMainWindow()
        view = QWidget(host)
        view.resize(400, 300)
        host.setCentralWidget(view)
        host.resize(400, 300)
        host._ocr_overlay_visible = False
        host._alternate_ocr_range_pending = None
        host.show()
        QApplication.processEvents()

        overlay = OcrRegionOverlay()
        try:
            overlay.attach_to_view(view)

            host._ocr_overlay_visible = False
            overlay._requested_visible = False
            overlay.sync_to_view()
            assert overlay.isVisible() is False

            host._ocr_overlay_visible = True
            overlay._requested_visible = True
            overlay.sync_to_view()
            assert overlay.isVisible() is True

            host._ocr_overlay_visible = False
            host._alternate_ocr_range_pending = {"engine": "ocr"}
            overlay._requested_visible = True
            overlay.sync_to_view()
            assert overlay.isVisible() is True
        finally:
            overlay.hide()
            overlay.close()
            overlay.deleteLater()
            host.close()
            host.deleteLater()
            QApplication.processEvents()

    def test_real_ocr_region_overlay_resolves_main_window_after_card_reparenting(self, qapp):
        prev_engine = os.environ.get("TRANSCRIPTION_ENGINE")
        card = QFrame()
        card.setObjectName("statusCard")
        view = QWidget(card)
        view.resize(400, 300)
        overlay = OcrRegionOverlay()
        host = None
        try:
            overlay.attach_to_view(view)
            assert overlay._main_window is card

            host = QMainWindow()
            card.setParent(host)
            host.setCentralWidget(card)
            host.resize(500, 400)
            host.show()
            QApplication.processEvents()

            os.environ["TRANSCRIPTION_ENGINE"] = "capcut"
            host._ocr_overlay_visible = True
            overlay._requested_visible = True
            overlay.sync_to_view()

            assert overlay._main_window is host
            assert overlay.isVisible() is True
        finally:
            if prev_engine is None:
                os.environ.pop("TRANSCRIPTION_ENGINE", None)
            else:
                os.environ["TRANSCRIPTION_ENGINE"] = prev_engine
            overlay.hide()
            overlay.close()
            overlay.deleteLater()
            if host is not None:
                host.close()
                host.deleteLater()
            else:
                card.close()
                card.deleteLater()
            QApplication.processEvents()
