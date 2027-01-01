"""Lightweight offline bilingual BM25 search for the CapCap Assistant.

This module reads the official help catalog (:mod:`ui.help.catalog`) and ranks
both help entries and troubleshooting scenarios.  It intentionally uses only
the Python standard library: no model files, no network calls, and no user
data.

Public API:
    search_help_ids(question, lang="vi", limit=5) -> list[str]
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from functools import lru_cache
import math
import re
import unicodedata

from .catalog import (
    HELP_CATALOG,
    HELP_SCENARIOS,
    LocalizedCopy,
    LocalizedScenario,
)

_BM25_K1 = 1.5
_BM25_B = 0.75
_BIGRAM_FACTOR = 0.65

_TOKEN_RE = re.compile(r"[a-z0-9]+")
_SPACE_RE = re.compile(r"\s+")

# Tokens normalized to lowercase ASCII without diacritics (đ -> d).
_STOPWORDS: frozenset[str] = frozenset(
    {
        # English
        "a", "about", "after", "again", "all", "am", "an", "and", "any",
        "are", "as", "at", "be", "because", "been", "before", "being",
        "between", "both", "but", "by", "can", "could", "did", "do", "does",
        "doing", "each", "for", "from", "get", "getting", "had", "has",
        "have", "having", "he", "her", "here", "hers", "him", "his", "how",
        "i", "if", "in", "into", "is", "it", "its", "just", "me", "more",
        "most", "my", "need", "no", "not", "of", "on", "once", "only", "or",
        "other", "our", "out", "over", "own", "please", "same", "she",
        "should", "so", "some", "such", "than", "that", "the", "their",
        "them", "then", "there", "these", "they", "this", "those", "through",
        "to", "too", "under", "until", "up", "use", "used", "using", "very",
        "want", "was", "we", "were", "what", "when", "where", "which",
        "while", "who", "whom", "why", "will", "with", "would", "yes",
        "you", "your", "yours",
        # Vietnamese (without diacritics)
        "a", "anh", "ay", "ban", "bang", "bao", "ben", "bi", "biet", "boi",
        "can", "cach", "cac", "cho", "chi", "chua", "co", "con",
        "cua", "cung", "da", "dang", "day", "de", "den", "deu", "di",
        "do", "duoc", "gi", "giup", "hay", "het", "hoac", "hon",
        "khi", "khong", "la", "lai", "len", "luc", "ma", "mai",
        "minh", "moi", "mot", "muon", "nao", "nay", "nen", "neu", "nhe",
        "nhung", "o", "qua", "ra", "rat", "roi", "sao", "se", "tai", "the",
        "theo", "thi", "tien", "toi", "tren", "trong", "tu", "tuy", "va",
        "vai", "vao", "ve", "vi", "voi", "vua", "xuong",
    }
)

# Canonical expansions for assigning a different voice per character/speaker.
# These include both the editor dialog and the Context tab so both lead results.
_VOICE_ASSIGNMENT_EXPANSIONS: tuple[str, ...] = (
    "character editor",
    "context tab",
    "speaker assignment",
    "speaker detection",
    "gán người nói",
    "chỉnh nhân vật",
    "phân vai",
    "ngữ cảnh",
)

# Phrase aliases (normalized, no diacritics) -> bilingual canonical expansions.
_PHRASE_SYNONYMS: dict[str, tuple[str, ...]] = {
    "xung ho": ("pronoun", "pronouns", "addressing"),
    "dai tu": ("pronoun", "pronouns"),
    "nguoi noi": ("speaker", "speakers", "diarization", "diarisation"),
    "nhan dien nguoi noi": ("speaker detection", "diarization", "speaker"),
    "phu de": ("subtitle", "subtitles", "caption", "captions"),
    "phu de cung": ("hardcoded subtitles", "ocr", "hardcoded"),
    "lam mo": ("blur", "blurring"),
    "nhan vat": ("character", "characters", "profile", "profiles"),
    "giong doc": ("voice", "voices", "tts"),
    "giong noi": ("voice", "voices", "tts"),
    "nhan ban giong": ("voice clone", "clone voice", "clone"),
    "xuat video": ("export", "render", "video"),
    "xuat file": ("export", "render"),
    "xuat du an": ("export", "project"),
    "cai dat": ("settings", "setting", "configuration", "config"),
    "ngon ngu": ("language", "languages"),
    "kieu chu": ("style", "font"),
    "bo nho series": ("series memory", "series"),
    "nhat quan series": ("series consistency", "multi episode"),
    "phim tat": ("shortcut", "shortcuts", "hotkey", "hotkeys"),
    "khoa cau": ("lock cue", "lock subtitle"),
    "hop thoai": ("dialog", "dialogs", "popup", "popups"),
    "man hinh": ("screen", "display"),
    "toc do": ("speed", "rate"),
    "am luong": ("volume", "loudness"),
    "tu dien": ("dictionary", "normalizer"),
    "bang kiem tra": ("inspector", "subtitle inspector"),
    "trinh chinh sua": ("editor", "dialog"),
    "hang doi": ("queue", "batch"),
    "xu ly hang loat": ("batch", "queue", "bulk"),
    "dich ai": ("ai translation", "translation"),
    "tu dong xuat": ("auto export", "export"),
    "xuat tai nguyen": ("export resources", "export"),
    "xuat capcut": ("export to capcut", "capcut", "export"),
    "xoa giong goc": ("remove original voice", "original voice"),
    "tach giong": ("separate voice", "vocal separation"),
    "chep loi": ("transcript", "transcription", "stt"),
    "nhan dang giong noi": ("speech recognition", "transcription", "stt"),
    "kiem tra transcript": (
        "check transcript",
        "transcript check",
        "ai transcript check",
        "ocr",
        "transcript",
    ),
    "check transcript": (
        "kiem tra transcript",
        "transcript check",
        "ai transcript check",
        "ocr",
        "transcript",
    ),
    "dich thu": ("translation", "translate"),
    "cat khung": ("crop", "framing"),
    "lat guong": ("mirror", "flip"),
    "do sang": ("brightness", "color"),
    "do tuong phan": ("contrast", "color"),
    "do bao hoa": ("saturation", "color"),
    "ti le": ("aspect ratio", "ratio", "canvas"),
    "khung hinh": ("framing", "canvas", "ratio"),
    "nhung hinh anh": ("visual layers", "layer", "overlay"),
    "lop phu": ("overlay", "layer"),
    "thanh cong cu": ("toolbar", "tools"),
    "ban phim": ("keyboard", "shortcut"),
    "he thong": ("system", "system doctor"),
    "nhat ky": ("logs", "log"),
    "bao loi": ("error", "bug", "issue"),
    "quen mat": ("delete", "remove", "clear"),
    "tach am thanh": ("separate audio", "audio"),
    "ghep am thanh": ("mux", "audio"),
    "lay lai timing": ("restore timing", "timing"),
    "chinh sua tung cau": ("edit cue", "single cue"),
    "tao lai tts": ("regenerate tts", "tts"),
    # Assigning a different voice per character/speaker (primary workflow).
    "set nhieu voice cho speaker": _VOICE_ASSIGNMENT_EXPANSIONS,
    "nhieu voice cho speaker": _VOICE_ASSIGNMENT_EXPANSIONS,
    "set voice cho speaker": _VOICE_ASSIGNMENT_EXPANSIONS,
    "gan nhieu giong cho nguoi noi": _VOICE_ASSIGNMENT_EXPANSIONS,
    "moi nhan vat mot giong": _VOICE_ASSIGNMENT_EXPANSIONS,
    "nhan vat mot giong": _VOICE_ASSIGNMENT_EXPANSIONS,
    "moi nguoi noi mot giong": _VOICE_ASSIGNMENT_EXPANSIONS,
    "gan giong cho tung nhan vat": _VOICE_ASSIGNMENT_EXPANSIONS,
    "giong cho tung nhan vat": _VOICE_ASSIGNMENT_EXPANSIONS,
    "giong tung nhan vat": _VOICE_ASSIGNMENT_EXPANSIONS,
    "doi giong tung nhan vat": _VOICE_ASSIGNMENT_EXPANSIONS,
    "giong rieng cho tung nhan vat": _VOICE_ASSIGNMENT_EXPANSIONS,
    "giong rieng tung nhan vat": _VOICE_ASSIGNMENT_EXPANSIONS,
    "different voices per speaker": _VOICE_ASSIGNMENT_EXPANSIONS,
    "different voice per speaker": _VOICE_ASSIGNMENT_EXPANSIONS,
    "different voices for each speaker": _VOICE_ASSIGNMENT_EXPANSIONS,
    "different voice for each speaker": _VOICE_ASSIGNMENT_EXPANSIONS,
    "different voice to each speaker": _VOICE_ASSIGNMENT_EXPANSIONS,
    "different voices to each speaker": _VOICE_ASSIGNMENT_EXPANSIONS,
    "different voices for each character": _VOICE_ASSIGNMENT_EXPANSIONS,
    "different voice for each character": _VOICE_ASSIGNMENT_EXPANSIONS,
    "voices per speaker": _VOICE_ASSIGNMENT_EXPANSIONS,
    "voice per speaker": _VOICE_ASSIGNMENT_EXPANSIONS,
    # PiP / Chroma Key and hidden timeline gestures.
    "video phu": ("video overlay", "pip", "picture in picture", "overlay", "chroma key"),
    "chen video phu": ("add video overlay", "pip", "video overlay", "insert clip"),
    "xoa phong xanh": ("chroma key", "green screen", "remove background", "chroma"),
    "tach nen xanh": ("chroma key", "green screen", "remove background", "chroma"),
    "phong xanh": ("chroma key", "green screen", "chroma", "remove background"),
    "xoa phong nen": ("chroma key", "green screen", "remove background", "chroma"),
    "phong nen": ("chroma key", "green screen", "background", "chroma"),
    "chroma key": ("chroma key", "green screen", "remove background", "phong xanh", "xoa phong xanh"),
    "pip": ("picture in picture", "video overlay", "pip", "video phu", "chroma"),
    "chuot phai": ("right click", "context menu", "right-click", "timeline"),
    "right click": ("context menu", "right-click", "chuot phai", "timeline"),
    "chon vung": ("select range", "select timeline range", "range selection", "selected range"),
    "shift keo": ("shift drag", "range selection", "select range", "ruler"),
    "dong bang khung hinh": ("freeze frame", "freeze", "hold frame", "auto fit all voice"),
    "freeze frame": ("freeze frame", "freeze", "dong bang khung hinh", "auto fit all voice"),
    "chuyen canh": ("transition", "transitions", "clip transition", "crossfade"),
    "noi video": ("merge clips", "join video", "transition", "merge"),
    "chen video": ("insert clip", "add video clip", "insert video clip", "insert at playhead"),
    "zoom timeline": ("zoom", "timeline zoom", "mouse wheel", "zoom timeline"),
    "thu nho timeline": ("zoom out", "zoom timeline", "timeline zoom", "zoom"),
    # New AI providers, Local AI, and separate analysis provider.
    "local ai": ("local ai", "offline translation", "offline", "ai local", "dich offline"),
    "ai local": ("local ai", "offline translation", "offline", "ai local"),
    "ai noi bo": ("local ai", "offline translation", "ai noi bo"),
    "dich offline": ("offline translation", "local ai", "offline", "dich offline"),
    "custom openai": ("custom openai", "openai compatible", "openai", "custom"),
    "ai phan tich": ("analysis provider", "ai for analysis", "context analysis", "ai phân tích", "advanced tasks"),
    "analysis provider": ("analysis provider", "ai for analysis", "ai phân tích", "advanced tasks", "context analysis"),
    "tac vu nang cao": ("advanced tasks", "ai for analysis", "analysis provider", "tác vụ nâng cao"),
    "tach rieng ai": ("separate ai", "analysis provider", "ai for analysis", "tách riêng ai", "local ai"),
    # Export / live progress / GPU / Piper workers.
    "thieu o dia": ("disk space", "disk space warning", "low disk space", "ổ đĩa", "dung lượng"),
    "het dung luong": ("disk space", "disk space warning", "low disk space", "dung lượng", "ổ đĩa"),
    "disk space": ("disk space warning", "low disk space", "disk space", "ổ đĩa", "dung lượng", "cảnh báo ổ đĩa"),
    "canh bao o dia": ("disk space warning", "low disk space", "disk space", "cảnh báo ổ đĩa"),
    "live preview export": ("live frame preview", "live preview", "live export preview", "xem live", "khung hình live"),
    "nghe thu khi dang tao giong": ("live tts", "listen to completed tts", "tts cues", "nghe thử", "tạo giọng"),
    "da luong piper": ("piper workers", "multi worker piper", "adaptive piper", "piper", "đa luồng piper"),
    # Next-step suggestion bar.
    "buoc tiep theo": ("next step", "next-step suggestions", "suggestion bar"),
    "goi y buoc tiep theo": ("next-step suggestions", "next step", "suggestion bar"),
    "next step": ("next-step suggestions", "suggestion bar"),
}

# Single-token aliases (normalized, no diacritics) -> bilingual expansions.
# Keys may be plural/base forms; lookup checks both raw and plural-stemmed form.
_TOKEN_SYNONYMS: dict[str, tuple[str, ...]] = {
    # Voice / speaker / characters
    "voice": ("giong", "tts"),
    "voices": ("voice", "giong", "tts"),
    "giong": ("voice", "voices", "tts"),
    "tts": ("voice", "voices", "giong", "giong doc"),
    "speaker": ("nguoi noi", "diarization", "diarisation"),
    "speakers": ("speaker", "nguoi noi", "diarization", "diarisation"),
    "diarization": ("speaker", "speakers", "nguoi noi"),
    "diarisation": ("speaker", "speakers", "nguoi noi"),
    "dubbing": ("long tieng", "giong", "voice", "dub"),
    "dub": ("long tieng", "giong", "voice", "dubbing"),
    "clone": ("nhan ban giong", "nhan ban", "voice clone"),
    "character": ("nhan vat", "profile", "profiles"),
    "characters": ("character", "nhan vat", "profile", "profiles"),
    "nhan": ("character", "characters", "nhan vat"),
    "vat": ("character", "characters", "nhan vat"),
    "profile": ("nhan vat", "character", "characters"),
    "profiles": ("profile", "nhan vat", "character"),
    "pronoun": ("xung ho", "addressing", "dai tu"),
    "pronouns": ("pronoun", "xung ho", "addressing", "dai tu"),
    "addressing": ("xung ho", "pronoun", "pronouns"),
    # Assignment / grouping / choices
    "assign": ("gan", "assignment", "assignments", "set"),
    "assigns": ("assign", "gan", "assignment"),
    "assigned": ("assign", "gan", "assignment"),
    "assigning": ("assign", "gan", "assignment"),
    "assignment": ("assign", "gan", "assignments"),
    "assignments": ("assignment", "assign", "gan"),
    "set": ("assign", "gan", "cai dat", "setting"),
    "gan": ("assign", "assignment", "set"),
    "multiple": ("nhieu", "multi", "many"),
    "many": ("nhieu", "multiple", "multi"),
    "multi": ("nhieu", "multiple", "many"),
    "nhieu": ("multiple", "many", "multi"),
    "choose": ("chon", "select", "pick", "switch", "change"),
    "select": ("chon", "choose", "pick", "switch"),
    "chon": ("choose", "select", "pick", "switch"),
    "change": ("doi", "switch", "change", "select"),
    # Subtitles / OCR / visual
    "subtitle": ("phu de", "caption", "captions", "srt"),
    "subtitles": ("subtitle", "phu de", "caption", "captions", "srt"),
    "caption": ("subtitle", "subtitles", "phu de", "captions"),
    "captions": ("caption", "subtitle", "subtitles", "phu de"),
    "srt": ("subtitle", "subtitles", "phu de"),
    "ocr": ("rapidocr", "quet", "scan", "scanning"),
    "rapidocr": ("ocr", "quet"),
    "quet": ("ocr", "rapidocr", "scan", "scanning"),
    "scan": ("ocr", "quet", "quét"),
    "scanning": ("ocr", "quet", "scan"),
    "blur": ("lam mo", "blurring", "blurred"),
    "blurring": ("blur", "lam mo"),
    "blurred": ("blur", "lam mo"),
    "mosaic": ("o vuong", "mosaic", "pixelate"),
    "delogo": ("hoa nen", "delogo", "blend"),
    "mask": ("mat na", "mask"),
    "layer": ("lop", "overlay", "layers"),
    "layers": ("layer", "lop", "overlay"),
    "style": ("kieu chu", "font", "presets"),
    "font": ("kieu chu", "style", "chu"),
    "color": ("mau", "color", "filter", "loc"),
    "filter": ("loc", "filter", "mau"),
    "crop": ("cat khung", "crop"),
    "rotate": ("xoay", "rotate"),
    "mirror": ("lat guong", "lat", "flip"),
    "flip": ("lat guong", "lat", "mirror"),
    "ratio": ("ti le", "khung hinh", "canvas"),
    "framing": ("khung hinh", "cat khung", "framing"),
    "motion": ("chuyen dong", "motion"),
    "template": ("mau", "bo cuc", "template", "layout"),
    "layout": ("bo cuc", "layout", "mau"),
    # Export / project / workflow
    "export": ("xuat", "render", "exporting", "exported"),
    "exports": ("export", "xuat", "render"),
    "exported": ("export", "xuat", "render"),
    "exporting": ("export", "xuat", "render"),
    "render": ("xuat", "export", "ket xuat"),
    "xuat": ("export", "render"),
    "capcut": ("capcut", "draft", "export", "import"),
    "draft": ("ban nhap", "capcut", "draft"),
    "import": ("nhap", "import", "restore"),
    "nhap": ("import", "restore", "input"),
    "project": ("du an", "project"),
    "video": ("video", "phim", "clip"),
    "audio": ("am thanh", "tieng", "audio"),
    "settings": ("cai dat", "setting", "configuration", "config"),
    "setting": ("cai dat", "settings", "configuration", "config"),
    "config": ("cai dat", "settings", "configuration"),
    "configuration": ("cai dat", "settings", "config"),
    "queue": ("hang doi", "batch", "queue"),
    "batch": ("hang doi", "queue", "xu ly hang loat"),
    "delete": ("xoa", "remove", "clear", "clean"),
    "remove": ("xoa", "delete", "clear"),
    "clear": ("xoa", "remove", "delete", "don"),
    "clean": ("xoa", "don", "clean", "cleanup"),
    "xoa": ("delete", "remove", "clear"),
    "restore": ("khoi phuc", "restore", "revert"),
    "reset": ("dat lai", "reset", "restore"),
    # Language / translation / AI
    "language": ("ngon ngu", "language", "languages"),
    "languages": ("language", "ngon ngu"),
    "translate": ("dich", "translation", "translating"),
    "translation": ("dich", "translate", "translations"),
    "translations": ("translation", "dich", "translate"),
    "translating": ("translate", "dich", "translation"),
    "dich": ("translate", "translation"),
    "gemini": ("google ai studio", "gemini", "ai"),
    "chatgpt": ("browser ai", "chatgpt", "openai"),
    "openai": ("deepseek", "openai", "ai"),
    "deepseek": ("deepseek", "openai", "ai"),
    "grok": ("grok", "xai", "openrouter", "ai"),
    "xai": ("xai", "grok", "ai"),
    "openrouter": ("openrouter", "grok", "openai", "ai"),
    "custom": ("custom", "custom openai", "openai compatible"),
    "prompt": ("prompt", "translation prompt", "ai"),
    # Errors / support / docs
    "error": ("loi", "errors", "bug", "issue", "troubleshoot"),
    "errors": ("error", "loi", "bug", "issue"),
    "bug": ("loi", "error", "issue"),
    "issue": ("loi", "error", "bug", "github"),
    "loi": ("error", "bug", "issue", "troubleshoot"),
    "log": ("nhat ky", "logs", "log"),
    "logs": ("log", "nhat ky", "diagnostics"),
    "shortcut": ("phim tat", "shortcuts", "hotkey", "hotkeys"),
    "shortcuts": ("shortcut", "phim tat", "hotkey"),
    "dialog": ("hop thoai", "popup", "dialog"),
    "popup": ("hop thoai", "dialog", "popup"),
    "speed": ("toc do", "toc", "rate", "nhanh", "cham"),
    "fast": ("nhanh", "speed"),
    "slow": ("cham", "toc do", "speed"),
    "nhanh": ("fast", "speed"),
    "cham": ("slow", "speed"),
    "volume": ("am luong", "loudness", "volume"),
    "loudness": ("am luong", "volume", "lufs"),
    "lufs": ("am luong", "loudness", "lufs"),
    "ducking": ("tu ha nhac nen", "ducking", "nhac nen"),
    "music": ("nhac nen", "bgm", "music"),
    "bgm": ("nhac nen", "music", "bgm"),
    "series": ("series", "bo nho series", "nhieu tap"),
    "memory": ("bo nho", "memory", "series memory"),
    "dictionary": ("tu dien", "normalizer", "pronunciation"),
    "pronunciation": ("phat am", "normalizer", "dictionary"),
    "normalizer": ("chuan hoa", "dictionary", "normalizer"),
    "lock": ("khoa", "lock", "locked"),
    "locked": ("khoa", "lock"),
    "undo": ("hoan tac", "undo", "redo"),
    "redo": ("lam lai", "redo", "undo"),
    "timeline": ("timeline", "dong thoi gian"),
    "inspector": ("inspector", "bang kiem tra"),
    "preview": ("xem truoc", "preview"),
    "review": ("danh gia", "review", "kiem tra"),
    "result": ("ket qua", "result", "review"),
    "quality": ("chat luong", "quality"),
    "resource": ("tai nguyen", "resource", "resources"),
    "resources": ("tai nguyen", "resource", "model"),
    "supporter": ("supporter", "ho tro", "key"),
    "gpu": ("gpu", "cuda", "card do hoa"),
    "cuda": ("gpu", "cuda", "nvidia"),
    "nvenc": ("nvenc", "gpu", "gpu encoding", "cuda"),
    "qsv": ("qsv", "intel", "gpu", "gpu encoding"),
    "amf": ("amf", "amd", "gpu", "gpu encoding"),
    "piper": ("piper", "piper workers", "multi worker", "tts", "voice"),
    "disk": ("disk space", "disk space warning", "storage", "ổ đĩa", "dung lượng"),
    "cpu": ("cpu", "gpu", "hardware"),
    "device": ("thiet bi", "device", "hardware"),
    # Vietnamese tokens that should also find English docs
    "am": ("audio", "volume", "sound"),
    "thanh": ("audio", "sound"),
    "tieng": ("audio", "voice", "sound"),
    "phat": ("preview", "pronunciation", "play"),
    "hien": ("show", "display", "appear"),
    "an": ("hide", "no subtitles"),
    "xem": ("preview", "view", "review"),
    "truoc": ("preview", "before"),
    "sua": ("edit", "fix", "modify"),
    "chinh": ("edit", "adjust", "main"),
    "tao": ("create", "generate", "new"),
    "moi": ("new", "create", "generate"),
    "luu": ("save", "store", "keep"),
    "tai": ("download", "load", "resource"),
    "kiem": ("check", "review", "test"),
    "tra": ("check", "review", "search"),
    "danh": ("review", "assessment", "rate"),
    "gia": ("review", "assessment", "price"),
    "ket": ("result", "output"),
    "qua": ("result", "output"),
    "huy": ("cancel", "stop"),
    "dung": ("stop", "correct", "use"),
    "chay": ("run", "start", "process"),
    "bat": ("enable", "turn on", "start"),
    "tat": ("disable", "turn off", "stop"),
    "doi": ("change", "switch", "replace"),
    "chon": ("select", "choose", "pick"),
    "them": ("add", "more", "new"),
    "bo": ("remove", "omit", "skip"),
    "loc": ("filter", "sort"),
    "mau": ("color", "template", "sample"),
    "chu": ("text", "font", "subtitle"),
    "hinh": ("image", "video", "visual"),
    "anh": ("image", "visual", "layer"),
    "doc": ("read", "voice", "document"),
    "nghe": ("listen", "preview", "audio"),
    "thu": ("try", "test", "preview"),
    "in": ("print", "output"),
    "file": ("file", "files"),
    "tep": ("file", "files"),
    # PiP / Chroma Key and hidden timeline gestures.
    "pip": ("picture in picture", "video overlay", "video phu", "chroma key"),
    "chroma": ("chroma key", "green screen", "remove background", "phong xanh"),
    "phong": ("chroma", "green screen", "background"),
    "xanh": ("green screen", "chroma key"),
    "nen": ("background", "chroma key", "green screen"),
    "chuot": ("mouse", "click", "right click"),
    "phai": ("right", "right click"),
    "vung": ("range", "selection", "region"),
    "keo": ("drag", "trim"),
    "shift": ("range selection", "shift drag"),
    "drag": ("keo", "trim", "move"),
    "ruler": ("thuoc", "range selection"),
    "freeze": ("dong bang", "hold frame", "dong bang khung hinh", "auto fit all voice"),
    "frame": ("khung hinh", "freeze", "frame preview"),
    "transition": ("chuyen canh", "clip transition", "transitions"),
    "transitions": ("transition", "chuyen canh"),
    "canh": ("transition", "scene"),
    "chen": ("insert", "add"),
    "insert": ("chen", "add", "insert clip"),
    "merge": ("gop", "noi", "join"),
    "zoom": ("thu nho", "phong to", "timeline zoom", "mouse wheel"),
    "thuoc": ("ruler", "range selection"),
    "khung": ("frame", "canvas", "freeze"),
}


def _strip_diacritics(text: str) -> str:
    """Lowercase *text*, convert đ/Đ to d, and strip combining marks."""
    lowered = str(text or "").casefold().replace("đ", "d")
    decomposed = unicodedata.normalize("NFD", lowered)
    return "".join(ch for ch in decomposed if unicodedata.category(ch) != "Mn")


def _normalize_text(text: str) -> str:
    return _SPACE_RE.sub(" ", _strip_diacritics(text)).strip()


def _stem_plural(token: str) -> str:
    """Conservative English plural normalization; safe for Vietnamese tokens."""
    if not token.isalpha() or len(token) <= 3:
        return token
    if len(token) > 4 and token.endswith("ies"):
        return token[:-3] + "y"
    if len(token) > 4 and token.endswith(("ses", "xes", "zes", "ches", "shes")):
        return token[:-2]
    if token.endswith("s") and not token.endswith(("ss", "us", "is")):
        return token[:-1]
    return token


def _raw_tokens(text: str) -> list[str]:
    return _TOKEN_RE.findall(_normalize_text(text))


def _content_tokens(text: str) -> list[str]:
    tokens: list[str] = []
    for raw in _raw_tokens(text):
        if raw in _STOPWORDS:
            continue
        if len(raw) == 1 and not raw.isdigit():
            continue
        tokens.append(_stem_plural(raw))
    return tokens


def _phrase_terms(text: str) -> list[str]:
    tokens = _content_tokens(text)
    if not tokens:
        return []
    terms = list(tokens)
    terms.extend(f"{a}_{b}" for a, b in zip(tokens, tokens[1:]))
    return terms


def _add_term(weights: dict[str, float], term: str, weight: float) -> None:
    if term and weight > weights.get(term, 0.0):
        weights[term] = weight


def _add_original_terms(weights: dict[str, float], terms: list[str], weight: float) -> None:
    for index, term in enumerate(terms):
        # Phrase terms include unigrams first, then "_"-joined bigrams.
        factor = _BIGRAM_FACTOR if "_" in term else 1.0
        _add_term(weights, term, weight * factor)


def _add_expansion_terms(weights: dict[str, float], text: str, weight: float) -> None:
    """Add bilingual synonym expansion terms without flooding generic words."""
    tokens = _content_tokens(text)
    if not tokens:
        return
    if len(tokens) == 1:
        _add_term(weights, tokens[0], weight)
        return
    # Multi-word expansions: keep the phrase bigram strong, and keep the
    # individual words very weak so common tokens like "làm"/"người" do not
    # pull in unrelated help topics.
    for token in tokens:
        _add_term(weights, token, weight * 0.1)
    for left, right in zip(tokens, tokens[1:]):
        _add_term(weights, f"{left}_{right}", weight * 0.85)


def _entry_fields(entry) -> list[tuple[str, float]]:
    fields: list[tuple[str, float]] = []
    for copy in (entry.en, entry.vi):
        fields.extend(_localized_copy_fields(copy))
    for keyword in (*entry.keywords_en, *entry.keywords_vi):
        fields.append((keyword, 3.0))
    id_text = entry.id.replace(".", " ").replace("_", " ")
    fields.append((id_text, 2.2))
    return fields


def _localized_copy_fields(copy: LocalizedCopy) -> list[tuple[str, float]]:
    fields: list[tuple[str, float]] = [
        (copy.title, 3.0),
        (copy.location, 1.4),
        (copy.role, 2.0),
        (copy.when_to_use, 1.6),
    ]
    fields.extend((step, 1.0) for step in copy.steps)
    fields.extend((note, 0.9) for note in copy.notes)
    return fields


def _scenario_fields(scenario) -> list[tuple[str, float]]:
    fields: list[tuple[str, float]] = []
    for copy in (scenario.en, scenario.vi):
        fields.extend(_localized_scenario_fields(copy))
    for keyword in (*scenario.keywords_en, *scenario.keywords_vi):
        fields.append((keyword, 3.0))
    fields.append((scenario.category.replace("_", " "), 0.9))
    id_text = scenario.id.replace(".", " ").replace("_", " ")
    fields.append((id_text, 2.2))
    return fields


def _localized_scenario_fields(copy: LocalizedScenario) -> list[tuple[str, float]]:
    fields: list[tuple[str, float]] = [
        (copy.title, 3.0),
        (copy.symptom, 1.8),
    ]
    fields.extend((solution, 1.0) for solution in copy.solutions)
    fields.extend((note, 0.9) for note in copy.notes)
    return fields


@dataclass(frozen=True)
class _Document:
    doc_id: str
    length: float
    term_freq: dict[str, float]


@dataclass(frozen=True)
class _Index:
    documents: tuple[_Document, ...]
    idf: dict[str, float]
    avg_length: float


def _build_document(doc_id: str, fields: list[tuple[str, float]]) -> _Document:
    term_freq: dict[str, float] = {}
    for text, weight in fields:
        terms = _phrase_terms(text)
        for term in terms:
            factor = _BIGRAM_FACTOR if "_" in term else 1.0
            term_freq[term] = term_freq.get(term, 0.0) + weight * factor
    length = sum(term_freq.values())
    return _Document(doc_id=doc_id, length=length, term_freq=term_freq)


@lru_cache(maxsize=1)
def _get_index() -> _Index:
    documents: list[_Document] = []
    for entry_id, entry in HELP_CATALOG.items():
        documents.append(_build_document(entry_id, _entry_fields(entry)))
    for scenario_id, scenario in HELP_SCENARIOS.items():
        documents.append(_build_document(scenario_id, _scenario_fields(scenario)))

    document_frequency: Counter[str] = Counter()
    for document in documents:
        document_frequency.update(document.term_freq.keys())

    total = len(documents)
    idf = {
        term: math.log(1.0 + (total - df + 0.5) / (df + 0.5))
        for term, df in document_frequency.items()
    }
    avg_length = (sum(doc.length for doc in documents) / total) if total else 0.0
    return _Index(documents=tuple(documents), idf=idf, avg_length=avg_length)


def _query_weights(question: str) -> dict[str, float]:
    normalized = _normalize_text(question)
    raw_tokens = _TOKEN_RE.findall(normalized)
    if not raw_tokens:
        return {}

    weights: dict[str, float] = {}

    # 1. Original unigrams and adjacent bigrams from content words.
    content = [token for token in raw_tokens if token not in _STOPWORDS and (len(token) > 1 or token.isdigit())]
    stemmed = [_stem_plural(token) for token in content]
    _add_original_terms(weights, stemmed, 1.0)
    if len(stemmed) > 1:
        _add_original_terms(weights, [f"{a}_{b}" for a, b in zip(stemmed, stemmed[1:])], 0.8)

    # 2. Phrase aliases detected on the normalized raw query.
    padded = f" {' '.join(raw_tokens)} "
    matched_phrase = False
    for phrase, expansions in _PHRASE_SYNONYMS.items():
        if f" {phrase} " not in padded:
            continue
        matched_phrase = True
        for expansion in expansions:
            _add_expansion_terms(weights, expansion, 0.9)

    # "làm" is a generic Vietnamese verb; alone with only question stopwords
    # (e.g. "làm thế nào") it should not match every document containing it.
    if not matched_phrase and stemmed and set(stemmed) <= {"lam"}:
        return {}

    # 3. Per-token bilingual synonyms for every content token.
    for raw_token in content:
        candidates = [raw_token, _stem_plural(raw_token)]
        seen_keys: set[str] = set()
        for key in candidates:
            if key in seen_keys:
                continue
            seen_keys.add(key)
            for expansion in _TOKEN_SYNONYMS.get(key, ()):
                _add_expansion_terms(weights, expansion, 0.6)
    return weights


def search_help_ids(question: str, lang: str = "vi", limit: int = 5) -> list[str]:
    """Return stable help entry/scenario IDs ranked by offline BM25 relevance.

    The catalog is indexed symmetrically in English and Vietnamese, so mixed
    queries (for example ``"set nhieu voice cho speaker"``) work regardless of
    ``lang``; ``lang`` is accepted so callers can switch UI language without
    changing the retrieval contract.  ``limit`` must be positive; empty or
    unmatched questions return an empty list.
    """
    _ = "vi" if str(lang or "").strip().lower().startswith("vi") else "en"
    try:
        limit_value = int(limit)
    except (TypeError, ValueError):
        return []
    if limit_value <= 0:
        return []

    weights = _query_weights(question)
    if not weights:
        return []

    index = _get_index()
    if not index.documents or index.avg_length <= 0:
        return []

    scored: list[tuple[str, float]] = []
    for document in index.documents:
        score = 0.0
        norm_length = _BM25_K1 * (1.0 - _BM25_B + _BM25_B * document.length / index.avg_length)
        for term, query_weight in weights.items():
            tf = document.term_freq.get(term)
            if not tf:
                continue
            idf = index.idf.get(term, 0.0)
            if idf <= 0.0:
                continue
            score += query_weight * idf * (tf * (_BM25_K1 + 1.0)) / (tf + norm_length)
        if score > 0.0:
            scored.append((document.doc_id, score))

    scored.sort(key=lambda item: (-item[1], item[0]))
    return [doc_id for doc_id, _ in scored[:limit_value]]
