import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for path in (ROOT, ROOT / "app", ROOT / "ui"):
    sys.path.insert(0, str(path))

from app.services.sequence_thumbnail import save_thumbnail
from runtime_paths import subprocess_hidden_kwargs, subprocess_text_kwargs

FFMPEG = ROOT / "bin" / "ffmpeg" / "ffmpeg.exe"
FFPROBE = FFMPEG.with_name("ffprobe.exe")


@unittest.skipUnless(FFMPEG.is_file() and FFPROBE.is_file(), "Bundled FFmpeg integration")
class TestSequenceThumbnail(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.work = tempfile.TemporaryDirectory(dir=ROOT / "temp")
        cls.folder = Path(cls.work.name).resolve()
        cls.image = cls.folder / "Thư mục ảnh" / "ảnh bìa.png"
        cls.image.parent.mkdir()
        cls.make_image(cls.image, "green", 64, 48)
        cls.video = cls.make_video("màu.mp4")

    @classmethod
    def tearDownClass(cls):
        cls.work.cleanup()

    @classmethod
    def make_image(cls, path, color, width, height):
        subprocess.run(
            [str(FFMPEG), "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi",
             "-i", f"color=c={color}:s={width}x{height}", "-frames:v", "1", str(path)],
            check=True, capture_output=True, timeout=30, **subprocess_text_kwargs(),
        )

    @classmethod
    def make_video(cls, name):
        path = cls.folder / name
        subprocess.run(
            [str(FFMPEG), "-hide_banner", "-loglevel", "error", "-y",
             "-f", "lavfi", "-i", "color=c=red:s=64x48:r=24:d=1",
             "-f", "lavfi", "-i", "color=c=blue:s=64x48:r=24:d=1",
             "-filter_complex", "[0:v][1:v]concat=n=2:v=1:a=0,format=yuv420p",
             "-c:v", "libx264", "-preset", "ultrafast", str(path)],
            check=True, capture_output=True, timeout=30, **subprocess_text_kwargs(),
        )
        return path

    def probe(self, path):
        result = subprocess.run(
            [str(FFPROBE), "-v", "error", "-select_streams", "v:0",
             "-show_entries", "stream=codec_name,width,height", "-of", "json", str(path)],
            check=True, capture_output=True, **subprocess_text_kwargs(),
        )
        stream = json.loads(result.stdout)["streams"][0]
        return stream["codec_name"], (stream["width"], stream["height"])

    def pixel(self, path):
        result = subprocess.run(
            [str(FFMPEG), "-hide_banner", "-loglevel", "error", "-i", str(path),
             "-frames:v", "1", "-vf", "scale=1:1", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
            check=True, capture_output=True, timeout=30, **subprocess_hidden_kwargs(),
        )
        return tuple(result.stdout[:3])

    def test_image_to_jpg_and_png_replaces_existing_output(self):
        jpg = self.folder / "nested" / "cover.JPG"
        jpg.parent.mkdir()
        jpg.write_bytes(b"old")
        self.assertEqual(save_thumbnail(self.image, jpg), str(jpg))
        self.assertTrue(jpg.read_bytes().startswith(b"\xff\xd8\xff"))
        self.assertEqual(self.probe(jpg), ("mjpeg", (64, 48)))

        png = self.folder / "cover.png"
        save_thumbnail(self.image, png)
        self.assertTrue(png.read_bytes().startswith(b"\x89PNG\r\n\x1a\n"))
        self.assertEqual(self.probe(png), ("png", (64, 48)))
        red, green, blue = self.pixel(png)
        self.assertLess(red, 80)
        self.assertGreater(green, 80)
        self.assertLess(blue, 80)

    def test_video_frame_at_float_seconds(self):
        early = self.folder / "early.png"
        late = self.folder / "late.jpg"
        save_thumbnail(self.video, early, seconds=0.2)
        save_thumbnail(self.video, late, seconds=1.4)
        self.assertEqual(self.probe(early), ("png", (64, 48)))
        self.assertEqual(self.probe(late), ("mjpeg", (64, 48)))
        red, green, blue = self.pixel(early)
        self.assertGreater(red, 150)
        self.assertLess(green, 100)
        self.assertLess(blue, 100)
        red, green, blue = self.pixel(late)
        self.assertGreater(blue, 150)
        self.assertLess(red, 100)
        self.assertLess(green, 100)

    def test_failure_preserves_old_output_and_removes_temporary_files(self):
        output = self.folder / "existing.jpg"
        output.write_bytes(b"previous")
        broken = self.folder / "broken.mp4"
        broken.write_bytes(b"not a video")
        with self.assertRaises(RuntimeError):
            save_thumbnail(broken, output, seconds=0.0)
        self.assertEqual(output.read_bytes(), b"previous")
        with self.assertRaises(FileNotFoundError):
            save_thumbnail(self.folder / "missing.mp4", output, seconds=0.0)
        self.assertEqual(output.read_bytes(), b"previous")
        with self.assertRaises(ValueError):
            save_thumbnail(self.image, self.folder / "cover.gif")
        self.assertEqual(output.read_bytes(), b"previous")
        self.assertEqual(list(self.folder.glob("capcap-thumb-*")), [])

    def test_capture_cancellation_kills_ffmpeg_and_preserves_existing_output(self):
        from unittest.mock import patch

        output = self.folder / "canceled.jpg"
        output.write_bytes(b"previous")
        with self.assertRaises(InterruptedError):
            save_thumbnail(self.video, output, seconds=0.5, is_canceled=lambda: True)
        self.assertEqual(output.read_bytes(), b"previous")

        class SlowProcess:
            def __init__(self):
                self.returncode = None
                self.killed = False
                self.waits = 0

            def poll(self):
                return self.returncode

            def kill(self):
                self.killed = True
                self.returncode = -9

            def communicate(self, timeout=None):
                self.waits += 1
                if self.returncode is None:
                    raise subprocess.TimeoutExpired("ffmpeg", timeout or 0)
                return "", ""

        process = SlowProcess()
        with patch("app.services.sequence_thumbnail.subprocess.Popen", return_value=process), \
                self.assertRaises(InterruptedError):
            save_thumbnail(self.video, output, seconds=0.5,
                           is_canceled=lambda: process.waits >= 2)
        self.assertTrue(process.killed)
        self.assertEqual(output.read_bytes(), b"previous")
        self.assertEqual(list(self.folder.glob("capcap-thumb-*")), [])

    def test_rejects_overwriting_source_and_bad_seconds(self):
        original = self.image.read_bytes()
        with self.assertRaises(ValueError):
            save_thumbnail(self.image, self.image)
        with self.assertRaises(ValueError):
            save_thumbnail(self.video, self.video, seconds=0.5)
        self.assertEqual(self.image.read_bytes(), original)
        output = self.folder / "bad-seconds.png"
        for seconds in (-0.1, float("nan"), float("inf"), "abc", True):
            with self.subTest(seconds=seconds), self.assertRaises(ValueError):
                save_thumbnail(self.video, output, seconds=seconds)
        self.assertFalse(output.exists())


if __name__ == "__main__":
    unittest.main()
