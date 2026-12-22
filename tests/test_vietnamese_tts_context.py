"""Contextual numbers must change speech without changing subtitle content."""
import hashlib
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT/"app")]
import tts_processor as tts
from vietnamese_tts_context import contextual_text, cache_tag
from app.utils.voice_preview_utils import segment_cache_key
from services.project_service import ProjectService


@pytest.mark.parametrize("source,expected", [
    ("Trẻ từ 6-12 tuổi.", "trẻ từ sáu đến mười hai tuổi."),
    ("Trẻ 6–12 tuổi.", "trẻ sáu đến mười hai tuổi."),
    ("37,5°C", "ba mươi bảy phẩy năm độ xê"),
    ("-5°C", "âm năm độ xê"),
    ("12,05 km", "mười hai phẩy không năm ki lô mét"),
    ("12.5 km", "mười hai phẩy năm ki lô mét"),
    ("1.250 km", "một nghìn hai trăm năm mươi ki lô mét"),
    ("1.250.000 kg", "một triệu hai trăm năm mươi nghìn ki lô gam"),
    ("5-10 cm", "năm đến mười xen ti mét"),
    ("50 ml", "năm mươi mi li lít"),
    ("14h30.", "mười bốn giờ ba mươi phút."),
    ("8h.", "tám giờ."),
    ("ngày 13/12/2026.", "ngày mười ba tháng mười hai năm hai nghìn không trăm hai mươi sáu."),
    ("13/12/2026", "ngày mười ba tháng mười hai năm hai nghìn không trăm hai mươi sáu"),
    ("80 km/h", "tám mươi ki lô mét trên giờ"),
    ("50 m²", "năm mươi mét vuông"),
    ("10 m³", "mười mét khối"),
    ("15%", "mười lăm phần trăm"),
    ("10-20%", "mười đến hai mươi phần trăm"),
    ("50.000 VNĐ", "năm mươi nghìn đồng"),
    ("50,000 VND", "năm mươi nghìn đồng"),
    ("50.000 vnđ", "năm mươi nghìn đồng"),
    ("20 đ", "hai mươi đồng"),
    ("50,5 USD", "năm mươi phẩy năm đô la mỹ"),
    ("100 USD", "một trăm đô la mỹ"),
    ("100 usd", "một trăm đô la mỹ"),
    ("1,250.50 USD", "một nghìn hai trăm năm mươi phẩy năm không đô la mỹ"),
    ("1.250,50 USD", "một nghìn hai trăm năm mươi phẩy năm không đô la mỹ"),
    ("$25", "hai mươi lăm đô la mỹ"),
    ("$1,250.50", "một nghìn hai trăm năm mươi phẩy năm không đô la mỹ"),
    ("25$", "hai mươi lăm đô la mỹ"),
    ("1,250.50$", "một nghìn hai trăm năm mươi phẩy năm không đô la mỹ"),
    ("14:30", "mười bốn giờ ba mươi phút"),
    ("TP.HCM", "thành phố hồ chí minh"),
    ("UBND", "ủy ban nhân dân"),
    ("CCCD", "căn cước công dân"),
    ("SĐT", "số điện thoại"),
    ("PGS.TS", "phó giáo sư tiến sĩ"),
    ("ThS.", "thạc sĩ"),
    ("TS.", "tiến sĩ"),
])
def test_numeric_speech(source, expected):
    assert tts.normalize_text_for_tts(source) == expected


@pytest.mark.parametrize("text", [
    "AB123", "SDK12km", "RAM16GB", "CapCap", "NASA", "0901234567",
    "9.3.0", "16:9", "13/2/80", "31/02/2026", "99h99", "200-300 tuổi",
    "CPU GPU API", "Lâm Phong và Tiểu Vũ", "12mmol", "12MB", "12 m/s",
])
def test_ambiguous_codes_names_and_invalid_dates_are_left_to_existing_rules(text):
    assert contextual_text(text) == text
    normalizer = tts._get_vietnamese_normalizer()
    assert tts.normalize_text_for_tts(text) == normalizer.normalize(text)


def test_project_dictionary_has_priority_and_is_not_applied_twice():
    dictionary = {"non_vietnamese_words": [
        {"word": "12,5 km", "pronunciation": "quãng đường mẫu"},
        {"word": "CapCap", "pronunciation": "cáp cáp"},
        {"word": "NASA", "pronunciation": "na xa"},
    ], "acronyms": [{"acronym": "AI", "transliteration": "NASA"}]}
    result = tts.normalize_text_for_tts("CapCap AI NASA 12,5 km", normalizer_dictionary=dictionary)
    assert result == "cáp cáp NASA na xa quãng đường mẫu"
    assert tts.normalize_text_for_tts("CapCap", normalizer_dictionary=None) != ""


@pytest.mark.parametrize("provider,language", [("piper","en"),("capcut","vi"),("omnivoice","vi"),("elevenlabs","vi")])
def test_other_engines_remain_unchanged(provider, language):
    assert tts.normalize_text_for_tts("6-12 tuổi, 37,5°C",provider=provider,language=language) == "6-12 tuổi, 37,5°C"


def test_only_affected_piper_clip_and_track_cache_keys_change():
    for text,voice in [("Xin chào","ngochuyen"),("12,5 km","capcut:test"),("12,5 km","vi-VN-HoaiMyNeural")]:
        assert cache_tag(text,voice) == ""
    text,voice = "12,5 km","ngochuyen"
    old = hashlib.sha1(f"{voice}|1.000||{text}".encode()).hexdigest()
    assert segment_cache_key(text=text,voice_name=voice,provider_speed=1.) != old
    plain = "Xin chào"
    old = hashlib.sha1(f"{voice}|1.000||{plain}".encode()).hexdigest()
    assert segment_cache_key(text=plain,voice_name=voice,provider_speed=1.) == old
    svc = ProjectService(str(ROOT))
    rows = [{"text":text,"start":0,"end":3}]
    new = svc.build_voice_signature(rows,voice_name=voice)
    with patch("vietnamese_tts_context.cache_tag", return_value=""):
        assert svc.build_voice_signature(rows,voice_name=voice) != new


def test_subtitle_segment_is_not_mutated():
    row = {"text":"Trẻ 6-12 tuổi.","start":0,"end":3,"speaker":"SPEAKER_00"}
    original = row.copy()
    assert "đến" in tts.normalize_text_for_tts(row["text"])
    assert row == original
