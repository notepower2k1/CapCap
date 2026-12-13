import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from services.subtitle_region import (
    Line,
    choose_region,
    choose_region_candidates,
    clamp_region_to_letterbox,
    detect_region,
    detect_region_candidates,
    frame_lines,
    sample_batches,
)


def test_sample_ends_before_early_exit_and_keep_midpoints():
    first, extra = sample_batches(9772, 30)
    assert (first[0], first[-1]) == (30, 9741)
    assert first[1:-1] == tuple(int(9772 * ((i+.5)/8)) for i in range(8))
    assert len(first) == len(extra) == 10


def test_short_and_unknown_fps_samples_are_unique_and_in_bounds():
    for count in [*range(3, 101), 9000]:
        for fps in (0, float("nan"), 29.97, 60):
            first, extra = sample_batches(count, fps)
            assert len(set(first + extra)) == len(first + extra) == min(count, 20)
            assert all(0 <= i < count for i in first + extra)
            assert first[0] <= count // 40
            assert first[-1] >= count - 1 - count // 40


def captions(y, widths):
    return [Line(i, .5-w/2, y, .5+w/2, y+.05) for i, w in enumerate(widths)]


def test_reject_title_watermark_jitter_and_single_sign():
    title = captions(.12, [.4, .401, .397, .392, .4, .414])
    logo = [Line(i, .01, .02, .17, .07) for i in range(8)]
    noise = [Line(1, .1, .74, .88, .79)]
    assert choose_region(title + logo + noise, 8) is None
    main = captions(.83, [.4, .13, .33, .42, .21])
    assert choose_region(title + logo + noise + main, 8) == (.1, .81, .8, .09)


def test_multiline_top_and_ambiguous_lines():
    main = captions(.12, [.4, .13, .33, .42, .21])
    assert choose_region(main + captions(.18, [.3, .32, .16]), 8) == (.1, .1, .8, .15)
    assert choose_region(main + captions(.34, [.32, .16, .31, .23, .4]), 8) is None


def test_merge_words():
    boxes = np.array([[[30, 80], [45, 85]], [[50, 80], [70, 85]]])
    assert frame_lines(np.zeros((100, 100)), boxes, 1) == [Line(1, .3, .8, .7, .85)]


def test_sampling_bounded_releases_capture_and_skips_recognition():
    cap, engine = MagicMock(), MagicMock()
    cap.get.return_value = 2000
    cap.read.return_value = True, np.zeros((1080, 1920, 3), dtype=np.uint8)
    engine.text_det.return_value.boxes = None
    with patch("ocr_processor._open_video", return_value=cap), patch(
            "ocr_processor._load_ocr_engine", return_value=engine):
        assert detect_region("fixture") is None
        assert engine.text_det.call_count == 20
        assert engine.text_det.call_args.args[0].shape == (540, 960, 3)
        engine.assert_not_called()
        cap.release.assert_called_once()
        assert detect_region("fixture", lambda: True) is None
        assert cap.release.call_count == 2
        assert cap.read.call_count == 20


def test_clamp_bottom_letterbox_prevents_bright_scene_bleed():
    H = 536
    bar_start = int(round(0.91 * H))
    row_luma = np.full(H, 55.0, dtype=np.float64)
    row_luma[bar_start:] = 2.0
    region = (0.1, 0.8907, 0.8, 0.0943)  # bottom = 0.9850
    clamped = clamp_region_to_letterbox(region, raw_top=0.9160, raw_bottom=0.9600, row_luma=row_luma)
    x, top, w, reg_h = clamped
    assert (x, w) == (0.1, 0.8)
    assert 0.91 <= top <= 0.9160
    assert round(top + reg_h, 4) == 0.9850


def test_clamp_top_letterbox_prevents_bright_scene_bleed():
    H = 540
    bar_end = int(0.12 * H) + 1
    row_luma = np.full(H, 60.0, dtype=np.float64)
    row_luma[:bar_end] = 2.0
    region = (0.1, 0.016, 0.8, 0.124)  # bottom = 0.140
    clamped = clamp_region_to_letterbox(region, raw_top=0.04, raw_bottom=0.10, row_luma=row_luma)
    x, top, w, reg_h = clamped
    assert (x, top, w) == (0.1, 0.016, 0.8)
    assert 0.10 <= round(top + reg_h, 4) <= 0.12


def test_clamp_uniform_non_letterbox_unchanged():
    region = (0.1, 0.81, 0.8, 0.09)
    bright = np.full(540, 55.0, dtype=np.float64)
    dark = np.full(540, 5.0, dtype=np.float64)
    assert clamp_region_to_letterbox(region, raw_top=0.83, raw_bottom=0.88, row_luma=bright) == region
    assert clamp_region_to_letterbox(region, raw_top=0.83, raw_bottom=0.88, row_luma=dark) == region


