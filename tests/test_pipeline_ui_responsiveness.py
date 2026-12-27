import importlib
import io
import os
import sys
import tempfile
import threading
import time
import unittest
import wave
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import MagicMock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[1]
for path in (str(ROOT / "ui"), str(ROOT / "app"), str(ROOT)):
    if path not in sys.path:
        sys.path.insert(0, path)

from PySide6.QtCore import QCoreApplication, QObject, QTimer

from ui.controllers import pipeline_controller as pc
from ui.worker_adapters.processing_workers import PrepareWorkflowWorker
import ocr_processor
import sensevoice_processor
import services.chunking_service as chunking_service
import vocal_processor
import whisper_processor


def _ensure_qapp():
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _load_ui_module(name):
    with patch.object(sys, "path", [str(ROOT / "ui"), *sys.path]):
        return importlib.import_module(name)


class _DummyGui(QObject):
    def __init__(self):
        super().__init__()
        self._pipeline_active = True
        self.logs = []

    def log(self, message):
        self.logs.append(message)


def _pump_events_until(predicate, timeout=0.45):
    app = _ensure_qapp()
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        app.processEvents()
        if predicate():
            return True
        time.sleep(0.01)
    app.processEvents()
    return predicate()


class TestPipelineUiResponsiveness(unittest.TestCase):
    def setUp(self):
        _ensure_qapp()
        self.gui = _DummyGui()
        self.controller = pc.PipelineController(self.gui)
        self.controller.prepare_run_id = 7
        self.controller._on_prepare_step_started = MagicMock()
        self.controller._on_prepare_step_progress = MagicMock()

    def tearDown(self):
        self.controller._stop_prepare_status_polling()
        self.controller._stop_local_worker_server()

    def test_start_local_worker_server_does_not_wait_on_main_thread_and_lowers_priority_on_windows(self):
        fake_proc = MagicMock()
        fake_proc.stdout = None
        with patch.object(self.controller, "_find_free_local_port", return_value=45678), \
             patch.object(self.controller, "_wait_for_local_worker_server",
                          side_effect=AssertionError("Must not block main thread waiting for worker")) as wait_mock, \
             patch.object(self.controller, "_start_worker_log_forwarding") as log_mock, \
             patch.object(pc.subprocess, "Popen", return_value=fake_proc) as popen_mock:
            self.controller._start_local_worker_server(processing_device="cpu")

        wait_mock.assert_not_called()
        log_mock.assert_called_once()
        popen_mock.assert_called_once()
        self.assertEqual(self.controller.local_worker_api_url, "http://127.0.0.1:45678")
        if os.name == "nt":
            creationflags = int(popen_mock.call_args.kwargs.get("creationflags", 0))
            self.assertTrue(creationflags & 0x00004000, f"Expected BELOW_NORMAL_PRIORITY_CLASS in {creationflags:#x}")

    def test_prepare_workflow_worker_calls_before_remote_request_right_before_post(self):
        events = []

        def before_request():
            events.append(("before_remote_request", threading.get_ident()))

        def fake_post(endpoint, payload, timeout=0, retries=1):
            events.append(("post", endpoint, threading.get_ident()))
            return {"project_state_path": "project_state.json"}

        worker = PrepareWorkflowWorker(
            workspace_root=str(ROOT),
            video_path="input.mp4",
            mode="subtitle",
            audio_handling_mode="keep",
            source_language="en",
            target_language="vi",
            translator_ai="mock",
            optimize_subtitles=False,
            translator_style="natural",
            whisper_model_name="small",
            remote_api_url="http://127.0.0.1:5000",
            remote_api_token="tok",
            force_remote_api=True,
            before_remote_request=before_request,
        )
        finished_results = []
        worker.finished.connect(lambda path, err: finished_results.append((path, err)))

        with patch("remote_api.remote_api_post", side_effect=fake_post), \
             patch("ui.worker_adapters.processing_workers._get_voice_preview_utils") as voice_utils:
            voice_utils.return_value.voice_provider.return_value = "edge"
            t = threading.Thread(target=worker.run)
            t.start()
            t.join(timeout=2.0)

        self.assertFalse(t.is_alive())
        self.assertEqual(len(events), 2)
        self.assertEqual(events[0][0], "before_remote_request")
        self.assertEqual(events[1][0], "post")
        self.assertEqual(events[1][1], "/v1/prepare")
        self.assertEqual(events[0][1], events[1][2])
        self.assertNotEqual(events[0][1], threading.get_ident())

    def test_start_prepare_status_polling_uses_daemon_thread_no_qtimer_no_proxy_and_deduplicates(self):
        self.controller.local_worker_api_url = "http://127.0.0.1:45679"
        self.controller.local_worker_api_token = "secret"

        snapshots = iter([
            ("transcription", 10, "Running", "line 1"),
            ("transcription", 10, "Running", "line 1"),
            ("transcription", 25, "Running", "line 2"),
        ])
        received = []
        delivered_threads = []
        main_thread_id = threading.get_ident()
        seen_openers = []
        fake_opener = object()

        def fake_fetch(api_url, token, opener=None):
            seen_openers.append(opener)
            try:
                return next(snapshots)
            except StopIteration:
                self.controller._poll_stop_event.set()
                return None

        orig_handle = self.controller._handle_status_update

        def spy_handle(run_id, phase, progress, message, detail):
            delivered_threads.append(threading.get_ident())
            received.append((run_id, phase, progress, message, detail))
            orig_handle(run_id, phase, progress, message, detail)

        self.controller._handle_status_update = spy_handle

        with patch.object(pc, "_no_proxy_opener", return_value=fake_opener) as opener_mock, \
             patch.object(pc, "QTimer", side_effect=AssertionError("QTimer must not be used for status polling")), \
             patch.object(self.controller, "_fetch_prepare_status", side_effect=fake_fetch):
            self.controller._start_prepare_status_polling()
            poll_thread = self.controller._status_poll_thread
            self.assertIsNotNone(poll_thread)
            self.assertTrue(poll_thread.daemon)
            self.assertEqual(poll_thread.name, "PrepareStatusPoller")
            self.assertIsNone(self.controller.prepare_status_timer)
            poll_thread.join(timeout=2.0)

        self.assertTrue(_pump_events_until(lambda: len(received) == 2))
        opener_mock.assert_called_once()
        self.assertTrue(all(op is fake_opener for op in seen_openers))
        self.assertEqual(received, [
            (7, "transcription", 10, "Running", "line 1"),
            (7, "transcription", 25, "Running", "line 2"),
        ])
        self.assertEqual(delivered_threads, [main_thread_id, main_thread_id])

    def test_start_worker_log_forwarding_uses_bridge_not_singleshot_and_ignores_stale_run_id(self):
        fake_proc = MagicMock()
        fake_proc.stdout = io.BytesIO(
            b"[ASR Progress] 40% chunk 2/5\n"
            b"[Vocal Separation Progress] 80% done\n"
        )
        self.controller.local_worker_process = fake_proc
        self.controller.prepare_run_id = 7

        with patch.object(QTimer, "singleShot",
                          side_effect=AssertionError("QTimer.singleShot must not be called from log thread")) as single_shot:
            self.controller._start_worker_log_forwarding()
            self.controller.worker_log_thread.join(timeout=2.0)

        self.assertTrue(_pump_events_until(lambda: self.controller._on_prepare_step_progress.call_count == 2))
        single_shot.assert_not_called()
        calls = self.controller._on_prepare_step_progress.call_args_list
        self.assertEqual(calls[0].args, ("transcription", 40))
        self.assertEqual(calls[0].kwargs, {"detail": "[ASR Progress] 40% chunk 2/5"})
        self.assertEqual(calls[1].args, ("separation", 80))
        self.assertEqual(calls[1].kwargs, {"detail": "[Vocal Separation Progress] 80% done"})

        # Stale run_id must be ignored.
        self.controller._on_prepare_step_progress.reset_mock()
        fake_proc_stale = MagicMock()
        fake_proc_stale.stdout = io.BytesIO(b"[ASR Progress] 99% old run\n")
        self.controller.local_worker_process = fake_proc_stale
        self.controller.prepare_run_id = 7
        self.controller._start_worker_log_forwarding()
        self.controller.prepare_run_id = 8
        self.controller.worker_log_thread.join(timeout=2.0)
        _pump_events_until(lambda: False, timeout=0.05)
        self.controller._on_prepare_step_progress.assert_not_called()

    def test_signal_bridge_delivers_from_background_thread_to_main_thread(self):
        main_thread_id = threading.get_ident()
        delivered = []
        self.controller._handle_status_update = lambda *args: delivered.append((threading.get_ident(), args))

        def emit_from_worker():
            self.controller._signals.status_updated.emit(7, "separation", 55, "Working", "halfway")

        worker = threading.Thread(target=emit_from_worker)
        worker.start()
        worker.join(timeout=1.0)

        self.assertTrue(_pump_events_until(lambda: len(delivered) == 1))
        self.assertEqual(delivered[0][0], main_thread_id)
        self.assertEqual(delivered[0][1], (7, "separation", 55, "Working", "halfway"))

    def test_stop_local_worker_server_clears_state_and_returns_without_blocking(self):
        kill_started = threading.Event()
        release_kill = threading.Event()
        fake_proc = MagicMock()
        fake_proc.stdout = MagicMock()
        fake_proc.stdout.closed = False
        fake_log_thread = MagicMock()
        fake_log_thread.is_alive.return_value = True

        self.controller.local_worker_process = fake_proc
        self.controller.local_worker_api_url = "http://127.0.0.1:45680"
        self.controller.local_worker_api_token = "tok"
        self.controller.worker_log_thread = fake_log_thread

        def slow_kill(proc):
            kill_started.set()
            release_kill.wait(timeout=0.4)

        try:
            with patch.object(self.controller, "_kill_process_tree", side_effect=slow_kill):
                start = time.monotonic()
                self.controller._stop_local_worker_server()
                elapsed = time.monotonic() - start

                self.assertLess(elapsed, 0.2)
                self.assertIsNone(self.controller.local_worker_process)
                self.assertEqual(self.controller.local_worker_api_url, "")
                self.assertEqual(self.controller.local_worker_api_token, "")
                self.assertIsNone(self.controller.worker_log_thread)
                self.assertTrue(kill_started.wait(timeout=0.3))
                self.assertFalse(release_kill.is_set())
        finally:
            release_kill.set()
            for t in list(self.controller._worker_cleanup_threads):
                t.join(timeout=1.0)

    def test_whisper_default_cpu_threads(self):
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("CAPCAP_WHISPER_CPU_THREADS", None)
            with patch("whisper_processor.os.cpu_count", return_value=4):
                self.assertEqual(whisper_processor._default_whisper_cpu_threads(1), 3)
            with patch("whisper_processor.os.cpu_count", return_value=8):
                self.assertEqual(whisper_processor._default_whisper_cpu_threads(1), 4)
                self.assertEqual(whisper_processor._default_whisper_cpu_threads(3), 2)
        with patch.dict(os.environ, {"CAPCAP_WHISPER_CPU_THREADS": "5"}):
            self.assertEqual(whisper_processor._default_whisper_cpu_threads(3), 5)

    def test_vocal_processor_get_session_threads_cpu_only_and_skips_sess_options_on_cuda(self):
        fake_session = object()
        # CPU-only
        vocal_processor._ONNX_SESSION = None
        fake_sess_options = MagicMock()
        with patch.object(vocal_processor, "_model_path", return_value="model.onnx"), \
             patch.object(vocal_processor.os.path, "exists", return_value=True), \
             patch.object(vocal_processor, "_ensure_cuda_runtime"), \
             patch.object(vocal_processor.os, "cpu_count", return_value=8), \
             patch.object(vocal_processor.ort, "get_available_providers", return_value=["CPUExecutionProvider"]), \
             patch.object(vocal_processor.ort, "SessionOptions", return_value=fake_sess_options), \
             patch.object(vocal_processor.ort, "InferenceSession", return_value=fake_session) as session_mock:
            result = vocal_processor._get_session()
        self.assertIs(result, fake_session)
        session_mock.assert_called_once()
        self.assertIs(session_mock.call_args.kwargs.get("sess_options"), fake_sess_options)
        self.assertEqual(session_mock.call_args.kwargs.get("providers"), ["CPUExecutionProvider"])
        self.assertTrue(1 <= fake_sess_options.intra_op_num_threads <= 4)
        self.assertEqual(fake_sess_options.inter_op_num_threads, 1)

        # CUDA available
        vocal_processor._ONNX_SESSION = None
        with patch.object(vocal_processor, "_model_path", return_value="model.onnx"), \
             patch.object(vocal_processor.os.path, "exists", return_value=True), \
             patch.object(vocal_processor, "_ensure_cuda_runtime"), \
             patch.object(vocal_processor.ort, "get_available_providers",
                          return_value=["CUDAExecutionProvider", "CPUExecutionProvider"]), \
             patch.object(vocal_processor.ort, "InferenceSession", return_value=fake_session) as session_mock:
            result = vocal_processor._get_session()
        self.assertIs(result, fake_session)
        session_mock.assert_called_once_with(
            "model.onnx",
            providers=["CUDAExecutionProvider", "CPUExecutionProvider"],
        )
        self.assertNotIn("sess_options", session_mock.call_args.kwargs)
        vocal_processor._ONNX_SESSION = None

    def test_sensevoice_default_threads(self):
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("CAPCAP_SENSEVOICE_THREADS", None)
            with patch("sensevoice_processor.os.cpu_count", return_value=2):
                self.assertEqual(sensevoice_processor._default_sensevoice_threads(), 1)
            with patch("sensevoice_processor.os.cpu_count", return_value=4):
                self.assertEqual(sensevoice_processor._default_sensevoice_threads(), 3)
            with patch("sensevoice_processor.os.cpu_count", return_value=8):
                self.assertEqual(sensevoice_processor._default_sensevoice_threads(), 4)
        with patch.dict(os.environ, {"CAPCAP_SENSEVOICE_THREADS": "6"}):
            self.assertEqual(sensevoice_processor._default_sensevoice_threads(), 6)

    def test_remote_api_post_preserves_explicit_tuple_timeout(self):
        import remote_api

        response = MagicMock()
        response.ok = True
        response.json.return_value = {"ok": True}
        with patch.object(remote_api.requests, "post", return_value=response) as post_mock, \
             patch.object(
                 remote_api,
                 "remote_api_timeout_seconds",
                 side_effect=AssertionError("Explicit timeout must not be replaced"),
             ):
            result = remote_api.remote_api_post(
                "/v1/prepare",
                {"video_path": "input.mp4"},
                timeout=(15, None),
                retries=1,
            )

        self.assertEqual(result, {"ok": True})
        post_mock.assert_called_once()
        self.assertEqual(post_mock.call_args.kwargs["timeout"], (15, None))

    def _make_prepare_worker(self, **overrides):
        params = dict(
            workspace_root=str(ROOT),
            video_path="input.mp4",
            mode="subtitle",
            audio_handling_mode="keep",
            source_language="en",
            target_language="vi",
            translator_ai="mock",
            optimize_subtitles=False,
            translator_style="natural",
            whisper_model_name="small",
            remote_api_url="http://127.0.0.1:5000",
            remote_api_token="tok",
        )
        params.update(overrides)
        return PrepareWorkflowWorker(**params)

    def test_prepare_workflow_worker_timeout_for_local_and_remote_api(self):
        cases = [
            (True, (15, None)),
            (False, 3600),
        ]
        for force_remote, expected_timeout in cases:
            with self.subTest(force_remote_api=force_remote):
                worker = self._make_prepare_worker(force_remote_api=force_remote)
                finished_results = []
                worker.finished.connect(lambda path, err: finished_results.append((path, err)))
                fake_post = MagicMock(return_value={"project_state_path": "project_state.json"})
                with patch("remote_api.remote_api_post", fake_post), \
                     patch("runtime_profile.is_remote_profile", return_value=True), \
                     patch("ui.worker_adapters.processing_workers._get_voice_preview_utils") as voice_utils:
                    voice_utils.return_value.voice_provider.return_value = "edge"
                    worker.run()

                self.assertEqual(finished_results, [("project_state.json", "")])
                fake_post.assert_called_once()
                self.assertEqual(fake_post.call_args.kwargs["timeout"], expected_timeout)

    def test_long_video_warning_cpu_under_threshold_skips_dialog(self):
        self.gui.timeline = SimpleNamespace(_base_video_duration=1200.0)
        with patch.dict(os.environ, {"CAPCAP_DEVICE": "cpu"}, clear=False):
            os.environ.pop("CAPCAP_LONG_VIDEO_WARN_CPU_SECONDS", None)
            os.environ.pop("CAPCAP_LONG_VIDEO_WARN_CUDA_SECONDS", None)
            with patch.object(pc.QMessageBox, "question") as question:
                self.assertTrue(self.controller._confirm_long_video_if_needed("input.mp4"))
        question.assert_not_called()

    def test_long_video_warning_cpu_over_threshold_returns_question_result(self):
        self.gui.timeline = SimpleNamespace(_base_video_duration=2700.0)
        with patch.dict(os.environ, {"CAPCAP_DEVICE": "cpu"}, clear=False):
            os.environ.pop("CAPCAP_LONG_VIDEO_WARN_CPU_SECONDS", None)
            os.environ.pop("CAPCAP_LONG_VIDEO_WARN_CUDA_SECONDS", None)
            with patch.object(pc.QMessageBox, "question", return_value=pc.QMessageBox.No) as question:
                self.assertFalse(self.controller._confirm_long_video_if_needed("input.mp4"))
            question.assert_called_once()
            with patch.object(pc.QMessageBox, "question", return_value=pc.QMessageBox.Yes) as question:
                self.assertTrue(self.controller._confirm_long_video_if_needed("input.mp4"))
            question.assert_called_once()

    def test_long_video_warning_cancel_in_run_all_pipeline_leaves_state_untouched(self):
        self.gui.timeline = SimpleNamespace(_base_video_duration=2700.0)
        self.gui._pipeline_active = False
        self.controller.start_prepare_workflow = MagicMock()
        prepare_run_id = self.controller.prepare_run_id
        with patch.dict(os.environ, {"CAPCAP_DEVICE": "cpu"}, clear=False):
            os.environ.pop("CAPCAP_LONG_VIDEO_WARN_CPU_SECONDS", None)
            os.environ.pop("CAPCAP_LONG_VIDEO_WARN_CUDA_SECONDS", None)
            with patch.object(pc.os.path, "exists", return_value=True), \
                 patch.object(pc.QMessageBox, "question", return_value=pc.QMessageBox.No) as question:
                self.controller.run_all_pipeline("input.mp4")

        question.assert_called_once()
        self.assertFalse(self.gui._pipeline_active)
        self.assertEqual(self.controller.prepare_run_id, prepare_run_id)
        self.controller.start_prepare_workflow.assert_not_called()
        self.assertIsNone(self.controller.progress_dialog)

    def test_long_video_warning_cuda_thresholds(self):
        self.gui.timeline = SimpleNamespace(_base_video_duration=2700.0)
        with patch.dict(os.environ, {"CAPCAP_DEVICE": "cuda"}, clear=False):
            os.environ.pop("CAPCAP_LONG_VIDEO_WARN_CPU_SECONDS", None)
            os.environ.pop("CAPCAP_LONG_VIDEO_WARN_CUDA_SECONDS", None)
            with patch.object(pc.QMessageBox, "question") as question:
                self.assertTrue(self.controller._confirm_long_video_if_needed("input.mp4"))
        question.assert_not_called()

        self.gui.timeline = SimpleNamespace(_base_video_duration=9000.0)
        with patch.dict(os.environ, {"CAPCAP_DEVICE": "cuda"}, clear=False):
            os.environ.pop("CAPCAP_LONG_VIDEO_WARN_CPU_SECONDS", None)
            os.environ.pop("CAPCAP_LONG_VIDEO_WARN_CUDA_SECONDS", None)
            with patch.object(pc.QMessageBox, "question", return_value=pc.QMessageBox.Yes) as question:
                self.assertTrue(self.controller._confirm_long_video_if_needed("input.mp4"))
        question.assert_called_once()

    def test_long_video_warning_vietnamese_translations_exist(self):
        from ui import i18n

        cpu_key = (
            "This video is {minutes} minutes long and is running on CPU.\n\n"
            "Processing may take a long time and use significant RAM. For smoother performance, "
            "consider splitting it into 15-30 minute parts or using SenseVoice / Whisper small with Fast audio mode.\n\n"
            "Do you want to continue?"
        )
        cuda_key = (
            "This video is {minutes} minutes long.\n\n"
            "Processing a very long video requires extra temporary disk space and time for translation and voiceover.\n\n"
            "Do you want to continue?"
        )
        self.assertEqual(i18n.VI_TRANSLATIONS["Long Video Warning"], "Cảnh báo video dài")
        self.assertEqual(
            i18n.VI_TRANSLATIONS[cpu_key],
            "Video này dài {minutes} phút và đang xử lý bằng CPU.\n\n"
            "Quá trình chạy có thể mất nhiều thời gian và tốn RAM. Để mượt hơn, bạn nên chia nhỏ thành từng đoạn 15-30 phút "
            "hoặc chọn SenseVoice / Whisper small cùng chế độ âm thanh Nhanh.\n\n"
            "Bạn vẫn muốn tiếp tục?",
        )
        self.assertEqual(
            i18n.VI_TRANSLATIONS[cuda_key],
            "Video này dài {minutes} phút.\n\n"
            "Xử lý video rất dài sẽ cần thêm dung lượng ổ đĩa tạm và thời gian dịch/lồng tiếng.\n\n"
            "Bạn vẫn muốn tiếp tục?",
        )


