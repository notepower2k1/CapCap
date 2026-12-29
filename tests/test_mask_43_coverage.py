"""Mask coverage on 4:3, anamorphic, and letterboxed/pillarboxed videos."""
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[1]
for _directory in (ROOT, ROOT / "app", ROOT / "ui"):
    if str(_directory) not in sys.path:
        sys.path.insert(0, str(_directory))

FFMPEG = ROOT / "bin" / "ffmpeg" / "ffmpeg.exe"
FFPROBE = ROOT / "bin" / "ffmpeg" / "ffprobe.exe"
MPV_DLL = ROOT / "bin" / "mpv" / "libmpv-2.dll"


def _make_video(path: Path, width: int, height: int, sar: str | None = None):
    command = [
        str(FFMPEG), "-v", "error", "-y",
        "-f", "lavfi", "-i", f"color=c=blue:s={width}x{height}:d=1:r=5",
    ]
    if sar:
        command += ["-vf", f"setsar={sar}"]
    command += [
        "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
        "-an", str(path),
    ]
    subprocess.run(command, check=True, capture_output=True, timeout=30)


def _render_first_frame(video: Path, chain: str, width: int, height: int) -> bytes:
    result = subprocess.run(
        [
            str(FFMPEG), "-v", "error", "-i", str(video),
            "-filter_complex", chain, "-map", "[m0]",
            "-frames:v", "1", "-pix_fmt", "rgb24", "-f", "rawvideo", "pipe:1",
        ],
        capture_output=True, check=True, timeout=30,
    )
    if len(result.stdout) != width * height * 3:
        raise AssertionError(f"unexpected frame size {len(result.stdout)}")
    return result.stdout


def _count_uncovered_red(frame: bytes) -> int:
    uncovered = 0
    for offset in range(0, len(frame), 3):
        red, green, blue = frame[offset:offset + 3]
        if not (red > 160 and green < 90 and blue < 90):
            uncovered += 1
    return uncovered


_NATIVE_PROBE = r'''
import json
import os
import sys
import time

ROOT = sys.argv[1]
VIDEOS = json.loads(sys.argv[2])
for directory in (ROOT, os.path.join(ROOT, "app"), os.path.join(ROOT, "ui")):
    if directory not in sys.path:
        sys.path.insert(0, directory)

from PySide6.QtWidgets import QApplication, QWidget
from ui.widgets.mpv_video_view import MpvVideoView
from ui.utils.media_backend import MpvMediaPlayerBackend, prepare_mpv_bundle

prepare_mpv_bundle()
app = QApplication.instance() or QApplication([])

for name, video_path in VIDEOS.items():
    container = QWidget()
    container.resize(642, 482)
    view = MpvVideoView(container, native_surface=False)
    view.resize(642, 482)
    container.show()
    view.show()
    app.processEvents()
    backend = MpvMediaPlayerBackend(view)
    backend.setSource(video_path)

    deadline = time.time() + 15.0
    while time.time() < deadline:
        app.processEvents()
        time.sleep(0.02)
        vp = getattr(backend._player, "video_params", None)
        if (
            view.video_source_width > 0
            and view.video_source_height > 0
            and view.video_display_width > 0
            and view.video_display_height > 0
            and isinstance(vp, dict)
            and int(vp.get("dw") or 0) > 0
            and int(vp.get("dh") or 0) > 0
            and view.video_display_width == int(vp.get("dw") or 0)
            and view.video_display_height == int(vp.get("dh") or 0)
        ):
            break

    dims = [
        view.video_source_width,
        view.video_source_height,
        view.video_display_width,
        view.video_display_height,
    ]
    osd = getattr(backend._player, "osd_dimensions", None) or {}
    backend.set_mask_region([
        dict(x=0.0, y=0.0, width=1.0, height=1.0, color="#FF0000", opacity=1.0)
    ])
    vf = backend._last_applied_vf_combined or ""
    time.sleep(0.35)
    for _ in range(25):
        app.processEvents()
        time.sleep(0.02)
    shot = backend._player.command("screenshot-raw")
    data = bytes(shot["data"])
    width = int(shot["w"])
    height = int(shot["h"])
    stride = int(shot["stride"])
    red = 0
    uncovered = 0
    for y in range(height):
        row = y * stride
        for x in range(width):
            offset = row + x * 4
            blue, green, red_channel, _alpha = data[offset:offset + 4]
            if red_channel > 150 and green < 100 and blue < 100:
                red += 1
            else:
                uncovered += 1
    result = {
        "dims": dims,
        "osd": {key: osd.get(key) for key in ("ml", "mr", "mt", "mb")},
        "vf": vf,
        "shot": [width, height],
        "format": shot.get("format"),
        "red": red,
        "uncovered": uncovered,
    }
    print("RESULT " + json.dumps({name: result}), flush=True)
    backend.close()
    view.close()
    container.close()
    app.processEvents()

sys.exit(0)
'''


