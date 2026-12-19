"""Native linear keyframes; sample CapCap easing instead of guessing curves.

Schema: GuanYixuan/pyCapCut pycapcut/keyframe.py. Input times are relative
to the layer; trimmed Clip references carry _keyframe_offset/_keyframe_rate.
"""
import copy
import math

from app.capcut.draft_geometry import visual_clip
from app.layers.logo_motion import (
    BOUNCE_Y_RATIO,
    evaluate_logo_motion,
    get_layer_logo_motion,
    is_logo_motion_active,
)


def _motion_box(layer, canvas):
    kind = layer.get("type", "")
    if kind in ("image", "sticker"):
        transform = layer.get("transform", {})
        x0 = float(transform.get("x", 10)) / 100.0
        y0 = float(transform.get("y", 10)) / 100.0
        w = max(0.01, 0.2 * abs(float(transform.get("scale_x", 1.0))))
        h = max(0.01, 0.2 * abs(float(transform.get("scale_y", 1.0))))
        return x0, y0, w, h, False
    if kind == "text":
        transform = layer.get("transform", {})
        cx = float(transform.get("x", 0.5))
        cy = float(transform.get("y", 0.5))
        cw, ch = max(1.0, float(canvas[0])), max(1.0, float(canvas[1]))
        font_size = max(1.0, float(layer.get("font_size", 48) or 48))
        text = str(layer.get("text", "") or "")
        lines = text.splitlines() or [text or "Text"]
        max_chars = max((len(line) for line in lines), default=4)
        w = max(0.05, min(0.95, (max_chars * font_size * 0.58) / cw))
        h = max(0.04, min(0.95, (len(lines) * font_size * 1.35) / ch))
        return cx - w / 2.0, cy - h / 2.0, w, h, True
    return 0.0, 0.0, 0.0, 0.0, False


def _motion_sample_times(duration, offset, rate, x0, y0, w, h, motion):
    times = {0.0, float(duration)}
    if rate <= 0 or duration <= 0:
        return times
    mode = motion["mode"]
    speed = float(motion["speed"])
    if speed <= 1e-9:
        return times
    dt_start = max(0.0, offset)
    dt_end = max(dt_start, offset + duration * rate)
    MAX_EVENTS = 2000
    if mode == "bounce":
        def _add_bounce_axis(pos0, size, axis_speed):
            span = max(0.0, 1.0 - size)
            if span <= 1e-6 or axis_speed <= 1e-9:
                return
            b0 = min(max(0.0, pos0), span)
            k_min = int(math.floor((b0 + axis_speed * dt_start) / span)) + 1
            k_max = int(math.ceil((b0 + axis_speed * dt_end) / span)) - 1
            for k in range(k_min, min(k_max + 1, k_min + MAX_EVENTS)):
                dt = (k * span - b0) / axis_speed
                local = (dt - offset) / rate
                if 0.0 < local < duration:
                    times.add(local)
        _add_bounce_axis(x0, w, speed)
        _add_bounce_axis(y0, h, speed * BOUNCE_Y_RATIO)
    else:
        eps = min(0.001, duration * 0.01)
        def _add_scroll_axis(pos0, size, vel):
            period = 1.0 + size
            if period <= 1e-6 or abs(vel) <= 1e-9:
                return
            u0 = pos0 + size + vel * dt_start
            u1 = pos0 + size + vel * dt_end
            lo, hi = (u0, u1) if u0 <= u1 else (u1, u0)
            k_min = int(math.floor(lo / period)) + 1
            k_max = int(math.ceil(hi / period)) - 1
            for k in range(k_min, min(k_max + 1, k_min + MAX_EVENTS)):
                dt = (k * period - (pos0 + size)) / vel
                local = (dt - offset) / rate
                if 0.0 < local < duration:
                    if local - eps > 0.0:
                        times.add(local - eps)
                    if local + eps < duration:
                        times.add(local + eps)
        if mode in ("scroll_right", "diagonal"):
            _add_scroll_axis(x0, w, speed)
        if mode == "scroll_left":
            _add_scroll_axis(x0, w, -speed)
        if mode in ("scroll_down", "diagonal"):
            _add_scroll_axis(y0, h, speed)
        if mode == "scroll_up":
            _add_scroll_axis(y0, h, -speed)
    return times


def native_points(property_type, points, make_id):
    return {"id": make_id(), "material_id": "", "property_type": property_type,
            "keyframe_list": [{"id": make_id(), "time_offset": t, "values": [v],
                "curveType": "Line", "graphID": "", "left_control": {"x": 0., "y": 0.},
                "right_control": {"x": 0., "y": 0.}} for t, v in points]}


def slice_keyframes(groups, offset, duration, make_id):
    result = []
    for group in groups:
        points = [(k["time_offset"]/1e6, k["values"][0], "linear") for k in group["keyframe_list"]]
        if not points:
            continue
        times = {0., duration}
        times.update(t-offset for t, _, _ in points if offset < t < offset+duration)
        result.append(native_points(group["property_type"],
            [(round(t*1e6), value_at(points, offset+t)) for t in sorted(times)], make_id))
    return result


