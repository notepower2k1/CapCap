"""Fast unit coverage for hardware H.264 export paths and Piper worker scaling."""
from __future__ import annotations

from fractions import Fraction
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
for folder in (ROOT, ROOT / "app", ROOT / "ui", ROOT / "tests"):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))

import h264_encoding as enc
from app.services import pip_and_transitions
from app.services import recap_render
from app.services import source_render
from app.services.recap_render import RecapClip, render_recap_video
from app.services.render_plan import SourcePart
from app.capcut.draft_export import DraftExporter, ExportCancelled
from app.workflows.voice_workflow import _resolve_piper_worker_count


def _hardware_cache(ffmpeg, encoder):
    """Cache probe results so tests never touch a physical GPU."""
    return {
        (os.path.abspath(str(ffmpeg)), name): name == encoder
        for name in enc.HARDWARE_ENCODERS
    }


def _codec(command):
    tokens = list(command)
    for index, token in enumerate(tokens):
        if token == "-c:v" and index + 1 < len(tokens):
            return tokens[index + 1]
    return None


class HardwareEncoderSelectionTests(unittest.TestCase):
    def test_selected_encoder_name_prefers_first_supported_hardware_encoder(self):
        for expected in ("h264_nvenc", "h264_qsv", "h264_amf"):
            probe = lambda _ffmpeg, name, chosen=expected: name == chosen
            self.assertEqual(enc.selected_encoder_name("ffmpeg", probe=probe), expected)

        self.assertEqual(
            enc.selected_encoder_name("ffmpeg", probe=lambda _ffmpeg, _name: False),
            "libx264",
        )
        self.assertEqual(
            enc.selected_encoder_name(
                "ffmpeg",
                probe=lambda _ffmpeg, name: name in ("h264_qsv", "h264_amf"),
            ),
            "h264_qsv",
        )

    def test_is_hardware_command_detects_only_hardware_video_codecs(self):
        for name in enc.HARDWARE_ENCODERS:
            self.assertTrue(enc.is_hardware_command(
                ["ffmpeg", "-i", "in.mp4", "-c:v", name, "out.mp4"]
            ))
        self.assertFalse(enc.is_hardware_command(
            ["ffmpeg", "-i", "in.mp4", "-c:v", "libx264", "out.mp4"]
        ))
        self.assertFalse(enc.is_hardware_command(
            ["ffmpeg", "-i", "in.mp4", "-c:a", "pcm_s16le", "-vn", "out.wav"]
        ))
        self.assertFalse(enc.is_hardware_command(
            ["ffmpeg", "-i", "in.mp4", "-c:v"]
        ))


