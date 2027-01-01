from contextlib import contextmanager
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
_UI_IMPORT_PATHS = [str(ROOT / "ui"), str(ROOT / "app"), str(ROOT)]


@contextmanager
def _ui_import_paths():
    """Temporarily match ui/main_window.py path order (ui before app) without leaking sys.path."""
    original = list(sys.path)
    sys.path[:] = _UI_IMPORT_PATHS + [p for p in sys.path if p not in _UI_IMPORT_PATHS]
    try:
        yield
    finally:
        sys.path[:] = original


with _ui_import_paths():
    import video_processor as vp  # noqa: E402


def _r(x=0.1, y=0.8, w=0.8, h=0.12, start=0.0, end=0.0):
    return {"x": x, "y": y, "width": w, "height": h, "start": start, "end": end}


def _build(regions):
    return vp._build_blur_filter_chain(regions, 1280, 720)


def test_many_windows_single_branch():
    chain = _build([_r(start=i * 2.0, end=i * 2.0 + 1.0) for i in range(300)])
    assert chain.count("gblur") == 1
    assert chain.count("alphamerge") == 1
    assert chain.count("overlay=") == 1
    # enable is placed on both gblur (skip CPU work) and overlay.
    assert chain.count("between(") == 600


def test_touching_and_overlapping_merge():
    chain = _build([_r(start=1, end=2), _r(start=2, end=3), _r(start=2.5, end=4)])
    assert chain.count("between(") == 2
    assert chain.count("between(t,1.000,4.000)") == 2


def test_always_active_has_no_enable():
    chain = _build([_r(start=1, end=2), _r()])
    assert "enable" not in chain
    assert chain.count("gblur") == 1


def test_two_rectangles_two_branches():
    chain = _build([_r(start=1, end=2), _r(x=0.2, y=0.1, start=3, end=4)])
    assert chain.count("gblur") == 2
    for label in ("[tmp0]", "[tmp1]", "[blur0]", "[blur1]", "[b0]"):
        assert label in chain
    assert "split=3[main][tmp0][tmp1]" in chain
    assert "[main][blur0]overlay=" in chain and "[b0][blur1]overlay=" in chain


def test_single_timed_region_exact_string():
    expected = (
        "format=yuv420p,split=2[main][tmp0];"
        "[tmp0]crop=w=1024:h=86:x=128:y=576,gblur=sigma=18.0:enable='between(t,1.000,2.000)',format=yuv420p[bl0];"
        "color=c=white:s=992x54:r=30,format=gray,pad=1024:86:16:16:black,boxblur=8:2,trim=end_frame=1,loop=-1:size=1:start=0[mk0];"
        "[bl0][mk0]alphamerge[blur0];"
        "[main][blur0]overlay=128:576:shortest=1:enable='between(t,1.000,2.000)'"
    )
    assert _build([_r(start=1, end=2)]) == expected


def test_delogo_clamps_frame_border_and_renders_with_ffmpeg():
    import shutil
    import subprocess

    # Region touching top-left border (0, 0) must clamp to x=1, y=1 for delogo.
    chain = _build([dict(_r(x=0.0, y=0.0, w=0.2, h=0.1, start=1, end=2), delogo=True)])
    assert chain == "format=yuv420p,delogo=x=1:y=1:w=256:h=72:enable='between(t,1.000,2.000)'"

    # Mixed delogo + Gaussian blur runs delogo first then grouped gblur.
    mixed = _build([
        dict(_r(x=0.0, y=0.0, w=0.2, h=0.1, start=1, end=2), delogo=True),
        _r(start=3, end=4),
    ])
    assert "format=yuv420p,delogo=x=1:y=1:w=256:h=72:enable='between(t,1.000,2.000)',split=2" in mixed
    assert "gblur=" in mixed and "alphamerge" in mixed

    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg:
        out = subprocess.run(
            [
                ffmpeg, "-v", "error", "-f", "lavfi",
                "-i", "color=c=gray:s=640x360:r=1",
                "-filter_complex",
                f"[0:v]drawbox=x=100:y=100:w=40:h=20:color=white:t=fill,"
                + vp._build_blur_filter_chain(
                    [dict(x=0.14, y=0.25, width=0.1, height=0.1, start=0, end=2, delogo=True)],
                    640, 360,
                )
                + "[out]",
                "-map", "[out]", "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1",
            ],
            capture_output=True, check=True, timeout=15,
        )
        # Center of previously white box (120, 110) must be blended back to gray.
        off = (110 * 640 + 120) * 3
        r, g, b = out.stdout[off:off + 3]
        assert max(r, g, b) < 160, (r, g, b)


