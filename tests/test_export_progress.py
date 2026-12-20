import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from fractions import Fraction
from pathlib import Path
from unittest.mock import MagicMock, patch

import numpy as np
import soundfile as sf

ROOT = Path(__file__).resolve().parents[1]
for path in (ROOT, ROOT / "app", ROOT / "ui"):
    sys.path.insert(0, str(path))

import preview_processor
import video_processor
from audio_mixer import build_voice_track_from_srt_segments, mix_audio_tracks, patch_audio_segment_inplace
from audio_output import audio_encoding_args
from runtime_paths import subprocess_text_kwargs
from workflows.export_workflow import ExportWorkflow

FFMPEG = ROOT / "bin" / "ffmpeg" / "ffmpeg.exe"


class TestExportWorkflowProgress(unittest.TestCase):
    def setUp(self):
        self.work = tempfile.TemporaryDirectory(dir=ROOT / "temp")
        self.addCleanup(self.work.cleanup)
        self.workflow = ExportWorkflow(self.work.name)
        self.workflow.engine_runtime = MagicMock()
        self.workflow.engine_runtime.get_video_dimensions.return_value = (1920, 1080)
        self.workflow._ensure_subtitle_ass = MagicMock(return_value="sample.ass")
        self.workflow._extract_overlay_layers = MagicMock(return_value=([], [], [], []))
        self.workflow._build_text_layer_images = MagicMock(return_value=[])
        self.workflow._export_subtitle_video = MagicMock(return_value=True)

    def test_project_sequence_joins_finished_main_before_publishing(self):
        from app.video_sequence import KEY, active_parts, apply_to_all
        service = self.workflow.project_service
        state = service.ensure_project("source.mp4")
        self.assertEqual(active_parts(state.settings), [{"role": "main"}])
        state.set_setting(KEY, dict(
            order=["intro", "cover"], intro=dict(enabled=True, path="a.mp4", start=.1, end=.5),
            cover=dict(enabled=True, path="b.png", kind="image"), outro=dict(enabled=False)))
        apply_to_all(state.settings, dict(effect="fade", duration=.25))
        path = service.save_project(state)
        parts = active_parts(service.load_project(path).settings)
        self.assertEqual([p["role"] for p in parts], ["intro", "cover", "main"])
        self.assertEqual(parts[0]["start"], .1)
        self.assertEqual(parts[0]["transition"], parts[1]["transition"])
        output = str(Path(self.work.name) / "final.mp4")
        with patch("app.services.video_sequence_render.render_sequence") as join, \
                patch("workflows.export_workflow._release_gpu_models_for_export"):
            result = self.workflow.run(video_path="source.mp4", output_path=output,
                                       mode="subtitle", project_state_path=path)
        main = self.workflow._export_subtitle_video.call_args.kwargs["output_path"]
        self.assertNotEqual(main, output)
        self.assertEqual(join.call_args.args, (main, output, parts))
        self.assertEqual(result, output)
        self.assertFalse(Path(main).parent.exists())
        self.assertEqual(service.load_project(path).steps["export"], "done")

    def test_trailer_dub_prefers_voice_only_and_explicit_preview_path(self):
        from app.video_sequence import KEY
        service = self.workflow.project_service
        state = service.ensure_project("source.mp4")
        folder = Path(self.work.name)
        voice, mixed, explicit = folder / "voice.wav", folder / "mixed.wav", folder / "explicit.wav"
        for path in (voice, mixed, explicit):
            path.write_bytes(b"audio")
        state.set_setting(KEY, dict(trailer=dict(enabled=True, scenes=[dict(start=0, end=.5)], audio="dub")))
        state.set_artifact("voice_vi", str(voice))
        state.set_artifact("mixed_vi", str(mixed))
        path = service.save_project(state)
        output = str(folder / "final.mp4")
        with patch("app.services.video_sequence_render.render_sequence") as join, \
                patch("workflows.export_workflow._release_gpu_models_for_export"):
            self.workflow.run(video_path="source.mp4", output_path=output, mode="both",
                              audio_path=str(mixed), project_state_path=path)
            self.assertEqual(join.call_args.kwargs["dub_path"], str(voice))
            join.reset_mock()
            self.workflow.run(video_path="source.mp4", output_path=output, mode="both",
                              audio_path=str(mixed), project_state_path=path,
                              trailer_dub_path=str(explicit))
            self.assertEqual(join.call_args.kwargs["dub_path"], str(explicit))

    def run_export(self, mode, progress):
        def mux(*args, **kwargs):
            kwargs["on_progress"](50, "Mux halfway")
            kwargs["on_progress"](100, "Mux complete")

        self.workflow.engine_runtime.mux_audio_for_preview.side_effect = mux
        with redirect_stdout(io.StringIO()):
            self.workflow.run(video_path="source.mp4", audio_path="voice.wav", output_path="output.mp4",
                              mode=mode, output_fps="30", output_quality="720p", video_quality="low",
                              on_progress=lambda pct, msg: progress.append(pct))

    def test_both_reports_mux_progress_and_changes_fps_only_in_final_render(self):
        progress = []
        self.run_export("both", progress)
        kwargs = self.workflow.engine_runtime.mux_audio_for_preview.call_args.kwargs
        self.assertIsNone(kwargs.get("output_fps"))
        self.assertIsNone(kwargs.get("target_width"))
        self.assertTrue(any(20 < value < 50 for value in progress), progress)
        self.assertEqual(progress[-1], 100)
        final = self.workflow._export_subtitle_video.call_args.kwargs
        self.assertEqual(final["output_fps"], 30)
        self.assertEqual(final["target_width"], 1280)
        self.assertEqual(final["video_quality"], "low")

    def test_voice_reports_mux_progress_with_and_without_visual_layers(self):
        for has_visuals in (False, True):
            with self.subTest(has_visuals=has_visuals):
                self.workflow.engine_runtime.reset_mock()
                self.workflow._export_subtitle_video.reset_mock()
                self.workflow._extract_overlay_layers.return_value = ([{"x": 0.1}] if has_visuals else [], [], [], [])
                progress = []
                self.run_export("voice", progress)
                kwargs = self.workflow.engine_runtime.mux_audio_for_preview.call_args.kwargs
                self.assertEqual(kwargs["output_fps"], None if has_visuals else 30)
                self.assertEqual(kwargs["target_width"], None if has_visuals else 1280)
                self.assertTrue(any(25 < value < (50 if has_visuals else 95) for value in progress), progress)
                self.assertEqual(progress[-1], 100)
                if has_visuals:
                    self.assertEqual(self.workflow._export_subtitle_video.call_args.kwargs["output_fps"], 30)
                else:
                    self.workflow._export_subtitle_video.assert_not_called()


