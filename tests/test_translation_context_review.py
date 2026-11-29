import os
import sys
import unittest
from tempfile import TemporaryDirectory
from unittest.mock import MagicMock, patch

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
APP_DIR = os.path.join(PROJECT_ROOT, "app")
UI_DIR = os.path.join(PROJECT_ROOT, "ui")
for p in (PROJECT_ROOT, APP_DIR, UI_DIR):
    if p not in sys.path:
        sys.path.insert(0, p)

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt, QSettings
from PySide6.QtWidgets import QApplication

# Ensure QApplication exists for Qt widget tests
app = QApplication.instance() or QApplication([])

from PySide6.QtWidgets import QDialog
from ui.controllers.subtitle_controller import (
    DialogueContextReviewDialog,
    SubtitleController,
    TranslationPromptDialog,
)
from app.translation.orchestrator import TranslationOrchestrator
from services.project_service import ProjectService


class TestTranslationPromptDialogContextOption(unittest.TestCase):
    def test_secondary_dialog_keeps_main_preset_and_uses_own_initial_prompt(self):
        with patch.dict(os.environ, {"CAPCAP_TRANSLATION_PRESET_ID": "main-sentinel"}):
            dialog = TranslationPromptDialog(None, src_lang="en", target_lang="vi",
                preset_id="general_default", custom_prompt="Translate secondary independently", persist_preset=False)
            before = dialog.settings.value("translation_preset_id")
            self.assertEqual(dialog.preset_combo.currentData(), "general_default")
            self.assertEqual(dialog.prompt_edit.toPlainText(), "Translate secondary independently")
            dialog._on_translate()
            self.assertEqual(dialog.selected_prompt, "Translate secondary independently")
            self.assertEqual(os.getenv("CAPCAP_TRANSLATION_PRESET_ID"), "main-sentinel")
            self.assertEqual(dialog.settings.value("translation_preset_id"), before)
            dialog.close()

    def setUp(self):
        for org, app_name in [("CapCap", "CapCap"), ("CapCap", "VideoTranslatorGUI")]:
            s = QSettings(org, app_name)
            s.setValue("auto_translation_context", "1")
            s.setValue("review_translation_context", "1")
            s.setValue("translation_provider", "google_ai_studio")
        self.orig_provider = os.environ.get("OPENAI_PROVIDER")
        os.environ["OPENAI_PROVIDER"] = "google_ai_studio"

    def tearDown(self):
        if self.orig_provider is not None:
            os.environ["OPENAI_PROVIDER"] = self.orig_provider
        else:
            os.environ.pop("OPENAI_PROVIDER", None)

    def test_review_checkbox_toggles_with_auto_context(self):
        parent = None
        dialog = TranslationPromptDialog(parent, src_lang="zh", target_lang="vi")

        # By default auto context is True, review context is enabled
        self.assertTrue(dialog.auto_context_cb.isEnabled())
        self.assertTrue(dialog.review_context_cb.isEnabled())
        self.assertTrue(dialog.review_context_cb.isChecked())

        # Unchecking auto context must disable review context
        dialog.auto_context_cb.setChecked(False)
        self.assertFalse(dialog.review_context_cb.isEnabled())
        self.assertFalse(dialog.review_context_cb.isChecked())

        # Checking auto context re-enables review context
        dialog.auto_context_cb.setChecked(True)
        self.assertTrue(dialog.review_context_cb.isEnabled())
        self.assertFalse(dialog.review_context_cb.isChecked())
        dialog.review_context_cb.setChecked(True)
        self.assertTrue(dialog.review_context_cb.isChecked())

    def test_saved_review_is_unchecked_when_auto_context_is_off(self):
        settings = QSettings("CapCap", "VideoTranslatorGUI")
        original = settings.value("auto_translation_context", "1")
        try:
            settings.setValue("auto_translation_context", "0")
            settings.setValue("review_translation_context", "1")
            dialog = TranslationPromptDialog(None, src_lang="zh", target_lang="vi")
            self.assertFalse(dialog.auto_context_cb.isChecked())
            self.assertFalse(dialog.review_context_cb.isChecked())
            self.assertFalse(dialog.review_context_cb.isEnabled())
        finally:
            settings.setValue("auto_translation_context", original)

    def test_save_prompts_stores_review_context_setting(self):
        dialog = TranslationPromptDialog(None, src_lang="zh", target_lang="vi")
        dialog.auto_context_cb.setChecked(True)
        dialog.review_context_cb.setChecked(True)
        dialog._on_translate()

        self.assertTrue(dialog.selected_auto_context)
        self.assertTrue(dialog.selected_review_context)
        self.assertEqual(dialog.settings.value("review_translation_context"), "1")

        # When auto context is unchecked, review context is forced to False
        dialog.auto_context_cb.setChecked(False)
        dialog.review_context_cb.setChecked(True)
        dialog._on_translate()
        self.assertFalse(dialog.selected_auto_context)
        self.assertFalse(dialog.selected_review_context)
        self.assertEqual(dialog.settings.value("review_translation_context"), "0")