def value_at(points, time):
    if time <= points[0][0]:
        return points[0][1]
    for (a, av, _), (b, bv, easing) in zip(points, points[1:]):
        if time <= b:
            t = (time - a) / (b - a)
            if easing == "ease_in":
                t *= t
            elif easing == "ease_out":
                t = 1 - (1 - t) ** 2
            elif easing == "ease_in_out":
                t = t * t * (3 - 2 * t)
            return av + (bv - av) * t
    return points[-1][1]


def visual_keyframes(layer, canvas, material, duration, make_id):
    kind = layer.get("type", "")
    motion = get_layer_logo_motion(layer) if kind in ("image", "sticker", "text") else {"mode": "none", "speed": 0.15}
    motion_active = is_logo_motion_active(motion)
    tracks = layer.get("transform", {}).get("keyframes", [])
    if not tracks and not motion_active:
        return []
    supported = {"x", "y", "scale_x", "scale_y", "rotation", "opacity", "alpha", "volume"}
    parsed = {}
    offset, rate = float(layer.get("_keyframe_offset", 0)), float(layer.get("_keyframe_rate", 1))
    if not all(math.isfinite(v) for v in (offset, rate)) or rate < 0:
        raise ValueError("Invalid keyframe clock")
    times = {0., duration}
    if motion_active:
        x0, y0, w, h, is_text = _motion_box(layer, canvas)
        times.update(_motion_sample_times(duration, offset, rate, x0, y0, w, h, motion))
    for track in tracks:
        prop = track.get("property")
        if prop not in supported:
            raise ValueError(f"Unsupported keyframe property: {prop}")
        points = {}
        for point in track.get("keyframes", []):
            t, value = float(point["time"]), float(point["value"])
            easing = point.get("easing", "linear")
            if not all(math.isfinite(v) for v in (t, value)) or t < 0:
                raise ValueError("Invalid keyframe time or value")
            if easing not in ("linear", "ease_in", "ease_out", "ease_in_out"):
                raise ValueError(f"Unsupported keyframe easing: {easing}")
            points[t] = (t, value, easing)
        points = sorted(points.values())
        if not points:
            continue
        parsed[prop] = points
        if rate:
            for a, b in zip(points, points[1:]):
                steps = 16 if b[2] != "linear" else 1
                for i in range(steps + 1):
                    local = (a[0] + (b[0] - a[0]) * i / steps - offset) / rate
                    if 0 < local < duration:
                        times.add(local)
            for point in points:
                local = (point[0] - offset) / rate
                if 0 < local < duration:
                    times.add(local)
    if not parsed and not motion_active:
        return []
    # A logo's scale also moves its centre because CapCap anchors it at the
    # top-left. Recompute all clip fields at the shared sample times.
    samples = {name: {} for name in ("PositionX", "PositionY", "ScaleX", "ScaleY", "Rotation", "Alpha")}
    if "volume" in parsed:
        samples["Volume"] = {}
    for t in sorted(times):
        current = copy.deepcopy(layer)
        transform = current.setdefault("transform", {})
        for prop, points in parsed.items():
            v = value_at(points, offset + t * rate)
            if prop in ("opacity", "alpha", "volume"):
                current["opacity" if prop == "alpha" else prop] = v
            else:
                transform[prop] = v
        if motion_active:
            sx0, sy0, sw, sh, text_layer = _motion_box(current, canvas)
            mx, my = evaluate_logo_motion(sx0, sy0, sw, sh, max(0.0, offset + t * rate), 0.0, motion)
            if text_layer:
                transform["x"] = mx + sw / 2.0
                transform["y"] = my + sh / 2.0
            else:
                transform["x"] = mx * 100.0
                transform["y"] = my * 100.0
        clip = visual_clip(current, canvas, material, framing=current.get("_framing"))
        values = (clip["transform"]["x"], clip["transform"]["y"], clip["scale"]["x"], clip["scale"]["y"],
                  clip["rotation"], clip["alpha"])
        microseconds = round(t * 1e6)
        for name, v in zip(samples, values):
            samples[name][microseconds] = v
        if "Volume" in samples:
            samples["Volume"][microseconds] = max(0., float(current.get("volume", 1)))
    return [native_points("KFType" + name, sorted(points.items()), make_id)
            for name, points in samples.items() if len(set(points.values())) > 1 or
            name == "Volume" or (name == "Alpha" and any(p in parsed for p in ("alpha", "opacity"))) or
            any(p in parsed for p in {"PositionX": ("x",), "PositionY": ("y",), "ScaleX": ("scale_x",),
                                     "ScaleY": ("scale_y",), "Rotation": ("rotation",)}.get(name, ()))]
