"""End-to-end desktop edit-only integration tests (Qt offscreen, real FFmpeg)."""
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import MagicMock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parent.parent
for directory in (ROOT, ROOT / "app", ROOT / "ui", Path(__file__).parent):
    if str(directory) not in sys.path:
        sys.path.insert(0, str(directory))

import numpy as np
from PySide6.QtWidgets import QFileDialog, QMessageBox

import test_performance_queue as harness
from app.runtime_paths import bin_path, subprocess_hidden_kwargs
from app.workflows.export_workflow import ExportWorkflow
from main_window import VideoTranslatorGUI


def _ffmpeg() -> str:
    path = bin_path("ffmpeg", "ffmpeg.exe")
    return path if os.path.isfile(path) else "ffmpeg"


def _ffprobe() -> str:
    path = bin_path("ffmpeg", "ffprobe.exe")
    return path if os.path.isfile(path) else "ffprobe"


def _probe(path: Path) -> dict:
    proc = subprocess.run(
        [_ffprobe(), "-v", "error", "-show_streams", "-of", "json", str(path)],
        capture_output=True, text=True, check=True, timeout=15, **subprocess_hidden_kwargs(),
    )
    return json.loads(proc.stdout)


def _tone_magnitude(path: Path, freq_hz: float, sr: int = 16000) -> float:
    proc = subprocess.run(
        [_ffmpeg(), "-v", "error", "-i", str(path), "-map", "0:a:0",
         "-ac", "1", "-ar", str(sr), "-f", "s16le", "-"],
        capture_output=True, check=True, timeout=15, **subprocess_hidden_kwargs(),
    )
    samples = np.frombuffer(proc.stdout, dtype=np.int16).astype(np.float64)
    if samples.size == 0:
        return 0.0
    spectrum = np.abs(np.fft.rfft(samples)) / samples.size
    freqs = np.fft.rfftfreq(samples.size, 1.0 / sr)
    band = (freqs >= freq_hz - 25.0) & (freqs <= freq_hz + 25.0)
    return float(spectrum[band].max()) if np.any(band) else 0.0


def _subtitle_artifacts(root: Path) -> list[Path]:
    return [
        p for p in root.rglob("*")
        if p.name in {"presentation_export"} or p.name.endswith("_subtitles")
        or (p.is_file() and p.suffix.lower() in {".srt", ".ass"})
    ]


class _FakeWorker:
    captured = None

    def __init__(self, output_path, parent=None, **options):
        _FakeWorker.captured = (output_path, options)
        self.progress = MagicMock()
        self.finished = MagicMock()

    def isRunning(self):
        return False

    def start(self):
        pass


