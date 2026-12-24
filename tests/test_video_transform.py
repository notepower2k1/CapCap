import os
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
for extra in (str(ROOT), str(ROOT / "app"), str(ROOT / "ui")):
    while extra in sys.path:
        sys.path.remove(extra)
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "app"))
# Keep ui/ ahead of app/ so `from utils...` in ui/main_window.py resolves ui/utils/.
sys.path.insert(0, str(ROOT / "ui"))

from app.video_transform import (
    build_transform_filter,
    is_identity_transform,
    normalize_transform,
    tilt_fill_scale,
)


def test_identity_and_normalization():
    assert is_identity_transform(None) is True
    assert is_identity_transform({}) is True
    assert build_transform_filter({}, 1280, 720) == ("", 1280, 720)

    n = normalize_transform({
        "crop_x": 0.9, "crop_y": -0.2, "crop_w": 0.4, "crop_h": 0.01,
        "zoom": 5.0, "pan_x": -2.0, "pan_y": 2.0,
        "rotate_quad": 95, "tilt_deg": 99.0, "flip_v": True,
    })
    assert n["crop_w"] == 0.4
    assert n["crop_x"] == 0.6  # clamped to 1 - crop_w
    assert n["crop_h"] == 0.05  # min crop height
    assert n["crop_y"] == 0.0
    assert n["zoom"] == 3.0
    assert n["pan_x"] == -1.0 and n["pan_y"] == 1.0
    assert n["rotate_quad"] == 90
    assert n["tilt_deg"] == 45.0
    assert n["flip_v"] is True


def test_filter_chain_dimensions_and_tilt_fill():
    # Crop + rotate 90° swaps source dimensions first, then crops in rotated space.
    chain, w, h = build_transform_filter(
        {"rotate_quad": 90, "crop_x": 0.1, "crop_y": 0.1, "crop_w": 0.5, "crop_h": 0.5},
        1280, 720,
    )
    assert chain.startswith("transpose=1,crop=")
    assert (w, h) == (360, 640)

    # Zoom + pan clamps cleanly and keeps output dimensions identical.
    zoom_chain, zw, zh = build_transform_filter(
        {"zoom": 1.5, "pan_x": 1.0, "pan_y": -1.0}, 1000, 500,
    )
    assert "scale=1500:750,crop=w=1000:h=500:x=500:y=0" == zoom_chain
    assert (zw, zh) == (1000, 500)

    # Tilt fill scale > 1 for non-zero angle.
    assert tilt_fill_scale(1280, 720, 0.0) == 1.0
    assert tilt_fill_scale(1280, 720, 10.0) > 1.08

    # Verify with real FFmpeg: zero black corners when auto_zoom_tilt=True.
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg:
        tilt_chain, tw, th = build_transform_filter(
            {"tilt_deg": 12.0, "auto_zoom_tilt": True}, 640, 360,
        )
        out = subprocess.run(
            [
                ffmpeg, "-v", "error", "-f", "lavfi",
                "-i", "color=c=white:s=640x360:r=1",
                "-vf", tilt_chain, "-frames:v", "1",
                "-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1",
            ],
            capture_output=True, check=True, timeout=15,
        )
        assert (tw, th) == (640, 360)
        # All 4 corners must stay bright white (no black rotation triangles).
        for cx, cy in ((2, 2), (637, 2), (2, 357), (637, 357)):
            off = (cy * 640 + cx) * 3
            assert min(out.stdout[off:off + 3]) > 200, (cx, cy, out.stdout[off:off + 3])

        # Verify crop + rotate90 produces exact rotated-cropped dimensions.
        cr_chain, cw, ch = build_transform_filter(
            {"rotate_quad": 90, "crop_x": 0.0, "crop_y": 0.0, "crop_w": 0.5, "crop_h": 0.5},
            640, 360,
        )
        out2 = subprocess.run(
            [
                ffmpeg, "-v", "error", "-f", "lavfi",
                "-i", "color=c=red:s=640x360:r=1",
                "-vf", cr_chain, "-frames:v", "1",
                "-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1",
            ],
            capture_output=True, check=True, timeout=15,
        )
        assert len(out2.stdout) == cw * ch * 3 == 180 * 320 * 3


