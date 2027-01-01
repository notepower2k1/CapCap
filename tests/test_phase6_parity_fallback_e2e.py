"""Phase 6 Stream 6A acceptance coverage: preview/export parity and fallbacks.

All media is synthesized locally with the bundled FFmpeg. No paid API is called.
"""
from __future__ import annotations

import atexit
import copy
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
for folder in (ROOT, ROOT / "app", ROOT / "ui", ROOT / "tests"):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))

import numpy as np
from PySide6.QtWidgets import QApplication

from app.services import source_render as sr
from app.services.pip_and_transitions import extract_pip_layers
from app.workflows.export_workflow import ExportWorkflow
import h264_encoding as enc
import video_processor as vp
from ui.controllers.source_edits import SourceEdits
from ui.worker_adapters.preview_workers import QuickPreviewWorker


FFMPEG = ROOT / "bin/ffmpeg/ffmpeg.exe"
FFPROBE = ROOT / "bin/ffmpeg/ffprobe.exe"
FFMPEG_AVAILABLE = FFMPEG.is_file() and FFPROBE.is_file()
CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
BELOW_NORMAL_PRIORITY_CLASS = 0x00004000

_MEDIA = None


def _run_ffmpeg(*args, timeout=120):
    return subprocess.run(
        [str(FFMPEG), "-nostdin", "-v", "error", "-y", *map(str, args)],
        check=True,
        capture_output=True,
        timeout=timeout,
        creationflags=CREATE_NO_WINDOW,
    ).stdout


