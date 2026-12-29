"""Phase 4 acceptance coverage: per-clip transform/speed/volume/freeze, draft export, controller edits.

All media is synthesized locally with the bundled FFmpeg lavfi sources; no paid API is used.
"""
from __future__ import annotations

import atexit
from copy import deepcopy
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
for folder in (ROOT, ROOT / "app", ROOT / "ui", ROOT / "tests"):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))

import numpy as np
from PySide6.QtWidgets import QApplication, QMessageBox

from app.capcut.draft_export import DraftExporter as CapCutDraftExporter
from app.layers.audio import AudioLayer
from app.layers.base import LayerType
from app.layers.timeline import Timeline, Track
from app.layers.transform import Transform
from app.layers.video import VideoLayer
from app.services import render_plan as rp
from app.services import source_render as sr
from app.services.source_render import build_mpv_edl, edited_audio, edited_video


FFMPEG = ROOT / "bin/ffmpeg/ffmpeg.exe"
FFPROBE = ROOT / "bin/ffmpeg/ffprobe.exe"
FFMPEG_AVAILABLE = FFMPEG.is_file() and FFPROBE.is_file()
CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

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


def _video_dimensions(path):
    streams = _probe(path)["streams"]
    video = next(stream for stream in streams if stream.get("codec_type") == "video")
    return int(video["width"]), int(video["height"])


def _synthetic_media():
    """Create the shared FFmpeg lavfi fixtures once for the whole module."""
    global _MEDIA
    if _MEDIA is not None:
        return _MEDIA
    root = Path(tempfile.mkdtemp(prefix="capcap-phase4-"))
    atexit.register(shutil.rmtree, str(root), True)

    red = root / "red.mp4"
    _run_ffmpeg(
        "-f", "lavfi", "-i", "color=c=red:s=320x240:r=24:d=4",
        "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=4",
        "-ac", "2", "-ar", "48000",
        "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "128k", "-shortest", red,
    )

    blue = root / "blue.mp4"
    _run_ffmpeg(
        "-f", "lavfi", "-i", "color=c=blue:s=320x240:r=24:d=4",
        "-f", "lavfi", "-i", "sine=frequency=880:sample_rate=48000:duration=4",
        "-ac", "2", "-ar", "48000",
        "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "128k", "-shortest", blue,
    )

    # Left half solid red, right half solid blue so flip/rotation can be measured.
    split = root / "split.mp4"
    _run_ffmpeg(
        "-f", "lavfi", "-i", "color=c=red:s=160x240:r=24:d=4",
        "-f", "lavfi", "-i", "color=c=blue:s=160x240:r=24:d=4",
        "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=4",
        "-filter_complex", "[0:v][1:v]hstack=inputs=2[v]",
        "-map", "[v]", "-map", "2:a", "-ac", "2", "-ar", "48000",
        "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "128k", "-shortest", split,
    )

    # Continuously moving/changing pattern for freeze-frame verification.
    moving = root / "moving.mp4"
    _run_ffmpeg(
        "-f", "lavfi", "-i", "testsrc2=size=320x240:rate=24:duration=4",
        "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=4",
        "-ac", "2", "-ar", "48000",
        "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "128k", "-shortest", moving,
    )

    _MEDIA = {
        "root": root,
        "red": red,
        "blue": blue,
        "split": split,
        "moving": moving,
    }
    return _MEDIA


def _tracks(v_layers, a_layers):
    return [
        Track(name="V1 Video", type=LayerType.VIDEO, layers=list(v_layers)),
        Track(name="A1 Audio", type=LayerType.AUDIO, layers=list(a_layers)),
    ]


def _v_clip(
    lid,
    start,
    end,
    source_start=0.0,
    *,
    speed=1.0,
    volume=1.0,
    muted=False,
    flip_h=False,
    flip_v=False,
    freeze_frame=False,
    transform=None,
    source_path="",
    source_id="primary",
    locked=False,
):
    layer = VideoLayer(
        id=lid,
        name=lid,
        start=float(start),
        end=float(end),
        source=str(source_path or ""),
        source_start=float(source_start),
        speed=float(speed),
        volume=float(volume),
        muted=bool(muted),
        flip_h=bool(flip_h),
        flip_v=bool(flip_v),
        freeze_frame=bool(freeze_frame),
        source_id=source_id,
        locked=locked,
        metadata={"source_start": float(source_start), "source_id": source_id},
    )
    if transform is not None:
        layer.transform = transform
    return layer


def _a_clip(
    lid,
    start,
    end,
    source_start=0.0,
    *,
    speed=1.0,
    volume=1.0,
    muted=False,
    source_path="",
    source_id="primary",
    locked=False,
    extra_metadata=None,
):
    metadata = {"source_start": float(source_start), "source_id": source_id}
    if extra_metadata:
        metadata.update(extra_metadata)
    return AudioLayer(
        id=lid,
        name=lid,
        start=float(start),
        end=float(end),
        source=str(source_path or ""),
        source_start=float(source_start),
        speed=float(speed),
        volume=float(volume),
        muted=bool(muted),
        source_id=source_id,
        locked=locked,
        metadata=metadata,
    )


def _plan_from_layers(v_layers, a_layers, duration):
    return rp.render_plan(_tracks(v_layers, a_layers), float(duration))


def _frame_rgb(path, time_sec, width=320, height=240):
    raw = _run_ffmpeg(
        "-ss", f"{time_sec:.3f}", "-i", path,
        "-frames:v", "1", "-an", "-pix_fmt", "rgb24", "-f", "rawvideo", "-",
    )
    expected = width * height * 3
    if len(raw) < expected:
        raise AssertionError(f"Could not decode {width}x{height} frame at {time_sec}s from {path}")
    return np.frombuffer(raw[:expected], dtype=np.uint8).reshape(height, width, 3).astype(np.float64)


