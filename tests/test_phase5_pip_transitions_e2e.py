"""Phase 5 acceptance coverage: clip transitions, dedicated PiP track, CPU benchmark, controller edits.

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
import time
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
for folder in (ROOT, ROOT / "app", ROOT / "ui", ROOT / "tests"):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))

import numpy as np
from PySide6.QtWidgets import QMessageBox

from app.layers.audio import AudioLayer
from app.layers.base import LayerType
from app.layers.keyframe import Keyframe, KeyframeTrack
from app.layers.timeline import Timeline, Track
from app.layers.transform import Transform
from app.layers.video import VideoLayer
from app.services import render_plan as rp
from app.services import source_render as sr
from app.services.pip_and_transitions import (
    PIP_TRACK_NAME,
    SUPPORTED_TRANSITIONS,
    apply_clip_transitions,
    apply_pip_layers,
    extract_pip_layers,
)
from app.services.source_render import build_mpv_edl, edited_audio, edited_video


FFMPEG = ROOT / "bin/ffmpeg/ffmpeg.exe"
FFPROBE = ROOT / "bin/ffmpeg/ffprobe.exe"
FFMPEG_AVAILABLE = FFMPEG.is_file() and FFPROBE.is_file()
CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

_MEDIA = None


def _run_ffmpeg(*args, timeout=180):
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
    root = Path(tempfile.mkdtemp(prefix="capcap-phase5-"))
    atexit.register(shutil.rmtree, str(root), True)

    def make_clip(name, color, *, size="320x240", duration=2.0, freq=None):
        path = root / name
        args = ["-f", "lavfi", "-i", f"color=c={color}:s={size}:r=24:d={duration}"]
        if freq is not None:
            args += [
                "-f", "lavfi", "-i",
                f"sine=frequency={freq}:sample_rate=48000:duration={duration}",
                "-ac", "2", "-ar", "48000",
                "-c:a", "aac", "-b:a", "128k", "-shortest",
            ]
        args += [
            "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
            str(path),
        ]
        _run_ffmpeg(*args)
        return path

    red4 = make_clip("red4.mp4", "red", duration=4, freq=440)
    red2 = make_clip("red2.mp4", "red", duration=2, freq=440)
    blue2 = make_clip("blue2.mp4", "blue", duration=2, freq=880)
    # "lime" is bright RGB green (0,255,0); FFmpeg's "green" is (0,128,0).
    green2 = make_clip("green2.mp4", "lime", duration=2, freq=660)
    red1 = make_clip("red1.mp4", "red", duration=1)
    red720 = make_clip("red720.mp4", "red", size="1280x720", duration=2)
    blue720 = make_clip("blue720.mp4", "blue", size="1280x720", duration=2)
    green720 = make_clip("green720.mp4", "lime", size="1280x720", duration=2)

    _MEDIA = {
        "root": root,
        "red4": red4,
        "red2": red2,
        "blue2": blue2,
        "green2": green2,
        "red1": red1,
        "red720": red720,
        "blue720": blue720,
        "green720": green720,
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
    transition=None,
    source_path="",
    source_id="primary",
    transform=None,
    filters=None,
    locked=False,
):
    layer = VideoLayer(
        id=lid,
        name=lid,
        start=float(start),
        end=float(end),
        source=str(source_path or ""),
        source_start=float(source_start),
        source_id=source_id,
        locked=locked,
        metadata={"source_start": float(source_start), "source_id": source_id},
    )
    if transition is not None:
        layer.transition = dict(transition)
    if transform is not None:
        layer.transform = transform
    if filters:
        layer.filters = dict(filters)
    return layer


def _a_clip(
    lid,
    start,
    end,
    source_start=0.0,
    *,
    transition=None,
    source_path="",
    source_id="primary",
    locked=False,
):
    layer = AudioLayer(
        id=lid,
        name=lid,
        start=float(start),
        end=float(end),
        source=str(source_path or ""),
        source_start=float(source_start),
        source_id=source_id,
        locked=locked,
        metadata={"source_start": float(source_start), "source_id": source_id},
    )
    if transition is not None:
        layer.transition = dict(transition)
    return layer


def _plan_from_layers(v_layers, a_layers, duration, sources=None):
    return rp.render_plan(_tracks(v_layers, a_layers), float(duration), sources=sources)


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


def _pip_timeline(
    source_path,
    *,
    start=0.0,
    end=2.0,
    x=0.05,
    y=0.05,
    scale_x=0.3,
    scale_y=0.3,
    crop=None,
    keyframes=None,
):
    transform = Transform(
        x=float(x),
        y=float(y),
        scale_x=float(scale_x),
        scale_y=float(scale_y),
        keyframes=list(keyframes or []),
    )
    layer = VideoLayer(
        id="pip_1",
        name="pip_1",
        source=str(source_path),
        start=float(start),
        end=float(end),
        source_start=0.0,
        z_index=10,
        transform=transform,
        filters={"crop": dict(crop)} if crop else {},
        metadata={"source_path": str(source_path), "normalized": True},
    )
    return Timeline(
        duration=float(end),
        tracks=[Track(name=PIP_TRACK_NAME, type=LayerType.VIDEO, layers=[layer])],
        composition_width=320,
        composition_height=240,
        fps=24.0,
    )


def _motion_keyframes(end=2.0):
    return [
        KeyframeTrack("x", [Keyframe(0.0, 0.05), Keyframe(float(end), 0.65)]),
        KeyframeTrack("y", [Keyframe(0.0, 0.05), Keyframe(float(end), 0.65)]),
    ]


class Phase5ModelAndRenderPlanInvariantTests(unittest.TestCase):
    def test_video_layer_transition_serialization_and_round_trip(self):
        default = VideoLayer(id="v_default", name="Default", start=0.0, end=2.0)
        data = default.to_dict()
        self.assertNotIn("transition", data, "empty transition must be omitted from to_dict()")
        round_tripped = VideoLayer.from_dict(data)
        self.assertEqual(round_tripped.transition, {})
        self.assertNotIn("transition", round_tripped.to_dict())

        with_tx = VideoLayer(
            id="v_tx", name="With transition", start=1.0, end=3.0,
            transition={"type": "fade", "duration": 0.4},
        )
        tx_data = with_tx.to_dict()
        self.assertEqual(tx_data.get("transition"), {"type": "fade", "duration": 0.4})
        restored = VideoLayer.from_dict(tx_data)
        self.assertEqual(restored.transition, {"type": "fade", "duration": 0.4})
        self.assertEqual(restored.to_dict(), tx_data)

        # Missing transition key and explicit None/empty dict both restore to empty.
        no_key = dict(tx_data)
        no_key.pop("transition", None)
        self.assertEqual(VideoLayer.from_dict(no_key).transition, {})
        self.assertEqual(VideoLayer.from_dict({**tx_data, "transition": None}).transition, {})
        self.assertEqual(VideoLayer.from_dict({**tx_data, "transition": {}}).transition, {})

    def test_render_plan_emits_valid_transition_marks_changed_and_skips_coalescing(self):
        audio = [_a_clip("a", 0.0, 4.0, 0.0)]

        # Valid transition on the left clip: emitted, plan changed, no coalescing.
        left = _plan_from_layers(
            [
                _v_clip("v1", 0.0, 2.0, 0.0, transition={"type": "fade", "duration": 0.4}),
                _v_clip("v2", 2.0, 4.0, 2.0),
            ],
            audio,
            4.0,
        )
        self.assertNotEqual(left, {})
        self.assertEqual(len(left["video"]), 2)
        self.assertEqual(left["video"][0]["transition"], {"type": "fade", "duration": 0.4})
        self.assertNotIn("transition", left["video"][1])
        left_parts = rp.source_parts(left, "video")
        self.assertEqual(len(left_parts), 2)
        self.assertEqual(left_parts[0].transition, ("fade", 0.4))
        self.assertIsNone(left_parts[1].transition)

        # Valid transition on the right clip: also prevents coalescing.
        right = _plan_from_layers(
            [
                _v_clip("v1", 0.0, 2.0, 0.0),
                _v_clip("v2", 2.0, 4.0, 2.0, transition={"type": "dissolve", "duration": 0.6}),
            ],
            audio,
            4.0,
        )
        self.assertNotEqual(right, {})
        self.assertEqual(len(right["video"]), 2)
        self.assertNotIn("transition", right["video"][0])
        self.assertEqual(right["video"][1]["transition"], {"type": "dissolve", "duration": 0.6})
        right_parts = rp.source_parts(right, "video")
        self.assertEqual(len(right_parts), 2)
        self.assertIsNone(right_parts[0].transition)
        self.assertEqual(right_parts[1].transition, ("dissolve", 0.6))

        # All supported transition types are accepted by render_plan.
        for tx_type in SUPPORTED_TRANSITIONS:
            plan = _plan_from_layers(
                [
                    _v_clip("v1", 0.0, 2.0, 0.0, transition={"type": tx_type, "duration": 0.3}),
                    _v_clip("v2", 2.0, 4.0, 2.0),
                ],
                audio,
                4.0,
            )
            self.assertEqual(plan["video"][0].get("transition"), {"type": tx_type, "duration": 0.3})

        # Audio track transitions are also serialized and prevent coalescing.
        audio_tx = _plan_from_layers(
            [_v_clip("v", 0.0, 4.0, 0.0)],
            [
                _a_clip("a1", 0.0, 2.0, 0.0, transition={"type": "fade", "duration": 0.4}),
                _a_clip("a2", 2.0, 4.0, 2.0),
            ],
            4.0,
        )
        self.assertEqual(len(audio_tx["audio"]), 2)
        self.assertEqual(audio_tx["audio"][0]["transition"], {"type": "fade", "duration": 0.4})
        self.assertNotIn("transition", audio_tx["audio"][1])

    def test_render_plan_omits_invalid_or_empty_transitions(self):
        audio = [_a_clip("a", 0.0, 4.0, 0.0)]

        # Invalid type, non-positive duration, non-numeric duration, and empty dict all act
        # like no transition: default contiguous clips coalesce and the plan stays empty.
        for bad in (
            {},
            {"type": "not-a-transition", "duration": 0.4},
            {"type": "fade", "duration": 0.0},
            {"type": "fade", "duration": -0.5},
            {"type": "fade", "duration": "oops"},
            {"type": "fade"},
            {"duration": 0.4},
        ):
            with self.subTest(bad=bad):
                plan = _plan_from_layers(
                    [
                        _v_clip("v1", 0.0, 2.0, 0.0, transition=bad),
                        _v_clip("v2", 2.0, 4.0, 2.0),
                    ],
                    audio,
                    4.0,
                )
                self.assertEqual(plan, {})
                # layer_transition must return None for every invalid entry.
                clip = _v_clip("v", 0.0, 2.0, 0.0, transition=bad)
                self.assertIsNone(rp.layer_transition(clip))

        # A valid transition followed by an invalid one still preserves the valid transition.
        mixed = _plan_from_layers(
            [
                _v_clip("v1", 0.0, 2.0, 0.0, transition={"type": "wipeleft", "duration": 0.25}),
                _v_clip("v2", 2.0, 4.0, 2.0, transition={"type": "bogus", "duration": 1.0}),
            ],
            audio,
            4.0,
        )
        self.assertEqual(len(mixed["video"]), 2)
        self.assertEqual(mixed["video"][0]["transition"], {"type": "wipeleft", "duration": 0.25})
        self.assertNotIn("transition", mixed["video"][1])

    def test_build_mpv_edl_returns_empty_when_any_video_part_has_transition(self):
        with tempfile.TemporaryDirectory() as cache:
            normal = {
                "duration": 4.0,
                "video": [{"start": 0.0, "end": 4.0, "source_start": 1.0}],
                "audio": [],
            }
            self.assertTrue(build_mpv_edl("source.mp4", normal, cache).startswith("edl://!no_chapters;"))

            tx_first = {
                "duration": 4.0,
                "video": [
                    {
                        "start": 0.0, "end": 2.0, "source_start": 0.0,
                        "transition": {"type": "fade", "duration": 0.4},
                    },
                    {"start": 2.0, "end": 4.0, "source_start": 2.0},
                ],
                "audio": [],
            }
            self.assertEqual(build_mpv_edl("source.mp4", tx_first, cache), "")

            tx_second = {
                "duration": 4.0,
                "video": [
                    {"start": 0.0, "end": 2.0, "source_start": 0.0},
                    {
                        "start": 2.0, "end": 4.0, "source_start": 2.0,
                        "transition": {"type": "fade", "duration": 0.4},
                    },
                ],
                "audio": [],
            }
            self.assertEqual(build_mpv_edl("source.mp4", tx_second, cache), "")


@unittest.skipUnless(FFMPEG_AVAILABLE, "Bundled FFmpeg required")
class _MediaCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        media = _synthetic_media()
        cls.media_root = media["root"]
        cls.red4 = media["red4"]
        cls.red2 = media["red2"]
        cls.blue2 = media["blue2"]
        cls.green2 = media["green2"]
        cls.red1 = media["red1"]
        cls.red720 = media["red720"]
        cls.blue720 = media["blue720"]
        cls.green720 = media["green720"]

    def _workdir(self):
        directory = tempfile.TemporaryDirectory(prefix="case-", dir=self.media_root)
        self.addCleanup(directory.cleanup)
        return Path(directory.name)


@unittest.skipUnless(FFMPEG_AVAILABLE, "Bundled FFmpeg required")
class Phase5ClipTransitionsE2ETests(_MediaCase):
    def test_real_ffmpeg_fade_transition_between_red_and_blue_segments(self):
        transition = {"type": "fade", "duration": 0.4}
        plan = _plan_from_layers(
            [
                _v_clip("v1", 0.0, 2.0, 0.0, source_path=str(self.red2), transition=transition),
                _v_clip("v2", 2.0, 4.0, 0.0, source_path=str(self.blue2), source_id="s_blue"),
            ],
            [
                _a_clip("a1", 0.0, 2.0, 0.0, source_path=str(self.red2), transition=transition),
                _a_clip("a2", 2.0, 4.0, 0.0, source_path=str(self.blue2), source_id="s_blue"),
            ],
            4.0,
            sources={"s_blue": str(self.blue2)},
        )
        self.assertEqual(plan["video"][0]["transition"], transition)
        self.assertEqual(plan["audio"][0]["transition"], transition)

        workdir = self._workdir()
        video = edited_video(str(self.red2), plan, str(workdir / "cache_video"))
        audio = edited_audio(str(self.red2), plan, str(workdir / "cache_audio"))

        video_duration = _media_duration(video)
        self.assertAlmostEqual(video_duration, 3.6, delta=0.2)
        self.assertEqual(_video_dimensions(video), (320, 240))

        pre = _frame_rgb(video, 0.5)
        r, g, b = _region_rgb(pre, 80, 60, 160, 120)
        self.assertGreater(r, 200.0, f"pre-transition must be red, rgb={(r, g, b)}")
        self.assertLess(b, 50.0, f"pre-transition must be red, rgb={(r, g, b)}")

        mid = _frame_rgb(video, 1.8)
        r, g, b = _region_rgb(mid, 80, 60, 160, 120)
        self.assertGreater(r, 60.0, f"mid-transition must blend red+blue, rgb={(r, g, b)}")
        self.assertGreater(b, 60.0, f"mid-transition must blend red+blue, rgb={(r, g, b)}")

        post = _frame_rgb(video, 3.0)
        r, g, b = _region_rgb(post, 80, 60, 160, 120)
        self.assertGreater(b, 200.0, f"post-transition must be blue, rgb={(r, g, b)}")
        self.assertLess(r, 50.0, f"post-transition must be blue, rgb={(r, g, b)}")

        audio_duration = _media_duration(audio)
        self.assertAlmostEqual(audio_duration, 3.6, delta=0.2)
        rms = _rms(audio, 0.5, 1.0)
        self.assertGreater(rms, 500.0, f"transitioned audio must not be silent, RMS={rms}")

    def test_hard_cut_without_transition_preserves_full_duration(self):
        plan = _plan_from_layers(
            [
                _v_clip("v1", 0.0, 2.0, 0.0, transition=None,
                        source_path=str(self.red2), source_id="primary"),
                _v_clip("v2", 2.0, 4.0, 0.0, transition=None,
                        source_path=str(self.blue2), source_id="s_blue"),
            ],
            [
                _a_clip("a1", 0.0, 2.0, 0.0, transition=None,
                        source_path=str(self.red2), source_id="primary"),
                _a_clip("a2", 2.0, 4.0, 0.0, transition=None,
                        source_path=str(self.blue2), source_id="s_blue"),
            ],
            4.0,
            sources={"s_blue": str(self.blue2)},
        )
        self.assertEqual(len(plan["video"]), 2)
        for row in plan["video"]:
            self.assertNotIn("transition", row)

        workdir = self._workdir()
        video = edited_video(str(self.red2), plan, str(workdir / "cache_video"))
        audio = edited_audio(str(self.red2), plan, str(workdir / "cache_audio"))
        self.assertAlmostEqual(_media_duration(video), 4.0, delta=0.2)
        self.assertAlmostEqual(_media_duration(audio), 4.0, delta=0.2)

        r, _g, b = _region_rgb(_frame_rgb(video, 0.5), 80, 60, 160, 120)
        self.assertGreater(r, 200.0)
        self.assertLess(b, 50.0)
        r, _g, b = _region_rgb(_frame_rgb(video, 3.0), 80, 60, 160, 120)
        self.assertGreater(b, 200.0)
        self.assertLess(r, 50.0)

    def test_invalid_and_excessive_transition_durations(self):
        workdir = self._workdir()
        segments = [str(self.red2), str(self.blue2)]
        durations = [2.0, 2.0]

        # Excessive duration is clamped to min(d1, d2) * 0.45 = 0.9s -> output ~3.1s.
        clamped_out = workdir / "clamped.mp4"
        apply_clip_transitions(
            segments,
            durations,
            [{"type": "fade", "duration": 10.0}],
            str(clamped_out),
        )
        clamped_duration = _media_duration(clamped_out)
        self.assertAlmostEqual(clamped_duration, 3.1, delta=0.2)
        self.assertLessEqual(clamped_duration, 3.5)
        self.assertGreater(clamped_duration, 2.8)

        # Invalid transition type / negative duration fall back to a 4.0s hard cut.
        invalid_out = workdir / "invalid_type.mp4"
        apply_clip_transitions(
            segments,
            durations,
            [{"type": "not-a-transition", "duration": 0.4}],
            str(invalid_out),
        )
        self.assertAlmostEqual(_media_duration(invalid_out), 4.0, delta=0.2)

        negative_out = workdir / "negative_duration.mp4"
        apply_clip_transitions(
            segments,
            durations,
            [{"type": "fade", "duration": -2.0}],
            str(negative_out),
        )
        self.assertAlmostEqual(_media_duration(negative_out), 4.0, delta=0.2)


@unittest.skipUnless(FFMPEG_AVAILABLE, "Bundled FFmpeg required")
class Phase5PipTrackE2ETests(_MediaCase):
    def test_real_ffmpeg_dedicated_pip_track_crop_scale_and_keyframe_motion(self):
        timeline = _pip_timeline(
            self.green2,
            start=0.0,
            end=2.0,
            crop={"x": 0.0, "y": 0.0, "w": 0.5, "h": 0.5},
            keyframes=_motion_keyframes(2.0),
        )
        pip_layers = extract_pip_layers(timeline)
        self.assertEqual(len(pip_layers), 1)
        self.assertEqual(pip_layers[0]["source"], str(self.green2))
        self.assertEqual(pip_layers[0]["crop"], {"x": 0.0, "y": 0.0, "w": 0.5, "h": 0.5})
        self.assertAlmostEqual(pip_layers[0]["scale_x"], 0.3)
        self.assertAlmostEqual(pip_layers[0]["scale_y"], 0.3)
        self.assertTrue(any(entry["property"] == "x" for entry in pip_layers[0]["keyframes"]))
        self.assertTrue(any(entry["property"] == "y" for entry in pip_layers[0]["keyframes"]))

        workdir = self._workdir()
        output = workdir / "pip_motion.mp4"
        apply_pip_layers(
            str(self.red2),
            pip_layers,
            str(output),
            window_start=0.0,
            window_duration=None,
        )
        self.assertTrue(output.is_file())
        self.assertEqual(_video_dimensions(output), (320, 240))
        self.assertAlmostEqual(_media_duration(output), 2.0, delta=0.2)

        early = _frame_rgb(output, 0.2)
        tl_rgb = _region_rgb(early, 48, 40, 56, 40)
        br_rgb = _region_rgb(early, 220, 160, 70, 50)
        tr, tg, tb = tl_rgb
        self.assertGreater(tg, 180.0, f"top-left at t=0.2 must be green: {tl_rgb}")
        self.assertLess(tr, 80.0, f"top-left at t=0.2 must be green: {tl_rgb}")
        br, bg, bb = br_rgb
        self.assertGreater(br, 180.0, f"bottom-right at t=0.2 must be red: {br_rgb}")
        self.assertLess(bg, 80.0, f"bottom-right at t=0.2 must be red: {br_rgb}")

        late = _frame_rgb(output, 1.8)
        tl_rgb = _region_rgb(late, 30, 20, 50, 40)
        br_rgb = _region_rgb(late, 200, 150, 75, 55)
        br, bg, bb = br_rgb
        self.assertGreater(bg, 180.0, f"bottom-right at t=1.8 must be green: {br_rgb}")
        self.assertLess(br, 80.0, f"bottom-right at t=1.8 must be green: {br_rgb}")
        tr, tg, tb = tl_rgb
        self.assertGreater(tr, 180.0, f"top-left at t=1.8 must be red: {tl_rgb}")
        self.assertLess(tg, 80.0, f"top-left at t=1.8 must be red: {tl_rgb}")

    def test_pip_window_rebases_keyframes_on_trimmed_slice(self):
        timeline = _pip_timeline(
            self.green2,
            start=0.0,
            end=2.0,
            crop={"x": 0.0, "y": 0.0, "w": 0.5, "h": 0.5},
            keyframes=_motion_keyframes(2.0),
        )
        pip_layers = extract_pip_layers(timeline)
        self.assertEqual(len(pip_layers), 1)

        workdir = self._workdir()
        output = workdir / "pip_rebased.mp4"
        apply_pip_layers(
            str(self.red1),
            pip_layers,
            str(output),
            window_start=1.0,
            window_duration=1.0,
        )
        self.assertTrue(output.is_file())
        self.assertEqual(_video_dimensions(output), (320, 240))
        self.assertAlmostEqual(_media_duration(output), 1.0, delta=0.2)

        # t=0.8s of the 1s slice equals t=1.8s project time; PiP should be bottom-right.
        late = _frame_rgb(output, 0.8, 320, 240)
        br_rgb = _region_rgb(late, 205, 155, 75, 55)
        br, bg, bb = br_rgb
        self.assertGreater(bg, 180.0, f"bottom-right at slice t=0.8 must be green: {br_rgb}")
        self.assertLess(br, 80.0, f"bottom-right at slice t=0.8 must be green: {br_rgb}")
        tl_rgb = _region_rgb(late, 25, 20, 50, 40)
        tr, tg, tb = tl_rgb
        self.assertGreater(tr, 180.0, f"top-left at slice t=0.8 must be red: {tl_rgb}")
        self.assertLess(tg, 80.0, f"top-left at slice t=0.8 must be red: {tl_rgb}")


@unittest.skipUnless(FFMPEG_AVAILABLE, "Bundled FFmpeg required")
class Phase5CpuBenchmarkTests(_MediaCase):
    def test_cpu_compositing_benchmark_for_720p24_transition_and_pip(self):
        workdir = self._workdir()
        transition_out = workdir / "bench_tx.mp4"
        final_out = workdir / "bench_final.mp4"

        pip_layers = extract_pip_layers(_pip_timeline(
            self.green720,
            start=0.0,
            end=2.0,
            crop={"x": 0.0, "y": 0.0, "w": 0.5, "h": 0.5},
            keyframes=_motion_keyframes(2.0),
        ))
        self.assertEqual(len(pip_layers), 1)

        wall_start = time.perf_counter()
        tx_start = time.perf_counter()
        apply_clip_transitions(
            [str(self.red720), str(self.blue720)],
            [2.0, 2.0],
            [{"type": "fade", "duration": 0.4}],
            str(transition_out),
        )
        t_tx = time.perf_counter() - tx_start
        self.assertTrue(transition_out.is_file())
        self.assertEqual(_video_dimensions(transition_out), (1280, 720))

        pip_start = time.perf_counter()
        apply_pip_layers(
            str(transition_out),
            pip_layers,
            str(final_out),
            window_start=0.0,
            window_duration=None,
        )
        t_pip = time.perf_counter() - pip_start
        t_total = time.perf_counter() - wall_start

        self.assertTrue(final_out.is_file(), f"benchmark output missing: {final_out}")
        self.assertEqual(_video_dimensions(final_out), (1280, 720))
        duration = _media_duration(final_out)
        self.assertGreater(duration, 3.0, f"benchmark output duration too short: {duration}")

        frames = max(1, int(round(duration * 24.0)))
        tx_fps = frames / max(t_tx, 1e-6)
        pip_fps = frames / max(t_pip, 1e-6)
        tot_fps = frames / max(t_total, 1e-6)
        print(
            f"[BENCH-P5] 720p24 transition={t_tx:.3f}s ({tx_fps:.1f} fps) "
            f"pip={t_pip:.3f}s ({pip_fps:.1f} fps) "
            f"total={t_total:.3f}s ({tot_fps:.1f} fps)"
        )


@unittest.skipUnless(FFMPEG_AVAILABLE, "Bundled FFmpeg required")
class Phase5SourceEditsControllerTests(_MediaCase):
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
        self.gui = host.editor(str(self.red4))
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
                "path": os.path.abspath(str(self.red4)),
                "label": self.red4.name,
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
            clip.source = str(self.red4)
            clip.source_id = "primary"
            clip.metadata = {
                "source_start": 0.0,
                "source_id": "primary",
                "source_path": str(self.red4),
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
            "pips": deepcopy(self.ed.pip_layers()),
            "edited": bool(self.tl.source_tracks_edited),
            "duration": round(float(self.tl._duration), 6),
            "model_duration": round(float(model.duration), 6),
            "selected": self.tl._selected_layer_id,
        }

    def _clear_locks(self):
        for track in self.tl._timeline.tracks:
            track.locked = False
            for layer in track.layers:
                layer.locked = False

    def _pip_track(self):
        return next(
            (tr for tr in self.tl._timeline.tracks if tr.name == PIP_TRACK_NAME),
            None,
        )

    @staticmethod
    def _unexpected_dialog(*args, **kwargs):
        raise AssertionError(f"Unexpected dialog: {args}")

    def test_set_clip_transition_sets_clears_and_supports_undo_redo(self):
        with patch.object(QMessageBox, "information", side_effect=self._unexpected_dialog), \
                patch.object(QMessageBox, "warning", side_effect=self._unexpected_dialog):
            snapshots = [self._snapshot()]

            self.assertTrue(self.ed.set_clip_transition(self.v_id, "fade", 0.4))
            snapshots.append(self._snapshot())
            clip = next(c for c in self.v_track.layers if c.id == self.v_id)
            self.assertEqual(clip.transition, {"type": "fade", "duration": 0.4})
            plan = self.ed.plan()
            self.assertEqual(plan["video"][0]["transition"], {"type": "fade", "duration": 0.4})
            self.assertNotIn("transition", plan["audio"][0])
            self.assertTrue(self.tl.source_tracks_edited)

            # Clear with "" / "none" returns the clip to a default (empty) plan.
            self.assertTrue(self.ed.set_clip_transition(self.v_id, "none"))
            snapshots.append(self._snapshot())
            clip = next(c for c in self.v_track.layers if c.id == self.v_id)
            self.assertEqual(clip.transition, {})
            self.assertEqual(self.ed.plan(), {})

            # Clearing an already-empty transition is a no-op.
            self.assertFalse(self.ed.set_clip_transition(self.v_id, ""))

            for expected in reversed(snapshots[:-1]):
                self.assertTrue(self.gui.undo_last_timeline_timing_edit())
                self.assertEqual(self._snapshot(), expected)
            for expected in snapshots[1:]:
                self.assertTrue(self.gui.redo_last_timeline_timing_edit())
                self.assertEqual(self._snapshot(), expected)

    def test_set_clip_transition_refuses_locked_track_or_clip(self):
        base = self._snapshot()
        v_clip = self.v_track.layers[0]
        for lock_mode in ("track", "clip"):
            with self.subTest(lock=lock_mode):
                self._clear_locks()
                history_len = len(self.gui._timeline_timing_undo_stack)
                if lock_mode == "track":
                    self.v_track.locked = True
                else:
                    v_clip.locked = True
                try:
                    with patch.object(QMessageBox, "information", return_value=QMessageBox.Ok) as info, \
                            patch.object(QMessageBox, "warning", side_effect=self._unexpected_dialog):
                        result = self.ed.set_clip_transition(self.v_id, "fade", 0.4)
                    self.assertFalse(result)
                    self.assertTrue(info.called, "locked transition edit must inform the user")
                finally:
                    self._clear_locks()
                self.assertEqual(len(self.gui._timeline_timing_undo_stack), history_len)
                self.assertEqual(self._snapshot(), base)

    def test_add_pip_clip_track_pip_layers_isolation_preview_and_undo_redo(self):
        probe = lambda _p: {"has_video": True, "duration": 2.0, "has_audio": False}
        keyframes = [
            {"property": "x", "keyframes": [{"time": 0.0, "value": 0.05}, {"time": 2.0, "value": 0.65}]},
            {"property": "y", "keyframes": [{"time": 0.0, "value": 0.05}, {"time": 2.0, "value": 0.65}]},
        ]
        with patch.object(QMessageBox, "information", side_effect=self._unexpected_dialog), \
                patch.object(QMessageBox, "warning", side_effect=self._unexpected_dialog):
            self.assertIsNone(self._pip_track(), "fresh project must not have a PiP track")
            self.assertEqual(self.ed.pip_layers(), [])
            before = self._snapshot()

            self.assertTrue(self.ed.add_pip_clip(
                str(self.green2),
                start=0.0,
                duration=2.0,
                x=0.05,
                y=0.05,
                scale_x=0.3,
                scale_y=0.3,
                crop={"x": 0.0, "y": 0.0, "w": 0.5, "h": 0.5},
                keyframes=keyframes,
                probe_fn=probe,
            ))
            after = self._snapshot()
            pip_track = self._pip_track()
            self.assertIsNotNone(pip_track, "add_pip_clip must create the P1 PiP track")
            self.assertEqual(pip_track.name, PIP_TRACK_NAME)
            self.assertEqual(len(pip_track.layers), 1)
            pip_layers = self.ed.pip_layers()
            self.assertEqual(len(pip_layers), 1)
            self.assertEqual(pip_layers[0]["source"], str(self.green2))
            self.assertEqual(pip_layers[0]["crop"], {"x": 0.0, "y": 0.0, "w": 0.5, "h": 0.5})
            self.assertAlmostEqual(pip_layers[0]["scale_x"], 0.3)
            self.assertAlmostEqual(pip_layers[0]["scale_y"], 0.3)
            self.assertEqual(
                [entry["property"] for entry in pip_layers[0]["keyframes"]],
                ["x", "y"],
            )
            # V1/A1 must be untouched; plan stays empty and source tracks are not marked edited.
            self.assertEqual(self.ed.plan(), {})
            self.assertFalse(self.tl.source_tracks_edited)
            self.assertEqual(after["tracks"]["V1 Video"], before["tracks"]["V1 Video"])
            self.assertEqual(after["tracks"]["A1 Audio"], before["tracks"]["A1 Audio"])

            # Preview controller injects pip_layers even when plan() is empty.
            style = {"mode": "subtitle", "has_subtitles": False}
            options = self.gui.preview_controller._source_render_options(style)
            self.assertNotIn("source_edits", options)
            self.assertNotIn("source_edits_cache", options)
            self.assertEqual(len(options.get("pip_layers") or []), 1)
            self.assertEqual(options["pip_layers"][0]["source"], str(self.green2))
            self.assertEqual(options["mode"], "subtitle")

            # Undo removes the PiP track cleanly; redo re-adds it.
            self.assertTrue(self.gui.undo_last_timeline_timing_edit())
            self.assertIsNone(self._pip_track(), "undo must remove the created P1 PiP track")
            self.assertEqual(self.ed.pip_layers(), [])
            self.assertEqual(self.ed.plan(), {})
            self.assertEqual(self._snapshot(), before)
            options_after_undo = self.gui.preview_controller._source_render_options(dict(style))
            self.assertNotIn("pip_layers", options_after_undo)
            self.assertEqual(options_after_undo, style)

            self.assertTrue(self.gui.redo_last_timeline_timing_edit())
            self.assertEqual(self._snapshot(), after)
            self.assertIsNotNone(self._pip_track())
            self.assertEqual(len(self.ed.pip_layers()), 1)
            self.assertEqual(self.ed.plan(), {})

            # Refuses to add another clip when the existing P1 PiP track is locked.
            locked_track = self._pip_track()
            locked_base = self._snapshot()
            history_len = len(self.gui._timeline_timing_undo_stack)
            locked_track.locked = True
            try:
                with patch.object(QMessageBox, "information", return_value=QMessageBox.Ok) as info:
                    result = self.ed.add_pip_clip(
                        str(self.green2),
                        start=0.0,
                        duration=2.0,
                        probe_fn=probe,
                    )
                self.assertFalse(result)
                self.assertTrue(info.called, "locked PiP track must inform the user")
            finally:
                locked_track.locked = False
            self.assertEqual(len(self.gui._timeline_timing_undo_stack), history_len)
            self.assertEqual(self._snapshot(), locked_base)


if __name__ == "__main__":
    unittest.main()
