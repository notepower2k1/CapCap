"""Tests for live export preview frames, disk-space estimates, and progressive TTS."""

from __future__ import annotations

import math
import os
import subprocess
import sys
import tempfile
import unittest
import wave
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[1]
for folder in (ROOT, ROOT / "app", ROOT / "ui"):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))

import app.services.export_disk_space as disk_space
import video_processor as vp
from app.services.export_disk_space import estimate_export_disk_requirements
from app.workflows.voice_workflow import VoiceWorkflow

FFMPEG = ROOT / "bin" / "ffmpeg" / "ffmpeg.exe"

ASS_TEXT = """[Script Info]
ScriptType: v4.00+
PlayResX: 640
PlayResY: 360
[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,Arial,28,&H00FFFFFF,&H00FFFFFF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,1,0,2,10,10,10,1
[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
Dialogue: 0,0:00:00.00,0:00:02.00,Default,,0,0,0,,CapCap live preview
"""


def _write_non_silent_wav(path: str, frequency: int = 240, duration_s: float = 0.3) -> str:
    target = str(path)
    os.makedirs(os.path.dirname(target) or ".", exist_ok=True)
    sample_rate = 16000
    frames = max(1, int(round(duration_s * sample_rate)))
    samples = bytearray()
    for idx in range(frames):
        value = int(5000 * math.sin(2 * math.pi * frequency * idx / sample_rate))
        samples.extend(int(value).to_bytes(2, byteorder="little", signed=True))
    with wave.open(target, "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(sample_rate)
        handle.writeframes(bytes(samples))
    return target


class TestLivePreviewCommandAttachment(unittest.TestCase):
    def _base_command(self, pad="[out]"):
        return [
            "ffmpeg", "-y", "-i", "input.mp4",
            "-map", pad, "-map", "0:a?",
            "-filter_complex", f"[0:v]ass=subs.ass[subbed];[subbed]null{pad}",
            "-c:v", "libx264", "-c:a", "aac", "output.mp4",
        ]

    def test_rewrites_out_and_final_pads_without_mutating_caller(self):
        for pad in ("[out]", "[final]"):
            with self.subTest(pad=pad):
                original = self._base_command(pad)
                snapshot = list(original)
                preview = os.path.join(tempfile.gettempdir(), "capcap-preview-test.jpg")
                cmd, attached = vp._attach_live_preview_output(original, preview)
                self.assertTrue(attached)
                self.assertEqual(original, snapshot)
                self.assertIsNot(cmd, original)

                filter_index = cmd.index("-filter_complex")
                graph = cmd[filter_index + 1]
                self.assertIn("split=2[_capcap_vmain][_capcap_vmon]", graph)
                self.assertIn("fps=1,scale='min(480,iw)':'min(360,ih)'", graph)
                self.assertTrue(graph.endswith("format=yuvj420p[_capcap_vlive]"))

                map_values = [cmd[i + 1] for i, token in enumerate(cmd) if token == "-map"]
                self.assertIn("[_capcap_vmain]", map_values)
                self.assertIn("[_capcap_vlive]", map_values)
                self.assertEqual(cmd[-16:], [
                    "-map", "[_capcap_vlive]",
                    "-an", "-sn", "-dn",
                    "-c:v", "mjpeg", "-q:v", "6",
                    "-f", "image2", "-update", "1", "-atomic_writing", "1",
                    preview,
                ])

    def test_numbered_sequence_omits_update_and_atomic_writing_and_supports_fps(self):
        original = self._base_command("[out]")
        preview = os.path.join(tempfile.gettempdir(), "capcap-liveprev-", "live_%06d.jpg")
        cmd, attached = vp._attach_live_preview_output(original, preview, fps=0.5)
        self.assertTrue(attached)
        filter_index = cmd.index("-filter_complex")
        graph = cmd[filter_index + 1]
        self.assertIn("fps=0.5,", graph)
        self.assertNotIn("-update", cmd)
        self.assertNotIn("-atomic_writing", cmd)
        self.assertEqual(cmd[-10:], [
            "-an", "-sn", "-dn",
            "-c:v", "mjpeg", "-q:v", "6",
            "-f", "image2", preview,
        ])

    def test_skips_copy_codec(self):
        original = self._base_command("[out]")
        index = original.index("-c:v")
        original[index + 1] = "copy"
        snapshot = list(original)
        cmd, attached = vp._attach_live_preview_output(original, "preview.jpg")
        self.assertFalse(attached)
        self.assertEqual(cmd, snapshot)
        self.assertEqual(original, snapshot)

    def test_skips_missing_filter_complex_or_preview_path_or_pad(self):
        no_filter = ["ffmpeg", "-y", "-i", "in.mp4", "-c:v", "libx264", "out.mp4"]
        cmd, attached = vp._attach_live_preview_output(no_filter, "preview.jpg")
        self.assertFalse(attached)
        self.assertEqual(cmd, no_filter)

        with_filter = self._base_command("[out]")
        cmd, attached = vp._attach_live_preview_output(with_filter, "")
        self.assertFalse(attached)
        self.assertEqual(cmd, with_filter)

        wrong_pad = self._base_command("[out]")
        wrong_pad[wrong_pad.index("-map") + 1] = "[other]"
        cmd, attached = vp._attach_live_preview_output(wrong_pad, "preview.jpg")
        self.assertFalse(attached)
        self.assertEqual(cmd, wrong_pad)


@unittest.skipUnless(FFMPEG.is_file(), "Bundled FFmpeg required")
class TestLivePreviewEndToEnd(unittest.TestCase):
    def test_embed_ass_subtitles_emits_live_jpeg_without_leftover_temp_dir(self):
        with tempfile.TemporaryDirectory(prefix="capcap-live-e2e-") as folder:
            video = os.path.join(folder, "source.mp4")
            ass = os.path.join(folder, "subs.ass")
            output = os.path.join(folder, "export.mp4")
            Path(ass).write_text(ASS_TEXT, encoding="utf-8")
            subprocess.run([
                str(FFMPEG), "-v", "error", "-y",
                "-f", "lavfi", "-i", "testsrc=size=640x360:rate=25:duration=2",
                "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=2",
                "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
                "-c:a", "aac", "-shortest", video,
            ], check=True, capture_output=True, timeout=60)

            frames = []

            def on_live_frame(data, current_sec, total_sec):
                frames.append((data, current_sec, total_sec))

            temp_root = tempfile.gettempdir()
            before = {
                name for name in os.listdir(temp_root)
                if name.startswith("capcap-liveprev-")
            }
            with patch.object(vp, "_preferred_h264_encoder_args", return_value=["-c:v", "libx264"]):
                with vp.export_live_preview_scope(on_live_frame):
                    ok = vp.embed_ass_subtitles(str(video), str(ass), str(output), ffmpeg_path=str(FFMPEG))
            after = {
                name for name in os.listdir(temp_root)
                if name.startswith("capcap-liveprev-")
            }

            self.assertTrue(ok)
            self.assertTrue(os.path.isfile(output))
            self.assertGreater(os.path.getsize(output), 0)
            self.assertGreaterEqual(len(frames), 1)
            for data, current_sec, total_sec in frames:
                self.assertTrue(data.startswith(b"\xff\xd8"))
                self.assertTrue(data.endswith(b"\xff\xd9"))
                self.assertGreater(len(data), 500)
                self.assertGreaterEqual(current_sec, 0.0)
                self.assertGreater(total_sec, 0.0)
            self.assertEqual(after - before, set())


class TestNumberedLivePreviewSequence(unittest.TestCase):
    def test_emits_sequential_frames_prunes_old_files_and_reports_finalizing(self):
        import itertools

        with tempfile.TemporaryDirectory(prefix="capcap-live-seq-") as folder:
            preview_path = os.path.join(folder, "live_%06d.jpg")
            frames = []
            progress_calls = []

            lines = []
            for index in range(1, 5):
                lines.append(f"out_time_us={index * 1_000_000}")
            lines.append("progress=end")

            def make_frame(index):
                path = os.path.join(folder, f"live_{index:06d}.jpg")
                with open(path, "wb") as handle:
                    handle.write(b"\xff\xd8" + f"frame-{index}".encode("ascii") + b"\xff\xd9")
                return path

            state = {"index": 0}

            class FakeStdout:
                def __init__(self):
                    self._iter = iter(lines)

                def __iter__(self):
                    return self

                def __next__(self):
                    line = next(self._iter)
                    if line.startswith("out_time_us="):
                        state["index"] += 1
                        make_frame(state["index"])
                    return line + "\n"

                def close(self):
                    pass

            class FakeProc:
                returncode = 0

                def __init__(self):
                    import io
                    self.stdout = FakeStdout()
                    self.stderr = io.StringIO("")

                def wait(self):
                    return 0

                def poll(self):
                    return 0

                def kill(self):
                    pass

            def fake_popen(*args, **kwargs):
                return FakeProc()

            clock = itertools.count(start=1000.0, step=1.0)
            with patch.object(vp.subprocess, "Popen", side_effect=fake_popen), \
                    patch.object(vp.time, "time", side_effect=lambda: next(clock)):
                with vp.export_live_preview_scope(
                    lambda data, current_sec, total_sec: frames.append(data)
                ):
                    vp._run_ffmpeg_command_with_progress_impl(
                        ["ffmpeg", "-y", "-i", "input.mp4", "output.mp4"],
                        total_duration=10.0,
                        on_progress=lambda pct, msg: progress_calls.append((pct, msg)),
                        live_preview_path=preview_path,
                    )

            self.assertGreaterEqual(len(frames), 2)
            self.assertEqual(len(set(frames)), len(frames))
            for data in frames:
                self.assertTrue(data.startswith(b"\xff\xd8"))
                self.assertTrue(data.endswith(b"\xff\xd9"))
            remaining = [
                name for name in os.listdir(folder)
                if name.startswith("live_") and name.endswith(".jpg")
            ]
            self.assertFalse(os.path.exists(os.path.join(folder, "live_000001.jpg")))
            self.assertFalse(os.path.exists(os.path.join(folder, "live_000002.jpg")))
            self.assertLessEqual(len(remaining), 2)
            self.assertTrue(
                any(pct == 99 and "Finalizing" in str(msg) for pct, msg in progress_calls),
                progress_calls,
            )


class TestExportDiskSpaceEstimate(unittest.TestCase):
    def test_zero_or_missing_duration_is_ok(self):
        for duration in (0, 0.0, -5, None):
            with self.subTest(duration=duration):
                result = estimate_export_disk_requirements(
                    output_path="out.mp4",
                    temp_dir="tmp",
                    duration_s=duration,
                )
                self.assertTrue(result["ok"])
                self.assertTrue(result["same_drive"])
                self.assertEqual(result["output_bytes"], 0)
                self.assertEqual(result["temp_bytes"], 0)
                self.assertEqual(result["checks"], [])
                self.assertEqual(result["warning_summary"], "")

    def test_same_drive_combines_output_and_temp(self):
        with tempfile.TemporaryDirectory() as folder:
            result = estimate_export_disk_requirements(
                output_path=os.path.join(folder, "out.mp4"),
                temp_dir=folder,
                duration_s=10.0,
                output_quality="1080p",
                needs_audio_mix=True,
                disk_usage_fn=lambda directory: SimpleNamespace(free=10 * 1024 ** 3),
            )
            self.assertTrue(result["ok"])
            self.assertTrue(result["same_drive"])
            self.assertGreater(result["output_bytes"], 0)
            self.assertGreater(result["temp_bytes"], 0)
            self.assertEqual(len(result["checks"]), 1)
            check = result["checks"][0]
            self.assertEqual(check["role"], "output+temp")
            self.assertEqual(check["required_bytes"], result["output_bytes"] + result["temp_bytes"])
            self.assertEqual(check["shortfall_bytes"], 0)
            self.assertTrue(check["drive"])

    def test_different_drives_are_evaluated_separately(self):
        with tempfile.TemporaryDirectory() as folder:
            output_dir = os.path.join(folder, "output")
            temp_dir = os.path.join(folder, "temp")
            os.makedirs(output_dir)
            os.makedirs(temp_dir)

            def fake_drive(directory):
                if os.path.abspath(directory) == os.path.abspath(output_dir):
                    return "C:"
                return "D:"

            with patch.object(disk_space, "_drive_key", side_effect=fake_drive):
                result = estimate_export_disk_requirements(
                    output_path=os.path.join(output_dir, "out.mp4"),
                    temp_dir=temp_dir,
                    duration_s=4.0,
                    output_quality="720p",
                    needs_audio_mix=True,
                    disk_usage_fn=lambda directory: SimpleNamespace(free=10 * 1024 ** 3),
                )
            self.assertTrue(result["ok"])
            self.assertFalse(result["same_drive"])
            by_role = {check["role"]: check for check in result["checks"]}
            self.assertEqual(set(by_role), {"output", "temp"})
            self.assertEqual(by_role["output"]["required_bytes"], result["output_bytes"])
            self.assertEqual(by_role["temp"]["required_bytes"], result["temp_bytes"])
            self.assertEqual(by_role["output"]["drive"], "C:")
            self.assertEqual(by_role["temp"]["drive"], "D:")

    def test_insufficient_space_reports_shortfall_and_warning(self):
        with tempfile.TemporaryDirectory() as folder:
            free = 1_000_000
            result = estimate_export_disk_requirements(
                output_path=os.path.join(folder, "out.mp4"),
                temp_dir=folder,
                duration_s=12.0,
                video_quality="high",
                output_quality="1080p",
                target_width=1920,
                target_height=1080,
                needs_audio_mix=True,
                disk_usage_fn=lambda directory: SimpleNamespace(free=free),
            )
            self.assertFalse(result["ok"])
            self.assertTrue(result["warning_summary"])
            self.assertIn("need", result["warning_summary"])
            self.assertIn("free", result["warning_summary"])
            self.assertEqual(len(result["checks"]), 1)
            check = result["checks"][0]
            self.assertEqual(check["free_bytes"], free)
            self.assertEqual(check["shortfall_bytes"], max(0, check["required_bytes"] - free))
            self.assertGreater(check["shortfall_bytes"], 0)

    def test_needs_audio_mix_increases_temp_bytes(self):
        with tempfile.TemporaryDirectory() as folder:
            common = dict(
                output_path=os.path.join(folder, "out.mp4"),
                temp_dir=folder,
                duration_s=10.0,
                output_quality="720p",
                audio_sample_rate=48000,
                audio_channels=2,
                disk_usage_fn=lambda directory: SimpleNamespace(free=10 * 1024 ** 3),
            )
            base = estimate_export_disk_requirements(needs_audio_mix=False, **common)
            mixed = estimate_export_disk_requirements(needs_audio_mix=True, **common)
            expected = int(round(10.0 * 48000 * 2 * 2 * 1.05))
            self.assertEqual(base["temp_bytes"], 0)
            self.assertEqual(mixed["temp_bytes"], expected)


class TestProgressiveVoiceSegments(unittest.TestCase):
    def test_fires_for_fresh_and_cache_hit_segments(self):
        with tempfile.TemporaryDirectory() as folder:
            workflow = VoiceWorkflow(folder)
            cache_dir = os.path.join(folder, "cache")
            calls = []

            def synthesize(**kwargs):
                calls.append(kwargs["text"])
                frequency = 240 if "first" in kwargs["text"] else 360
                return _write_non_silent_wav(kwargs["wav_path"], frequency=frequency)

            workflow.engine_runtime.synthesize_segment = MagicMock(side_effect=synthesize)
            segments = [
                {"text": "first cue", "start": 0.0, "end": 1.0},
                {"text": "second cue", "start": 1.0, "end": 2.0},
            ]

            fresh_events = []
            wavs = workflow._synthesize_segment_wavs(
                segments=[dict(seg) for seg in segments],
                tmp_dir=cache_dir,
                voice_name="piper:test-voice",
                on_segment_ready=lambda idx, path, total: fresh_events.append((idx, path, total)),
            )
            self.assertEqual(len(calls), 2)
            self.assertEqual(sorted(event[0] for event in fresh_events), [0, 1])
            self.assertTrue(all(event[2] == 2 for event in fresh_events))
            self.assertTrue(all(os.path.exists(event[1]) for event in fresh_events))
            self.assertTrue(all(os.path.exists(path) for path in wavs))

            cache_events = []
            cached_wavs = workflow._synthesize_segment_wavs(
                segments=[dict(seg) for seg in segments],
                tmp_dir=cache_dir,
                voice_name="piper:test-voice",
                on_segment_ready=lambda idx, path, total: cache_events.append((idx, path, total)),
            )
            self.assertEqual(len(calls), 2)
            self.assertEqual(sorted(event[0] for event in cache_events), [0, 1])
            self.assertTrue(all(event[2] == 2 for event in cache_events))
            self.assertTrue(all(os.path.exists(event[1]) for event in cache_events))
            self.assertTrue(all(os.path.exists(path) for path in cached_wavs))

    def test_callback_exceptions_are_swallowed(self):
        with tempfile.TemporaryDirectory() as folder:
            workflow = VoiceWorkflow(folder)
            workflow.engine_runtime.synthesize_segment = MagicMock(
                side_effect=lambda **kwargs: _write_non_silent_wav(kwargs["wav_path"])
            )
            events = []

            def broken_callback(idx, path, total):
                events.append(idx)
                raise RuntimeError("callback failure must not stop synthesis")

            wavs = workflow._synthesize_segment_wavs(
                segments=[
                    {"text": "first cue", "start": 0.0, "end": 1.0},
                    {"text": "second cue", "start": 1.0, "end": 2.0},
                ],
                tmp_dir=os.path.join(folder, "cache"),
                voice_name="piper:test-voice",
                on_segment_ready=broken_callback,
            )
            self.assertEqual(sorted(events), [0, 1])
            self.assertTrue(all(path and os.path.exists(path) for path in wavs))

    def test_capcut_batch_mode_emits_ready_segments(self):
        with tempfile.TemporaryDirectory() as folder:
            workflow = VoiceWorkflow(folder)
            events = []

            def fake_batch(batch, **kwargs):
                for job in batch:
                    _write_non_silent_wav(job["wav_path"], frequency=300)
                return [job["wav_path"] for job in batch]

            with patch.dict(os.environ, {"CAPCUT_TTS_BATCH_SIZE": "20", "CAPCUT_TTS_WORKERS": "1"}), \
                    patch("app.capcut.tts.synthesize_capcut_tts_batch", side_effect=fake_batch):
                wavs = workflow._synthesize_segment_wavs(
                    segments=[
                        {"text": "first cue", "start": 0.0, "end": 1.0},
                        {"text": "second cue", "start": 1.0, "end": 2.0},
                    ],
                    tmp_dir=os.path.join(folder, "cache"),
                    voice_name="capcut:female_vietnamese",
                    on_segment_ready=lambda idx, path, total: events.append((idx, path, total)),
                )
            self.assertEqual(sorted(event[0] for event in events), [0, 1])
            self.assertTrue(all(event[2] == 2 for event in events))
            self.assertTrue(all(os.path.exists(event[1]) for event in events))
            self.assertTrue(all(path and os.path.exists(path) for path in wavs))


if __name__ == "__main__":
    unittest.main()
