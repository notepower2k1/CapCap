"""Tests for CapCap contextual help, 5-step Quick Start, Inspect Mode, and Spotlight Locate."""

from __future__ import annotations

from contextlib import ExitStack
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[1]
for directory in (ROOT, ROOT / "app", ROOT / "ui", ROOT / "tests"):
    if str(directory) not in sys.path:
        sys.path.insert(0, str(directory))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QCoreApplication, QEvent, QObject, QPoint, QSettings, QTimer, Qt, Signal
from PySide6.QtGui import QKeyEvent, QMouseEvent
from PySide6.QtWidgets import QApplication, QDialog, QPushButton, QVBoxLayout, QWidget

import main_window
from performance_editor import PerformanceEditor
from services.character_workspace import save_workspace
from services.project_service import ProjectService
from ui.controllers.character_controller import CharacterController
from ui.controllers.subtitle_controller import TranslationPromptDialog
from ui.help import (
    HELP_ID_PROPERTY,
    bind_help,
    get_help_controller,
    install_help_system,
    locate_help_target,
    open_help,
    start_inspect_mode,
    stop_inspect_mode,
)
from ui.help.catalog import (
    HELP_CATALOG,
    HELP_SCENARIOS,
    QUICK_START_STEPS,
    SCENARIO_CATEGORY_ORDER,
    localized_copy,
    search_entries,
    search_scenarios,
    validate_catalog,
)
from ui.help.guide_dialog import HelpGuideDialog
from ui.i18n import current_language, set_language
from ui.views.launcher import LauncherWindow
from ui.views.supporter_dialog import SupporterDialog
from ui.widgets.pipeline_steps_dialog import PipelineStepsDialog
from ui.widgets.result_review_dialog import ResultReviewDialog
from ui.widgets.series_memory_dialog import SeriesMemoryDialog
from ui.widgets.subtitle_editor_dialog import SubtitleEditorDialog


class _WindowShowObserver(QObject):
    def __init__(self):
        super().__init__()
        self.windows: list[str] = []

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Show and isinstance(obj, QWidget) and obj.isWindow():
            self.windows.append(type(obj).__name__)
        return False


def _collect_bound_help_ids(root_widget: QWidget) -> list[tuple[str, str]]:
    """Walk *root_widget* and its descendants collecting (widget_class, help_id) pairs."""
    found: list[tuple[str, str]] = []
    widgets = [root_widget, *root_widget.findChildren(QWidget)]
    for widget in widgets:
        val = widget.property(HELP_ID_PROPERTY)
        if val is not None:
            found.append((type(widget).__name__, str(val)))
    return found


class HelpSystemTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app._capcap_test_mode = True
        cls.controller = install_help_system(cls.app)

    def setUp(self):
        self._original_language = current_language()
        self._environment = dict(os.environ)
        self._widgets: list[QWidget] = []
        self._temp_dirs: list[tempfile.TemporaryDirectory] = []

    def tearDown(self):
        stop_inspect_mode()
        self.controller.dismiss_popover()
        if self.controller._spotlight is not None:
            self.controller._spotlight.stop()
            self.controller._spotlight = None
        for attr in ("_guide_dialog", "_modal_guide_dialog"):
            dlg = getattr(self.controller, attr, None)
            if dlg is not None:
                dlg.close()
                dlg.deleteLater()
                setattr(self.controller, attr, None)

        for widget in reversed(self._widgets):
            try:
                widget.hide()
                if hasattr(widget, "_terminate_workers"):
                    widget._terminate_workers()
                widget.close()
                widget.deleteLater()
            except RuntimeError:
                pass

        self.app.processEvents()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        self.app.processEvents()
        set_language(self._original_language)
        os.environ.clear()
        os.environ.update(self._environment)
        for tmp in self._temp_dirs:
            tmp.cleanup()

    def _track(self, widget: QWidget) -> QWidget:
        self._widgets.append(widget)
        return widget

    def _new_temp_dir(self) -> Path:
        tmp = tempfile.TemporaryDirectory()
        self._temp_dirs.append(tmp)
        return Path(tmp.name)

    def _build_performance_editor(self) -> PerformanceEditor:
        with patch.object(QTimer, "singleShot"), \
                patch.object(main_window.VideoTranslatorGUI, "_preload_active_voice_if_needed"), \
                patch("ui.main_window.apply_windows_dark_title_bar_impl"), \
                patch.object(PerformanceEditor, "_request_still"):
            gui = PerformanceEditor()
        self._track(gui)
        return gui

    def test_catalog_integrity(self):
        self.assertEqual(validate_catalog(), [])
        for entry_id, entry in HELP_CATALOG.items():
            for lang_code in ("en", "vi"):
                copy = getattr(entry, lang_code)
                for field in ("title", "location", "role", "when_to_use"):
                    self.assertTrue(
                        str(getattr(copy, field, "")).strip(),
                        f"{entry_id}.{lang_code}.{field} must be non-empty",
                    )
        self.assertEqual(len(QUICK_START_STEPS), 5)
        for step in QUICK_START_STEPS:
            for lid in step.locate_ids:
                self.assertIn(lid, HELP_CATALOG)
            for rid in step.related_ids:
                self.assertIn(rid, HELP_CATALOG)

        self.assertEqual(len(HELP_SCENARIOS), 34)
        for sid, scenario in HELP_SCENARIOS.items():
            self.assertIn(scenario.category, SCENARIO_CATEGORY_ORDER)
            for lang_code in ("en", "vi"):
                copy = getattr(scenario, lang_code)
                self.assertTrue(str(copy.title).strip(), f"{sid}.{lang_code}.title must be non-empty")
                self.assertTrue(str(copy.symptom).strip(), f"{sid}.{lang_code}.symptom must be non-empty")
                self.assertGreater(len(copy.solutions), 0, f"{sid}.{lang_code}.solutions must be non-empty")

    def test_bilingual_search_and_retranslate(self):
        series_ids = [e.id for e in search_entries("series")]
        self.assertIn("series_memory.dialog", series_ids)

        pronoun_ids = [e.id for e in search_entries("xưng hô")]
        self.assertTrue(
            {"context_review.dialog", "series_memory.dialog", "editor.tab_characters"}.issubset(
                set(pronoun_ids)
            )
        )

        blur_ids = [e.id for e in search_entries("blur")]
        self.assertIn("editor.preview_tools", blur_ids)

        export_ids = [e.id for e in search_entries("export")]
        self.assertIn("editor.export", export_ids)

        pip_ids = [e.id for e in search_entries("pip")]
        self.assertTrue(
            {"editor.preview_tools", "editor.timeline", "editor.inspector"}.issubset(set(pip_ids))
        )
        chroma_ids = [e.id for e in search_entries("chroma key")]
        self.assertIn("editor.preview_tools", chroma_ids)

        local_ai_ids = [e.id for e in search_entries("local ai")]
        self.assertIn("settings.dialog", local_ai_ids)
        grok_ids = [e.id for e in search_entries("grok")]
        self.assertIn("settings.dialog", grok_ids)
        nvenc_ids = [e.id for e in search_entries("nvenc")]
        self.assertIn("editor.export", nvenc_ids)

        self.assertIn(
            "scenario.pip_video_overlay_chroma_key",
            [s.id for s in search_scenarios("xóa phông xanh", "vi")],
        )
        self.assertIn(
            "scenario.pip_video_overlay_chroma_key",
            [s.id for s in search_scenarios("chroma key", "en")],
        )
        self.assertIn(
            "scenario.ai_providers_and_analysis_split",
            [s.id for s in search_scenarios("grok", "en")],
        )
        self.assertIn(
            "scenario.ai_providers_and_analysis_split",
            [s.id for s in search_scenarios("openrouter", "vi")],
        )
        self.assertIn(
            "scenario.ai_providers_and_analysis_split",
            [s.id for s in search_scenarios("local ai", "en")],
        )
        self.assertIn(
            "scenario.timeline_gestures_and_live_progress",
            [s.id for s in search_scenarios("cảnh báo ổ đĩa", "vi")],
        )
        self.assertIn(
            "scenario.timeline_gestures_and_live_progress",
            [s.id for s in search_scenarios("nvenc", "en")],
        )
        self.assertIn(
            "scenario.timeline_gestures_and_live_progress",
            [s.id for s in search_scenarios("shift kéo", "vi")],
        )

        set_language("en")
        host = self._track(QWidget())
        dialog = open_help("quickstart", context_widget=host)
        self.assertIsInstance(dialog, HelpGuideDialog)
        self.assertEqual(dialog.windowTitle(), "CapCap Guide")
        self.assertIn("Quick Start (5 Steps)", dialog.quickstart_btn.text())
        self.assertEqual(dialog.qs_bullets_heading.text(), "What to do")

        set_language("vi")
        self.assertEqual(dialog.windowTitle(), "Hướng dẫn CapCap")
        self.assertIn("Bắt đầu nhanh (5 bước)", dialog.quickstart_btn.text())
        self.assertEqual(dialog.qs_bullets_heading.text(), "Các việc cần làm")

        dialog.show_entry("editor.export")
        export_vi = localized_copy(HELP_CATALOG["editor.export"], "vi")
        self.assertEqual(dialog.detail_title.text(), export_vi.title)
        self.assertEqual(dialog.role_heading.text(), "Vai trò")
        self.assertEqual(dialog.when_heading.text(), "Khi nào nên dùng")

        set_language("en")
        export_en = localized_copy(HELP_CATALOG["editor.export"], "en")
        self.assertEqual(dialog.detail_title.text(), export_en.title)
        self.assertEqual(dialog.role_heading.text(), "Role")
        self.assertEqual(dialog.when_heading.text(), "When to use")

    def test_bind_resolve_and_weakref_cleanup(self):
        parent = self._track(QWidget())
        child = QPushButton("Child", parent)
        grandchild = QWidget(child)

        bind_help(parent, "editor.export")
        resolved_id, resolved_widget = self.controller.resolve_help_id(grandchild)
        self.assertEqual(resolved_id, "editor.export")
        self.assertIs(resolved_widget, parent)

        ephemeral_host = QWidget()
        ephemeral_btn = QPushButton("Temp", ephemeral_host)
        bind_help(ephemeral_btn, "launcher.new_project")
        self.assertIs(self.controller.find_live_widget("launcher.new_project"), ephemeral_btn)

        ephemeral_btn.deleteLater()
        ephemeral_host.deleteLater()
        self.app.processEvents()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        self.app.processEvents()

        self.assertIsNone(self.controller.find_live_widget("launcher.new_project"))
        self.assertFalse(locate_help_target("launcher.new_project"))

    def test_inspect_mode_consumes_click_and_shows_popover(self):
        set_language("en")
        host = self._track(QWidget())
        host.resize(520, 360)
        layout = QVBoxLayout(host)
        btn = QPushButton("Export", host)
        layout.addWidget(btn)
        clicked_count = 0

        def _on_clicked():
            nonlocal clicked_count
            clicked_count += 1

        btn.clicked.connect(_on_clicked)
        bind_help(btn, "editor.export")
        host.show()
        self.app.processEvents()

        install_help_system(self.app)
        start_inspect_mode(host)
        self.assertTrue(self.controller._inspect_active)
        self.assertTrue(self.controller._cursor_overridden)

        local_pos = btn.rect().center()
        global_pos = btn.mapToGlobal(local_pos)
        press_event = QMouseEvent(
            QEvent.MouseButtonPress,
            local_pos,
            global_pos,
            Qt.LeftButton,
            Qt.LeftButton,
            Qt.NoModifier,
        )
        with patch.object(QApplication, "widgetAt", return_value=btn):
            consumed = QApplication.sendEvent(btn, press_event)

        self.assertTrue(consumed)
        self.assertEqual(clicked_count, 0)
        self.assertFalse(self.controller._inspect_active)
        self.assertFalse(self.controller._cursor_overridden)

        popover = self.controller._popover
        self.assertIsNotNone(popover)
        self.assertTrue(popover.isVisible())
        expected_copy = localized_copy(HELP_CATALOG["editor.export"], "en")
        self.assertEqual(popover.title_label.text(), expected_copy.title)
        self.assertEqual(popover.role_label.text(), expected_copy.role)

        # Re-enter Inspect Mode and verify Escape exits cleanly without leaving override cursor.
        start_inspect_mode(host)
        self.assertTrue(self.controller._inspect_active)
        self.assertTrue(self.controller._cursor_overridden)

        esc_event = QKeyEvent(QEvent.KeyPress, Qt.Key_Escape, Qt.NoModifier)
        QApplication.sendEvent(host, esc_event)
        self.assertFalse(self.controller._inspect_active)
        self.assertFalse(self.controller._cursor_overridden)

    def test_locate_auto_switches_sidebar_tab_and_expands_collapsed_sidebar(self):
        gui = self._build_performance_editor()
        gui.workflow_tab_buttons["voice"].setEnabled(True)
        self.assertTrue(gui.workflow_tab_buttons["voice"].isEnabled())

        gui.show()
        self.app.processEvents()

        if gui.sidebar_collapse_tab.isChecked():
            gui.toggle_sidebar_panel()
        self.assertFalse(gui.sidebar_collapse_tab.isChecked())

        gui.workflow_tab_buttons["media"].setChecked(True)
        self.assertEqual(gui.left_panel_stack.currentIndex(), 0)

        found = locate_help_target("editor.tab_voice", anchor_window=gui, duration_ms=400)
        self.assertTrue(found)
        self.assertTrue(gui.sidebar_collapse_tab.isChecked())
        self.assertEqual(gui.left_panel_stack.currentIndex(), 4)
        self.assertIsNotNone(self.controller._spotlight)
        self.assertTrue(self.controller._spotlight.is_active())

        self.controller._spotlight.stop()
        self.controller._spotlight = None
        gui.close()

    def test_modal_dialog_help_opens_interactable(self):
        non_modal_win = self._track(QWidget())
        non_modal_win.show()
        self.app.processEvents()

        non_modal_dlg = open_help("launcher.window", context_widget=non_modal_win)
        self.assertIsInstance(non_modal_dlg, HelpGuideDialog)
        self.assertEqual(non_modal_dlg.windowModality(), Qt.NonModal)

        modal_dlg = self._track(QDialog())
        modal_dlg.setModal(True)
        modal_dlg.show()
        self.app.processEvents()

        with patch.object(QApplication, "activeModalWidget", return_value=modal_dlg):
            modal_help_dlg = open_help("settings.dialog", context_widget=modal_dlg)

        self.assertIsInstance(modal_help_dlg, HelpGuideDialog)
        self.assertIs(modal_help_dlg.parentWidget(), modal_dlg)
        self.assertEqual(modal_help_dlg.windowModality(), Qt.WindowModal)
        self.assertTrue(modal_help_dlg.isVisible())

    def test_all_bound_widgets_in_key_windows_and_dialogs_exist_in_catalog(self):
        tmp_dir = self._new_temp_dir()
        observer = _WindowShowObserver()
        self.app.installEventFilter(observer)
        try:
            constructed: list[tuple[str, QWidget]] = []

            # 1. LauncherWindow
            with ExitStack() as stack:
                stack.enter_context(patch.object(LauncherWindow, "_detect_gpu_with_cuda", return_value=(False, "", False)))
                stack.enter_context(patch.object(LauncherWindow, "_load_recent"))
                stack.enter_context(patch.object(LauncherWindow, "_validate_resources_for_device"))
                stack.enter_context(patch("ui.views.launcher.QTimer.singleShot"))
                stack.enter_context(patch("ui.views.launcher.workspace_root", return_value=str(tmp_dir)))
                launcher = LauncherWindow()
            self._track(launcher)
            constructed.append(("LauncherWindow", launcher))

            # 2. PerformanceEditor
            perf_editor = self._build_performance_editor()
            constructed.append(("PerformanceEditor", perf_editor))

            # 3. PipelineStepsDialog
            pipeline_dlg = PipelineStepsDialog(
                None,
                has_transcript=False,
                has_translation=False,
                same_language=False,
                supports_voice=True,
            )
            self._track(pipeline_dlg)
            constructed.append(("PipelineStepsDialog", pipeline_dlg))

            # 4. TranslationPromptDialog
            prompt_parent = self._track(QWidget())
            prompt_parent.settings = QSettings(str(tmp_dir / "settings.ini"), QSettings.IniFormat)
            prompt_dlg = TranslationPromptDialog(prompt_parent, segment_count=10)
            self._track(prompt_dlg)
            constructed.append(("TranslationPromptDialog", prompt_dlg))

            # 5. ResultReviewDialog
            review_parent = self._track(QWidget())
            review_ctrl = SimpleNamespace(
                gui=review_parent,
                start=lambda: None,
                cancel=lambda: None,
                shortening=SimpleNamespace(open=lambda *_args: None),
                navigate=lambda *_args: None,
            )
            review_dlg = ResultReviewDialog(review_ctrl)
            self._track(review_dlg)
            constructed.append(("ResultReviewDialog", review_dlg))

            # 6. SeriesMemoryDialog
            series_gui = self._track(QWidget())
            series_gui.workspace_root = str(tmp_dir)
            series_gui.project_service = ProjectService(str(tmp_dir))
            series_gui.current_project_state = series_gui.project_service.ensure_project(
                str(tmp_dir / "episode.mp4")
            )
            series_gui.current_segments = [
                {"id": 0, "start": 0.0, "end": 1.0, "original_text": "Hello", "speaker": "SPEAKER_00"}
            ]
            series_gui.current_translated_segments = []
            series_gui.get_source_language_code = lambda: "en"
            series_gui.get_target_language_code = lambda: "vi"
            series_gui.get_transcription_engine = lambda: "whisper"
            series_gui._speaker_voice_assignments = lambda: {}
            series_gui.refresh_ui_state = MagicMock()
            save_workspace(series_gui.current_project_state.project_root, {"profiles": {}})
            series_ctrl = CharacterController(series_gui)
            with patch("ui.controllers.series_voice_controller.QTimer.singleShot"):
                series_dlg = SeriesMemoryDialog(series_ctrl)
            self._track(series_dlg)
            constructed.append(("SeriesMemoryDialog", series_dlg))

            # 7. SubtitleEditorDialog
            subtitle_dlg = SubtitleEditorDialog(
                None,
                segments=[{"start": 0.0, "end": 1.0, "text": "Test"}],
                on_update=lambda *_: None,
            )
            self._track(subtitle_dlg)
            constructed.append(("SubtitleEditorDialog", subtitle_dlg))

            # 8. SupporterDialog
            class _StubSupporterController(QObject):
                changed = Signal(dict)

                def __init__(self):
                    super().__init__()
                    self.status = {"state": "unactivated"}
                    self.client = SimpleNamespace(endpoint="https://capcap-3al.pages.dev")
                    self.run = lambda *_: None

            supporter_ctrl = _StubSupporterController()
            supporter_dlg = SupporterDialog(supporter_ctrl)
            self._track(supporter_dlg)
            constructed.append(("SupporterDialog", supporter_dlg))

            # Ensure no top-level help/spotlight or unexpected windows appeared during construction
            self.assertEqual(observer.windows, [])

            for label, widget in constructed:
                bound_pairs = _collect_bound_help_ids(widget)
                self.assertGreater(len(bound_pairs), 0, f"{label} had no bound help IDs")
                for widget_cls, help_id in bound_pairs:
                    self.assertIn(
                        help_id,
                        HELP_CATALOG,
                        f"{label} -> {widget_cls} has unknown help_id {help_id!r}",
                    )
        finally:
            self.app.removeEventFilter(observer)

    def test_guide_dialog_size_and_button_text_not_clipped(self):
        set_language("vi")
        host = self._track(QWidget())
        dialog = open_help("quickstart", context_widget=host)
        self.assertIsInstance(dialog, HelpGuideDialog)
        self._track(dialog)
        dialog.show()
        self.app.processEvents()

        self.assertGreaterEqual(dialog.width(), 960)
        self.assertGreaterEqual(dialog.height(), 640)
        self.assertTrue(bool(dialog.windowFlags() & Qt.WindowMaximizeButtonHint))

        self.assertGreaterEqual(dialog.inspect_btn.width(), dialog.inspect_btn.sizeHint().width())
        self.assertGreaterEqual(
            dialog.video_tutorials_btn.width(), dialog.video_tutorials_btn.sizeHint().width()
        )

        for btn in dialog._step_diagram_buttons:
            self.assertIn("\n", btn.text())
            self.assertGreaterEqual(btn.width(), btn.sizeHint().width())
            self.assertGreaterEqual(btn.height(), btn.sizeHint().height())

        dialog.show_entry("series_memory.dialog")
        self.app.processEvents()
        self.assertGreaterEqual(dialog.locate_btn.width(), dialog.locate_btn.sizeHint().width())
        self.assertGreaterEqual(dialog.location_badge.width(), dialog.location_badge.sizeHint().width())
        self.assertGreaterEqual(dialog.location_badge.height(), dialog.location_badge.sizeHint().height())
        self.assertGreaterEqual(
            dialog.detail_title.height(),
            dialog.detail_title.heightForWidth(dialog.detail_title.width()),
        )

        dialog.show_scenario("scenario.supporter_updates")
        self.app.processEvents()
        self.assertGreaterEqual(
            dialog.scenario_category_badge.width(),
            dialog.scenario_category_badge.sizeHint().width(),
        )
        self.assertGreaterEqual(
            dialog.scenario_category_badge.height(),
            dialog.scenario_category_badge.sizeHint().height(),
        )
        self.assertGreaterEqual(
            dialog.scenario_title.height(),
            dialog.scenario_title.heightForWidth(dialog.scenario_title.width()),
        )

    def test_scenario_navigation_search_and_retranslate(self):
        set_language("vi")
        host = self._track(QWidget())
        dialog = open_help("quickstart", context_widget=host)
        self.assertIsInstance(dialog, HelpGuideDialog)
        self._track(dialog)
        dialog.show()
        self.app.processEvents()

        self.assertEqual(len(SCENARIO_CATEGORY_ORDER), 4)
        self.assertEqual(dialog.nav_tree.topLevelItemCount(), 4)
        scenario_payloads = []
        for i in range(dialog.nav_tree.topLevelItemCount()):
            group = dialog.nav_tree.topLevelItem(i)
            for j in range(group.childCount()):
                payload = group.child(j).data(0, Qt.UserRole)
                self.assertIsInstance(payload, tuple)
                self.assertEqual(payload[0], "scenario")
                self.assertIn(payload[1], HELP_SCENARIOS)
                scenario_payloads.append(payload)
        self.assertEqual(len(scenario_payloads), len(HELP_SCENARIOS))

        self.assertIn("scenario.remove_original_voice", [s.id for s in search_scenarios("xóa giọng gốc", "vi")])
        self.assertIn("scenario.video_filter_framing", [s.id for s in search_scenarios("filter", "vi")])
        self.assertIn("scenario.supporter_updates", [s.id for s in search_scenarios("supporter", "vi")])
        self.assertIn("scenario.tts_fast_overlap", [s.id for s in search_scenarios("nhanh", "vi")])
        self.assertIn("scenario.export_resources_package", [s.id for s in search_scenarios("xuất tài nguyên", "vi")])
        self.assertIn("scenario.export_capcut_draft", [s.id for s in search_scenarios("capcut", "vi")])
        self.assertIn("scenario.voice_clone", [s.id for s in search_scenarios("nhân bản", "vi")])
        self.assertIn("scenario.recap_studio", [s.id for s in search_scenarios("recap", "vi")])
        self.assertIn("scenario.browser_ai_extension", [s.id for s in search_scenarios("extension", "vi")])
        self.assertIn("scenario.hybrid_ocr_stt", [s.id for s in search_scenarios("hybrid", "vi")])
        self.assertIn("scenario.blur_follow_subtitles", [s.id for s in search_scenarios("blur theo phụ đề", "vi")])
        self.assertIn("scenario.preview_review_capcut", [s.id for s in search_scenarios("metadata", "vi")])
        self.assertIn("scenario.troubleshooting_logs", [s.id for s in search_scenarios("github", "vi")])
        self.assertIn("scenario.v1_a1_editing_ripple_history", [s.id for s in search_scenarios("ripple", "vi")])
        self.assertIn("scenario.crop_zoom_rotate_video", [s.id for s in search_scenarios("cắt khung", "vi")])
        self.assertIn("scenario.blur_modes_delogo", [s.id for s in search_scenarios("delogo", "vi")])
        self.assertIn("scenario.voice_base_speed_sync", [s.id for s in search_scenarios("tốc độ nền", "vi")])
        self.assertIn("scenario.tts_loudness_lufs_ducking", [s.id for s in search_scenarios("lufs", "vi")])
        self.assertIn("scenario.phase1_ux_and_help_diagnostics", [s.id for s in search_scenarios("system doctor", "vi")])

        dialog.search_input.setText("supporter")
        self.app.processEvents()
        found_payloads = []
        top_labels = []
        for i in range(dialog.nav_tree.topLevelItemCount()):
            group = dialog.nav_tree.topLevelItem(i)
            top_labels.append(group.text(0))
            for j in range(group.childCount()):
                found_payloads.append(group.child(j).data(0, Qt.UserRole))
        self.assertIn(("scenario", "scenario.supporter_updates"), found_payloads)
        self.assertIn("Nút & Hộp thoại", top_labels)
        self.assertIn(("entry", "launcher.supporter"), found_payloads)

        dialog.search_input.setText("")
        self.app.processEvents()
        self.assertEqual(dialog.nav_tree.topLevelItemCount(), 4)
        restored_count = sum(
            dialog.nav_tree.topLevelItem(i).childCount()
            for i in range(dialog.nav_tree.topLevelItemCount())
        )
        self.assertEqual(restored_count, len(HELP_SCENARIOS))

        dialog.show_scenario("scenario.supporter_updates")
        self.app.processEvents()
        self.assertIs(dialog.right_stack.currentWidget(), dialog.scenario_page)
        self.assertEqual(dialog.scenario_symptom_heading.text(), "Tình huống")
        self.assertGreaterEqual(dialog.scenario_solutions_layout.count(), 1)
        self.assertTrue(dialog.scenario_notes_card.isVisible())
        locate_btns = dialog.scenario_locate_container.findChildren(QPushButton)
        self.assertGreaterEqual(len(locate_btns), 1)
        for btn in locate_btns:
            self.assertGreaterEqual(btn.width(), btn.sizeHint().width())

        set_language("en")
        self.app.processEvents()
        self.assertEqual(dialog.scenario_symptom_heading.text(), "Situation")
        self.assertIn("Get update notifications", dialog.scenario_title.text())

        reopened = open_help("scenario.remove_original_voice", context_widget=host)
        self.app.processEvents()
        self.assertIs(reopened, dialog)
        self.assertIs(dialog.right_stack.currentWidget(), dialog.scenario_page)
        self.assertEqual(dialog._current_scenario_id, "scenario.remove_original_voice")


if __name__ == "__main__":
    unittest.main()
