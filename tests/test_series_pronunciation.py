"""Unit tests for Series Pronunciation Dictionary across all TTS engines."""
from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

ROOT = Path(__file__).resolve().parents[1]
APP_DIR = ROOT / "app"
for directory in (str(ROOT), str(APP_DIR)):
    if directory not in sys.path:
        sys.path.insert(0, directory)

import tts_processor
from services.project_service import ProjectService
from services.series_memory import SeriesMemoryStore, resolve_project_pronunciation_dictionary
from workflows.voice_workflow import VoiceWorkflow


def test_merge_normalizer_dictionaries_inheritance_override_and_fingerprint():
    series_dict = {
        "acronyms": [
            {"acronym": "CEO", "transliteration": "xi i ô"},
            {"acronym": "AI", "transliteration": "ây ai"},
        ],
        "non_vietnamese_words": [
            {"word": "Tokyo", "vietnamese_pronunciation": "Tô ki ô"},
            {"word": "Minato", "vietnamese_pronunciation": "Mi na tô"},
        ],
    }
    project_dict = {
        "acronyms": [
            {"acronym": "ai", "transliteration": "trí tuệ nhân tạo"},
            {"acronym": "VIP", "transliteration": "víp"},
        ],
        "non_vietnamese_words": [
            {"word": "tokyo", "vietnamese_pronunciation": "Tô ky ô"},
        ],
    }

    merged = tts_processor.merge_normalizer_dictionaries(series_dict, project_dict)
    assert merged == {
        "acronyms": [
            {"key": "ai", "value": "trí tuệ nhân tạo"},
            {"key": "ceo", "value": "xi i ô"},
            {"key": "vip", "value": "víp"},
        ],
        "non_vietnamese_words": [
            {"key": "tokyo", "value": "Tô ky ô"},
            {"key": "minato", "value": "Mi na tô"},
        ],
    }

    reordered_project = {
        "acronyms": list(reversed(project_dict["acronyms"])),
        "non_vietnamese_words": project_dict["non_vietnamese_words"],
    }
    merged_reordered = tts_processor.merge_normalizer_dictionaries(series_dict, reordered_project)
    assert tts_processor.normalizer_dictionary_fingerprint(merged) == (
        tts_processor.normalizer_dictionary_fingerprint(merged_reordered)
    )


def test_apply_pronunciation_dictionary_boundaries_longest_single_pass_and_cjk():
    dictionary = {
        "acronyms": [
            {"acronym": "AI", "transliteration": "ây ai"},
            {"acronym": "AI Core", "transliteration": "lõi thông minh"},
            {"acronym": "ây", "transliteration": "SHOULD_NOT_CASCADE"},
        ],
        "non_vietnamese_words": [
            {"word": "陈平安", "pronunciation": "Trần Bình An"},
            {"word": "C++", "pronunciation": "xi cộng cộng"},
            {"word": "T-Rex", "pronunciation": "ti rếch"},
        ],
    }

    # Word boundary prevents "ai" from corrupting "hai" and "bài"
    text = "Có hai bài về ai, AI Core, AI, 陈平安, C++, và t-rex!"
    result = tts_processor.apply_pronunciation_dictionary(text, dictionary)
    assert result == "Có hai bài về ây ai, lõi thông minh, ây ai, Trần Bình An, xi cộng cộng, và ti rếch!"

    # Empty / whitespace and empty dictionary edge cases
    assert tts_processor.apply_pronunciation_dictionary("   \n  ", dictionary) == ""
    assert tts_processor.apply_pronunciation_dictionary("Xin chào hai bài", None) == "Xin chào hai bài"


@pytest.mark.parametrize(
    ("provider", "language"),
    [
        ("edge", "vi"),
        ("capcut", "vi"),
        ("elevenlabs", "vi"),
        ("omnivoice", "vi"),
        ("vieneu", "vi"),
        ("piper", "en"),
    ],
)
def test_normalize_text_for_tts_across_non_vi_piper_and_other_providers(provider, language):
    dictionary = {
        "acronyms": [{"acronym": "NASA", "transliteration": "na xa"}],
        "non_vietnamese_words": [{"word": "Apollo", "pronunciation": "A pô lô"}],
    }
    normalized = tts_processor.normalize_text_for_tts(
        "NASA phóng\nApollo",
        provider=provider,
        language=language,
        normalizer_dictionary=dictionary,
    )
    assert normalized == "na xa phóng A pô lô"


