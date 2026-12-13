"""Integration, UI, and persistence tests for source metadata stripping on export."""
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import MagicMock, patch

import numpy as np
import soundfile as sf

ROOT = Path(__file__).resolve().parents[1]
for directory in (ROOT, ROOT / "app", ROOT / "ui", ROOT / "tests"):
    if str(directory) not in sys.path:
        sys.path.insert(0, str(directory))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QDialog

import test_performance_queue as harness
import video_processor
from runtime_paths import subprocess_text_kwargs
from ui.controllers.preview_controller import ExportSummaryDialog
from ui.utils import performance_config
from workflows.export_workflow import ExportWorkflow

FFMPEG = Path(video_processor._ffmpeg_path())
FFPROBE = FFMPEG.with_name("ffprobe.exe")
DESCRIPTIVE_KEYS = ("title", "artist", "comment", "creation_time")


@unittest.skipUnless(FFMPEG.is_file() and FFPROBE.is_file(), "Bundled FFmpeg/ffprobe integration")
class TestExportMetadataStripping(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.work = tempfile.TemporaryDirectory()
        cls.folder = Path(cls.work.name)
        raw_mp4 = cls.folder / "raw.mp4"
        meta_txt = cls.folder / "chapters.txt"
        meta_txt.write_text(
            ";FFMETADATA1\n"
            "[CHAPTER]\n"
            "TIMEBASE=1/1000\n"
            "START=0\n"
            "END=1000\n"
            "title=SourceChapter\n",
            encoding="utf-8",
        )
        cls.video = cls.folder / "source.mp4"
        cls.audio = cls.folder / "dubbed.wav"
        cls.srt = cls.folder / "subs.srt"
        cls.srt.write_text("1\n00:00:00,000 --> 00:00:00,800\nMetadata test\n", encoding="utf-8")

        # 1. Encode 160x120 25fps ~1s bt709 H.264 + AAC source.
        subprocess.run(
            [
                str(FFMPEG), "-hide_banner", "-loglevel", "error", "-y",
                "-f", "lavfi", "-i", "testsrc2=size=160x120:rate=25:duration=1",
                "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=1",
                "-map", "0:v", "-map", "1:a",
                "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
                "-color_primaries", "bt709", "-color_trc", "bt709",
                "-colorspace", "bt709", "-color_range", "tv",
                "-c:a", "aac",
                str(raw_mp4),
            ],
            check=True,
            capture_output=True,
            timeout=20,
            **subprocess_text_kwargs(),
        )
        # 2. Apply display rotation, descriptive tags (format & streams), and chapter via stream copy.
        subprocess.run(
            [
                str(FFMPEG), "-hide_banner", "-loglevel", "error", "-y",
                "-display_rotation", "90",
                "-i", str(raw_mp4),
                "-i", str(meta_txt),
                "-map", "0:v", "-map", "0:a", "-map_chapters", "1",
                "-c", "copy",
                "-metadata", "title=SourceTitle",
                "-metadata", "artist=SourceArtist",
                "-metadata", "comment=SourceComment",
                "-metadata", "creation_time=2021-02-03T04:05:06Z",
                "-metadata:s:v:0", "title=SourceVideoTrack",
                "-metadata:s:a:0", "title=SourceAudioTrack",
                str(cls.video),
            ],
            check=True,
            capture_output=True,
            timeout=20,
            **subprocess_text_kwargs(),
        )
        # 3. Build WAV dubbed track (~1s, 48kHz mono).
        t = np.linspace(0, 1.0, 48000, endpoint=False)
        sf.write(cls.audio, 0.25 * np.sin(2 * np.pi * 523.25 * t), 48000)

    @classmethod
    def tearDownClass(cls):
        cls.work.cleanup()

    def _ffprobe(self, path: Path) -> dict:
        proc = subprocess.run(
            [
                str(FFPROBE), "-v", "error",
                "-show_format", "-show_streams", "-show_chapters",
                "-of", "json", str(path),
            ],
            check=True,
            capture_output=True,
            timeout=15,
            **subprocess_text_kwargs(),
        )
        return json.loads(proc.stdout)

    def _assert_stripped(self, info: dict):
        fmt_tags = {k.lower(): v for k, v in (info.get("format", {}).get("tags") or {}).items()}
        for key in DESCRIPTIVE_KEYS:
            self.assertNotIn(key, fmt_tags, f"format.tags still contains {key}: {fmt_tags}")
        for stream in info.get("streams", []):
            stream_tags = {k.lower(): v for k, v in (stream.get("tags") or {}).items()}
            for key in DESCRIPTIVE_KEYS:
                self.assertNotIn(key, stream_tags, f"stream.tags still contains {key}: {stream_tags}")
        self.assertEqual(info.get("chapters", []), [])

    def _assert_valid_media(self, info: dict):
        duration = float(info["format"]["duration"])
        self.assertGreater(duration, 0.8)
        streams = info["streams"]
        self.assertEqual(len(streams), 2)
        self.assertEqual({s["codec_type"] for s in streams}, {"video", "audio"})
        video_stream = next(s for s in streams if s["codec_type"] == "video")
        self.assertEqual(video_stream.get("color_space"), "bt709")
        return video_stream

    def test_subtitle_mode_preserves_or_strips_metadata_while_keeping_upright_dimensions_and_color(self):
        workflow = ExportWorkflow(str(self.folder))
        preserved = self.folder / "sub_preserved.mp4"
        stripped = self.folder / "sub_stripped.mp4"
        temp_dir = str(self.folder / "tmp_sub")

        with redirect_stdout(io.StringIO()):
            workflow.run(
                video_path=str(self.video),
                output_path=str(preserved),
                mode="subtitle",
                srt_path=str(self.srt),
                project_temp_dir=temp_dir,
                strip_source_metadata=False,
            )
            workflow.run(
                video_path=str(self.video),
                output_path=str(stripped),
                mode="subtitle",
                srt_path=str(self.srt),
                project_temp_dir=temp_dir,
                strip_source_metadata=True,
            )

        preserved_info = self._ffprobe(preserved)
        preserved_tags = {k.lower(): v for k, v in (preserved_info["format"].get("tags") or {}).items()}
        self.assertEqual(preserved_tags.get("title"), "SourceTitle")
        self.assertEqual(preserved_tags.get("artist"), "SourceArtist")
        self.assertEqual(preserved_tags.get("comment"), "SourceComment")

        stripped_info = self._ffprobe(stripped)
        self._assert_stripped(stripped_info)
        video_stream = self._assert_valid_media(stripped_info)
        self.assertEqual((video_stream["width"], video_stream["height"]), (120, 160))

    def test_voice_mode_copy_mux_strips_metadata_and_keeps_display_matrix_and_bt709(self):
        workflow = ExportWorkflow(str(self.folder))
        output = self.folder / "voice_stripped.mp4"
        with redirect_stdout(io.StringIO()):
            workflow.run(
                video_path=str(self.video),
                output_path=str(output),
                mode="voice",
                audio_path=str(self.audio),
                project_temp_dir=str(self.folder / "tmp_voice"),
                strip_source_metadata=True,
            )

        info = self._ffprobe(output)
        self._assert_stripped(info)
        video_stream = self._assert_valid_media(info)
        side_data = video_stream.get("side_data_list") or []
        display_matrix = next(
            (item for item in side_data if item.get("side_data_type") == "Display Matrix"),
            None,
        )
        self.assertIsNotNone(display_matrix, f"Expected Display Matrix side_data in {side_data}")
        self.assertEqual(display_matrix.get("rotation"), 90)

    def test_both_mode_strips_metadata_and_keeps_upright_dimensions_and_bt709(self):
        workflow = ExportWorkflow(str(self.folder))
        output = self.folder / "both_stripped.mp4"
        with redirect_stdout(io.StringIO()):
            workflow.run(
                video_path=str(self.video),
                output_path=str(output),
                mode="both",
                srt_path=str(self.srt),
                audio_path=str(self.audio),
                project_temp_dir=str(self.folder / "tmp_both"),
                strip_source_metadata=True,
            )

        info = self._ffprobe(output)
        self._assert_stripped(info)
        video_stream = self._assert_valid_media(info)
        self.assertEqual((video_stream["width"], video_stream["height"]), (120, 160))


class TestExportMetadataDialogAndPersistence(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        harness.PerformanceQueueTests.setUpClass()

    @classmethod
    def tearDownClass(cls):
        harness.PerformanceQueueTests.tearDownClass()

    def setUp(self):
        self.host = harness.PerformanceQueueTests()
        self.host.setUp()

    def tearDown(self):
        self.host.tearDown()

    def test_export_summary_dialog_checkbox_defaults_toggles_and_does_not_touch_qsettings(self):
        app = QApplication.instance() or QApplication([])
        settings = MagicMock()
        settings.value.return_value = "medium"
        with patch("ui.controllers.preview_controller.QSettings", return_value=settings):
            dialog_default = ExportSummaryDialog(None, "Summary")
            self.assertFalse(dialog_default.strip_source_metadata)
            self.assertFalse(dialog_default.strip_metadata_cb.isChecked())
            dialog_default.strip_metadata_cb.setChecked(True)
            self.assertTrue(dialog_default.strip_source_metadata)
            dialog_default._on_start()
            for call in settings.setValue.call_args_list:
                self.assertNotEqual(call.args[0], "strip_source_metadata")
            dialog_default.deleteLater()

            dialog_enabled = ExportSummaryDialog(None, "Summary", strip_source_metadata=True)
            self.assertTrue(dialog_enabled.strip_source_metadata)
            self.assertTrue(dialog_enabled.strip_metadata_cb.isChecked())
            dialog_enabled.strip_metadata_cb.setChecked(False)
            self.assertFalse(dialog_enabled.strip_source_metadata)
            dialog_enabled._on_start()
            for call in settings.setValue.call_args_list:
                self.assertNotEqual(call.args[0], "strip_source_metadata")
            dialog_enabled.deleteLater()
        app.processEvents()

    def test_preview_controller_confirm_export_summary_persists_setting_to_project_state(self):
        video = self.host.source()
        gui = self.host.editor(video)
        gui.current_project_state.set_setting("strip_source_metadata", False)

        def accept_with_toggle(dialog_self):
            dialog_self.strip_metadata_cb.setChecked(True)
            dialog_self._on_start()
            return QDialog.Accepted

        preview_mod = sys.modules[gui.preview_controller.__class__.__module__]
        with patch.object(preview_mod.ExportSummaryDialog, "exec", accept_with_toggle):
            result = gui.preview_controller._confirm_export_summary(
                video_path=str(video),
                output_path=str(self.host.root / "out.mp4"),
                mode="subtitle",
                audio_path="",
            )

        self.assertIsNotNone(result)
        self.assertTrue(result[1])
        self.assertTrue(gui.current_project_state.settings["strip_source_metadata"])
        state_file = gui.project_service.project_file(gui.current_project_state.project_root)
        reloaded = gui.project_service.load_project(state_file)
        self.assertTrue(reloaded.settings["strip_source_metadata"])

    def test_performance_config_capture_and_restore_round_trip_strip_source_metadata(self):
        video = self.host.source()
        gui = self.host.editor(video)

        gui.current_project_state.set_setting("strip_source_metadata", True)
        captured_true = performance_config.capture(gui)
        self.assertTrue(captured_true["export"]["strip_source_metadata"])

        gui.current_project_state.set_setting("strip_source_metadata", False)
        self.assertFalse(gui.current_project_state.settings["strip_source_metadata"])
        performance_config.restore(gui, captured_true, refresh=False)
        self.assertTrue(gui.current_project_state.settings["strip_source_metadata"])

        captured_true["export"]["strip_source_metadata"] = False
        performance_config.restore(gui, captured_true, refresh=False)
        self.assertFalse(gui.current_project_state.settings["strip_source_metadata"])


if __name__ == "__main__":
    unittest.main()
