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
            on_progress = kwargs.get("on_progress")
            if callable(on_progress):
                on_progress(50, "Mux halfway")
                on_progress(100, "Mux complete")
            return True

        def export_sub(*args, **kwargs):
            on_progress = kwargs.get("on_progress")
            if callable(on_progress):
                on_progress(50, "Encoding halfway")
                on_progress(100, "Encoding complete")
            return True

        self.workflow.engine_runtime.mux_audio_for_preview.side_effect = mux
        self.workflow._export_subtitle_video.side_effect = export_sub
        with redirect_stdout(io.StringIO()):
            self.workflow.run(video_path="source.mp4", audio_path="voice.wav", output_path="output.mp4",
                              mode=mode, output_fps="30", output_quality="720p", video_quality="low",
                              on_progress=lambda pct, msg: progress.append(pct))

    def test_both_reports_mux_progress_and_changes_fps_only_in_final_render(self):
        progress = []
        self.run_export("both", progress)
        self.workflow.engine_runtime.mux_audio_for_preview.assert_not_called()
        self.workflow._export_subtitle_video.assert_called_once()
        final = self.workflow._export_subtitle_video.call_args.kwargs
        self.assertEqual(final["video_path"], "source.mp4")
        self.assertEqual(final["audio_input_path"], "voice.wav")
        self.assertEqual(final["output_fps"], 30)
        self.assertEqual(final["target_width"], 1280)
        self.assertEqual(final["video_quality"], "low")
        self.assertTrue(any(15 < value < 95 for value in progress), progress)
        self.assertEqual(progress[-1], 100)

    def test_voice_reports_mux_progress_with_and_without_visual_layers(self):
        for has_visuals in (False, True):
            with self.subTest(has_visuals=has_visuals):
                self.workflow.engine_runtime.reset_mock()
                self.workflow._export_subtitle_video.reset_mock()
                self.workflow._extract_overlay_layers.return_value = ([{"x": 0.1}] if has_visuals else [], [], [], [])
                progress = []
                self.run_export("voice", progress)
                if has_visuals:
                    self.workflow.engine_runtime.mux_audio_for_preview.assert_not_called()
                    self.workflow._export_subtitle_video.assert_called_once()
                    final = self.workflow._export_subtitle_video.call_args.kwargs
                    self.assertEqual(final["video_path"], "source.mp4")
                    self.assertEqual(final["audio_input_path"], "voice.wav")
                    self.assertEqual(final["output_fps"], 30)
                    self.assertEqual(final["target_width"], 1280)
                    self.assertTrue(any(15 < value < 95 for value in progress), progress)
                    self.assertEqual(progress[-1], 100)
                else:
                    self.workflow._export_subtitle_video.assert_not_called()
                    self.workflow.engine_runtime.mux_audio_for_preview.assert_called_once()
                    kwargs = self.workflow.engine_runtime.mux_audio_for_preview.call_args.kwargs
                    self.assertEqual(kwargs["output_fps"], 30)
                    self.assertEqual(kwargs["target_width"], 1280)
                    self.assertTrue(any(15 < value < 94 for value in progress), progress)
                    self.assertEqual(progress[-1], 100)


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
        # Unified soft limiter (knee=0.85, headroom=0.14) limits the clipping
        # channel smoothly without pulling down the quiet channel globally.
        expected_hot = 0.85 + 0.14 * np.tanh((1.6 - 0.85) / 0.14)
        np.testing.assert_allclose(samples[0], [expected_hot, 0.8], atol=.0001)
        self.assertGreater(samples[0, 0], samples[0, 1])
        self.assertLessEqual(float(np.max(np.abs(samples))), 1.0)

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
    def test_mux_audio_faststart_is_opt_in_and_omitted_for_temp_mux(self):
        # 1. Copy branch
        captured_cmds = []
        def fake_run(cmd, **kwargs):
            captured_cmds.append(list(cmd))
            return MagicMock(returncode=0)

        with patch.dict(os.environ, {"CAPCAP_EXPORT_FASTSTART": ""}, clear=False):
            with patch("video_processor._run_ffmpeg_command_with_progress", side_effect=fake_run), \
                 patch("os.path.exists", return_value=True):
                # Temp mux never gets faststart, even when opted in.
                preview_processor.mux_audio_into_video_for_preview(
                    "video.mp4", "audio.wav", "D:/temp/final_mux_123.mp4", faststart=True
                )
                self.assertNotIn("-movflags", captured_cmds[-1])
                self.assertNotIn("+faststart", captured_cmds[-1])

                preview_processor.mux_audio_into_video_for_preview(
                    "video.mp4", "audio.wav", "D:/temp/preview_mux_123.mp4", faststart=True
                )
                self.assertNotIn("-movflags", captured_cmds[-1])

                # Regular output omits faststart by default.
                preview_processor.mux_audio_into_video_for_preview(
                    "video.mp4", "audio.wav", "D:/output/rendered.mp4"
                )
                self.assertNotIn("-movflags", captured_cmds[-1])
                self.assertNotIn("+faststart", captured_cmds[-1])

                # Explicit faststart=True opts in.
                preview_processor.mux_audio_into_video_for_preview(
                    "video.mp4", "audio.wav", "D:/output/rendered.mp4", faststart=True
                )
                self.assertIn("-movflags", captured_cmds[-1])
                self.assertIn("+faststart", captured_cmds[-1])

                # Env var opts in for regular output.
                with patch.dict(os.environ, {"CAPCAP_EXPORT_FASTSTART": "1"}):
                    preview_processor.mux_audio_into_video_for_preview(
                        "video.mp4", "audio.wav", "D:/output/rendered.mp4"
                    )
                self.assertIn("-movflags", captured_cmds[-1])
                self.assertIn("+faststart", captured_cmds[-1])

                # Env var still never applies to temp mux.
                with patch.dict(os.environ, {"CAPCAP_EXPORT_FASTSTART": "1"}):
                    preview_processor.mux_audio_into_video_for_preview(
                        "video.mp4", "audio.wav", "D:/temp/final_mux_123.mp4"
                    )
                self.assertNotIn("-movflags", captured_cmds[-1])

        # 2. Encode branch
        captured_encode_cmds = []
        def fake_fallback(ffmpeg, base_cmd, output, **kwargs):
            captured_encode_cmds.append(list(base_cmd))

        with patch.dict(os.environ, {"CAPCAP_EXPORT_FASTSTART": ""}, clear=False):
            with patch("preview_processor._run_ffmpeg_with_h264_fallback", side_effect=fake_fallback), \
                 patch("os.path.exists", return_value=True):
                preview_processor.mux_audio_into_video_for_preview(
                    "video.mp4", "audio.wav", "D:/temp/final_mux_123.mp4", output_fps=30, faststart=True
                )
                self.assertNotIn("-movflags", captured_encode_cmds[-1])
                self.assertIn("-hwaccel", captured_encode_cmds[-1])

                preview_processor.mux_audio_into_video_for_preview(
                    "video.mp4", "audio.wav", "D:/output/rendered.mp4", output_fps=30
                )
                self.assertNotIn("-movflags", captured_encode_cmds[-1])
                self.assertNotIn("+faststart", captured_encode_cmds[-1])

                preview_processor.mux_audio_into_video_for_preview(
                    "video.mp4", "audio.wav", "D:/output/rendered.mp4", output_fps=30, faststart=True
                )
                self.assertIn("-movflags", captured_encode_cmds[-1])
                self.assertIn("+faststart", captured_encode_cmds[-1])

                with patch.dict(os.environ, {"CAPCAP_EXPORT_FASTSTART": "1"}):
                    preview_processor.mux_audio_into_video_for_preview(
                        "video.mp4", "audio.wav", "D:/output/rendered.mp4", output_fps=30
                    )
                self.assertIn("-movflags", captured_encode_cmds[-1])
                self.assertIn("+faststart", captured_encode_cmds[-1])

                with patch.dict(os.environ, {"CAPCAP_EXPORT_FASTSTART": "1"}):
                    preview_processor.mux_audio_into_video_for_preview(
                        "video.mp4", "audio.wav", "D:/temp/final_mux_123.mp4", output_fps=30
                    )
                self.assertNotIn("-movflags", captured_encode_cmds[-1])

    def test_embed_ass_subtitles_external_audio_input_is_last_input(self):
        captured_cmds = []

        def fake_run(command, **kwargs):
            captured_cmds.append(list(command))
            return MagicMock(stderr="", returncode=0)

        audio_path = "C:/dummy/voice.wav"
        text_layer = {"path": "C:/dummy/layer1.png", "x": 10, "y": 20, "start": 0.5, "end": 2.5}
        logo_layer = {"source": "C:/dummy/logo.png", "x": 0, "y": 0, "opacity": 1.0, "rotation": 0}
        expected_audio = audio_encoding_args(None)

        with patch("video_processor._run_ffmpeg_command_with_progress", side_effect=fake_run), \
             patch("video_processor.get_video_duration", return_value=10.0), \
             patch("video_processor.get_video_dimensions", return_value=(1920, 1080)), \
             patch("video_processor._has_audio_stream", return_value=True), \
             patch("os.path.exists", return_value=True):
            for label, kwargs in (
                ("simple", {
                    "video_path": "D:/temp/final_mux_123.mp4",
                    "ass_path": "sub.ass",
                    "output_path": "out.mp4",
                    "text_image_layers": [text_layer],
                }),
                ("logo", {
                    "video_path": "D:/temp/final_mux_456.mp4",
                    "ass_path": "sub.ass",
                    "output_path": "out.mp4",
                    "logo_layers": [logo_layer],
                    "text_image_layers": [text_layer],
                }),
            ):
                with self.subTest(branch=label):
                    captured_cmds.clear()
                    video_processor.embed_ass_subtitles(audio_input_path=audio_path, **kwargs)
                    cmd = captured_cmds[-1]
                    inputs = [cmd[i + 1] for i, token in enumerate(cmd) if token == "-i"]
                    self.assertEqual(inputs[0], kwargs["video_path"])
                    self.assertEqual(inputs[-1], audio_path)
                    self.assertEqual(inputs.count(audio_path), 1)
                    if label == "logo":
                        self.assertEqual(inputs[1], "C:/dummy/logo.png")
                        self.assertEqual(inputs[2], "C:/dummy/layer1.png")
                    else:
                        self.assertEqual(inputs[1], "C:/dummy/layer1.png")
                    audio_index = len(inputs) - 1
                    map_values = [cmd[i + 1] for i, token in enumerate(cmd) if token == "-map"]
                    self.assertIn(f"{audio_index}:a:0", map_values)
                    self.assertIn("-shortest", cmd)
                    self.assertEqual(cmd[-2:], ["-shortest", "out.mp4"])
                    idx_ca = cmd.index("-c:a")
                    self.assertNotEqual(cmd[idx_ca + 1], "copy")
                    self.assertEqual(
                        cmd[idx_ca:idx_ca + len(expected_audio)],
                        expected_audio,
                    )

    def test_final_export_worker_progress_is_monotonic_and_persists_state(self):
        from PySide6.QtWidgets import QApplication
        from ui.worker_adapters.processing_workers import FinalExportWorker

        app = QApplication.instance() or QApplication([])
        progress = []
        finished = []

        class FakeWorkflow:
            def __init__(self, workspace_root):
                self.workspace_root = workspace_root

            def run(self, **kwargs):
                on_progress = kwargs.get("on_progress")
                if callable(on_progress):
                    on_progress(5, "Preparing...")
                    on_progress(50, "Encoding...")
                    on_progress(100, "Export completed.")
                return kwargs.get("output_path")

        def fake_mix(job, *, on_progress=None, is_cancelled=None):
            if callable(on_progress):
                on_progress(0)
                on_progress(50)
                on_progress(100)
            return "mixed.wav"

        with tempfile.TemporaryDirectory() as workspace_root:
            worker = FinalExportWorker(
                workspace_root=workspace_root,
                video_path="source.mp4",
                output_path="output.mp4",
                mode="both",
                project_state_path="project.json",
                audio_mix_job={"kind": "mix", "tracks": []},
            )
            worker.progress.connect(lambda pct, msg: progress.append(int(pct)))
            worker.finished.connect(lambda output, error: finished.append((output, error)))
            with patch("ui.controllers.preview_controller.run_export_audio_mix_job", side_effect=fake_mix), \
                 patch("workflows.export_workflow.ExportWorkflow", FakeWorkflow), \
                 patch("runtime_profile.is_remote_profile", return_value=False), \
                 redirect_stdout(io.StringIO()):
                worker.run()

        self.assertTrue(progress, progress)
        self.assertTrue(
            all(later >= earlier for earlier, later in zip(progress, progress[1:])),
            progress,
        )
        self.assertNotIn(0, progress)
        reached_mix_ceiling = False
        for pct in progress:
            if pct >= 10:
                reached_mix_ceiling = True
            if reached_mix_ceiling:
                self.assertGreaterEqual(pct, 10, progress)
        self.assertEqual(progress[-1], 100)
        self.assertTrue(worker.state_persisted_by_worker)
        self.assertEqual(finished, [("output.mp4", "")])
        del app

    def test_on_export_finished_skips_redundant_persistence_when_worker_saved_state(self):
        from app.core.state.project_state import ProjectState
        from ui.controllers.preview_controller import PreviewController

        with tempfile.TemporaryDirectory() as folder:
            output = os.path.join(folder, "final.mp4")
            with open(output, "wb") as handle:
                handle.write(b"video")
            state = ProjectState(
                project_id="proj",
                project_root=folder,
                input_video="source.mp4",
            )
            state.set_artifact("final_video", "old.mp4")
            state.set_step_status("export", "running")
            gui = MagicMock()
            gui.processed_artifacts = {}
            gui.current_project_state = state
            gui.export_thread = MagicMock(state_persisted_by_worker=True, was_canceled=False)
            gui.project_service = MagicMock()
            gui._export_cancel_requested = False
            gui.output_mode_combo = MagicMock()
            gui._normalize_local_file_path.side_effect = lambda value: value
            controller = PreviewController(gui)

            controller.on_export_finished(output, "")

        gui.update_project_artifact.assert_not_called()
        gui.update_project_step.assert_not_called()
        gui.project_service.save_project.assert_not_called()
        self.assertEqual(state.artifacts["final_video"], output)
        self.assertEqual(state.steps["export"], "done")
        self.assertEqual(gui.processed_artifacts["final_video"], output)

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

    def test_embed_ass_subtitles_faststart_is_opt_in(self):
        captured_cmds = []

        def fake_run(command, **kwargs):
            captured_cmds.append(list(command))
            return MagicMock(stderr="", returncode=0)

        with tempfile.TemporaryDirectory(dir=ROOT / "temp") as tmp:
            ass_path = os.path.join(tmp, "sub.ass")
            logo_path = os.path.join(tmp, "logo.png")
            for path in (ass_path, logo_path):
                with open(path, "wb") as handle:
                    handle.write(b"fake")
            logo_layer = {"source": logo_path, "x": 0, "y": 0, "opacity": 1.0, "rotation": 0}
            with patch.dict(os.environ, {"CAPCAP_EXPORT_FASTSTART": ""}, clear=False), \
                 patch("video_processor._run_ffmpeg_command_with_progress", side_effect=fake_run), \
                 patch("video_processor.get_video_duration", return_value=10.0), \
                 patch("video_processor.get_video_dimensions", return_value=(1920, 1080)), \
                 patch("video_processor._has_audio_stream", return_value=True):
                for label, extra in (
                    ("simple", {}),
                    ("logo", {"logo_layers": [logo_layer]}),
                ):
                    with self.subTest(branch=label):
                        captured_cmds.clear()
                        video_processor.embed_ass_subtitles(
                            video_path="D:/output/rendered.mp4",
                            ass_path=ass_path,
                            output_path="out.mp4",
                            **extra,
                        )
                        self.assertNotIn("-movflags", captured_cmds[-1])
                        self.assertNotIn("+faststart", captured_cmds[-1])

                        with patch.dict(os.environ, {"CAPCAP_EXPORT_FASTSTART": "1"}):
                            video_processor.embed_ass_subtitles(
                                video_path="D:/output/rendered.mp4",
                                ass_path=ass_path,
                                output_path="out.mp4",
                                **extra,
                            )
                        self.assertIn("-movflags", captured_cmds[-1])
                        self.assertIn("+faststart", captured_cmds[-1])

    def test_embed_ass_subtitles_inline_lufs_and_pip_audio_filtergraph(self):
        captured_cmds = []

        def fake_run(command, **kwargs):
            captured_cmds.append(list(command))
            return MagicMock(stderr="", returncode=0)

        with tempfile.TemporaryDirectory(dir=ROOT / "temp") as tmp:
            ass_path = os.path.join(tmp, "sub.ass")
            pip_source = os.path.join(tmp, "pip.mp4")
            for path in (ass_path, pip_source):
                with open(path, "wb") as handle:
                    handle.write(b"fake")
            pip_layer = {
                "id": "pip_1",
                "source": pip_source,
                "start": 0.0,
                "end": 2.0,
                "source_start": 0.0,
                "x": 0.1,
                "y": 0.1,
                "scale_x": 0.4,
                "scale_y": 0.4,
                "normalized": True,
                "opacity": 1.0,
                "chroma_key": {"enabled": False},
                "volume": 1.0,
                "muted": False,
            }
            with patch("video_processor._run_ffmpeg_command_with_progress", side_effect=fake_run), \
                 patch("video_processor.get_video_duration", return_value=10.0), \
                 patch("video_processor.get_video_dimensions", return_value=(1920, 1080)), \
                 patch("video_processor._has_audio_stream", return_value=True), \
                 patch("app.services.pip_and_transitions._has_audio_stream", return_value=True):
                video_processor.embed_ass_subtitles(
                    video_path="D:/output/rendered.mp4",
                    ass_path=ass_path,
                    output_path="out.mp4",
                    target_lufs="-14",
                )
                cmd = captured_cmds[-1]
                self.assertIn("-af", cmd)
                af_value = cmd[cmd.index("-af") + 1]
                self.assertTrue(af_value.startswith("loudnorm="), af_value)
                self.assertNotEqual(cmd[cmd.index("-c:a") + 1], "copy")

                video_processor.embed_ass_subtitles(
                    video_path="D:/output/rendered.mp4",
                    ass_path=ass_path,
                    output_path="out.mp4",
                    pip_layers=[pip_layer],
                    target_lufs="-14",
                )
                cmd_pip = captured_cmds[-1]
                self.assertNotIn("-af", cmd_pip)
                filter_complex = cmd_pip[cmd_pip.index("-filter_complex") + 1]
                self.assertIn("loudnorm=", filter_complex)
                self.assertIn("[pip_aout]", filter_complex)
                self.assertIn("[aout_filtered]", filter_complex)
                map_values = [cmd_pip[i + 1] for i, token in enumerate(cmd_pip) if token == "-map"]
                self.assertIn("[aout_filtered]", map_values)
                self.assertNotEqual(cmd_pip[cmd_pip.index("-c:a") + 1], "copy")

    def test_export_workflow_passes_target_lufs_inline_without_post_normalization(self):
        with tempfile.TemporaryDirectory(dir=ROOT / "temp") as tmp:
            workflow = ExportWorkflow(tmp)
            workflow.engine_runtime = MagicMock()
            workflow.engine_runtime.get_video_dimensions.return_value = (1920, 1080)
            workflow._ensure_subtitle_ass = MagicMock(return_value="sample.ass")
            workflow._extract_overlay_layers = MagicMock(return_value=([], [], [], []))
            workflow._build_text_layer_images = MagicMock(return_value=[])
            workflow._export_subtitle_video = MagicMock(return_value=True)
            service = workflow.project_service
            state = service.ensure_project("source.mp4")
            state.set_setting("export_target_lufs", "-14")
            path = service.save_project(state)
            output = os.path.join(tmp, "final.mp4")
            with patch("app.audio_output.normalize_video_audio_lufs") as normalize_mock, \
                 patch("workflows.export_workflow._release_gpu_models_for_export"):
                workflow.run(
                    video_path="source.mp4",
                    output_path=output,
                    mode="both",
                    project_state_path=path,
                )
            normalize_mock.assert_not_called()
            kwargs = workflow._export_subtitle_video.call_args.kwargs
            self.assertEqual(kwargs.get("target_lufs"), "-14")


