from __future__ import annotations

import math
from typing import Any


LOGO_MOTION_MODES: tuple[tuple[str, str], ...] = (
    ("none", "Static"),
    ("scroll_right", "Left → Right"),
    ("scroll_left", "Right → Left"),
    ("scroll_down", "Top → Bottom"),
    ("scroll_up", "Bottom → Top"),
    ("diagonal", "Diagonal ↘"),
    ("bounce", "Bounce (DVD)"),
)
VALID_LOGO_MOTION_MODES = {key for key, _ in LOGO_MOTION_MODES}
DEFAULT_LOGO_MOTION_SPEED = 0.15
MIN_LOGO_MOTION_SPEED = 0.02
MAX_LOGO_MOTION_SPEED = 2.0
BOUNCE_Y_RATIO = 0.73


def normalize_logo_motion(raw: Any) -> dict[str, Any]:
    mode = "none"
    speed = DEFAULT_LOGO_MOTION_SPEED
    if isinstance(raw, dict):
        raw_mode = raw.get("mode")
        if isinstance(raw_mode, str) and raw_mode in VALID_LOGO_MOTION_MODES:
            mode = raw_mode
        raw_speed = raw.get("speed")
        try:
            candidate = float(raw_speed)
            if not math.isfinite(candidate):
                candidate = DEFAULT_LOGO_MOTION_SPEED
        except (TypeError, ValueError):
            candidate = DEFAULT_LOGO_MOTION_SPEED
        speed = candidate
    speed = max(MIN_LOGO_MOTION_SPEED, min(MAX_LOGO_MOTION_SPEED, speed))
    speed = round(float(speed), 4)
    return {"mode": mode, "speed": speed}


def is_logo_motion_active(motion: Any) -> bool:
    return normalize_logo_motion(motion)["mode"] != "none"


def get_layer_logo_motion(layer: Any) -> dict[str, Any]:
    if isinstance(layer, dict):
        metadata = layer.get("metadata")
    else:
        metadata = getattr(layer, "metadata", None)
    if not isinstance(metadata, dict):
        metadata = {}
    return normalize_logo_motion(metadata.get("motion"))


def set_layer_logo_motion(layer: Any, mode: str, speed: float | None = None) -> dict[str, Any]:
    existing = get_layer_logo_motion(layer)
    target_speed = existing["speed"] if speed is None else speed
    normalized = normalize_logo_motion({"mode": mode, "speed": target_speed})

    if isinstance(layer, dict):
        metadata = layer.get("metadata")
        if not isinstance(metadata, dict):
            metadata = {}
            layer["metadata"] = metadata
    else:
        metadata = getattr(layer, "metadata", None)
        if not isinstance(metadata, dict):
            metadata = {}
            layer.metadata = metadata

    metadata["motion"] = {"mode": normalized["mode"], "speed": normalized["speed"]}
    return normalized


def evaluate_logo_motion(
    x0: float,
    y0: float,
    w: float,
    h: float,
    time_seconds: float,
    start_seconds: float,
    motion: Any,
) -> tuple[float, float]:
    normalized = normalize_logo_motion(motion)
    mode = normalized["mode"]
    speed = normalized["speed"]
    w = max(0.01, float(w))
    h = max(0.01, float(h))
    x0 = float(x0)
    y0 = float(y0)
    dt = max(0.0, float(time_seconds) - float(start_seconds))

    if mode == "none":
        return x0, y0

    if mode == "scroll_right":
        x = ((x0 + w + speed * dt) % (1.0 + w)) - w
        return x, y0

    if mode == "scroll_left":
        x = ((x0 + w - speed * dt) % (1.0 + w)) - w
        return x, y0

    if mode == "scroll_down":
        y = ((y0 + h + speed * dt) % (1.0 + h)) - h
        return x0, y

    if mode == "scroll_up":
        y = ((y0 + h - speed * dt) % (1.0 + h)) - h
        return x0, y

    if mode == "diagonal":
        x = ((x0 + w + speed * dt) % (1.0 + w)) - w
        y = ((y0 + h + speed * dt) % (1.0 + h)) - h
        return x, y

    if mode == "bounce":
        max_x = max(0.0, 1.0 - w)
        max_y = max(0.0, 1.0 - h)
        bx0 = min(max(0.0, x0), max_x)
        by0 = min(max(0.0, y0), max_y)
        if max_x > 1e-6:
            x = max_x - abs(((bx0 + speed * dt) % (2.0 * max_x)) - max_x)
        else:
            x = 0.0
        if max_y > 1e-6:
            y = max_y - abs(((by0 + (speed * BOUNCE_Y_RATIO) * dt) % (2.0 * max_y)) - max_y)
        else:
            y = 0.0
        return x, y

    return x0, y0


def build_ffmpeg_logo_overlay_xy(
    logo_x: int,
    logo_y: int,
    logo_w: int,
    logo_h: int,
    video_w: int,
    video_h: int,
    start_seconds: float,
    motion: Any,
) -> str:
    normalized = normalize_logo_motion(motion)
    mode = normalized["mode"]
    speed = normalized["speed"]

    px0 = int(logo_x)
    py0 = int(logo_y)
    if mode == "none":
        return f"{px0}:{py0}"

    pw = max(1, int(logo_w))
    ph = max(1, int(logo_h))
    video_w = int(video_w)
    video_h = int(video_h)
    start = float(start_seconds)
    vx = speed * video_w
    vy = speed * video_h

    scroll_right_x = (
        f"mod(mod({px0}+{pw}+{vx:.3f}*max(0,t-{start:.3f}),W+w)+W+w,W+w)-w"
    )
    scroll_left_x = (
        f"mod(mod({px0}+{pw}-{vx:.3f}*max(0,t-{start:.3f}),W+w)+W+w,W+w)-w"
    )
    scroll_down_y = (
        f"mod(mod({py0}+{ph}+{vy:.3f}*max(0,t-{start:.3f}),H+h)+H+h,H+h)-h"
    )
    scroll_up_y = (
        f"mod(mod({py0}+{ph}-{vy:.3f}*max(0,t-{start:.3f}),H+h)+H+h,H+h)-h"
    )

    if mode == "scroll_right":
        return f"x='{scroll_right_x}':y='{py0}'"
    if mode == "scroll_left":
        return f"x='{scroll_left_x}':y='{py0}'"
    if mode == "scroll_down":
        return f"x='{px0}':y='{scroll_down_y}'"
    if mode == "scroll_up":
        return f"x='{px0}':y='{scroll_up_y}'"
    if mode == "diagonal":
        return f"x='{scroll_right_x}':y='{scroll_down_y}'"
    if mode == "bounce":
        max_px = max(0, video_w - pw)
        max_py = max(0, video_h - ph)
        bpx0 = min(max(0, px0), max_px)
        bpy0 = min(max(0, py0), max_py)
        if max_px > 0:
            x_expr = (
                f"{max_px}-abs(mod({bpx0}+{vx:.3f}*max(0,t-{start:.3f}),{2 * max_px})-{max_px})"
            )
        else:
            x_expr = "0"
        if max_py > 0:
            y_expr = (
                f"{max_py}-abs(mod({bpy0}+{vy * BOUNCE_Y_RATIO:.3f}*max(0,t-{start:.3f}),{2 * max_py})-{max_py})"
            )
        else:
            y_expr = "0"
        return f"x='{x_expr}':y='{y_expr}'"

    return f"{px0}:{py0}"