def _region_rgb(frame, x, y, w, h):
    return tuple(float(value) for value in frame[y:y + h, x:x + w].reshape(-1, 3).mean(axis=0))


def _assert_red(testcase, rgb, msg=""):
    r, g, b = rgb
    testcase.assertGreater(r, 150.0, f"not red: rgb={rgb} {msg}")
    testcase.assertGreater(r, g + 80.0, f"not red: rgb={rgb} {msg}")
    testcase.assertGreater(r, b + 80.0, f"not red: rgb={rgb} {msg}")


def _assert_blue(testcase, rgb, msg=""):
    r, g, b = rgb
    testcase.assertGreater(b, 150.0, f"not blue: rgb={rgb} {msg}")
    testcase.assertGreater(b, r + 80.0, f"not blue: rgb={rgb} {msg}")
    testcase.assertGreater(b, g + 80.0, f"not blue: rgb={rgb} {msg}")


def _color_name(rgb):
    r, g, b = rgb
    if r > 150.0 and r > g + 80.0 and r > b + 80.0:
        return "red"
    if b > 150.0 and b > r + 80.0 and b > g + 80.0:
        return "blue"
    return "other"


def _decode_mono(path, start, duration, sample_rate=16000):
    raw = _run_ffmpeg(
        "-ss", f"{start:.3f}", "-i", path, "-t", f"{duration:.3f}",
        "-map", "0:a:0", "-ac", "1", "-ar", str(sample_rate), "-f", "s16le", "-",
    )
    return np.frombuffer(raw, dtype=np.int16).astype(np.float64)


def _rms(path, start, duration):
    samples = _decode_mono(path, start, duration)
    if samples.size == 0:
        return 0.0
    return float(np.sqrt(np.mean(samples ** 2)))


def _dominant_freq(path, start, window=0.5, sample_rate=16000):
    samples = _decode_mono(path, start, window, sample_rate)
    if samples.size == 0:
        return 0.0
    samples = samples - samples.mean()
    spectrum = np.abs(np.fft.rfft(samples * np.hanning(samples.size)))
    freqs = np.fft.rfftfreq(samples.size, 1.0 / sample_rate)
    return float(freqs[int(np.argmax(spectrum))])