def test_mpv_backend_applies_transform_and_suspends_crop_for_edit():
    from ui.utils.media_backend import MpvMediaPlayerBackend

    commands = []
    backend = MpvMediaPlayerBackend.__new__(MpvMediaPlayerBackend)
    backend._is_closed = False
    backend._managed_vf_label = "capcap-managed"
    backend._last_applied_vf_combined = None
    backend._blur_region = None
    backend._mask_region = None
    backend._color_filter_state = {
        "transform": {
            "crop_x": 0.1, "crop_y": 0.1, "crop_w": 0.8, "crop_h": 0.8,
            "zoom": 1.2, "rotate_quad": 0, "tilt_deg": 0.0,
        },
        "suspend_crop_for_edit": False,
    }
    backend.video_view = SimpleNamespace(video_source_width=1000, video_source_height=500)
    backend._player = SimpleNamespace(command=lambda *args: commands.append(args))
    backend._apply_all_filters()
    assert "crop=w=800:h=400" in commands[-1][2]
    assert "scale=960:480" in commands[-1][2]

    # While dragging the crop box, preview shows uncropped frame.
    backend._color_filter_state["suspend_crop_for_edit"] = True
    backend._apply_all_filters()
    assert "crop=w=800:h=400" not in commands[-1][2]
    assert "scale=1200:600" in commands[-1][2]


def test_main_window_transform_state_roundtrip():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    from ui.main_window import VideoTranslatorGUI

    _app = QApplication.instance() or QApplication([])
    gui = VideoTranslatorGUI.__new__(VideoTranslatorGUI)
    gui._video_mirror_horizontal = False
    gui._video_transform = {}
    gui._crop_edit_active = False
    gui._video_filter_preset_key = "original"
    gui._video_filter_intensity = 75
    gui._video_filter_adjust_overrides = {}
    gui._video_filter_user_modified = {}
    gui._get_video_filter_base_values = lambda: {}
    gui._get_video_filter_scaled_values = lambda: {}
    gui._get_video_filter_effective_values = lambda: {}
    gui._normalize_video_filter_preset_key = lambda k: k or "original"
    gui._video_filter_lut_map = lambda: {}
    gui._overlay_stack_order = lambda: ()
    gui._refresh_video_inspector_status = lambda: None
    saved = {}
    gui.current_project_state = SimpleNamespace(
        settings=saved,
        set_setting=lambda k, v: saved.__setitem__(k, v),
    )
    gui.project_service = SimpleNamespace(save_project=lambda s: None)
    applied = []
    gui.media_player = SimpleNamespace(
        backend_name="libmpv",
        set_color_filter_state=lambda s: applied.append(s),
    )
    gui.video_view = SimpleNamespace(
        _rect={"x": 0.1, "y": 0.1, "width": 0.7, "height": 0.8},
        set_crop_edit_enabled=lambda enabled, rect=None: None,
        get_crop_region_normalized=lambda: dict(gui.video_view._rect),
    )

    gui._on_video_transform_rotate90()
    assert gui._video_transform["rotate_quad"] == 90
    assert saved["video_transform"]["rotate_quad"] == 90
    assert gui.get_video_filter_state(for_export=True)["active"] is True

    gui._on_video_transform_crop_toggled(True)
    assert applied[-1]["suspend_crop_for_edit"] is True
    gui._on_video_transform_crop_toggled(False)
    assert gui._video_transform["crop_w"] == 0.7
    assert applied[-1]["suspend_crop_for_edit"] is False

    gui._on_video_transform_reset()
    assert gui._video_transform == {}
    assert saved["video_transform"] == {}


def _make_transform_gui():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    from ui.main_window import VideoTranslatorGUI

    _app = QApplication.instance() or QApplication([])
    gui = VideoTranslatorGUI.__new__(VideoTranslatorGUI)
    gui._test_app = _app
    gui._video_mirror_horizontal = False
    gui._video_transform = {}
    gui._crop_edit_active = False
    gui._video_filter_preset_key = "original"
    gui._video_filter_intensity = 75
    gui._video_filter_adjust_overrides = {}
    gui._video_filter_user_modified = {}
    gui._get_video_filter_base_values = lambda: {}
    gui._get_video_filter_scaled_values = lambda: {}
    gui._get_video_filter_effective_values = lambda: {}
    gui._normalize_video_filter_preset_key = lambda k: k or "original"
    gui._video_filter_lut_map = lambda: {}
    gui._overlay_stack_order = lambda: ()
    gui._refresh_video_inspector_status = lambda: None

    saved = {}
    save_calls = []
    gui.current_project_state = SimpleNamespace(
        settings=saved,
        set_setting=lambda k, v: saved.__setitem__(k, v),
    )

    def _save_project(state):
        save_calls.append(state)

    gui.project_service = SimpleNamespace(save_project=_save_project)
    applied = []
    gui.media_player = SimpleNamespace(
        backend_name="libmpv",
        set_color_filter_state=lambda s: applied.append(s),
    )
    crop_enabled = []
    gui.video_view = SimpleNamespace(
        _rect={"x": 0.1, "y": 0.1, "width": 0.7, "height": 0.8},
        set_crop_edit_enabled=lambda enabled, rect=None: crop_enabled.append(bool(enabled)),
        get_crop_region_normalized=lambda: dict(gui.video_view._rect),
    )
    return gui, saved, save_calls, applied, crop_enabled


