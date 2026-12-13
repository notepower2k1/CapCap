"""Find recurring, changing lines of text in source-video coordinates."""
from dataclasses import dataclass
from math import isfinite
from statistics import median


def sample_batches(count, fps):
    """Keep the original eight midpoints and inspect both ends before scoring."""
    if count < 3:
        return (), ()
    # Avoid black lead-in/out frames, at most one second from each end.
    edge = min(count // 40, round(fps)) if isfinite(fps) and fps > 0 else count // 40
    initial = {count * (2*i + 1) // 16 for i in range(8)}
    initial.update((edge, count - 1 - edge))
    # Fill the largest unsampled gaps on demand, without duplicate seeks.
    selected = sorted(initial)
    while len(selected) < min(count, 20):
        left, right = max(zip([-1] + selected, selected + [count]),
                          key=lambda pair: pair[1] - pair[0])
        selected.append((left + right) // 2)
        selected.sort()
    return tuple(sorted(initial)), tuple(i for i in selected if i not in initial)


@dataclass(frozen=True)
class Line:
    frame: int
    left: float
    top: float
    right: float
    bottom: float

    @property
    def height(self):
        return self.bottom - self.top

    @property
    def center(self):
        return (self.top + self.bottom) / 2


def _choose_region_with_bounds(lines, samples):
    # Score each baseline by distinct frames, not the number of words on it.
    candidates = []
    for anchor in lines:
        band = [line for line in lines
                if abs(line.center - anchor.center) <= max(.009, anchor.height * .55)
                and .55 <= line.height / anchor.height <= 1.8]
        frames = {line.frame for line in band}
        if len(frames) < max(3, samples // 4):
            continue
        widths = [line.right - line.left for line in band]
        # Reject stationary titles / channel labels with just detector jitter.
        if max(widths) - min(widths) < max(.034, median(widths) * .12):
            continue
        offset = median(abs((line.left + line.right) / 2 - .5) for line in band)
        if offset > .24:
            continue
        score = len(frames) * (1 - offset) * (1.25 if anchor.center >= .55 else 1)
        candidates.append((score, band))
    if not candidates:
        return None
    candidates.sort(key=lambda pair: -pair[0])
    score, best = candidates[0]
    center = median(line.center for line in best)
    height = median(line.height for line in best)
    # Two adjacent rows may be a single bilingual/multiline caption.
    for other_score, other in candidates[1:]:
        distance = abs(median(line.center for line in other) - center)
        if distance > 2.2 * height and other_score >= score * .9:
            return None
    frames = {line.frame for line in best}
    nearby = [line for line in lines if line.frame in frames
              and abs(line.center - center) <= height * 1.85
              and .6 <= line.height / height <= 1.6
              and abs(line.left + line.right - 1) < .46]
    # A single nearby sign should not enlarge the region to a second row.
    nearby = [line for line in nearby if abs(line.center-center) <= .55*height
              or any(other.frame != line.frame and abs(other.center-line.center) < .5*height
                     for other in nearby)]
    # Allow for longer, unsampled lines without cropping individual words.
    margin = max(0., min(.10, min(min(l.left, 1-l.right) for l in nearby) - .045))
    raw_top = min(l.top for l in nearby)
    raw_bottom = max(l.bottom for l in nearby)
    top = max(0., raw_top - height * .4)
    bottom = min(1., raw_bottom + height * .4)
    if bottom - top > .32:
        return None
    region = tuple(round(v, 4) for v in (margin, top, 1-2*margin, bottom-top))
    return region, raw_top, raw_bottom


def choose_region(lines, samples):
    res = _choose_region_with_bounds(lines, samples)
    return res[0] if res else None


def _find_bright_edge(row_luma, indices):
    seen_dark = False
    dark_min = 255.0
    for r in indices:
        luma = float(row_luma[r])
        if luma <= 14.0:
            seen_dark = True
            dark_min = min(dark_min, luma)
        elif seen_dark and luma >= max(20.0, dark_min + 18.0):
            return r
    return None


def clamp_region_to_letterbox(region, raw_top, raw_bottom, row_luma):
    """Clamp vertical padding so subtitle regions in dark letterbox bars do not bleed into the scene."""
    if row_luma is None or len(row_luma) < 16:
        return region
    H = len(row_luma)
    x, top, w, reg_h = region
    bottom = top + reg_h

    r_top = max(0, int(top * H))
    r_raw_top = min(H - 1, max(r_top, int(round(raw_top * H))))
    if r_raw_top > r_top + 1:
        edge = _find_bright_edge(row_luma, range(r_raw_top, r_top - 1, -1))
        if edge is not None:
            top = min(raw_top, (edge + 2) / H)

    r_bottom = min(H - 1, int(round(bottom * H)))
    r_raw_bottom = max(0, min(r_bottom, int(raw_bottom * H)))
    if r_bottom > r_raw_bottom + 1:
        edge = _find_bright_edge(row_luma, range(r_raw_bottom, r_bottom + 1))
        if edge is not None:
            bottom = max(raw_bottom, (edge - 1) / H)

    if bottom <= top:
        return region
    return tuple(round(v, 4) for v in (x, top, w, bottom - top))


def frame_lines(image, boxes, frame):
    h, w = image.shape[:2]
    if boxes is None:
        return []
    lines = []
    for box in boxes:
        x, y = box.min(axis=0)
        right, bottom = box.max(axis=0)
        if .012 <= (bottom-y)/h <= .13 and right-x > (bottom-y)*1.1:
            lines.append(Line(frame, float(x/w), float(y/h), float(right/w), float(bottom/h)))
    # Group word boxes into a single row before comparing lengths.
    merged = []
    for line in sorted(lines, key=lambda item: item.left):
        for i, prev in enumerate(merged):
            if (abs(line.center-prev.center) < .45 * min(line.height, prev.height)
                    and line.left - prev.right < .075):
                merged[i] = Line(frame, prev.left, min(prev.top, line.top),
                                 max(prev.right, line.right), max(prev.bottom, line.bottom))
                break
        else:
            merged.append(line)
    return [line for line in merged if line.right-line.left >= .075]


def detect_region(path, cancelled=lambda: False):
    import cv2
    import numpy as np
    from ocr_processor import _open_video, _load_ocr_engine, _get_lock

    cap = _open_video(path)
    try:
        count = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
        if count < 3 or cancelled():
            return None
        engine = _load_ocr_engine(backend="rapidocr")
        lines, samples = [], 0
        row_luma_sum, row_luma_count = None, 0
        for batch in sample_batches(count, cap.get(cv2.CAP_PROP_FPS)):
            for index in batch:
                if cancelled():
                    return None
                if not cap.set(cv2.CAP_PROP_POS_FRAMES, index):
                    continue
                ok, image = cap.read()
                if not ok:
                    continue
                samples += 1
                scale = 960 / max(image.shape[:2])
                if scale < 1:
                    image = cv2.resize(image, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
                gray_row = (cv2.cvtColor(image, cv2.COLOR_BGR2GRAY) if image.ndim == 3 else image).mean(axis=1)
                if row_luma_sum is None:
                    row_luma_sum = gray_row.astype(np.float64, copy=True)
                    row_luma_count = 1
                elif len(row_luma_sum) == len(gray_row):
                    row_luma_sum += gray_row
                    row_luma_count += 1
                # RapidOCR reuses mutable preprocessing buffers across calls.
                with _get_lock():
                    if cancelled():
                        return None
                    boxes = engine.text_det(image).boxes
                lines.extend(frame_lines(image, boxes, index))
            chosen = _choose_region_with_bounds(lines, samples)
            if chosen is not None:
                region, raw_top, raw_bottom = chosen
                if row_luma_count > 0:
                    region = clamp_region_to_letterbox(
                        region, raw_top, raw_bottom, row_luma_sum / row_luma_count
                    )
                return region
        return None
    finally:
        cap.release()