class Phase4ModelAndRenderPlanInvariantTests(unittest.TestCase):
    def test_video_layer_serialization_omits_false_flags_and_round_trips(self):
        default = VideoLayer(id="v_default", name="Default", start=0.0, end=2.0)
        data = default.to_dict()
        for key in ("flip_h", "flip_v", "freeze_frame"):
            self.assertNotIn(key, data, f"{key} must be omitted when False")
        round_tripped = VideoLayer.from_dict(data)
        self.assertFalse(round_tripped.flip_h)
        self.assertFalse(round_tripped.flip_v)
        self.assertFalse(round_tripped.freeze_frame)
        self.assertEqual(round_tripped.to_dict(), data)

        flagged = VideoLayer(
            id="v_flagged", name="Flagged", start=1.0, end=3.0,
            flip_h=True, flip_v=True, freeze_frame=True,
            speed=1.5, volume=0.4, muted=True,
        )
        flagged_data = flagged.to_dict()
        for key in ("flip_h", "flip_v", "freeze_frame"):
            self.assertIs(flagged_data.get(key), True, f"{key} must be included when True")
        restored = VideoLayer.from_dict(flagged_data)
        self.assertTrue(restored.flip_h)
        self.assertTrue(restored.flip_v)
        self.assertTrue(restored.freeze_frame)
        self.assertAlmostEqual(restored.speed, 1.5)
        self.assertAlmostEqual(restored.volume, 0.4)
        self.assertTrue(restored.muted)
        self.assertEqual(restored.to_dict(), flagged_data)

    def test_default_render_plan_omits_phase4_props_and_returns_empty(self):
        # Explicitly default properties are equivalent to an unedited single clip.
        tracks = _tracks(
            [_v_clip("v", 0.0, 4.0, 0.0, volume=1.0, muted=False, flip_h=False,
                     flip_v=False, freeze_frame=False, transform=Transform())],
            [_a_clip("a", 0.0, 4.0, 0.0, volume=1.0, muted=False)],
        )
        self.assertEqual(rp.render_plan(tracks, 4.0), {})

        # Keep-splits output still must not leak Phase 4 default keys.
        split_tracks = _tracks(
            [_v_clip("v1", 0.0, 2.0, 0.0), _v_clip("v2", 2.0, 4.0, 2.0)],
            [_a_clip("a1", 0.0, 2.0, 0.0), _a_clip("a2", 2.0, 4.0, 2.0)],
        )
        kept = rp.render_plan(split_tracks, 4.0, keep_splits=True)
        self.assertEqual(kept["video"], [
            {"start": 0.0, "end": 2.0, "source_start": 0.0},
            {"start": 2.0, "end": 4.0, "source_start": 2.0},
        ])
        for track_name in ("video", "audio"):
            for row in kept[track_name]:
                for key in ("volume", "muted", "freeze", "transform"):
                    self.assertNotIn(key, row)

    def test_adjacent_clips_with_different_phase4_props_never_coalesce(self):
        # Different per-clip volume.
        tracks = _tracks(
            [_v_clip("v", 0.0, 4.0, 0.0)],
            [
                _a_clip("a1", 0.0, 2.0, 0.0, volume=0.5),
                _a_clip("a2", 2.0, 4.0, 2.0, volume=1.0),
            ],
        )
        plan = rp.render_plan(tracks, 4.0)
        self.assertEqual(len(plan["audio"]), 2)
        self.assertEqual(plan["audio"][0]["volume"], 0.5)
        self.assertNotIn("volume", plan["audio"][1])
        parts = rp.source_parts(plan, "audio")
        self.assertEqual(len(parts), 2)
        self.assertEqual([part.volume for part in parts], [0.5, 1.0])

        # Different per-clip mute state.
        tracks = _tracks(
            [_v_clip("v", 0.0, 4.0, 0.0)],
            [
                _a_clip("a1", 0.0, 2.0, 0.0),
                _a_clip("a2", 2.0, 4.0, 2.0, muted=True),
            ],
        )
        plan = rp.render_plan(tracks, 4.0)
        self.assertEqual(len(plan["audio"]), 2)
        self.assertNotIn("muted", plan["audio"][0])
        self.assertIs(plan["audio"][1]["muted"], True)
        parts = rp.source_parts(plan, "audio")
        self.assertEqual(len(parts), 2)
        self.assertEqual([part.muted for part in parts], [False, True])

        # Different freeze state must not coalesce on V1.
        tracks = _tracks(
            [
                _v_clip("v1", 0.0, 2.0, 0.0),
                _v_clip("v2", 2.0, 4.0, 2.0, freeze_frame=True),
            ],
            [_a_clip("a", 0.0, 4.0, 0.0)],
        )
        plan = rp.render_plan(tracks, 4.0)
        self.assertEqual(len(plan["video"]), 2)
        self.assertNotIn("freeze", plan["video"][0])
        self.assertIs(plan["video"][1]["freeze"], True)
        parts = rp.source_parts(plan, "video")
        self.assertEqual(len(parts), 2)
        self.assertEqual([part.freeze for part in parts], [False, True])

        # Different per-clip transforms (none vs flipped, and distinct transform values).
        tracks = _tracks(
            [
                _v_clip("v1", 0.0, 2.0, 0.0),
                _v_clip("v2", 2.0, 4.0, 2.0, flip_h=True),
            ],
            [_a_clip("a", 0.0, 4.0, 0.0)],
        )
        plan = rp.render_plan(tracks, 4.0)
        self.assertEqual(len(plan["video"]), 2)
        self.assertNotIn("transform", plan["video"][0])
        self.assertIs(plan["video"][1]["transform"]["flip_h"], True)
        parts = rp.source_parts(plan, "video")
        self.assertEqual(len(parts), 2)
        self.assertIsNone(parts[0].transform)
        self.assertIsNotNone(parts[1].transform)

        tracks = _tracks(
            [
                _v_clip("v1", 0.0, 2.0, 0.0, flip_h=True),
                _v_clip("v2", 2.0, 4.0, 2.0, flip_v=True),
            ],
            [_a_clip("a", 0.0, 4.0, 0.0)],
        )
        plan = rp.render_plan(tracks, 4.0)
        self.assertEqual(len(plan["video"]), 2)
        self.assertIs(plan["video"][0]["transform"]["flip_h"], True)
        self.assertIs(plan["video"][1]["transform"]["flip_v"], True)
        parts = rp.source_parts(plan, "video")
        self.assertEqual(len(parts), 2)
        self.assertNotEqual(parts[0].transform, parts[1].transform)

    def test_build_mpv_edl_returns_empty_for_freeze_or_transform_parts(self):
        with tempfile.TemporaryDirectory() as cache:
            normal = {
                "duration": 4.0,
                "video": [
                    {"start": 0.0, "end": 4.0, "source_start": 1.0},
                ],
                "audio": [],
            }
            self.assertTrue(build_mpv_edl("source.mp4", normal, cache).startswith("edl://!no_chapters;"))

            with_freeze = {
                "duration": 4.0,
                "video": [
                    {"start": 0.0, "end": 2.0, "source_start": 0.0},
                    {"start": 2.0, "end": 4.0, "source_start": 2.0, "freeze": True},
                ],
                "audio": [],
            }
            self.assertEqual(build_mpv_edl("source.mp4", with_freeze, cache), "")

            with_transform = {
                "duration": 4.0,
                "video": [
                    {"start": 0.0, "end": 2.0, "source_start": 0.0},
                    {
                        "start": 2.0, "end": 4.0, "source_start": 2.0,
                        "transform": {
                            "x": 0.0, "y": 0.0, "scale_x": 1.0, "scale_y": 1.0,
                            "rotation": 0.0, "flip_h": True, "flip_v": False,
                        },
                    },
                ],
                "audio": [],
            }
            self.assertEqual(build_mpv_edl("source.mp4", with_transform, cache), "")


@unittest.skipUnless(FFMPEG_AVAILABLE, "Bundled FFmpeg required")
class _MediaCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        media = _synthetic_media()
        cls.media_root = media["root"]
        cls.red = media["red"]
        cls.blue = media["blue"]
        cls.split = media["split"]
        cls.moving = media["moving"]

    def _workdir(self):
        directory = tempfile.TemporaryDirectory(prefix="case-", dir=self.media_root)
        self.addCleanup(directory.cleanup)
        return Path(directory.name)