class PipAndTransitionFallbackTests(unittest.TestCase):
    def _fake_run(self, calls, *, fail_encoder="h264_nvenc"):
        def run(command, **kwargs):
            calls.append(list(command))
            if _codec(command) == fail_encoder:
                raise subprocess.CalledProcessError(1, command, stderr="hardware encode failed")
            return subprocess.CompletedProcess(command, 0, stdout="", stderr="")
        return run

    def test_apply_pip_layers_uses_nvenc_and_falls_back_for_both_audio_branches(self):
        for muted, expected_audio in ((False, "aac"), (True, "copy")):
            with self.subTest(muted=muted), tempfile.TemporaryDirectory() as tmp:
                base = Path(tmp) / "base.mp4"
                pip_file = Path(tmp) / "pip.mp4"
                output = Path(tmp) / "out.mp4"
                base.write_bytes(b"base")
                pip_file.write_bytes(b"pip")
                layer = {
                    "id": "pip_1",
                    "source": str(pip_file),
                    "start": 0.0,
                    "end": 1.0,
                    "source_start": 0.0,
                    "x": 0.1,
                    "y": 0.1,
                    "scale_x": 0.5,
                    "scale_y": 0.5,
                    "normalized": True,
                    "opacity": 1.0,
                    "chroma_key": {"enabled": False},
                    "volume": 1.0,
                    "muted": muted,
                }
                calls = []
                with (
                    patch.object(pip_and_transitions, "_ff_binary", return_value="ffmpeg"),
                    patch.object(pip_and_transitions, "_probe_dims", return_value=(320, 240)),
                    patch.object(pip_and_transitions, "_has_audio_stream", return_value=True),
                    patch.object(pip_and_transitions, "_probe_duration", return_value=1.0),
                    patch.dict(enc.ENCODER_CACHE, _hardware_cache("ffmpeg", "h264_nvenc"), clear=True),
                    patch.object(pip_and_transitions.subprocess, "run", side_effect=self._fake_run(calls)),
                ):
                    result = pip_and_transitions.apply_pip_layers(
                        str(base), [layer], str(output), window_start=0.0, window_duration=None,
                    )

                self.assertEqual(result, str(output))
                self.assertEqual(len(calls), 2)
                self.assertEqual(_codec(calls[0]), "h264_nvenc")
                self.assertIn("-map", calls[0])
                self.assertIn("-c:a", calls[0])
                self.assertIn(expected_audio, calls[0])
                self.assertEqual(_codec(calls[1]), "libx264")
                self.assertFalse(enc.is_hardware_command(calls[1]))
                self.assertIn(expected_audio, calls[1])

    def test_apply_clip_transitions_video_uses_nvenc_with_fallback_and_audio_stays_pcm(self):
        calls = []
        with (
            patch.object(pip_and_transitions, "_ff_binary", return_value="ffmpeg"),
            patch.dict(enc.ENCODER_CACHE, _hardware_cache("ffmpeg", "h264_nvenc"), clear=True),
            patch.object(pip_and_transitions.subprocess, "run", side_effect=self._fake_run(calls)),
        ):
            result = pip_and_transitions.apply_clip_transitions(
                ["a.mp4", "b.mp4"],
                [2.0, 2.0],
                [{"type": "fade", "duration": 0.3}],
                "out.mp4",
            )
        self.assertEqual(result, "out.mp4")
        self.assertEqual(len(calls), 2)
        self.assertEqual(_codec(calls[0]), "h264_nvenc")
        self.assertIn("-filter_complex", calls[0])
        self.assertEqual(_codec(calls[1]), "libx264")
        self.assertIn("-an", calls[1])

        audio_calls = []
        with (
            patch.object(pip_and_transitions, "_ff_binary", return_value="ffmpeg"),
            patch.dict(enc.ENCODER_CACHE, _hardware_cache("ffmpeg", "h264_nvenc"), clear=True),
            patch.object(pip_and_transitions.subprocess, "run", side_effect=self._fake_run(audio_calls)),
        ):
            self.assertEqual(
                pip_and_transitions.apply_clip_transitions(
                    ["a.wav", "b.wav"], [1.0, 1.0], [None], "out.wav", audio=True,
                ),
                "out.wav",
            )
        self.assertEqual(len(audio_calls), 1)
        command = audio_calls[0]
        self.assertIn("pcm_s16le", command)
        self.assertIn("-vn", command)
        self.assertEqual(_codec(command), None)
        self.assertFalse(enc.is_hardware_command(command))


