import csv
import io
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.services.script_export import (
    build_bilingual_script_rows,
    format_bilingual_script,
    resolve_script_export_path,
)


class ScriptExportTests(unittest.TestCase):
    def setUp(self):
        self.src = [
            {"start": 0.0, "end": 2.5, "text": "Hello\nworld", "speaker": "SPEAKER_00"},
            {"start": 3.0, "end": 5.0, "text": "Pipe | text", "speaker_name": "Lan"},
        ]
        self.dst = [
            {"start": 0.0, "end": 2.5, "text": "Xin chào thế giới", "speaker": "SPEAKER_00"},
            {"start": 3.0, "end": 5.0, "text": "Chữ | gạch", "speaker": "SPEAKER_01"},
        ]
        self.speakers = {"SPEAKER_00": "Minh", "SPEAKER_01": "Hoài"}

    def test_build_rows_resolves_speaker_priority(self):
        rows = build_bilingual_script_rows(self.src, self.dst, self.speakers)
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["speaker"], "Minh")
        self.assertEqual(rows[0]["source"], "Hello world")
        self.assertEqual(rows[0]["translation"], "Xin chào thế giới")
        self.assertEqual(rows[0]["start"], "00:00:00")
        self.assertEqual(rows[0]["end"], "00:00:02")
        # Explicit speaker_name on source falls back when destination only has speaker id?
        # _resolve_speaker checks dst speaker_name, then dst speaker id -> mapped name.
        self.assertEqual(rows[1]["speaker"], "Hoài")

    def test_format_csv_has_utf8_bom_and_columns(self):
        out = format_bilingual_script(self.src, self.dst, fmt="csv", speaker_names=self.speakers)
        self.assertTrue(out.startswith("\ufeff"))
        reader = list(csv.reader(io.StringIO(out.lstrip("\ufeff"))))
        self.assertEqual(reader[0], ["#", "Start", "End", "Speaker", "Source", "Translation"])
        self.assertEqual(reader[1][3], "Minh")
        self.assertEqual(reader[1][4], "Hello world")
        self.assertEqual(reader[1][5], "Xin chào thế giới")

    def test_format_txt_and_markdown_escape_pipes(self):
        txt = format_bilingual_script(self.src, self.dst, fmt="txt", speaker_names=self.speakers)
        self.assertIn("[00:00:00 - 00:00:02] Minh:", txt)
        self.assertIn("Gốc: Hello world", txt)
        self.assertIn("Dịch: Xin chào thế giới", txt)

        md = format_bilingual_script(self.src, self.dst, fmt="md", speaker_names=self.speakers)
        self.assertIn("| # | Time | Speaker | Source | Translation |", md)
        self.assertIn("Pipe \\| text", md)
        self.assertIn("Chữ \\| gạch", md)

    def test_empty_inputs_return_safe_output(self):
        self.assertEqual(build_bilingual_script_rows([], []), [])
        self.assertEqual(format_bilingual_script([], [], fmt="txt"), "")
        self.assertTrue(format_bilingual_script([], [], fmt="csv").startswith("\ufeff"))

    def test_export_path_appends_extension_from_selected_filter(self):
        self.assertEqual(resolve_script_export_path("script", "CSV Table (*.csv)"), ("script.csv", "csv"))
        self.assertEqual(resolve_script_export_path("script", "Markdown Table (*.md)"), ("script.md", "md"))
        self.assertEqual(resolve_script_export_path("script", "Text Script (*.txt)"), ("script.txt", "txt"))
        # Explicit supported extension wins even when the filter says otherwise.
        self.assertEqual(resolve_script_export_path("script.md", "CSV Table (*.csv)"), ("script.md", "md"))
        self.assertEqual(resolve_script_export_path("", "anything"), ("", "txt"))


if __name__ == "__main__":
    unittest.main()