class TestPreExportPersistencePerformance(unittest.TestCase):
    def setUp(self):
        from services.project_service import ProjectService

        ProjectService._ARTIFACT_WRITE_CACHE.clear()
        self.addCleanup(ProjectService._ARTIFACT_WRITE_CACHE.clear)

    def test_ensure_project_unchanged_skips_save_project(self):
        from services.project_service import ProjectService

        with tempfile.TemporaryDirectory() as folder:
            video = Path(folder) / "video.mp4"
            video.write_bytes(b"video")
            service = ProjectService(folder)
            service.ensure_project(str(video))
            with patch.object(service, "save_project") as save_mock:
                again = service.ensure_project(str(video))
            save_mock.assert_not_called()
            self.assertEqual(again.input_video, str(video))

    def test_save_segment_artifact_compact_deduplicated_and_rewrites_on_change_or_delete(self):
        from services.project_service import ProjectService

        with tempfile.TemporaryDirectory() as folder:
            video = Path(folder) / "video.mp4"
            video.write_bytes(b"video")
            service = ProjectService(folder)
            state = service.ensure_project(str(video))
            ProjectService._ARTIFACT_WRITE_CACHE.clear()
            segments = [{"start": 0.0, "end": 1.0, "text": "hello"}]

            with patch.object(
                ProjectService,
                "_write_json_atomically",
                side_effect=ProjectService._write_json_atomically,
            ) as write_mock:
                first = service.save_segment_artifact(
                    state, "transcript_segments", "analysis/segments.json", segments, save=False
                )
                self.assertEqual(write_mock.call_count, 1)
                self.assertTrue(write_mock.call_args.kwargs.get("compact"))
                raw = Path(first).read_text(encoding="utf-8")
                self.assertNotIn("\n", raw)
                from core.models import coerce_segments

                self.assertEqual(
                    json.loads(raw),
                    [segment.to_dict() for segment in coerce_segments(segments)],
                )

                write_mock.reset_mock()
                service.save_segment_artifact(
                    state, "transcript_segments", "analysis/segments.json", segments, save=False
                )
                write_mock.assert_not_called()

                changed = [{"start": 0.0, "end": 1.0, "text": "changed"}]
                service.save_segment_artifact(
                    state, "transcript_segments", "analysis/segments.json", changed, save=False
                )
                self.assertEqual(write_mock.call_count, 1)

                write_mock.reset_mock()
                os.remove(first)
                service.save_segment_artifact(
                    state, "transcript_segments", "analysis/segments.json", changed, save=False
                )
                self.assertEqual(write_mock.call_count, 1)

    def test_gui_project_bridge_persist_helpers_save_project_at_most_once(self):
        from services.project_service import ProjectService
        from services.gui_project_bridge import GUIProjectBridge

        with tempfile.TemporaryDirectory() as folder:
            video = Path(folder) / "video.mp4"
            video.write_bytes(b"video")
            service = ProjectService(folder)
            bridge = GUIProjectBridge(service)
            state = service.ensure_project(str(video))

            with patch.object(service, "save_project") as save_mock:
                models = bridge.persist_transcription(
                    state,
                    [{"start": 0.0, "end": 1.0, "text": "hello", "original_text": "hello"}],
                    os.path.join(folder, "original.srt"),
                )
            self.assertEqual(save_mock.call_count, 1)

            with patch.object(service, "save_project") as save_mock:
                bridge.persist_translation(
                    state,
                    models,
                    [{"start": 0.0, "end": 1.0, "text": "xin chào"}],
                    os.path.join(folder, "translated.srt"),
                )
            self.assertLessEqual(save_mock.call_count, 1)

    def test_preview_controller_probe_caches_ffprobe_results(self):
        from unittest.mock import MagicMock
        import ui.controllers.preview_controller as preview_module
        from ui.controllers.preview_controller import PreviewController

        preview_module._SOURCE_FPS_CACHE.clear()
        preview_module._HAS_AUDIO_STREAM_CACHE.clear()
        self.addCleanup(preview_module._SOURCE_FPS_CACHE.clear)
        self.addCleanup(preview_module._HAS_AUDIO_STREAM_CACHE.clear)

        with tempfile.TemporaryDirectory() as folder:
            folder_path = Path(folder)
            video = folder_path / "input.mp4"
            video.write_bytes(b"video")
            ffprobe = folder_path / "ffprobe.exe"
            ffprobe.write_bytes(b"probe")

            def fake_run(command, **kwargs):
                result = MagicMock()
                if "stream=r_frame_rate" in command:
                    result.stdout = "30000/1001\n"
                else:
                    result.stdout = ""
                return result

            gui = MagicMock()
            gui.last_extracted_audio = ""
            controller = PreviewController(gui)
            with patch.object(preview_module, "bin_path", return_value=str(ffprobe)), \
                    patch.object(preview_module, "shutil") as shutil_mock, \
                    patch.object(preview_module.subprocess, "run", side_effect=fake_run) as run_mock:
                shutil_mock.which.return_value = None
                self.assertEqual(controller._probe_source_fps(str(video)), "29.97")
                self.assertEqual(run_mock.call_count, 1)
                self.assertEqual(controller._probe_source_fps(str(video)), "29.97")
                self.assertEqual(run_mock.call_count, 1)

                self.assertFalse(controller._video_has_audio_stream(str(video)))
                self.assertEqual(run_mock.call_count, 2)
                self.assertFalse(controller._video_has_audio_stream(str(video)))
                self.assertEqual(run_mock.call_count, 2)

                # Size and mtime change invalidate both caches.
                video.write_bytes(b"different length video payload")
                stat = video.stat()
                os.utime(video, ns=(stat.st_atime_ns, stat.st_mtime_ns + 10_000_000_000))
                controller._probe_source_fps(str(video))
                self.assertEqual(run_mock.call_count, 3)
                controller._video_has_audio_stream(str(video))
                self.assertEqual(run_mock.call_count, 4)

    def test_export_final_video_saves_once_before_worker_and_zero_when_canceled(self):
        from types import SimpleNamespace
        from unittest.mock import MagicMock
        import ui.controllers.preview_controller as preview_module
        from ui.controllers.preview_controller import PreviewController
        from core.state import ProjectState

        def make_gui(folder: Path, video: Path, state):
            gui = MagicMock()
            gui.workspace_root = str(folder)
            gui.export_thread = None
            gui.export_progress_dialog = None
            gui._export_cancel_button = None
            gui.sequence_controller = None
            gui.subtitle_presentation_controller = None
            gui.current_project_state = state
            gui.project_service = MagicMock()
            gui.project_service.project_file.return_value = str(folder / "project.json")
            gui.timeline = SimpleNamespace(source_tracks_edited=False, _timeline=None, duration=1000)
            gui.source_edits = None
            gui.video_time_warps = []
            gui.current_segments = []
            gui.current_translated_segments = []
            gui.processed_artifacts = {}
            gui.last_translated_srt_path = ""
            gui.live_preview_ass_path = ""
            gui.last_voice_vi_path = ""
            gui.last_mixed_vi_path = ""
            gui.last_extracted_audio = ""
            gui.translated_text.toPlainText.return_value = ""
            gui.video_path_edit.text.return_value = str(video)
            gui.final_output_folder_edit.text.return_value = str(folder / "out")
            gui.get_output_mode_key.return_value = "subtitle"
            gui.get_output_quality_key.return_value = "source"
            gui.get_output_fps_key.return_value = "source"
            gui.get_output_ratio_key.return_value = "source"
            gui.get_output_scale_mode_key.return_value = "fit"
            gui.get_output_fill_focus.return_value = (0.5, 0.5)
            gui.get_target_language_code.return_value = "vi"
            gui.get_audio_handling_mode.return_value = "fast"
            gui.get_export_audio_quality.return_value = "economy"
            gui.get_video_filter_state.return_value = {}
            gui.has_active_video_filters.return_value = False
            gui.get_active_segments.return_value = []
            gui.using_existing_audio_source.return_value = False
            gui.resolve_selected_audio_path.return_value = ""
            gui._resolve_preview_voice_only_audio_path.return_value = ""
            gui._music_audio_tracks.return_value = []
            gui._tts_audio_track_state.return_value = {"volume": 100.0, "muted": False}
            gui._get_audio_track_volume.return_value = 100.0
            gui._is_audio_track_muted.return_value = False
            gui.audio_a1_volume_slider.value.return_value = 100
            gui._percent_to_db.side_effect = lambda pct: 0.0
            gui._audio_total_duration_ms.return_value = 1000
            gui.media_player.position.return_value = 0
            gui.media_player.timeline_position_ms.return_value = 0
            gui.media_player.duration.return_value = 1000
            gui.get_subtitle_export_style.return_value = {"subtitle_presentation": {"mode": "none"}}
            gui.get_project_temp_dir.side_effect = lambda name: str(folder / "temp" / name)
            return gui

        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            video = folder / "input.mp4"
            video.write_bytes(b"video")
            out_path = str(folder / "out" / "final.mp4")
            state = ProjectState(project_id="proj", project_root=str(folder), input_video=str(video))
            state.set_setting("strip_source_metadata", False)

            # Accept path: a single save_project persists settings and running step.
            gui = make_gui(folder, video, state)
            controller = PreviewController(gui)

            def persist_timeline():
                gui.project_service.save_project(gui.current_project_state)

            gui.persist_current_timeline_project_data.side_effect = persist_timeline

            def confirm_with_strip(**_kwargs):
                state.set_setting("strip_source_metadata", True)
                return ("medium", True)

            with patch.object(controller, "_confirm_export_summary", side_effect=confirm_with_strip), \
                    patch("ui.controllers.preview_controller.QFileDialog.getSaveFileName", return_value=(out_path, "")), \
                    patch("ui.controllers.preview_controller.estimate_export_disk_requirements", None), \
                    patch("ui.controllers.preview_controller.FinalExportWorker") as worker_cls:
                controller.export_final_video()

            self.assertLessEqual(gui.project_service.save_project.call_count, 1)
            self.assertEqual(gui.project_service.save_project.call_count, 1)
            saved_state = gui.project_service.save_project.call_args.args[0]
            self.assertTrue(saved_state.settings["strip_source_metadata"])
            self.assertEqual(saved_state.steps["export"], "running")
            gui.update_project_step.assert_not_called()
            worker_cls.assert_called_once()

            # Canceled Save File dialog: zero save_project calls and no worker.
            state2 = ProjectState(project_id="proj2", project_root=str(folder), input_video=str(video))
            state2.set_setting("strip_source_metadata", False)
            gui2 = make_gui(folder, video, state2)
            controller2 = PreviewController(gui2)
            with patch.object(controller2, "_confirm_export_summary") as confirm_mock, \
                    patch("ui.controllers.preview_controller.QFileDialog.getSaveFileName", return_value=("", "")), \
                    patch("ui.controllers.preview_controller.FinalExportWorker") as worker_cls:
                controller2.export_final_video()

            confirm_mock.assert_not_called()
            gui2.project_service.save_project.assert_not_called()
            gui2.persist_current_timeline_project_data.assert_not_called()
            worker_cls.assert_not_called()


if __name__ == "__main__":
    unittest.main()