class SourceRenderFallbackTests(unittest.TestCase):
    def _run_video(self, tmp, fake_call, encoder_cache):
        source = Path(tmp) / "source.mp4"
        source.write_bytes(b"source")
        cache = Path(tmp) / "cache"
        parts = [
            SourcePart(0.0, 1.0, 0.0),
            SourcePart(1.0, 2.0, 1.0),
        ]
        with (
            patch.object(source_render, "_edited_parts", return_value=parts),
            patch.object(source_render, "_video_spec",
                         return_value=({}, 64, 48, "1:1", Fraction(10), [])),
            patch.object(source_render, "_ffmpeg",
                         return_value=["ffmpeg", "-nostdin", "-v", "error", "-y"]),
            patch.object(source_render, "_call_run", side_effect=fake_call),
            patch.dict(enc.ENCODER_CACHE, encoder_cache, clear=True),
        ):
            return source_render.edited_video(str(source), {}, str(cache))

    def test_edited_video_uses_nvenc_and_segment_keys_differ_by_encoder(self):
        seen_versions = []

        def tracking_build(track, version, *args, **kwargs):
            seen_versions.append(version)
            return [track, version, *args]

        with tempfile.TemporaryDirectory() as tmp:
            calls = []

            def fake_call(command, low_priority=False):
                calls.append(list(command))
                Path(command[-1]).write_bytes(b"video")
                return ""

            with patch("app.services.source_segment_cache.build_segment_key", side_effect=tracking_build):
                output = self._run_video(
                    tmp, fake_call, _hardware_cache("ffmpeg", "h264_nvenc"),
                )
            self.assertTrue(Path(output).is_file())
            segment_codecs = [
                _codec(command) for command in calls
                if "-frames:v" in command
            ]
            self.assertEqual(segment_codecs, ["h264_nvenc", "h264_nvenc"])
            self.assertIn("v2-h264_nvenc-fast", seen_versions)

        seen_versions.clear()
        cpu_calls = []

        def cpu_call(command, low_priority=False):
            cpu_calls.append(list(command))
            Path(command[-1]).write_bytes(b"video")
            return ""

        with tempfile.TemporaryDirectory() as cpu_tmp:
            with patch("app.services.source_segment_cache.build_segment_key", side_effect=tracking_build):
                self._run_video(cpu_tmp, cpu_call, {
                    (os.path.abspath("ffmpeg"), name): False for name in enc.HARDWARE_ENCODERS
                })
        self.assertIn("v2-libx264-fast", seen_versions)
        self.assertNotIn("v2-h264_nvenc-fast", seen_versions)

    def test_edited_video_restarts_cleanly_with_libx264_when_hardware_fails_midway(self):
        with tempfile.TemporaryDirectory() as tmp:
            calls = []
            hardware_attempts = []

            def fake_call(command, low_priority=False):
                calls.append(list(command))
                codec = _codec(command)
                if "-frames:v" in command and codec == "h264_nvenc":
                    hardware_attempts.append(list(command))
                    if len(hardware_attempts) == 2:
                        raise RuntimeError("nvenc failed on second segment")
                Path(command[-1]).write_bytes(b"video")
                return ""

            output = self._run_video(
                tmp, fake_call, _hardware_cache("ffmpeg", "h264_nvenc"),
            )
            self.assertTrue(Path(output).is_file())
            self.assertEqual(len(hardware_attempts), 2)
            segment_calls = [command for command in calls if "-frames:v" in command]
            # Two NVENC attempts (one succeeds, one fails) then a clean restart
            # with two libx264 segments; no codec mixing in the final concat.
            self.assertEqual(
                [_codec(command) for command in segment_calls],
                ["h264_nvenc", "h264_nvenc", "libx264", "libx264"],
            )
            concat_calls = [command for command in calls if "-f" in command and "concat" in command]
            self.assertTrue(concat_calls)
            final_concat = concat_calls[-1]
            self.assertIn("-c", final_concat)
            self.assertIn("copy", final_concat)
            self.assertGreater(calls.index(concat_calls[-1]),
                               calls.index(segment_calls[-1]))


