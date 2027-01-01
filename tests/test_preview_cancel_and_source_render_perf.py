import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[1]
for folder in (ROOT, ROOT / "app", ROOT / "ui", ROOT / "tests"):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))

FFMPEG = ROOT / "bin" / "ffmpeg" / "ffmpeg.exe"

from PySide6.QtWidgets import QApplication, QMainWindow

from app.services import processing_queue
from app.services.render_plan import PLAN_EPS
from app.services.source_render import edited_audio, slice_source_plan
from ui.controllers.source_edits import SourceEdits
from ui.worker_adapters.preview_workers import (
    ExactFramePreviewWorker,
    PreviewMuxWorker,
    QuickPreviewWorker,
)


APP = QApplication.instance() or QApplication([])


def _ffmpeg(*args):
    import subprocess

    return subprocess.run(
        [str(FFMPEG), "-nostdin", "-v", "error", "-y", *map(str, args)],
        check=True,
        capture_output=True,
    ).stdout


class SourceRenderPerformanceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not FFMPEG.is_file():
            raise unittest.SkipTest("Bundled FFmpeg required")
        cls.directory = tempfile.TemporaryDirectory()
        cls.root = Path(cls.directory.name)
        cls.primary = cls.root / "primary.mp4"
        cls.secondary = cls.root / "secondary.mp4"
        _ffmpeg(
            "-f", "lavfi", "-i", "color=red:s=64x48:r=10:d=1",
            "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=44100:duration=1",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", cls.primary,
        )
        _ffmpeg(
            "-f", "lavfi", "-i", "color=blue:s=64x48:r=10:d=1.5",
            "-f", "lavfi", "-i", "sine=frequency=660:sample_rate=44100:duration=1.5",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", cls.secondary,
        )

    @classmethod
    def tearDownClass(cls):
        cls.directory.cleanup()

    def test_edited_audio_single_unmodified_secondary_passes_through_without_wav(self):
        plan = {
            "duration": 1.5,
            "sources": {"src_secondary": str(self.secondary)},
            "video": [{"start": 0.0, "end": 1.5, "source_start": 0.0, "source_id": "src_secondary"}],
            "audio": [{"start": 0.0, "end": 1.5, "source_start": 0.0, "source_id": "src_secondary"}],
        }
        cache = self.root / "audio_pass_cache"
        result = edited_audio(str(self.primary), plan, str(cache))
        self.assertEqual(result, str(self.secondary))
        self.assertEqual(list(cache.rglob("*.wav")) if cache.exists() else [], [])


class SliceSourcePlanTests(unittest.TestCase):
    def _plan(self):
        return {
            "duration": 20.0,
            "sources": {"src_a": "/media/a.mp4", "src_b": "/media/b.mp4"},
            "video": [
                {"start": 0.0, "end": 2.0, "source_start": 0.0, "source_id": "src_a"},
                {"start": 2.0, "end": 10.0, "source_start": 10.0, "source_id": "src_a", "speed": 2.0},
                {"start": 10.0, "end": 12.0, "source_start": 20.0, "freeze": True},
                {"start": 12.0, "end": 20.0, "source_start": 0.0, "source_id": "src_b"},
            ],
            "audio": [
                {"start": 3.0, "end": 8.0, "source_start": 5.0, "volume": 0.5, "muted": True},
            ],
            "transitions": [
                {"type": "fade", "start": 1.0, "end": 1.5},
                {"type": "wipe", "start": 5.0, "end": 6.0, "duration": 1.0},
                {"type": "zoom", "start": 8.5, "end": 9.0},
            ],
        }

    def test_slices_rebases_and_shifts_transitions(self):
        plan = self._plan()
        sliced = slice_source_plan(plan, 4.0, 9.0)
        self.assertEqual(sliced["duration"], 9.0)
        self.assertEqual(sliced["sources"], plan["sources"])
        self.assertIsNot(sliced["sources"], plan["sources"])

        video = sliced["video"]
        self.assertEqual(len(video), 3)
        self.assertEqual(video[0]["start"], 0.0)
        self.assertEqual(video[0]["end"], 6.0)
        self.assertEqual(video[0]["source_start"], 14.0)
        self.assertEqual(video[0]["speed"], 2.0)
        self.assertEqual(video[0]["source_id"], "src_a")

        # Frozen clips keep their anchor frame instead of advancing source_start.
        self.assertEqual(video[1]["start"], 6.0)
        self.assertEqual(video[1]["end"], 8.0)
        self.assertEqual(video[1]["source_start"], 20.0)
        self.assertTrue(video[1]["freeze"])

        self.assertEqual(video[2]["start"], 8.0)
        self.assertEqual(video[2]["end"], 9.0)
        self.assertEqual(video[2]["source_start"], 0.0)
        self.assertEqual(video[2]["source_id"], "src_b")

        audio = sliced["audio"]
        self.assertEqual(len(audio), 1)
        self.assertEqual(audio[0]["start"], 0.0)
        self.assertEqual(audio[0]["end"], 4.0)
        self.assertEqual(audio[0]["source_start"], 6.0)
        self.assertEqual(audio[0]["volume"], 0.5)
        self.assertTrue(audio[0]["muted"])

        self.assertEqual(sliced["transitions"], [
            {"type": "wipe", "start": 1.0, "end": 2.0, "duration": 1.0},
            {"type": "zoom", "start": 4.5, "end": 5.0},
        ])

    def test_transition_straddling_either_window_boundary_falls_back(self):
        plan = {
            "duration": 20.0,
            "video": [{"start": 0.0, "end": 20.0, "source_start": 0.0}],
            "audio": [],
            "transitions": [{"type": "fade", "start": 3.8, "end": 4.2, "duration": 0.4}],
        }
        self.assertEqual(slice_source_plan(plan, 4.0, 5.0), {})
        self.assertEqual(slice_source_plan(plan, 0.0, 4.0), {})
        self.assertEqual(slice_source_plan(plan, 0.0, 3.5)["transitions"], [])

    def test_invalid_inputs_return_empty_plan(self):
        plan = self._plan()
        self.assertEqual(slice_source_plan(None, 0.0, 5.0), {})
        self.assertEqual(slice_source_plan({}, 0.0, 5.0), {})
        self.assertEqual(slice_source_plan(plan, 0.0, 0.0), {})
        self.assertEqual(slice_source_plan(plan, 0.0, PLAN_EPS / 2), {})

    def test_duration_advances_with_speed_from_arbitrary_window_start(self):
        plan = {
            "duration": 100.0,
            "video": [{"start": 10.0, "end": 20.0, "source_start": 30.0, "speed": 1.5}],
            "audio": [],
        }
        sliced = slice_source_plan(plan, 12.0, 4.0)
        self.assertEqual(len(sliced["video"]), 1)
        clip = sliced["video"][0]
        self.assertEqual(clip["start"], 0.0)
        self.assertEqual(clip["end"], 4.0)
        self.assertAlmostEqual(clip["source_start"], 33.0)
        self.assertEqual(clip["speed"], 1.5)


