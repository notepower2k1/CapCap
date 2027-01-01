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

from PySide6.QtCore import QBuffer, QCoreApplication, QEvent, QIODevice, Qt
from PySide6.QtGui import QColor, QImage
from PySide6.QtMultimedia import QMediaPlayer
from PySide6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from ui.controllers.preview_controller import PreviewController
from ui.i18n import VI_TRANSLATIONS, t
from ui.main_window import VideoTranslatorGUI
from ui.widgets.progress_dialog import ExportProgressDialog, PipelineProgressDialog
from ui.widgets.translation_progress_dialog import TranslationProgressDialog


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
    _is_qt_object_valid = staticmethod(VideoTranslatorGUI._is_qt_object_valid)
    _clear_progressive_voice_bar_refs = VideoTranslatorGUI._clear_progressive_voice_bar_refs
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

        self.assertIn(
            t("Stage {index}/{total}: {name}", index=2, total=3, name="Synthesizing AI Voiceover"),
            dlg.current_step_label.text(),
        )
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

    def test_pipeline_progress_dialog_grows_without_bottom_clipping_and_clamps_to_screen(self):
        screen = QApplication.primaryScreen()
        avail = screen.availableGeometry()

        parent = QWidget()
        parent.resize(1000, 700)
        # Push the parent window past the bottom edge of the available screen.
        parent.move(avail.left(), avail.top() + max(0, avail.height() - 200))
        parent.show()
        self.app.processEvents()

        dlg = PipelineProgressDialog(parent)
        dlg.add_step("ai_process", "Subtitle Processing (AI)")
        dlg.add_step("voiceover", "Synthesizing AI Voiceover")
        dlg.add_step("preview", "Preparing Video Preview")
        dlg.start_step("voiceover")
        dlg.footer.setText(
            "Translating subtitles: a long multi-line status message that "
            "wraps across several lines in the compact footer label and must "
            "not clip the action buttons at the bottom of the dialog."
        )
        dlg.set_voice_ready_count(5, 20)
        dlg.show()
        self.app.processEvents()
        self.app.processEvents()

        self.assertLessEqual(dlg.height(), 260)
        frame_rect = dlg.main_frame.rect()
        for button in (dlg.stop_btn, dlg.dismiss_btn, dlg.listen_ready_btn):
            self.assertTrue(button.isVisible())
            geom = button.geometry()
            self.assertGreaterEqual(geom.top(), 0)
            self.assertLessEqual(
                geom.bottom(),
                frame_rect.bottom(),
                msg=f"{button.text()} is clipped at the bottom: {geom} vs {frame_rect}",
            )
            self.assertTrue(button.isVisible())
        self.assertLessEqual(
            dlg.frameGeometry().bottom(),
            avail.bottom(),
            msg=f"Dialog bottom clipped by screen: {dlg.frameGeometry()} vs {avail}",
        )

        dlg.close()
        dlg.deleteLater()
        parent.close()
        parent.deleteLater()

    def test_pipeline_progress_dialog_keeps_close_button_visible_and_places_total_time_on_new_row(self):
        parent = QWidget()
        parent.resize(1000, 700)
        parent.show()
        self.app.processEvents()

        dlg = PipelineProgressDialog(parent)
        dlg.add_step("ai_process", "Subtitle Processing (AI)")
        dlg.add_step(
            "voiceover",
            "Đang tổng hợp giọng đọc AI siêu dài để kiểm tra nút đóng không bị ẩn",
        )
        dlg.add_step("preview", "Preparing Video Preview")
        dlg.start_step("voiceover")
        dlg.show()
        self.app.processEvents()

        self.assertTrue(dlg.close_btn.isVisible())
        self.assertEqual(dlg.close_btn.width(), 24)
        self.assertLessEqual(dlg.close_btn.geometry().right(), dlg.main_frame.rect().right())
        self.assertGreaterEqual(
            dlg.close_btn.geometry().left(),
            dlg.current_step_label.geometry().right(),
        )
        self.assertGreaterEqual(
            dlg.total_time_label.geometry().top(),
            dlg.current_step_label.geometry().bottom(),
        )
        self.assertLessEqual(dlg.height(), 260)

        dlg.close()
        dlg.deleteLater()
        parent.close()
        parent.deleteLater()

    def test_translation_progress_dialog_fits_multiline_status_and_browser_hint(self):
        parent = QWidget()
        parent.resize(1000, 700)
        parent.show()
        self.app.processEvents()

        dlg = TranslationProgressDialog(parent, provider="browser_ai")
        dlg.set_status(
            "browser_ai",
            "A long multi-line status message that wraps across several lines "
            "and must keep the dialog tall enough for all footer content.",
        )
        dlg.set_progress(3, 10, message="Still translating subtitles...")
        dlg.show()
        self.app.processEvents()
        self.app.processEvents()

        self.assertGreaterEqual(
            dlg.height(),
            dlg.sizeHint().height(),
            msg=f"Dialog height {dlg.height()} is smaller than sizeHint {dlg.sizeHint().height()}",
        )

        dlg.close()
        dlg.deleteLater()
        parent.close()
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

    def test_export_progress_dialog_recenters_when_live_preview_appears_or_toggles(self):
        jpg_bytes = _make_jpeg_bytes()
        screen = QApplication.primaryScreen()
        avail = screen.availableGeometry()

        parent = QWidget()
        parent.resize(1280, 800)
        parent.move(avail.center().x() - 640, avail.center().y() - 400)
        parent.show()
        self.app.processEvents()

        dlg = ExportProgressDialog("Exporting", t("Hide"), parent=parent)
        dlg.show()
        self.app.processEvents()
        dlg.move(
            parent.frameGeometry().center().x() - dlg.width() // 2,
            parent.frameGeometry().center().y() - dlg.height() // 2,
        )
        self.app.processEvents()

        parent_center = parent.frameGeometry().center()
        height_before = dlg.height()

        self.assertTrue(dlg.set_live_preview_frame(jpg_bytes, 5.0, 30.0))
        self.app.processEvents()
        self.assertGreater(dlg.height(), height_before)
        center_after = dlg.frameGeometry().center()
        self.assertLessEqual(
            abs(center_after.y() - parent_center.y()),
            25,
            msg=f"Dialog shifted vertically: center={center_after}, parent_center={parent_center}",
        )
        self.assertLessEqual(abs(center_after.x() - parent_center.x()), 25)
        self.assertTrue(avail.contains(center_after))
        self.assertGreaterEqual(dlg.frameGeometry().top(), avail.top())
        self.assertGreaterEqual(dlg.frameGeometry().left(), avail.left())

        # Subsequent frames must not yank a dialog the user dragged.
        dlg.move(dlg.x() + 80, dlg.y() + 60)
        self.app.processEvents()
        moved_pos = dlg.pos()
        self.assertTrue(dlg.set_live_preview_frame(jpg_bytes, 6.0, 30.0))
        self.app.processEvents()
        self.assertEqual(dlg.pos(), moved_pos)

        # Hiding the preview shrinks and recenters; showing it grows and recenters.
        height_with_preview = dlg.height()
        dlg._toggle_live_preview()
        self.app.processEvents()
        self.assertLess(dlg.height(), height_with_preview)
        hidden_center = dlg.frameGeometry().center()
        self.assertLessEqual(abs(hidden_center.y() - parent_center.y()), 25)
        self.assertLessEqual(abs(hidden_center.x() - parent_center.x()), 25)

        dlg._toggle_live_preview()
        self.app.processEvents()
        self.assertGreater(dlg.height(), height_with_preview - 1)
        shown_center = dlg.frameGeometry().center()
        self.assertLessEqual(abs(shown_center.y() - parent_center.y()), 25)
        self.assertLessEqual(abs(shown_center.x() - parent_center.x()), 25)
        self.assertTrue(avail.contains(shown_center))

        dlg.close()
        dlg.deleteLater()
        parent.close()
        parent.deleteLater()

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

    def test_progressive_voice_bar_is_two_row_and_fits_320px_inspector(self):
        with tempfile.TemporaryDirectory() as tmp:
            host = _ProgressiveHost(Path(tmp))
            bar = host._ensure_progressive_voice_bar()
            self.assertIsNotNone(bar)

            outer_layout = bar.layout()
            self.assertIsInstance(outer_layout, QVBoxLayout)
            self.assertEqual(outer_layout.count(), 2)
            self.assertIs(outer_layout.itemAt(0).widget(), host._progressive_voice_status_label)
            self.assertTrue(host._progressive_voice_status_label.wordWrap())
            button_row = outer_layout.itemAt(1).layout()
            self.assertIsInstance(button_row, QHBoxLayout)
            self.assertEqual(button_row.count(), 3)
            self.assertEqual(button_row.spacing(), 4)

            self.assertEqual(VI_TRANSLATIONS["Play Ready"], "Nghe tiếp")
            self.assertEqual(VI_TRANSLATIONS["Play Selected"], "Câu chọn")
            self.assertEqual(VI_TRANSLATIONS["Stop"], "Dừng")
            host._progressive_voice_status_label.setText(
                VI_TRANSLATIONS["Ready to listen: {ready}/{total}"].format(ready=120, total=120)
            )
            host._progressive_play_ready_btn.setText(VI_TRANSLATIONS["Play Ready"])
            host._progressive_play_selected_btn.setText(VI_TRANSLATIONS["Play Selected"])
            host._progressive_stop_btn.setText(VI_TRANSLATIONS["Stop"])

            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            scroll.setFixedWidth(250)
            content = QWidget()
            content_layout = QVBoxLayout(content)
            content_layout.setContentsMargins(0, 0, 0, 0)
            content_layout.addWidget(bar)
            scroll.setWidget(content)
            scroll.show()
            bar.show()
            self.app.processEvents()

            self.assertLessEqual(bar.minimumSizeHint().width(), 250)
            self.assertEqual(scroll.horizontalScrollBar().maximum(), 0)
            viewport_width = scroll.viewport().width()
            buttons = (
                host._progressive_play_ready_btn,
                host._progressive_play_selected_btn,
                host._progressive_stop_btn,
            )
            for button in buttons:
                self.assertTrue(button.isVisible())
                self.assertGreaterEqual(button.geometry().left(), 0)
                self.assertLessEqual(
                    button.geometry().right(),
                    viewport_width,
                    msg=f"{button.text()} overflows 250px scroll viewport: {button.geometry()}",
                )
            for left_button, right_button in zip(buttons, buttons[1:]):
                self.assertLessEqual(left_button.geometry().right(), right_button.geometry().left())

            scroll.close()
            bar.deleteLater()
            scroll.deleteLater()

    def test_progressive_voice_bar_survives_segment_editor_clear_and_recovers_deleted_objects(self):
        with tempfile.TemporaryDirectory() as tmp:
            host = _ProgressiveHost(Path(tmp))

            edit_page = QWidget()
            edit_page_layout = QVBoxLayout(edit_page)
            segment_container = QWidget(edit_page)
            segment_layout = QVBoxLayout(segment_container)
            stale_row = QLabel("old row", segment_container)
            segment_layout.addWidget(stale_row)
            edit_page_layout.addWidget(segment_container, 0)
            edit_page_layout.addStretch(1)
            host.segment_editor_container = segment_container
            host.segment_editor_layout = segment_layout
            edit_page.show()
            self.app.processEvents()

            bar = host._ensure_progressive_voice_bar()
            self.assertIsNotNone(bar)
            self.assertIs(bar.parentWidget(), edit_page)
            self.assertEqual(segment_layout.indexOf(bar), -1)
            self.assertGreaterEqual(edit_page_layout.indexOf(bar), 0)

            # Simulate clear_segment_editor_rows(): the row container is wiped,
            # but the bar lives in the persistent parent layout and stays valid.
            while segment_layout.count():
                item = segment_layout.takeAt(0)
                widget = item.widget()
                if widget is not None:
                    widget.deleteLater()
            self.app.processEvents()
            self.assertTrue(host._is_qt_object_valid(bar))
            self.assertTrue(host._is_qt_object_valid(host._progressive_voice_status_label))
            host._update_progressive_voice_bar()
            self.assertIs(host._progressive_voice_bar, bar)

            # Deleted bar must not raise from updates and must be recreated.
            bar.deleteLater()
            self.app.processEvents()
            QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
            self.app.processEvents()
            self.assertFalse(host._is_qt_object_valid(bar))
            host._update_progressive_voice_bar()
            self.assertIsNone(host._progressive_voice_bar)
            self.assertIsNone(host._progressive_voice_status_label)
            recreated = host._ensure_progressive_voice_bar()
            self.assertTrue(host._is_qt_object_valid(recreated))
            self.assertIsNot(recreated, bar)
            self.assertTrue(host._is_qt_object_valid(host._progressive_voice_status_label))

            # Deleted status label is also detected and recovered cleanly.
            stale_label = host._progressive_voice_status_label
            stale_label.deleteLater()
            self.app.processEvents()
            QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
            self.app.processEvents()
            self.assertFalse(host._is_qt_object_valid(stale_label))
            host._update_progressive_voice_bar()
            self.assertIsNone(host._progressive_voice_bar)
            recreated_again = host._ensure_progressive_voice_bar()
            self.assertTrue(host._is_qt_object_valid(recreated_again))
            self.assertIsNot(recreated_again, recreated)
            self.assertTrue(host._is_qt_object_valid(host._progressive_voice_status_label))

            edit_page.close()
            edit_page.deleteLater()


if __name__ == "__main__":
    unittest.main()