@unittest.skipUnless(FFMPEG_AVAILABLE, "Bundled FFmpeg required")
class Phase4SourceRenderE2ETests(_MediaCase):
    def test_per_clip_flip_h_on_first_half_only(self):
        plan = _plan_from_layers(
            [
                _v_clip("clip1", 0.0, 2.0, 0.0, flip_h=True, source_path=str(self.split)),
                _v_clip("clip2", 2.0, 4.0, 2.0, source_path=str(self.split)),
            ],
            [
                _a_clip("a1", 0.0, 2.0, 0.0, source_path=str(self.split)),
                _a_clip("a2", 2.0, 4.0, 2.0, source_path=str(self.split)),
            ],
            duration=4.0,
        )
        self.assertEqual(len(plan["video"]), 2)
        self.assertIs(plan["video"][0]["transform"]["flip_h"], True)
        self.assertNotIn("transform", plan["video"][1])

        output = edited_video(str(self.split), plan, str(self._workdir() / "cache"))
        self.assertAlmostEqual(_media_duration(output), 4.0, delta=0.2)
        self.assertEqual(_video_dimensions(output), (320, 240))

        first = _frame_rgb(output, 0.5)
        _assert_blue(self, _region_rgb(first, 20, 80, 80, 80), "first half left must be flipped to blue")
        _assert_red(self, _region_rgb(first, 220, 80, 80, 80), "first half right must be flipped to red")

        second = _frame_rgb(output, 2.5)
        _assert_red(self, _region_rgb(second, 20, 80, 80, 80), "second half left must stay red")
        _assert_blue(self, _region_rgb(second, 220, 80, 80, 80), "second half right must stay blue")

    def test_per_clip_rotation_90_keeps_dimensions_and_rotates_split_axis(self):
        plan = _plan_from_layers(
            [_v_clip("clip1", 0.0, 2.0, 0.0, transform=Transform(rotation=90.0), source_path=str(self.split))],
            [_a_clip("a1", 0.0, 2.0, 0.0, source_path=str(self.split))],
            duration=2.0,
        )
        self.assertEqual(plan["video"][0]["transform"]["rotation"], 90.0)

        output = edited_video(str(self.split), plan, str(self._workdir() / "cache"))
        self.assertEqual(_video_dimensions(output), (320, 240),
                         "per-clip rotation must keep the output frame dimensions identical")
        frame = _frame_rgb(output, 0.5)

        top = _region_rgb(frame, 130, 10, 60, 40)
        bottom = _region_rgb(frame, 130, 190, 60, 40)
        left_top = _region_rgb(frame, 70, 20, 40, 40)
        right_top = _region_rgb(frame, 210, 20, 40, 40)

        # The original left/right red/blue split becomes a top/bottom split.
        self.assertEqual({_color_name(top), _color_name(bottom)}, {"red", "blue"},
                         f"expected red/blue top and bottom, got {top} and {bottom}")
        self.assertEqual(_color_name(left_top), _color_name(top),
                         f"top row should not vary left-to-right after 90 degree rotation: {left_top} vs {top}")
        self.assertEqual(_color_name(right_top), _color_name(top),
                         f"top row should not vary left-to-right after 90 degree rotation: {right_top} vs {top}")

    def test_per_clip_speed_2x_halves_duration_and_preserves_pitch(self):
        plan = _plan_from_layers(
            [_v_clip("clip1", 0.0, 2.0, 0.0, speed=2.0, source_path=str(self.red))],
            [_a_clip("a1", 0.0, 2.0, 0.0, speed=2.0, source_path=str(self.red))],
            duration=2.0,
        )
        self.assertEqual(plan["video"][0]["speed"], 2.0)
        self.assertEqual(plan["audio"][0]["speed"], 2.0)

        workdir = self._workdir()
        video = edited_video(str(self.red), plan, str(workdir / "cache_video"))
        audio = edited_audio(str(self.red), plan, str(workdir / "cache_audio"))
        self.assertAlmostEqual(_media_duration(video), 2.0, delta=0.2)
        self.assertAlmostEqual(_media_duration(audio), 2.0, delta=0.2)
        _assert_red(self, _region_rgb(_frame_rgb(video, 0.5), 100, 80, 100, 80))
        freq = _dominant_freq(audio, 0.5, window=0.5)
        self.assertAlmostEqual(
            freq, 440.0, delta=25.0,
            msg=f"2.0x per-clip speed via atempo should preserve 440Hz pitch while halving duration, got {freq:.1f}Hz",
        )

    def test_per_clip_freeze_holds_video_frame_and_silences_audio(self):
        plan = {
            "duration": 5.5,
            "video": [
                {"start": 0.0, "end": 2.0, "source_start": 0.0},
                {"start": 2.0, "end": 3.5, "source_start": 2.0, "freeze": True},
                {"start": 3.5, "end": 5.5, "source_start": 2.0},
            ],
            "audio": [
                {"start": 0.0, "end": 2.0, "source_start": 0.0},
                {"start": 2.0, "end": 3.5, "source_start": 2.0, "freeze": True},
                {"start": 3.5, "end": 5.5, "source_start": 2.0},
            ],
        }
        workdir = self._workdir()
        video = edited_video(str(self.moving), plan, str(workdir / "cache"))
        audio = edited_audio(str(self.moving), plan, str(workdir / "cache"))
        self.assertAlmostEqual(_media_duration(video), 5.5, delta=0.2)

        inside_a = _frame_rgb(video, 2.3)
        inside_b = _frame_rgb(video, 3.2)
        inside_color = _region_rgb(inside_a, 120, 80, 80, 80)
        inside_color_b = _region_rgb(inside_b, 120, 80, 80, 80)
        self.assertLess(
            float(np.max(np.abs(np.asarray(inside_color) - np.asarray(inside_color_b)))), 2.0,
            f"frozen frame color changed during freeze: {inside_color} vs {inside_color_b}",
        )
        self.assertLess(
            float(np.mean(np.abs(inside_a - inside_b))), 1.0,
            "frozen frame pixels must stay constant across the freeze interval",
        )
        moving_before = _frame_rgb(video, 0.6)
        still_before = _frame_rgb(video, 1.5)
        self.assertGreater(
            float(np.mean(np.abs(moving_before - still_before))), 8.0,
            "source clip before freeze should be visibly moving",
        )
        self.assertGreater(
            float(np.mean(np.abs(still_before - inside_a))), 8.0,
            "freeze frame should differ from an earlier moving frame",
        )

        before_rms = _rms(audio, 0.5, 1.0)
        during_rms = _rms(audio, 2.2, 1.1)
        after_rms = _rms(audio, 3.8, 1.0)
        self.assertGreater(before_rms, 1000.0)
        self.assertLess(during_rms, 5.0, f"audio must be silent during freeze, RMS={during_rms}")
        self.assertGreater(after_rms, 1000.0)

    def test_per_clip_volume_and_mute(self):
        plan = {
            "duration": 3.0,
            "video": [
                {"start": 0.0, "end": 1.0, "source_start": 0.0},
                {"start": 1.0, "end": 2.0, "source_start": 1.0},
                {"start": 2.0, "end": 3.0, "source_start": 2.0},
            ],
            "audio": [
                {"start": 0.0, "end": 1.0, "source_start": 0.0, "volume": 0.25},
                {"start": 1.0, "end": 2.0, "source_start": 1.0, "muted": True},
                {"start": 2.0, "end": 3.0, "source_start": 2.0, "volume": 1.0},
            ],
        }
        audio = edited_audio(str(self.red), plan, str(self._workdir() / "cache"))
        self.assertAlmostEqual(_media_duration(audio), 3.0, delta=0.2)
        rms_quarter = _rms(audio, 0.25, 0.5)
        rms_muted = _rms(audio, 1.25, 0.5)
        rms_full = _rms(audio, 2.25, 0.5)
        self.assertGreater(rms_full, 500.0)
        self.assertLess(rms_muted, 5.0, f"muted clip must be silent, RMS={rms_muted}")
        ratio = rms_quarter / rms_full
        self.assertAlmostEqual(ratio, 0.25, delta=0.03,
                               msg=f"0.25 volume clip RMS ratio was {ratio:.4f}")

    def test_segment_cache_isolation_tracks_transform_freeze_and_volume(self):
        workdir = self._workdir()
        cache = str(workdir / "cache")

        # Transform changes the rendered video cache entry and pixels.
        base_video = {
            "duration": 3.0,
            "video": [{"start": 0.0, "end": 2.0, "source_start": 0.0}],
            "audio": [],
        }
        flip_video = {
            "duration": 3.0,
            "video": [{
                "start": 0.0, "end": 2.0, "source_start": 0.0,
                "transform": {
                    "x": 0.0, "y": 0.0, "scale_x": 1.0, "scale_y": 1.0,
                    "rotation": 0.0, "flip_h": True, "flip_v": False,
                },
            }],
            "audio": [],
        }
        base_out = edited_video(str(self.split), base_video, cache)
        flip_out = edited_video(str(self.split), flip_video, cache)
        self.assertNotEqual(base_out, flip_out)
        _assert_red(self, _region_rgb(_frame_rgb(base_out, 0.5), 20, 80, 80, 80))
        _assert_blue(self, _region_rgb(_frame_rgb(flip_out, 0.5), 20, 80, 80, 80))

        # Freeze changes the rendered video cache entry and content.
        moving_base = {
            "duration": 3.0,
            "video": [{"start": 0.0, "end": 2.0, "source_start": 0.0}],
            "audio": [],
        }
        frozen = {
            "duration": 3.0,
            "video": [{"start": 0.0, "end": 2.0, "source_start": 0.0, "freeze": True}],
            "audio": [],
        }
        moving_out = edited_video(str(self.moving), moving_base, cache)
        freeze_out = edited_video(str(self.moving), frozen, cache)
        self.assertNotEqual(moving_out, freeze_out)
        self.assertGreater(
            float(np.mean(np.abs(_frame_rgb(moving_out, 0.5) - _frame_rgb(moving_out, 1.5)))),
            8.0,
        )
        self.assertLess(
            float(np.mean(np.abs(_frame_rgb(freeze_out, 0.5) - _frame_rgb(freeze_out, 1.5)))),
            1.0,
        )

        # Volume changes the rendered audio cache entry and amplitude.
        base_audio = {
            "duration": 3.0,
            "audio": [{"start": 0.0, "end": 2.0, "source_start": 0.0, "volume": 1.0}],
        }
        half_audio = {
            "duration": 3.0,
            "audio": [{"start": 0.0, "end": 2.0, "source_start": 0.0, "volume": 0.5}],
        }
        base_wav = edited_audio(str(self.red), base_audio, cache)
        half_wav = edited_audio(str(self.red), half_audio, cache)
        self.assertNotEqual(base_wav, half_wav)
        base_rms = _rms(base_wav, 0.25, 0.5)
        half_rms = _rms(half_wav, 0.25, 0.5)
        self.assertGreater(base_rms, 500.0)
        self.assertAlmostEqual(half_rms / base_rms, 0.5, delta=0.03)