def test_transform_slider_defers_persist_until_commit():
    gui, saved, save_calls, applied, _crop_enabled = _make_transform_gui()
    gui._update_video_transform(persist=False, immediate_preview=False, zoom=1.4)
    assert gui._video_transform["zoom"] == 1.4
    assert save_calls == []
    assert "video_transform" not in saved

    gui._commit_video_transform_slider()
    assert len(save_calls) == 1
    assert saved["video_transform"]["zoom"] == 1.4
    assert applied
    assert applied[-1]["transform"]["zoom"] == 1.4


def test_switch_inspector_dismisses_active_crop_edit():
    gui, _saved, _save_calls, applied, crop_enabled = _make_transform_gui()
    checked = []

    class _Btn:
        def blockSignals(self, _flag):
            pass

        def setChecked(self, value):
            checked.append(bool(value))

    gui.video_transform_crop_btn = _Btn()
    gui._crop_edit_active = True
    gui._video_transform = {"crop_x": 0.1, "crop_y": 0.1, "crop_w": 0.7, "crop_h": 0.8}

    class _Stack:
        def __init__(self):
            self.index = 0

        def currentIndex(self):
            return self.index

        def setCurrentIndex(self, index):
            self.index = index

    gui.inspector_stack = _Stack()
    gui.set_inspector_collapsed = lambda _collapsed: None

    gui._switch_inspector("blur")
    assert gui._crop_edit_active is False
    assert crop_enabled[-1] is False
    assert checked == [False]
    assert applied[-1]["suspend_crop_for_edit"] is False


def test_toggle_play_dismisses_active_crop_edit():
    gui, _saved, _save_calls, applied, crop_enabled = _make_transform_gui()
    checked = []

    class _Btn:
        def blockSignals(self, _flag):
            pass

        def setChecked(self, value):
            checked.append(bool(value))

    gui.video_transform_crop_btn = _Btn()
    gui._crop_edit_active = True
    gui.sequence_controller = SimpleNamespace(toggle_play=lambda: True)

    gui.toggle_play()
    assert gui._crop_edit_active is False
    assert crop_enabled[-1] is False
    assert checked == [False]
    assert applied[-1]["suspend_crop_for_edit"] is False


def test_mpv_overlay_ownership_recognizes_crop_overlay():
    from ui.widgets.mpv_video_view import _is_own_overlay_window

    crop = object()
    target = SimpleNamespace(crop_overlay=crop)
    assert _is_own_overlay_window(target, crop) is True
    assert _is_own_overlay_window(target, object()) is False


def test_preview_processor_canvas_and_color_vf_with_transform_lut_and_layout(
    tmp_path, monkeypatch
):
    import video_processor

    from app import preview_processor

    monkeypatch.setattr(video_processor, "get_video_dimensions", lambda _path: (640, 360))
    transform = {
        "rotate_quad": 90,
        "crop_x": 0.0,
        "crop_y": 0.0,
        "crop_w": 0.5,
        "crop_h": 0.5,
    }
    transform_vf = preview_processor._canvas_and_color_vf(
        video_path="dummy.mp4",
        width=None,
        height=None,
        mode="fit",
        fx=0.5,
        fy=0.5,
        state={"transform": transform},
    )
    assert "transpose=1" in transform_vf
    assert "crop=" in transform_vf

    lut_path = tmp_path / "identity_2.cube"
    lut_path.write_text(
        "LUT_3D_SIZE 2\n"
        "0.0 0.0 0.0\n"
        "1.0 0.0 0.0\n"
        "0.0 1.0 0.0\n"
        "1.0 1.0 0.0\n"
        "0.0 0.0 1.0\n"
        "1.0 0.0 1.0\n"
        "0.0 1.0 1.0\n"
        "1.0 1.0 1.0\n",
        encoding="ascii",
    )
    combined_vf = preview_processor._canvas_and_color_vf(
        video_path="dummy.mp4",
        width=None,
        height=None,
        mode="fit",
        fx=0.5,
        fy=0.5,
        state={
            "transform": transform,
            "lut_path": str(lut_path),
            "lut_strength": 0.5,
            "video_layout": {"mode": "blur_fit", "inset": 0.05},
        },
    )
    assert "transpose=1" in combined_vf
    assert "crop=" in combined_vf
    assert "lut3d=" in combined_vf
    assert "blend=all_expr=" in combined_vf

    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg:
        subprocess.run(
            [
                ffmpeg,
                "-v",
                "error",
                "-f",
                "lavfi",
                "-i",
                "color=c=blue:s=640x360:r=1",
                "-vf",
                combined_vf,
                "-frames:v",
                "1",
                "-f",
                "null",
                "-",
            ],
            capture_output=True,
            check=True,
            timeout=30,
        )


