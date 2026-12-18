import json
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "ui"), str(ROOT / "app"), str(ROOT)]
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPoint, QSettings, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QPushButton, QWidget

from app.translation.orchestrator import TranslationOrchestrator
from app.translation.sample_translations import (
    is_onboarding_sample_project,
    resolve_sample_translations,
)
from onboarding import OnboardingTourOverlay as _DirectOnboardingTourOverlay
from ui.i18n import get_language, set_language, t
from ui.main_window import VideoTranslatorGUI
from ui.onboarding import (
    OnboardingStep,
    OnboardingTourOverlay,
    WelcomeOnboardingDialog,
    build_editor_onboarding_steps,
    consume_editor_onboarding_pending,
    consume_preloaded_gpu_probe,
    default_startup_io_preload,
    dismiss_onboarding,
    get_onboarding_role,
    is_launcher_onboarding_active,
    is_onboarding_completed,
    mark_experienced_user,
    prepare_onboarding_sample_video,
    run_first_run_welcome_if_needed,
    run_startup_splash,
    sample_video_asset_path,
    set_editor_onboarding_pending,
    set_preloaded_gpu_probe,
    should_show_welcome_onboarding,
    start_beginner_onboarding,
    summarize_core_resources,
)
from ui.views.launcher import LauncherWindow
from ui.views.resource_manager import open_resource_manager


def _make_isolated_settings(tmp_dir: str, name: str = "onboarding.ini") -> QSettings:
    return QSettings(str(Path(tmp_dir) / name), QSettings.IniFormat)


class OnboardingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app._capcap_test_mode = True

    def test_onboarding_state_first_run_and_experienced_flow(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            settings = _make_isolated_settings(tmp_dir, "experienced.ini")
            self.assertTrue(should_show_welcome_onboarding(settings, has_recent_projects=False))
            self.assertFalse(should_show_welcome_onboarding(settings, has_recent_projects=True))

            mark_experienced_user(settings)
            self.assertEqual(get_onboarding_role(settings), "experienced")
            self.assertTrue(is_onboarding_completed(settings))
            self.assertFalse(is_launcher_onboarding_active(settings))
            self.assertFalse(should_show_welcome_onboarding(settings, has_recent_projects=False))

            beginner_settings = _make_isolated_settings(tmp_dir, "beginner.ini")
            start_beginner_onboarding(beginner_settings)
            self.assertEqual(get_onboarding_role(beginner_settings), "beginner")
            self.assertTrue(is_launcher_onboarding_active(beginner_settings))
            self.assertFalse(is_onboarding_completed(beginner_settings))

            set_editor_onboarding_pending(True, beginner_settings)
            self.assertTrue(consume_editor_onboarding_pending(beginner_settings))
            self.assertFalse(consume_editor_onboarding_pending(beginner_settings))

            dismiss_onboarding(beginner_settings, mark_completed=True)
            self.assertFalse(is_launcher_onboarding_active(beginner_settings))
            self.assertTrue(is_onboarding_completed(beginner_settings))

    def test_prepare_onboarding_sample_video_copies_without_mutating_asset(self):
        src = sample_video_asset_path()
        self.assertTrue(os.path.isfile(src), f"Expected bundled sample video at {src}")

        with tempfile.TemporaryDirectory() as tmp_dir:
            dest = prepare_onboarding_sample_video(tmp_dir)
            self.assertTrue(os.path.isfile(dest))
            expected_parent = os.path.normpath(os.path.join(tmp_dir, "projects", "_onboarding_sample"))
            self.assertEqual(os.path.normpath(os.path.dirname(dest)), expected_parent)
            self.assertEqual(os.path.getsize(dest), os.path.getsize(src))
            self.assertNotEqual(os.path.normcase(os.path.abspath(dest)), os.path.normcase(os.path.abspath(src)))

    def test_summarize_core_resources_ready_and_missing(self):
        ready_service = SimpleNamespace(
            is_resource_installed=lambda key: True,
            is_sensevoice_runtime_ready=lambda: True,
        )
        summary_ready = summarize_core_resources(ready_service)
        self.assertTrue(summary_ready["all_ready"])
        self.assertEqual(summary_ready["missing_labels"], [])

        missing_ocr_service = SimpleNamespace(
            is_resource_installed=lambda key: key != "ocr:engine",
            is_sensevoice_runtime_ready=lambda: True,
        )
        summary_missing = summarize_core_resources(missing_ocr_service)
        self.assertFalse(summary_missing["all_ready"])
        self.assertIn("RapidOCR", summary_missing["missing_labels"])

        def _boom(*_args, **_kwargs):
            raise RuntimeError("simulated probe failure")

        failing_service = SimpleNamespace(
            is_resource_installed=_boom,
            is_sensevoice_runtime_ready=_boom,
        )
        summary_error = summarize_core_resources(failing_service)
        self.assertFalse(summary_error["all_ready"])
        self.assertEqual(
            summary_error["missing_labels"],
            ["SenseVoice ASR", "RapidOCR", "Default Vietnamese Voice"],
        )

    def test_welcome_dialog_beginner_and_experienced_choices_and_language_switch(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            isolated = _make_isolated_settings(tmp_dir)
            with patch("PySide6.QtCore.QSettings", return_value=isolated):
                original_lang = get_language(isolated)
                dlg = WelcomeOnboardingDialog()
                try:
                    lang_signals = []
                    choice_signals = []
                    dlg.language_changed.connect(lang_signals.append)
                    dlg.choice_selected.connect(choice_signals.append)

                    target_lang = "vi" if original_lang != "vi" else "en"
                    idx = dlg.language_combo.findData(target_lang)
                    self.assertGreaterEqual(idx, 0)
                    dlg.language_combo.setCurrentIndex(idx)
                    self.app.processEvents()
                    self.assertEqual(lang_signals, [target_lang])
                    self.assertEqual(get_language(isolated), target_lang)

                    dlg.beginner_btn.click()
                    self.app.processEvents()
                    self.assertEqual(dlg.selected_choice, "beginner")
                    self.assertEqual(choice_signals, ["beginner"])

                    dlg.experienced_btn.click()
                    self.app.processEvents()
                    self.assertEqual(dlg.selected_choice, "experienced")
                    self.assertEqual(choice_signals, ["beginner", "experienced"])
                finally:
                    set_language(original_lang, isolated)
                    dlg.close()
                    dlg.deleteLater()
                    self.app.processEvents()

    def test_tour_overlay_punches_click_through_hole_and_advances_steps(self):
        host = QWidget()
        host.resize(900, 650)
        btn_a = QPushButton("Step A", host)
        btn_a.setGeometry(40, 40, 140, 40)
        btn_b = QPushButton("Step B", host)
        btn_b.setGeometry(40, 200, 140, 40)
        tour = OnboardingTourOverlay(host)
        dummy_modal = QDialog()
        try:
            host.show()
            self.app.processEvents()

            steps = [
                OnboardingStep(
                    "step1",
                    "Step 1",
                    "First target",
                    action_label_key="Next →",
                ),
                OnboardingStep(
                    "step2",
                    "Step 2",
                    "Second target",
                    action_label_key="",
                ),
            ]
            targets = {"step1": btn_a, "step2": btn_b}
            tour.start(steps, target_resolver=lambda step: targets.get(step.step_id))
            self.app.processEvents()

            self.assertTrue(tour.is_active())
            self.assertTrue(tour.backdrop.isVisible())
            self.assertTrue(tour.card.isVisible())
            self.assertEqual(tour.active_step().step_id, "step1")

            btn_a_center = tour.backdrop.mapFromGlobal(
                btn_a.mapToGlobal(btn_a.rect().center())
            )
            btn_b_center = tour.backdrop.mapFromGlobal(
                btn_b.mapToGlobal(btn_b.rect().center())
            )
            outside_point = QPoint(500, 500)

            mask = tour.backdrop.mask()
            self.assertFalse(mask.contains(btn_a_center))
            self.assertTrue(mask.contains(outside_point))

            self.assertTrue(tour.mark_step_completed("step2"))
            self.app.processEvents()
            self.assertTrue(tour._find_step("step2").completed)
            self.assertEqual(tour.active_step().step_id, "step1")
            tour._find_step("step2").completed = False

            tour.card.skip_btn.click()
            self.app.processEvents()

            self.assertEqual(tour.active_step().step_id, "step2")
            mask_after = tour.backdrop.mask()
            self.assertFalse(mask_after.contains(btn_b_center))
            self.assertTrue(mask_after.contains(btn_a_center))

            with patch.object(QApplication, "activeModalWidget", return_value=dummy_modal):
                tour.sync()
                self.app.processEvents()
                self.assertFalse(tour.backdrop.isVisible())
                self.assertFalse(tour.card.isVisible())
        finally:
            tour.cleanup()
            dummy_modal.close()
            dummy_modal.deleteLater()
            host.close()
            host.deleteLater()
            self.app.processEvents()

    def test_launcher_onboarding_uses_overlay_without_inline_banner_and_opens_sample(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            isolated = _make_isolated_settings(tmp_dir)
            ready_service = SimpleNamespace(
                is_resource_installed=lambda _key: True,
                is_sensevoice_runtime_ready=lambda: True,
            )
            with (
                patch("PySide6.QtCore.QSettings", return_value=isolated),
                patch("ui.views.launcher.workspace_root", return_value=tmp_dir),
                patch("runtime_paths.workspace_root", return_value=tmp_dir),
                patch("app.runtime_paths.workspace_root", return_value=tmp_dir),
                patch.object(LauncherWindow, "_detect_gpu_with_cuda", return_value=(False, "", False)),
                patch.object(LauncherWindow, "_load_recent", return_value=None),
                patch.object(LauncherWindow, "_validate_resources_for_device", return_value=None),
                patch.object(LauncherWindow, "_resource_service", return_value=ready_service),
            ):
                win = LauncherWindow()
                try:
                    win.show()
                    self.app.processEvents()
                    self.assertIsNone(win._welcome_dialog)
                    self.assertTrue(hasattr(win, "onboarding_tour"))
                    self.assertIsInstance(
                        win.onboarding_tour,
                        (OnboardingTourOverlay, _DirectOnboardingTourOverlay),
                    )
                    self.assertFalse(hasattr(win, "onboarding_card"))

                    win._show_launcher_onboarding()
                    win._refresh_launcher_onboarding_status(ready_service)
                    self.app.processEvents()
                    self.assertTrue(win.onboarding_tour.is_active())
                    self.assertEqual(win.onboarding_tour.active_step().step_id, "device_language")
                    self.assertFalse(win.onboarding_tour._find_step("core_resources").completed)
                    self.assertEqual(
                        win.onboarding_tour._find_step("core_resources").action_label_key,
                        "Next →",
                    )

                    win._on_onboarding_step_action("device_language")
                    self.app.processEvents()
                    self.assertTrue(win.onboarding_tour._find_step("device_language").completed)
                    self.assertEqual(win.onboarding_tour.active_step().step_id, "core_resources")
                    self.assertEqual(win.onboarding_tour.active_step().action_label_key, "Next →")

                    win._on_onboarding_step_action("core_resources")
                    self.app.processEvents()
                    self.assertTrue(win.onboarding_tour._find_step("core_resources").completed)
                    self.assertEqual(win.onboarding_tour.active_step().step_id, "open_sample")

                    with patch.object(win, "accept", side_effect=lambda: QDialog.accept(win)) as mock_accept:
                        win._on_open_sample_project()
                        self.app.processEvents()
                        mock_accept.assert_called_once()

                    expected_sample = os.path.normpath(
                        os.path.join(tmp_dir, "projects", "_onboarding_sample", "sample_video.mp4")
                    )
                    self.assertEqual(os.path.normpath(win.selected_video), expected_sample)
                    self.assertTrue(os.path.isfile(win.selected_video))
                    self.assertEqual(win.result(), QDialog.Accepted)
                    self.assertFalse(win.onboarding_tour.is_active())
                    self.assertTrue(consume_editor_onboarding_pending(isolated))
                finally:
                    if hasattr(win, "onboarding_tour"):
                        win.onboarding_tour.cleanup()
                    win.close()
                    win.deleteLater()
                    self.app.processEvents()

    def test_editor_onboarding_tour_resolves_targets_and_auto_completes_steps(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            isolated = _make_isolated_settings(tmp_dir)
            host_win = QWidget()
            host_win.resize(960, 700)

            left_panel_scroll_area = QWidget(host_win)
            left_panel_scroll_area.setGeometry(10, 10, 280, 500)

            lang_tab = QPushButton("Language", host_win)
            lang_tab.setGeometry(20, 20, 90, 32)
            voice_tab = QPushButton("Voice", host_win)
            voice_tab.setGeometry(120, 20, 90, 32)

            lang_page = QWidget(host_win)
            lang_page.setGeometry(20, 70, 260, 180)
            voice_page = QWidget(host_win)
            voice_page.setGeometry(20, 70, 260, 180)

            run_all_btn = QPushButton("Run All", host_win)
            run_all_btn.setGeometry(320, 20, 120, 36)
            preview_card = QWidget(host_win)
            preview_card.setGeometry(320, 80, 560, 360)
            play_btn = QPushButton("Play", host_win)
            play_btn.setGeometry(340, 410, 40, 32)
            timeline_card = QWidget(host_win)
            timeline_card.setGeometry(320, 460, 560, 200)
            export_btn = QPushButton("Export", host_win)
            export_btn.setGeometry(780, 20, 120, 36)

            tour = OnboardingTourOverlay(host_win)
            gui = SimpleNamespace(
                settings=isolated,
                onboarding_tour=tour,
                left_panel_scroll_area=left_panel_scroll_area,
                workflow_tab_buttons={"language": lang_tab, "voice": voice_tab},
                workflow_page_containers={"language": lang_page, "voice": voice_page},
                run_all_btn=run_all_btn,
                preview_card=preview_card,
                play_btn=play_btn,
                timeline_card=timeline_card,
                export_btn=export_btn,
                subtitle_controller=MagicMock(),
                preview_controller=MagicMock(),
                media_player=MagicMock(
                    _video_frozen=False,
                    _original_loaded_path="",
                    _dubbed_loaded_path="",
                    _native_audio_engine=None,
                ),
                _onboarding_playback_started=False,
                _blur_edit_finish_syncing=False,
                _blur_effect_enabled=lambda: True,
                commit_deferred_effect_editing=MagicMock(return_value=False),
                refresh_timed_layer_preview=MagicMock(),
                refresh_ui_state=MagicMock(),
                sync_timed_layer_preview=MagicMock(),
                apply_preview_blur_region=MagicMock(),
                schedule_timeline_project_persist=MagicMock(),
            )
            gui.start_editor_onboarding = lambda *, reset=True: VideoTranslatorGUI.start_editor_onboarding(
                gui, reset=reset
            )
            gui._complete_onboarding_step = lambda step_id: VideoTranslatorGUI._complete_onboarding_step(
                gui, step_id
            )
            gui._resolve_editor_onboarding_target = (
                lambda step: VideoTranslatorGUI._resolve_editor_onboarding_target(gui, step)
            )
            gui._on_editor_onboarding_step_action = (
                lambda step_id: VideoTranslatorGUI._on_editor_onboarding_step_action(gui, step_id)
            )
            gui._on_editor_onboarding_dismissed = (
                lambda: VideoTranslatorGUI._on_editor_onboarding_dismissed(gui)
            )
            gui._on_editor_onboarding_completed = (
                lambda: VideoTranslatorGUI._on_editor_onboarding_completed(gui)
            )

            tour.step_action_requested.connect(gui._on_editor_onboarding_step_action)
            tour.dismissed.connect(gui._on_editor_onboarding_dismissed)
            tour.all_steps_completed.connect(gui._on_editor_onboarding_completed)

            try:
                host_win.show()
                self.app.processEvents()
                self.assertFalse(hasattr(gui, "onboarding_guide_card"))

                VideoTranslatorGUI.start_editor_onboarding(gui)
                self.app.processEvents()
                self.assertTrue(tour.is_active())
                self.assertEqual(len(tour.card.step_buttons), 9)
                self.assertEqual(tour.active_step().step_id, "intro_sidebar")

                self.assertIs(gui._resolve_editor_onboarding_target("intro_sidebar"), left_panel_scroll_area)
                self.assertIs(gui._resolve_editor_onboarding_target("intro_preview"), preview_card)
                self.assertIs(gui._resolve_editor_onboarding_target("intro_timeline"), timeline_card)
                self.assertIs(gui._resolve_editor_onboarding_target("try_playback"), play_btn)
                self.assertIs(gui._resolve_editor_onboarding_target("setup_language"), lang_page)
                self.assertIs(gui._resolve_editor_onboarding_target("setup_voice"), voice_page)
                self.assertIs(gui._resolve_editor_onboarding_target("run_pipeline"), run_all_btn)
                self.assertIs(gui._resolve_editor_onboarding_target("preview_edit"), preview_card)
                self.assertIs(gui._resolve_editor_onboarding_target("export"), export_btn)

                gui._on_editor_onboarding_step_action("intro_sidebar")
                self.assertEqual(tour.active_step().step_id, "intro_preview")

                gui._on_editor_onboarding_step_action("intro_preview")
                self.assertEqual(tour.active_step().step_id, "intro_timeline")

                gui._on_editor_onboarding_step_action("intro_timeline")
                self.assertEqual(tour.active_step().step_id, "try_playback")

                gui.media_player.is_playing.return_value = True
                VideoTranslatorGUI._on_preview_state_changed(gui, 1)
                self.app.processEvents()
                self.assertTrue(gui._onboarding_playback_started)
                self.assertEqual(tour.active_step().step_id, "try_playback")
                self.assertFalse(tour._find_step("preview_edit").completed)
                self.assertIs(gui._resolve_editor_onboarding_target("try_playback"), preview_card)

                gui.media_player.is_playing.return_value = False
                VideoTranslatorGUI._on_preview_state_changed(gui, 0)
                self.app.processEvents()
                self.assertFalse(gui._onboarding_playback_started)
                self.assertTrue(tour._find_step("try_playback").completed)
                self.assertEqual(tour.active_step().step_id, "setup_language")

                gui._on_editor_onboarding_step_action("setup_language")
                self.assertEqual(tour.active_step().step_id, "setup_voice")

                gui._on_editor_onboarding_step_action("setup_voice")
                self.assertEqual(tour.active_step().step_id, "run_pipeline")

                VideoTranslatorGUI.on_transcription_finished(gui, [{"text": "hi"}], "")
                self.assertEqual(tour.active_step().step_id, "preview_edit")

                VideoTranslatorGUI.on_blur_edit_finished(gui)
                self.assertEqual(tour.active_step().step_id, "export")

                VideoTranslatorGUI.on_export_finished(gui, "out.mp4", "")
                self.assertTrue(tour.is_all_done())
                self.assertTrue(is_onboarding_completed(isolated))
            finally:
                tour.cleanup()
                host_win.close()
                host_win.deleteLater()
                self.app.processEvents()

    def test_tour_coachmark_clickable_when_host_is_application_modal(self):
        host = QDialog()
        host.resize(800, 560)
        host.setWindowModality(Qt.ApplicationModal)
        tour = OnboardingTourOverlay(host)
        steps = [
            OnboardingStep("step1", "Step 1", "First step", action_label_key="Next →"),
            OnboardingStep("step2", "Step 2", "Second step", action_label_key="Next →"),
            OnboardingStep("step3", "Step 3", "Third step", action_label_key="Next →"),
        ]
        tour.step_action_requested.connect(lambda step_id: tour.mark_step_completed(step_id))
        try:
            host.show()
            self.app.processEvents()
            tour.start(steps)
            self.app.processEvents()

            self.assertIs(tour.backdrop.parentWidget(), host)
            self.assertIs(tour.card.parentWidget(), host)
            self.assertEqual(tour.active_step().step_id, "step1")

            QTest.mouseClick(tour.card.primary_btn, Qt.LeftButton)
            self.app.processEvents()
            self.assertEqual(tour.active_step().step_id, "step2")

            QTest.mouseClick(tour.card.primary_btn, Qt.LeftButton)
            self.app.processEvents()
            self.assertEqual(tour.active_step().step_id, "step3")
        finally:
            tour.cleanup()
            host.close()
            host.deleteLater()
            self.app.processEvents()

    def test_launcher_manage_resources_close_advances_step2_when_ready(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            isolated = _make_isolated_settings(tmp_dir)
            ready_service = SimpleNamespace(
                is_resource_installed=lambda _key: True,
                is_sensevoice_runtime_ready=lambda: True,
            )
            with (
                patch("PySide6.QtCore.QSettings", return_value=isolated),
                patch("ui.views.launcher.workspace_root", return_value=tmp_dir),
                patch("runtime_paths.workspace_root", return_value=tmp_dir),
                patch("app.runtime_paths.workspace_root", return_value=tmp_dir),
                patch.object(LauncherWindow, "_detect_gpu_with_cuda", return_value=(False, "", False)),
                patch.object(LauncherWindow, "_load_recent", return_value=None),
                patch.object(LauncherWindow, "_validate_resources_for_device", return_value=None),
                patch.object(LauncherWindow, "_resource_service", return_value=ready_service),
                patch("views.resource_manager.open_resource_manager", return_value=None),
                patch("ui.views.resource_manager.open_resource_manager", return_value=None),
            ):
                win = LauncherWindow()
                try:
                    win.show()
                    self.app.processEvents()

                    win._show_launcher_onboarding()
                    win._refresh_launcher_onboarding_status(ready_service)
                    self.app.processEvents()
                    self.assertEqual(win.onboarding_tour.active_step().step_id, "device_language")

                    win._on_onboarding_step_action("device_language")
                    self.app.processEvents()
                    self.assertEqual(win.onboarding_tour.active_step().step_id, "core_resources")
                    self.assertFalse(win.onboarding_tour._find_step("core_resources").completed)

                    win._on_manage_resources()
                    self.app.processEvents()

                    self.assertTrue(win.onboarding_tour._find_step("core_resources").completed)
                    self.assertEqual(win.onboarding_tour.active_step().step_id, "open_sample")
                finally:
                    if hasattr(win, "onboarding_tour"):
                        win.onboarding_tour.cleanup()
                    win.close()
                    win.deleteLater()
                    self.app.processEvents()

    def test_resource_manager_summary_filter_and_gpu_note(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            items = [
                {"id": "sensevoice:small", "name": "SenseVoice Small", "status": "installed", "kind": "sensevoice"},
                {"id": "ocr:engine", "name": "RapidOCR", "status": "installed", "kind": "ocr"},
                {"id": "cuda:whisper", "name": "GPU Acceleration Pack", "status": "missing", "kind": "cuda"},
                {"id": "whisper:large-v3", "name": "Whisper Large-v3", "status": "missing", "kind": "whisper"},
                {"id": "speaker:nemotron", "name": "Speaker Diarization", "status": "missing", "kind": "diarization"},
                {"id": "voice:omnivoice", "name": "OmniVoice", "status": "missing", "kind": "voice"},
            ]

            class FakeService:
                def list_resources(self):
                    return [dict(item) for item in items]

                def supports_auto_download(self, _resource_id):
                    return True

            fake_service = FakeService()
            captured = {}

            def fake_exec(dialog):
                captured["dialog"] = dialog
                try:
                    self.app.processEvents()
                    self.assertIn("2", dialog._summary_installed_label.text())
                    self.assertIn("4", dialog._summary_missing_label.text())
                    self.assertIn("CUDA 12.8", dialog._gpu_note_label.text())
                    self.assertIn("#ffd08a", dialog._gpu_note_label.styleSheet())

                    installed_row = dialog._resource_rows["sensevoice:small"]
                    self.assertEqual(installed_row["card"].property("resourceStatus"), "installed")
                    self.assertIn("#3ddc97", installed_row["card"].styleSheet())
                    self.assertIn("✓", installed_row["status_pill"].text())

                    missing_row = dialog._resource_rows["cuda:whisper"]
                    self.assertEqual(missing_row["card"].property("resourceStatus"), "missing")
                    self.assertIn("#ff6b6b", missing_row["card"].styleSheet())
                    self.assertIn("⬇", missing_row["status_pill"].text())

                    gpu_sections = [s for s in dialog._resource_sections if "cuda:whisper" in s["resource_ids"]]
                    speaker_sections = [s for s in dialog._resource_sections if "speaker:nemotron" in s["resource_ids"]]
                    self.assertEqual(len(gpu_sections), 1)
                    self.assertEqual(len(speaker_sections), 1)
                    self.assertIn("0/2", gpu_sections[0]["btn"].text())

                    dialog._filter_buttons["installed"].click()
                    self.app.processEvents()
                    for rid in ("sensevoice:small", "ocr:engine"):
                        card = dialog._resource_rows[rid]["card"]
                        self.assertFalse(card.isHidden())
                        self.assertTrue(card.isVisibleTo(dialog))
                    for rid in ("cuda:whisper", "whisper:large-v3", "speaker:nemotron", "voice:omnivoice"):
                        card = dialog._resource_rows[rid]["card"]
                        self.assertTrue(card.isHidden())
                        self.assertFalse(card.isVisibleTo(dialog))
                    self.assertTrue(gpu_sections[0]["wrapper"].isHidden())
                    self.assertTrue(speaker_sections[0]["wrapper"].isHidden())

                    dialog._filter_buttons["missing"].click()
                    self.app.processEvents()
                    for rid in ("cuda:whisper", "whisper:large-v3", "speaker:nemotron", "voice:omnivoice"):
                        card = dialog._resource_rows[rid]["card"]
                        self.assertFalse(card.isHidden())
                        if rid != "voice:omnivoice":
                            self.assertTrue(card.isVisibleTo(dialog))
                    for rid in ("sensevoice:small", "ocr:engine"):
                        card = dialog._resource_rows[rid]["card"]
                        self.assertTrue(card.isHidden())
                        self.assertFalse(card.isVisibleTo(dialog))
                    self.assertFalse(speaker_sections[0]["wrapper"].isHidden())
                    self.assertTrue(speaker_sections[0]["btn"].isChecked())

                    dialog._filter_buttons["all"].click()
                    self.app.processEvents()
                    for row in dialog._resource_rows.values():
                        self.assertFalse(row["card"].isHidden())
                    self.assertFalse(speaker_sections[0]["btn"].isChecked())

                    for item in items:
                        if item["id"] == "cuda:whisper":
                            item["status"] = "installed"
                    refresh_buttons = [
                        btn for btn in dialog.findChildren(QPushButton)
                        if btn.text() == t("Refresh")
                    ]
                    self.assertEqual(len(refresh_buttons), 1)
                    refresh_buttons[0].click()
                    self.app.processEvents()

                    self.assertIn("3", dialog._summary_installed_label.text())
                    self.assertIn("3", dialog._summary_missing_label.text())
                    self.assertIn("#9bf0c0", dialog._gpu_note_label.styleSheet())
                    self.assertEqual(missing_row["card"].property("resourceStatus"), "installed")
                    self.assertIn("#3ddc97", missing_row["card"].styleSheet())
                    self.assertIn("✓", missing_row["status_pill"].text())
                    self.assertIn("1/2", gpu_sections[0]["btn"].text())
                finally:
                    dialog.close()
                    dialog.deleteLater()
                    self.app.processEvents()
                return QDialog.Accepted

            with (
                patch("ui.views.resource_manager.ResourceDownloadService", return_value=fake_service),
                patch.object(QDialog, "exec", fake_exec),
            ):
                open_resource_manager(workspace_root=tmp_dir, parent=None)

            self.assertIn("dialog", captured)

    def test_tour_overlay_overview_steps_block_clicks_while_action_steps_punch_hole(self):
        steps = build_editor_onboarding_steps()
        step_map = {step.step_id: step for step in steps}
        for overview_id in ("intro_sidebar", "intro_preview", "intro_timeline"):
            self.assertIn(overview_id, step_map)
            self.assertFalse(step_map[overview_id].interactive)
        for action_id in (
            "try_playback",
            "setup_language",
            "setup_voice",
            "run_pipeline",
            "preview_edit",
            "export",
        ):
            self.assertIn(action_id, step_map)
            self.assertTrue(step_map[action_id].interactive)

        host = QWidget()
        host.resize(800, 560)
        sidebar_btn = QPushButton("Sidebar", host)
        sidebar_btn.setGeometry(24, 24, 150, 44)
        play_btn = QPushButton("Play", host)
        play_btn.setGeometry(340, 260, 110, 40)
        tour = OnboardingTourOverlay(host)
        try:
            host.show()
            self.app.processEvents()

            tour_steps = [
                OnboardingStep(
                    "overview",
                    "Overview",
                    "Overview step blocks clicks.",
                    action_label_key="Next →",
                    interactive=False,
                ),
                OnboardingStep(
                    "action",
                    "Action",
                    "Action step allows click-through.",
                    action_label_key="",
                    interactive=True,
                ),
            ]
            targets = {"overview": sidebar_btn, "action": play_btn}
            tour.start(tour_steps, target_resolver=lambda step: targets.get(step.step_id))
            self.app.processEvents()

            self.assertTrue(tour.backdrop.isVisible())
            self.assertFalse(tour.backdrop._interactive)
            self.assertTrue(tour.backdrop.mask().isEmpty())

            self.assertTrue(tour.mark_step_completed("overview"))
            self.app.processEvents()

            play_btn_center = tour.backdrop.mapFromGlobal(
                play_btn.mapToGlobal(play_btn.rect().center())
            )
            self.assertTrue(tour.backdrop._interactive)
            self.assertFalse(tour.backdrop.mask().isEmpty())
            self.assertFalse(tour.backdrop.mask().contains(play_btn_center))
        finally:
            tour.cleanup()
            host.close()
            host.deleteLater()
            self.app.processEvents()

    def test_sample_translations_bundled_match_ocr_and_sensevoice_and_fallback_google(self):
        sample_json = ROOT / "assets" / "sample" / "sample_translations.json"
        data = json.loads(sample_json.read_text(encoding="utf-8"))

        self.assertEqual(len(data["ocr"]), 13)
        self.assertEqual(len(data["sensevoice"]), 17)
        for engine_key in ("ocr", "sensevoice"):
            sources = [entry["source"] for entry in data[engine_key]]
            for lang in ("vi", "en"):
                expected = [entry[lang] for entry in data[engine_key]]
                self.assertEqual(resolve_sample_translations(sources, lang), expected)

        with tempfile.TemporaryDirectory() as tmp_dir:
            proj_dir = Path(tmp_dir) / "sample_proj"
            proj_dir.mkdir(parents=True, exist_ok=True)
            (proj_dir / "project.json").write_text(
                json.dumps(
                    {
                        "input_video": str(
                            Path(tmp_dir) / "projects" / "_onboarding_sample" / "sample_video.mp4"
                        )
                    }
                ),
                encoding="utf-8",
            )
            self.assertTrue(is_onboarding_sample_project(str(proj_dir)))

            ocr_segs = [
                {"start": i, "end": i + 1, "text": entry["source"]}
                for i, entry in enumerate(data["ocr"])
            ]
            orch = TranslationOrchestrator()

            with (
                patch(
                    "app.translation.orchestrator.BrowserBridgePolisherProvider",
                    side_effect=AssertionError("BrowserBridgePolisherProvider must not be called"),
                ) as mock_bridge,
                patch.object(
                    TranslationOrchestrator,
                    "_resolve_ai_provider",
                    side_effect=AssertionError("_resolve_ai_provider must not be called"),
                ) as mock_resolve_ai,
            ):
                vi_result = orch.translate_segments(
                    segments=ocr_segs,
                    src_lang="zh",
                    target_lang="vi",
                    enable_polish=True,
                    project_root=str(proj_dir),
                )
                self.assertTrue(vi_result.success)
                self.assertEqual(vi_result.primary_provider, "sample_bundle")
                self.assertEqual(vi_result.stage, "sample_bundle")
                self.assertEqual(
                    [seg["text"] for seg in vi_result.segments],
                    [entry["vi"] for entry in data["ocr"]],
                )
                mock_bridge.assert_not_called()
                mock_resolve_ai.assert_not_called()

                with patch.object(
                    orch.google_web,
                    "translate_batch",
                    side_effect=lambda batch, src_lang="", target_lang="": [
                        f"ja:{line}" for line in batch
                    ],
                ) as mock_google_batch:
                    ja_result = orch.translate_segments(
                        segments=ocr_segs,
                        src_lang="zh",
                        target_lang="ja",
                        enable_polish=True,
                        override_provider="browser_ai",
                        project_root=str(proj_dir),
                    )
                self.assertTrue(ja_result.success)
                self.assertEqual(ja_result.primary_provider, "google-web")
                self.assertEqual(
                    [seg["text"] for seg in ja_result.segments],
                    [f"ja:{entry['source']}" for entry in data["ocr"]],
                )
                mock_google_batch.assert_called_once()
                mock_bridge.assert_not_called()
                mock_resolve_ai.assert_not_called()

            normal_proj = Path(tmp_dir) / "normal_proj"
            normal_proj.mkdir(parents=True, exist_ok=True)
            (normal_proj / "project.json").write_text(
                json.dumps(
                    {"input_video": str(Path(tmp_dir) / "projects" / "user_clip" / "video.mp4")}
                ),
                encoding="utf-8",
            )
            self.assertFalse(is_onboarding_sample_project(str(normal_proj)))

    def test_startup_splash_runs_preload_and_main_thread_steps_and_finishes(self):
        events = []
        preload_threads = []
        main_threads = []

        def preload_fn(progress_cb):
            preload_threads.append(threading.current_thread() is threading.main_thread())
            progress_cb(30, "Checking hardware & resources...")
            events.append("preload")

        main_thread_steps = [
            (
                80,
                "Loading Launcher...",
                lambda: (
                    main_threads.append(threading.current_thread() is threading.main_thread()),
                    events.append("step1"),
                ),
            ),
            (
                95,
                "Starting CapCap...",
                lambda: (
                    main_threads.append(threading.current_thread() is threading.main_thread()),
                    events.append("step2"),
                ),
            ),
        ]

        run_startup_splash(
            self.app,
            preload_fn=preload_fn,
            main_thread_steps=main_thread_steps,
            min_duration_ms=0,
        )

        self.assertEqual(preload_threads, [False])
        self.assertEqual(main_threads, [True, True])
        self.assertEqual(events, ["preload", "step1", "step2"])

        try:
            mock_service = SimpleNamespace(
                list_resources=lambda: [],
                is_requirement_met=lambda key: key == "cuda:whisper",
            )
            with (
                patch("app.services.ResourceDownloadService", return_value=mock_service),
                patch("services.ResourceDownloadService", return_value=mock_service),
                patch("ui.onboarding.splash_screen._find_media_executable", return_value=""),
                patch(
                    "ui.onboarding.splash_screen.subprocess.run",
                    return_value=SimpleNamespace(
                        returncode=0,
                        stdout="NVIDIA GeForce RTX 3060, 12288\n",
                        stderr="",
                    ),
                ),
            ):
                default_startup_io_preload(lambda _pct, _msg: None)
            probe = consume_preloaded_gpu_probe()
            self.assertIsNotNone(probe)
            has_gpu, gpu_name, cuda_ready, diagnostic = probe
            self.assertTrue(has_gpu)
            self.assertEqual(gpu_name, "NVIDIA GeForce RTX 3060 (12GB)")
            self.assertTrue(cuda_ready)
            self.assertEqual(diagnostic.get("reason"), "")
        finally:
            set_preloaded_gpu_probe(None)

    def test_first_run_welcome_runs_before_launcher_for_new_and_skips_for_existing(self):
        with tempfile.TemporaryDirectory() as tmp_dir, patch.dict(
            os.environ, {"CAPCAP_FORCE_WELCOME": ""}, clear=False
        ):
            isolated_beg = _make_isolated_settings(tmp_dir, "beg.ini")

            def _accept_beginner(dlg):
                dlg.selected_choice = "beginner"
                return QDialog.Accepted

            with patch.object(
                WelcomeOnboardingDialog, "exec", _accept_beginner
            ):
                choice = run_first_run_welcome_if_needed(
                    isolated_beg, has_recent_projects=False
                )
            self.assertEqual(choice, "beginner")
            self.assertEqual(get_onboarding_role(isolated_beg), "beginner")
            self.assertTrue(is_launcher_onboarding_active(isolated_beg))

            isolated_exp = _make_isolated_settings(tmp_dir, "exp.ini")

            def _accept_experienced(dlg):
                dlg.selected_choice = "experienced"
                return QDialog.Accepted

            with patch.object(
                WelcomeOnboardingDialog, "exec", _accept_experienced
            ):
                choice_exp = run_first_run_welcome_if_needed(
                    isolated_exp, has_recent_projects=False
                )
            self.assertEqual(choice_exp, "experienced")
            self.assertEqual(get_onboarding_role(isolated_exp), "experienced")
            self.assertTrue(is_onboarding_completed(isolated_exp))

            isolated_x = _make_isolated_settings(tmp_dir, "dismissed.ini")

            def _reject_dialog(dlg):
                dlg.selected_choice = ""
                return QDialog.Rejected

            with patch.object(
                WelcomeOnboardingDialog, "exec", _reject_dialog
            ):
                choice_x = run_first_run_welcome_if_needed(
                    isolated_x, has_recent_projects=False
                )
            self.assertEqual(choice_x, "dismissed")
            self.assertTrue(is_onboarding_completed(isolated_x))

            with patch(
                "ui.onboarding.welcome_dialog.WelcomeOnboardingDialog",
                side_effect=AssertionError("WelcomeOnboardingDialog must not open again"),
            ):
                second = run_first_run_welcome_if_needed(
                    isolated_x, has_recent_projects=False
                )
            self.assertEqual(second, "")

            isolated_recent = _make_isolated_settings(tmp_dir, "recent.ini")
            with patch(
                "ui.onboarding.welcome_dialog.WelcomeOnboardingDialog",
                side_effect=AssertionError("WelcomeOnboardingDialog must not open with recent projects"),
            ):
                recent_res = run_first_run_welcome_if_needed(
                    isolated_recent, has_recent_projects=True
                )
            self.assertEqual(recent_res, "")

    def test_launcher_onboarding_locks_cpu_mode_and_reuses_preloaded_gpu_probe(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            isolated = _make_isolated_settings(tmp_dir, "launcher_onboarding.ini")
            ready_service = SimpleNamespace(
                is_resource_installed=lambda _key: True,
                is_sensevoice_runtime_ready=lambda: True,
                validate_device=lambda _device: (True, []),
            )
            set_preloaded_gpu_probe(
                (True, "RTX 3060 (12GB)", True, {"reason": "", "torch": "not_needed", "detail": ""})
            )
            win = None
            try:
                with (
                    patch("PySide6.QtCore.QSettings", return_value=isolated),
                    patch("ui.views.launcher.workspace_root", return_value=tmp_dir),
                    patch.object(LauncherWindow, "_load_recent", return_value=None),
                    patch.object(LauncherWindow, "_resource_service", return_value=ready_service),
                    patch(
                        "ui.views.launcher.subprocess.run",
                        return_value=SimpleNamespace(returncode=1, stdout="", stderr=""),
                    ) as mock_subproc,
                ):
                    win = LauncherWindow()
                    self.assertEqual(mock_subproc.call_count, 0)
                    self.assertTrue(win.gpu_btn.isEnabled())
                    self.assertIsNone(consume_preloaded_gpu_probe())

                    win.show()
                    self.app.processEvents()
                    self.assertEqual(mock_subproc.call_count, 0)
                    win._show_launcher_onboarding()
                    self.app.processEvents()

                    self.assertEqual(win.selected_device, "cpu")
                    self.assertTrue(win.cpu_btn.isChecked())
                    self.assertFalse(win.gpu_btn.isChecked())
                    self.assertFalse(win.gpu_btn.isEnabled())
                    self.assertEqual(win.onboarding_tour.active_step().step_id, "device_language")
                    self.assertFalse(win.onboarding_tour.active_step().interactive)
                    self.assertTrue(win.onboarding_tour.backdrop.mask().isEmpty())

                    win._on_onboarding_step_action("device_language")
                    self.app.processEvents()
                    win._on_onboarding_step_action("core_resources")
                    self.app.processEvents()
                    self.assertEqual(win.onboarding_tour.active_step().step_id, "open_sample")
                    self.assertFalse(win.onboarding_tour.active_step().interactive)
                    self.assertTrue(win.onboarding_tour.backdrop.mask().isEmpty())

                    with patch.object(
                        win,
                        "_detect_gpu_with_cuda",
                        return_value=(True, "RTX 3060 (12GB)", True),
                    ):
                        win._on_onboarding_dismissed()
                        self.app.processEvents()
                    self.assertTrue(win.gpu_btn.isEnabled())
            finally:
                set_preloaded_gpu_probe(None)
                if win is not None:
                    if hasattr(win, "onboarding_tour"):
                        win.onboarding_tour.cleanup()
                    win.close()
                    win.deleteLater()
                    self.app.processEvents()

            import ui.gui
            self.assertIs(ui.gui.VideoTranslatorGUI, VideoTranslatorGUI)


if __name__ == "__main__":
    unittest.main()
