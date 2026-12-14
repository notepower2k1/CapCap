import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
import video_processor as vp  # noqa: E402


def _r(x=0.1, y=0.8, w=0.8, h=0.12, start=0.0, end=0.0):
    return {"x": x, "y": y, "width": w, "height": h, "start": start, "end": end}


def _build(regions):
    return vp._build_blur_filter_chain(regions, 1280, 720)


def test_many_windows_single_branch():
    chain = _build([_r(start=i * 2.0, end=i * 2.0 + 1.0) for i in range(300)])
    assert chain.count("boxblur") == 1
    assert chain.count("overlay=") == 1
    assert chain.count("between(") == 300


def test_touching_and_overlapping_merge():
    chain = _build([_r(start=1, end=2), _r(start=2, end=3), _r(start=2.5, end=4)])
    assert chain.count("between(") == 1
    assert "between(t,1.000,4.000)" in chain


def test_always_active_has_no_enable():
    chain = _build([_r(start=1, end=2), _r()])
    assert "enable" not in chain
    assert chain.count("boxblur") == 1


def test_two_rectangles_two_branches():
    chain = _build([_r(start=1, end=2), _r(x=0.2, y=0.1, start=3, end=4)])
    assert chain.count("boxblur") == 2
    for label in ("[tmp0]", "[tmp1]", "[blur0]", "[blur1]", "[b0]"):
        assert label in chain
    assert "split=3[main][tmp0][tmp1]" in chain
    assert "[main][blur0]overlay=" in chain and "[b0][blur1]overlay=" in chain


def test_single_timed_region_exact_string():
    expected = (
        "format=yuv420p,split=2[main][tmp0];"
        "[tmp0]crop=w=1024:h=86:x=128:y=576,boxblur=20:3:20:3[blur0];"
        "[main][blur0]overlay=128:576:enable='between(t,1.000,2.000)'"
    )
    assert _build([_r(start=1, end=2)]) == expected