def test_embed_ass_subtitles_uses_post_transform_canvas_when_target_missing(
    tmp_path, monkeypatch
):
    import app.video_processor as vp

    video_path = tmp_path / "dummy.mp4"
    video_path.write_bytes(b"not-a-real-video")
    ass_path = tmp_path / "subs.ass"
    ass_path.write_text("[Script Info]\n", encoding="utf-8")
    output_path = tmp_path / "out.mp4"
    ffmpeg_path = tmp_path / "ffmpeg.exe"
    ffmpeg_path.write_bytes(b"")
    png_path = tmp_path / "layer.png"
    png_path.write_bytes(b"\x89PNG\r\n\x1a\n")

    transform = {
        "rotate_quad": 90,
        "crop_x": 0.0,
        "crop_y": 0.0,
        "crop_w": 0.5,
        "crop_h": 0.5,
    }
    commands = []
    append_canvas_sizes = []
    original_append = vp._append_text_image_filter_parts

    def spy_append(
        filter_parts,
        current_label,
        text_image_layers,
        input_start_index,
        video_w=None,
        video_h=None,
    ):
        append_canvas_sizes.append((video_w, video_h))
        return original_append(
            filter_parts,
            current_label,
            text_image_layers,
            input_start_index,
            video_w,
            video_h,
        )

    def fake_run(command, total_duration=None, on_progress=None):
        commands.append(list(command))
        return SimpleNamespace(stderr="")

    monkeypatch.setattr(vp, "_ffmpeg_path", lambda override=None: str(ffmpeg_path))
    monkeypatch.setattr(vp, "get_video_dimensions", lambda _path: (640, 360))
    monkeypatch.setattr(vp, "get_video_duration", lambda _path: 1.0)
    monkeypatch.setattr(vp, "_has_audio_stream", lambda _path: False)
    monkeypatch.setattr(
        vp, "_preferred_h264_encoder_args", lambda *args, **kwargs: ["-c:v", "libx264"]
    )
    monkeypatch.setattr(vp, "_append_text_image_filter_parts", spy_append)
    monkeypatch.setattr(vp, "_run_ffmpeg_command_with_progress", fake_run)

    ok = vp.embed_ass_subtitles(
        str(video_path),
        str(ass_path),
        str(output_path),
        target_width=None,
        target_height=None,
        output_scale_mode="fit",
        video_filter_state={"transform": transform},
        text_image_layers=[
            {
                "path": str(png_path),
                "x": 0.5,
                "y": 0.5,
                "width": 40,
                "height": 20,
                "start": 0.0,
                "end": 0.0,
                "motion": {"mode": "scroll_right", "speed": 0.15},
            }
        ],
    )

    assert ok is True
    assert append_canvas_sizes == [(180, 320)]
    assert len(commands) == 1
    command = commands[0]
    filter_complex = command[command.index("-filter_complex") + 1]
    assert "transpose=1" in filter_complex
    assert "overlay=" in filter_complex
    # Motion offset uses canvas width: 0.15 * 180 = 27.000, not 0.15 * 640 = 96.000.
    assert "27.000" in filter_complex
    assert "96.000" not in filter_complex


def test_resource_package_safe_settings_preserves_v10_keys():
    from app.services.resource_package import _safe_settings

    safe = _safe_settings(
        {
            "video_transform": {"rotate_quad": 90},
            "export_target_lufs": "-14",
            "tts_loudness_balance": False,
            "api_key": "secret",
        }
    )
    assert safe["video_transform"] == {"rotate_quad": 90}
    assert safe["export_target_lufs"] == "-14"
    assert safe["tts_loudness_balance"] is False
    assert "api_key" not in safe