class EditOnlyE2ETests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        harness.PerformanceQueueTests.setUpClass()

    @classmethod
    def tearDownClass(cls):
        harness.PerformanceQueueTests.tearDownClass()

    def setUp(self):
        self.host = harness.PerformanceQueueTests()
        self.host.setUp()
        self.addCleanup(self.host.tearDown)
        self.video = self.host.source("source.mp4")
        _FakeWorker.captured = None

    def _run_export_via_gui(self, gui, out_path: Path) -> tuple[str, dict]:
        _FakeWorker.captured = None
        pc_mod = gui.preview_controller.__class__.__module__
        with patch(f"{pc_mod}.FinalExportWorker", _FakeWorker), \
                patch.object(QFileDialog, "getSaveFileName", return_value=(str(out_path), "")), \
                patch.object(gui.preview_controller, "_confirm_export_summary", return_value=("medium", False)), \
                patch.object(QMessageBox, "warning") as warn, \
                patch("services.usage_telemetry.record_usage"), \
                patch("services.EngineRuntime.transcribe_audio", side_effect=AssertionError("AI STT must not run")), \
                patch("services.EngineRuntime.translate_segments", side_effect=AssertionError("AI translate must not run")), \
                patch("services.EngineRuntime.synthesize_segment", side_effect=AssertionError("AI TTS must not run")):
            gui.export_final_video()
            self.assertEqual(warn.call_count, 0, f"Unexpected warning: {warn.call_args_list}")
            self.assertIsNotNone(_FakeWorker.captured, "export_final_video did not enqueue export")
            target_path, options = _FakeWorker.captured
            run_kwargs = dict(options)
            workspace_root = run_kwargs.pop("workspace_root")
            result = ExportWorkflow(workspace_root).run(output_path=target_path, **run_kwargs)
        return result, options

    def _set_ratio(self, gui, ratio: str):
        idx = gui.output_ratio_combo.findData(ratio)
        self.assertGreaterEqual(idx, 0)
        gui.output_ratio_combo.setCurrentIndex(idx)
        gui.refresh_ui_state()

    def test_fresh_default_both_mode_ratio_edit_keeps_original_audio_and_skips_ai(self):
        gui = self.host.editor(self.video, cls=VideoTranslatorGUI)
        self.assertEqual(gui.get_output_mode_key(), "both")
        self._set_ratio(gui, "9:16")
        out = self.host.root / "out_ratio.mp4"

        result, options = self._run_export_via_gui(gui, out)
        self.assertEqual(Path(result), out)
        self.assertEqual(options["mode"], "subtitle")
        streams = _probe(out)["streams"]
        video_s = [s for s in streams if s["codec_type"] == "video"]
        audio_s = [s for s in streams if s["codec_type"] == "audio"]
        self.assertEqual(len(video_s), 1)
        self.assertEqual(len(audio_s), 1)
        self.assertLess(int(video_s[0]["width"]), int(video_s[0]["height"]))
        noise = _tone_magnitude(out, 800.0)
        self.assertGreater(_tone_magnitude(out, 440.0), max(200.0, noise * 20.0))
        self.assertEqual(_subtitle_artifacts(self.host.root), [])

    def test_music_before_transcription_mixes_original_and_music_tones(self):
        music = self.host.root / "music_1200.wav"
        subprocess.run(
            [_ffmpeg(), "-v", "error", "-y",
             "-f", "lavfi", "-i", "sine=frequency=1200:sample_rate=44100:duration=1.0",
             "-ac", "2", "-c:a", "pcm_s16le", str(music)],
            check=True, capture_output=True, timeout=15, **subprocess_hidden_kwargs(),
        )
        gui = self.host.editor(self.video, cls=VideoTranslatorGUI)
        self.assertEqual(gui.get_output_mode_key(), "both")
        with patch.object(QFileDialog, "getOpenFileName", return_value=(str(music), "")):
            gui.add_music_layer()
        out = self.host.root / "out_music_mix.mp4"

        result, options = self._run_export_via_gui(gui, out)
        self.assertEqual(Path(result), out)
        self.assertEqual(options["mode"], "voice")
        self.assertTrue(options["audio_path"] and os.path.isfile(options["audio_path"]))
        streams = _probe(out)["streams"]
        self.assertEqual(len([s for s in streams if s["codec_type"] == "video"]), 1)
        self.assertEqual(len([s for s in streams if s["codec_type"] == "audio"]), 1)
        mag_440 = _tone_magnitude(out, 440.0)
        mag_1200 = _tone_magnitude(out, 1200.0)
        noise = _tone_magnitude(out, 800.0)
        self.assertGreater(mag_440, max(200.0, noise * 20.0), f"Original 440Hz tone missing: {mag_440} vs noise {noise}")
        self.assertGreater(mag_1200, max(200.0, noise * 20.0), f"Music 1200Hz tone missing: {mag_1200} vs noise {noise}")
        self.assertEqual(_subtitle_artifacts(self.host.root), [])

    def test_silent_clip_ratio_edit_exports_without_audio_or_ai(self):
        silent = self.host.root / "silent.mp4"
        subprocess.run(
            [_ffmpeg(), "-v", "error", "-y",
             "-f", "lavfi", "-i", "color=c=green:s=320x180:d=1",
             "-c:v", "libx264", "-pix_fmt", "yuv420p", "-an", str(silent)],
            check=True, capture_output=True, timeout=15, **subprocess_hidden_kwargs(),
        )
        gui = self.host.editor(silent, cls=VideoTranslatorGUI)
        self.assertEqual(gui.get_output_mode_key(), "both")
        self._set_ratio(gui, "9:16")
        out = self.host.root / "out_silent.mp4"

        result, options = self._run_export_via_gui(gui, out)
        self.assertEqual(Path(result), out)
        self.assertEqual(options["mode"], "subtitle")
        streams = _probe(out)["streams"]
        video_s = [s for s in streams if s["codec_type"] == "video"]
        audio_s = [s for s in streams if s["codec_type"] == "audio"]
        self.assertEqual(len(video_s), 1)
        self.assertEqual(len(audio_s), 0)
        self.assertLess(int(video_s[0]["width"]), int(video_s[0]["height"]))
        self.assertEqual(_subtitle_artifacts(self.host.root), [])

    def test_source_track_edited_export_creates_no_empty_export_srt(self):
        gui = self.host.editor(self.video, cls=VideoTranslatorGUI)
        self.assertEqual(gui.get_output_mode_key(), "both")
        # Trigger a real source-track edit (select V1 clip and split at 0.5s).
        v1 = next(tr for tr in gui.timeline._timeline.tracks if tr.name == "V1 Video")
        gui.timeline.select_layer(v1.layers[0].id)
        gui.media_player.position = lambda: 500
        gui.refresh_ui_state()
        gui.timeline_split_btn.click()
        self.assertTrue(gui.preview_controller._has_source_timeline_edits())
        out = self.host.root / "out_source_edited.mp4"

        result, options = self._run_export_via_gui(gui, out)
        self.assertEqual(Path(result), out)
        self.assertEqual(options["mode"], "subtitle")
        self.assertEqual(options["srt_path"], "")
        streams = _probe(out)["streams"]
        self.assertEqual(len([s for s in streams if s["codec_type"] == "video"]), 1)
        self.assertEqual(len([s for s in streams if s["codec_type"] == "audio"]), 1)
        self.assertEqual(_subtitle_artifacts(self.host.root), [])


if __name__ == "__main__":
    unittest.main()