class RecapRenderHardwareTests(unittest.TestCase):
    def _render(self, tmp, fake_run, encoder_cache, *, clips, fps=Fraction(25)):
        source = Path(tmp) / "source.mp4"
        source.write_bytes(b"source")
        output_dir = Path(tmp) / "out"
        with (
            patch.object(recap_render, "bin_path", return_value="ffmpeg"),
            patch.object(recap_render, "_probe", return_value=({"width": 160, "height": 90}, None, None)),
            patch.object(recap_render, "_graph", return_value=("graph", "[v]", "[a]")),
            patch.object(recap_render, "_run", side_effect=fake_run),
            patch.dict(enc.ENCODER_CACHE, encoder_cache, clear=True),
        ):
            return render_recap_video(
                source, clips, output_dir,
                progress=lambda *_: None, is_canceled=lambda: False, fps=fps,
            )

    def _make_run(self, calls, *, fail_nvenc_on=None):
        def fake_run(command, is_canceled, *, cwd=None):
            calls.append(list(command))
            if _codec(command) == "h264_nvenc":
                if fail_nvenc_on is not None and fail_nvenc_on(calls, command):
                    raise RuntimeError("nvenc failed")
            Path(command[-1]).write_bytes(b"media")
            return b""
        return fake_run

    def test_nvenc_is_used_for_clip_and_overlap_join(self):
        with tempfile.TemporaryDirectory() as tmp:
            calls = []
            clips = [
                RecapClip(0, 1000, Path("a.wav"), 1000, {"effect": "fade", "duration": 0.2}),
                RecapClip(1000, 2000, Path("b.wav"), 1000),
            ]
            self._render(
                tmp, self._make_run(calls), _hardware_cache("ffmpeg", "h264_nvenc"), clips=clips,
            )
            inspect = [command for command in calls if _codec(command) is not None]
            self.assertGreaterEqual(len(inspect), 3)
            self.assertEqual(_codec(inspect[0]), "h264_nvenc")
            self.assertEqual(_codec(inspect[1]), "h264_nvenc")
            join = calls[-1]
            self.assertIn("-filter_complex", join)
            self.assertEqual(_codec(join), "h264_nvenc")

    def test_non_overlap_join_keeps_stream_copy_when_clean(self):
        with tempfile.TemporaryDirectory() as tmp:
            calls = []
            clips = [
                RecapClip(0, 1000, Path("a.wav"), 1000),
                RecapClip(1000, 2000, Path("b.wav"), 1000),
            ]
            self._render(
                tmp, self._make_run(calls), _hardware_cache("ffmpeg", "h264_nvenc"), clips=clips,
            )
            self.assertEqual(_codec(calls[0]), "h264_nvenc")
            self.assertEqual(_codec(calls[1]), "h264_nvenc")
            join = calls[-1]
            self.assertEqual(_codec(join), "copy")
            self.assertIn("list.ffconcat", join)

    def test_mid_loop_fallback_switches_join_to_reencode(self):
        with tempfile.TemporaryDirectory() as tmp:
            calls = []
            clips = [
                RecapClip(0, 1000, Path("a.wav"), 1000),
                RecapClip(1000, 2000, Path("b.wav"), 1000),
            ]
            nvenc_seen = []

            def fail_second(call_list, command):
                nvenc_seen.append(list(command))
                return len(nvenc_seen) == 2

            self._render(
                tmp, self._make_run(calls, fail_nvenc_on=fail_second),
                _hardware_cache("ffmpeg", "h264_nvenc"), clips=clips,
            )
            self.assertEqual(len(nvenc_seen), 2)
            self.assertEqual(_codec(calls[0]), "h264_nvenc")
            # Second clip is retried on CPU, then the join must re-encode.
            self.assertIn("libx264", [_codec(command) for command in calls])
            join = calls[-1]
            self.assertEqual(_codec(join), "libx264")
            self.assertNotEqual(_codec(join), "copy")

    def test_interrupted_error_is_never_swallowed(self):
        with tempfile.TemporaryDirectory() as tmp:
            calls = []

            def canceling_run(command, is_canceled, *, cwd=None):
                calls.append(list(command))
                raise InterruptedError()

            clips = [RecapClip(0, 1000, Path("a.wav"), 1000)]
            with self.assertRaises(InterruptedError):
                self._render(
                    tmp, canceling_run, _hardware_cache("ffmpeg", "h264_nvenc"), clips=clips,
                )