def test_normalize_text_for_tts_keeps_vietnamese_piper_path():
    fake_normalizer = MagicMock()
    fake_normalizer.normalize.return_value = "na xa phóng tàu"
    dictionary = {"acronyms": [{"acronym": "NASA", "transliteration": "na xa"}]}
    with patch.object(tts_processor, "_get_vietnamese_normalizer", return_value=fake_normalizer) as get_norm:
        out = tts_processor.normalize_text_for_tts(
            "NASA phóng tàu",
            provider="piper",
            language="vi",
            normalizer_dictionary=dictionary,
        )
    get_norm.assert_called_once_with(dictionary)
    fake_normalizer.normalize.assert_called_once_with("NASA phóng tàu")
    assert out == "na xa phóng tàu"


def test_synthesize_text_to_wav_passes_substituted_text_to_all_engines(tmp_path):
    dictionary = {
        "acronyms": [{"acronym": "AI", "transliteration": "ây ai"}],
        "non_vietnamese_words": [{"word": "OpenAI", "pronunciation": "Ô pừn ây ai"}],
    }
    original_text = "OpenAI phát triển AI và hai bài hát"
    expected_spoken = "Ô pừn ây ai phát triển ây ai và hai bài hát"
    wav_path = str(tmp_path / "out.wav")

    # 1. Edge (catalog path)
    fake_catalog = {
        "voices": [
            {
                "id": "vi-VN-HoaiMyNeural",
                "name": "HoaiMy",
                "provider": "edge",
                "provider_voice": "vi-VN-HoaiMyNeural",
                "language": "vi",
            }
        ]
    }
    with patch.object(tts_processor, "edge_tts_to_wav", return_value=wav_path) as mock_edge, \
         patch.object(tts_processor, "_append_local_piper_manifest_voices", return_value=fake_catalog), \
         patch("builtins.open", MagicMock()), \
         patch("tts_processor.json.load", return_value=fake_catalog):
        tts_processor.synthesize_text_to_wav_16k_mono(
            text=original_text,
            wav_path=wav_path,
            voice="vi-VN-HoaiMyNeural",
            normalizer_dictionary=dictionary,
        )
    assert mock_edge.call_args.kwargs["text"] == expected_spoken

    # 2. CapCut (fast path)
    mock_capcut = MagicMock(return_value=wav_path)
    fake_capcut_mod = SimpleNamespace(synthesize_capcut_tts_wav_16k_mono=mock_capcut)
    with patch.dict(sys.modules, {"capcut": fake_capcut_mod, "app.capcut": fake_capcut_mod}):
        tts_processor.synthesize_text_to_wav_16k_mono(
            text=original_text,
            wav_path=wav_path,
            voice="capcut:vi_female",
            normalizer_dictionary=dictionary,
        )
    assert mock_capcut.call_args.kwargs["text"] == expected_spoken

    # 3. ElevenLabs (fast path)
    mock_eleven = MagicMock(return_value=wav_path)
    fake_eleven_mod = SimpleNamespace(synthesize_elevenlabs_tts_wav_16k_mono=mock_eleven)
    with patch.dict(
        sys.modules,
        {"engines.elevenlabs_tts": fake_eleven_mod, "app.engines.elevenlabs_tts": fake_eleven_mod},
    ), patch("os.getenv", side_effect=lambda k, d="": "key" if k == "ELEVENLABS_API_KEY" else d):
        tts_processor.synthesize_text_to_wav_16k_mono(
            text=original_text,
            wav_path=wav_path,
            voice="elevenlabs:voice_1",
            normalizer_dictionary=dictionary,
        )
    assert mock_eleven.call_args.kwargs["text"] == expected_spoken

    # 4. OmniVoice (fast path)
    mock_omni = MagicMock(return_value=wav_path)
    fake_omni_mod = SimpleNamespace(synthesize_omnivoice_wav_16k_mono=mock_omni)
    with patch.dict(sys.modules, {"engines.omnivoice_tts": fake_omni_mod}):
        tts_processor.synthesize_text_to_wav_16k_mono(
            text=original_text,
            wav_path=wav_path,
            voice="omnivoice:clone_1",
            normalizer_dictionary=dictionary,
        )
    assert mock_omni.call_args.kwargs["text"] == expected_spoken

    # 5. VieNeu (fast path)
    mock_vieneu = MagicMock(return_value=wav_path)
    fake_vieneu_mod = SimpleNamespace(vieneu_synthesize_wav_16k_mono=mock_vieneu)
    with patch.dict(sys.modules, {"vieneu_tts": fake_vieneu_mod}):
        tts_processor.synthesize_text_to_wav_16k_mono(
            text=original_text,
            wav_path=wav_path,
            voice="vieneu:binh",
            normalizer_dictionary=dictionary,
        )
    assert mock_vieneu.call_args.kwargs["text"] == expected_spoken

    # Caller's text string remains unchanged
    assert original_text == "OpenAI phát triển AI và hai bài hát"


