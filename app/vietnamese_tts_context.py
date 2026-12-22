"""Resolve unambiguous Vietnamese numeric expressions before generic normalization."""
from datetime import date
import re
import unicodedata

VERSION = "vi-context-3"
_LEFT = r"(?<![\w.,/:+\-])"
_NUMBER = r"[-−]?(?:\d{1,3}(?:\.\d{3})+(?:,\d+)?|\d+(?:[,.]\d+)?)"
_UNITS = {
    "km/h": "ki lô mét trên giờ",
    "m²": "mét vuông", "m³": "mét khối",
    "°C": "độ xê", "°F": "độ ép",
    "km": "ki lô mét", "cm": "xen ti mét", "mm": "mi li mét",
    "kg": "ki lô gam", "mg": "mi li gam", "ml": "mi li lít",
    "m": "mét", "g": "gam", "l": "lít",
}
_UNIT = "|".join(map(re.escape, sorted(_UNITS, key=len, reverse=True)))
_MEASURE = re.compile(
    _LEFT + rf"(?P<first>{_NUMBER})(?:\s*[-–—]\s*(?P<last>{_NUMBER}))?"
    rf"\s*(?P<unit>{_UNIT})(?![\w²³/^])"
)
_PERCENT = re.compile(
    _LEFT + rf"(?P<first>{_NUMBER})(?:\s*[-–—]\s*(?P<last>{_NUMBER}))?\s*%(?![\w])"
)
_CURRENCY_AMOUNT = r"[-−]?(?:\d{1,3}(?:[,.]\d{3})+(?:[.,]\d+)?|\d+(?:[.,]\d+)?)"
_CURRENCY_SUFFIX = re.compile(
    _LEFT + rf"(?P<amount>{_CURRENCY_AMOUNT})\s*(?P<currency>VNĐ|VND|USD|đ|₫|\$)(?![\w$])",
    re.IGNORECASE,
)
_CURRENCY_PREFIX = re.compile(
    r"(?<![\w$])\$(?P<amount>" + _CURRENCY_AMOUNT + r")(?![\w])"
)
_AGE = re.compile(_LEFT + r"(\d{1,3})\s*[-–—]\s*(\d{1,3})(?=\s+tuổi\b)", re.I)
_DATE = re.compile(
    _LEFT + r"(?:ngày\s+)?(\d{1,2})([/-])(\d{1,2})\2(\d{4})(?![\w/-]|\.\d)", re.I
)
_TIME = re.compile(_LEFT + r"(\d{1,2})h(?:(\d{1,2})(?:p)?)?(?![\w:/-]|\.\d)", re.I)
# Require 2-digit minutes so ratios like "16:9" stay untouched.
_COLON_TIME = re.compile(_LEFT + r"(\d{1,2}):(\d{2})(?![\w:/-]|\.\d)")
_ABBREVIATIONS = {
    "TP.HCM": "thành phố hồ chí minh",
    "PGS.TS": "phó giáo sư tiến sĩ",
    "UBND": "ủy ban nhân dân",
    "CCCD": "căn cước công dân",
    "CMND": "chứng minh nhân dân",
    "SĐT": "số điện thoại",
    "NXB": "nhà xuất bản",
    "ThS.": "thạc sĩ",
    "TS.": "tiến sĩ",
}
_ABBR_PATTERN = re.compile(
    r"(?<!\w)(" + "|".join(re.escape(k) for k in sorted(_ABBREVIATIONS, key=len, reverse=True)) + r")(?!\w)"
)


def contextual_text(text, number_to_words=str):
    value = unicodedata.normalize("NFC", str(text or ""))

    def number(raw):
        sign = "âm " if raw.startswith(("-", "−")) else ""
        raw = raw.lstrip("-−")
        if re.fullmatch(r"\d{1,3}(?:\.\d{3})+(?:,\d+)?", raw):
            raw = raw.replace(".", "")
        parts = re.split("[,.]", raw)
        result = number_to_words(parts[0])
        if len(parts) > 1:
            result += " phẩy " + " ".join(number_to_words(d) for d in parts[1])
        return sign + result

    def age(match):
        low, high = map(int, match.groups())
        return (number(str(low)) + " đến " + number(str(high))) if low <= high <= 150 else match[0]

    def calendar(match):
        day, _, month, year = match.groups()
        try:
            date(int(year), int(month), int(day))
        except ValueError:
            return match[0]
        return f"ngày {number(day)} tháng {number(month)} năm {number(year)}"

    def clock(match):
        hour, minute = match.groups()
        if int(hour) > 23 or (minute is not None and int(minute) > 59):
            return match[0]
        return number(hour) + " giờ" + ((" " + number(minute) + " phút") if minute is not None else "")

    def measure(match):
        first, last, unit = match.group("first", "last", "unit")
        spoken = number(first)
        if last is not None:
            spoken += " đến " + number(last)
        return spoken + " " + _UNITS[unit]

    def percent(match):
        first, last = match.group("first", "last")
        spoken = number(first)
        if last is not None:
            spoken += " đến " + number(last)
        return spoken + " phần trăm"

    def currency_number(raw):
        # For currency, comma groups of three are thousands separators
        # ("1,250.50 USD"), while a lone comma stays a decimal mark ("50,5 USD").
        if re.fullmatch(r"[-−]?\d{1,3}(?:,\d{3})+(?:\.\d+)?", raw):
            raw = raw.replace(",", "")
        if re.fullmatch(r"[-−]?\d{1,3}(?:\.\d{3})+(?:,\d+)?", raw):
            raw = raw.replace(".", "")
        return number(raw)

    def currency_suffix(match):
        amount, currency = match.group("amount", "currency")
        unit_words = "đô la mỹ" if currency.upper() == "USD" or currency == "$" else "đồng"
        return currency_number(amount) + " " + unit_words

    def currency_prefix(match):
        return currency_number(match.group("amount")) + " đô la mỹ"

    value = _ABBR_PATTERN.sub(lambda m: _ABBREVIATIONS[m.group(1)], value)
    value = _AGE.sub(age, value)
    value = _DATE.sub(calendar, value)
    value = _TIME.sub(clock, value)
    value = _COLON_TIME.sub(clock, value)
    value = _PERCENT.sub(percent, value)
    value = _CURRENCY_PREFIX.sub(currency_prefix, value)
    value = _CURRENCY_SUFFIX.sub(currency_suffix, value)
    # The callback's offsets refer to the string being substituted.
    value = _MEASURE.sub(measure, value)
    return value


def cache_tag(text, voice_name):
    voice = str(voice_name or "").lower()
    if (voice.startswith(("capcut:", "edge:", "edgetts:", "elevenlabs:", "omnivoice:",
                          "vieneu:", "vieneu_clone:")) or voice.endswith("neural")):
        return ""
    return VERSION if contextual_text(text) != unicodedata.normalize("NFC", str(text or "")) else ""
