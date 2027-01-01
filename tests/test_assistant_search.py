"""Tests for offline BM25 CapCap Assistant search and compact catalog export."""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
for directory in (ROOT, ROOT / "app", ROOT / "ui", ROOT / "tests"):
    if str(directory) not in sys.path:
        sys.path.insert(0, str(directory))

from services.usage_telemetry import APP_VERSION
from ui.help.assistant_search import search_help_ids
from ui.help.catalog import HELP_CATALOG, HELP_SCENARIOS

VALID_IDS = set(HELP_CATALOG) | set(HELP_SCENARIOS)


class AssistantSearchTests(unittest.TestCase):
    def test_mixed_query_retrieves_character_and_speaker_help(self):
        ids = search_help_ids("set nhieu voice cho speaker")
        self.assertIn("editor.tab_characters", ids)
        self.assertIn("character_editor.dialog", ids)
        self.assertEqual(ids, search_help_ids("set nhiều voice cho speaker"))

    def test_voice_assignment_prioritizes_character_dialog_and_tab(self):
        queries = (
            "Set nhieu voice cho speaker",
            "set nhiều voice cho speaker",
            "mỗi nhân vật một giọng",
            "moi nhan vat mot giong",
            "how to use different voices per speaker",
            "different voices for each speaker",
            "gán giọng cho từng nhân vật",
            "mỗi người nói một giọng",
            "gán nhiều giọng cho người nói",
        )
        for question in queries:
            top3 = search_help_ids(question, limit=3)
            self.assertIn(
                "character_editor.dialog",
                top3,
                f"character_editor.dialog not in top 3 for {question!r}: {top3}",
            )
            self.assertIn(
                "editor.tab_characters",
                top3,
                f"editor.tab_characters not in top 3 for {question!r}: {top3}",
            )

    def test_bilingual_topics(self):
        ocr_ids = search_help_ids("ocr")
        self.assertIn("scenario.stt_inaccurate_ocr", ocr_ids)
        self.assertIn("scenario.hybrid_ocr_stt", ocr_ids)

        blur_ids = search_help_ids("blur")
        self.assertIn("editor.preview_tools", blur_ids)
        self.assertIn("scenario.blur_follow_subtitles", blur_ids)

        subtitle_ids = search_help_ids("subtitle")
        self.assertIn("editor.tab_language", subtitle_ids)
        self.assertIn("scenario.bilingual_subtitles", subtitle_ids)

        export_ids = search_help_ids("export")
        self.assertIn("editor.export", export_ids)

        self.assertIn("scenario.export_capcut_draft", search_help_ids("capcut"))
        self.assertIn("scenario.tts_loudness_lufs_ducking", search_help_ids("lufs"))
        self.assertIn("scenario.remove_original_voice", search_help_ids("xóa giọng gốc"))

    def test_new_pip_ai_provider_and_live_progress_topics(self):
        pip_queries = (
            "xóa phông xanh",
            "xoa phong xanh",
            "pip video overlay",
        )
        for question in pip_queries:
            self.assertIn(
                "scenario.pip_video_overlay_chroma_key",
                search_help_ids(question),
                f"PiP/Chroma Key scenario missing for {question!r}",
            )

        ai_queries = (
            "grok openrouter",
            "tách riêng ai phân tích",
            "tach rieng ai phan tich",
            "local ai",
        )
        for question in ai_queries:
            self.assertIn(
                "scenario.ai_providers_and_analysis_split",
                search_help_ids(question),
                f"Analysis provider scenario missing for {question!r}",
            )

        progress_queries = (
            "cảnh báo ổ đĩa",
            "canh bao o dia",
            "nvenc qsv amf",
            "shift kéo",
            "shift keo",
        )
        for question in progress_queries:
            self.assertIn(
                "scenario.timeline_gestures_and_live_progress",
                search_help_ids(question),
                f"Timeline gestures/live progress scenario missing for {question!r}",
            )

        for with_marks, without_marks in (
            ("xóa phông xanh", "xoa phong xanh"),
            ("tách riêng ai phân tích", "tach rieng ai phan tich"),
            ("cảnh báo ổ đĩa", "canh bao o dia"),
            ("shift kéo", "shift keo"),
        ):
            self.assertEqual(
                search_help_ids(with_marks),
                search_help_ids(without_marks),
                f"diacritic mismatch for {with_marks!r}",
            )

    def test_diacritics_do_not_change_results(self):
        pairs = [
            ("blur", "blur"),
            ("phụ đề", "phu de"),
            ("xuất video", "xuat video"),
            ("xưng hô", "xung ho"),
            ("giọng đọc", "giong doc"),
            ("làm mờ", "lam mo"),
            ("cài đặt", "cai dat"),
            ("set nhiều voice cho speaker", "set nhieu voice cho speaker"),
        ]
        for with_marks, without_marks in pairs:
            self.assertEqual(
                search_help_ids(with_marks),
                search_help_ids(without_marks),
                f"diacritic mismatch for {with_marks!r}",
            )

        xung_ho_ids = search_help_ids("xưng hô")
        self.assertIn("editor.tab_characters", xung_ho_ids)
        self.assertIn("context_review.dialog", xung_ho_ids)

    def test_stopwords_and_empty_queries(self):
        ids = search_help_ids("làm thế nào để xuất video")
        self.assertIn("editor.export", ids)
        self.assertEqual(ids, search_help_ids("làm thế nào để xuat video"))

        self.assertEqual(search_help_ids("làm thế nào"), [])
        self.assertEqual(search_help_ids("   "), [])
        self.assertEqual(search_help_ids(""), [])
        self.assertEqual(search_help_ids(None), [])
        self.assertEqual(search_help_ids("zzzzqqqxxyy"), [])

    def test_limit_validation_and_stable_ids(self):
        self.assertEqual(search_help_ids("export", limit=0), [])
        self.assertEqual(search_help_ids("export", limit=-3), [])

        limited = search_help_ids("blur", limit=3)
        self.assertLessEqual(len(limited), 3)
        self.assertEqual(len(limited), len(set(limited)))

        for question in (
            "set nhieu voice cho speaker",
            "ocr",
            "blur",
            "subtitle",
            "export",
            "phụ đề",
            "xưng hô",
            "capcut",
            "lufs",
        ):
            ids = search_help_ids(question)
            self.assertEqual(len(ids), len(set(ids)))
            self.assertLessEqual(len(ids), 5)
            self.assertTrue(ids, f"expected results for {question!r}")
            for help_id in ids:
                self.assertIn(help_id, VALID_IDS)
            self.assertEqual(ids, search_help_ids(question))

        self.assertEqual(
            search_help_ids("export", lang="vi"),
            search_help_ids("export", lang="en"),
        )

    def test_search_is_fast_enough_for_interactive_use(self):
        search_help_ids("warm up the offline BM25 index")
        started = time.perf_counter()
        for _ in range(100):
            search_help_ids("set nhieu voice cho speaker")
        elapsed = time.perf_counter() - started
        self.assertLess(elapsed, 3.0, f"100 searches took {elapsed:.3f}s")


