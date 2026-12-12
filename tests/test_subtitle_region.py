import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from services.subtitle_region import Line, choose_region, detect_region, frame_lines, sample_batches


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
