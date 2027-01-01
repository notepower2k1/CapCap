import os
import sys
import tempfile
import unittest
import wave
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, patch

import numpy as np
import soundfile as sf

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "app"), str(ROOT / "ui")]

from PySide6.QtWidgets import QApplication

from ui.controllers.preview_controller import PreviewController
from ui.i18n import t


def _write_sine_wav(path: Path, seconds: float = 1.0, freq: float = 440.0, amp: float = 0.3, sr: int = 16000) -> str:
    t = np.linspace(0.0, seconds, int(round(seconds * sr)), endpoint=False, dtype=np.float32)
    samples = (amp * np.sin(2.0 * np.pi * freq * t)).astype(np.float32)
    sf.write(str(path), samples, sr)
    return str(path)


def _make_fake_gui(root: Path, video_path: str, *, mode: str = "both") -> MagicMock:
    gui = MagicMock()
    gui.workspace_root = str(root)
    gui.export_thread = None
    gui.quick_preview_thread = None
    gui.preview_thread = None
    gui.frame_preview_thread = None
    gui._frame_preview_running = False
    gui._pending_auto_frame_preview = False
    gui._show_dialog_on_frame_preview = False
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
    gui.last_preview_video_path = ""
    gui.last_exact_preview_5s_path = ""
    gui.last_exact_preview_frame_path = ""
    gui.last_styled_preview_path = ""
    gui.last_styled_preview_signature = ""
    gui._export_cancel_button = None
    gui.translated_text.toPlainText.return_value = ""
    gui.video_path_edit.text.return_value = video_path
    gui.final_output_folder_edit.text.return_value = str(root / "out")
    gui.get_output_mode_key.return_value = mode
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
    gui.has_active_overlay_layers.return_value = False
    gui.get_active_segments.return_value = []
    gui.using_existing_audio_source.return_value = False
    gui.resolve_selected_audio_path.return_value = ""
    gui._resolve_preview_voice_only_audio_path.return_value = ""
    gui._resolve_preview_original_audio_path.return_value = video_path
    gui._music_audio_tracks.return_value = []
    gui._tts_audio_track_state.return_value = {"volume": 100.0, "muted": False}
    gui._get_audio_track_volume.return_value = 100.0
    gui._is_audio_track_muted.return_value = False
    gui.audio_a1_volume_slider.value.return_value = 100
    gui.audio_a2_volume_slider.value.return_value = 100
    gui._percent_to_db.side_effect = lambda pct: -60.0 if pct <= 0 else float(20.0 * np.log10(pct / 100.0))
    gui._audio_total_duration_ms.return_value = 1000
    gui._audio_ducking_enabled.return_value = False
    gui._audio_ducking_db.return_value = -10.0
    gui._audio_ducking_segments.return_value = []
    gui.media_player.position.return_value = 0
    gui.media_player.timeline_position_ms.return_value = 0
    gui.media_player.duration.return_value = 1000
    gui._subtitle_render_dimensions.return_value = (1280, 720)
    gui.get_subtitle_export_style.return_value = {"subtitle_presentation": {"mode": "single"}}

    def temp_dir(name):
        path = root / "temp" / name
        path.mkdir(parents=True, exist_ok=True)
        return str(path)

    def temp_path(folder, filename, create_parent=False):
        path = root / "temp" / folder / filename
        if create_parent:
            path.parent.mkdir(parents=True, exist_ok=True)
        return str(path)

    gui.get_project_temp_dir.side_effect = temp_dir
    gui.get_project_temp_path.side_effect = temp_path
    return gui


class EditOnlyControllerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.video = str(self.root / "input.mp4")
        Path(self.video).write_bytes(b"fake-video")
        self.orig_wav = _write_sine_wav(self.root / "orig.wav", seconds=1.0, freq=220.0, amp=0.2)
        self.music_wav = _write_sine_wav(self.root / "music.wav", seconds=1.0, freq=660.0, amp=0.2)
        self.voice_wav = _write_sine_wav(self.root / "voice.wav", seconds=1.0, freq=880.0, amp=0.3)

    def tearDown(self):
        self._tmp.cleanup()

    def test_edit_only_export_in_both_and_voice_modes_skips_srt_ass_and_settings_mutation(self):
        stale_ass = self.root / "stale.ass"
        stale_ass.write_text("[Script Info]\n", encoding="utf-8")
        dummy_srt = self.root / "empty_export.srt"
        dummy_srt.write_text("", encoding="utf-8")
        presentation_cfg = {"mode": "bilingual", "secondary_segments": [], "secondary_initialized": False}
        original_style = {"font_size": 24, "subtitle_presentation": presentation_cfg}

        for mode in ("both", "voice", "subtitle"):
            with self.subTest(mode=mode):
                gui = _make_fake_gui(self.root, self.video, mode=mode)
                gui.live_preview_ass_path = str(stale_ass)
                gui.last_translated_srt_path = str(dummy_srt)
                gui.subtitle_presentation_controller = SimpleNamespace(
                    cfg=presentation_cfg,
                    busy=False,
                    validate_export=Mock(side_effect=AssertionError("stale bilingual must not validate")),
                )
                gui.get_subtitle_export_style.return_value = original_style
                gui._is_audio_track_muted.return_value = False
                gui._get_audio_track_volume.return_value = 50.0
                gui.audio_a1_volume_slider.value.return_value = 50
                controller = PreviewController(gui)
                out_path = str(self.root / f"out_{mode}.mp4")

                with patch.object(controller, "_video_has_audio_stream", return_value=True), \
                        patch.object(controller, "_prepare_current_export_srt") as prep_srt, \
                        patch.object(controller, "_confirm_export_summary", return_value=("medium", False)), \
                        patch("ui.controllers.preview_controller.QFileDialog.getSaveFileName", return_value=(out_path, "")) as save_dlg, \
                        patch("ui.controllers.preview_controller.QMessageBox.warning") as warn, \
                        patch("ui.controllers.preview_controller.FinalExportWorker") as worker_cls:
                    controller.export_final_video()

                warn.assert_not_called()
                prep_srt.assert_not_called()
                gui.sync_live_subtitle_preview.assert_not_called()
                self.assertTrue(save_dlg.call_args.args[2].endswith("_edited.mp4"))
                worker_cls.assert_called_once()
                kw = worker_cls.call_args.kwargs
                self.assertEqual(kw["mode"], "subtitle")
                self.assertEqual(kw["srt_path"], "")
                self.assertEqual(kw["ass_path"], "")
                self.assertEqual(kw["audio_path"], "")
                self.assertEqual(kw["subtitle_style"]["subtitle_presentation"], {"mode": "none"})
                self.assertAlmostEqual(kw["original_audio_gain_db"], 20.0 * np.log10(0.5), places=3)
                # Ensure GUI/original dicts were not mutated.
                self.assertEqual(presentation_cfg["mode"], "bilingual")
                self.assertIs(original_style["subtitle_presentation"], presentation_cfg)
                self.assertEqual(gui.last_translated_srt_path, str(dummy_srt))
                self.assertEqual(gui.processed_artifacts, {})

    def test_edit_only_export_silent_video_succeeds_without_warnings(self):
        gui = _make_fake_gui(self.root, self.video, mode="both")
        controller = PreviewController(gui)
        out_path = str(self.root / "silent_edited.mp4")

        with patch.object(controller, "_video_has_audio_stream", return_value=False), \
                patch.object(controller, "_confirm_export_summary", return_value=("medium", False)), \
                patch("ui.controllers.preview_controller.QFileDialog.getSaveFileName", return_value=(out_path, "")), \
                patch("ui.controllers.preview_controller.QMessageBox.warning") as warn, \
                patch("ui.controllers.preview_controller.FinalExportWorker") as worker_cls:
            controller.export_final_video()

        warn.assert_not_called()
        kw = worker_cls.call_args.kwargs
        self.assertEqual(kw["mode"], "subtitle")
        self.assertEqual(kw["srt_path"], "")
        self.assertEqual(kw["ass_path"], "")
        self.assertEqual(kw["audio_path"], "")
        self.assertEqual(kw["subtitle_style"]["subtitle_presentation"], {"mode": "none"})

    def test_music_layer_without_voice_mixes_in_all_modes_and_retains_a1(self):
        for mode in ("subtitle", "voice", "both"):
            with self.subTest(mode=mode):
                gui = _make_fake_gui(self.root, self.video, mode=mode)
                gui._resolve_preview_original_audio_path.return_value = self.orig_wav
                gui._music_audio_tracks.return_value = [
                    {"path": self.music_wav, "start": 0.0, "end": 1.0, "volume": 50.0, "muted": False}
                ]
                gui.resolve_selected_audio_path.return_value = self.music_wav
                controller = PreviewController(gui)
                out_path = str(self.root / f"music_{mode}.mp4")

                with patch.object(controller, "_video_has_audio_stream", return_value=True), \
                        patch.object(controller, "_confirm_export_summary", return_value=("medium", False)), \
                        patch("ui.controllers.preview_controller.QFileDialog.getSaveFileName", return_value=(out_path, "")), \
                        patch("ui.controllers.preview_controller.QMessageBox.warning") as warn, \
                        patch("ui.controllers.preview_controller.FinalExportWorker") as worker_cls:
                    controller.export_final_video()

                warn.assert_not_called()
                kw = worker_cls.call_args.kwargs
                self.assertEqual(kw["mode"], "voice")
                self.assertEqual(kw["srt_path"], "")
                self.assertEqual(kw["ass_path"], "")
                self.assertEqual(kw["subtitle_style"]["subtitle_presentation"], {"mode": "none"})
                mixed_path = kw["audio_path"]
                self.assertTrue(os.path.isfile(mixed_path))
                self.assertNotEqual(os.path.abspath(mixed_path), os.path.abspath(self.music_wav))
                data, sr = sf.read(mixed_path)
                self.assertGreater(float(np.max(np.abs(data))), 0.21)
                self.assertEqual(sr, 16000)

    def test_music_layer_with_silent_source_video_ignores_silent_a1_and_mixes_music(self):
        gui = _make_fake_gui(self.root, self.video, mode="subtitle")
        gui._resolve_preview_original_audio_path.return_value = self.video
        gui._music_audio_tracks.return_value = [
            {"path": self.music_wav, "start": 0.0, "end": 1.0, "volume": 100.0, "muted": False}
        ]
        gui.resolve_selected_audio_path.return_value = self.music_wav
        controller = PreviewController(gui)

        with patch.object(controller, "_video_has_audio_stream", return_value=False):
            mixed_path = controller._regenerate_mixed_audio_with_current_volumes("economy")

        self.assertTrue(os.path.isfile(mixed_path))
        data, _ = sf.read(mixed_path)
        self.assertGreater(float(np.max(np.abs(data))), 0.1)

    def test_music_layer_with_real_subtitles_in_subtitle_mode_promotes_to_both(self):
        srt_path = self.root / "real.srt"
        srt_path.write_text("1\n00:00:00,000 --> 00:00:01,000\nHello\n", encoding="utf-8")
        gui = _make_fake_gui(self.root, self.video, mode="subtitle")
        gui.current_translated_segments = [{"start": 0.0, "end": 1.0, "text": "Hello"}]
        gui.get_active_segments.return_value = gui.current_translated_segments
        gui.last_translated_srt_path = str(srt_path)
        gui._resolve_preview_original_audio_path.return_value = self.orig_wav
        gui._music_audio_tracks.return_value = [
            {"path": self.music_wav, "start": 0.0, "end": 1.0, "volume": 50.0, "muted": False}
        ]
        gui.resolve_selected_audio_path.return_value = self.music_wav
        controller = PreviewController(gui)

        with patch.object(controller, "_video_has_audio_stream", return_value=True), \
                patch.object(controller, "_prepare_current_export_srt", return_value=str(srt_path)), \
                patch.object(controller, "_confirm_export_summary", return_value=("medium", False)), \
                patch("ui.controllers.preview_controller.QFileDialog.getSaveFileName", return_value=(str(self.root / "sub_music.mp4"), "")), \
                patch("ui.controllers.preview_controller.QMessageBox.warning") as warn, \
                patch("ui.controllers.preview_controller.FinalExportWorker") as worker_cls:
            controller.export_final_video()

        warn.assert_not_called()
        kw = worker_cls.call_args.kwargs
        self.assertEqual(kw["mode"], "both")
        self.assertEqual(kw["srt_path"], str(srt_path))
        self.assertTrue(os.path.isfile(kw["audio_path"]))

    def test_explicit_existing_audio_source_is_respected(self):
        gui = _make_fake_gui(self.root, self.video, mode="both")
        gui.using_existing_audio_source.return_value = True
        gui.resolve_selected_audio_path.return_value = self.voice_wav
        controller = PreviewController(gui)

        with patch.object(controller, "_video_has_audio_stream", return_value=True), \
                patch.object(controller, "_confirm_export_summary", return_value=("medium", False)), \
                patch("ui.controllers.preview_controller.QFileDialog.getSaveFileName", return_value=(str(self.root / "explicit.mp4"), "")), \
                patch("ui.controllers.preview_controller.FinalExportWorker") as worker_cls:
            controller.export_final_video()

        kw = worker_cls.call_args.kwargs
        self.assertEqual(kw["mode"], "voice")
        self.assertEqual(kw["audio_path"], self.voice_wav)
        self.assertEqual(kw["srt_path"], "")
        self.assertEqual(kw["ass_path"], "")
        self.assertEqual(kw["subtitle_style"]["subtitle_presentation"], {"mode": "none"})

    def test_real_bilingual_project_still_validates_and_blocks_missing_secondary(self):
        gui = _make_fake_gui(self.root, self.video, mode="both")
        gui.current_segments = [{"start": 0.0, "end": 1.0, "text": "Source"}]
        gui.get_active_segments.return_value = gui.current_segments
        gui.subtitle_presentation_controller = SimpleNamespace(
            cfg={"mode": "bilingual", "secondary_segments": [], "secondary_initialized": True},
            busy=False,
            validate_export=Mock(side_effect=ValueError("Secondary subtitles are empty.")),
        )
        controller = PreviewController(gui)

        with patch.object(controller, "_video_has_audio_stream", return_value=True), \
                patch("ui.controllers.preview_controller.QMessageBox.warning") as warn, \
                patch("ui.controllers.preview_controller.FinalExportWorker") as worker_cls:
            controller.export_final_video()

        warn.assert_called_once()
        self.assertIn("Secondary subtitles are empty.", warn.call_args.args[2])
        worker_cls.assert_not_called()

    def test_real_dubbing_muted_in_voice_mode_warns_instead_of_silent_fallback(self):
        gui = _make_fake_gui(self.root, self.video, mode="voice")
        gui._resolve_preview_voice_only_audio_path.return_value = self.voice_wav
        gui._tts_audio_track_state.return_value = {"volume": 100.0, "muted": True}
        gui._get_audio_track_volume.return_value = 0.0
        gui._is_audio_track_muted.return_value = True
        controller = PreviewController(gui)

        with patch.object(controller, "_video_has_audio_stream", return_value=True), \
                patch("ui.controllers.preview_controller.QMessageBox.warning") as warn, \
                patch("ui.controllers.preview_controller.FinalExportWorker") as worker_cls:
            controller.export_final_video()

        warn.assert_called_once()
        self.assertIn(t("No active audio track is ready. Generate the voice or add a Music Layer, then check Track Volumes."), warn.call_args.args[2])
        worker_cls.assert_not_called()

    def test_real_subtitle_project_with_missing_srt_warns_and_aborts(self):
        gui = _make_fake_gui(self.root, self.video, mode="subtitle")
        gui.current_translated_segments = [{"start": 0.0, "end": 1.0, "text": "Translated"}]
        gui.get_active_segments.return_value = gui.current_translated_segments
        controller = PreviewController(gui)

        with patch.object(controller, "_video_has_audio_stream", return_value=True), \
                patch.object(controller, "_prepare_current_export_srt", return_value=""), \
                patch("ui.controllers.preview_controller.QMessageBox.warning") as warn, \
                patch("ui.controllers.preview_controller.FinalExportWorker") as worker_cls:
            controller.export_final_video()

        warn.assert_called_once()
        self.assertIn(t("Translated subtitle file not found. Translate or import an SRT first."), warn.call_args.args[2])
        worker_cls.assert_not_called()

    def test_fast_preview_edit_only_and_music_modes_skip_srt_ass(self):
        gui = _make_fake_gui(self.root, self.video, mode="both")
        controller = PreviewController(gui)

        with patch.object(controller, "_video_has_audio_stream", return_value=True), \
                patch.object(controller, "_resolve_output_canvas_dimensions", return_value=(1280, 720)), \
                patch.object(controller, "_source_video_dimensions", return_value=(1280, 720)), \
                patch.object(controller, "build_subtitle_preview_srt") as build_srt, \
                patch.object(controller, "_build_fast_preview_subtitle_ass") as build_ass, \
                patch("ui.controllers.preview_controller.QFileDialog.getExistingDirectory", return_value=str(self.root)), \
                patch("ui.controllers.preview_controller.QMessageBox.warning") as warn, \
                patch("ui.controllers.preview_controller.QuickPreviewWorker") as worker_cls:
            controller.preview_five_seconds()

        warn.assert_not_called()
        build_srt.assert_not_called()
        build_ass.assert_not_called()
        kw = worker_cls.call_args.kwargs
        self.assertEqual(kw["mode"], "subtitle")
        self.assertEqual(kw["srt_path"], "")
        self.assertEqual(kw["ass_path"], "")
        self.assertEqual(kw["subtitle_style"]["subtitle_presentation"], {"mode": "none"})

        # Now add a music layer without voice while mode is "subtitle"
        gui.quick_preview_thread = None
        gui._resolve_preview_original_audio_path.return_value = self.orig_wav
        gui.get_output_mode_key.return_value = "subtitle"
        gui._music_audio_tracks.return_value = [
            {"path": self.music_wav, "start": 0.0, "end": 1.0, "volume": 60.0, "muted": False}
        ]
        gui.resolve_selected_audio_path.return_value = self.music_wav
        with patch.object(controller, "_video_has_audio_stream", return_value=True), \
                patch.object(controller, "_resolve_output_canvas_dimensions", return_value=(1280, 720)), \
                patch.object(controller, "_source_video_dimensions", return_value=(1280, 720)), \
                patch("ui.controllers.preview_controller.QFileDialog.getExistingDirectory", return_value=str(self.root)), \
                patch("ui.controllers.preview_controller.QMessageBox.warning") as warn, \
                patch("ui.controllers.preview_controller.QuickPreviewWorker") as worker_cls:
            controller.preview_five_seconds()

        warn.assert_not_called()
        kw = worker_cls.call_args.kwargs
        self.assertEqual(kw["mode"], "voice")
        self.assertTrue(os.path.isfile(kw["audio_path"]))
        self.assertEqual(kw["srt_path"], "")
        self.assertEqual(kw["ass_path"], "")
        self.assertEqual(kw["subtitle_style"]["subtitle_presentation"], {"mode": "none"})

    def test_fast_preview_real_subtitle_failure_guard(self):
        srt_path = self.root / "real.srt"
        srt_path.write_text("1\n00:00:00,000 --> 00:00:01,000\nHello\n", encoding="utf-8")
        gui = _make_fake_gui(self.root, self.video, mode="subtitle")
        gui.current_translated_segments = [{"start": 0.0, "end": 1.0, "text": "Hello"}]
        gui.get_active_segments.return_value = gui.current_translated_segments
        gui.last_translated_srt_path = str(srt_path)
        controller = PreviewController(gui)

        with patch.object(controller, "_video_has_audio_stream", return_value=True), \
                patch.object(controller, "_prepare_current_export_srt", return_value=str(srt_path)), \
                patch.object(controller, "_resolve_output_canvas_dimensions", return_value=(1280, 720)), \
                patch.object(controller, "_source_video_dimensions", return_value=(1280, 720)), \
                patch.object(controller, "build_subtitle_preview_srt", return_value=("", [])), \
                patch("ui.controllers.preview_controller.QFileDialog.getExistingDirectory", return_value=str(self.root)), \
                patch("ui.controllers.preview_controller.QMessageBox.warning") as warn, \
                patch("ui.controllers.preview_controller.QuickPreviewWorker") as worker_cls:
            controller.preview_five_seconds()

        warn.assert_called_once()
        self.assertIn(t("Could not build the 5-second subtitle preview clip."), warn.call_args.args[2])
        worker_cls.assert_not_called()

    def test_exact_frame_preview_edit_only_without_dummy_srt_and_real_subtitle_guard(self):
        gui = _make_fake_gui(self.root, self.video, mode="both")
        controller = PreviewController(gui)

        with patch.object(controller, "_video_has_audio_stream", return_value=True), \
                patch.object(controller, "_resolve_output_canvas_dimensions", return_value=(1280, 720)), \
                patch.object(controller, "build_full_active_subtitle_srt") as build_full, \
                patch("ui.controllers.preview_controller.QMessageBox.warning") as warn, \
                patch("ui.controllers.preview_controller.ExactFramePreviewWorker") as worker_cls:
            controller.start_exact_frame_preview(show_dialog=True)

        warn.assert_not_called()
        build_full.assert_not_called()
        kw = worker_cls.call_args.kwargs
        self.assertEqual(kw["srt_path"], "")
        self.assertEqual(kw["subtitle_style"]["subtitle_presentation"], {"mode": "none"})
        self.assertFalse((self.root / "temp" / "subtitles" / "empty_frame_preview.srt").exists())

        # Real subtitle project whose SRT build fails still warns
        gui._frame_preview_running = False
        gui.frame_preview_thread = None
        gui.current_translated_segments = [{"start": 0.0, "end": 1.0, "text": "Hello"}]
        gui.get_active_segments.return_value = gui.current_translated_segments
        with patch.object(controller, "_video_has_audio_stream", return_value=True), \
                patch.object(controller, "build_full_active_subtitle_srt", return_value=("", [])), \
                patch("ui.controllers.preview_controller.QMessageBox.warning") as warn, \
                patch("ui.controllers.preview_controller.ExactFramePreviewWorker") as worker_cls:
            controller.start_exact_frame_preview(show_dialog=True)

        warn.assert_called_once()
        self.assertIn(t("No active subtitle track is available for frame preview."), warn.call_args.args[2])
        worker_cls.assert_not_called()

    def test_full_preview_edit_only_live_and_music_cache_signature(self):
        gui = _make_fake_gui(self.root, self.video, mode="both")
        controller = PreviewController(gui)

        with patch.object(controller, "_video_has_audio_stream", return_value=True), \
                patch("ui.controllers.preview_controller.PreviewMuxWorker") as worker_cls:
            controller._start_video_preview()

        worker_cls.assert_not_called()
        gui.sync_live_subtitle_preview.assert_called_once()

        # Music layer without voice launches PreviewMuxWorker in voice mode with cache signature
        gui._resolve_preview_original_audio_path.return_value = self.orig_wav
        gui._music_audio_tracks.return_value = [
            {"path": self.music_wav, "start": 0.0, "end": 1.0, "volume": 50.0, "muted": False}
        ]
        gui.resolve_selected_audio_path.return_value = self.music_wav
        with patch.object(controller, "_video_has_audio_stream", return_value=True), \
                patch.object(controller, "_resolve_output_canvas_dimensions", return_value=(1280, 720)), \
                patch("ui.controllers.preview_controller.PreviewMuxWorker") as worker_cls:
            controller._start_video_preview()

        worker_cls.assert_called_once()
        args, kw = worker_cls.call_args
        self.assertEqual(kw["mode"], "voice")
        self.assertEqual(kw["srt_path"], "")
        self.assertEqual(kw["subtitle_style"]["subtitle_presentation"], {"mode": "none"})
        self.assertTrue(os.path.isfile(args[1]))

        # Cache hit reuses rendered preview without spawning a new worker.
        cached_mp4 = self.root / "cached_voice_preview.mp4"
        cached_mp4.write_bytes(b"cached")
        gui.preview_thread = None
        gui.last_styled_preview_path = str(cached_mp4)
        gui.last_styled_preview_signature = controller._build_styled_preview_signature(
            video_path=self.video,
            audio_path=args[1],
            mode="voice",
            srt_path="",
            subtitle_style=kw["subtitle_style"],
            mask_regions=[],
            logo_layers=[],
        )
        with patch.object(controller, "_video_has_audio_stream", return_value=True), \
                patch.object(controller, "_resolve_output_canvas_dimensions", return_value=(1280, 720)), \
                patch("ui.controllers.preview_controller.PreviewMuxWorker") as worker_cls2:
            controller._start_video_preview()
        worker_cls2.assert_not_called()
        gui.on_preview_ready.assert_called_once_with(
            str(cached_mp4), "", gui.last_styled_preview_signature
        )

    def test_music_only_with_muted_a1_and_original_subtitles_and_recap(self):
        # 1. Music layer with A1 muted exports music-only WAV in voice mode.
        gui = _make_fake_gui(self.root, self.video, mode="both")
        gui._resolve_preview_original_audio_path.return_value = self.orig_wav
        gui._is_audio_track_muted.return_value = True
        gui._music_audio_tracks.return_value = [
            {"path": self.music_wav, "start": 0.0, "end": 1.0, "volume": 100.0, "muted": False}
        ]
        gui.resolve_selected_audio_path.return_value = self.music_wav
        controller = PreviewController(gui)
        with patch.object(controller, "_video_has_audio_stream", return_value=True), \
                patch.object(controller, "_confirm_export_summary", return_value=("medium", False)), \
                patch("ui.controllers.preview_controller.QFileDialog.getSaveFileName", return_value=(str(self.root / "m.mp4"), "")), \
                patch("ui.controllers.preview_controller.FinalExportWorker") as worker_cls:
            controller.export_final_video()
        kw = worker_cls.call_args.kwargs
        self.assertEqual(kw["mode"], "voice")
        self.assertTrue(os.path.isfile(kw["audio_path"]))

        # 2. Original subtitle workflow stays in subtitle mode with real SRT.
        orig_srt = self.root / "orig.srt"
        orig_srt.write_text("1\n00:00:00,000 --> 00:00:01,000\nOriginal\n", encoding="utf-8")
        gui2 = _make_fake_gui(self.root, self.video, mode="both")
        gui2.current_segments = [{"start": 0.0, "end": 1.0, "text": "Original"}]
        gui2.get_active_segments.return_value = gui2.current_segments
        gui2.current_project_state = SimpleNamespace(
            project_root=str(self.root), settings={"use_original_subtitles": True}, artifacts={}
        )
        ctrl2 = PreviewController(gui2)
        with patch.object(ctrl2, "_video_has_audio_stream", return_value=True), \
                patch.object(ctrl2, "_prepare_current_export_srt", return_value=str(orig_srt)), \
                patch.object(ctrl2, "_confirm_export_summary", return_value=("medium", False)), \
                patch("ui.controllers.preview_controller.QFileDialog.getSaveFileName", return_value=(str(self.root / "o.mp4"), "")), \
                patch("ui.controllers.preview_controller.FinalExportWorker") as worker_cls:
            ctrl2.export_final_video()
        kw = worker_cls.call_args.kwargs
        self.assertEqual(kw["mode"], "subtitle")
        self.assertEqual(kw["srt_path"], str(orig_srt))

        # 3. Recap project with skipped TTS and no segments stays edit-only cleanly.
        gui3 = _make_fake_gui(self.root, self.video, mode="both")
        gui3.current_project_state = SimpleNamespace(
            project_root=str(self.root), settings={"recap_project": True, "tts_skipped": True}, artifacts={}
        )
        ctrl3 = PreviewController(gui3)
        with patch.object(ctrl3, "_video_has_audio_stream", return_value=True), \
                patch.object(ctrl3, "_confirm_export_summary", return_value=("medium", False)), \
                patch("ui.controllers.preview_controller.QFileDialog.getSaveFileName", return_value=(str(self.root / "r.mp4"), "")), \
                patch("ui.controllers.preview_controller.FinalExportWorker") as worker_cls:
            ctrl3.export_final_video()
        kw = worker_cls.call_args.kwargs
        self.assertEqual(kw["mode"], "subtitle")
        self.assertEqual(kw["srt_path"], "")
        self.assertEqual(kw["subtitle_style"]["subtitle_presentation"], {"mode": "none"})

    def test_mix_cache_key_changes_with_volume_and_mix_error_aborts(self):
        gui = _make_fake_gui(self.root, self.video, mode="voice")
        gui._resolve_preview_original_audio_path.return_value = self.orig_wav
        gui._music_audio_tracks.return_value = [
            {"path": self.music_wav, "start": 0.0, "end": 1.0, "volume": 40.0, "muted": False}
        ]
        controller = PreviewController(gui)
        with patch.object(controller, "_video_has_audio_stream", return_value=True):
            wav1 = controller._regenerate_mixed_audio_with_current_volumes("economy")
            gui._music_audio_tracks.return_value = [
                {"path": self.music_wav, "start": 0.0, "end": 1.0, "volume": 80.0, "muted": False}
            ]
            wav2 = controller._regenerate_mixed_audio_with_current_volumes("economy")
        self.assertNotEqual(wav1, wav2)
        self.assertTrue(os.path.isfile(wav1))
        self.assertTrue(os.path.isfile(wav2))

        with patch.object(controller, "_regenerate_mixed_audio_with_current_volumes", side_effect=RuntimeError("mix failed")), \
                patch.object(controller, "_video_has_audio_stream", return_value=True), \
                patch("ui.controllers.preview_controller.QMessageBox.warning") as warn, \
                patch("ui.controllers.preview_controller.FinalExportWorker") as worker_cls:
            controller.export_final_video()

        warn.assert_called_once()
        self.assertEqual(warn.call_args.args[2], "mix failed")
        worker_cls.assert_not_called()

    def test_summary_labels_for_edit_only_muted_a1_music_only_and_original_subtitles(self):
        captured = {}

        class _FakeDialog:
            def __init__(self, _parent, text, *, strip_source_metadata=False):
                captured["text"] = text
                self.selected_quality = "medium"
                self.strip_source_metadata = strip_source_metadata

            def exec(self):
                return 0  # Reject

        gui = _make_fake_gui(self.root, self.video, mode="both")
        controller = PreviewController(gui)

        # 1. Edit-only with active original audio
        with patch.object(controller, "_video_has_audio_stream", return_value=True), \
                patch.object(controller, "_probe_source_fps", return_value="30"), \
                patch.object(controller, "_resolve_export_resolution_label", return_value="1280x720"), \
                patch("ui.controllers.preview_controller.ExportSummaryDialog", _FakeDialog):
            controller._confirm_export_summary(
                video_path=self.video, output_path=str(self.root / "a_edited.mp4"), mode="subtitle", audio_path=""
            )
        self.assertIn(f"{t('Mode')}: {t('Original video (Edit only)')}", captured["text"])
        self.assertIn(f"{t('Audio Mode')}: {t('Original')}", captured["text"])
        self.assertIn(f"{t('Subtitles')}: {t('No')}", captured["text"])
        self.assertNotIn(f"{t('Language')}:", captured["text"])
        self.assertNotIn(f"{t('Voice')}:", captured["text"])

        # 2. Edit-only with muted A1 (even though slider still says 80)
        gui._is_audio_track_muted.return_value = True
        gui.audio_a1_volume_slider.value.return_value = 80
        with patch.object(controller, "_video_has_audio_stream", return_value=True), \
                patch.object(controller, "_probe_source_fps", return_value="30"), \
                patch.object(controller, "_resolve_export_resolution_label", return_value="1280x720"), \
                patch("ui.controllers.preview_controller.ExportSummaryDialog", _FakeDialog):
            controller._confirm_export_summary(
                video_path=self.video, output_path=str(self.root / "muted_edited.mp4"), mode="subtitle", audio_path=""
            )
        self.assertIn(f"{t('Audio Mode')}: {t('No Audio')}", captured["text"])
        self.assertNotIn(f"{t('Language')}:", captured["text"])

        # 3. Music only (A1 muted, no voice)
        gui._music_audio_tracks.return_value = [
            {"path": self.music_wav, "start": 0.0, "end": 1.0, "volume": 50.0, "muted": False}
        ]
        with patch.object(controller, "_video_has_audio_stream", return_value=True), \
                patch.object(controller, "_probe_source_fps", return_value="30"), \
                patch.object(controller, "_resolve_export_resolution_label", return_value="1280x720"), \
                patch("ui.controllers.preview_controller.ExportSummaryDialog", _FakeDialog):
            controller._confirm_export_summary(
                video_path=self.video, output_path=str(self.root / "music_only.mp4"), mode="voice", audio_path=self.music_wav
            )
        self.assertIn(f"{t('Mode')}: {t('Music only')}", captured["text"])
        self.assertIn(f"{t('Audio Mode')}: {t('Music')}", captured["text"])
        self.assertNotIn(f"{t('Language')}:", captured["text"])
        self.assertNotIn(f"{t('Voice')}:", captured["text"])
        self.assertNotIn(f"{t('Audio Processing')}:", captured["text"])

        # 3b. No bogus music credit when mode is subtitle and no mixed audio_path is used
        with patch.object(controller, "_video_has_audio_stream", return_value=True), \
                patch.object(controller, "_probe_source_fps", return_value="30"), \
                patch.object(controller, "_resolve_export_resolution_label", return_value="1280x720"), \
                patch("ui.controllers.preview_controller.ExportSummaryDialog", _FakeDialog):
            controller._confirm_export_summary(
                video_path=self.video, output_path=str(self.root / "no_bogus_music.mp4"), mode="subtitle", audio_path=""
            )
        self.assertIn(f"{t('Mode')}: {t('Original video (Edit only)')}", captured["text"])
        self.assertNotIn("Music", captured["text"])

        # 4. Original subtitle workflow reports Subtitles: Yes and shows Language
        gui._music_audio_tracks.return_value = []
        gui._is_audio_track_muted.return_value = False
        gui.current_segments = [{"start": 0.0, "end": 1.0, "text": "Original line"}]
        gui.get_active_segments.return_value = gui.current_segments
        gui.current_project_state = SimpleNamespace(settings={"use_original_subtitles": True}, artifacts={})
        with patch.object(controller, "_video_has_audio_stream", return_value=True), \
                patch.object(controller, "_probe_source_fps", return_value="30"), \
                patch.object(controller, "_resolve_export_resolution_label", return_value="1280x720"), \
                patch("ui.controllers.preview_controller.ExportSummaryDialog", _FakeDialog):
            controller._confirm_export_summary(
                video_path=self.video, output_path=str(self.root / "orig_sub.mp4"), mode="subtitle", audio_path=""
            )
        self.assertIn(f"{t('Mode')}: {t('Subtitle only')}", captured["text"])
        self.assertIn(f"{t('Subtitles')}: {t('Yes')}", captured["text"])
        self.assertIn(f"{t('Language')}:", captured["text"])

    def test_a1_track_zero_volume_overrides_slider_for_active_and_gain(self):
        gui = _make_fake_gui(self.root, self.video, mode="subtitle")
        gui._is_audio_track_muted.return_value = False
        gui._get_audio_track_volume.return_value = 0.0
        gui.audio_a1_volume_slider.value.return_value = 100
        controller = PreviewController(gui)
        with patch.object(controller, "_video_has_audio_stream", return_value=True):
            self.assertFalse(controller._a1_track_is_active(self.video))
        self.assertEqual(controller._original_audio_gain_db_for_render("subtitle"), -60.0)

    def test_zero_audio_probes_on_live_exact_and_quick_edit_only_previews(self):
        gui = _make_fake_gui(self.root, self.video, mode="both")
        controller = PreviewController(gui)

        with patch.object(controller, "_video_has_audio_stream", side_effect=AssertionError("must not probe audio")), \
                patch.object(controller, "_resolve_output_canvas_dimensions", return_value=(1280, 720)), \
                patch.object(controller, "_source_video_dimensions", return_value=(1280, 720)), \
                patch("ui.controllers.preview_controller.QFileDialog.getExistingDirectory", return_value=str(self.root)), \
                patch("ui.controllers.preview_controller.PreviewMuxWorker") as mux_cls, \
                patch("ui.controllers.preview_controller.ExactFramePreviewWorker") as frame_cls, \
                patch("ui.controllers.preview_controller.QuickPreviewWorker") as quick_cls:
            controller._start_video_preview()
            controller.start_exact_frame_preview(show_dialog=True)
            controller.preview_five_seconds()

        mux_cls.assert_not_called()
        gui.sync_live_subtitle_preview.assert_called_once()
        gui.sync_preview_audio_track_to_output.assert_called_once_with(apply_to_player=True, force=True)
        self.assertEqual(frame_cls.call_args.kwargs["srt_path"], "")
        self.assertEqual(frame_cls.call_args.kwargs["subtitle_style"]["subtitle_presentation"], {"mode": "none"})
        self.assertEqual(quick_cls.call_args.kwargs["mode"], "subtitle")
        self.assertEqual(quick_cls.call_args.kwargs["srt_path"], "")
        self.assertEqual(quick_cls.call_args.kwargs["subtitle_style"]["subtitle_presentation"], {"mode": "none"})

    def test_explicit_mode_none_and_widget_text_do_not_force_subtitles(self):
        srt_path = self.root / "real.srt"
        srt_path.write_text("1\n00:00:00,000 --> 00:00:01,000\nHello\n", encoding="utf-8")

        # 1. Explicit subtitle_presentation mode == "none" overrides existing segments and SRT.
        gui = _make_fake_gui(self.root, self.video, mode="both")
        gui.current_translated_segments = [{"start": 0.0, "end": 1.0, "text": "Hello"}]
        gui.get_active_segments.return_value = gui.current_translated_segments
        gui.last_translated_srt_path = str(srt_path)
        gui.subtitle_presentation_controller = SimpleNamespace(
            cfg={"mode": "none"},
            busy=False,
            validate_export=Mock(side_effect=AssertionError("mode none must not validate")),
        )
        controller = PreviewController(gui)
        with patch.object(controller, "_confirm_export_summary", return_value=("medium", False)), \
                patch("ui.controllers.preview_controller.QFileDialog.getSaveFileName", return_value=(str(self.root / "none.mp4"), "")), \
                patch("ui.controllers.preview_controller.FinalExportWorker") as worker_cls:
            controller.export_final_video()
        kw = worker_cls.call_args.kwargs
        self.assertEqual(kw["mode"], "subtitle")
        self.assertEqual(kw["srt_path"], "")
        self.assertEqual(kw["ass_path"], "")
        self.assertEqual(kw["subtitle_style"]["subtitle_presentation"], {"mode": "none"})

        # 2. Arbitrary widget text alone without segments or SRT stays edit-only.
        gui2 = _make_fake_gui(self.root, self.video, mode="both")
        gui2.translated_text.toPlainText.return_value = "stray text in widget"
        ctrl2 = PreviewController(gui2)
        with patch.object(ctrl2, "_confirm_export_summary", return_value=("medium", False)), \
                patch("ui.controllers.preview_controller.QFileDialog.getSaveFileName", return_value=(str(self.root / "text_only.mp4"), "")), \
                patch("ui.controllers.preview_controller.FinalExportWorker") as worker_cls:
            ctrl2.export_final_video()
        kw = worker_cls.call_args.kwargs
        self.assertEqual(kw["mode"], "subtitle")
        self.assertEqual(kw["srt_path"], "")
        self.assertEqual(kw["subtitle_style"]["subtitle_presentation"], {"mode": "none"})

    def test_source_edits_without_subtitles_create_no_dummy_srt(self):
        gui = _make_fake_gui(self.root, self.video, mode="both")
        gui.timeline = SimpleNamespace(source_tracks_edited=True, _timeline=None, duration=1000)
        plan = {"duration": 1.0, "video": [{"start": 0.0, "end": 1.0, "source_start": 0.0}], "audio": []}
        gui.source_edits = SimpleNamespace(plan=lambda: plan)
        controller = PreviewController(gui)
        with patch.object(controller, "_confirm_export_summary", return_value=("medium", False)), \
                patch("ui.controllers.preview_controller.QFileDialog.getSaveFileName", return_value=(str(self.root / "edited.mp4"), "")), \
                patch("ui.controllers.preview_controller.FinalExportWorker") as worker_cls:
            controller.export_final_video()
        kw = worker_cls.call_args.kwargs
        self.assertEqual(kw["mode"], "subtitle")
        self.assertEqual(kw["srt_path"], "")
        self.assertEqual(kw["ass_path"], "")
        self.assertEqual(kw["subtitle_style"]["subtitle_presentation"], {"mode": "none"})
        self.assertFalse((self.root / "temp" / "subtitles" / "empty_export.srt").exists())


if __name__ == "__main__":
    unittest.main()