class _StatefulLabel:
    def __init__(self, text="", style=""):
        self._text = text
        self._style = style
        self.set_text_calls = 0
        self.set_style_calls = 0

    def text(self):
        return self._text

    def setText(self, text):
        self.set_text_calls += 1
        self._text = str(text)

    def styleSheet(self):
        return self._style

    def setStyleSheet(self, style):
        self.set_style_calls += 1
        self._style = style


class _StatefulProgressBar:
    def __init__(self, value=0):
        self._value = int(value)
        self.set_value_calls = 0

    def value(self):
        return self._value

    def setValue(self, value):
        self.set_value_calls += 1
        self._value = int(value)


def _make_voiceover_host():
    footer = _StatefulLabel()
    status_label = _StatefulLabel()
    overall_progress = _StatefulProgressBar()
    progress_bar = _StatefulProgressBar()
    dialog = SimpleNamespace(
        footer=footer,
        isVisible=lambda: True,
        steps={"voiceover": SimpleNamespace(status_label=status_label)},
        step_order=["voiceover"],
        overall_progress=overall_progress,
    )
    gui = SimpleNamespace(
        log=MagicMock(),
        pipeline_controller=SimpleNamespace(progress_dialog=dialog),
        progress_bar=progress_bar,
    )
    return gui, progress_bar, status_label, overall_progress, footer


