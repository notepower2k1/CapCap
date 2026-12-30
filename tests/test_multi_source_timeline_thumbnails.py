import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from collections import OrderedDict
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
for folder in (ROOT, ROOT / "app", ROOT / "ui", ROOT / "tests"):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))

from PySide6.QtGui import QColor, QPixmap
from PySide6.QtWidgets import QApplication

from app.layers.video import VideoLayer
from app.runtime_paths import bin_path, subprocess_hidden_kwargs
from ui.main_window import VideoTranslatorGUI
from ui.views.editor.timeline import EditorTimeline
from ui.worker_adapters.processing_workers import TimelineThumbnailWorker


def _make_clip(name, source, source_id, start, end, *, source_start=0.0, speed=1.0, visible=True):
    layer = VideoLayer(
        name=name,
        source=str(source),
        source_id=str(source_id),
        start=float(start),
        end=float(end),
        visible=bool(visible),
        speed=float(speed),
    )
    layer.metadata["source_start"] = float(source_start)
    return layer


def _solid_pixmap(color: QColor, width=64, height=36):
    pix = QPixmap(width, height)
    pix.fill(color)
    return pix


class _SecondaryHost:
    _normalize_local_file_path = VideoTranslatorGUI._normalize_local_file_path
    _timeline_thumbnail_request_signature = VideoTranslatorGUI._timeline_thumbnail_request_signature
    _convert_thumbnail_items_to_pixmaps = staticmethod(
        VideoTranslatorGUI._convert_thumbnail_items_to_pixmaps
    )

    def __init__(self, workspace_root, timeline, primary_path):
        self.workspace_root = str(workspace_root)
        self.timeline = timeline
        self.video_path_edit = SimpleNamespace(text=lambda: str(primary_path))
        self._timeline_secondary_thumb_caches = OrderedDict()
        self._timeline_secondary_thumb_failures = set()
        self._timeline_viewport_thumb_attempt = None


class MultiSourceTimelineThumbnailTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.primary_path = os.path.join(self.tmp.name, "clip1_720p_24fps.mp4")
        self.secondary_path = os.path.join(self.tmp.name, "clip2_720p_24fps.mp4")
        for path in (self.primary_path, self.secondary_path):
            with open(path, "wb") as handle:
                handle.write(b"placeholder")

    def _build_timeline(self, clips, *, duration_s, media_sources, pps=100.0, size=(800, 260)):
        timeline = EditorTimeline()
        timeline.resize(*size)
        timeline.pixels_per_second = pps
        timeline.source_tracks_edited = True
        timeline._base_video_duration = float(duration_s)
        v1 = next(t for t in timeline._timeline.tracks if t.name == "V1 Video")
        v1.layers = list(clips)
        timeline._timeline.media_sources = dict(media_sources)
        timeline.set_duration_ms(int(round(duration_s * 1000)))
        timeline.show()
        self.app.processEvents()
        self.addCleanup(timeline.close)
        return timeline

    def _grab_image(self, timeline):
        timeline.viewport().repaint()
        self.app.processEvents()
        return timeline.viewport().grab().toImage()

    def _color_at_time(self, image, timeline, time_s, *, y_offset=32):
        x = timeline.CONTENT_LEFT_PAD + int(round(float(time_s) * timeline.pixels_per_second))
        y = timeline.RULER_HEIGHT + 4 + y_offset
        return image.pixelColor(x, y)

    def test_primary_blue_and_secondary_green_render_different_thumbnail_colors(self):
        clip1 = _make_clip("clip1.mp4", self.primary_path, "primary", 0.0, 3.0)
        clip2 = _make_clip("clip2.mp4", self.secondary_path, "src_2", 3.0, 6.0)
        timeline = self._build_timeline(
            [clip1, clip2],
            duration_s=6.0,
            media_sources={
                "primary": {"path": self.primary_path, "duration": 3.0, "label": "clip1.mp4"},
                "src_2": {"path": self.secondary_path, "duration": 3.0, "label": "clip2.mp4"},
            },
        )
        timeline.set_video_thumbnails([
            (0.0, _solid_pixmap(QColor(0, 0, 255))),
            (3.0, _solid_pixmap(QColor(0, 0, 255))),
        ])
        timeline.set_source_video_thumbnails(self.secondary_path, [
            (0.0, _solid_pixmap(QColor(0, 200, 0))),
            (3.0, _solid_pixmap(QColor(0, 200, 0))),
        ])

        image = self._grab_image(timeline)
        # Sample a horizontal run inside each clip, below the 22px top chip.
        clip1_colors = [self._color_at_time(image, timeline, t) for t in (0.4, 0.8, 1.2, 1.6, 2.0, 2.4)]
        clip2_colors = [self._color_at_time(image, timeline, t) for t in (3.4, 3.8, 4.2, 4.6, 5.0, 5.4)]

        blue_count = sum(1 for c in clip1_colors if c.blue() > c.red() + 100 and c.blue() > c.green() + 100)
        green_count = sum(1 for c in clip2_colors if c.green() > c.red() + 100 and c.green() > c.blue() + 100)
        self.assertGreaterEqual(blue_count, len(clip1_colors) - 1, clip1_colors)
        self.assertGreaterEqual(green_count, len(clip2_colors) - 1, clip2_colors)

    def test_missing_secondary_source_renders_without_primary_blue_thumbnails(self):
        missing_path = os.path.join(self.tmp.name, "missing_clip.mp4")
        clip1 = _make_clip("clip1.mp4", self.primary_path, "primary", 0.0, 3.0)
        clip2 = _make_clip("missing_clip.mp4", missing_path, "src_missing", 3.0, 6.0)
        timeline = self._build_timeline(
            [clip1, clip2],
            duration_s=6.0,
            media_sources={
                "primary": {"path": self.primary_path, "duration": 3.0, "label": "clip1.mp4"},
                "src_missing": {"path": missing_path, "duration": 3.0, "label": "missing_clip.mp4"},
            },
        )
        timeline.set_video_thumbnails([
            (0.0, _solid_pixmap(QColor(0, 0, 255))),
            (3.0, _solid_pixmap(QColor(0, 0, 255))),
        ])

        image = self._grab_image(timeline)
        primary_color = self._color_at_time(image, timeline, 1.5)
        self.assertGreater(primary_color.blue(), primary_color.red() + 100)
        self.assertGreater(primary_color.blue(), primary_color.green() + 100)

        for t in (3.5, 4.0, 4.5, 5.0, 5.4):
            color = self._color_at_time(image, timeline, t)
            # Missing pill never becomes the solid primary thumbnail blue.
            self.assertFalse(
                color.blue() > 200 and color.green() < 60,
                f"Primary thumbnail blue leaked into missing secondary clip at t={t}: {color.name()}",
            )

    def test_secondary_rendering_respects_source_start_and_speed(self):
        red = _solid_pixmap(QColor(255, 0, 0))
        green = _solid_pixmap(QColor(0, 220, 0))

        offset_clip = _make_clip(
            "clip2.mp4", self.secondary_path, "src_2", 0.0, 3.0,
            source_start=2.0, speed=1.0,
        )
        offset_tl = self._build_timeline(
            [offset_clip],
            duration_s=3.0,
            media_sources={"src_2": {"path": self.secondary_path, "duration": 4.0}},
        )
        offset_tl.set_source_video_thumbnails(self.secondary_path, [(0.0, red), (2.0, green)])
        offset_img = self._grab_image(offset_tl)
        for t in (0.4, 1.2, 2.2, 2.7):
            color = self._color_at_time(offset_img, offset_tl, t)
            self.assertGreater(color.green(), color.red() + 100, (t, color.name()))
            self.assertGreater(color.green(), color.blue() + 100, (t, color.name()))

        speed_clip = _make_clip(
            "clip2.mp4", self.secondary_path, "src_2", 0.0, 3.0,
            source_start=0.0, speed=2.0,
        )
        speed_tl = self._build_timeline(
            [speed_clip],
            duration_s=3.0,
            media_sources={"src_2": {"path": self.secondary_path, "duration": 4.0}},
        )
        speed_tl.set_source_video_thumbnails(self.secondary_path, [(0.0, red), (2.0, green)])
        speed_img = self._grab_image(speed_tl)
        before = self._color_at_time(speed_img, speed_tl, 0.7)
        after = self._color_at_time(speed_img, speed_tl, 1.3)
        self.assertGreater(before.red(), before.green() + 100, before.name())
        self.assertGreater(before.red(), before.blue() + 100, before.name())
        self.assertGreater(after.green(), after.red() + 100, after.name())
        self.assertGreater(after.green(), after.blue() + 100, after.name())

    def test_visible_secondary_ranges_and_thumbnail_cache_clear_reset(self):
        missing_path = os.path.join(self.tmp.name, "missing.mp4")
        hidden_path = os.path.join(self.tmp.name, "hidden.mp4")
        with open(hidden_path, "wb") as handle:
            handle.write(b"placeholder")
        primary_clip = _make_clip("clip1.mp4", self.primary_path, "primary", 0.0, 10.0)
        secondary_clip = _make_clip(
            "clip2.mp4", self.secondary_path, "src_2", 3.0, 6.0,
            source_start=10.0, speed=2.0,
        )
        hidden_clip = _make_clip(
            "hidden.mp4", hidden_path, "src_hidden", 3.0, 6.0, visible=False,
        )
        missing_clip = _make_clip(
            "missing.mp4", missing_path, "src_missing", 3.0, 6.0,
        )
        timeline = self._build_timeline(
            [primary_clip, secondary_clip, hidden_clip, missing_clip],
            duration_s=10.0,
            media_sources={
                "primary": {"path": self.primary_path, "duration": 10.0},
                "src_2": {"path": self.secondary_path, "duration": 60.0},
                "src_hidden": {"path": hidden_path, "duration": 10.0},
                "src_missing": {"path": missing_path, "duration": 10.0},
            },
        )
        timeline.visible_time_range = lambda: (4.0, 5.0, 100.0)

        expected_path = timeline._normalize_thumb_source_key(self.secondary_path)
        entries = timeline.visible_secondary_video_ranges()
        self.assertEqual(len(entries), 1)
        sid, resolved, src_dur, ranges = entries[0]
        self.assertEqual(sid, "src_2")
        self.assertEqual(timeline._normalize_thumb_source_key(resolved), expected_path)
        self.assertAlmostEqual(src_dur, 60.0)
        self.assertEqual(len(ranges), 1)
        self.assertAlmostEqual(ranges[0][0], 12.0)
        self.assertAlmostEqual(ranges[0][1], 14.0)

        ahead_entries = timeline.visible_secondary_video_ranges(ahead=True)
        self.assertEqual(len(ahead_entries), 1)
        self.assertAlmostEqual(ahead_entries[0][3][0][0], 12.0)
        self.assertAlmostEqual(ahead_entries[0][3][0][1], 16.0)

        # Fallback to max range end when the media source has no duration.
        timeline._timeline.media_sources["src_2"]["duration"] = 0.0
        fallback = timeline.visible_secondary_video_ranges()
        self.assertAlmostEqual(fallback[0][2], 14.0)

        # Primary-only helper remains unchanged.
        self.assertEqual(timeline.visible_source_ranges("V1 Video"), [(4.0, 5.0)])

        pix = _solid_pixmap(QColor(0, 200, 0))
        timeline.set_source_video_thumbnails(self.secondary_path, [(0.0, pix)])
        self.assertIn(expected_path, timeline._source_video_thumbnails)
        self.assertIn(expected_path, timeline._source_thumbnail_signatures)

        timeline.clear_source_video_thumbnails()
        self.assertEqual(timeline._source_video_thumbnails, {})
        self.assertEqual(timeline._source_thumbnail_signatures, {})

        timeline.set_source_video_thumbnails(self.secondary_path, [(0.0, pix)])
        self.assertTrue(timeline._source_video_thumbnails)
        timeline.reset_timeline()
        self.assertEqual(timeline._source_video_thumbnails, {})
        self.assertEqual(timeline._source_thumbnail_signatures, {})

    def test_end_to_end_ffmpeg_worker_populates_secondary_thumbnails_and_cache(self):
        ffmpeg = bin_path("ffmpeg", "ffmpeg.exe") or shutil.which("ffmpeg")
        if not ffmpeg or not os.path.isfile(ffmpeg):
            self.skipTest("ffmpeg unavailable")

        blue_video = os.path.join(self.tmp.name, "blue_source.mp4")
        green_video = os.path.join(self.tmp.name, "green_source.mp4")

        def _make_video(path, color_name):
            for codec_args in (["-c:v", "libx264", "-preset", "ultrafast"], ["-c:v", "mpeg4", "-q:v", "5"]):
                cmd = [
                    ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
                    "-f", "lavfi", "-i", f"color=c={color_name}:s=160x90:r=24",
                    "-t", "2", "-pix_fmt", "yuv420p", *codec_args, path,
                ]
                try:
                    result = subprocess.run(
                        cmd, capture_output=True, text=True, timeout=30,
                        **subprocess_hidden_kwargs(),
                    )
                except Exception:
                    continue
                if result.returncode == 0 and os.path.isfile(path) and os.path.getsize(path) > 0:
                    return True
            return False

        if not (_make_video(blue_video, "blue") and _make_video(green_video, "green")):
            self.skipTest("ffmpeg could not generate test videos")

        primary_clip = _make_clip("blue_source.mp4", blue_video, "primary", 0.0, 2.0)
        green_clip = _make_clip("green_source.mp4", green_video, "src_green", 2.0, 4.0)
        timeline = self._build_timeline(
            [primary_clip, green_clip],
            duration_s=4.0,
            media_sources={
                "primary": {"path": blue_video, "duration": 2.0},
                "src_green": {"path": green_video, "duration": 2.0},
            },
            size=(900, 280),
        )
        host = _SecondaryHost(self.tmp.name, timeline, blue_video)
        base_sig = host._timeline_thumbnail_request_signature()
        self.assertIsNotNone(base_sig)

        request = VideoTranslatorGUI._compute_secondary_viewport_thumbnail_request(host)
        self.assertIsNotNone(request)
        norm_path, target_path, duration_s, missing, step = request
        self.assertEqual(norm_path, timeline._normalize_thumb_source_key(green_video))
        self.assertTrue(os.path.isfile(target_path))
        self.assertAlmostEqual(duration_s, 2.0)
        self.assertTrue(missing)

        vp_sig = (
            "secondary", base_sig, norm_path, round(step, 3),
            round(missing[0], 2), round(missing[-1], 2), len(missing),
        )
        worker = TimelineThumbnailWorker(
            vp_sig, target_path, duration_s,
            os.path.join(self.tmp.name, "timeline_thumbnails"),
            timestamps=missing, width=160, keyframe_only=False,
        )
        completed = []
        worker.completed.connect(lambda sig, items, err: completed.append((sig, items, err)))
        worker.run()
        self.assertEqual(len(completed), 1)
        returned_sig, items, error = completed[0]
        self.assertEqual(returned_sig, vp_sig)
        self.assertEqual(error, "")
        self.assertTrue(items)

        host._timeline_viewport_thumb_attempt = (vp_sig, tuple(missing))
        VideoTranslatorGUI._on_viewport_video_thumbnails_ready(host, returned_sig, items, error)

        stored = timeline._source_video_thumbnails.get(norm_path)
        self.assertTrue(stored)
        for _ts, pixmap in stored:
            self.assertIsInstance(pixmap, QPixmap)
            image = pixmap.toImage()
            color = image.pixelColor(image.width() // 2, image.height() // 2)
            self.assertGreater(color.green(), color.blue() + 80, color.name())
            self.assertGreater(color.green(), color.red() + 80, color.name())

        self.assertIsNone(VideoTranslatorGUI._compute_secondary_viewport_thumbnail_request(host))


if __name__ == "__main__":
    unittest.main()