@unittest.skipUnless(FFMPEG.is_file(), "Bundled FFmpeg integration")
class TestNativeMuxProgress(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.work = tempfile.TemporaryDirectory(dir=ROOT / "temp")
        cls.folder = Path(cls.work.name).resolve()
        assert cls.folder.is_relative_to(ROOT / "temp")
        cls.video = cls.folder / "source.mp4"
        cls.audio = cls.folder / "voice.wav"
        subprocess.run([str(FFMPEG), "-hide_banner", "-loglevel", "error", "-y",
                        "-f", "lavfi", "-i", "testsrc2=size=160x90:rate=12",
                        "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=16000",
                        "-t", "4", "-map", "0:v", "-map", "1:a", "-c:v", "libx264",
                        "-preset", "ultrafast", "-c:a", "aac", str(cls.video),
                        "-t", "4", "-map", "1:a", "-c:a", "pcm_s16le", str(cls.audio)],
                       check=True, capture_output=True, timeout=15, **subprocess_text_kwargs())

    @classmethod
    def tearDownClass(cls):
        assert cls.folder.is_relative_to(ROOT / "temp")
        cls.work.cleanup()

    def assert_output(self, output, fps):
        probe = subprocess.run([str(FFMPEG.with_name("ffprobe.exe")), "-v", "error", "-select_streams", "v:0",
                                "-show_entries", "stream=r_frame_rate", "-of", "default=nw=1:nk=1", str(output)],
                               check=True, capture_output=True, **subprocess_text_kwargs())
        self.assertEqual(Fraction(probe.stdout.strip()), fps)
        self.assertAlmostEqual(video_processor.get_video_duration(str(output)), 4.0, delta=0.15)

    def test_copy_mux_reports_live_progress_and_preserves_fps(self):
        events = []
        commands = []
        run = video_processor._run_ffmpeg_command_with_progress

        def paced_run(command, **kwargs):
            commands.append(command)
            cmd = list(command)
            index = cmd.index("-i")
            cmd[index:index] = ["-re"]
            return run(cmd, **kwargs)

        output = self.folder / "copied.mp4"
        with patch("video_processor._run_ffmpeg_command_with_progress", side_effect=paced_run):
            preview_processor.mux_audio_into_video_for_preview(
                str(self.video), str(self.audio), str(output),
                on_progress=lambda pct, msg: events.append((pct, msg)),
            )
        self.assertIn("copy", commands[0])
        self.assertGreaterEqual(len([pct for pct, msg in events if 0 < pct < 99]), 2, events)
        self.assertEqual(events[-1][0], 100)
        self.assert_output(output, 12)

    def test_failed_gpu_encode_retries_on_cpu_with_live_progress(self):
        events = []
        output = self.folder / "fallback.mp4"
        with patch("preview_processor._preferred_h264_encoder_args",
                   return_value=["-c:v", "h264_nvenc", "-preset", "invalid_preset"]), \
             redirect_stdout(io.StringIO()):
            preview_processor.mux_audio_into_video_for_preview(
                str(self.video), str(self.audio), str(output), output_fps=6, video_quality="very_high",
                on_progress=lambda pct, msg: events.append((pct, msg)),
            )
        self.assertTrue(any("retrying on CPU" in message for pct, message in events), events)
        self.assertTrue(any(pct < 100 and "Encoding video" in message for pct, message in events), events)
        self.assertEqual(events[-1][0], 100)
        self.assert_output(output, 6)

    def test_failed_cpu_encode_raises_error_without_reporting_complete(self):
        events = []
        with patch("preview_processor._preferred_h264_encoder_args", return_value=["-c:v", "libx264"]):
            with self.assertRaises(RuntimeError):
                preview_processor._run_ffmpeg_with_h264_fallback(
                    str(FFMPEG), [str(FFMPEG), "-this-option-does-not-exist"], str(self.folder / "failed.mp4"),
                    total_duration=4.0, on_progress=lambda pct, msg: events.append(pct),
                )
        self.assertNotIn(100, events)

    def test_cancel_kills_running_ffmpeg(self):
        import time
        from threading import Event, Timer
        from video_processor import _run_ffmpeg_command_with_progress, cancelable_encoding

        canceled = Event()
        timer = Timer(0.25, canceled.set)
        timer.start()
        started = time.monotonic()
        try:
            with cancelable_encoding(canceled.is_set), self.assertRaises(InterruptedError):
                _run_ffmpeg_command_with_progress(
                    [str(FFMPEG), "-hide_banner", "-loglevel", "error", "-re", "-i", str(self.video),
                     "-f", "null", "-"],
                    total_duration=4.0, on_progress=lambda *_: None,
                )
        finally:
            timer.cancel()
        self.assertLess(time.monotonic() - started, 3.0)

    def test_audio_profiles_apply_to_export_and_fast_preview(self):
        from worker_adapters.preview_workers import QuickPreviewWorker

        srt = self.folder / "quality.srt"
        srt.write_text("1\n00:00:00,000 --> 00:00:01,000\nAudio quality\n", encoding="utf-8")
        workflow = ExportWorkflow(str(self.folder))
        for quality, expected, bitrate in (("high", (48000, 2), "256k"),
                                            ("standard", (48000, 2), "128k"),
                                            ("economy", (16000, 1), "64k")):
            self.assertEqual(audio_encoding_args(quality)[-1], bitrate)
            for mode in ("subtitle", "both"):
                with self.subTest(quality=quality, mode=mode), redirect_stdout(io.StringIO()):
                    output = self.folder / f"export-{mode}-{quality}.mp4"
                    workflow.run(video_path=str(self.video), output_path=str(output), mode=mode,
                                 audio_path=str(self.audio), srt_path=str(srt), audio_quality=quality)
                    preview = self.folder / f"preview-{mode}-{quality}.mp4"
                    worker = QuickPreviewWorker(
                        str(self.video), str(preview), mode, 0, 2, srt_path=str(srt),
                        audio_path=str(self.audio), temp_dir=str(self.folder), audio_quality=quality,
                    )
                    finished = MagicMock()
                    worker.finished.connect(finished)
                    worker.run()
                    finished.assert_called_once_with(str(preview), "")
                    for rendered in (output, preview):
                        probe = subprocess.run([
                            str(FFMPEG.with_name("ffprobe.exe")), "-v", "error", "-select_streams", "a:0",
                            "-show_entries", "stream=sample_rate,channels", "-of", "json", str(rendered),
                        ], check=True, capture_output=True, **subprocess_text_kwargs())
                        stream, = json.loads(probe.stdout)["streams"]
                        self.assertEqual((int(stream["sample_rate"]), stream["channels"]), expected)

    def test_stereo_mix_preserves_channel_difference_and_avoids_clipping(self):
        source = self.folder / "stereo.wav"
        output = self.folder / "stereo-mix.wav"
        sf.write(source, np.broadcast_to([.8, .4], (4800, 2)), 48000)
        mix_audio_tracks(
            tracks=[{"path": str(source), "volume": 100}] * 2, output_wav_path=str(output),
            sample_rate=48000, channels=2, prevent_clipping=True,
        )
        samples, rate = sf.read(output)
        self.assertEqual(rate, 48000)
        self.assertEqual(samples.shape, (4800, 2))
        np.testing.assert_allclose(samples[0], [.999, .4995], atol=.0001)

    def test_voice_assembly_and_timeline_patch_keep_native_sample_rate(self):
        clip = self.folder / "native-tts.wav"
        track = self.folder / "native-track.wav"
        sf.write(clip, np.full(2400, .5), 24000)
        build_voice_track_from_srt_segments(
            segments=[{"start": .1, "end": .2}], tts_wav_paths=[str(clip)], output_wav_path=str(track),
        )
        self.assertEqual(sf.info(track).samplerate, 24000)
        self.assertTrue(patch_audio_segment_inplace(str(track), .1, .1))
        samples, rate = sf.read(track)
        self.assertEqual(rate, 24000)
        np.testing.assert_equal(samples[:4800], 0)


class TestExportQualitySelection(unittest.TestCase):
    def test_dialog_keeps_two_profiles_and_migrates_removed_settings(self):
        from PySide6.QtWidgets import QApplication
        from ui.controllers.preview_controller import ExportSummaryDialog

        app = QApplication.instance() or QApplication([])
        for saved, expected in (("medium", "medium"), ("low", "low"), ("high", "medium"), ("very_high", "medium")):
            with self.subTest(saved=saved):
                settings = MagicMock()
                settings.value.return_value = saved
                with patch("ui.controllers.preview_controller.QSettings", return_value=settings):
                    dialog = ExportSummaryDialog(None, "Export test")
                    self.assertEqual([dialog.quality_combo.itemData(i) for i in range(dialog.quality_combo.count())],
                                     ["medium", "low"])
                    self.assertEqual(dialog.selected_quality, expected)
                    if saved in ("high", "very_high"):
                        settings.setValue.assert_called_once_with("export_video_quality", "medium")
                    dialog.quality_combo.setCurrentIndex(1)
                    dialog._on_start()
                    self.assertEqual(settings.setValue.call_args.args, ("export_video_quality", "low"))
                    dialog.deleteLater()
        app.processEvents()

    def test_legacy_profiles_use_balanced_encoding_on_cpu_and_gpu(self):
        for processor in (preview_processor, video_processor):
            for gpu in (False, True):
                with patch.object(processor, "_ffmpeg_supports_encoder", return_value=gpu):
                    balanced = processor._preferred_h264_encoder_args("unused.exe", video_quality="medium")
                    for legacy in ("high", "very_high", "veryhigh", "ultra", "max"):
                        with self.subTest(processor=processor.__name__, gpu=gpu, legacy=legacy):
                            self.assertEqual(processor._preferred_h264_encoder_args("unused.exe", video_quality=legacy), balanced)
                    low = processor._preferred_h264_encoder_args("unused.exe", video_quality="low")
                    self.assertNotEqual(low, balanced)
                    self.assertEqual(low[low.index("-preset") + 1], "p2" if gpu else "veryfast")
                    quality_flag = "-cq" if gpu else "-crf"
                    self.assertEqual(low[low.index(quality_flag) + 1], "28" if gpu else "26")


class TestExportPerformanceOptimizations(unittest.TestCase):
    def test_mux_audio_omits_faststart_for_temp_mux_and_keeps_for_regular_output(self):
        # 1. Copy branch
        captured_cmds = []
        def fake_run(cmd, **kwargs):
            captured_cmds.append(list(cmd))
            return MagicMock(returncode=0)

        with patch("video_processor._run_ffmpeg_command_with_progress", side_effect=fake_run), \
             patch("os.path.exists", return_value=True):
            # Temp mux
            preview_processor.mux_audio_into_video_for_preview(
                "video.mp4", "audio.wav", "D:/temp/final_mux_123.mp4"
            )
            self.assertNotIn("-movflags", captured_cmds[-1])
            self.assertNotIn("+faststart", captured_cmds[-1])

            preview_processor.mux_audio_into_video_for_preview(
                "video.mp4", "audio.wav", "D:/temp/preview_mux_123.mp4"
            )
            self.assertNotIn("-movflags", captured_cmds[-1])

            # Regular output
            preview_processor.mux_audio_into_video_for_preview(
                "video.mp4", "audio.wav", "D:/output/rendered.mp4"
            )
            self.assertIn("-movflags", captured_cmds[-1])
            self.assertIn("+faststart", captured_cmds[-1])

        # 2. Encode branch
        captured_encode_cmds = []
        def fake_fallback(ffmpeg, base_cmd, output, **kwargs):
            captured_encode_cmds.append(list(base_cmd))

        with patch("preview_processor._run_ffmpeg_with_h264_fallback", side_effect=fake_fallback), \
             patch("os.path.exists", return_value=True):
            preview_processor.mux_audio_into_video_for_preview(
                "video.mp4", "audio.wav", "D:/temp/final_mux_123.mp4", output_fps=30
            )
            self.assertNotIn("-movflags", captured_encode_cmds[-1])
            self.assertIn("-hwaccel", captured_encode_cmds[-1])

            preview_processor.mux_audio_into_video_for_preview(
                "video.mp4", "audio.wav", "D:/output/rendered.mp4", output_fps=30
            )
            self.assertIn("-movflags", captured_encode_cmds[-1])
            self.assertIn("+faststart", captured_encode_cmds[-1])

    def test_embed_ass_subtitles_performance_options_and_single_frame_png(self):
        captured_cmds = []
        def fake_run(command, **kwargs):
            captured_cmds.append(list(command))
            return MagicMock(stderr="", returncode=0)

        text_layer = {"path": "C:/dummy/layer1.png", "x": 10, "y": 20, "start": 0.5, "end": 2.5}

        with patch("video_processor._run_ffmpeg_command_with_progress", side_effect=fake_run), \
             patch("video_processor.get_video_duration", return_value=10.0), \
             patch("video_processor.get_video_dimensions", return_value=(1920, 1080)), \
             patch("video_processor._has_audio_stream", return_value=True), \
             patch("os.path.exists", return_value=True):

            video_processor.embed_ass_subtitles(
                video_path="D:/temp/final_mux_123.mp4",
                ass_path="sub.ass",
                output_path="out.mp4",
                text_image_layers=[text_layer],
                audio_gain_db=0.0,
            )

            cmd = captured_cmds[-1]
            self.assertIn("-hwaccel", cmd)
            self.assertIn("auto", cmd)
            self.assertIn("-filter_threads", cmd)
            self.assertIn("0", cmd)
            self.assertIn("-filter_complex_threads", cmd)

            idx_ca = cmd.index("-c:a")
            self.assertEqual(cmd[idx_ca + 1], "copy")
            self.assertNotIn("-loop", cmd)
            self.assertIn("C:/dummy/layer1.png", cmd)

            # Also verify _build_logo_overlay_command branch when logo_layers present
            video_processor.embed_ass_subtitles(
                video_path="D:/temp/final_mux_456.mp4",
                ass_path="sub.ass",
                output_path="out.mp4",
                logo_layers=[{"source": "C:/dummy/logo.png", "x": 0, "y": 0, "opacity": 1.0, "rotation": 0}],
                text_image_layers=[text_layer],
                audio_gain_db=0.0,
            )

            cmd_logo = captured_cmds[-1]
            self.assertIn("-hwaccel", cmd_logo)
            self.assertIn("-filter_threads", cmd_logo)
            idx_ca_logo = cmd_logo.index("-c:a")
            self.assertEqual(cmd_logo[idx_ca_logo + 1], "copy")
            self.assertNotIn("-loop", cmd_logo)


if __name__ == "__main__":
    unittest.main()