class _PlainTextEditorDouble:
    def __init__(self):
        self._text = ""
        self.clear_calls = 0
        self.plain_text_calls = []
        self.text_calls = []

    def clear(self):
        self.clear_calls += 1
        self._text = ""

    def setPlainText(self, text):
        self.plain_text_calls.append(text)
        self._text = text

    def setText(self, text):
        self.text_calls.append(text)
        self._text = text

    def toPlainText(self):
        return self._text


class _SetTextOnlyEditorDouble:
    def __init__(self):
        self._text = ""
        self.clear_calls = 0
        self.text_calls = []

    def clear(self):
        self.clear_calls += 1
        self._text = ""

    def setText(self, text):
        self.text_calls.append(text)
        self._text = text

    def toPlainText(self):
        return self._text


class TestAdditionalPipelineOptimizations(unittest.TestCase):
    def test_ocr_default_cpu_threads_and_rapidocr_engine_config(self):
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("CAPCAP_OCR_CPU_THREADS", None)
            with patch.object(ocr_processor.os, "cpu_count", return_value=2):
                self.assertEqual(ocr_processor._default_ocr_cpu_threads(), 1)
            with patch.object(ocr_processor.os, "cpu_count", return_value=4):
                self.assertEqual(ocr_processor._default_ocr_cpu_threads(), 3)
            with patch.object(ocr_processor.os, "cpu_count", return_value=8):
                self.assertEqual(ocr_processor._default_ocr_cpu_threads(), 4)
        with patch.dict(os.environ, {"CAPCAP_OCR_CPU_THREADS": "6"}):
            with patch.object(ocr_processor.os, "cpu_count", return_value=2):
                self.assertEqual(ocr_processor._default_ocr_cpu_threads(), 6)

        fake_rapidocr_module = ModuleType("rapidocr")
        fake_rapidocr_module.__file__ = str(ROOT / "rapidocr" / "__init__.py")
        fake_engine = object()
        fake_rapidocr_cls = MagicMock(return_value=fake_engine)
        fake_rapidocr_module.RapidOCR = fake_rapidocr_cls

        with patch.dict(sys.modules, {"rapidocr": fake_rapidocr_module}), \
             patch.object(ocr_processor, "_OCR_ENGINE", None), \
             patch.object(ocr_processor, "_ocr_model_variant", return_value="PP-OCRv6"), \
             patch.object(ocr_processor, "_onnx_cuda_provider_ready", return_value=(False, "test")), \
             patch.object(ocr_processor, "_enable_reusable_detector_preprocess", side_effect=lambda engine: engine), \
             patch.object(ocr_processor.os.path, "isdir", return_value=False), \
             patch.dict(os.environ, {"CAPCAP_OCR_CPU_THREADS": "3"}):
            result = ocr_processor._load_ocr_engine(backend="rapidocr")

        self.assertIs(result, fake_engine)
        fake_rapidocr_cls.assert_called_once()
        params = fake_rapidocr_cls.call_args.kwargs["params"]
        self.assertEqual(params["EngineConfig.onnxruntime.intra_op_num_threads"], 3)
        self.assertEqual(params["EngineConfig.onnxruntime.inter_op_num_threads"], 1)

    def test_chunking_service_reuses_single_source_wav_handle(self):
        sample_rate = 8000
        total_duration = 6.0
        total_frames = int(sample_rate * total_duration)
        regions = [
            {"start": 0.5, "end": 2.0},
            {"start": 2.5, "end": 4.0},
            {"start": 4.5, "end": 5.5},
        ]
        expected_frames = [20000, 20000, 16000]
        real_wave_open = wave.open
        rb_calls = []

        def tracking_wave_open(*args, **kwargs):
            mode = kwargs.get("mode", args[1] if len(args) > 1 else "rb")
            if mode == "rb":
                rb_calls.append((args, kwargs))
            return real_wave_open(*args, **kwargs)

        with tempfile.TemporaryDirectory() as folder:
            source_path = Path(folder) / "source.wav"
            output_dir = Path(folder) / "chunks"
            with wave.open(str(source_path), "wb") as source_wav:
                source_wav.setnchannels(1)
                source_wav.setsampwidth(2)
                source_wav.setframerate(sample_rate)
                source_wav.writeframes(b"\x00\x00" * total_frames)

            service = chunking_service.ChunkingService(folder)
            with patch.object(service, "probe_wav_duration", return_value=total_duration), \
                 patch.object(service, "detect_speech_regions", return_value=regions), \
                 patch.object(chunking_service.wave, "open", side_effect=tracking_wave_open):
                chunks = service.build_chunks(str(source_path), str(output_dir), overlap_seconds=0.5)

            self.assertEqual(len(chunks), 3)
            self.assertEqual(len(rb_calls), 1)
            self.assertEqual(rb_calls[0][0][0], str(source_path))
            for index, (chunk, frame_count) in enumerate(zip(chunks, expected_frames)):
                self.assertEqual(chunk.chunk_id, f"chunk_{index + 1:04d}")
                self.assertTrue(Path(chunk.audio_path).is_file())
                with wave.open(chunk.audio_path, "rb") as chunk_wav:
                    self.assertEqual(chunk_wav.getnchannels(), 1)
                    self.assertEqual(chunk_wav.getsampwidth(), 2)
                    self.assertEqual(chunk_wav.getframerate(), sample_rate)
                    self.assertEqual(chunk_wav.getnframes(), frame_count)

    def test_runtime_log_collector_single_handle_flushes_and_closes(self):
        gui_module = _load_ui_module("ui.gui")
        real_open = open
        open_calls = []
        handles = []

        class _TrackingHandle:
            def __init__(self, handle):
                self._handle = handle
                self.flush_count = 0
                self.close_count = 0

            def write(self, text):
                return self._handle.write(text)

            def flush(self):
                self.flush_count += 1
                return self._handle.flush()

            def close(self):
                self.close_count += 1
                return self._handle.close()

        def tracking_open(*args, **kwargs):
            open_calls.append((args, kwargs))
            proxy = _TrackingHandle(real_open(*args, **kwargs))
            handles.append(proxy)
            return proxy

        with tempfile.TemporaryDirectory() as folder:
            with patch("runtime_paths.workspace_root", return_value=folder), \
                 patch.object(gui_module, "time", SimpleNamespace(monotonic=lambda: 100.0)), \
                 patch("builtins.open", side_effect=tracking_open):
                collector = gui_module._RuntimeLogCollector()
                try:
                    self.assertEqual(len(open_calls), 1)
                    self.assertEqual(len(handles), 1)
                    handle = handles[0]
                    self.assertEqual(handle.flush_count, 1)

                    for index in range(31):
                        collector.add(f"line {index}")
                    self.assertEqual(len(open_calls), 1)
                    self.assertEqual(len(collector._file_buffer), 31)
                    self.assertEqual(handle.flush_count, 1)

                    collector.add("line 31")
                    self.assertEqual(collector._file_buffer, [])
                    self.assertEqual(handle.flush_count, 2)
                    self.assertEqual(len(open_calls), 1)

                    collector.add("flush me")
                    collector.flush_file()
                    self.assertEqual(collector._file_buffer, [])
                    self.assertEqual(handle.flush_count, 3)

                    collector.add("close me")
                    collector.close()
                    self.assertEqual(handle.flush_count, 4)
                    self.assertEqual(handle.close_count, 1)
                    self.assertIsNone(collector._file_handle)
                    self.assertEqual(len(open_calls), 1)
                finally:
                    collector.close()

            saved = Path(collector._file_path).read_text(encoding="utf-8")

        self.assertIn("[CapCap] Runtime log started.\n", saved)
        for index in range(32):
            self.assertIn(f"line {index}\n", saved)
        self.assertIn("flush me\n", saved)
        self.assertIn("close me\n", saved)

    def test_voiceover_progress_skips_redundant_widget_updates(self):
        main_window_module = _load_ui_module("ui.main_window")
        gui, progress_bar, status_label, overall_progress, footer = _make_voiceover_host()
        now = [100.0]

        def translate(source, **values):
            return source.format(**values) if values else source

        with patch.object(main_window_module, "t", side_effect=translate), \
             patch.object(main_window_module, "time", SimpleNamespace(monotonic=lambda: now[0])):
            message = "Synthesizing with TTS: 1/100 (10.0%)..."
            main_window_module.VideoTranslatorGUI._on_voiceover_progress(gui, message)
            self.assertEqual(progress_bar.set_value_calls, 1)
            self.assertEqual(progress_bar.value(), 86)
            self.assertEqual(status_label.set_text_calls, 1)
            self.assertEqual(status_label.text(), "10%")
            self.assertEqual(status_label.set_style_calls, 1)
            self.assertEqual(overall_progress.set_value_calls, 1)
            self.assertEqual(overall_progress.value(), 10)
            self.assertEqual(footer.set_text_calls, 1)
            self.assertEqual(footer.text(), "Generating speech: 1/100 cues (10%)")
            self.assertEqual(footer.set_style_calls, 1)

            now[0] += 0.01
            main_window_module.VideoTranslatorGUI._on_voiceover_progress(gui, message)
            self.assertEqual(progress_bar.set_value_calls, 1)
            self.assertEqual(status_label.set_text_calls, 1)
            self.assertEqual(status_label.set_style_calls, 1)
            self.assertEqual(overall_progress.set_value_calls, 1)
            self.assertEqual(footer.set_text_calls, 1)
            self.assertEqual(footer.set_style_calls, 1)

    def test_voiceover_progress_throttles_same_percent_intermediate_cues(self):
        main_window_module = _load_ui_module("ui.main_window")
        gui, _progress_bar, _status_label, _overall_progress, footer = _make_voiceover_host()
        now = [200.0]

        def translate(source, **values):
            return source.format(**values) if values else source

        def update(message):
            main_window_module.VideoTranslatorGUI._on_voiceover_progress(gui, message)

        with patch.object(main_window_module, "t", side_effect=translate), \
             patch.object(main_window_module, "time", SimpleNamespace(monotonic=lambda: now[0])):
            update("Synthesizing with TTS: 1/100 (10.0%)...")
            self.assertEqual(footer.set_text_calls, 1)
            self.assertEqual(footer.text(), "Generating speech: 1/100 cues (10%)")

            now[0] += 0.01
            update("Synthesizing with TTS: 2/100 (10.0%)...")
            self.assertEqual(footer.set_text_calls, 1)
            self.assertEqual(footer.text(), "Generating speech: 1/100 cues (10%)")

            now[0] += 0.01
            update("Synthesizing with TTS: 3/100 (11.0%)...")
            self.assertEqual(footer.set_text_calls, 2)
            self.assertEqual(footer.text(), "Generating speech: 3/100 cues (11%)")

            now[0] += 0.01
            update("Synthesizing with TTS: 99/100 (100.0%)...")
            self.assertEqual(footer.set_text_calls, 3)
            self.assertEqual(footer.text(), "Generating speech: 99/100 cues (100%)")

            now[0] += 0.01
            update("Synthesizing with TTS: 100/100 (100.0%)...")
            self.assertEqual(footer.set_text_calls, 4)
            self.assertEqual(footer.text(), "Generating speech: 100/100 cues (100%)")

    def _make_project_context_host(self, transcript_editor, translated_editor):
        context = {
            "artifacts": {},
            "last_original_srt_path": "",
            "last_translated_srt_path": "",
            "last_extracted_audio": "",
            "last_vocals_path": "",
            "last_music_path": "",
            "last_voice_vi_path": "",
            "last_mixed_vi_path": "",
            "current_segment_models": [],
            "current_translated_segment_models": [],
            "current_segments": [{"start": 0.0, "end": 1.0, "text": "Hello"}],
            "current_translated_segments": [{"start": 0.0, "end": 1.0, "text": "Xin chào"}],
        }
        host = SimpleNamespace(
            _restore_video_mirror_state=MagicMock(),
            settings=None,
            project_bridge=SimpleNamespace(load_context=MagicMock(return_value=context)),
            processed_artifacts={},
            _sync_timeline_mute_to_gui=MagicMock(),
            _sync_audio_mix_controls_from_tracks=MagicMock(),
            _normalize_local_file_path=lambda path: path,
            refresh_detected_speakers_section=MagicMock(),
            _reset_viewport_thumbnail_state=MagicMock(),
            _reset_viewport_waveform_state=MagicMock(),
            format_to_srt=lambda segments: "FORMATTED:" + segments[0]["text"],
            _enable_post_pipeline_preview_assets=MagicMock(),
            apply_segments_to_timeline=MagicMock(),
            sync_segment_editor_rows=MagicMock(),
            sync_live_subtitle_preview=MagicMock(),
            isVisible=lambda: False,
            _update_ocr_overlay=MagicMock(),
            _show_default_inspector=MagicMock(),
            _restore_project_blur_state=MagicMock(),
            update_progress_checklist=MagicMock(),
            refresh_ui_state=MagicMock(),
            transcript_text=transcript_editor,
            translated_text=translated_editor,
        )
        state = SimpleNamespace(settings={}, artifacts={})
        return host, state

    def test_load_project_context_uses_setplaintext_when_available(self):
        main_window_module = _load_ui_module("ui.main_window")
        transcript_editor = _PlainTextEditorDouble()
        translated_editor = _PlainTextEditorDouble()
        host, state = self._make_project_context_host(transcript_editor, translated_editor)

        with patch.dict(os.environ, {}, clear=False):
            main_window_module.VideoTranslatorGUI.load_project_context(host, state)

        self.assertEqual(transcript_editor.clear_calls, 1)
        self.assertEqual(translated_editor.clear_calls, 1)
        self.assertEqual(transcript_editor.plain_text_calls, ["FORMATTED:Hello"])
        self.assertEqual(translated_editor.plain_text_calls, ["FORMATTED:Xin chào"])
        self.assertEqual(transcript_editor.text_calls, [])
        self.assertEqual(translated_editor.text_calls, [])

    def test_load_project_context_falls_back_to_settext_for_stub_editors(self):
        main_window_module = _load_ui_module("ui.main_window")
        transcript_editor = _SetTextOnlyEditorDouble()
        translated_editor = _SetTextOnlyEditorDouble()
        self.assertFalse(hasattr(transcript_editor, "setPlainText"))
        self.assertFalse(hasattr(translated_editor, "setPlainText"))
        host, state = self._make_project_context_host(transcript_editor, translated_editor)

        with patch.dict(os.environ, {}, clear=False):
            main_window_module.VideoTranslatorGUI.load_project_context(host, state)

        self.assertEqual(transcript_editor.clear_calls, 1)
        self.assertEqual(translated_editor.clear_calls, 1)
        self.assertEqual(transcript_editor.text_calls, ["FORMATTED:Hello"])
        self.assertEqual(translated_editor.text_calls, ["FORMATTED:Xin chào"])


if __name__ == "__main__":
    unittest.main()