class AssistantCatalogExportTests(unittest.TestCase):
    def test_cli_export_schema_determinism_and_catalog_coverage(self):
        script = ROOT / "scripts" / "export_assistant_catalog.py"
        env = dict(os.environ)
        env["PYTHONIOENCODING"] = "utf-8"
        with tempfile.TemporaryDirectory() as tmp:
            out1 = Path(tmp) / "nested" / "catalog_1.json"
            out2 = Path(tmp) / "catalog_2.json"
            for output in (out1, out2):
                proc = subprocess.run(
                    [sys.executable, str(script), "--output", str(output)],
                    cwd=str(ROOT),
                    env=env,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    timeout=60,
                )
                self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
                self.assertTrue(output.is_file())
            self.assertEqual(out1.read_bytes(), out2.read_bytes())

            raw = out1.read_bytes()
            self.assertTrue(raw.endswith(b"\n"))
            payload = json.loads(raw.decode("utf-8"))
            self.assertEqual(set(payload), {"version", "entries"})
            self.assertEqual(payload["version"], APP_VERSION)

            entries = payload["entries"]
            expected_ids = set(HELP_CATALOG) | set(HELP_SCENARIOS)
            self.assertEqual(set(entries), expected_ids)
            self.assertEqual(len(entries), len(HELP_CATALOG) + len(HELP_SCENARIOS))
            self.assertIn("editor.export", entries)
            self.assertIn("scenario.export_capcut_draft", entries)

            for help_id, item in entries.items():
                self.assertEqual(set(item), {"vi", "en", "locate_ids"}, help_id)
                self.assertIsInstance(item["vi"], str)
                self.assertIsInstance(item["en"], str)
                self.assertTrue(item["vi"].strip(), help_id)
                self.assertTrue(item["en"].strip(), help_id)
                self.assertIsInstance(item["locate_ids"], list)
                self.assertTrue(all(isinstance(value, str) for value in item["locate_ids"]), help_id)

            self.assertEqual(
                entries["editor.export"]["locate_ids"],
                list(HELP_CATALOG["editor.export"].locate_ids),
            )
            self.assertEqual(
                entries["scenario.export_capcut_draft"]["locate_ids"],
                list(HELP_SCENARIOS["scenario.export_capcut_draft"].locate_ids),
            )
            self.assertIn(HELP_CATALOG["editor.export"].vi.title, entries["editor.export"]["vi"])
            self.assertIn(
                HELP_SCENARIOS["scenario.export_capcut_draft"].en.title,
                entries["scenario.export_capcut_draft"]["en"],
            )

            character_vi = entries["character_editor.dialog"]["vi"]
            character_en = entries["character_editor.dialog"]["en"]
            for phrase in (
                "transcript",
                "Nhận diện người nói",
                "Phân tích",
                "Duyệt & chỉnh sửa",
                "Hồ sơ nhân vật",
                "Engine",
                "Loại giọng",
                "Giọng đọc",
                "Lưu",
                "tạo lại giọng",
            ):
                self.assertIn(phrase, character_vi)
            for phrase in (
                "transcript",
                "Speaker detection",
                "Analyze",
                "Review & edit",
                "Character profile",
                "Engine",
                "Voice type",
                "Voice",
                "Save",
                "regenerate",
            ):
                self.assertIn(phrase, character_en)
            self.assertNotIn(
                "Gán giọng riêng cho từng nhân vật/người nói",
                entries["editor.tab_characters"]["vi"],
            )
            self.assertNotIn(
                "Assign a different voice to each character/speaker",
                entries["editor.tab_characters"]["en"],
            )


if __name__ == "__main__":
    unittest.main()