class TestDialogueContextReviewDialog(unittest.TestCase):
    def setUp(self):
        self.settings = QSettings("CapCap", "CapCap")
        self.orig_review = self.settings.value("review_translation_context", "1")

    def tearDown(self):
        self.settings.setValue("review_translation_context", self.orig_review)

    def test_initial_content_and_edit_continue(self):
        initial_text = "Character A (anh) calls Character B (em)"
        dialog = DialogueContextReviewDialog(None, initial_context=initial_text)
        self.assertEqual(dialog.text_edit.toPlainText().strip(), initial_text)

        # User edits text
        dialog.text_edit.setPlainText("Character A (chị) calls Character B (em)")
        dialog._on_continue()

        self.assertEqual(dialog.result_context, "Character A (chị) calls Character B (em)")
        self.assertFalse(dialog.skipped)

    def test_skip_rules(self):
        initial_text = "Some rules"
        dialog = DialogueContextReviewDialog(None, initial_context=initial_text)
        dialog._on_skip()

        self.assertEqual(dialog.result_context, "__SKIP__")
        self.assertTrue(dialog.skipped)

    def test_dont_show_again_checkbox_updates_settings(self):
        dialog = DialogueContextReviewDialog(None, initial_context="rules")
        dialog.dont_show_again_cb.setChecked(True)
        dialog._on_continue()

        self.assertEqual(self.settings.value("review_translation_context"), "0")
        self.assertEqual(os.environ.get("CAPCAP_REVIEW_TRANSLATION_CONTEXT"), "0")

    @patch("ui.controllers.subtitle_controller.ContextExtractionWorker")
    def test_reanalyze_passes_user_feedback_to_worker(self, mock_worker_cls):
        mock_worker = MagicMock()
        mock_worker_cls.return_value = mock_worker

        segments = [{"start": 0.0, "end": 1.0, "text": "你好"}]
        dialog = DialogueContextReviewDialog(None, initial_context="rules", segments=segments)
        dialog.feedback_input.setText("Triều Tịch là nữ sinh viên, kẻ bám đuôi xưng mày-tao")
        dialog._on_reanalyze()

        mock_worker_cls.assert_called_once()
        _, kwargs = mock_worker_cls.call_args
        self.assertEqual(kwargs.get("user_guidance"), "Triều Tịch là nữ sinh viên, kẻ bám đuôi xưng mày-tao")
        self.assertEqual(kwargs.get("existing_context"), "rules")
        mock_worker.start.assert_called_once()


class TestOrchestratorContextGuidanceHandling(unittest.TestCase):
    def test_automatic_context_is_available_before_translate_batches(self):
        orch = TranslationOrchestrator()
        polisher = MagicMock()
        polisher.is_configured.return_value = True
        context = "A calls B em."
        callback = MagicMock()

        def polish(*args, **kwargs):
            callback.assert_called_once_with(context)
            return ["Xin chào"], [], "test_model"

        polisher.polish_batch.side_effect = polish

        with patch.dict(os.environ, {"CAPCAP_AUTO_TRANSLATION_CONTEXT": "1"}), \
             patch.object(orch, "_resolve_ai_provider", return_value=("google_ai_studio", polisher)), \
             patch("app.translation.orchestrator.learn_dialogue_context", return_value=context):
            result = orch.translate_segments(
                segments=[{"start": 0.0, "end": 1.0, "text": "你好"}],
                src_lang="zh",
                target_lang="vi",
                dialogue_context_callback=callback,
            )

        self.assertTrue(result.success)
        callback.assert_called_once_with(context)

    def test_skip_sentinel_bypasses_learning(self):
        orch = TranslationOrchestrator()
        # Mock _resolve_ai_provider
        mock_polisher = MagicMock()
        mock_polisher.is_configured.return_value = True
        mock_polisher.polish_batch.return_value = (["Xin chào"], [], "test_model")

        with patch.object(orch, "_resolve_ai_provider", return_value=("google_ai_studio", mock_polisher)), \
             patch("app.translation.orchestrator.learn_dialogue_context") as mock_learn:
            segments = [{"start": 0.0, "end": 1.0, "text": "你好"}]
            # With context_guidance="__SKIP__", learn_dialogue_context must NOT be called
            res = orch.translate_segments(
                segments=segments,
                src_lang="zh",
                target_lang="vi",
                context_guidance="__SKIP__",
            )
            mock_learn.assert_not_called()
            self.assertTrue(res.success)