def test_detect_region_clamps_letterbox_padding_end_to_end():
    import cv2

    cap, engine = MagicMock(), MagicMock()
    cap.get.side_effect = lambda prop: 200 if prop == cv2.CAP_PROP_FRAME_COUNT else 30.0
    frame = np.full((576, 1032, 3), 55, dtype=np.uint8)
    frame[524:, :] = 2  # letterbox bar starts at 524/576 = 0.9097
    cap.read.return_value = True, frame

    widths = [180, 320, 240, 410, 290, 360, 210, 390, 260, 340]
    call_idx = {"i": 0}

    def fake_text_det(image):
        h, w = image.shape[:2]  # resized to (536, 960)
        width = widths[call_idx["i"] % len(widths)]
        call_idx["i"] += 1
        x1 = (w - width) / 2
        x2 = (w + width) / 2
        y1 = 0.9160 * h
        y2 = 0.9580 * h
        result = MagicMock()
        result.boxes = [np.array([[x1, y1], [x2, y1], [x2, y2], [x1, y2]], dtype=np.float32)]
        return result

    engine.text_det.side_effect = fake_text_det
    with patch("ocr_processor._open_video", return_value=cap), patch(
            "ocr_processor._load_ocr_engine", return_value=engine), patch(
            "services.subtitle_region.clamp_region_to_letterbox",
            wraps=clamp_region_to_letterbox) as spy_clamp:
        region = detect_region("fixture")
    spy_clamp.assert_called_once()
    assert region is not None
    _, top, _, reg_h = region
    assert 0.9097 <= top <= 0.9160
    assert round(top + reg_h, 4) == round(0.9580 + (0.9580 - 0.9160) * 0.4, 4)
    cap.release.assert_called_once()


def test_choose_region_candidates_discovers_narrator_and_drama_caption():
    narrator = captions(.83, [.40, .20, .34, .42, .25])
    drama = [
        Line(5, .06, .70, .20, .74),
        Line(6, .06, .70, .30, .74),
        Line(7, .06, .70, .24, .74),
    ]
    candidates = choose_region_candidates(narrator + drama, 10)
    assert len(candidates) == 2
    assert [c["label"] for c in candidates] == ["Bottom center", "Bottom left"]


def test_blur_rect_tighter_than_ocr_rect_for_centered_captions():
    narrator = captions(.83, [.40, .20, .34, .42, .25])
    candidates = choose_region_candidates(narrator, 10)
    assert len(candidates) == 1
    ocr_rect = candidates[0]["ocr_rect"]
    blur_rect = candidates[0]["blur_rect"]
    assert blur_rect[2] < ocr_rect[2]
    assert blur_rect[3] < ocr_rect[3]


def test_detect_region_candidates_clamps_both_rects_inside_letterbox():
    import cv2

    cap, engine = MagicMock(), MagicMock()
    cap.get.side_effect = lambda prop: 200 if prop == cv2.CAP_PROP_FRAME_COUNT else 30.0
    frame = np.full((576, 1032, 3), 55, dtype=np.uint8)
    frame[524:, :] = 2  # letterbox bar starts at 524/576 = 0.9097
    cap.read.return_value = True, frame

    widths = [180, 320, 240, 410, 290, 360, 210, 390, 260, 340]
    call_idx = {"i": 0}

    def fake_text_det(image):
        h, w = image.shape[:2]
        width = widths[call_idx["i"] % len(widths)]
        call_idx["i"] += 1
        x1 = (w - width) / 2
        x2 = (w + width) / 2
        y1 = 0.9160 * h
        y2 = 0.9580 * h
        result = MagicMock()
        result.boxes = [np.array([[x1, y1], [x2, y1], [x2, y2], [x1, y2]], dtype=np.float32)]
        return result

    engine.text_det.side_effect = fake_text_det
    with patch("ocr_processor._open_video", return_value=cap), patch(
            "ocr_processor._load_ocr_engine", return_value=engine), patch(
            "services.subtitle_region.clamp_region_to_letterbox",
            wraps=clamp_region_to_letterbox) as spy_clamp:
        candidates = detect_region_candidates("fixture")
    assert spy_clamp.call_count == 4
    assert len(candidates) == 1
    ocr_rect = candidates[0]["ocr_rect"]
    blur_rect = candidates[0]["blur_rect"]
    assert 0.9097 <= ocr_rect[1] <= 0.9160
    assert 0.9097 <= blur_rect[1] <= 0.9160
    assert blur_rect[2] < ocr_rect[2]
    assert blur_rect[3] < ocr_rect[3]
    cap.release.assert_called_once()


def test_choose_region_candidates_keeps_overlapping_x_distinct_vertical_regions():
    # Reproduces SaveTik.io_7667559517269314867.mp4 geometry:
    # Band A (Bottom center) and Band B (Bottom left) overlap horizontally (0.343 > 0.276)
    # on different frames and separate rows.
    widths_a = [0.22, 0.28, 0.35, 0.469, 0.30, 0.25, 0.38, 0.42]
    band_a = [
        Line(i, 0.5105 - w / 2, 0.916, 0.5105 + w / 2, 0.985)
        for i, w in enumerate(widths_a)
    ]
    rights_b = [0.18, 0.24, 0.343, 0.28]
    band_b = [
        Line(8 + i, 0.047, 0.830, r, 0.899)
        for i, r in enumerate(rights_b)
    ]
    candidates = choose_region_candidates(band_a + band_b, 20)
    assert [c["label"] for c in candidates] == ["Bottom center", "Bottom left"]


def test_choose_region_candidates_collapses_cooccurring_centered_bilingual_pair():
    line1 = captions(0.80, [0.40, 0.20, 0.34, 0.42, 0.25, 0.36])
    line2 = captions(0.86, [0.38, 0.18, 0.30, 0.40, 0.24, 0.32])
    candidates = choose_region_candidates(line1 + line2, 10)
    assert len(candidates) == 1
    assert candidates[0]["label"] == "Bottom center"

