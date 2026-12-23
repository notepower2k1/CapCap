"""Shared video framing transform (crop, zoom/pan, rotate/tilt, vertical flip).

Produces the exact same FFmpeg/libmpv filter chain for both live libmpv preview
and final FFmpeg export, applied after color/blur/mask and before canvas scaling.
"""

from __future__ import annotations

import math

KEY = "video_transform"
MIN_CROP_SIZE = 0.05
MIN_ZOOM = 1.0
MAX_ZOOM = 3.0
MAX_TILT_DEG = 45.0

DEFAULT_TRANSFORM = {
    "crop_x": 0.0,
    "crop_y": 0.0,
    "crop_w": 1.0,
    "crop_h": 1.0,
    "zoom": 1.0,
    "pan_x": 0.0,
    "pan_y": 0.0,
    "rotate_quad": 0,
    "tilt_deg": 0.0,
    "auto_zoom_tilt": True,
    "flip_v": False,
}


def _to_float(value, default: float) -> float:
    try:
        num = float(value)
        return num if math.isfinite(num) else default
    except (TypeError, ValueError):
        return default


def _even_floor(value: float, minimum: int = 2) -> int:
    return max(minimum, (int(round(value)) // 2) * 2)


def _even_ceil(value: float, minimum: int = 2) -> int:
    ival = int(math.ceil(value))
    if ival % 2 != 0:
        ival += 1
    return max(minimum, ival)


def normalize_transform(raw=None) -> dict:
    src = raw if isinstance(raw, dict) else {}
    cw = max(MIN_CROP_SIZE, min(1.0, _to_float(src.get("crop_w", 1.0), 1.0)))
    ch = max(MIN_CROP_SIZE, min(1.0, _to_float(src.get("crop_h", 1.0), 1.0)))
    cx = max(0.0, min(1.0 - cw, _to_float(src.get("crop_x", 0.0), 0.0)))
    cy = max(0.0, min(1.0 - ch, _to_float(src.get("crop_y", 0.0), 0.0)))
    zoom = max(MIN_ZOOM, min(MAX_ZOOM, _to_float(src.get("zoom", 1.0), 1.0)))
    pan_x = max(-1.0, min(1.0, _to_float(src.get("pan_x", 0.0), 0.0)))
    pan_y = max(-1.0, min(1.0, _to_float(src.get("pan_y", 0.0), 0.0)))
    try:
        raw_quad = int(round(float(src.get("rotate_quad", 0) or 0)))
    except (TypeError, ValueError):
        raw_quad = 0
    rotate_quad = (raw_quad // 90 * 90) % 360
    tilt_deg = max(-MAX_TILT_DEG, min(MAX_TILT_DEG, _to_float(src.get("tilt_deg", 0.0), 0.0)))
    auto_zoom_tilt = bool(src.get("auto_zoom_tilt", True))
    flip_v = bool(src.get("flip_v", False))
    return {
        "crop_x": round(cx, 6),
        "crop_y": round(cy, 6),
        "crop_w": round(cw, 6),
        "crop_h": round(ch, 6),
        "zoom": round(zoom, 3),
        "pan_x": round(pan_x, 4),
        "pan_y": round(pan_y, 4),
        "rotate_quad": rotate_quad,
        "tilt_deg": round(tilt_deg, 2),
        "auto_zoom_tilt": auto_zoom_tilt,
        "flip_v": flip_v,
    }


def has_crop(raw=None) -> bool:
    t = normalize_transform(raw)
    return (
        t["crop_x"] > 0.001
        or t["crop_y"] > 0.001
        or t["crop_w"] < 0.999
        or t["crop_h"] < 0.999
    )


def is_identity_transform(raw=None) -> bool:
    if not isinstance(raw, dict):
        return True
    t = normalize_transform(raw)
    return (
        not has_crop(t)
        and t["zoom"] <= 1.001
        and t["rotate_quad"] == 0
        and abs(t["tilt_deg"]) < 0.05
        and not t["flip_v"]
    )


def tilt_fill_scale(width: int, height: int, tilt_deg: float) -> float:
    """Minimum scale factor so a rotated frame covers width x height with no black corners."""
    if width <= 0 or height <= 0 or abs(tilt_deg) < 0.05:
        return 1.0
    rad = math.radians(abs(float(tilt_deg)))
    c = abs(math.cos(rad))
    s = abs(math.sin(rad))
    return max(
        (width * c + height * s) / float(width),
        (width * s + height * c) / float(height),
    )


def build_transform_filter(raw, source_w: int, source_h: int) -> tuple[str, int, int]:
    """Return ``(ffmpeg_filter_chain, out_w, out_h)`` for the given transform."""
    src_w = max(0, int(source_w or 0))
    src_h = max(0, int(source_h or 0))
    if src_w < 2 or src_h < 2 or is_identity_transform(raw):
        return "", src_w, src_h

    t = normalize_transform(raw)
    parts: list[str] = []
    cur_w, cur_h = _even_floor(src_w), _even_floor(src_h)

    if t["flip_v"]:
        parts.append("vflip")

    quad = t["rotate_quad"]
    if quad == 90:
        parts.append("transpose=1")
        cur_w, cur_h = cur_h, cur_w
    elif quad == 180:
        parts.append("transpose=1,transpose=1")
    elif quad == 270:
        parts.append("transpose=2")
        cur_w, cur_h = cur_h, cur_w

    if has_crop(t):
        cw = _even_floor(cur_w * t["crop_w"])
        ch = _even_floor(cur_h * t["crop_h"])
        cw = min(cur_w, cw)
        ch = min(cur_h, ch)
        cx = max(0, min(cur_w - cw, int(round(cur_w * t["crop_x"]))))
        cy = max(0, min(cur_h - ch, int(round(cur_h * t["crop_y"]))))
        # Keep crop origin even for clean yuv420p chroma alignment.
        cx = (cx // 2) * 2
        cy = (cy // 2) * 2
        parts.append(f"crop=w={cw}:h={ch}:x={cx}:y={cy}")
        cur_w, cur_h = cw, ch

    tilt = t["tilt_deg"]
    if abs(tilt) >= 0.05:
        rad = math.radians(tilt)
        if t["auto_zoom_tilt"]:
            scale = tilt_fill_scale(cur_w, cur_h, tilt)
            sw = max(cur_w, _even_ceil(cur_w * scale))
            sh = max(cur_h, _even_ceil(cur_h * scale))
            parts.append(f"scale={sw}:{sh}")
        parts.append(f"rotate={rad:.6f}:ow={cur_w}:oh={cur_h}:fillcolor=black")

    zoom = t["zoom"]
    if zoom > 1.001:
        zw = max(cur_w, _even_ceil(cur_w * zoom))
        zh = max(cur_h, _even_ceil(cur_h * zoom))
        max_dx = max(0, zw - cur_w)
        max_dy = max(0, zh - cur_h)
        px = max(0, min(max_dx, int(round(max_dx * (0.5 + t["pan_x"] * 0.5)))))
        py = max(0, min(max_dy, int(round(max_dy * (0.5 + t["pan_y"] * 0.5)))))
        px = (px // 2) * 2
        py = (py // 2) * 2
        parts.append(f"scale={zw}:{zh}")
        parts.append(f"crop=w={cur_w}:h={cur_h}:x={px}:y={py}")

    return ",".join(parts), cur_w, cur_h


def transform_output_size(raw, source_w: int, source_h: int) -> tuple[int, int]:
    _, out_w, out_h = build_transform_filter(raw, source_w, source_h)
    return out_w, out_h
