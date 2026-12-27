"""Phase 2 acceptance gaps: real preview/export joins with main-timeline layers."""
import io
import json
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from fractions import Fraction
from pathlib import Path
from unittest.mock import patch

import numpy as np
import soundfile as sf
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
for path in (ROOT, ROOT / "app", ROOT / "ui"):
    sys.path.insert(0, str(path))

from app.video_sequence import KEY
from app.workflows.export_workflow import ExportWorkflow
from runtime_paths import subprocess_hidden_kwargs, subprocess_text_kwargs

FFMPEG = ROOT / "bin" / "ffmpeg" / "ffmpeg.exe"
FFPROBE = FFMPEG.with_name("ffprobe.exe")
FPS = 24
WIDTH, HEIGHT = 320, 180
INTRO_SECONDS, MAIN_SECONDS, OUTRO_SECONDS = 1.0, 2.0, 1.0
RATE = 48000

# Main-timeline layer windows (seconds relative to the start of main).
LOGO_WINDOW = (0.25, 0.75)
SUBTITLE_WINDOW = (0.40, 0.90)
BLUR_WINDOW = (0.50, 1.00)
BLUR_BOX = (224, 50, 64, 65)  # x, y, w, h in 320x180 canvas
LOGO_BOX = (16, 9, 48, 27)  # x, y, w, h after export extraction
VOICE_SEGMENTS = ((0.0, 0.5, 440), (0.5, 1.0, 880), (1.0, 1.5, 660), (1.5, 2.0, 1000))
COLORS = {
    "intro": (200, 20, 20),
    "main": (20, 32, 200),
    "outro": (20, 180, 40),
}