def test_blur_mode_switch_survives_preview_region_resync():
    import os
    from types import SimpleNamespace
    from PySide6.QtCore import QRectF
    from PySide6.QtWidgets import QApplication, QCheckBox, QComboBox, QLabel, QSlider
    from app.layers.blur import BlurLayer
    from app.layers.sync_bridge import sync_blur_regions_to_layers
    from app.layers.timeline import Timeline
    with _ui_import_paths():
        from ui.main_window import VideoTranslatorGUI
        from ui.utils.media_backend import MpvMediaPlayerBackend

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    _app = QApplication.instance() or QApplication([])

    tl = Timeline(duration=30.0)
    sync_blur_regions_to_layers(tl, [{
        "x": 0.1, "y": 0.8, "width": 0.5, "height": 0.12,
        "start": 0.5, "end": 25.0,
        "blur_strength": 20.0, "blur_opacity": 1.0,
        "pixelate": False, "pixelate_size": 12, "delogo": False,
    }])
    track = next(tr for tr in tl.tracks if tr.name == "B1")
    original_id = track.layers[0].id

    applied = []
    persisted = []
    scheduled = []
    gui = VideoTranslatorGUI.__new__(VideoTranslatorGUI)
    gui.timeline = SimpleNamespace(_timeline=tl, _selected_layer_id=original_id)
    gui.video_view = SimpleNamespace(
        blur_overlay=SimpleNamespace(_regions=[QRectF(0.1, 0.8, 0.5, 0.12)]),
        set_blur_regions_normalized=lambda payload: None,
    )
    gui.persist_project_blur_state = lambda regions=None: persisted.append(regions)
    gui.apply_preview_blur_region = lambda regions=None, force=False: applied.append(regions)
    gui.schedule_timeline_project_persist = lambda **kwargs: scheduled.append(kwargs)
    gui._switch_inspector = lambda _name: None
    gui._wire_layer_timing_controls = lambda _name: None
    gui.blur_inspector_mode_combo = QComboBox()
    gui.blur_inspector_mode_combo.addItem("Blur", "blur")
    gui.blur_inspector_mode_combo.addItem("Pixelate", "pixelate")
    gui.blur_inspector_mode_combo.addItem("Delogo", "delogo")
    gui.blur_inspector_radius_slider = QSlider()
    gui.blur_inspector_opacity_slider = QSlider()
    gui.blur_inspector_pixel_size_slider = QSlider()
    gui.blur_inspector_pixelate_cb = QCheckBox()
    gui.blur_inspector_radius_value_label = QLabel()
    gui.blur_inspector_opacity_value_label = QLabel()
    gui.blur_inspector_pixel_size_value_label = QLabel()

    gui._show_blur_inspector_for_track(track, track.layers[0])

    # 1. Switch to delogo.
    gui.blur_inspector_mode_combo.setCurrentIndex(2)
    assert track.layers[0].delogo is True
    assert track.layers[0].pixelate is False
    assert persisted[-1][0]["start"] == 0.5 and persisted[-1][0]["end"] == 25.0
    assert scheduled[-1] == {"blur_state": True}

    # 2. Simulate dragging/resizing the region on preview while delogo is active.
    sync_blur_regions_to_layers(tl, [{
        "x": 0.15, "y": 0.82, "width": 0.5, "height": 0.12,
        "start": 0.5, "end": 25.0,
        "blur_strength": 20.0, "blur_opacity": 1.0,
        "pixelate": False, "pixelate_size": 12, "delogo": True,
    }])
    assert track.layers[0].id == original_id

    # 3. Switching back to pixelate and then blur must still work.
    backend = MpvMediaPlayerBackend.__new__(MpvMediaPlayerBackend)
    backend.video_view = SimpleNamespace(video_source_width=1032, video_source_height=576)

    gui.blur_inspector_mode_combo.setCurrentIndex(1)
    assert track.layers[0].delogo is False
    assert track.layers[0].pixelate is True
    backend._blur_region = applied[-1]
    assert "scale=" in backend._build_blur_body()
    assert "delogo=" not in backend._build_blur_body()

    gui.blur_inspector_mode_combo.setCurrentIndex(0)
    assert track.layers[0].delogo is False
    assert track.layers[0].pixelate is False
    backend._blur_region = applied[-1]
    assert "gblur=" in backend._build_blur_body()
    assert "delogo=" not in backend._build_blur_body()


def test_export_blur_supports_pixelate_opacity_and_strength():
    import shutil
    import subprocess
    # Pixelate mode uses nearest-neighbor down/upscale and respects opacity.
    pix_chain = vp._build_blur_filter_chain(
        [dict(_r(start=1, end=2), pixelate=True, pixelate_size=10, blur_opacity=0.6)],
        1280, 720,
    )
    assert "flags=neighbor" in pix_chain
    assert "colorchannelmixer=aa=0.600" in pix_chain
    assert "gblur=" not in pix_chain

    # Gaussian blur honors explicit blur_strength and applies opacity after alphamerge.
    gblur_chain = vp._build_blur_filter_chain(
        [dict(_r(start=1, end=2), blur_strength=10, blur_opacity=0.5)],
        1280, 720,
    )
    assert "gblur=sigma=9.0" in gblur_chain
    assert "alphamerge,colorchannelmixer=aa=0.500" in gblur_chain

    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg:
        for extra in (
            {"pixelate": True, "pixelate_size": 12, "blur_opacity": 0.7},
            {"blur_strength": 10, "blur_opacity": 0.5},
        ):
            chain = vp._build_blur_filter_chain(
                [dict(x=0.2, y=0.2, width=0.3, height=0.3, start=0, end=2, **extra)],
                640, 360,
            )
            subprocess.run(
                [
                    ffmpeg, "-v", "error", "-f", "lavfi",
                    "-i", "color=c=gray:s=640x360:r=1",
                    "-filter_complex", f"[0:v]{chain}[out]",
                    "-map", "[out]", "-frames:v", "1", "-f", "null", "-",
                ],
                capture_output=True, check=True, timeout=15,
            )
