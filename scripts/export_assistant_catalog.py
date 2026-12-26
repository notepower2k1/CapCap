"""Export a compact, versioned assistant help catalog from the official catalog.

The exported JSON has the deterministic schema::

    {
      "version": "<APP_VERSION>",
      "entries": {
        "<stable_id>": {
          "vi": "<compact Vietnamese text>",
          "en": "<compact English text>",
          "locate_ids": ["..."]
        }
      }
    }

Only built-in help copy is exported: no user settings, project data, paths,
logs, or secrets are read or written.  Both help entries and troubleshooting
scenarios are included under stable IDs.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
for _directory in (ROOT, ROOT / "app", ROOT / "ui"):
    if str(_directory) not in sys.path:
        sys.path.insert(0, str(_directory))

from services.usage_telemetry import APP_VERSION
from ui.help.catalog import HELP_CATALOG, HELP_SCENARIOS

# Assistant-only extra guidance appended to the export, never to catalog.py.
# Keep it concise and verified against ui/widgets/character_editor.py and
# ui/controllers/character_controller.py.
_ASSISTANT_ENTRY_GUIDANCE: dict[str, dict[str, str]] = {
    "character_editor.dialog": {
        "vi": (
            "Gán giọng riêng cho từng nhân vật/người nói: tạo hoặc nhập transcript trước; "
            "nếu cần hãy tích Nhận diện người nói rồi bấm Phân tích (hoặc bấm Nhận diện người nói lại trong trình chỉnh sửa) để tách người nói. "
            "Mở Duyệt & chỉnh sửa, chọn từng nhân vật ở danh sách bên trái (chuyển hoặc gộp câu thoại sang đúng nhân vật nếu cần) và rà soát bảng câu thoại. "
            "Ở tab Hồ sơ nhân vật, với mỗi nhân vật chọn Engine (ví dụ Piper, VieNeu, OmniVoice, CapCut, ElevenLabs), Loại giọng (Nam/Nữ) rồi chọn Giọng đọc phù hợp (hoặc Dùng giọng mặc định). "
            "Bấm Lưu; các câu liên quan được đánh dấu cần dịch lại hoặc tạo lại giọng. "
            "Sau đó tạo lại giọng đọc (TTS/voiceover) nếu cần, hoặc bấm Lưu & dịch lại và chọn tất cả/câu đã chọn khi cần dịch lại."
        ),
        "en": (
            "Assign a different voice to each character/speaker: create or import the transcript first; "
            "if needed, check Speaker detection and click Analyze (or click Detect speakers again in the editor) to detect speakers. "
            "Open Review & edit, select each character in the left list (move or merge dialogue cues to the correct character if needed), and review the cue table. "
            "On the Character profile tab, for each character choose Engine (for example Piper, VieNeu, OmniVoice, CapCut, or ElevenLabs), Voice type (Male/Female), then a suitable Voice (or Use default voice). "
            "Click Save; affected cues are flagged for translation or voice regeneration. "
            "Then regenerate the TTS voiceover as applicable, or use Save & translate again and choose All subtitles/Selected dialogue when re-translation is needed."
        ),
    },
}


def _compact(*parts: object) -> str:
    cleaned: list[str] = []
    for part in parts:
        text = " ".join(str(part or "").split()).strip()
        if text:
            cleaned.append(text)
    return " ".join(cleaned)


def _entry_copy(copy, keywords: tuple[str, ...], guidance: str = "") -> str:
    return _compact(
        copy.title,
        copy.location,
        copy.role,
        copy.when_to_use,
        *copy.steps,
        *copy.notes,
        *keywords,
        guidance,
    )


def _scenario_copy(copy, keywords: tuple[str, ...]) -> str:
    return _compact(
        copy.title,
        copy.symptom,
        *copy.solutions,
        *copy.notes,
        *keywords,
    )


def build_payload() -> dict:
    """Build the deterministic export payload from the official catalog."""
    entries: dict[str, dict[str, object]] = {}
    for entry_id, entry in HELP_CATALOG.items():
        guidance = _ASSISTANT_ENTRY_GUIDANCE.get(entry_id, {})
        entries[entry_id] = {
            "vi": _entry_copy(entry.vi, entry.keywords_vi, guidance.get("vi", "")),
            "en": _entry_copy(entry.en, entry.keywords_en, guidance.get("en", "")),
            "locate_ids": list(entry.locate_ids),
        }
    for scenario_id, scenario in HELP_SCENARIOS.items():
        if scenario_id in entries:
            raise ValueError(f"Duplicate assistant catalog ID: {scenario_id}")
        entries[scenario_id] = {
            "vi": _scenario_copy(scenario.vi, scenario.keywords_vi),
            "en": _scenario_copy(scenario.en, scenario.keywords_en),
            "locate_ids": list(scenario.locate_ids),
        }
    ordered_entries = {entry_id: entries[entry_id] for entry_id in sorted(entries)}
    return {"version": APP_VERSION, "entries": ordered_entries}


def export_catalog(output_path: str | Path) -> Path:
    """Write the compact catalog JSON to *output_path* and return the path."""
    output = Path(output_path)
    output.parent.mkdir(parents=True, exist_ok=True)
    payload = build_payload()
    text = json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    output.write_text(text, encoding="utf-8", newline="\n")
    return output


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Export the offline CapCap Assistant help catalog JSON."
    )
    parser.add_argument("--output", required=True, help="Destination JSON file path.")
    args = parser.parse_args(argv)
    output = export_catalog(args.output)
    payload = build_payload()
    print(
        f"Exported {len(payload['entries'])} entries "
        f"(version {payload['version']}) to {output}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