@unittest.skipUnless(FFMPEG.is_file() and FFPROBE.is_file(), "Bundled FFmpeg/ffprobe required")
class Mask43CoverageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tempdir = tempfile.TemporaryDirectory(prefix="capcap-mask43-")
        cls.folder = Path(cls.tempdir.name)
        cls.videos = {
            "sq": cls.folder / "square_960x720.mp4",
            "pal": cls.folder / "pal_720x576.mp4",
            "ntsc": cls.folder / "ntsc_720x480.mp4",
        }
        _make_video(cls.videos["sq"], 960, 720)
        _make_video(cls.videos["pal"], 720, 576, sar="16/15")
        _make_video(cls.videos["ntsc"], 720, 480, sar="8/9")

    @classmethod
    def tearDownClass(cls):
        cls.tempdir.cleanup()

    def test_build_mask_filter_chain_solid_uses_live_drawbox(self):
        from app.video_processor import _build_mask_filter_chain

        chain = _build_mask_filter_chain(
            [dict(x=0.0, y=0.0, width=1.0, height=1.0, mode="solid", color="#f00", opacity=0.25)],
            960, 720,
        )
        self.assertTrue(chain.startswith("[0:v]drawbox="), chain)
        self.assertTrue(chain.endswith("[m0]"), chain)
        self.assertIn("iw*0.000000", chain)
        self.assertIn("ih*0.000000", chain)
        self.assertIn("w=ceil(iw*1.000000)", chain)
        self.assertIn("h=ceil(ih*1.000000)", chain)
        self.assertIn("color=0xff0000@0.250", chain)
        self.assertIn(":t=fill", chain)
        self.assertNotIn("color=c=", chain)
        self.assertNotIn("overlay=", chain)

        masked_opacity = _build_mask_filter_chain(
            [dict(x=0.1, y=0.2, width=0.3, height=0.4, mode="solid", color="#000", mask_opacity=0.5)],
            960, 720,
        )
        self.assertIn("color=0x000000@0.500", masked_opacity)

        multi = _build_mask_filter_chain(
            [
                dict(x=0.0, y=0.0, width=0.5, height=0.5, mode="solid", color="#FF0000"),
                dict(x=0.5, y=0.5, width=0.5, height=0.5, mode="solid", color="#00FF00"),
            ],
            960, 720,
        )
        self.assertIn("[0:v]drawbox=", multi)
        self.assertIn("[m0];[m0]drawbox=", multi)
        self.assertTrue(multi.endswith("[m1]"), multi)

    def test_build_mask_filter_chain_covers_full_frame_real_ffmpeg(self):
        from app.video_processor import _build_mask_filter_chain

        cases = (
            ("sq", self.videos["sq"], 960, 720, 960, 720),
            ("pal", self.videos["pal"], 720, 576, 720, 576),
            ("ntsc", self.videos["ntsc"], 720, 480, 720, 480),
            # Stale/smaller dimensions must not leave uncovered pixels.
            ("stale", self.videos["sq"], 720, 540, 960, 720),
        )
        for name, video, arg_w, arg_h, frame_w, frame_h in cases:
            with self.subTest(name=name):
                chain = _build_mask_filter_chain(
                    [dict(x=0.0, y=0.0, width=1.0, height=1.0, mode="solid", color="#FF0000", opacity=1.0)],
                    arg_w, arg_h,
                )
                frame = _render_first_frame(video, chain, frame_w, frame_h)
                self.assertEqual(_count_uncovered_red(frame), 0)

    def test_get_video_display_dimensions_anamorphic_and_coded_dimensions(self):
        from app.video_processor import get_video_dimensions, get_video_display_dimensions

        self.assertEqual(get_video_dimensions(str(self.videos["sq"])), (960, 720))
        self.assertEqual(get_video_display_dimensions(str(self.videos["sq"])), (960, 720))
        self.assertEqual(get_video_dimensions(str(self.videos["pal"])), (720, 576))
        self.assertEqual(get_video_display_dimensions(str(self.videos["pal"])), (768, 576))
        self.assertEqual(get_video_dimensions(str(self.videos["ntsc"])), (720, 480))
        self.assertEqual(get_video_display_dimensions(str(self.videos["ntsc"])), (720, 540))

    def test_build_mask_body_drawbox_variants(self):
        from ui.utils.media_backend import MpvMediaPlayerBackend

        def make_backend(regions, view=(320, 180), player=None):
            return SimpleNamespace(
                _mask_region=regions,
                video_view=SimpleNamespace(video_source_width=view[0], video_source_height=view[1]),
                _player=player if player is not None else SimpleNamespace(),
            )

        standalone = MpvMediaPlayerBackend._build_mask_body(make_backend([
            dict(x=0.0, y=0.0, width=1.0, height=1.0, color="#f00", opacity=0.4, start=1.0, end=3.0)
        ]))
        self.assertEqual(
            standalone,
            "drawbox=x=floor(iw*0.000000):y=floor(ih*0.000000):"
            "w=ceil(iw*1.000000):h=ceil(ih*1.000000):"
            "color=0xff0000@0.400:t=fill:enable='between(t,1.000,3.000)'",
        )

        chained = MpvMediaPlayerBackend._build_mask_body(
            make_backend([dict(x=0.25, y=0.5, width=0.25, height=0.25, color="#00ff00")]),
            input_label="b_last",
        )
        self.assertTrue(chained.startswith("[b_last]drawbox="), chained)
        self.assertIn("x=floor(iw*0.250000)", chained)
        self.assertIn("y=floor(ih*0.500000)", chained)
        self.assertIn("color=0x00ff00@1.000", chained)

        multiple = MpvMediaPlayerBackend._build_mask_body(make_backend([
            dict(x=0.1, y=0.2, width=0.3, height=0.4, color="#000000"),
            dict(x=0.8, y=0.9, width=0.5, height=0.5, color="#00ff00", opacity=0.5),
            dict(x=0.0, y=0.0, width=0.0, height=0.5, color="#ffffff"),
        ]))
        self.assertEqual(multiple.count("drawbox="), 2)
        self.assertNotIn(";", multiple)
        self.assertIn("drawbox=x=floor(iw*0.100000):y=floor(ih*0.200000):w=ceil(iw*0.300000):h=ceil(ih*0.400000):color=0x000000@1.000:t=fill", multiple)
        # Clamped to the remaining 0.2 width / 0.1 height.
        self.assertIn("drawbox=x=floor(iw*0.800000):y=floor(ih*0.900000):w=ceil(iw*0.200000):h=ceil(ih*0.100000):color=0x00ff00@0.500:t=fill", multiple)

        # Live player frame size wins over the (possibly stale) view dimensions.
        live = make_backend(
            [dict(x=0.0, y=0.0, width=1.0, height=1.0)],
            view=(320, 180),
            player=SimpleNamespace(video_params={"w": 720, "h": 576, "dw": 768, "dh": 576}),
        )
        self.assertEqual(MpvMediaPlayerBackend._live_video_frame_size(live), (720, 576))
        self.assertIn("drawbox=", MpvMediaPlayerBackend._build_mask_body(live))
        fallback = make_backend([], view=(320, 180), player=SimpleNamespace())
        self.assertEqual(MpvMediaPlayerBackend._live_video_frame_size(fallback), (320, 180))

    @unittest.skipUnless(os.name == "nt" and MPV_DLL.is_file(), "Bundled native MPV required")
    def test_libmpv_live_preview_mask_full_coverage_and_zero_osd_margins(self):
        script = self.folder / "native_probe.py"
        script.write_text(_NATIVE_PROBE, encoding="utf-8")
        video_map = {name: str(path) for name, path in self.videos.items()}
        env = dict(os.environ)
        env.pop("QT_QPA_PLATFORM", None)
        env["PYTHONUTF8"] = "1"
        completed = subprocess.run(
            [sys.executable, str(script), str(ROOT), json.dumps(video_map)],
            cwd=str(ROOT), env=env, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=120,
        )
        self.assertEqual(completed.returncode, 0, (completed.stdout + completed.stderr)[-5000:])
        results = {}
        for line in completed.stdout.splitlines():
            if line.startswith("RESULT "):
                results.update(json.loads(line[len("RESULT "):]))
        expected = {
            "sq": [960, 720, 960, 720],
            "pal": [720, 576, 768, 576],
            "ntsc": [720, 480, 720, 540],
        }
        self.assertEqual(set(results), set(expected))
        for name, dims in expected.items():
            with self.subTest(name=name):
                result = results[name]
                self.assertEqual(result["dims"], dims)
                self.assertEqual(result["shot"], [dims[2], dims[3]])
                self.assertEqual(result["osd"], {"ml": 0, "mr": 0, "mt": 0, "mb": 0})
                self.assertIn("drawbox=", result["vf"])
                self.assertIn("iw*", result["vf"])
                self.assertNotIn("overlay=", result["vf"])
                self.assertEqual(result["uncovered"], 0)
                self.assertEqual(result["red"], dims[2] * dims[3])


class MaskOverlayClampTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        from PySide6.QtWidgets import QWidget
        from ui.widgets.mpv_video_view import MpvVideoView

        self.container = QWidget()
        self.container.resize(640, 360)
        self.view = MpvVideoView(self.container, native_surface=False)
        self.view.resize(640, 360)
        self.view.set_preview_aspect_ratio("16:9")
        self.view.set_preview_scale_mode("fit")
        # PAL coded 720x576, displayed 768x576 (4:3) inside a 16:9 canvas.
        self.view.set_video_dimensions(720, 576, display_width=768, display_height=576)

    def tearDown(self):
        self.view.close()
        self.container.close()
        self.view.deleteLater()
        self.container.deleteLater()
        self.app.processEvents()

    def test_effective_display_dimensions_drive_preview_geometry(self):
        from PySide6.QtCore import QRectF

        self.assertEqual(self.view._effective_display_dimensions(), (768, 576))
        content = self.view.get_video_content_rect()
        canvas = self.view.get_preview_canvas_rect()
        self.assertEqual((canvas.width(), canvas.height()), (640.0, 360.0))
        # 4:3 content centered inside the 16:9 canvas with pillarboxes.
        self.assertTrue(canvas.contains(content))
        self.assertAlmostEqual(content.left(), 80.0, places=3)
        self.assertAlmostEqual(content.width(), 480.0, places=3)
        self.assertAlmostEqual(content.height(), 360.0, places=3)
        self.view.set_preview_aspect_ratio("source")
        self.assertAlmostEqual(self.view._resolve_canvas_aspect_ratio(), 4.0 / 3.0, places=6)

    def test_mask_overlay_clamps_drag_to_content_visible_intersection(self):
        from PySide6.QtCore import QRectF
        from ui.widgets.mpv_video_view import _MaskRegionOverlayWindow

        overlay = _MaskRegionOverlayWindow()
        overlay._target_view = self.view
        overlay._regions = [QRectF(0.2, 0.2, 0.3, 0.3)]
        overlay._active_index = 0
        for drag in (
            QRectF(-100.0, -100.0, 200.0, 200.0),
            QRectF(0.0, 0.0, 200.0, 200.0),
            QRectF(500.0, 200.0, 300.0, 300.0),
            QRectF(0.0, 0.0, 800.0, 800.0),
        ):
            with self.subTest(drag=drag):
                overlay._set_region_rect(drag, 0)
                region = overlay._regions[0]
                self.assertGreaterEqual(region.x(), 0.0)
                self.assertGreaterEqual(region.y(), 0.0)
                self.assertLessEqual(region.x() + region.width(), 1.0 + 1e-9)
                self.assertLessEqual(region.y() + region.height(), 1.0 + 1e-9)
                self.assertGreater(region.width(), 0.0)
                self.assertGreater(region.height(), 0.0)
        overlay.close()

    def test_logo_overlay_allows_dragging_into_16_9_matte_outside_4_3_source(self):
        from PySide6.QtCore import QRectF
        from ui.widgets.mpv_video_view import _LogoRegionOverlayWindow

        overlay = _LogoRegionOverlayWindow()
        overlay._target_view = self.view
        overlay._regions = [QRectF(0.2, 0.2, 0.3, 0.3)]
        overlay._active_index = 0
        visible = overlay._visible_canvas_rect()
        self.assertAlmostEqual(visible.width(), 640.0, places=3)

        overlay._set_region_rect(QRectF(0.0, 100.0, 80.0, 100.0), 0)
        left_region = overlay._regions[0]
        self.assertLess(left_region.x(), 0.0)

        overlay._set_region_rect(QRectF(600.0, 100.0, 80.0, 100.0), 0)
        right_region = overlay._regions[0]
        self.assertGreater(right_region.x() + right_region.width(), 1.0)
        overlay.close()


if __name__ == "__main__":
    unittest.main()