class TestSubtitleControllerIntegration(unittest.TestCase):
    def setUp(self):
        self.gui = MagicMock()
        self.gui.ensure_current_project.return_value = None
        self.gui.build_current_translation_signature.return_value = ""
        self.gui.get_source_language_code.return_value = "zh"
        self.gui.get_target_language_code.return_value = "vi"
        self.gui.is_ai_polish_enabled.return_value = True
        self.gui.current_translated_segments = []
        self.gui.translated_text.toPlainText.return_value = ""
        self.gui.original_text.toPlainText.return_value = "1\n00:00:00,000 --> 00:00:01,000\n你好\n"
        self.gui.current_segments = [{"start": 0.0, "end": 1.0, "text": "你好", "speaker": "A"}]
        self.gui.translation_thread = None

        self.controller = SubtitleController(self.gui)
        self.controller._show_translation_progress = MagicMock()

    @patch("ui.controllers.subtitle_controller.DialogueContextReviewDialog")
    @patch("ui.controllers.subtitle_controller.QProgressDialog")
    @patch("ui.controllers.subtitle_controller.ContextExtractionWorker")
    def test_closing_review_keeps_result_for_the_project(self, worker_class, _progress_class, review_class):
        worker = worker_class.return_value
        context = "Nhân vật A gọi B là em."
        worker.start.side_effect = lambda: worker.context_ready.connect.call_args.args[0](context)
        review_class.return_value.exec.return_value = QDialog.Rejected

        with TemporaryDirectory() as project_root, TemporaryDirectory() as another_project:
            self.gui.current_project_state.project_root = project_root
            result = self.controller._extract_and_review_context(self.gui.current_segments, "zh", "vi", "chatgpt")
            self.assertIsNone(result)
            self.assertEqual(ProjectService.load_dialogue_context(project_root), context)
            self.assertEqual(ProjectService.load_dialogue_context(another_project), "")

    def test_saved_context_view_reopens_without_requesting_ai(self):
        from pathlib import Path
        from types import SimpleNamespace
        from PySide6.QtWidgets import QWidget, QPlainTextEdit
        from ui.main_window import VideoTranslatorGUI

        parent = QWidget()
        controller = SubtitleController(parent)
        context = "Bối cảnh học đường. A gọi B là em."
        with TemporaryDirectory() as project_root, TemporaryDirectory() as other_project:
            self.assertTrue(ProjectService.save_dialogue_context(project_root, context))
            gui = SimpleNamespace(current_project_state=SimpleNamespace(project_root=project_root))
            from PySide6.QtWidgets import QPushButton
            gui.view_dialogue_context_btn = QPushButton()
            VideoTranslatorGUI.refresh_saved_dialogue_context_button(gui)
            self.assertFalse(gui.view_dialogue_context_btn.isHidden())
            parent.current_project_state = gui.current_project_state

            def close_view(dialog):
                editor = dialog.findChild(QPlainTextEdit)
                self.assertEqual(editor.toPlainText(), context)
                self.assertTrue(editor.isReadOnly())
                return QDialog.Accepted

            with patch.object(QDialog, "exec", new=close_view), \
                 patch("ui.controllers.subtitle_controller.ContextExtractionWorker") as worker:
                controller.show_saved_dialogue_context()
                worker.assert_not_called()

            gui.current_project_state = SimpleNamespace(project_root=other_project)
            VideoTranslatorGUI.refresh_saved_dialogue_context_button(gui)
            self.assertTrue(gui.view_dialogue_context_btn.isHidden())
            self.assertTrue(Path(ProjectService.dialogue_context_path(project_root)).is_file())
            gui.view_dialogue_context_btn.deleteLater()
        parent.deleteLater()

    @patch("ui.controllers.subtitle_controller.TranslationPromptDialog")
    @patch("ui.controllers.subtitle_controller.TranslationWorker")
    def test_run_translation_calls_review_when_enabled(self, mock_worker_cls, mock_dialog_cls):
        mock_dialog = MagicMock()
        mock_dialog.exec.return_value = QDialog.Accepted
        mock_dialog.selected_provider = "google_ai_studio"
        mock_dialog.selected_batch_size = 50
        mock_dialog.selected_prompt = "custom prompt"
        mock_dialog.selected_auto_context = True
        mock_dialog.selected_review_context = True
        mock_dialog_cls.return_value = mock_dialog

        mock_worker_instance = MagicMock()
        mock_worker_cls.return_value = mock_worker_instance

        with patch.object(self.controller, "_extract_and_review_context", return_value="A calls B anh") as mock_review:
            self.controller.run_translation(show_prompt_dialog=True)

            mock_review.assert_called_once()
            mock_worker_cls.assert_called_once()
            _, kwargs = mock_worker_cls.call_args
            self.assertEqual(kwargs.get("context_guidance"), "A calls B anh")

    @patch("ui.controllers.subtitle_controller.TranslationPromptDialog")
    @patch("ui.controllers.subtitle_controller.TranslationWorker")
    def test_run_translation_bypasses_review_when_auto_context_disabled(self, mock_worker_cls, mock_dialog_cls):
        mock_dialog = MagicMock()
        mock_dialog.exec.return_value = QDialog.Accepted
        mock_dialog.selected_provider = "google_ai_studio"
        mock_dialog.selected_batch_size = 50
        mock_dialog.selected_prompt = ""
        mock_dialog.selected_auto_context = False
        mock_dialog.selected_review_context = False
        mock_dialog_cls.return_value = mock_dialog

        mock_worker_instance = MagicMock()
        mock_worker_cls.return_value = mock_worker_instance

        with patch.object(self.controller, "_extract_and_review_context") as mock_review:
            self.controller.run_translation(show_prompt_dialog=True)

            mock_review.assert_not_called()
            mock_worker_cls.assert_called_once()
            _, kwargs = mock_worker_cls.call_args
            self.assertEqual(kwargs.get("context_guidance"), "")

    @patch("ui.controllers.subtitle_controller.TranslationPromptDialog")
    @patch("ui.controllers.subtitle_controller.TranslationWorker")
    def test_run_translation_bypasses_review_when_provider_is_google(self, mock_worker_cls, mock_dialog_cls):
        mock_dialog = MagicMock()
        mock_dialog.exec.return_value = QDialog.Accepted
        mock_dialog.selected_provider = "google"
        mock_dialog.selected_batch_size = 50
        mock_dialog.selected_prompt = ""
        mock_dialog.selected_auto_context = True
        mock_dialog.selected_review_context = True
        mock_dialog_cls.return_value = mock_dialog

        mock_worker_instance = MagicMock()
        mock_worker_cls.return_value = mock_worker_instance

        with patch.object(self.controller, "_extract_and_review_context") as mock_review:
            self.controller.run_translation(show_prompt_dialog=True)

            mock_review.assert_not_called()
            mock_worker_cls.assert_called_once()
            _, kwargs = mock_worker_cls.call_args
            self.assertEqual(kwargs.get("context_guidance"), "")

    @patch("ui.controllers.subtitle_controller.TranslationPromptDialog")
    @patch("ui.controllers.subtitle_controller.TranslationWorker")
    def test_run_translation_aborts_when_user_cancels_review(self, mock_worker_cls, mock_dialog_cls):
        mock_dialog = MagicMock()
        mock_dialog.exec.return_value = QDialog.Accepted
        mock_dialog.selected_provider = "google_ai_studio"
        mock_dialog.selected_batch_size = 50
        mock_dialog.selected_prompt = ""
        mock_dialog.selected_auto_context = True
        mock_dialog.selected_review_context = True
        mock_dialog_cls.return_value = mock_dialog

        with patch.object(self.controller, "_extract_and_review_context", return_value=None) as mock_review:
            self.controller.run_translation(show_prompt_dialog=True)

            mock_review.assert_called_once()
            mock_worker_cls.assert_not_called()

    def test_on_translation_status_changed_updates_dialog(self):
        mock_dialog = MagicMock()
        mock_dialog._progress_str = "10/100 cues (10%)"
        mock_dialog._started_at = 100.0
        mock_dialog._action = "Translating"
        mock_dialog._provider = "Google AI Studio"
        self.gui._translation_progress_dialog = mock_dialog

        self.controller.on_translation_status_changed("bing", "Falling back to Bing...")
        mock_dialog.set_status.assert_called_once_with("bing", "Falling back to Bing...")

    def test_on_translation_finished_reports_bing_fallback(self):
        self.gui.video_path_edit.text.return_value = ""
        with patch("ui.controllers.subtitle_controller.QMessageBox.information") as mock_info:
            self.controller.on_translation_finished("1\n00:00:00,000 --> 00:00:01,000\nXin chào\n", "", "BING_FALLBACK\nwarning")
            mock_info.assert_called_once()
            _, args, _ = mock_info.mock_calls[0]
            self.assertIn("Bing Translator", args[2])
            self.assertEqual(self.gui._last_translation_provider, "bing")

    def test_on_translation_finished_reports_google_fallback(self):
        self.gui.video_path_edit.text.return_value = ""
        self.gui._last_translation_provider = "google_ai_studio"
        with patch("ui.controllers.subtitle_controller.QMessageBox.information") as mock_info:
            self.controller.on_translation_finished("1\n00:00:00,000 --> 00:00:01,000\nXin chào\n", "", "AI Provider is unavailable. Falling back to Google Translate...")
            mock_info.assert_called_once()
            _, args, _ = mock_info.mock_calls[0]
            self.assertIn("Google Translate", args[2])
            self.assertEqual(self.gui._last_translation_provider, "google")
            self.gui.apply_edited_translation.assert_called_with(show_message=False, force_apply=True, provider="google")



