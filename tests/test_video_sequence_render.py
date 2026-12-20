import json
import subprocess
import sys
import tempfile
from threading import Event
import unittest
import numpy as np
from unittest.mock import patch
from fractions import Fraction
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for path in (ROOT, ROOT / "app", ROOT / "ui"):
    sys.path.insert(0, str(path))

from app.services.video_sequence_render import render_sequence
from runtime_paths import subprocess_text_kwargs

FFMPEG = ROOT / "bin" / "ffmpeg" / "ffmpeg.exe"
FFPROBE = FFMPEG.with_name("ffprobe.exe")
FPS = 24


@unittest.skipUnless(FFMPEG.is_file() and FFPROBE.is_file(), "Bundled FFmpeg integration")
class TestVideoSequenceRender(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.work = tempfile.TemporaryDirectory(dir=ROOT / "temp")
        cls.folder = Path(cls.work.name).resolve()
        assert cls.folder.is_relative_to(ROOT / "temp")
        cls.intro = cls.make_clip("intro.mp4", 160, 120, 12, 1.0)
        cls.main = cls.make_clip("main.mp4", 320, 180, FPS, 2.0, audio_rate=44100)
        cls.outro = cls.make_clip("outro.mp4", 240, 180, 30, 1.0)
        cls.short_main = cls.make_clip("short-main.mp4", 320, 180, FPS, 0.5, audio_rate=44100)

    @classmethod
    def tearDownClass(cls):
        assert cls.folder.is_relative_to(ROOT / "temp")
        cls.work.cleanup()

    @classmethod
    def make_clip(cls, name, width, height, rate, seconds, audio_rate=None):
        command = [str(FFMPEG), "-hide_banner", "-loglevel", "error", "-y",
                   "-f", "lavfi", "-i", f"testsrc2=size={width}x{height}:rate={rate}"]
        if audio_rate:
            command += ["-f", "lavfi", "-i", f"sine=frequency=440:sample_rate={audio_rate}"]
        command += ["-t", str(seconds), "-map", "0:v", "-c:v", "libx264", "-preset", "ultrafast",
                    "-pix_fmt", "yuv420p"]
        if audio_rate:
            command += ["-map", "1:a", "-c:a", "aac", "-b:a", "64k", "-ac", "2"]
        subprocess.run(command + [str(cls.folder / name)], check=True, capture_output=True,
                       timeout=30, **subprocess_text_kwargs())
        return cls.folder / name

    def probe(self, path):
        result = subprocess.run(
            [str(FFPROBE), "-v", "error", "-show_entries",
             "stream=codec_type,width,height,r_frame_rate:format=duration", "-of", "json", str(path)],
            check=True, capture_output=True, **subprocess_text_kwargs(),
        )
        data = json.loads(result.stdout)
        video = next(stream for stream in data["streams"] if stream["codec_type"] == "video")
        return {
            "size": (int(video["width"]), int(video["height"])),
            "fps": Fraction(video["r_frame_rate"]),
            "duration": float(data["format"]["duration"]),
            "audio": any(stream["codec_type"] == "audio" for stream in data["streams"]),
        }

    def assert_render(self, output, seconds):
        info = self.probe(output)
        self.assertEqual(info["size"], (320, 180))
        self.assertEqual(info["fps"], FPS)
        self.assertTrue(info["audio"])
        self.assertAlmostEqual(info["duration"], seconds, delta=1 / FPS)
        return info

    def test_straight_cuts_normalize_mixed_fps_sizes_and_silent_clips(self):
        output = self.folder / "cuts.mp4"
        render_sequence(str(self.main), str(output), [
            dict(role="intro", path=str(self.intro)),
            dict(role="main", transition=dict(effect="none")),
            dict(role="outro", path=str(self.outro)),
        ])
        self.assert_render(output, 4.0)

    def test_failure_preserves_existing_output(self):
        output = self.folder / "previous.mp4"
        output.write_bytes(b"previous")
        parts = [dict(role="intro", path=str(self.intro)), dict(role="main")]
        with patch("app.services.video_sequence_render._run_ffmpeg_command_with_progress",
                   side_effect=InterruptedError), self.assertRaises(InterruptedError):
            render_sequence(self.main, output, parts)
        self.assertEqual(output.read_bytes(), b"previous")
        self.assertFalse(list(self.folder.glob("capcap-join-*")))
        parts[0]["path"] = str(self.folder / "missing.mp4")
        with self.assertRaises(FileNotFoundError):
            render_sequence(self.main, output, parts)
        self.assertEqual(output.read_bytes(), b"previous")

    def test_preview_seeks_near_boundary_and_audio_can_cut(self):
        main = self.make_clip("long.mp4", 320, 180, FPS, 6, audio_rate=44100)
        parts = [dict(role="main", transition=dict(effect="fadeblack", duration=.5, crossfade=False)),
                 dict(role="outro", path=str(self.outro))]
        output = self.folder / "tail.mp4"
        timing = render_sequence(main, output, parts, boundary=0)
        self.assertEqual(timing.total_frames, 54)
        self.assert_render(output, 54 / FPS)

    def test_xfade_transitions_subtract_overlap_in_frames(self):
        output = self.folder / "xfade.mp4"
        render_sequence(str(self.main), str(output), [
            dict(role="intro", path=str(self.intro), transition=dict(effect="fade", duration=0.4)),
            dict(role="main", transition=dict(effect="dissolve", duration=0.5)),
            dict(role="outro", path=str(self.outro)),
        ])
        self.assert_render(output, 74 / FPS)

    def test_short_middle_clip_caps_both_transitions(self):
        output = self.folder / "short.mp4"
        render_sequence(str(self.short_main), str(output), [
            dict(role="intro", path=str(self.intro), transition=dict(effect="fade", duration=0.5)),
            dict(role="main", transition=dict(effect="fade", duration=0.5)),
            dict(role="outro", path=str(self.outro)),
        ])
        self.assert_render(output, 49 / FPS)

    def test_cover_and_trim_with_vertical_canvas(self):
        image = self.folder / "cover.png"
        subprocess.run([str(FFMPEG), "-v", "error", "-i", str(self.intro), "-frames:v", "1",
                        str(image)], check=True)
        output = self.folder / "vertical.mp4"
        parts = [dict(role="cover", kind="image", duration=.5, path=image, scale="fill"),
                 dict(role="intro", path=self.main, start=.25, end=1, volume=.5)]
        render_sequence(self.main, output, parts, canvas=(180, 320), preview=True)
        info = self.probe(output)
        self.assertEqual(info["size"], (180, 320))
        self.assertAlmostEqual(info["duration"], 1.25, delta=1 / FPS)
        audio = self.samples(output)
        self.assertLess(abs(audio[:22000]).max(), .001)
        self.assertGreater(abs(audio[26000:]).max(), .01)

    @staticmethod
    def samples(output):
        data = subprocess.check_output([str(FFMPEG), "-v", "error", "-i", str(output),
                                        "-ac", "1", "-ar", "48000", "-f", "f32le", "-"])
        return np.frombuffer(data, dtype="<f4")

    def test_trailer_seeks_picture_dub_and_captions_in_source_time(self):
        source = self.folder / "source.mp4"
        dub = self.folder / "dub.wav"
        subs = self.folder / "test's subtitles.srt"
        subs.write_text("1\n00:00:01,000 --> 00:00:02,000\nTRAILER ONLY\n", encoding="utf-8")
        colors = "".join(f"color={c}:s=320x180:r=24:d=1[v{i}];" for i, c in enumerate(("black", "red", "green")))
        tones = "".join(f"sine=f={f}:d=1[a{i}];" for i, f in enumerate((300, 500, 700)))
        for path, graph in [(source, colors + "[v0][v1][v2]concat=n=3:v=1:a=0"),
                            (dub, tones + "[a0][a1][a2]concat=n=3:v=0:a=1")]:
            subprocess.run([str(FFMPEG), "-v", "error", "-f", "lavfi", "-i", graph, str(path)], check=True)
        scenes = [dict(start=t, end=t + .5) for t in (2.25, .25, 1.25)]
        scenes[0]["transition"] = dict(effect="fade", duration=.125)
        trailer = dict(role="trailer", scenes=scenes, audio="dub", subtitles=True,
                       transition=dict(effect="fade", duration=.25))
        output = self.folder / "trailer.mp4"
        opts = dict(source_path=source, dub_path=dub, subtitle_path=subs)
        parts = [trailer, dict(role="main")]
        timing = render_sequence(self.main, output, parts, **opts)
        self.assertEqual(timing.overlaps, (3, 0, 6))
        self.assert_render(output, 3.125)
        audio = self.samples(output)
        frames = subprocess.check_output([str(FFMPEG), "-v", "error", "-i", str(output),
                                          "-pix_fmt", "rgb24", "-f", "rawvideo", "-"])
        frames = np.frombuffer(frames, dtype=np.uint8).reshape(-1, 180, 320, 3)
        for frame, tone, rgb in [(5, 700, (0, 128, 0)), (15, 300, (0, 0, 0)), (24, 500, (255, 0, 0))]:
            np.testing.assert_allclose(frames[frame, 5, 5], rgb, atol=8)
            white = (frames[frame].min(axis=2) > 180).sum()
            self.assertEqual(white > 10, frame == 24)
            sample = audio[frame * 2000:frame * 2000 + 4800]
            self.assertEqual(np.abs(np.fft.rfft(sample)).argmax() * 10, tone)
        self.assertEqual(render_sequence(self.main, output, parts, boundary=0, **opts).overlaps, (6,))
        self.assertEqual(render_sequence(self.main, output, [trailer], scene_boundary=0, **opts).overlaps, (3,))

    def test_missing_trailer_assets_and_cancel_preserve_output(self):
        output = self.folder / "protected.mp4"
        output.write_bytes(b"original")
        trailer = dict(role="trailer", scenes=[dict(start=.5, end=1)])
        for opts in [dict(audio="dub"), dict(subtitles=True)]:
            with self.assertRaises(FileNotFoundError):
                render_sequence(self.main, output, [dict(trailer, **opts)])
        with self.assertRaises(InterruptedError):
            render_sequence(self.main, output, [trailer], is_canceled=lambda: True)
        canceled = Event()
        with self.assertRaises(InterruptedError):
            render_sequence(self.main, output, [trailer], is_canceled=canceled.is_set,
                            on_progress=lambda *_: canceled.set())
        self.assertEqual(output.read_bytes(), b"original")
        self.assertFalse(list(self.folder.glob("capcap-join-*")))

    def test_fit_voice_scene_clock_is_shared_by_dub_subtitles_and_preview(self):
        subs = self.folder / "warped.srt"
        subs.write_text("1\n00:00:01,500 --> 00:00:02,000\nCAPTION\n", encoding="utf-8")
        warps = [dict(type="slow", media_start=0, media_end=.5, duration=.5),
                 dict(type="freeze", time=.75, duration=.25)]
        scenes = [dict(start=.5, end=1.25), dict(start=0, end=.5)]
        trailer = dict(role="trailer", scenes=scenes, subtitles=True)
        output = self.folder / "warped.mp4"
        for audio in ("original", "dub"):
            with self.subTest(audio=audio):
                render_sequence(self.main, output, [dict(trailer, audio=audio)], scene_boundary=0,
                                subtitle_path=subs, video_time_warps=warps, dub_path=self.main)
                self.assert_render(output, 2)
                samples = self.samples(output)
                # A held frame inserts silence into the raw track only.
                self.assertEqual(abs(samples[15000:21000]).max() < .002, audio == "original")
                self.assertGreater(abs(samples[27000:35000]).max(), .02)
        render_sequence(self.main, output, [dict(trailer, subtitles=False)], video_time_warps=warps)
        self.assert_render(output, 1.25)

    def test_full_preview_without_subtitles_leaves_project_untouched(self):
        from app.workflows.export_workflow import ExportWorkflow
        workflow = ExportWorkflow(str(self.folder))
        service = workflow.project_service
        state = service.ensure_project(str(self.main))
        state.set_setting("video_sequence", dict(trailer=dict(enabled=True, scenes=[
            dict(start=1.25, end=1.75), dict(start=0, end=.5)])))
        path = Path(service.save_project(state))
        original = path.read_bytes()
        output = self.folder / "full-preview.mp4"
        with patch("services.usage_telemetry.record_usage") as usage:
            workflow.run(video_path=str(self.main), output_path=str(output), mode="subtitle",
                         project_state_path=str(path), preview_only=True, project_temp_dir=str(self.folder))
            usage.assert_not_called()
        self.assert_render(output, 3)
        self.assertEqual(path.read_bytes(), original)
        self.assertFalse(list(self.folder.glob("capcap-main-*")))

    def test_full_export_plain_sequence_without_subtitles(self):
        from app.workflows.export_workflow import ExportWorkflow
        for mode, audio in (("subtitle", ""), ("both", str(self.main))):
            with self.subTest(mode=mode):
                workflow = ExportWorkflow(str(self.folder))
                service = workflow.project_service
                state = service.ensure_project(str(self.main))
                state.set_setting("video_sequence", dict(
                    intro=dict(enabled=True, path=str(self.intro),
                               transition=dict(effect="fade", duration=0.25))))
                path = Path(service.save_project(state))
                output = self.folder / f"plain-export-{mode}.mp4"
                with patch("app.workflows.export_workflow._release_gpu_models_for_export"), \
                        patch("services.usage_telemetry.record_usage"):
                    result = workflow.run(video_path=str(self.main), output_path=str(output), mode=mode,
                                          audio_path=audio, project_state_path=str(path),
                                          project_temp_dir=str(self.folder))
                self.assertEqual(result, str(output))
                self.assert_render(output, 3.0 - 0.25)
                restored = service.load_project(str(path))
                self.assertEqual(restored.steps["export"], "done")
                self.assertEqual(restored.artifacts["final_video"], str(output))
                self.assertFalse(list(self.folder.glob("capcap-main-*")))

    def test_cancel_after_main_render_preserves_previous_export_and_project(self):
        from app.workflows.export_workflow import ExportWorkflow
        workflow = ExportWorkflow(str(self.folder))
        service = workflow.project_service
        state = service.ensure_project(str(self.short_main))
        state.set_setting("video_sequence", dict(intro=dict(enabled=True, path=str(self.intro))))
        output = self.folder / "previous-export.mp4"
        output.write_bytes(b"previous")
        state.set_step_status("export", "done")
        state.set_artifact("final_video", str(output))
        path = service.save_project(state)
        cancel = Event()

        def progress(pct, _msg):
            if pct >= 72:
                cancel.set()

        with patch("app.workflows.export_workflow._release_gpu_models_for_export"), self.assertRaises(InterruptedError):
            workflow.run(video_path=str(self.short_main), output_path=str(output), mode="subtitle",
                         project_state_path=path, project_temp_dir=str(self.folder),
                         on_progress=progress, is_canceled=cancel.is_set)
        restored = service.load_project(path)
        self.assertEqual(restored.steps["export"], "done")
        self.assertEqual(restored.settings["video_sequence"], state.settings["video_sequence"])
        self.assertEqual(restored.artifacts["final_video"], str(output))
        self.assertEqual(output.read_bytes(), b"previous")
        self.assertFalse(list(self.folder.glob("capcap-main-*")))

    def test_added_clips_preview_renders_only_extras_as_straight_cut_and_single(self):
        def color_clip(name, color, frequency):
            path = self.folder / name
            subprocess.run([
                str(FFMPEG), "-hide_banner", "-loglevel", "error", "-y",
                "-f", "lavfi", "-i", f"color=c={color}:s=320x180:r={FPS}:d=1",
                "-f", "lavfi", "-i", f"sine=frequency={frequency}:sample_rate=44100:d=1",
                "-map", "0:v", "-map", "1:a", "-c:v", "libx264", "-preset", "ultrafast",
                "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "64k", "-ac", "2", str(path),
            ], check=True, capture_output=True, timeout=30, **subprocess_text_kwargs())
            return path

        main = color_clip("preview-main-red.mp4", "red", 440)
        intro = color_clip("preview-intro-green.mp4", "green", 330)
        outro = color_clip("preview-outro-blue.mp4", "blue", 550)

        def frames_of(path):
            data = subprocess.check_output([str(FFMPEG), "-v", "error", "-i", str(path),
                                            "-pix_fmt", "rgb24", "-f", "rawvideo", "-"])
            return np.frombuffer(data, dtype=np.uint8).reshape(-1, 180, 320, 3)

        def assert_color(pixel, dominant):
            others = [pixel[i] for i in range(3) if i != dominant]
            self.assertGreater(int(pixel[dominant]), max(others) + 50)

        output = self.folder / "added-both.mp4"
        timing = render_sequence(str(main), str(output), [
            dict(role="intro", path=str(intro)), dict(role="outro", path=str(outro)),
        ], preview=True)
        self.assertEqual(timing.total_frames, 2 * FPS)
        self.assert_render(output, 2.0)
        frames = frames_of(output)
        assert_color(frames[0, 10, 10], 1)
        assert_color(frames[-1, 10, 10], 2)
        red = (frames[..., 0] > 180) & (frames[..., 1] < 80) & (frames[..., 2] < 80)
        self.assertFalse(red.any())
        audio = self.samples(output)
        for center, tone in ((.5, 330), (1.5, 550)):
            sample = audio[round(center * 48000) - 2400:round(center * 48000) + 2400]
            self.assertAlmostEqual(int(np.abs(np.fft.rfft(sample)).argmax()) * 10, tone, delta=15)

        single = self.folder / "added-single.mp4"
        render_sequence(str(main), str(single), [dict(role="outro", path=str(outro))], preview=True)
        self.assert_render(single, 1.0)
        frames = frames_of(single)
        assert_color(frames[0, 10, 10], 2)
        red = (frames[..., 0] > 180) & (frames[..., 1] < 80) & (frames[..., 2] < 80)
        self.assertFalse(red.any())

    def test_external_trailer_renders_as_plain_video_preview_and_boundary(self):
        from app.video_sequence import KEY, active_parts

        def color_clip(name, color, frequency, seconds):
            path = self.folder / name
            subprocess.run([
                str(FFMPEG), "-hide_banner", "-loglevel", "error", "-y",
                "-f", "lavfi", "-i", f"color=c={color}:s=320x180:r={FPS}:d={seconds}",
                "-f", "lavfi", "-i", f"sine=frequency={frequency}:sample_rate=44100:d={seconds}",
                "-map", "0:v", "-map", "1:a", "-c:v", "libx264", "-preset", "ultrafast",
                "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "64k", "-ac", "2", str(path),
            ], check=True, capture_output=True, timeout=30, **subprocess_text_kwargs())
            return path

        def frames_of(path):
            data = subprocess.check_output([str(FFMPEG), "-v", "error", "-i", str(path),
                                            "-pix_fmt", "rgb24", "-f", "rawvideo", "-"])
            return np.frombuffer(data, dtype=np.uint8).reshape(-1, 180, 320, 3)

        def assert_color(pixel, dominant):
            others = [pixel[i] for i in range(3) if i != dominant]
            self.assertGreater(int(pixel[dominant]), max(others) + 50)

        main = color_clip("ext-main-red.mp4", "red", 440, 2)
        external = color_clip("ext-trailer-green.mp4", "green", 330, 1)
        parts = active_parts({KEY: {"trailer": {
            "enabled": True, "source": "external", "path": str(external),
            "start": .25, "end": .75, "volume": .5, "scale": "fill",
            "scenes": [{"start": 0, "end": 1}], "audio": "dub", "subtitles": True,
            "transition": {"effect": "fade", "duration": .25},
        }}})
        output = self.folder / "external-trailer.mp4"
        timing = render_sequence(str(main), str(output), parts)
        self.assertEqual(timing.overlaps, (6,))
        self.assertEqual(timing.total_frames, 54)
        self.assert_render(output, 54 / FPS)
        frames = frames_of(output)
        assert_color(frames[2, 10, 10], 1)
        assert_color(frames[20, 10, 10], 0)
        white = (frames[..., 0] > 200) & (frames[..., 1] > 200) & (frames[..., 2] > 200)
        self.assertFalse(white.any())
        audio = self.samples(output)
        for center, tone in ((.1, 330), (1.5, 440)):
            sample = audio[round(center * 48000) - 2400:round(center * 48000) + 2400]
            self.assertAlmostEqual(int(np.abs(np.fft.rfft(sample)).argmax()) * 10, tone, delta=15)

        boundary = self.folder / "external-boundary.mp4"
        boundary_timing = render_sequence(str(main), str(boundary), parts, boundary=0)
        self.assertEqual(boundary_timing.overlaps, (6,))
        self.assert_render(boundary, boundary_timing.total_frames / FPS)
        frames = frames_of(boundary)
        assert_color(frames[0, 10, 10], 1)
        assert_color(frames[-1, 10, 10], 0)

    def test_main_trailer_ignores_external_volume_and_scale_settings(self):
        from app.services.video_sequence_render import _compile_parts, _probe
        from app.video_sequence import KEY, active_parts
        main_info = _probe(str(self.main))
        trailer = dict(role="trailer", source="main", path=str(self.outro), start=.5, end=1.5,
                       volume=0, scale="fill", scenes=[dict(start=.5, end=1.5)], audio="original")
        clips, _, _, _ = _compile_parts([trailer, dict(role="main")], str(self.main), main_info,
                                        FPS, None, None, None, None, None, None)
        self.assertEqual(clips[0].volume, 1)
        self.assertFalse(clips[0].fill)
        parts = active_parts({KEY: {"trailer": dict(trailer, enabled=True)}})
        output = self.folder / "main-trailer-defaults.mp4"
        timing = render_sequence(str(self.main), str(output), parts)
        self.assertEqual(timing.total_frames, 3 * FPS)
        self.assert_render(output, 3.0)
        audio = self.samples(output)
        self.assertGreater(abs(audio[20000:30000]).max(), .02)

    def test_full_export_external_trailer_without_scenes_or_dub(self):
        from app.workflows.export_workflow import ExportWorkflow
        external = self.make_clip("external-export.mp4", 240, 180, 25, 1.0)
        workflow = ExportWorkflow(str(self.folder))
        service = workflow.project_service
        state = service.ensure_project(str(self.main))
        state.set_setting("video_sequence", dict(trailer=dict(
            enabled=True, source="external", path=str(external), start=.2, end=.7,
            volume=.5, scale="fill", scenes=[], audio="dub", subtitles=True,
            transition=dict(effect="fade", duration=.25))))
        path = Path(service.save_project(state))
        output = self.folder / "external-export.mp4"
        with patch("app.workflows.export_workflow._release_gpu_models_for_export"), \
                patch("services.usage_telemetry.record_usage"):
            result = workflow.run(video_path=str(self.main), output_path=str(output), mode="subtitle",
                                  project_state_path=str(path), project_temp_dir=str(self.folder))
        self.assertEqual(result, str(output))
        self.assert_render(output, 54 / FPS)
        restored = service.load_project(str(path))
        self.assertEqual(restored.steps["export"], "done")
        trailer = restored.settings["video_sequence"]["trailer"]
        self.assertEqual((trailer["source"], trailer["path"], trailer["start"], trailer["end"]),
                         ("external", str(external), .2, .7))
        self.assertEqual((trailer["volume"], trailer["scale"]), (.5, "fill"))
        self.assertFalse(list(self.folder.glob("capcap-main-*")))

    def test_boundary_previews_one_join_within_three_seconds(self):
        parts = [
            dict(role="intro", path=str(self.intro), transition=dict(effect="fade", duration=0.4)),
            dict(role="main", transition=dict(effect="fade", duration=0.4)),
            dict(role="outro", path=str(self.outro)),
        ]
        full_duration = 76 / FPS
        for boundary in (0, 1):
            with self.subTest(boundary=boundary):
                output = self.folder / f"preview-{boundary}.mp4"
                render_sequence(str(self.main), str(output), parts, boundary=boundary)
                info = self.probe(output)
                self.assertEqual(info["size"], (320, 180))
                self.assertEqual(info["fps"], FPS)
                self.assertTrue(info["audio"])
                self.assertGreater(info["duration"], 1.0)
                self.assertLessEqual(info["duration"], 3.0 + 1 / FPS)
                self.assertLess(info["duration"], full_duration - 1 / FPS)


if __name__ == "__main__":
    unittest.main()