class DraftExportHardwareTests(unittest.TestCase):
    def _exporter(self, tmp):
        exporter = DraftExporter(ffmpeg="ffmpeg", ffprobe="ffprobe")
        exporter.staging = Path(tmp)
        exporter.warnings = []
        exporter._layout_asset = None
        exporter._timed_source_layout = None
        return exporter

    def test_prepare_layout_prefers_hardware_and_falls_back_on_runtime_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            exporter = self._exporter(tmp)
            calls = []

            def fake_run(command, *, timeout=120):
                calls.append(list(command))
                if enc.is_hardware_command(command):
                    raise RuntimeError("gpu unavailable")
                return b""

            snapshot = {
                "source_video": "source.mp4",
                "video_layout": {
                    "template": "free", "background": "color", "color": "#000000",
                    "corner": 8,
                },
                "timeline": {"composition": {"width": 100, "height": 80}, "tracks": []},
            }
            with (
                patch.object(exporter, "_probe", return_value={
                    "duration": 2.0, "width": 160, "height": 90,
                    "sample_aspect_ratio": "1:1", "has_audio": False, "fps": 25.0,
                }),
                patch.object(exporter, "_run", side_effect=fake_run),
                patch.dict(enc.ENCODER_CACHE, _hardware_cache("ffmpeg", "h264_nvenc"), clear=True),
            ):
                exporter._prepare_layout(snapshot)

            self.assertEqual(len(calls), 2)
            self.assertEqual(_codec(calls[0]), "h264_nvenc")
            self.assertEqual(_codec(calls[1]), "libx264")
            self.assertFalse(enc.is_hardware_command(calls[1]))
            for expected in enc.preferred_args("ffmpeg", fast=False):
                self.assertIn(expected, calls[0])

    def test_layout_clip_prefers_hardware_falls_back_and_propagates_cancellation(self):
        with tempfile.TemporaryDirectory() as tmp:
            exporter = self._exporter(tmp)
            cfg = {
                "template": "free", "background": "color", "color": "#000000",
                "corner": 8,
            }
            exporter._timed_source_layout = (
                cfg, 100, 80, 160, 90, "fit", (.5, .5), False,
            )
            calls = []

            def fake_run(command, *, timeout=120):
                calls.append(list(command))
                if enc.is_hardware_command(command):
                    raise RuntimeError("gpu unavailable")
                Path(command[-1]).write_bytes(b"clip")
                return b""

            with (
                patch.object(exporter, "_material", return_value=(
                    {"id": "material"}, {"duration": 1.0, "width": 100, "height": 80},
                )),
                patch.object(exporter, "_run", side_effect=fake_run),
                patch.dict(enc.ENCODER_CACHE, _hardware_cache("ffmpeg", "h264_nvenc"), clear=True),
            ):
                exporter._layout_clip(
                    {"source_video": "source.mp4"},
                    {"duration": 2.0},
                    0.0, 0.0, 1.0, 1.0, False, 25.0, source_path="source.mp4",
                )

            self.assertEqual(len(calls), 2)
            self.assertEqual(_codec(calls[0]), "h264_nvenc")
            self.assertEqual(_codec(calls[1]), "libx264")
            for expected in enc.preferred_args("ffmpeg", fast=False):
                self.assertIn(expected, calls[0])

            exporter._timed_source_layout = (
                cfg, 100, 80, 160, 90, "fit", (.5, .5), False,
            )

            def cancel_run(command, *, timeout=120):
                raise ExportCancelled()

            with (
                patch.object(exporter, "_run", side_effect=cancel_run),
                patch.dict(enc.ENCODER_CACHE, _hardware_cache("ffmpeg", "h264_nvenc"), clear=True),
            ):
                with self.assertRaises(ExportCancelled):
                    exporter._layout_clip(
                        {"source_video": "source.mp4"},
                        {"duration": 2.0},
                        0.0, 0.0, 1.0, 1.0, False, 25.0, source_path="source.mp4",
                    )

    def test_prepare_layout_propagates_export_cancelled(self):
        with tempfile.TemporaryDirectory() as tmp:
            exporter = self._exporter(tmp)
            snapshot = {
                "source_video": "source.mp4",
                "video_layout": {
                    "template": "free", "background": "color", "color": "#000000",
                    "corner": 8,
                },
                "timeline": {"composition": {"width": 100, "height": 80}, "tracks": []},
            }
            with (
                patch.object(exporter, "_probe", return_value={
                    "duration": 2.0, "width": 160, "height": 90,
                    "sample_aspect_ratio": "1:1", "has_audio": False, "fps": 25.0,
                }),
                patch.object(exporter, "_run", side_effect=ExportCancelled()),
                patch.dict(enc.ENCODER_CACHE, _hardware_cache("ffmpeg", "h264_nvenc"), clear=True),
            ):
                with self.assertRaises(ExportCancelled):
                    exporter._prepare_layout(snapshot)