class PreviewCancelTests(unittest.TestCase):
    def test_preview_workers_mark_themselves_as_preview_workers(self):
        self.assertIs(PreviewMuxWorker.is_preview_worker, True)
        self.assertIs(QuickPreviewWorker.is_preview_worker, True)
        self.assertIs(ExactFramePreviewWorker.is_preview_worker, True)

    @unittest.skipUnless(FFMPEG.is_file(), "Bundled FFmpeg required")
    def test_quick_preview_worker_cancels_active_ffmpeg_encode_rapidly(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            video = root / "input.mp4"
            _ffmpeg(
                "-f", "lavfi", "-i", "color=red:s=64x48:r=10:d=1",
                "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=44100:duration=1",
                "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", video,
            )
            output = root / "quick_cancel.mp4"
            started = threading.Event()

            def slow_trim(_video_path, _base_clip, _trim_start, _media_dur):
                started.set()
                from video_processor import _run_ffmpeg_command_with_progress

                _run_ffmpeg_command_with_progress([
                    str(FFMPEG), "-nostdin", "-v", "error", "-y",
                    "-f", "lavfi", "-i", "testsrc2=s=1280x720:r=30:d=60",
                    "-c:v", "libx264", "-preset", "medium", "-f", "null", "-",
                ])

            results = []
            worker = QuickPreviewWorker(
                str(video), str(output), "subtitle", 0.0, 5.0,
                temp_dir=str(root),
            )
            worker.finished.connect(lambda path, error: results.append((path, error)))
            with patch("preview_processor.trim_video_clip", side_effect=slow_trim):
                worker.start()
                try:
                    self.assertTrue(started.wait(5.0), "FFmpeg encode did not start")
                    t0 = time.monotonic()
                    worker.requestInterruption()
                    self.assertTrue(worker.wait(2000), "Preview worker did not cancel promptly")
                    elapsed = time.monotonic() - t0
                finally:
                    if worker.isRunning():
                        worker.requestInterruption()
                        worker.wait(2000)
            APP.processEvents()
            self.assertLess(elapsed, 2.0)
            self.assertEqual(results, [("", "Preview canceled")])
            self.assertEqual(list(root.glob("preview_base_*.mp4")), [])


class EditorBusyPreviewRetiringTests(unittest.TestCase):
    class _RunningWorker:
        def __init__(self, preview):
            if preview:
                self.is_preview_worker = True

        def isRunning(self):
            return True

    def _editor_busy(self, worker):
        window = QMainWindow()
        window._retiring_workers = [worker]
        try:
            with patch("app.services.processing_queue.busy", return_value=False), \
                    patch.object(QApplication, "topLevelWidgets", return_value=[window]):
                return processing_queue.editor_busy()
        finally:
            window.close()
            window.deleteLater()

    def test_retiring_preview_worker_does_not_block_editor(self):
        self.assertFalse(self._editor_busy(self._RunningWorker(preview=True)))

    def test_retiring_regular_worker_blocks_editor(self):
        self.assertTrue(self._editor_busy(self._RunningWorker(preview=False)))


class CancelPendingPreviewTests(unittest.TestCase):
    def test_cancel_pending_preview_increments_generation_stops_timer_and_clears_flags(self):
        gui = QMainWindow()
        try:
            edits = SourceEdits(gui)
            edits._generation = 7
            edits._pending = True
            edits._running = True
            edits._timer.start(5000)
            self.assertTrue(edits._timer.isActive())

            edits.cancel_pending_preview()

            self.assertEqual(edits._generation, 8)
            self.assertFalse(edits._timer.isActive())
            self.assertFalse(edits._pending)
            self.assertFalse(edits._running)
        finally:
            gui.close()
            gui.deleteLater()


if __name__ == "__main__":
    unittest.main()