@unittest.skipUnless(FFMPEG.is_file() and FFPROBE.is_file(), "Bundled FFmpeg/ffprobe integration")
class TestSequencePhase2Acceptance(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.work = tempfile.TemporaryDirectory(dir=ROOT / "temp")
        cls.folder = Path(cls.work.name).resolve()
        assert cls.folder.is_relative_to(ROOT / "temp")
        cls.intro = cls.make_video("intro.mp4", COLORS["intro"], 300, INTRO_SECONDS)
        cls.main = cls.make_main_video()
        cls.outro = cls.make_video("outro.mp4", COLORS["outro"], 700, OUTRO_SECONDS)
        cls.voice = cls.make_voice()
        cls.logo = cls.make_logo()
        cls.srt = cls.folder / "main-cue.srt"
        cls.srt.write_text(
            "1\n00:00:00,400 --> 00:00:00,900\nMAIN CUE\n", encoding="utf-8"
        )

    @classmethod
    def tearDownClass(cls):
        assert cls.folder.is_relative_to(ROOT / "temp")
        cls.work.cleanup()

    @classmethod
    def encode(cls, path, frames, frequency, seconds):
        height, width = frames.shape[1:3]
        command = [
            str(FFMPEG), "-hide_banner", "-loglevel", "error", "-y",
            "-f", "rawvideo", "-pix_fmt", "rgb24",
            "-s", f"{width}x{height}", "-r", str(FPS), "-i", "-",
            "-f", "lavfi", "-i",
            f"sine=frequency={frequency}:sample_rate={RATE}:duration={seconds}",
            "-map", "0:v", "-map", "1:a", "-t", str(seconds),
            "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "96k", "-ac", "2", str(path),
        ]
        subprocess.run(
            command, input=frames.tobytes(), check=True, capture_output=True,
            timeout=60, **subprocess_hidden_kwargs(),
        )
        return path

    @classmethod
    def make_video(cls, name, rgb, frequency, seconds):
        count = round(seconds * FPS)
        frames = np.empty((count, HEIGHT, WIDTH, 3), dtype=np.uint8)
        frames[:] = rgb
        return cls.encode(cls.folder / name, frames, frequency, seconds)

    @classmethod
    def make_main_video(cls):
        count = round(MAIN_SECONDS * FPS)
        frames = np.empty((count, HEIGHT, WIDTH, 3), dtype=np.uint8)
        frames[:] = COLORS["main"]
        x0, y0, w, h = BLUR_BOX
        yy, xx = np.mgrid[y0:y0 + h, x0:x0 + w]
        checker = (((xx - x0) // 8 + (yy - y0) // 8) % 2 == 0)
        patch = np.where(checker[..., None], 235, 15).astype(np.uint8)
        frames[:, y0:y0 + h, x0:x0 + w] = patch
        return cls.encode(cls.folder / "main.mp4", frames, 550, MAIN_SECONDS)

    @classmethod
    def make_voice(cls):
        time = np.arange(int(MAIN_SECONDS * RATE), dtype=np.float32) / RATE
        signal = np.zeros_like(time)
        for start, end, frequency in VOICE_SEGMENTS:
            mask = (time >= start) & (time < end)
            signal[mask] = 0.3 * np.sin(2 * np.pi * frequency * time[mask])
        path = cls.folder / "voice.wav"
        sf.write(path, np.column_stack([signal, signal]), RATE, subtype="PCM_16")
        return path

    @classmethod
    def make_logo(cls):
        path = cls.folder / "logo.png"
        Image.new("RGB", (32, 32), (255, 230, 20)).save(path)
        return path

    def probe(self, path):
        result = subprocess.run(
            [str(FFPROBE), "-v", "error", "-show_entries",
             "stream=codec_type,width,height,r_frame_rate:format=duration",
             "-of", "json", str(path)],
            check=True, capture_output=True, **subprocess_text_kwargs(),
        )
        data = json.loads(result.stdout)
        video = next(s for s in data["streams"] if s["codec_type"] == "video")
        return {
            "width": int(video["width"]),
            "height": int(video["height"]),
            "fps": Fraction(video["r_frame_rate"]),
            "duration": float(data["format"]["duration"]),
            "audio": any(s["codec_type"] == "audio" for s in data["streams"]),
        }

    def frame_times(self, path):
        result = subprocess.run(
            [str(FFPROBE), "-v", "error", "-select_streams", "v:0", "-show_entries",
             "frame=best_effort_timestamp_time", "-of", "default=nw=1:nk=1", str(path)],
            check=True, capture_output=True, **subprocess_text_kwargs(),
        )
        return [float(line.strip()) for line in result.stdout.splitlines() if line.strip()]

    @staticmethod
    def frames(path):
        data = subprocess.check_output(
            [str(FFMPEG), "-v", "error", "-i", str(path),
             "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
            **subprocess_hidden_kwargs(),
        )
        return np.frombuffer(data, dtype=np.uint8).reshape(-1, HEIGHT, WIDTH, 3)

    @staticmethod
    def samples(path):
        data = subprocess.check_output(
            [str(FFMPEG), "-v", "error", "-i", str(path),
             "-ac", "1", "-ar", str(RATE), "-f", "f32le", "-"],
            **subprocess_hidden_kwargs(),
        )
        return np.frombuffer(data, dtype="<f4")

    @staticmethod
    def dominant(samples, seconds, window=0.08):
        center = round(seconds * RATE)
        width = round(window * RATE)
        chunk = samples[max(0, center - width // 2):center + width // 2]
        chunk = chunk * np.hanning(len(chunk))
        spectrum = np.abs(np.fft.rfft(chunk))
        frequencies = np.fft.rfftfreq(len(chunk), 1.0 / RATE)
        mask = frequencies >= 100
        return float(frequencies[mask][np.argmax(spectrum[mask])])

    @staticmethod
    def color_at(frame):
        mean = frame[135:155, 5:25].astype(np.float32).mean(axis=(0, 1))
        return min(COLORS, key=lambda role: np.linalg.norm(mean - np.array(COLORS[role])))

    @staticmethod
    def white_count(frame):
        # Below the checkerboard patch so only subtitle glyphs count as white.
        return int((frame[120:, :, :].min(axis=2) > 210).sum())

    @staticmethod
    def logo_mean(frame):
        x, y, w, h = LOGO_BOX
        return frame[y + 4:y + h - 4, x + 4:x + w - 4].astype(np.float32).mean(axis=(0, 1))

    @staticmethod
    def is_yellow(mean):
        return mean[0] > 170 and mean[1] > 140 and mean[2] < 130

    @staticmethod
    def is_blue(mean):
        return mean[2] > 120 and mean[0] < 110 and mean[1] < 110

    @staticmethod
    def _blur_roi():
        # Match _build_blur_filter_chain (app/video_processor.py): even-clamped
        # ROI dimensions and 16px feathered alphamerge border (since aff8523).
        x, y, w, h = BLUR_BOX
        w = max(2, (w // 2) * 2)
        h = max(2, (h // 2) * 2)
        feather = min(int(min(w, h) // 4), 16)
        return x, y, w, h, feather

    @classmethod
    def blur_core_std(cls, frame):
        x, y, w, h, feather = cls._blur_roi()
        return float(
            frame[y + feather:y + h - feather, x + feather:x + w - feather]
            .astype(np.float32)
            .std()
        )

    @classmethod
    def blur_ring_std(cls, frame):
        x, y, w, h, feather = cls._blur_roi()
        patch = frame[y:y + h, x:x + w].astype(np.float32)
        mask = np.zeros((h, w), dtype=bool)
        mask[4:h - 4, 4:w - 4] = True
        mask[feather:h - feather, feather:w - feather] = False
        return float(patch[mask].std())

    def make_timeline(self, state):
        timeline = {
            "tracks": [
                {
                    "name": "B1 Blur", "type": "blur", "visible": True,
                    "layers": [{
                        "visible": True,
                        "position_x": BLUR_BOX[0] / WIDTH,
                        "position_y": BLUR_BOX[1] / HEIGHT,
                        "width": BLUR_BOX[2] / WIDTH,
                        "height": BLUR_BOX[3] / HEIGHT,
                        "blur_strength": 20.0, "blur_opacity": 1.0,
                        "start": BLUR_WINDOW[0], "end": BLUR_WINDOW[1],
                    }],
                },
                {
                    "name": "L1 Logo", "type": "image", "visible": True,
                    "layers": [{
                        "visible": True, "source": str(self.logo),
                        "transform": {"x": 5.0, "y": 5.0, "scale_x": 0.75, "scale_y": 0.75},
                        "opacity": 1.0,
                        "start": LOGO_WINDOW[0], "end": LOGO_WINDOW[1],
                    }],
                },
            ],
        }
        path = Path(state.project_root) / "analysis" / "timeline_layers.json"
        path.write_text(json.dumps(timeline), encoding="utf-8")
        state.set_artifact("timeline", str(path))

    def sequence_config(self, case):
        config = {"order": ["cover", "trailer", "intro"]}
        if case in ("intro", "both"):
            config["intro"] = {
                "enabled": True, "kind": "video", "path": str(self.intro),
                "start": 0, "end": 0, "volume": 1.0, "scale": "fit",
                "transition": {"effect": "none", "duration": 0.0, "crossfade": False},
            }
        if case in ("outro", "both"):
            config["outro"] = {
                "enabled": True, "kind": "video", "path": str(self.outro),
                "start": 0, "end": 0, "volume": 1.0, "scale": "fit",
            }
        config["main"] = {"transition": {"effect": "none", "duration": 0.0, "crossfade": False}}
        return config

    def assert_tone(self, samples, seconds, expected, label):
        actual = self.dominant(samples, seconds)
        self.assertAlmostEqual(
            actual, expected, delta=25,
            msg=f"{label}: expected ~{expected} Hz at {seconds:.2f}s, got {actual:.1f} Hz",
        )

    def run_case(self, case):
        workspace = self.folder / f"ws_{case}"
        output_dir = self.folder / f"out_{case}"
        temp_dir = self.folder / f"tmp_{case}"
        output_dir.mkdir(parents=True, exist_ok=True)
        temp_dir.mkdir(parents=True, exist_ok=True)
        workflow = ExportWorkflow(str(workspace))
        service = workflow.project_service
        state = service.ensure_project(str(self.main))
        state.set_setting(KEY, self.sequence_config(case))
        state.set_setting("strip_source_metadata", True)
        self.make_timeline(state)
        state_path = Path(service.save_project(state))

        reloaded = service.load_project(str(state_path))
        self.assertEqual(reloaded.settings[KEY], self.sequence_config(case))
        self.assertTrue(Path(reloaded.artifacts["timeline"]).is_file())

        def run(preview, output):
            options = dict(
                video_path=str(self.main), output_path=str(output), mode="both",
                srt_path=str(self.srt), audio_path=str(self.voice),
                subtitle_style={"font_size": 18},
                project_state_path=str(state_path), project_temp_dir=str(temp_dir),
                video_quality="medium", audio_quality="standard",
                strip_source_metadata=True, preview_only=preview,
            )
            with patch("app.workflows.export_workflow._release_gpu_models_for_export"), \
                    patch("services.usage_telemetry.record_usage") as usage, \
                    redirect_stdout(io.StringIO()):
                result = workflow.run(**options)
            self.assertEqual(result, str(output))
            self.assertEqual(usage.called, not preview)
            self.assertTrue(Path(output).is_file())
            return result

        preview_path = output_dir / "preview.mp4"
        export_path = output_dir / "export.mp4"
        run(True, preview_path)
        after_preview = service.load_project(str(state_path))
        self.assertEqual(after_preview.steps["export"], "pending")
        self.assertNotIn("final_video", after_preview.artifacts)

        run(False, export_path)
        after_export = service.load_project(str(state_path))
        self.assertEqual(after_export.steps["export"], "done")
        self.assertEqual(after_export.artifacts["final_video"], str(export_path))
        self.assertFalse(list(temp_dir.glob("capcap-main-*")))
        self.assertFalse(list(output_dir.glob("capcap-join-*")))

        segments = []
        if case in ("intro", "both"):
            segments.append(("intro", INTRO_SECONDS))
        segments.append(("main", MAIN_SECONDS))
        if case in ("outro", "both"):
            segments.append(("outro", OUTRO_SECONDS))
        expected_frames = sum(round(seconds * FPS) for _, seconds in segments)
        expected_seconds = sum(seconds for _, seconds in segments)
        main_start = INTRO_SECONDS if case in ("intro", "both") else 0.0
        main_end = main_start + MAIN_SECONDS

        outputs = {}
        for label, path in (("preview", preview_path), ("export", export_path)):
            info = self.probe(path)
            self.assertEqual((info["width"], info["height"]), (WIDTH, HEIGHT))
            self.assertEqual(info["fps"], Fraction(FPS, 1))
            self.assertTrue(info["audio"])
            self.assertAlmostEqual(info["duration"], expected_seconds, delta=1 / FPS)
            times = self.frame_times(path)
            self.assertEqual(len(times), expected_frames)
            self.assertAlmostEqual(times[0], 0.0, delta=0.003)
            self.assertAlmostEqual(times[-1], (expected_frames - 1) / FPS, delta=0.004)
            for index in (1, expected_frames // 2, expected_frames - 2):
                self.assertAlmostEqual(times[index], index / FPS, delta=0.004)

            frames = self.frames(path)
            audio = self.samples(path)
            self.assertEqual(len(frames), expected_frames)
            self.assertGreater(len(audio), int((expected_seconds - 0.05) * RATE))

            # Verify both sides of every join and the middle of every part.
            cursor = 0
            join_frames = []
            for index, (role, seconds) in enumerate(segments):
                count = round(seconds * FPS)
                self.assertEqual(self.color_at(frames[cursor + count // 2]), role,
                                 f"{case}/{label}: wrong picture inside {role}")
                if index + 1 < len(segments):
                    next_role = segments[index + 1][0]
                    join = cursor + count
                    join_frames.append(join)
                    self.assertEqual(self.color_at(frames[join - 1]), role,
                                     f"{case}/{label}: wrong picture before join {index}")
                    self.assertEqual(self.color_at(frames[join]), next_role,
                                     f"{case}/{label}: wrong picture after join {index}")
                cursor += count

            # Identifiable audio on both sides of each join and inside main.
            if case in ("intro", "both"):
                self.assert_tone(audio, main_start - 0.18, 300, f"{case}/{label} intro join")
                self.assert_tone(audio, main_start + 0.18, 440, f"{case}/{label} main join")
            if case in ("outro", "both"):
                self.assert_tone(audio, main_end - 0.18, 1000, f"{case}/{label} main end")
                self.assert_tone(audio, main_end + 0.18, 700, f"{case}/{label} outro join")
            for start, end, frequency in VOICE_SEGMENTS:
                self.assert_tone(audio, main_start + (start + end) / 2, frequency,
                                 f"{case}/{label} voice {start}-{end}")

            # Layers live on main's clock, not on the joined sequence clock.
            def at(seconds):
                return frames[round((main_start + seconds) * FPS)]

            # Logo: yellow only inside its main-time window.
            self.assertTrue(self.is_blue(self.logo_mean(at(0.15))), f"{case}/{label}: logo early")
            self.assertTrue(self.is_yellow(self.logo_mean(at(0.50))), f"{case}/{label}: logo missing")
            self.assertTrue(self.is_blue(self.logo_mean(at(1.00))), f"{case}/{label}: logo late")

            # Subtitle: white cue only inside its main-time window.
            self.assertEqual(self.white_count(at(0.15)), 0, f"{case}/{label}: subtitle early")
            self.assertGreater(self.white_count(at(0.65)), 20, f"{case}/{label}: subtitle missing")
            self.assertEqual(self.white_count(at(1.15)), 0, f"{case}/{label}: subtitle late")

            # Blur: since aff8523, _build_blur_filter_chain feathers the edges
            # of the even-clamped 64x64 ROI by 16px via alphamerge, so check
            # the 32x32 core with the original <40% contrast collapse threshold.
            before, inside, after = (self.blur_core_std(at(t)) for t in (0.25, 0.75, 1.25))
            self.assertGreater(before, 30, f"{case}/{label}: blur early {before}")
            self.assertLess(inside, before * 0.4, f"{case}/{label}: blur missing {inside} vs {before}")
            self.assertGreater(after, 30, f"{case}/{label}: blur late {after}")

            # Confirm the feathered outer ring stays higher-contrast than the
            # core (fails on hard edges) while still showing partial blur vs
            # its before/after frames (fails if unblurred or wrong ROI size).
            ring_before, ring_inside, ring_after = (self.blur_ring_std(at(t)) for t in (0.25, 0.75, 1.25))
            self.assertGreater(
                ring_inside, inside * 1.5,
                f"{case}/{label}: blur feather ring missing ({ring_inside:.2f} vs core {inside:.2f})",
            )
            self.assertLess(
                ring_inside, ring_before * 0.95,
                f"{case}/{label}: blur feather ring unblurred vs before ({ring_inside:.2f} vs {ring_before:.2f})",
            )
            self.assertLess(
                ring_inside, ring_after * 0.95,
                f"{case}/{label}: blur feather ring unblurred vs after ({ring_inside:.2f} vs {ring_after:.2f})",
            )

            # Layers must not leak into intro/outro.
            for role, seconds in segments:
                if role == "main":
                    continue
                offset = 0 if role == "intro" else main_end
                frame = frames[round((offset + 0.5) * FPS)]
                self.assertEqual(self.white_count(frame), 0, f"{case}/{label}: subtitle leaked to {role}")
                self.assertFalse(self.is_yellow(self.logo_mean(frame)), f"{case}/{label}: logo leaked to {role}")

            outputs[label] = (info, frames, audio, join_frames)

        preview_info, preview_frames, preview_audio, join_frames = outputs["preview"]
        export_info, export_frames, export_audio, _ = outputs["export"]
        self.assertEqual(preview_info, export_info)
        self.assertEqual(len(preview_audio), len(export_audio))

        # Direct preview/export comparison at joins and layer timestamps.
        sample_indices = set(join_frames) | {
            round((main_start + t) * FPS) for t in (0.15, 0.25, 0.50, 0.65, 0.75, 1.00, 1.15, 1.25)
        }
        for index in join_frames:
            sample_indices.update((index - 1, index))
        for index in sorted(sample_indices):
            diff = float(np.abs(preview_frames[index].astype(np.int16)
                                - export_frames[index].astype(np.int16)).mean())
            self.assertLess(diff, 25, f"{case}: preview/export frame differs at {index} ({diff:.1f})")

        # Audio waveform timing must agree between full preview and export.
        self.assertLess(float(np.sqrt(np.mean((preview_audio - export_audio) ** 2))), 0.03)
        for seconds in (
            main_start + 0.25, main_start + 0.75, main_start + 1.25, main_start + 1.75,
            *((main_start - 0.18, main_start + 0.18) if case in ("intro", "both") else ()),
            *((main_end - 0.18, main_end + 0.18) if case in ("outro", "both") else ()),
        ):
            self.assertAlmostEqual(
                self.dominant(preview_audio, seconds),
                self.dominant(export_audio, seconds),
                delta=15,
                msg=f"{case}: audio timestamp mismatch at {seconds:.2f}s",
            )

    def test_preview_and_export_match_at_joins_with_layers(self):
        for case in ("intro", "outro", "both"):
            with self.subTest(case=case):
                self.run_case(case)


if __name__ == "__main__":
    unittest.main()
