"""OCR runtime settings shared by settings, workers and transcript caching."""
import os


WINDOWS_OCR_CHOICES = tuple(str(i) for i in range(1, 9))


def windows_ocr_setting():
    value = os.getenv("WINDOWS_OCR_WORKERS", "auto").strip()
    return value if value in WINDOWS_OCR_CHOICES else "auto"


def windows_ocr_workers(setting=None):
    value = windows_ocr_setting() if setting is None else str(setting)
    if value in WINDOWS_OCR_CHOICES:
        return int(value)
    cpus = os.cpu_count() or 1
    if cpus <= 4:
        return min(cpus, 2)
    if cpus <= 8:
        return 3
    if cpus <= 16:
        return 4
    return 6 if cpus < 24 else 8


DETECTOR_SIZES = {"fast": 224, "balanced": 416, "standard": 736}


def ocr_quality(value=None):
    if value is None:
        value = os.getenv("OCR_QUALITY", "")
    key = str(value).strip().lower()
    return key if key in DETECTOR_SIZES else "standard"