class PiperScalingTests(unittest.TestCase):
    def test_worker_count_scales_with_queue_and_cpus(self):
        cases_4 = [(20, 2), (80, 3), (300, 3)]
        cases_16 = [(20, 2), (80, 4), (300, 6)]
        for pending, expected in cases_4:
            self.assertEqual(
                _resolve_piper_worker_count(pending, 2, None, cpu_count=4),
                expected,
                f"4 cores, pending={pending}",
            )
        for pending, expected in cases_16:
            self.assertEqual(
                _resolve_piper_worker_count(pending, 2, None, cpu_count=16),
                expected,
                f"16 cores, pending={pending}",
            )
        self.assertEqual(_resolve_piper_worker_count(0, 2, None, cpu_count=16), 1)

    def test_explicit_env_override_is_bounded(self):
        self.assertEqual(_resolve_piper_worker_count(300, 2, "1", cpu_count=16), 1)
        self.assertEqual(_resolve_piper_worker_count(300, 2, "8", cpu_count=16), 8)
        self.assertEqual(_resolve_piper_worker_count(300, 2, "8", cpu_count=4), 3)
        self.assertEqual(_resolve_piper_worker_count(5, 2, "8", cpu_count=16), 5)
        self.assertEqual(_resolve_piper_worker_count(300, 2, " 0 ", cpu_count=16), 1)
        self.assertEqual(_resolve_piper_worker_count(300, 2, None), _resolve_piper_worker_count(
            300, 2, None, cpu_count=os.cpu_count() or 4,
        ))


class RealFfmpegSmokeTests(unittest.TestCase):
    FFMPEG = ROOT / "bin" / "ffmpeg" / "ffmpeg.exe"
    FFPROBE = ROOT / "bin" / "ffmpeg" / "ffprobe.exe"

    @unittest.skipUnless(FFMPEG.is_file() and FFPROBE.is_file(), "Bundled FFmpeg required")
    def test_apply_clip_transitions_produces_playable_file(self):
        from runtime_paths import subprocess_hidden_kwargs

        with tempfile.TemporaryDirectory() as tmp:
            clips = []
            for name, color in (("a.mp4", "red"), ("b.mp4", "blue")):
                clip = Path(tmp) / name
                subprocess.run(
                    [
                        str(self.FFMPEG), "-nostdin", "-v", "error", "-y",
                        "-f", "lavfi", "-i", f"color=c={color}:s=160x120:r=24:d=1",
                        "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
                        "-an", str(clip),
                    ],
                    check=True, capture_output=True, **subprocess_hidden_kwargs(),
                )
                clips.append(str(clip))
            output = Path(tmp) / "joined.mp4"
            ffmpeg_bin = pip_and_transitions._ff_binary("ffmpeg")
            cache = {
                (os.path.abspath(str(ffmpeg_bin)), name): False
                for name in enc.HARDWARE_ENCODERS
            }
            with patch.dict(enc.ENCODER_CACHE, cache, clear=True):
                pip_and_transitions.apply_clip_transitions(
                    clips, [1.0, 1.0], [{"type": "fade", "duration": 0.25}],
                    str(output),
                )
            self.assertTrue(output.is_file())
            self.assertGreater(output.stat().st_size, 0)
            probe = subprocess.run(
                [
                    str(self.FFPROBE), "-v", "error", "-select_streams", "v:0",
                    "-show_entries", "stream=nb_frames", "-of", "csv=p=0", str(output),
                ],
                check=True, capture_output=True, text=True, **subprocess_hidden_kwargs(),
            )
            self.assertGreater(int(probe.stdout.strip()), 0)


if __name__ == "__main__":
    unittest.main()