class TestCleanDialogueContext(unittest.TestCase):
    def test_replaces_latex_arrows(self):
        from app.translation.context_analyzer import clean_dialogue_context
        raw = "- Triều Tịch $\\leftrightarrow$ Kẻ bám đuôi: gọi Anh $\\rightarrow$ xưng Tôi."
        cleaned = clean_dialogue_context(raw)
        self.assertNotIn("leftrightarrow", cleaned)
        self.assertNotIn("rightarrow", cleaned)
        self.assertNotIn("$", cleaned)
        self.assertIn("↔", cleaned)
        self.assertIn("→", cleaned)


class TestLearnDialogueContextWithUserGuidance(unittest.TestCase):
    def test_short_dialogue_is_analyzed(self):
        from app.translation.context_analyzer import learn_dialogue_context
        polisher = MagicMock()
        polisher.generate_text.return_value = "A addresses B formally."
        result = learn_dialogue_context(
            source_segments=[{"text": "Hello, sir."}, {"text": "Hello."}],
            polisher=polisher,
        )
        polisher.generate_text.assert_called_once()
        self.assertEqual(result, "A addresses B formally.")

    def test_explicit_analysis_reports_provider_failure(self):
        from app.translation.errors import TranslationProviderError
        polisher = MagicMock()
        polisher.generate_text.side_effect = TranslationProviderError("ChatGPT send button unavailable")
        orch = TranslationOrchestrator()
        with patch.object(orch, "_resolve_ai_provider", return_value=("browser_ai", polisher)):
            with self.assertRaisesRegex(TranslationProviderError, "send button unavailable"):
                orch.extract_dialogue_context(segments=[{"text": "Hello."}], override_provider="browser_ai")

    def test_explicit_analysis_reports_empty_response(self):
        from app.translation.errors import TranslationProviderError
        polisher = MagicMock()
        polisher.generate_text.return_value = "   "
        orch = TranslationOrchestrator()
        with patch.object(orch, "_resolve_ai_provider", return_value=("browser_ai", polisher)):
            with self.assertRaisesRegex(TranslationProviderError, "empty character profiles"):
                orch.extract_dialogue_context(segments=[{"text": "Hello."}])

    def test_optional_analysis_still_allows_translation_after_failure(self):
        from app.translation.context_analyzer import learn_dialogue_context
        polisher = MagicMock()
        polisher.generate_text.side_effect = RuntimeError("offline")
        self.assertEqual(learn_dialogue_context(source_segments=[{"text": "Hello."}], polisher=polisher), "")

    def test_user_guidance_injected_into_prompt(self):
        from app.translation.context_analyzer import learn_dialogue_context

        mock_polisher = MagicMock()
        mock_polisher.generate_text.return_value = "### Hồ sơ nhân vật & Quy tắc xưng hô bắt buộc:\n- A ↔ B: mày - tao"

        segments = [
            {"text": "Line 1"},
            {"text": "Line 2"},
            {"text": "Line 3"},
        ]
        result = learn_dialogue_context(
            source_segments=segments,
            polisher=mock_polisher,
            src_lang="zh-Hans",
            target_lang="vi",
            user_guidance="A và B là kẻ thù, xưng mày-tao",
        )

        mock_polisher.generate_text.assert_called_once()
        _, kwargs = mock_polisher.generate_text.call_args
        system_msg = kwargs.get("system_msg", "")
        self.assertIn("CRITICAL USER CORRECTIONS & GUIDANCE", system_msg)
        self.assertIn("A và B là kẻ thù, xưng mày-tao", system_msg)
        self.assertIn("mày - tao", result)

    def test_existing_context_injected_into_prompt(self):
        from app.translation.context_analyzer import learn_dialogue_context

        mock_polisher = MagicMock()
        mock_polisher.generate_text.return_value = "### Hồ sơ nhân vật & Quy tắc xưng hô bắt buộc:\n- Triều Tịch ↔ Lưu Giai Ngọc: anh - em"

        segments = [{"text": "Line 1"}, {"text": "Line 2"}, {"text": "Line 3"}]
        result = learn_dialogue_context(
            source_segments=segments,
            polisher=mock_polisher,
            src_lang="zh-Hans",
            target_lang="vi",
            user_guidance="Ngược 2 nhân vật Triều Tịch và Lưu Giai Ngọc rồi, đảo lại",
            existing_context="Triều Tịch: Nữ; Lưu Giai Ngọc: Nam",
        )

        mock_polisher.generate_text.assert_called_once()
        _, kwargs = mock_polisher.generate_text.call_args
        system_msg = kwargs.get("system_msg", "")
        self.assertIn("PREVIOUS DRAFT OF CHARACTER PROFILES", system_msg)
        self.assertIn("Triều Tịch: Nữ; Lưu Giai Ngọc: Nam", system_msg)
        self.assertIn("Ngược 2 nhân vật Triều Tịch và Lưu Giai Ngọc rồi, đảo lại", system_msg)
        self.assertIn("SWAP their roles, genders, and addressing rules", system_msg)