def test_series_memory_pronunciation_dictionary_validation_and_backcompat(tmp_path):
    store = SeriesMemoryStore(tmp_path)
    series = store.create("Tu Tiên", "vi")

    # Old series without pronunciation_dictionary stays valid
    loaded = store.load(series["id"])
    assert "pronunciation_dictionary" not in loaded

    # Valid pronunciation_dictionary saves and reloads
    series["pronunciation_dictionary"] = {
        "acronyms": [{"acronym": "NPC", "transliteration": "en pi xi"}],
        "non_vietnamese_words": [{"word": "Hàn Lập", "pronunciation": "Hàn Lập"}],
    }
    saved = store.save(series, expected_revision=series["revision"])
    reloaded = store.load(saved["id"])
    assert reloaded["pronunciation_dictionary"] == series["pronunciation_dictionary"]

    # Reject invalid structures
    invalid_variants = [
        ["not-a-dict"],
        {"acronyms": "not-a-list"},
        {"acronyms": ["not-a-dict"]},
        {"acronyms": [{"acronym": "", "transliteration": "x"}]},
        {"acronyms": [{"acronym": "AI", "transliteration": "   "}]},
        {"non_vietnamese_words": [{"word": 123, "pronunciation": "x"}]},
    ]
    for bad in invalid_variants:
        candidate = dict(reloaded)
        candidate["pronunciation_dictionary"] = bad
        with pytest.raises(ValueError, match="Invalid series pronunciation dictionary"):
            store.save(candidate, expected_revision=reloaded["revision"])


def test_resolve_project_pronunciation_dictionary_binding_and_workspace_fallback(tmp_path):
    store = SeriesMemoryStore(tmp_path)
    series = store.create("Series A", "vi")
    series["pronunciation_dictionary"] = {
        "acronyms": [
            {"acronym": "AI", "transliteration": "ây ai"},
            {"acronym": "CEO", "transliteration": "xi i ô"},
        ],
        "non_vietnamese_words": [
            {"word": "Tokyo", "pronunciation": "Tô ki ô"},
        ],
    }
    series = store.save(series, expected_revision=series["revision"])

    service = ProjectService(str(tmp_path))
    state = service.ensure_project(str(tmp_path / "ep1.mp4"))
    state.set_setting(
        "normalizer_dictionary",
        {
            "acronyms": [{"acronym": "AI", "transliteration": "trí tuệ nhân tạo"}],
            "non_vietnamese_words": [{"word": "Osaka", "pronunciation": "Ô xa ka"}],
        },
    )

    # 1. Via series_memory_binding in state.settings
    state.set_setting("series_memory_binding", {"series_id": series["id"], "speaker_map": {}})
    merged, name = resolve_project_pronunciation_dictionary(str(tmp_path), state)
    assert name == "Series A"
    assert merged["acronyms"] == [
        {"key": "ai", "value": "trí tuệ nhân tạo"},
        {"key": "ceo", "value": "xi i ô"},
    ]
    assert merged["non_vietnamese_words"] == [
        {"key": "osaka", "value": "Ô xa ka"},
        {"key": "tokyo", "value": "Tô ki ô"},
    ]

    # VoiceWorkflow._normalizer_dictionary_from_state uses resolved merged dictionary
    assert VoiceWorkflow._normalizer_dictionary_from_state(state) == merged

    # 2. Via analysis/character_workspace.json fallback when binding is absent
    state.set_setting("series_memory_binding", {})
    ws_path = Path(state.project_root) / "analysis" / "character_workspace.json"
    ws_path.parent.mkdir(parents=True, exist_ok=True)
    ws_path.write_text(
        json.dumps({"series_memory": {"id": series["id"], "name": "Series A"}}),
        encoding="utf-8",
    )
    merged_ws, name_ws = resolve_project_pronunciation_dictionary(str(tmp_path), state)
    assert name_ws == "Series A"
    assert merged_ws == merged