@unittest.skipUnless(FFMPEG_AVAILABLE, "Bundled FFmpeg required")
class Phase4CapCutDraftExportTests(_MediaCase):
    def _snapshot(self, plan, timeline, source_path):
        return {
            "source_video": os.path.abspath(str(source_path)),
            "original_audio": os.path.abspath(str(source_path)),
            "original_volume": 1.0,
            "source_edits": plan,
            "timeline": timeline.to_dict(),
        }

    def _export(self, snapshot):
        destination = self._workdir() / "draft"
        exporter = CapCutDraftExporter(ffmpeg=str(FFMPEG), ffprobe=str(FFPROBE))
        result = exporter.export(snapshot, destination)
        draft = json.loads((destination / "draft_content.json").read_text(encoding="utf-8"))
        return destination, draft, result

    def _timeline(self, v_layers, a_layers, duration):
        return Timeline(
            duration=float(duration),
            tracks=_tracks(v_layers, a_layers),
            composition_width=320,
            composition_height=240,
            fps=24.0,
        )

    def test_transform_plan_emits_per_clip_transform_warning(self):
        timeline = self._timeline(
            [_v_clip(
                "v", 0.0, 2.0, 0.0,
                flip_h=True, flip_v=False,
                transform=Transform(x=12.0, scale_x=1.1, rotation=15.0),
                source_path=str(self.red),
            )],
            [_a_clip("a", 0.0, 2.0, 0.0, source_path=str(self.red))],
            2.0,
        )
        plan = rp.render_plan(timeline.tracks, timeline.duration)
        self.assertIsNotNone(plan["video"][0].get("transform"))
        _, _, result = self._export(self._snapshot(plan, timeline, self.red))
        warnings = " | ".join(result["warnings"]).lower()
        self.assertIn("per-clip", warnings)
        self.assertIn("transform", warnings)
        self.assertIn("flip", warnings)
        self.assertTrue(any("transform" in warning.lower() and "flip" in warning.lower()
                            for warning in result["warnings"]), result["warnings"])

    def test_clip_level_freeze_exports_photo_freeze_segment(self):
        timeline = self._timeline(
            [_v_clip("v", 0.0, 2.0, 0.0, freeze_frame=True, source_path=str(self.red))],
            [_a_clip("a", 0.0, 2.0, 0.0, source_path=str(self.red))],
            2.0,
        )
        plan = rp.render_plan(timeline.tracks, timeline.duration)
        self.assertIs(plan["video"][0].get("freeze"), True)
        _, draft, _ = self._export(self._snapshot(plan, timeline, self.red))

        video_materials = draft["materials"]["videos"]
        photo_materials = [material for material in video_materials if material.get("type") == "photo"]
        self.assertEqual(len(photo_materials), 1, video_materials)
        photo = photo_materials[0]
        self.assertTrue(Path(photo["path"]).is_file(), photo["path"])

        tracks = {track["name"]: track["segments"] for track in draft["tracks"]}
        v1 = tracks["V1 Video"]
        self.assertEqual(len(v1), 1)
        self.assertEqual(v1[0]["material_id"], photo["id"])
        self.assertEqual(v1[0]["target_timerange"], {"start": 0, "duration": 2_000_000})
        self.assertAlmostEqual(float(v1[0]["speed"]), 1.0, places=6)

    def test_per_clip_a1_mute_and_volume_in_draft_audio(self):
        timeline = self._timeline(
            [_v_clip("v", 0.0, 2.0, 0.0, source_path=str(self.red))],
            [
                _a_clip("a1", 0.0, 1.0, 0.0, muted=True, source_path=str(self.red)),
                _a_clip("a2", 1.0, 2.0, 1.0, volume=0.5, source_path=str(self.red)),
            ],
            2.0,
        )
        plan = rp.render_plan(timeline.tracks, timeline.duration)
        self.assertIs(plan["audio"][0].get("muted"), True)
        self.assertEqual(plan["audio"][1].get("volume"), 0.5)
        _, draft, _ = self._export(self._snapshot(plan, timeline, self.red))

        tracks = {track["name"]: track["segments"] for track in draft["tracks"]}
        self.assertIn("A1 Original", tracks)
        segments = tracks["A1 Original"]
        self.assertEqual(len(segments), 1, segments)
        segment = segments[0]
        self.assertEqual(segment["target_timerange"], {"start": 1_000_000, "duration": 1_000_000})
        self.assertAlmostEqual(float(segment["volume"]), 0.5, places=6)
        # No audible segment exists over the muted first second.
        self.assertFalse(any(
            item["target_timerange"]["start"] == 0 and float(item.get("volume", 0.0)) > 0.0
            for item in segments
        ))