class TestRollingBatchesMultiBatch(unittest.TestCase):
    @patch("app.translation.orchestrator.time.sleep")
    def test_multi_batch_calls_sleep_without_name_error(self, mock_sleep):
        orchestrator = TranslationOrchestrator()
        mock_polisher = MagicMock()
        mock_polisher.polish_batch.side_effect = [
            (["Dòng 1"], [], "gemini-3.5-flash"),
            (["Dòng 2"], [], "gemini-3.5-flash"),
        ]

        batches = [
            (["Line 1"], None, 100, None),
            (["Line 2"], None, 100, None),
        ]
        texts, providers, warnings = orchestrator._run_ai_batches_sequential(
            polisher=mock_polisher,
            batches=batches,
            src_lang="zh-Hans",
            target_lang="vi",
            style_instruction="",
            custom_system_prompt="",
            context_guidance="",
        )

        self.assertEqual(texts, ["Dòng 1", "Dòng 2"])
        mock_sleep.assert_called_once_with(0.25)


class TestTranslationCancellation(unittest.TestCase):
    def test_orchestrator_immediate_cancel(self):
        orchestrator = TranslationOrchestrator()
        result = orchestrator.translate_segments(
            segments=[{"start": "00:00:01,000", "end": "00:00:02,000", "text": "你好"}],
            is_canceled=lambda: True,
        )
        self.assertFalse(result.success)
        self.assertEqual(result.errors, ["canceled"])

    def test_orchestrator_cancel_during_sequential_batches(self):
        orchestrator = TranslationOrchestrator()
        mock_polisher = MagicMock()
        batches = [(["Line 1"], None, 100, None), (["Line 2"], None, 100, None)]
        with self.assertRaises(InterruptedError):
            orchestrator._run_ai_batches_sequential(
                polisher=mock_polisher,
                batches=batches,
                src_lang="zh-Hans",
                target_lang="vi",
                style_instruction="",
                is_canceled=lambda: True,
            )

    def test_orchestrator_cancel_during_google_translate(self):
        orchestrator = TranslationOrchestrator()
        with self.assertRaises(InterruptedError):
            orchestrator._run_google_translate(
                segments=[{"start": 1, "end": 2, "text": "test"}],
                source_texts=["test"],
                normalized_src="zh-Hans",
                target_lang="vi",
                ms_batch_size=50,
                batch_callback=None,
                warnings=[],
                is_canceled=lambda: True,
            )

    def test_translation_worker_cancel(self):
        from ui.worker_adapters.processing_workers import TranslationWorker
        worker = TranslationWorker(
            srt_text="1\n00:00:01,000 --> 00:00:02,000\nHello\n",
            model_path="",
            src_lang="en",
            target_lang="vi",
            enable_polish=False,
            provider="google",
        )
        worker.cancel()
        self.assertTrue(worker._is_canceled)

        finished_signal = []
        worker.finished.connect(lambda srt, err, notice: finished_signal.append((srt, err, notice)))
        worker.run()
        self.assertEqual(len(finished_signal), 1)
        self.assertEqual(finished_signal[0], ("", "canceled", ""))

    def test_subtitle_controller_on_translation_canceled(self):
        mock_gui = MagicMock()
        mock_gui._retiring_workers = []
        mock_worker = MagicMock()
        mock_worker.isFinished.return_value = False
        mock_gui.translation_thread = mock_worker
        controller = SubtitleController(mock_gui)

        controller._on_translation_canceled()
        mock_worker.cancel.assert_called_once()
        self.assertIsNone(mock_gui.translation_thread)
        self.assertIn(mock_worker, mock_gui._retiring_workers)
        mock_gui.log.assert_any_call("[Translation] Canceling translation request...")
        mock_gui.log.assert_any_call("[Translation] Translation canceled by user.")

    def test_subtitle_controller_on_translation_canceled_already_finished(self):
        mock_gui = MagicMock()
        mock_gui._retiring_workers = []
        mock_worker = MagicMock()
        mock_worker.isFinished.return_value = True
        mock_gui.translation_thread = mock_worker
        controller = SubtitleController(mock_gui)

        controller._on_translation_canceled()
        mock_worker.cancel.assert_called_once()
        self.assertIsNone(mock_gui.translation_thread)
        self.assertNotIn(mock_worker, mock_gui._retiring_workers)

    def test_polisher_sliced_sleep_cancels_promptly(self):
        import threading
        import time
        from app.translation.providers.gemini_polisher import OpenAICompatiblePolisherProvider

        polisher = OpenAICompatiblePolisherProvider(
            provider_id="test",
            display_name="Test Polisher",
            env_prefix="TEST",
            default_base_url="http://localhost",
            default_model="test-model",
        )
        polisher.api_key = "test_key"
        polisher.model_name = "test_model"

        # 1. Immediate cancel
        with self.assertRaises(InterruptedError):
            polisher.polish_batch(
                source_texts=["Hello"],
                src_lang="en",
                target_lang="vi",
                is_canceled=lambda: True,
            )

        # 2. Cancel during retry backoff sleep cancels promptly (<1.0s vs 2.0s normal sleep)
        mock_client = MagicMock()
        mock_client.chat.completions.create.side_effect = Exception("503 Service Unavailable")
        polisher._client = mock_client

        canceled = False
        def cancel_check():
            return canceled

        def trigger_cancel_later():
            time.sleep(0.05)
            nonlocal canceled
            canceled = True

        t = threading.Thread(target=trigger_cancel_later)
        t.start()

        start_time = time.monotonic()
        with self.assertRaises(InterruptedError):
            polisher.polish_batch(
                source_texts=["Hello"],
                src_lang="en",
                target_lang="vi",
                is_canceled=cancel_check,
            )
        elapsed = time.monotonic() - start_time
        t.join()
        self.assertLess(elapsed, 1.0)

    def test_subtitle_controller_on_finished_canceled(self):
        mock_gui = MagicMock()
        mock_gui.translated_text.toPlainText.return_value = "Translating with the selected provider... please wait."
        controller = SubtitleController(mock_gui)

        controller.on_translation_finished("", "canceled", "")
        mock_gui.update_project_step.assert_called_with("translate_raw", "pending")
        mock_gui.refresh_ui_state.assert_called_once()
        mock_gui.show_error.assert_not_called()


