import os
import sys
import unittest
from unittest.mock import MagicMock, patch

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
APP_DIR = os.path.join(PROJECT_ROOT, "app")
UI_DIR = os.path.join(PROJECT_ROOT, "ui")
for p in (PROJECT_ROOT, APP_DIR, UI_DIR):
    if p not in sys.path:
        sys.path.insert(0, p)

from types import SimpleNamespace
from PySide6.QtCore import QEvent, QObject, QRectF, Signal, SignalInstance
from PySide6.QtMultimedia import QMediaPlayer
from PySide6.QtWidgets import QApplication, QWidget
from widgets.loading_overlay import MainWindowLoadingOverlay
from main_window import VideoTranslatorGUI
from ui.i18n import t

app = QApplication.instance() or QApplication([])


class TestMainWindowLoadingOverlay(unittest.TestCase):
    def setUp(self):
        self.parent = QWidget()
        self.parent.resize(1280, 720)
        self.parent.show()
        self.overlay = MainWindowLoadingOverlay(self.parent)

    def tearDown(self):
        self.overlay.dismiss(fade=False)
        self.overlay.deleteLater()
        self.parent.deleteLater()

    def test_initial_state_hidden(self):
        self.assertFalse(self.overlay.isVisible())

    def test_show_for_video(self):
        self.overlay.show_for_video("C:/path/to/my_video.mp4", max_timeout_ms=1000)
        self.assertTrue(self.overlay.isVisible())
        self.assertEqual(self.overlay.subtitle_label.text(), "my_video.mp4")
        self.assertTrue(self.overlay.subtitle_label.isVisible())

    def test_show_for_empty_video(self):
        self.overlay.show_for_video("", max_timeout_ms=1000)
        self.assertTrue(self.overlay.isVisible())
        self.assertFalse(self.overlay.subtitle_label.isVisible())

    def test_explicit_completion_loading_stops_previous_safety_timer(self):
        self.overlay.show_for_video("first.mp4", max_timeout_ms=1000)
        self.assertTrue(self.overlay._safety_timer.isActive())
        self.overlay.show_for_video("second.mp4", max_timeout_ms=0)
        self.assertFalse(self.overlay._safety_timer.isActive())
        self.assertTrue(self.overlay.isVisible())

    def test_set_status(self):
        self.overlay.set_status("Custom status")
        self.assertEqual(self.overlay.status_label.text(), "Custom status")

    def test_dismiss_instant(self):
        self.overlay.show_for_video("video.mp4", max_timeout_ms=1000)
        self.assertTrue(self.overlay.isVisible())
        self.overlay.dismiss(fade=False)
        self.assertFalse(self.overlay.isVisible())

    def test_event_filter_layout_request(self):
        self.overlay.show_for_video("test.mp4")
        self.parent.resize(800, 600)
        ev = QEvent(QEvent.Type.LayoutRequest)
        handled = self.overlay.eventFilter(self.parent, ev)
        self.assertEqual(self.overlay.geometry(), self.parent.rect())

    def test_event_filter_window_event(self):
        win = QWidget()
        win.resize(1000, 700)
        central = QWidget(win)
        central.resize(1000, 700)
        overlay = MainWindowLoadingOverlay(central)
        overlay.show_for_video("test.mp4")
        ev = QEvent(QEvent.Type.Resize)
        overlay.eventFilter(win, ev)
        self.assertEqual(overlay.geometry(), central.rect())
        overlay.dismiss()
        win.deleteLater()

    def test_main_window_integration_methods(self):
        gui = MagicMock(spec=VideoTranslatorGUI)
        gui._loading_overlay = MagicMock(spec=MainWindowLoadingOverlay)
        gui._current_video_path = "test.mp4"

        VideoTranslatorGUI.show_loading_overlay(gui, "test.mp4", 2000)
        gui._loading_overlay.show_for_video.assert_called_once_with("test.mp4", 2000)
        gui._loading_overlay.setGeometry.assert_called_once()
        gui._loading_overlay.raise_.assert_called_once()

        VideoTranslatorGUI.hide_loading_overlay(gui, fade=True)
        gui._loading_overlay.dismiss.assert_called_once_with(fade=True)

    def test_show_completion(self):
        called = []
        def on_click():
            called.append(True)

        self.overlay.show_completion(
            title="✅ Clean Project Completed",
            status="Removed 5 files",
            button_text=t("Back to Launcher"),
            on_action=on_click,
        )
        self.assertTrue(self.overlay.isVisible())
        self.assertEqual(self.overlay.title_label.text(), "✅ Clean Project Completed")
        self.assertEqual(self.overlay.status_label.text(), "Removed 5 files")
        self.assertFalse(self.overlay.subtitle_label.isVisible())
        self.assertFalse(self.overlay.progress_bar.isVisible())
        self.assertTrue(self.overlay.action_btn.isVisible())
        self.assertEqual(self.overlay.action_btn.text(), t("Back to Launcher"))

        self.overlay.action_btn.click()
        self.assertEqual(called, [True])

        # Test show_for_video resets the card state
        self.overlay.show_for_video("sample.mp4")
        self.assertTrue(self.overlay.isVisible())
        self.assertFalse(self.overlay.action_btn.isVisible())
        self.assertTrue(self.overlay.progress_bar.isVisible())
        self.assertEqual(self.overlay.subtitle_label.text(), "sample.mp4")
        self.assertTrue(self.overlay.subtitle_label.isVisible())

    def test_load_video_project_exception_dismisses_overlay(self):
        gui = MagicMock(spec=VideoTranslatorGUI)
        gui.media_player = None
        gui.project_service = MagicMock()
        gui.project_service.projects_root = "."
        gui.project_service._build_project_id.return_value = "proj"
        gui.video_path_edit = MagicMock()
        gui.update_project_header = MagicMock(side_effect=RuntimeError("Simulated header crash"))
        gui.show_loading_overlay = MagicMock()
        gui.hide_loading_overlay = MagicMock()

        with self.assertRaises(RuntimeError):
            VideoTranslatorGUI.load_video_project(gui, "test.mp4")

        gui.show_loading_overlay.assert_called_once_with("test.mp4", timeout_ms=0)
        gui.hide_loading_overlay.assert_called_once_with(fade=False)

    def test_native_video_surface_stays_hidden_while_project_is_loading(self):
        from widgets.mpv_video_view import MpvVideoView

        self.parent._project_loading_in_progress = True
        view = MpvVideoView(self.parent)
        try:
            view.video_surface.hide()
            view.show()
            self.assertFalse(view.video_surface.isVisible())
            view.hide()
            self.parent._project_loading_in_progress = False
            view.show()
            self.assertTrue(view.video_surface.isVisible())
        finally:
            view.hide()
            view.deleteLater()

    def _make_load_project_gui_mock(self, *, media_backend_ready=True):
        gui = MagicMock(spec=VideoTranslatorGUI)
        for name in ("video_path_edit", "transcript_text", "translated_text", "timeline", "media_player", "video_view"):
            setattr(gui, name, MagicMock())
        gui.project_service = MagicMock()
        gui.project_service.projects_root = "."
        gui.project_service._build_project_id.return_value = "proj"
        gui.ensure_current_project.return_value = SimpleNamespace(
            settings={},
            set_setting=MagicMock(),
        )
        gui.video_view.video_source_width = 1920
        gui.video_view.video_source_height = 1080
        gui._loading_overlay = MagicMock(spec=MainWindowLoadingOverlay)
        gui._media_backend_ready = media_backend_ready
        gui.performance_mode = False
        gui.isVisible.return_value = True
        gui.show_loading_overlay.side_effect = lambda path, **kw: VideoTranslatorGUI.show_loading_overlay(gui, path, **kw)
        gui.hide_loading_overlay.side_effect = lambda **kw: VideoTranslatorGUI.hide_loading_overlay(gui, **kw)
        return gui

    def test_preview_is_revealed_after_overlay_dismissal_and_skips_stale_callbacks(self):
        gui = self._make_load_project_gui_mock(media_backend_ready=True)
        callbacks = []
        with patch("main_window.QTimer.singleShot", side_effect=lambda ms, *rest: callbacks.append((ms, rest[-1]))), \
                patch("views.launcher.LauncherWindow.add_recent"), \
                patch("views.launcher._get_video_duration", return_value=10.0):
            VideoTranslatorGUI.load_video_project(gui, "test.mp4")
            delay_ms, load_media = callbacks.pop(0)
            self.assertEqual(delay_ms, 20)
            load_media()
            gui.media_player.setSource.assert_called()
            gui._loading_overlay.dismiss.assert_not_called()
            gui.video_view.video_surface.show.assert_not_called()

            delay_ms, finish_loading = callbacks.pop(0)
            self.assertEqual(delay_ms, 150)
            finish_loading()
            gui.sync_live_subtitle_preview.assert_called_once()
            gui._loading_overlay.dismiss.assert_called_once_with(fade=False)
            gui.video_view.video_surface.show.assert_not_called()

            delay_ms, reveal_preview = callbacks.pop(0)
            self.assertEqual(delay_ms, 60)
            reveal_preview()
            gui.video_view.video_surface.show.assert_called_once()

            gui.video_view.video_surface.show.reset_mock()
            gui._project_loading_in_progress = True
            reveal_preview()
            gui._project_loading_in_progress = False
            gui.isVisible.return_value = False
            reveal_preview()
            gui.isVisible.return_value = True
            gui._current_video_path = os.path.abspath("another.mp4")
            reveal_preview()
            gui.video_view.video_surface.show.assert_not_called()

    def _run_finish_loading_with_ready_fn(self, ready_fn, clock):
        gui = self._make_load_project_gui_mock(media_backend_ready=True)
        gui._initial_visuals_ready = ready_fn
        callbacks = []
        with patch("main_window.QTimer.singleShot", side_effect=lambda ms, *rest: callbacks.append((ms, rest[-1]))), \
                patch("main_window.time.monotonic", side_effect=lambda: clock[0]), \
                patch("views.launcher.LauncherWindow.add_recent"), \
                patch("views.launcher._get_video_duration", return_value=10.0):
            VideoTranslatorGUI.load_video_project(gui, "test.mp4")
            callbacks.pop(0)[1]()  # load media
            _, finish_loading = callbacks.pop(0)
            finish_loading()
        return gui, callbacks, clock

    def test_overlay_waits_for_initial_visuals_then_dismisses(self):
        state = {"ready": False}
        clock = [100.0]
        gui, callbacks, _ = self._run_finish_loading_with_ready_fn(lambda: state["ready"], clock)
        gui._loading_overlay.dismiss.assert_not_called()
        gui._loading_overlay.set_status.assert_any_call(t("Preparing timeline thumbnails & waveform..."))
        delay_ms, poll = callbacks.pop(0)
        self.assertEqual(delay_ms, 50)
        with patch("main_window.QTimer.singleShot", side_effect=lambda ms, *rest: callbacks.append((ms, rest[-1]))), \
                patch("main_window.time.monotonic", side_effect=lambda: clock[0]):
            clock[0] += 0.5
            poll()
            gui._loading_overlay.dismiss.assert_not_called()
            delay_ms, poll = callbacks.pop(0)
            self.assertEqual(delay_ms, 50)
            state["ready"] = True
            poll()
        gui._loading_overlay.dismiss.assert_called_once_with(fade=False)
        gui.video_view.video_surface.show.assert_not_called()
        self.assertEqual(callbacks.pop(0)[0], 60)

    def test_overlay_waits_beyond_old_deadlines_until_visuals_ready(self):
        clock = [100.0]
        state = {"ready": False}
        gui, callbacks, _ = self._run_finish_loading_with_ready_fn(lambda: state["ready"], clock)
        gui._loading_overlay.show_for_video.assert_called_once_with("test.mp4", 0)
        gui._loading_overlay.dismiss.assert_not_called()
        _, poll = callbacks.pop(0)
        with patch("main_window.QTimer.singleShot", side_effect=lambda ms, *rest: callbacks.append((ms, rest[-1]))), \
                patch("main_window.time.monotonic", side_effect=lambda: clock[0]):
            for delay in (3.9, 4.1, 30, 120):
                clock[0] += delay
                poll()
                gui._loading_overlay.dismiss.assert_not_called()
                _, poll = callbacks.pop(0)
            state["ready"] = True
            poll()
            gui._loading_overlay.dismiss.assert_called_once_with(fade=False)
            poll()  # idempotent
        gui._loading_overlay.dismiss.assert_called_once_with(fade=False)

    def test_visuals_poll_for_previous_project_cannot_dismiss_current_overlay(self):
        gui, callbacks, _ = self._run_finish_loading_with_ready_fn(lambda: False, [100.])
        _, poll = callbacks.pop(0)
        gui._current_video_path = os.path.abspath("another.mp4")
        poll()
        gui._loading_overlay.dismiss.assert_not_called()

    def test_qt_media_backend_emits_media_ready_on_loaded_and_buffered(self):
        from ui.utils.media_backend import QtMediaPlayerBackend

        backend = QtMediaPlayerBackend(self.parent)
        try:
            self.assertIsInstance(backend.mediaReady, SignalInstance)
            emitted = []
            backend.mediaReady.connect(lambda: emitted.append(True))
            backend._on_media_status(QMediaPlayer.LoadingMedia)
            self.assertEqual(emitted, [])
            backend._on_media_status(QMediaPlayer.LoadedMedia)
            backend._on_media_status(QMediaPlayer.BufferedMedia)
            self.assertEqual(len(emitted), 2)
        finally:
            backend.deleteLater()

    def test_hide_loading_overlay_schedules_viewport_refresh_only_after_loading(self):
        for loading, perf, expected in ((True, False, True), (False, False, False), (True, True, False)):
            gui = MagicMock(spec=VideoTranslatorGUI)
            gui._loading_overlay = MagicMock(spec=MainWindowLoadingOverlay)
            gui._project_loading_in_progress = loading
            gui.performance_mode = perf
            VideoTranslatorGUI.hide_loading_overlay(gui, fade=False)
            if expected:
                gui.schedule_viewport_thumbnail_refresh.assert_called_once_with(delay_ms=20)
                gui.schedule_viewport_waveform_refresh.assert_called_once_with(delay_ms=20)
            else:
                gui.schedule_viewport_thumbnail_refresh.assert_not_called()
                gui.schedule_viewport_waveform_refresh.assert_not_called()

    def _make_timed_preview_gui(self, *, loading, media_position_ms=0):
        from app.layers.text import TextLayer
        from app.layers.transform import Transform

        gui = MagicMock(spec=VideoTranslatorGUI)
        gui._project_loading_in_progress = loading
        gui._initial_visuals_loading = loading
        gui._timed_layer_preview_signature = None
        gui._timed_layer_preview_interval = None
        gui._logo_track_preview_visible = True
        gui._text_track_preview_visible = True
        gui._preview_edit_layer_id = ""
        gui._active_freeze_warp = None
        gui.video_time_warps = []
        gui.performance_mode = False
        gui._pending_editor_tour = False
        gui._loading_overlay = MagicMock(spec=MainWindowLoadingOverlay)
        gui.video_layout_controller = None

        gui.media_player = MagicMock()
        gui.media_player.position.return_value = int(media_position_ms)
        gui.media_player.is_playing.return_value = False

        gui.video_view = MagicMock()
        gui.video_view.text_overlay = MagicMock()
        gui.video_view.overlay_order = []
        gui.video_view.subtitle_render_height = 720
        gui.video_view.get_preview_canvas_rect.return_value = QRectF(0, 0, 640, 360)
        gui.video_view.get_video_content_rect.return_value = QRectF(0, 0, 640, 360)

        text_layer = TextLayer(
            id="text_1",
            name="text_1",
            start=0.0,
            end=8.0,
            text="Hello",
            transform=Transform(x=0.5, y=0.5),
        )
        text_track = SimpleNamespace(
            id="track_text", name="T1", type="text", layers=[text_layer]
        )
        gui.timeline = MagicMock()
        gui.timeline._timeline = SimpleNamespace(tracks=[text_track], overlay_order=[])
        gui.timeline._selected_layer_id = ""
        gui._overlay_stack_order.return_value = []

        gui._text_layers = VideoTranslatorGUI._text_layers.__get__(gui)
        gui._layer_is_active_at_preview_time = (
            VideoTranslatorGUI._layer_is_active_at_preview_time.__get__(gui)
        )
        real_refresh_text = VideoTranslatorGUI._refresh_text_layer_preview.__get__(gui)
        gui._refresh_text_layer_preview = MagicMock(side_effect=real_refresh_text)
        gui.refresh_timed_layer_preview = (
            VideoTranslatorGUI.refresh_timed_layer_preview.__get__(gui)
        )
        gui._preview_is_playing.return_value = False
        gui._deferred_effect_layer_id_for.return_value = None
        gui._current_mask_regions_payload.return_value = []
        gui._blur_effect_enabled.return_value = True
        return gui, text_layer

    def test_refresh_timed_layer_preview_during_loading_does_not_cache_or_render_text(self):
        for cache_state in ("empty", "matching_interval", "matching_signature"):
            with self.subTest(cache_state=cache_state):
                gui, _text_layer = self._make_timed_preview_gui(loading=True)
                signature = (("text_1", True),)
                tracks_key = (1, (("track_text", "T1", 1),))
                if cache_state == "matching_interval":
                    gui._timed_layer_preview_signature = signature
                    gui._timed_layer_preview_interval = {
                        "signature": signature,
                        "tracks_key": tracks_key,
                        "overlay_order": [],
                        "in_video_gap": False,
                        "stable_start": 0.0,
                        "stable_end": 8.0,
                    }
                elif cache_state == "matching_signature":
                    gui._timed_layer_preview_signature = signature

                VideoTranslatorGUI.refresh_timed_layer_preview(gui, position_ms=0)

                gui.video_view.text_overlay.hide.assert_called_once()
                gui.video_view.set_text_layers.assert_not_called()
                self.assertIsNone(gui._timed_layer_preview_signature)
                self.assertIsNone(gui._timed_layer_preview_interval)

    def test_hide_loading_overlay_clears_timed_preview_cache_and_refreshes_after_loading(self):
        for loading, perf in ((True, False), (True, True), (False, False)):
            with self.subTest(loading=loading, performance_mode=perf):
                gui = MagicMock(spec=VideoTranslatorGUI)
                gui._loading_overlay = MagicMock(spec=MainWindowLoadingOverlay)
                gui._project_loading_in_progress = loading
                gui.performance_mode = perf
                gui._timed_layer_preview_signature = ("old",)
                gui._timed_layer_preview_interval = {"old": True}
                gui._pending_editor_tour = False
                gui._initial_visuals_loading = loading

                VideoTranslatorGUI.hide_loading_overlay(gui, fade=False)

                gui._loading_overlay.dismiss.assert_called_once_with(fade=False)
                if loading:
                    self.assertIsNone(gui._timed_layer_preview_signature)
                    self.assertIsNone(gui._timed_layer_preview_interval)
                    gui.refresh_timed_layer_preview.assert_called_once_with()
                else:
                    gui.refresh_timed_layer_preview.assert_not_called()

    def test_text_layer_renders_after_reload_and_seek_without_selecting_track(self):
        gui, _text_layer = self._make_timed_preview_gui(loading=True, media_position_ms=9000)

        VideoTranslatorGUI.refresh_timed_layer_preview(gui, position_ms=0)
        gui.video_view.text_overlay.hide.assert_called_once()
        gui.video_view.set_text_layers.assert_not_called()
        self.assertIsNone(gui._timed_layer_preview_signature)
        self.assertIsNone(gui._timed_layer_preview_interval)

        gui.video_view.text_overlay.hide.reset_mock()
        VideoTranslatorGUI.hide_loading_overlay(gui, fade=False)
        self.assertFalse(gui._project_loading_in_progress)
        gui.video_view.text_overlay.hide.assert_not_called()

        gui._refresh_text_layer_preview.reset_mock()
        gui.video_view.set_text_layers.reset_mock()
        VideoTranslatorGUI.refresh_timed_layer_preview(gui, position_ms=3000)

        gui._refresh_text_layer_preview.assert_called_once_with("", time_seconds=3.0)
        gui.video_view.set_text_layers.assert_called_once()
        items, active_id = gui.video_view.set_text_layers.call_args.args
        self.assertEqual(active_id, "")
        self.assertEqual([item["id"] for item in items], ["text_1"])
        self.assertEqual(items[0]["text"], "Hello")
        self.assertEqual(gui.timeline._selected_layer_id, "")

    def test_mpv_emit_media_ready_slot_and_queued_file_loaded(self):
        from ui.utils.media_backend import MpvMediaPlayerBackend

        obj = MagicMock()
        MpvMediaPlayerBackend._emit_media_ready(obj)
        obj.mediaReady.emit.assert_called_once()

        import inspect
        src = inspect.getsource(MpvMediaPlayerBackend.__init__)
        self.assertIn('QMetaObject.invokeMethod(self, "_emit_media_ready", Qt.QueuedConnection)', src)

    def test_mpv_media_backend_emits_media_ready_on_file_loaded(self):
        from ui.utils.media_backend import MpvMediaPlayerBackend

        event_handlers = {}
        fake_player = MagicMock()

        def register_event(name):
            def decorator(fn):
                event_handlers[name] = fn
                return fn
            return decorator

        fake_player.event_callback.side_effect = register_event
        fake_mpv_mod = SimpleNamespace(MPV=MagicMock(return_value=fake_player))
        view = QWidget(self.parent)
        view.get_mpv_target_winid = lambda: 0

        prev_mpv = sys.modules.get("mpv")
        sys.modules["mpv"] = fake_mpv_mod
        try:
            with patch("ui.utils.media_backend.prepare_mpv_bundle"), \
                    patch("ui.utils.media_backend.MpvGpuLutPrototype"):
                backend = MpvMediaPlayerBackend(view)
        finally:
            if prev_mpv is None:
                sys.modules.pop("mpv", None)
            else:
                sys.modules["mpv"] = prev_mpv

        try:
            self.assertIsInstance(backend.mediaReady, SignalInstance)
            self.assertIn("file-loaded", event_handlers)
            emitted = []
            backend.mediaReady.connect(lambda: emitted.append(True))
            with patch.object(backend, "_apply_current_subtitle"), \
                    patch.object(backend, "_apply_blur_filter"):
                event_handlers["file-loaded"]({})
            QApplication.processEvents()
            self.assertEqual(emitted, [True])
        finally:
            backend.close()
            backend.deleteLater()

    def test_load_video_project_shows_window_before_initializing_media_backend(self):
        gui = self._make_load_project_gui_mock(media_backend_ready=False)
        order = []
        gui.show.side_effect = lambda: order.append("show")
        gui.ensure_media_backend_ready.side_effect = lambda: order.append("ensure_backend")
        callbacks = []
        with patch("main_window.QTimer.singleShot", side_effect=lambda ms, *rest: callbacks.append((ms, rest[-1]))), \
                patch("views.launcher.LauncherWindow.add_recent"), \
                patch("views.launcher._get_video_duration", return_value=10.0):
            VideoTranslatorGUI.load_video_project(gui, "test.mp4")
            self.assertEqual(order, ["show"])
            gui.ensure_media_backend_ready.assert_not_called()

            _, load_media = callbacks.pop(0)
            load_media()
            self.assertEqual(order, ["show", "ensure_backend"])

    def test_loading_overlay_waits_for_real_media_ready_signal_and_skips_duplicate_probe(self):
        class DummyPlayer(QObject):
            mediaReady = Signal()

            def __init__(self):
                super().__init__()
                self.setSource = MagicMock()
                self.is_playing = MagicMock(return_value=False)

        gui = self._make_load_project_gui_mock(media_backend_ready=True)
        gui.media_player = DummyPlayer()
        gui.refresh_video_dimensions = MagicMock()
        callbacks = []
        with patch("main_window.QTimer.singleShot", side_effect=lambda ms, *rest: callbacks.append((ms, rest[-1]))), \
                patch("views.launcher.LauncherWindow.add_recent"), \
                patch("views.launcher._get_video_duration", return_value=10.0):
            VideoTranslatorGUI.load_video_project(gui, "test.mp4")
            self.assertEqual(gui.refresh_video_dimensions.call_count, 1)

            delay_ms, load_media = callbacks.pop(0)
            self.assertEqual(delay_ms, 20)
            load_media()

            self.assertEqual(gui.refresh_video_dimensions.call_count, 1)
            gui.media_player.setSource.assert_called()
            gui._loading_overlay.dismiss.assert_not_called()

            fallback_ms, fallback_cb = callbacks.pop(0)
            self.assertEqual(fallback_ms, 2500)

            gui.media_player.mediaReady.emit()
            gui._loading_overlay.dismiss.assert_called_once_with(fade=False)

            # Fallback firing afterwards must be a no-op.
            fallback_cb()
            gui._loading_overlay.dismiss.assert_called_once_with(fade=False)

    def test_preview_audio_module_does_not_eagerly_import_scipy(self):
        import ast

        module_paths = (
            os.path.join(UI_DIR, "utils", "preview_audio.py"),
            os.path.join(APP_DIR, "media_decode.py"),
        )
        for module_path in module_paths:
            with open(module_path, "r", encoding="utf-8") as fh:
                tree = ast.parse(fh.read(), filename=module_path)

            for node in tree.body:
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        self.assertFalse(
                            alias.name == "scipy" or alias.name.startswith("scipy."),
                            f"Unexpected top-level scipy import in {module_path}: {alias.name}",
                        )
                elif isinstance(node, ast.ImportFrom):
                    mod = node.module or ""
                    self.assertFalse(
                        mod == "scipy" or mod.startswith("scipy."),
                        f"Unexpected top-level scipy from-import in {module_path}: {mod}",
                    )

    def test_load_video_project_initializes_backend_before_scheduling_timeline_visuals(self):
        gui = self._make_load_project_gui_mock(media_backend_ready=False)
        gui._project_loading_in_progress = False
        gui._initial_visuals_loading = False
        call_order = []

        def ensure_backend():
            call_order.append("ensure_media_backend_ready")

        def set_source(url=None, *_args, **_kwargs):
            if url is None or (hasattr(url, "isEmpty") and url.isEmpty()):
                return
            call_order.append("media_player.setSource")

        def sched_timeline(*_args, **_kwargs):
            if getattr(gui, "_project_loading_in_progress", False) is True and not getattr(gui, "_initial_visuals_loading", False):
                return
            call_order.append("schedule_timeline_visual_refresh")

        def sched_thumb(*_args, **_kwargs):
            call_order.append("schedule_viewport_thumbnail_refresh")

        def sched_wave(*_args, **_kwargs):
            call_order.append("schedule_viewport_waveform_refresh")

        gui.ensure_media_backend_ready.side_effect = ensure_backend
        gui.media_player.setSource.side_effect = set_source
        gui.schedule_timeline_visual_refresh.side_effect = sched_timeline
        gui.schedule_viewport_thumbnail_refresh.side_effect = sched_thumb
        gui.schedule_viewport_waveform_refresh.side_effect = sched_wave

        callbacks = []
        with patch("main_window.QTimer.singleShot", side_effect=lambda ms, *rest: callbacks.append((ms, rest[-1]))), \
                patch("views.launcher.LauncherWindow.add_recent"), \
                patch("views.launcher._get_video_duration", return_value=10.0):
            VideoTranslatorGUI.load_video_project(gui, "test.mp4")
            self.assertEqual(call_order, [])

            _, load_media = callbacks.pop(0)
            load_media()

        self.assertIn("ensure_media_backend_ready", call_order)
        self.assertIn("media_player.setSource", call_order)
        self.assertIn("schedule_timeline_visual_refresh", call_order)
        self.assertIn("schedule_viewport_thumbnail_refresh", call_order)
        self.assertIn("schedule_viewport_waveform_refresh", call_order)

        backend_idx = call_order.index("ensure_media_backend_ready")
        source_idx = call_order.index("media_player.setSource")
        timeline_idx = call_order.index("schedule_timeline_visual_refresh")
        thumb_idx = call_order.index("schedule_viewport_thumbnail_refresh")
        wave_idx = call_order.index("schedule_viewport_waveform_refresh")

        self.assertLess(backend_idx, source_idx)
        self.assertLess(source_idx, timeline_idx)
        self.assertLess(source_idx, thumb_idx)
        self.assertLess(source_idx, wave_idx)

    def test_native_audio_initializing_skips_legacy_dubbed_mix_until_sink_ready(self):
        gui = MagicMock(spec=VideoTranslatorGUI)
        gui._preview_audio_track_switching = False
        gui._project_audio_switching = False
        gui._preview_audio_track_mode = "dubbed"
        gui._preferred_preview_audio_track_mode.return_value = "dubbed"
        gui._resolve_preview_original_video_path.return_value = "test.mp4"
        gui._resolve_preview_dubbed_playback_source.return_value = ("mixed", "dubbed.wav")
        gui._resolve_preview_original_audio_path.return_value = ""
        gui._resolve_preview_voice_only_audio_path.return_value = ""
        gui._music_audio_tracks.return_value = []
        gui._compute_audio_track_volume.return_value = 100.0
        gui._get_audio_track_gain_db.return_value = 0.0
        gui._is_audio_track_muted.return_value = False
        gui._audio_total_duration_ms.return_value = 10000
        gui._normalize_local_file_path.side_effect = lambda p: p
        gui.last_preview_video_path = ""
        gui.video_time_warps = []

        gui.media_player = MagicMock()
        gui.media_player._source_path = "test.mp4"
        gui.media_player.position.return_value = 0
        gui.media_player.is_playing.return_value = False
        gui.media_player._native_audio_active = False
        gui.media_player._native_audio_initializing = True
        gui.media_player._native_audio_engine = object()

        VideoTranslatorGUI._apply_preview_audio_track_selection(gui)
        gui._resolve_preview_dubbed_playback_source.assert_not_called()

        gui.media_player._native_audio_initializing = False
        VideoTranslatorGUI._apply_preview_audio_track_selection(gui)
        gui._resolve_preview_dubbed_playback_source.assert_called_once()


if __name__ == "__main__":
    unittest.main()
