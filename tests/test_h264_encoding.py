import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))
import h264_encoding as enc


class H264EncodingTests(unittest.TestCase):
    def test_selects_first_working_device_or_cpu(self):
        for available in (*enc.HARDWARE_ENCODERS, "libx264"):
            with self.subTest(available=available):
                probes = []
                def probe(path, name):
                    probes.append(name)
                    return name == available
                args = enc.preferred_args("ffmpeg", probe=probe)
                self.assertEqual(args[1], available)
                expected = list(enc.HARDWARE_ENCODERS)
                if available in expected:
                    expected = expected[:expected.index(available)+1]
                self.assertEqual(probes, expected)

    def test_actual_encode_probe_is_bounded_and_caches_success_failure_timeout(self):
        for outcome in (SimpleNamespace(returncode=0), SimpleNamespace(returncode=1, stderr="No device"),
                        subprocess.TimeoutExpired("ffmpeg", 5)):
            with self.subTest(outcome=outcome), patch.dict(enc.ENCODER_CACHE, {}, clear=True):
                with patch.object(enc.subprocess, "run", side_effect=outcome if isinstance(outcome, Exception) else None,
                                  return_value=outcome) as run:
                    for _ in range(2):
                        self.assertEqual(enc.supports_encoder("ffmpeg", "h264_qsv"), getattr(outcome, "returncode", 1) == 0)
                    run.assert_called_once()
                    args = run.call_args.args[0]
                    self.assertIn("-global_quality", args)
                    self.assertIn("nv12", args)
                    self.assertEqual(run.call_args.kwargs["timeout"], 5)

    def test_fallback_strips_hardware_options_and_preserves_filters_audio_and_output(self):
        for name in enc.HARDWARE_ENCODERS:
            for fast in (False, True):
                with self.subTest(name=name, fast=fast):
                    base = ["ffmpeg", "-i", "video.mp4", "-vf", "scale=640:360,ass=sub.ass"]
                    tail = ["-c:a", "aac", "-movflags", "+faststart", "out.mp4"]
                    command = base + enc.encoder_args(name) + tail
                    self.assertEqual(enc.cpu_fallback_command(command, fast=fast),
                                     base + enc.encoder_args("libx264", fast=fast) + tail)

    def test_export_and_preview_use_identical_options_on_each_device(self):
        import video_processor
        import preview_processor
        for name in (*enc.HARDWARE_ENCODERS, "libx264"):
            for quality in ("medium", "low"):
                with self.subTest(name=name, quality=quality):
                    result = []
                    for processor in (video_processor, preview_processor):
                        with patch.object(processor, "_ffmpeg_supports_encoder", side_effect=lambda path, candidate: candidate == name):
                            result.append(processor._preferred_h264_encoder_args("unused", video_quality=quality))
                    self.assertEqual(result[0], result[1])
                    self.assertEqual(result[0][1], name)

    def test_each_available_encoder_exports_playable_h264(self):
        ffmpeg = ROOT / "bin/ffmpeg/ffmpeg.exe"
        ffprobe = ROOT / "bin/ffmpeg/ffprobe.exe"
        if not ffmpeg.is_file():
            self.skipTest("Bundled FFmpeg unavailable")
        import json
        for encoder in (*enc.HARDWARE_ENCODERS, "libx264"):
            with self.subTest(encoder=encoder):
                if encoder != "libx264" and not enc.supports_encoder(str(ffmpeg), encoder):
                    continue
                with tempfile.TemporaryDirectory() as folder:
                    output = str(Path(folder)/"test.mp4")
                    subprocess.run([str(ffmpeg), "-v", "error", "-f", "lavfi", "-i", "color=s=320x180:r=25:d=0.2",
                                    *enc.encoder_args(encoder), output], check=True, capture_output=True, timeout=20)
                    data = json.loads(subprocess.check_output([str(ffprobe), "-v", "error", "-show_streams", "-of", "json", output]))
                    video = data["streams"][0]
                    self.assertEqual((video["codec_name"], video["width"], video["height"]), ("h264", 320, 180))

    def test_intel_and_amd_export_failures_retry_with_cpu(self):
        import video_processor as vp
        import preview_processor as pp
        for encoder in ("h264_qsv", "h264_amf"):
            with self.subTest(encoder=encoder), tempfile.TemporaryDirectory() as folder:
                video, ass, binary, output = [str(Path(folder)/name) for name in ("input.mp4", "sub.ass", "ffmpeg.exe", "out.mp4")]
                for name in (video, ass, binary):
                    Path(name).touch()
                failure = subprocess.CalledProcessError(1, "ffmpeg", stderr="Device lost")
                def run(command, **kwargs):
                    if command[command.index("-c:v")+1] != "libx264":
                        raise failure
                    return SimpleNamespace(stderr="", returncode=0)
                with patch.object(vp, "_preferred_h264_encoder_args", return_value=enc.encoder_args(encoder)), \
                     patch.object(vp, "get_video_duration", return_value=1), \
                     patch.object(vp, "get_video_dimensions", return_value=(320, 180)), \
                     patch.object(vp, "_run_ffmpeg_command_with_progress", side_effect=run) as runner:
                    self.assertTrue(vp.embed_ass_subtitles(video, ass, output, ffmpeg_path=binary))
                    self.assertEqual(runner.call_count, 2)
                    self.assertEqual(runner.call_args.args[0][runner.call_args.args[0].index("-c:v")+1], "libx264")
                with patch.object(pp, "_preferred_h264_encoder_args", return_value=enc.encoder_args(encoder)), \
                     patch.object(vp, "_run_ffmpeg_command_with_progress", side_effect=run) as runner:
                    pp._run_ffmpeg_with_h264_fallback(binary, [binary, "-i", video], output)
                    self.assertEqual(runner.call_count, 2)

    def test_cancel_prevents_cpu_fallback_in_export_and_preview(self):
        from threading import Event
        import preview_processor as pp
        import video_processor as vp

        with tempfile.TemporaryDirectory() as folder:
            video, ass, binary, output = [str(Path(folder) / name) for name in
                                          ("input.mp4", "sub.ass", "ffmpeg.exe", "out.mp4")]
            for name in (video, ass, binary):
                Path(name).touch()
            for run_export in (True, False):
                with self.subTest(run_export=run_export):
                    canceled = Event()

                    def fail_after_cancel(command, **kwargs):
                        canceled.set()
                        raise subprocess.CalledProcessError(1, command, stderr="Device lost")

                    with patch.object(vp, "_preferred_h264_encoder_args",
                                      return_value=enc.encoder_args("h264_nvenc")), \
                            patch.object(pp, "_preferred_h264_encoder_args",
                                         return_value=enc.encoder_args("h264_nvenc")), \
                            patch.object(vp, "get_video_duration", return_value=1), \
                            patch.object(vp, "get_video_dimensions", return_value=(320, 180)), \
                            patch.object(vp, "_run_ffmpeg_command_with_progress",
                                         side_effect=fail_after_cancel) as runner, \
                            vp.cancelable_encoding(canceled.is_set), \
                            self.assertRaises(InterruptedError):
                        if run_export:
                            vp.embed_ass_subtitles(video, ass, output, ffmpeg_path=binary)
                        else:
                            pp._run_ffmpeg_with_h264_fallback(binary, [binary, "-i", video], output)
                    self.assertEqual(runner.call_count, 1)

    def test_strip_hwaccel_args_and_cpu_fallback_strip_hwaccel_preserve_rest(self):
        base = ["ffmpeg", "-y", "-hwaccel", "auto", "-hwaccel_device", "0", "-i", "video.mp4", "-vf", "scale=640:360,ass=sub.ass"]
        tail = ["-c:a", "aac", "-movflags", "+faststart", "out.mp4"]
        self.assertEqual(
            enc.strip_hwaccel_args(base + tail),
            ["ffmpeg", "-y", "-i", "video.mp4", "-vf", "scale=640:360,ass=sub.ass", *tail],
        )
        command = base + enc.encoder_args("h264_nvenc") + tail
        self.assertEqual(
            enc.cpu_fallback_command(command),
            ["ffmpeg", "-y", "-i", "video.mp4", "-vf", "scale=640:360,ass=sub.ass"]
            + enc.encoder_args("libx264")
            + tail,
        )

    def test_libx264_with_hwaccel_retries_without_hwaccel(self):
        import video_processor as vp

        with tempfile.TemporaryDirectory() as folder:
            video, ass, binary, output = [str(Path(folder) / name) for name in ("input.mp4", "sub.ass", "ffmpeg.exe", "out.mp4")]
            for name in (video, ass, binary):
                Path(name).touch()
            seen_commands = []

            def run(command, **kwargs):
                seen_commands.append(list(command))
                if "-hwaccel" in command:
                    raise subprocess.CalledProcessError(1, command, stderr="CUDA error: out of memory")
                return SimpleNamespace(stderr="", returncode=0)

            with patch.object(vp, "_preferred_h264_encoder_args", return_value=enc.encoder_args("libx264")), \
                 patch.object(vp, "get_video_duration", return_value=1), \
                 patch.object(vp, "get_video_dimensions", return_value=(320, 180)), \
                 patch.object(vp, "_run_ffmpeg_command_with_progress", side_effect=run):
                self.assertTrue(vp.embed_ass_subtitles(video, ass, output, ffmpeg_path=binary))
            self.assertEqual(len(seen_commands), 2)
            self.assertIn("-hwaccel", seen_commands[0])
            self.assertNotIn("-hwaccel", seen_commands[1])
            self.assertEqual(seen_commands[1][seen_commands[1].index("-c:v") + 1], "libx264")
            self.assertEqual(vp.get_last_embed_error(), "")

    def test_embed_ass_subtitles_exposes_and_clears_last_embed_error(self):
        import video_processor as vp

        with tempfile.TemporaryDirectory() as folder:
            video, ass, binary, output = [str(Path(folder) / name) for name in ("input.mp4", "sub.ass", "ffmpeg.exe", "out.mp4")]
            for name in (video, ass, binary):
                Path(name).touch()

            def always_fail(command, **kwargs):
                raise subprocess.CalledProcessError(1, command, stderr="Conversion failed!\nInvalid argument")

            with patch.object(vp, "_preferred_h264_encoder_args", return_value=enc.encoder_args("h264_nvenc")), \
                 patch.object(vp, "get_video_duration", return_value=1), \
                 patch.object(vp, "get_video_dimensions", return_value=(320, 180)), \
                 patch.object(vp, "_run_ffmpeg_command_with_progress", side_effect=always_fail):
                self.assertFalse(vp.embed_ass_subtitles(video, ass, output, ffmpeg_path=binary))
            detail = vp.get_last_embed_error()
            self.assertIn("Conversion failed!", detail)
            self.assertIn("Invalid argument", detail)

            with patch.object(vp, "_preferred_h264_encoder_args", return_value=enc.encoder_args("libx264")), \
                 patch.object(vp, "get_video_duration", return_value=1), \
                 patch.object(vp, "get_video_dimensions", return_value=(320, 180)), \
                 patch.object(vp, "_run_ffmpeg_command_with_progress", return_value=SimpleNamespace(stderr="", returncode=0)):
                self.assertTrue(vp.embed_ass_subtitles(video, ass, output, ffmpeg_path=binary))
            self.assertEqual(vp.get_last_embed_error(), "")