def _probe(path):
    proc = subprocess.run(
        [str(FFPROBE), "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)],
        check=True,
        capture_output=True,
        text=True,
        timeout=30,
        creationflags=CREATE_NO_WINDOW,
    )
    return json.loads(proc.stdout)


def _media_duration(path):
    return float(_probe(path)["format"]["duration"])


def _synthetic_media():
    """Create the shared 320x240@24fps FFmpeg lavfi fixtures once per module."""
    global _MEDIA
    if _MEDIA is not None:
        return _MEDIA
    root = Path(tempfile.mkdtemp(prefix="capcap-phase6-"))
    atexit.register(shutil.rmtree, str(root), True)

    red = root / "red.mp4"
    _run_ffmpeg(
        "-f", "lavfi", "-i", "color=c=red:s=320x240:r=24:d=2",
        "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=2",
        "-ac", "2", "-ar", "48000",
        "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "128k", "-shortest", red,
    )

    blue = root / "blue.mp4"
    _run_ffmpeg(
        "-f", "lavfi", "-i", "color=c=blue:s=320x240:r=24:d=2",
        "-f", "lavfi", "-i", "sine=frequency=880:sample_rate=48000:duration=2",
        "-ac", "2", "-ar", "48000",
        "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "128k", "-shortest", blue,
    )

    green = root / "green.mp4"
    _run_ffmpeg(
        "-f", "lavfi", "-i", "color=c=green:s=320x240:r=24:d=4",
        "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p",
        "-an", green,
    )

    _MEDIA = {"root": root, "red": red, "blue": blue, "green": green}
    return _MEDIA


def _frame_rgb(path, time_sec, width=320, height=240):
    raw = _run_ffmpeg(
        "-ss", f"{time_sec:.3f}", "-i", str(path),
        "-frames:v", "1", "-an", "-pix_fmt", "rgb24", "-f", "rawvideo", "-",
    )
    expected = width * height * 3
    if len(raw) < expected:
        raise AssertionError(f"Could not decode {width}x{height} frame at {time_sec}s from {path}")
    return np.frombuffer(raw[:expected], dtype=np.uint8).reshape(height, width, 3).astype(np.float64)


def _region_rgb(frame, x, y, w, h):
    return tuple(float(value) for value in frame[y:y + h, x:x + w].reshape(-1, 3).mean(axis=0))


def _decode_mono(path, start, duration, sample_rate=16000):
    raw = _run_ffmpeg(
        "-ss", f"{start:.3f}", "-i", str(path), "-t", f"{duration:.3f}",
        "-map", "0:a:0", "-ac", "1", "-ar", str(sample_rate), "-f", "s16le", "-",
    )
    return np.frombuffer(raw, dtype=np.int16).astype(np.float64)


def _rms(path, start, duration):
    samples = _decode_mono(path, start, duration)
    if samples.size == 0:
        return 0.0
    return float(np.sqrt(np.mean(samples ** 2)))


def _dominant_freq(path, start, window=0.4, sample_rate=16000):
    samples = _decode_mono(path, start, window, sample_rate)
    if samples.size == 0:
        return 0.0
    samples = samples - samples.mean()
    spectrum = np.abs(np.fft.rfft(samples * np.hanning(samples.size)))
    freqs = np.fft.rfftfreq(samples.size, 1.0 / sample_rate)
    return float(freqs[int(np.argmax(spectrum))])


def _pip_layer_from_track(green_path):
    layer = SimpleNamespace(
        id="pip-green",
        name="green.mp4",
        visible=True,
        source=str(green_path),
        start=0.5,
        end=4.0,
        source_start=0.0,
        z_index=0,
        opacity=1.0,
        metadata={},
        filters={},
        transform=SimpleNamespace(x=0.65, y=0.05, scale_x=0.3, scale_y=0.3, keyframes=[]),
    )
    track = SimpleNamespace(name="P1 PiP", visible=True, layers=[layer])
    return extract_pip_layers([track])


@unittest.skipUnless(FFMPEG_AVAILABLE, "Bundled FFmpeg required")
class _MediaCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        media = _synthetic_media()
        cls.media_root = media["root"]
        cls.red = media["red"]
        cls.blue = media["blue"]
        cls.green = media["green"]

    def _workdir(self):
        directory = tempfile.TemporaryDirectory(prefix="case-", dir=self.media_root)
        self.addCleanup(directory.cleanup)
        return Path(directory.name)

    def _assert_red(self, rgb, msg=""):
        r, g, b = rgb
        self.assertGreater(r, 150.0, f"not red: rgb={rgb} {msg}")
        self.assertGreater(r, g + 80.0, f"not red: rgb={rgb} {msg}")
        self.assertGreater(r, b + 80.0, f"not red: rgb={rgb} {msg}")

    def _assert_blue(self, rgb, msg=""):
        r, g, b = rgb
        self.assertGreater(b, 150.0, f"not blue: rgb={rgb} {msg}")
        self.assertGreater(b, r + 80.0, f"not blue: rgb={rgb} {msg}")
        self.assertGreater(b, g + 80.0, f"not blue: rgb={rgb} {msg}")

    def _assert_black(self, rgb, msg=""):
        self.assertLess(max(rgb), 35.0, f"not black: rgb={rgb} {msg}")

    def _assert_green(self, rgb, msg=""):
        r, g, b = rgb
        self.assertGreater(g, 90.0, f"not green: rgb={rgb} {msg}")
        self.assertGreater(g, r + 50.0, f"not green: rgb={rgb} {msg}")
        self.assertGreater(g, b + 50.0, f"not green: rgb={rgb} {msg}")

    def _assert_region_parity(self, first, second, msg="", tolerance=25.0):
        diffs = [abs(float(a) - float(b)) for a, b in zip(first, second)]
        self.assertLess(
            max(diffs), tolerance,
            f"preview/export region mismatch {msg}: {first} vs {second} (diffs={diffs})",
        )


@unittest.skipUnless(FFMPEG_AVAILABLE, "Bundled FFmpeg required")
class Phase6PreviewExportParityE2ETests(_MediaCase):
    def _quick_preview(self, workdir, duration, style):
        output = workdir / "preview.mp4"
        worker = QuickPreviewWorker(
            str(self.red), str(output), "subtitle", 0.0, float(duration),
            subtitle_style=style, temp_dir=str(workdir / "temp_preview"),
        )
        results = []
        worker.finished.connect(lambda path, error: results.append((path, error)))
        worker.run()
        self.assertEqual(results, [(str(output), "")])
        self.assertTrue(output.is_file())
        return output

    def _export(self, workdir, output, style):
        ExportWorkflow(str(workdir)).run(
            video_path=str(self.red),
            output_path=str(output),
            mode="subtitle",
            srt_path="",
            ass_path="",
            subtitle_style=style,
            project_temp_dir=str(workdir / "temp_export"),
            preview_only=True,
        )
        self.assertTrue(output.is_file())
        return output

    def test_multi_source_gap_and_pip_parity_between_quick_preview_and_export(self):
        workdir = self._workdir()
        sid = "src_blue"
        plan = {
            "duration": 4.5,
            "sources": {sid: str(self.blue)},
            "video": [
                {"start": 0.0, "end": 2.0, "source_start": 0.0},
                {"start": 2.5, "end": 4.5, "source_start": 0.0, "source_id": sid},
            ],
            "audio": [
                {"start": 0.0, "end": 2.0, "source_start": 0.0},
                {"start": 2.5, "end": 4.5, "source_start": 0.0, "source_id": sid},
            ],
        }
        pips = _pip_layer_from_track(self.green)
        self.assertEqual(len(pips), 1)
        self.assertAlmostEqual(pips[0]["start"], 0.5)
        self.assertAlmostEqual(pips[0]["end"], 4.0)
        self.assertAlmostEqual(pips[0]["x"], 0.65)
        self.assertAlmostEqual(pips[0]["y"], 0.05)
        self.assertAlmostEqual(pips[0]["scale_x"], 0.3)
        self.assertAlmostEqual(pips[0]["scale_y"], 0.3)

        quick_style = {
            "source_edits": plan,
            "source_edits_cache": str(workdir / "cache_preview"),
            "pip_layers": pips,
            "subtitle_presentation": {"mode": "none"},
        }
        quick_path = self._quick_preview(workdir, 4.5, quick_style)

        export_style = {
            "source_edits": copy.deepcopy(plan),
            "source_edits_cache": str(workdir / "cache_export"),
            "pip_layers": copy.deepcopy(pips),
            "subtitle_presentation": {"mode": "none"},
        }
        export_path = self._export(workdir, workdir / "export.mp4", export_style)

        # RED region (0.8s), gap (2.25s), BLUE region (3.5s).
        expectations = {
            0.8: ("red", True),
            2.25: ("black", False),
            3.5: ("blue", True),
        }
        for timestamp, (expected, expect_pip) in expectations.items():
            preview_frame = _frame_rgb(quick_path, timestamp)
            export_frame = _frame_rgb(export_path, timestamp)
            # Base area at left/center, away from the top-right PiP rectangle.
            preview_base = _region_rgb(preview_frame, 40, 80, 140, 80)
            export_base = _region_rgb(export_frame, 40, 80, 140, 80)
            if expected == "red":
                self._assert_red(preview_base, f"preview t={timestamp}")
                self._assert_red(export_base, f"export t={timestamp}")
            elif expected == "blue":
                self._assert_blue(preview_base, f"preview t={timestamp}")
                self._assert_blue(export_base, f"export t={timestamp}")
            else:
                self._assert_black(preview_base, f"preview t={timestamp}")
                self._assert_black(export_base, f"export t={timestamp}")
            self._assert_region_parity(preview_base, export_base, f"base t={timestamp}")

            if expect_pip:
                # PiP at normalized (0.65, 0.05, 0.3, 0.3) -> x=208..304, y=12..84.
                preview_pip = _region_rgb(preview_frame, 220, 24, 72, 48)
                export_pip = _region_rgb(export_frame, 220, 24, 72, 48)
                self._assert_green(preview_pip, f"preview PiP t={timestamp}")
                self._assert_green(export_pip, f"export PiP t={timestamp}")
                self._assert_region_parity(preview_pip, export_pip, f"PiP t={timestamp}")

        for label, path in (("preview", quick_path), ("export", export_path)):
            self.assertGreater(_rms(path, 0.55, 0.35), 200.0, f"{label} RED audio should be audible")
            self.assertAlmostEqual(
                _dominant_freq(path, 0.55, window=0.4), 440.0, delta=35.0,
                msg=f"{label} RED audio should be near 440Hz",
            )
            gap_rms = _rms(path, 2.1, 0.3)
            self.assertLess(gap_rms, 50.0, f"{label} gap audio must be silent, RMS={gap_rms}")
            self.assertGreater(_rms(path, 3.3, 0.35), 200.0, f"{label} BLUE audio should be audible")
            self.assertAlmostEqual(
                _dominant_freq(path, 3.3, window=0.4), 880.0, delta=45.0,
                msg=f"{label} BLUE audio should be near 880Hz",
            )

    def test_transition_parity_between_quick_preview_and_export(self):
        workdir = self._workdir()
        sid = "src_blue"
        plan = {
            "duration": 4.0,
            "sources": {sid: str(self.blue)},
            "video": [
                {
                    "start": 0.0, "end": 2.0, "source_start": 0.0,
                    "transition": {"type": "fade", "duration": 0.4},
                },
                {"start": 2.0, "end": 4.0, "source_start": 0.0, "source_id": sid},
            ],
            "audio": [
                {"start": 0.0, "end": 2.0, "source_start": 0.0},
                {"start": 2.0, "end": 4.0, "source_start": 0.0, "source_id": sid},
            ],
        }
        transition_duration = 2.0 + 2.0 - 0.4  # xfade overlap shortens the clip.
        quick_style = {
            "source_edits": copy.deepcopy(plan),
            "source_edits_cache": str(workdir / "cache_preview"),
            "subtitle_presentation": {"mode": "none"},
        }
        quick_path = self._quick_preview(workdir, transition_duration, quick_style)

        export_style = {
            "source_edits": copy.deepcopy(plan),
            "source_edits_cache": str(workdir / "cache_export"),
            "subtitle_presentation": {"mode": "none"},
        }
        export_path = self._export(workdir, workdir / "export.mp4", export_style)

        for label, path in (("preview", quick_path), ("export", export_path)):
            # The video stream is shortened by the xfade overlap; the export's
            # hard-cut A1 audio may still extend to the full 4.0s container.
            self.assertGreaterEqual(_media_duration(path), transition_duration - 0.25, label)

        for timestamp, expected in ((0.5, "red"), (3.0, "blue")):
            preview_frame = _frame_rgb(quick_path, timestamp)
            export_frame = _frame_rgb(export_path, timestamp)
            preview_rgb = _region_rgb(preview_frame, 40, 80, 140, 80)
            export_rgb = _region_rgb(export_frame, 40, 80, 140, 80)
            if expected == "red":
                self._assert_red(preview_rgb, f"preview pre-transition t={timestamp}")
                self._assert_red(export_rgb, f"export pre-transition t={timestamp}")
            else:
                self._assert_blue(preview_rgb, f"preview post-transition t={timestamp}")
                self._assert_blue(export_rgb, f"export post-transition t={timestamp}")
            self._assert_region_parity(preview_rgb, export_rgb, f"t={timestamp}")

        # Mid-blend (1.8s): xfade fade offset=1.6s duration=0.4s.
        preview_mid_frame = _frame_rgb(quick_path, 1.8)
        export_mid_frame = _frame_rgb(export_path, 1.8)
        preview_mid = _region_rgb(preview_mid_frame, 40, 80, 140, 80)
        export_mid = _region_rgb(export_mid_frame, 40, 80, 140, 80)
        for label, rgb in (("preview", preview_mid), ("export", export_mid)):
            self.assertGreater(rgb[0], 30.0, f"{label} mid-blend missing RED component: {rgb}")
            self.assertGreater(rgb[2], 30.0, f"{label} mid-blend missing BLUE component: {rgb}")
        self._assert_region_parity(preview_mid, export_mid, "mid-blend t=1.8", tolerance=35.0)


class Phase6NvencFallbackTests(unittest.TestCase):
    def test_nvenc_failure_falls_back_to_libx264_and_records_encoder(self):
        enc.reset_last_used_encoder()
        with tempfile.TemporaryDirectory(prefix="capcap-phase6-nvenc-") as folder:
            folder = Path(folder)
            video = folder / "input.mp4"
            ass = folder / "sub.ass"
            binary = folder / "ffmpeg.exe"
            output = folder / "output.mp4"
            for path in (video, ass, binary):
                path.touch()

            commands = []

            def run_impl(command, total_duration=None, on_progress=None, low_priority=False):
                commands.append(list(command))
                encoder_name = command[command.index("-c:v") + 1]
                if encoder_name != "libx264":
                    raise subprocess.CalledProcessError(
                        1, command, output="", stderr="NVENC device unavailable"
                    )
                return SimpleNamespace(stdout="", stderr="", returncode=0)

            with patch.object(
                vp, "_preferred_h264_encoder_args", return_value=enc.encoder_args("h264_nvenc")
            ), patch.object(vp, "get_video_duration", return_value=1.0), patch.object(
                vp, "get_video_dimensions", return_value=(320, 240)
            ), patch.object(
                vp, "_run_ffmpeg_command_with_progress_impl", side_effect=run_impl
            ):
                ok = vp.embed_ass_subtitles(
                    str(video), str(ass), str(output), ffmpeg_path=str(binary)
                )

            self.assertTrue(ok)
            self.assertEqual(enc.get_last_used_encoder(), "libx264")
            self.assertEqual(len(commands), 2, commands)
            self.assertEqual(commands[0][commands[0].index("-c:v") + 1], "h264_nvenc")
            self.assertEqual(commands[1][commands[1].index("-c:v") + 1], "libx264")
            self.assertNotIn("h264_nvenc", commands[1])
            self.assertNotIn("-hwaccel", commands[1])


class _DummyStatusBar:
    def __init__(self):
        self.messages = []
        self.cleared = 0

    def showMessage(self, text, *_args):
        self.messages.append(text)

    def clearMessage(self):
        self.cleared += 1


class _DummyGui:
    def __init__(self, source_path, temp_dir, *, backend_name="mpv", native_audio_active=True):
        self.performance_mode = False
        self.video_path_edit = SimpleNamespace(text=lambda: source_path)
        self.media_player = SimpleNamespace(
            backend_name=backend_name,
            _native_audio_active=native_audio_active,
            _native_audio_initializing=False,
            _native_audio_engine=object(),
        )
        self.timeline = SimpleNamespace(
            _timeline=SimpleNamespace(tracks=[], media_sources={}),
            source_tracks_edited=False,
        )
        self._status_bar = _DummyStatusBar()
        self.logs = []
        self.last_preview_video_path = "stale"
        self.applied = 0
        self._temp_dir = temp_dir

    def statusBar(self):
        return self._status_bar

    def get_project_temp_dir(self, _name):
        return self._temp_dir

    def log(self, message):
        self.logs.append(str(message))

    def _apply_preview_audio_track_selection(self):
        self.applied += 1


class _DummyThreadPool:
    def __init__(self):
        self.started = []

    def start(self, runnable):
        self.started.append(runnable)


@unittest.skipUnless(FFMPEG_AVAILABLE, "Bundled FFmpeg required")
class Phase6MpvEdlFallbackMatrixTests(_MediaCase):
    @staticmethod
    def _compatible_plan():
        return {
            "duration": 4.0,
            "video": [
                {"start": 0.0, "end": 1.5, "source_start": 0.5},
                {"start": 2.0, "end": 4.0, "source_start": 0.0},
            ],
            "audio": [
                {"start": 0.0, "end": 1.5, "source_start": 0.5},
                {"start": 2.0, "end": 4.0, "source_start": 0.0},
            ],
        }

    def _make_source_edits(self, plan, *, backend_name="mpv", native_audio_active=True):
        temp_dir = self._workdir()
        gui = _DummyGui(
            str(self.red), str(temp_dir),
            backend_name=backend_name,
            native_audio_active=native_audio_active,
        )
        edits = SourceEdits.__new__(SourceEdits)
        edits.gui = gui
        edits._plan = plan
        edits._generation = 1
        edits._backend_wait = 0
        edits._running = False
        edits._pending = False
        edits.proxy = ""
        edits.audio_proxy = ""
        edits.edl_uri = ""
        edits.direct_preview = False
        edits._timer = SimpleNamespace(start=lambda _ms: None, stop=lambda: None)
        return edits, gui

    def _prepare_with_intercepted_pool(self, edits):
        pool = _DummyThreadPool()
        with patch(
            "ui.controllers.source_edits.QThreadPool.globalInstance", return_value=pool
        ):
            edits._prepare()
        return pool

    def test_mpv_direct_edl_preview_for_primary_single_source_cut_and_gap(self):
        edits, gui = self._make_source_edits(self._compatible_plan())
        pool = self._prepare_with_intercepted_pool(edits)

        self.assertTrue(edits.direct_preview)
        self.assertTrue(edits.edl_uri.startswith("edl://"), edits.edl_uri)
        self.assertEqual(pool.started, [])
        self.assertFalse(edits._running)
        self.assertEqual(gui.applied, 1)
        self.assertFalse(any("fallback" in line.lower() for line in gui.logs), gui.logs)

    def test_mpv_edl_fallback_matrix_uses_ffmpeg_proxy(self):
        base = self._compatible_plan()

        a1_speed = copy.deepcopy(base)
        a1_speed["audio"] = [
            {"start": 0.0, "end": 2.0, "source_start": 0.0, "speed": 2.0},
        ]

        v1_speed = copy.deepcopy(base)
        v1_speed["video"] = [
            {"start": 0.0, "end": 2.0, "source_start": 0.0, "speed": 2.0},
        ]

        multi_source = copy.deepcopy(base)
        multi_source["video"][1]["source_id"] = "clip2"
        multi_source["sources"] = {"clip2": str(self.blue)}

        transformed = copy.deepcopy(base)
        transformed["video"][0]["transform"] = {
            "x": 0.0, "y": 0.0, "scale_x": 1.0, "scale_y": 1.0,
            "rotation": 0.0, "flip_h": True, "flip_v": False,
        }

        frozen = copy.deepcopy(base)
        frozen["video"][0]["freeze"] = True

        transitioned = copy.deepcopy(base)
        transitioned["video"][0]["transition"] = {"type": "fade", "duration": 0.4}

        cases = [
            ("native_audio_inactive", base, {"native_audio_active": False}),
            ("qt_multimedia_backend", base, {"backend_name": "qt"}),
            ("a1_speed_2x", a1_speed, {}),
            ("v1_speed_2x", v1_speed, {}),
            ("multi_source_clip2", multi_source, {}),
            ("clip_transform_flip_h", transformed, {}),
            ("clip_freeze", frozen, {}),
            ("clip_transition_fade", transitioned, {}),
        ]
        for name, plan, options in cases:
            with self.subTest(case=name):
                edits, gui = self._make_source_edits(copy.deepcopy(plan), **options)
                pool = self._prepare_with_intercepted_pool(edits)

                self.assertFalse(edits.direct_preview, f"{name} must not use direct mpv EDL")
                self.assertEqual(edits.edl_uri, "", f"{name} must not expose an EDL URI")
                self.assertEqual(len(pool.started), 1, f"{name} must start the FFmpeg proxy thread")
                self.assertTrue(edits._running, f"{name} must mark the proxy preview running")
                self.assertEqual(gui.applied, 0, f"{name} must not enter direct preview success path")


class Phase6LowPriorityTests(unittest.TestCase):
    def test_popen_receives_below_normal_priority_class_on_windows(self):
        captured = {}

        class FakePopen:
            def __init__(self, command, **kwargs):
                captured["command"] = list(command)
                captured.update(kwargs)
                self.stdout = io.StringIO("")
                self.stderr = io.StringIO("")
                self.returncode = 0

            def poll(self):
                return 0

            def wait(self):
                return 0

            def kill(self):
                pass

        with patch.object(vp.os, "name", "nt"), patch.object(vp.subprocess, "Popen", FakePopen):
            result = vp._run_ffmpeg_command_with_progress_impl(
                ["ffmpeg", "-i", "in.mp4", "out.mp4"],
                total_duration=1.0,
                on_progress=lambda *_args: None,
                low_priority=True,
            )

        self.assertEqual(result.returncode, 0)
        flags = int(captured.get("creationflags", 0) or 0)
        self.assertNotEqual(flags & BELOW_NORMAL_PRIORITY_CLASS, 0)

    def test_default_priority_does_not_force_below_normal_class_on_windows(self):
        captured = {}

        def fake_run(command, **kwargs):
            captured.update(kwargs)
            return SimpleNamespace(stdout="", stderr="", returncode=0)

        with patch.object(vp.os, "name", "nt"), patch.object(vp.subprocess, "run", fake_run):
            vp._run_ffmpeg_command_with_progress_impl(["ffmpeg", "-i", "in.mp4", "out.mp4"])

        flags = int(captured.get("creationflags", 0) or 0)
        self.assertEqual(flags & BELOW_NORMAL_PRIORITY_CLASS, 0)

    def test_with_progress_propagates_low_priority_to_impl(self):
        calls = []

        def fake_impl(command, total_duration=None, on_progress=None, low_priority=False):
            calls.append(bool(low_priority))
            return SimpleNamespace(stdout="", stderr="", returncode=0)

        with patch.object(vp, "_run_ffmpeg_command_with_progress_impl", side_effect=fake_impl):
            vp._run_ffmpeg_command_with_progress(["ffmpeg", "-i", "in.mp4"], low_priority=True)
            vp._run_ffmpeg_command_with_progress(["ffmpeg", "-i", "in.mp4"])

        self.assertEqual(calls, [True, False])

    def test_source_render_run_passes_low_priority_only_when_requested(self):
        class Result:
            stdout = "ok"

        calls = []

        def fake(args, low_priority=False):
            calls.append((list(args), low_priority))
            return Result()

        with patch.object(vp, "_run_ffmpeg_command_with_progress", fake):
            self.assertEqual(sr._run(["ffmpeg", "-i", "in.mp4"], low_priority=True), "ok")
        self.assertEqual(calls, [(["ffmpeg", "-i", "in.mp4"], True)])

        one_arg_calls = []

        def fake_one_arg(args):
            one_arg_calls.append(list(args))
            return Result()

        with patch.object(vp, "_run_ffmpeg_command_with_progress", fake_one_arg):
            self.assertEqual(sr._run(["ffmpeg", "-i", "in.mp4"]), "ok")
        self.assertEqual(one_arg_calls, [["ffmpeg", "-i", "in.mp4"]])


if __name__ == "__main__":
    unittest.main()
