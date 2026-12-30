import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[1]
for path in (ROOT, ROOT / "app", ROOT / "ui"):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

from PySide6.QtCore import QBuffer, QIODevice, Qt
from PySide6.QtGui import QColor, QImage
from PySide6.QtMultimedia import QMediaPlayer
from PySide6.QtWidgets import QApplication, QLabel, QProgressBar, QWidget

from ui.controllers.preview_controller import PreviewController
from ui.i18n import t
from ui.main_window import VideoTranslatorGUI
from ui.widgets.progress_dialog import ExportProgressDialog, PipelineProgressDialog


class _FakeSignal:
    def __init__(self):
        self.slots = []

    def connect(self, slot):
        self.slots.append(slot)

    def emit(self, *args):
        for slot in list(self.slots):
            slot(*args)


class _FakeMediaPlayer:
    def __init__(self):
        self.mediaStatusChanged = _FakeSignal()
        self.sources = []
        self.play_count = 0
        self.stop_count = 0

    def stop(self):
        self.stop_count += 1

    def setSource(self, url):
        self.sources.append(url.toLocalFile())

    def play(self):
        self.play_count += 1


class _ProgressiveHost:
    _progressive_voice_ready_keys = VideoTranslatorGUI._progressive_voice_ready_keys
    _ensure_progressive_voice_bar = VideoTranslatorGUI._ensure_progressive_voice_bar
    _update_progressive_voice_bar = VideoTranslatorGUI._update_progressive_voice_bar
    open_progressive_voice_preview = VideoTranslatorGUI.open_progressive_voice_preview
    _on_voice_segment_ready = VideoTranslatorGUI._on_voice_segment_ready
    play_ready_voice_segment = VideoTranslatorGUI.play_ready_voice_segment
    _play_progressive_voice_index = VideoTranslatorGUI._play_progressive_voice_index
    start_progressive_voice_sequence = VideoTranslatorGUI.start_progressive_voice_sequence
    _on_progressive_voice_media_status_changed = (
        VideoTranslatorGUI._on_progressive_voice_media_status_changed
    )
    stop_progressive_voice_sequence = VideoTranslatorGUI.stop_progressive_voice_sequence

    def __init__(self, temp_dir: Path, dialog=None):
        self._progressive_voice_ready_map = {}
        self._progressive_voice_total = 0
        self._progressive_voice_seq_active = False
        self._progressive_voice_seq_index = -1
        self._progressive_voice_bar = None
        self._progressive_voice_media_status_bound = False
        self._selected_segment_index = -1
        self.current_translated_segments = [{} for _ in range(8)]
        self.pipeline_controller = SimpleNamespace(progress_dialog=dialog)
        self.audio_preview_player = _FakeMediaPlayer()
        self.play_audio_preview_file = MagicMock()
        self._temp_dir = temp_dir

    def make_wav(self, name: str) -> str:
        path = self._temp_dir / name
        path.write_bytes(b"RIFF" + b"\x00" * 40)
        return str(path)


def _make_jpeg_bytes(width: int = 64, height: int = 36) -> bytes:
    image = QImage(width, height, QImage.Format_RGB32)
    image.fill(QColor("#2b7a78"))
    buffer = QBuffer()
    buffer.open(QIODevice.WriteOnly)
    if not image.save(buffer, "JPG"):
        raise RuntimeError("Could not encode test JPEG")
    return bytes(buffer.data())


def _make_fake_export_gui(root: Path, video_path: str) -> MagicMock:
    gui = MagicMock()
    gui.workspace_root = str(root)
    gui.export_thread = None
    gui.export_progress_dialog = None
    gui._export_cancel_button = None
    gui.sequence_controller = None
    gui.subtitle_presentation_controller = None
    gui.current_project_state = None
    gui.project_service = MagicMock()
    gui.project_service.project_file.return_value = str(root / "project.json")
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
    gui.video_path_edit.text.return_value = video_path
    gui.final_output_folder_edit.text.return_value = str(root / "out")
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
    gui.get_active_segments.return_value = []
    gui.using_existing_audio_source.return_value = False
    gui.resolve_selected_audio_path.return_value = ""
    gui._resolve_preview_voice_only_audio_path.return_value = ""
    gui._music_audio_tracks.return_value = []
    gui._tts_audio_track_state.return_value = {"volume": 100.0, "muted": False}
    gui._get_audio_track_volume.return_value = 100.0
    gui._is_audio_track_muted.return_value = False
    gui.audio_a1_volume_slider.value.return_value = 100
    gui._percent_to_db.return_value = -6.0
    gui._audio_total_duration_ms.return_value = 5000
    gui.get_subtitle_export_style.return_value = {"subtitle_presentation": {"mode": "single"}}

    def temp_dir(name):
        path = root / "temp" / name
        path.mkdir(parents=True, exist_ok=True)
        return str(path)

    gui.get_project_temp_dir.side_effect = temp_dir
    return gui


class LiveExportAndProgressiveTtsUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_pipeline_progress_dialog_is_compact_and_supports_listen_ready(self):
        parent = QWidget()
        parent.resize(1000, 700)
        dlg = PipelineProgressDialog(parent)
        self.assertLessEqual(dlg.width(), 460)
        self.assertLessEqual(dlg.height(), 260)

        dlg.add_step("ai_process", "Subtitle Processing (AI)")
        dlg.add_step("voiceover", "Synthesizing AI Voiceover")
        dlg.add_step("preview", "Preparing Video Preview")
        dlg.start_step("voiceover")

        self.assertIn("Stage 2/3", dlg.current_step_label.text())
        self.assertIn("Synthesizing AI Voiceover", dlg.current_step_label.text())
        self.assertEqual(dlg.steps["voiceover"].status_label.text(), t("Processing"))
        self.assertGreaterEqual(dlg.overall_progress.value(), 33)
        self.assertTrue(dlg.footer.text())

        emitted = []
        dlg.listen_ready_requested.connect(lambda: emitted.append(True))
        dlg.set_voice_ready_count(5, 20)
        self.assertFalse(dlg.listen_ready_btn.isHidden())
        self.assertIn("5", dlg.listen_ready_btn.text())
        self.assertIn("20", dlg.listen_ready_btn.text())
        dlg.listen_ready_btn.click()
        self.assertEqual(emitted, [True])

        dlg.set_completed()
        self.assertTrue(dlg.stop_btn.isHidden())
        self.assertTrue(dlg.listen_ready_btn.isHidden())
        self.assertEqual(dlg.overall_progress.value(), 100)
        dlg.deleteLater()
        parent.deleteLater()

    def test_export_progress_dialog_live_preview_and_background_hidden_state(self):
        jpg_bytes = _make_jpeg_bytes()
        dlg = ExportProgressDialog("Exporting", t("Hide"))
        dlg.canceled.connect(dlg.hide)
        dlg.show()
        self.app.processEvents()

        self.assertTrue(dlg.set_live_preview_frame(jpg_bytes, 65.0, 125.0))
        self.app.processEvents()
        self.assertFalse(dlg.live_preview_container.isHidden())
        self.assertEqual(dlg.live_preview_time_label.text(), "01:05 / 02:05")
        self.assertFalse(dlg.live_preview_image_label.pixmap().isNull())
        self.assertFalse(dlg.live_preview_image_label.isHidden())
        self.assertTrue(dlg.set_live_preview_frame(jpg_bytes, 10.0, 3661.0))
        self.assertEqual(dlg.live_preview_time_label.text(), "00:00:10 / 01:01:01")
        self.assertTrue(dlg.set_live_preview_frame(jpg_bytes, 65.0, 125.0))

        dlg.toggle_preview_btn.click()
        self.assertTrue(dlg.live_preview_image_label.isHidden())
        self.assertEqual(dlg.toggle_preview_btn.text(), t("Show preview"))
        dlg.toggle_preview_btn.click()
        self.assertFalse(dlg.live_preview_image_label.isHidden())
        self.assertEqual(dlg.toggle_preview_btn.text(), t("Hide preview"))

        dlg.background_button.click()
        self.app.processEvents()
        self.assertTrue(dlg.is_hidden_to_background())
        self.assertFalse(dlg.isVisible())

        host = SimpleNamespace(
            export_progress_dialog=dlg,
            _export_progress_messages=[],
            progress_bar=QProgressBar(),
        )
        host._ensure_export_progress_dialog = lambda: dlg
        VideoTranslatorGUI.on_export_progress(host, 50, "Encoding")
        self.app.processEvents()
        self.assertFalse(dlg.isVisible(), "Hidden export dialog must stay hidden during progress updates")

        dlg.reset_background_hidden()
        self.assertFalse(dlg.is_hidden_to_background())
        VideoTranslatorGUI.on_export_progress(host, 60, "Encoding")
        self.app.processEvents()
        self.assertTrue(dlg.isVisible())
        dlg.close()
        dlg.deleteLater()

    def test_export_final_video_disk_space_warning_cancel_and_continue(self):
        for proceed in (False, True):
            with self.subTest(proceed=proceed), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                video = root / "input.mp4"
                video.write_bytes(b"fake-video")
                gui = _make_fake_export_gui(root, str(video))
                controller = PreviewController(gui)
                out_path = str(root / "out" / "result.mp4")

                box = MagicMock()
                continue_btn = object()
                cancel_btn = object()
                box.addButton.side_effect = [continue_btn, cancel_btn]
                box.clickedButton.return_value = continue_btn if proceed else cancel_btn
                msg_cls = MagicMock(return_value=box)

                with patch.object(controller, "_confirm_export_summary", return_value=("medium", False)), \
                        patch("ui.controllers.preview_controller.QFileDialog.getSaveFileName", return_value=(out_path, "")), \
                        patch("ui.controllers.preview_controller.QMessageBox", msg_cls), \
                        patch(
                            "ui.controllers.preview_controller.estimate_export_disk_requirements",
                            return_value={"ok": False, "warning_summary": "Not enough free space"},
                        ) as estimate, \
                        patch("ui.controllers.preview_controller.FinalExportWorker") as worker_cls:
                    controller.export_final_video()

                estimate.assert_called_once()
                kwargs = estimate.call_args.kwargs
                self.assertEqual(kwargs["video_path"], str(video))
                self.assertEqual(kwargs["output_path"], out_path)
                self.assertEqual(kwargs["duration_s"], 5.0)
                self.assertEqual(kwargs["video_quality"], "medium")
                box.setDefaultButton.assert_called_once_with(cancel_btn)
                self.assertIn("Not enough free space", box.setText.call_args.args[0])
                if proceed:
                    worker_cls.assert_called_once()
                    gui.export_btn.setEnabled.assert_called_with(False)
                else:
                    worker_cls.assert_not_called()

    def test_progressive_tts_ready_map_single_playback_and_sequential_advance(self):
        with tempfile.TemporaryDirectory() as tmp:
            dlg = PipelineProgressDialog()
            host = _ProgressiveHost(Path(tmp), dialog=dlg)
            wav0 = host.make_wav("cue0.wav")
            wav2 = host.make_wav("cue2.wav")
            wav5 = host.make_wav("cue5.wav")

            host._on_voice_segment_ready(0, wav0, 6)
            host._on_voice_segment_ready(2, wav2, 6)
            host._on_voice_segment_ready(5, wav5, 6)

            self.assertEqual(host._progressive_voice_ready_map, {0: wav0, 2: wav2, 5: wav5})
            self.assertEqual(host.current_translated_segments[0]["_wav_path"], wav0)
            self.assertEqual(host.current_translated_segments[2]["_wav_path"], wav2)
            self.assertIn("3", dlg.listen_ready_btn.text())
            self.assertIn("6", dlg.listen_ready_btn.text())

            with patch("ui.main_window.SegmentAudioPreviewWorker") as preview_worker_cls:
                self.assertTrue(host.play_ready_voice_segment(2))
            preview_worker_cls.assert_not_called()
            host.play_audio_preview_file.assert_called_once_with(wav2)

            host._ensure_progressive_voice_bar()
            host._selected_segment_index = 0
            self.assertTrue(host.start_progressive_voice_sequence())
            self.assertTrue(host._progressive_voice_seq_active)
            self.assertEqual(host._progressive_voice_seq_index, 0)
            self.assertEqual(Path(host.audio_preview_player.sources[-1]), Path(wav0).resolve())
            self.assertIn("#1", host._progressive_voice_status_label.text())

            host._on_progressive_voice_media_status_changed(QMediaPlayer.EndOfMedia)
            self.assertEqual(host._progressive_voice_seq_index, 2)
            self.assertEqual(Path(host.audio_preview_player.sources[-1]), Path(wav2).resolve())
            self.assertIn("#3", host._progressive_voice_status_label.text())

            host._on_progressive_voice_media_status_changed(QMediaPlayer.EndOfMedia)
            self.assertEqual(host._progressive_voice_seq_index, 5)
            self.assertEqual(Path(host.audio_preview_player.sources[-1]), Path(wav5).resolve())
            self.assertIn("#6", host._progressive_voice_status_label.text())

            stops_before = host.audio_preview_player.stop_count
            host._on_progressive_voice_media_status_changed(QMediaPlayer.EndOfMedia)
            self.assertFalse(host._progressive_voice_seq_active)
            self.assertEqual(host._progressive_voice_seq_index, -1)
            self.assertGreater(host.audio_preview_player.stop_count, stops_before)
            self.assertEqual(
                host._progressive_voice_status_label.text(),
                t("Ready to listen: {ready}/{total}", ready=3, total=6),
            )
            if host._progressive_voice_bar is not None:
                host._progressive_voice_bar.deleteLater()
            dlg.deleteLater()


if __name__ == "__main__":
    unittest.main()