@unittest.skipUnless(FFMPEG_AVAILABLE, "Bundled FFmpeg required")
class Phase4SourceEditsControllerTests(_MediaCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        import test_performance_queue as harness
        cls.harness = harness
        harness.PerformanceQueueTests.setUpClass()

    @classmethod
    def tearDownClass(cls):
        cls.harness.PerformanceQueueTests.tearDownClass()

    def setUp(self):
        host = self.harness.PerformanceQueueTests()
        host.setUp()
        self.addCleanup(host.tearDown)
        self.gui = host.editor(str(self.red))
        self.tl = self.gui.timeline
        self.ed = self.gui.source_edits
        self._prepare_sequence()

    def _prepare_sequence(self):
        self.v_track, self.a_track = self.ed.tracks()
        self.assertEqual(len(self.v_track.layers), 1)
        self.assertEqual(len(self.a_track.layers), 1)
        self.tl._base_video_duration = 4.0
        self.tl._duration = 4.0
        self.tl._timeline.duration = 4.0
        self.tl._timeline.media_sources = {
            "primary": {
                "path": os.path.abspath(str(self.red)),
                "label": self.red.name,
                "duration": 4.0,
            }
        }
        self.tl.source_tracks_edited = False
        self.ed.linked = True
        self.ed.ripple = False
        for track in (self.v_track, self.a_track):
            track.locked = False
            clip = track.layers[0]
            clip.start = 0.0
            clip.end = 4.0
            clip.source_start = 0.0
            clip.locked = False
            clip.source = str(self.red)
            clip.source_id = "primary"
            clip.metadata = {
                "source_start": 0.0,
                "source_id": "primary",
                "source_path": str(self.red),
            }
        self.v_id = self.v_track.layers[0].id
        self.a_id = self.a_track.layers[0].id
        self.tl._selected_layer_id = self.v_id
        self.tl._selected_layer_ids = {self.v_id}
        self.gui._timeline_timing_undo_stack.clear()
        self.gui._timeline_timing_redo_stack.clear()

    def _snapshot(self):
        model = self.tl._timeline
        tracks = {}
        for track in model.tracks:
            tracks[track.name] = {
                "locked": bool(track.locked),
                "layers": [deepcopy(layer.to_dict()) for layer in track.layers],
            }
        return {
            "tracks": tracks,
            "media_sources": deepcopy(model.media_sources),
            "plan": self.ed.plan(),
            "edited": bool(self.tl.source_tracks_edited),
            "duration": round(float(self.tl._duration), 6),
            "model_duration": round(float(model.duration), 6),
            "selected": self.tl._selected_layer_id,
        }

    def _spans(self, layers):
        return [(round(layer.start, 3), round(layer.end, 3)) for layer in layers]

    def _clear_locks(self):
        for track in self.tl._timeline.tracks:
            track.locked = False
            for layer in track.layers:
                layer.locked = False

    @staticmethod
    def _unexpected_dialog(*args, **kwargs):
        raise AssertionError(f"Unexpected dialog: {args}")

    def test_clip_operations_undo_and_redo_restore_state_and_media_sources(self):
        with patch.object(QMessageBox, "information", side_effect=self._unexpected_dialog), \
                patch.object(QMessageBox, "warning", side_effect=self._unexpected_dialog):
            snapshots = [self._snapshot()]

            # 1. Per-clip speed (2.0x halves the timeline span for linked V1/A1).
            self.assertTrue(self.ed.set_clip_speed(self.v_id, 2.0))
            snapshots.append(self._snapshot())
            v_clip = next(clip for clip in self.v_track.layers if clip.id == self.v_id)
            a_clip = next(clip for clip in self.a_track.layers if clip.id == self.a_id)
            self.assertAlmostEqual(v_clip.speed, 2.0, places=6)
            self.assertAlmostEqual(v_clip.end, 2.0, places=3)
            self.assertAlmostEqual(a_clip.speed, 2.0, places=6)
            self.assertAlmostEqual(a_clip.end, 2.0, places=3)
            self.assertEqual(self.ed.plan()["video"][0]["speed"], 2.0)

            # 2. Per-clip volume and mute.
            self.assertTrue(self.ed.set_clip_volume(self.a_id, 0.35, muted=True))
            snapshots.append(self._snapshot())
            v_clip = next(clip for clip in self.v_track.layers if clip.id == self.v_id)
            a_clip = next(clip for clip in self.a_track.layers if clip.id == self.a_id)
            self.assertAlmostEqual(a_clip.volume, 0.35, places=6)
            self.assertTrue(a_clip.muted)
            self.assertAlmostEqual(v_clip.volume, 0.35, places=6)
            self.assertTrue(v_clip.muted)
            self.assertEqual(self.ed.plan()["audio"][0]["volume"], 0.35)
            self.assertIs(self.ed.plan()["audio"][0]["muted"], True)

            # 3. Per-clip transform + flips.
            self.assertTrue(self.ed.set_clip_transform(
                self.v_id, x=12.0, y=-8.0, scale_x=1.25, scale_y=0.75,
                rotation=90.0, flip_h=True, flip_v=True,
            ))
            snapshots.append(self._snapshot())
            v_clip = next(clip for clip in self.v_track.layers if clip.id == self.v_id)
            self.assertAlmostEqual(v_clip.transform.x, 12.0, places=6)
            self.assertAlmostEqual(v_clip.transform.y, -8.0, places=6)
            self.assertAlmostEqual(v_clip.transform.scale_x, 1.25, places=6)
            self.assertAlmostEqual(v_clip.transform.scale_y, 0.75, places=6)
            self.assertAlmostEqual(v_clip.transform.rotation, 90.0, places=6)
            self.assertTrue(v_clip.flip_h)
            self.assertTrue(v_clip.flip_v)
            transform_row = self.ed.plan()["video"][0]["transform"]
            self.assertIs(transform_row["flip_h"], True)
            self.assertIs(transform_row["flip_v"], True)
            self.assertEqual(transform_row["rotation"], 90.0)

            # 4. Insert a 1.5s freeze frame at 0.5s (splits clips, A1 gets a silent gap).
            self.assertTrue(self.ed.insert_freeze_frame(self.v_id, 0.5, 1.5))
            snapshots.append(self._snapshot())
            self.assertEqual(self._spans(self.v_track.layers), [(0.0, 0.5), (0.5, 2.0), (2.0, 3.5)])
            self.assertEqual(self._spans(self.a_track.layers), [(0.0, 0.5), (2.0, 3.5)])
            freeze_clip = next(clip for clip in self.v_track.layers
                               if abs(clip.start - 0.5) < 1e-6)
            self.assertTrue(freeze_clip.freeze_frame)
            self.assertTrue(freeze_clip.metadata.get("freeze_frame"))
            self.assertAlmostEqual(freeze_clip.end - freeze_clip.start, 1.5, places=3)
            plan_video = self.ed.plan()["video"]
            self.assertTrue(any(row.get("freeze") for row in plan_video))

            # 5. Replace the first clip source: all clip properties must be preserved.
            before_replace = next(clip for clip in self.v_track.layers if clip.id == self.v_id)
            before_fields = {
                "start": before_replace.start,
                "end": before_replace.end,
                "speed": before_replace.speed,
                "volume": before_replace.volume,
                "muted": before_replace.muted,
                "transform": before_replace.transform.to_dict(),
                "flip_h": before_replace.flip_h,
                "flip_v": before_replace.flip_v,
                "source_start": before_replace.source_start,
            }
            self.assertTrue(self.ed.replace_clip_source(self.v_id, str(self.blue)))
            snapshots.append(self._snapshot())
            replaced = next(clip for clip in self.v_track.layers if clip.id == self.v_id)
            self.assertEqual(
                {
                    "start": replaced.start,
                    "end": replaced.end,
                    "speed": replaced.speed,
                    "volume": replaced.volume,
                    "muted": replaced.muted,
                    "transform": replaced.transform.to_dict(),
                    "flip_h": replaced.flip_h,
                    "flip_v": replaced.flip_v,
                    "source_start": replaced.source_start,
                },
                before_fields,
            )
            self.assertEqual(replaced.source, os.path.abspath(str(self.blue)))
            new_sid = replaced.source_id
            self.assertNotEqual(new_sid, "primary")
            self.assertEqual(replaced.metadata["source_id"], new_sid)
            self.assertEqual(replaced.metadata["source_path"], os.path.abspath(str(self.blue)))
            self.assertEqual(
                self.tl._timeline.media_sources[new_sid]["path"],
                os.path.abspath(str(self.blue)),
            )
            self.assertEqual(self.ed.plan()["video"][0]["source_id"], new_sid)
            # The aligned linked A1 piece is replaced as well.
            a_partner = next(clip for clip in self.a_track.layers
                             if abs(clip.start - before_fields["start"]) < 1e-6
                             and abs(clip.end - before_fields["end"]) < 1e-6)
            self.assertEqual(a_partner.source, os.path.abspath(str(self.blue)))
            self.assertEqual(a_partner.source_id, new_sid)

            # 6. Insert a new library clip at the playhead, registering a new media source.
            with patch.object(self.ed, "_current_playhead_source_time", return_value=3.5):
                self.assertTrue(self.ed.insert_clip_at_playhead(str(self.split)))
            snapshots.append(self._snapshot())
            self.assertEqual(self._spans(self.v_track.layers),
                             [(0.0, 0.5), (0.5, 2.0), (2.0, 3.5), (3.5, 7.5)])
            inserted_video = self.v_track.layers[-1]
            inserted_audio = self.a_track.layers[-1]
            self.assertAlmostEqual(inserted_video.start, 3.5, places=3)
            self.assertAlmostEqual(inserted_video.end, 7.5, places=3)
            self.assertAlmostEqual(inserted_audio.start, 3.5, places=3)
            self.assertAlmostEqual(inserted_audio.end, 7.5, places=3)
            self.assertNotIn(inserted_video.source_id, ("primary", new_sid))
            self.assertEqual(
                self.tl._timeline.media_sources[inserted_video.source_id]["path"],
                os.path.abspath(str(self.split)),
            )
            self.assertEqual(self.ed.plan()["sources"][inserted_video.source_id],
                             os.path.abspath(str(self.split)))
            self.assertAlmostEqual(self.tl._duration, 7.5, places=3)

            # Undo every step in reverse, including media_sources restoration.
            for expected in reversed(snapshots[:-1]):
                self.assertTrue(self.gui.undo_last_timeline_timing_edit())
                self.assertEqual(self._snapshot(), expected)
            self.assertEqual(set(self.tl._timeline.media_sources), {"primary"})
            self.assertEqual(self.ed.plan(), {})
            self.assertFalse(self.tl.source_tracks_edited)
            self.assertAlmostEqual(self.tl._duration, 4.0, places=3)

            # Redo every step forward, including media_sources restoration.
            for expected in snapshots[1:]:
                self.assertTrue(self.gui.redo_last_timeline_timing_edit())
                self.assertEqual(self._snapshot(), expected)
            self.assertEqual(self.ed.plan()["sources"][inserted_video.source_id],
                             os.path.abspath(str(self.split)))
            self.assertEqual(
                self.tl._timeline.media_sources[new_sid]["path"],
                os.path.abspath(str(self.blue)),
            )

    def test_locked_track_or_clip_refuses_every_phase4_operation(self):
        base = self._snapshot()
        v_clip = self.v_track.layers[0]
        a_clip = self.a_track.layers[0]
        operations = [
            ("set_clip_speed",
             lambda: self.ed.set_clip_speed(self.v_id, 2.0), self.v_track, v_clip),
            ("set_clip_volume",
             lambda: self.ed.set_clip_volume(self.a_id, 0.5, muted=True), self.a_track, a_clip),
            ("set_clip_transform",
             lambda: self.ed.set_clip_transform(self.v_id, flip_h=True), self.v_track, v_clip),
            ("insert_freeze_frame",
             lambda: self.ed.insert_freeze_frame(self.v_id, 1.5, 1.5), self.v_track, v_clip),
            ("insert_clip_at_playhead",
             lambda: self.ed.insert_clip_at_playhead(str(self.blue), insert_at=2.0),
             self.v_track, v_clip),
            ("replace_clip_source",
             lambda: self.ed.replace_clip_source(self.v_id, str(self.blue)),
             self.v_track, v_clip),
        ]
        for name, action, track, clip in operations:
            for lock_mode in ("track", "clip"):
                with self.subTest(operation=name, lock=lock_mode):
                    self._clear_locks()
                    history_len = len(self.gui._timeline_timing_undo_stack)
                    if lock_mode == "track":
                        track.locked = True
                    else:
                        clip.locked = True
                    try:
                        with patch.object(QMessageBox, "information", return_value=QMessageBox.Ok) as info, \
                                patch.object(QMessageBox, "warning", return_value=QMessageBox.Ok):
                            result = action()
                        self.assertFalse(result)
                        self.assertTrue(info.called, "locked operation must inform the user")
                    finally:
                        self._clear_locks()
                    self.assertEqual(len(self.gui._timeline_timing_undo_stack), history_len)
                    self.assertEqual(self._snapshot(), base)


if __name__ == "__main__":
    unittest.main()