class TestOllamaBatchingAndContext(unittest.TestCase):
    def test_ollama_completion_kwargs_includes_num_ctx(self):
        from app.translation.providers.gemini_polisher import OpenAICompatiblePolisherProvider

        polisher = OpenAICompatiblePolisherProvider(
            provider_id="ollama",
            display_name="Ollama",
            env_prefix="OPENAI",
            default_base_url="http://localhost:11434/v1",
            default_model="gemma4:31b-cloud",
        )
        kwargs = polisher._build_completion_kwargs(
            system_msg="system message",
            user_msg="user message",
            max_tokens=4096,
            timeout=60,
        )
        self.assertIn("extra_body", kwargs)
        self.assertEqual(kwargs["extra_body"], {"options": {"num_ctx": 16384}})

    def test_ollama_completion_kwargs_custom_num_ctx(self):
        from app.translation.providers.gemini_polisher import OpenAICompatiblePolisherProvider

        polisher = OpenAICompatiblePolisherProvider(
            provider_id="custom",
            display_name="Custom Ollama",
            env_prefix="OPENAI",
            default_base_url="http://localhost:11434/v1",
            default_model="custom-model",
        )
        with patch.dict(os.environ, {"CAPCAP_OLLAMA_NUM_CTX": "8192"}):
            kwargs = polisher._build_completion_kwargs(
                system_msg="sys",
                user_msg="usr",
                max_tokens=4096,
                timeout=60,
            )
            self.assertIn("extra_body", kwargs)
            self.assertEqual(kwargs["extra_body"], {"options": {"num_ctx": 8192}})

    def test_ollama_extra_body_fallback_on_unsupported_endpoint(self):
        from app.translation.providers.gemini_polisher import OpenAICompatiblePolisherProvider

        polisher = OpenAICompatiblePolisherProvider(
            provider_id="ollama",
            display_name="Ollama",
            env_prefix="OPENAI",
            default_base_url="http://localhost:11434/v1",
            default_model="gemma4:31b-cloud",
        )
        polisher.api_key = "test"
        mock_client = MagicMock()
        first_call = True

        def fake_create(**kwargs):
            nonlocal first_call
            if first_call and "extra_body" in kwargs:
                first_call = False
                raise Exception("unexpected keyword extra_body or options")
            mock_resp = MagicMock()
            mock_resp.choices = [MagicMock(message=MagicMock(content="1. Line 1"))]
            return mock_resp

        mock_client.chat.completions.create.side_effect = fake_create
        polisher._client = mock_client

        lines, _, _ = polisher.polish_batch(
            source_texts=["Line 1"],
            src_lang="zh",
            target_lang="vi",
        )
        self.assertEqual(lines, ["Line 1"])
        self.assertEqual(mock_client.chat.completions.create.call_count, 2)

    def test_ollama_build_ai_batches_caps_at_25_segments(self):
        source_texts = [f"Segment {i}" for i in range(1, 61)]
        batches, is_single_pass = TranslationOrchestrator._build_ai_batches(
            source_texts=source_texts,
            translated_texts=None,
            source_speakers=None,
            requested_max_segments=60,
            provider_type="ollama",
        )
        self.assertFalse(is_single_pass)
        self.assertGreater(len(batches), 1)
        total_segments = 0
        for current_source, _, _, _ in batches:
            self.assertLessEqual(len(current_source), 25)
            total_segments += len(current_source)
        self.assertEqual(total_segments, 60)

    def test_ollama_single_pass_threshold(self):
        source_texts_30 = [f"Segment {i}" for i in range(1, 31)]
        batches_30, is_single_pass_30 = TranslationOrchestrator._build_ai_batches(
            source_texts=source_texts_30,
            translated_texts=None,
            source_speakers=None,
            requested_max_segments=50,
            provider_type="ollama",
        )
        self.assertTrue(is_single_pass_30)
        self.assertEqual(len(batches_30), 1)

        source_texts_31 = [f"Segment {i}" for i in range(1, 32)]
        batches_31, is_single_pass_31 = TranslationOrchestrator._build_ai_batches(
            source_texts=source_texts_31,
            translated_texts=None,
            source_speakers=None,
            requested_max_segments=50,
            provider_type="ollama",
        )
        self.assertFalse(is_single_pass_31)


if __name__ == "__main__":
    unittest.main()



