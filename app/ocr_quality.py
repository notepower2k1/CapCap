"""Subtitle detection sizes shared by settings, workers and transcript caching."""
import os


DETECTOR_SIZES = {"fast": 224, "balanced": 416, "standard": 736}


def ocr_quality(value=None):
    if value is None:
        value = os.getenv("OCR_QUALITY", "")
    key = str(value).strip().lower()
    return key if key in DETECTOR_SIZES else "standard"
