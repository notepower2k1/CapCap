"""Tests for the first-class Video Overlay (PiP) inspector and layer flow."""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
for folder in (ROOT, ROOT / "app", ROOT / "ui", ROOT / "tests"):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))

from PySide6.QtCore import QPoint
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication, QFrame, QStackedWidget

from app.layers.base import LayerType
from app.layers.timeline import Timeline, Track
from app.layers.transform import Transform
from app.layers.video import VideoLayer
from app.services.pip_and_transitions import PIP_TRACK_NAME
from ui import i18n
from ui.controllers.pip_inspector_controller import (
    PipInspectorController,
    controller as pip_controller,
)
from ui.controllers.source_edits import layer_editable
from ui.main_window import VideoTranslatorGUI


class _InspectorGui:
    def __init__(self, timeline_model):
        self.timeline = SimpleNamespace(
            _timeline=timeline_model,
            _selected_layer_id="",
            _selected_layer_ids=set(),
            _track_heights={},
            redraw_count=0,
            select_layer=lambda layer_id: setattr(
                self.timeline, "_selected_layer_id", layer_id
            ),
        )
        self.inspector_stack = QStackedWidget()
        self.logo_inspector_card = QFrame()
        self.logo_inspector_card.setMinimumWidth(320)
        self.logo_inspector_card.setMaximumWidth(560)
        self.collapsed_calls = []
        self.live_preview_calls = 0
        self.audio_calls = 0
        self.persist_calls = []
        self.reset_calls = 0
        self.default_calls = 0
        self.playing = False

        self.timeline.set_playing = lambda *_a, **_k: None
        self.timeline._redraw = self._redraw

    def _redraw(self):
        self.timeline.redraw_count += 1

    def set_inspector_collapsed(self, collapsed):
        self.collapsed_calls.append(bool(collapsed))

    def _sync_subtitle_inspector_shell_width(self):
        pass

    def _preview_is_playing(self):
        return self.playing

    def _update_live_pip_preview(self):
        self.live_preview_calls += 1

    def _apply_preview_audio_track_selection(self):
        self.audio_calls += 1

    def persist_current_timeline_project_data(self, **kwargs):
        self.persist_calls.append(kwargs)

    def _reset_live_pip_preview(self):
        self.reset_calls += 1

    def _show_default_inspector(self):
        self.default_calls += 1


class PipTranslationAndEditabilityTests(unittest.TestCase):
    def test_vietnamese_and_layer_editable_for_pip_track(self):
        previous = i18n._current_language
        i18n._current_language = "vi"
        try:
            self.assertEqual(i18n.t("Video Overlay (PiP)"), "Video phủ (PiP)")
            self.assertEqual(
                i18n.t("Chroma Key (Remove Background)"),
                "Xóa phông nền (Chroma Key)",
            )
        finally:
            i18n._current_language = previous

        layer = VideoLayer(name="pip.mp4", source="pip.mp4", start=0.0, end=2.0)
        track = Track(name=PIP_TRACK_NAME, type=LayerType.VIDEO, layers=[layer])
        self.assertTrue(layer_editable(SimpleNamespace(), track, layer))
        locked = Track(
            name=PIP_TRACK_NAME, type=LayerType.VIDEO, layers=[layer], locked=True
        )
        self.assertFalse(layer_editable(SimpleNamespace(), locked, layer))


class PipInspectorControllerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_show_live_edits_drag_sync_and_delete(self):
        layer = VideoLayer(
            name="clip.mp4",
            source="clip.mp4",
            start=0.0,
            end=2.0,
            transform=Transform(x=0.65, y=0.05, scale_x=0.30, scale_y=0.30),
            filters={},
            metadata={"source_path": "clip.mp4", "has_audio": True},
        )
        track = Track(name=PIP_TRACK_NAME, type=LayerType.VIDEO, layers=[layer])
        model = Timeline(duration=4.0, tracks=[track])
        gui = _InspectorGui(model)

        ctrl = pip_controller(gui)
        self.assertIsInstance(ctrl, PipInspectorController)
        self.assertIs(pip_controller(gui), ctrl)

        ctrl.show(layer)
        self.assertIs(gui.inspector_stack.currentWidget(), ctrl.scroll)
        self.assertIn(False, gui.collapsed_calls)
        self.assertIn("clip.mp4", ctrl.file_label.text())
        self.assertEqual(ctrl.card.minimumWidth(), 320)
        self.assertEqual(ctrl.card.maximumWidth(), 560)

        ctrl.apply_preset("Bottom-Center")
        self.assertAlmostEqual(layer.transform.x, 0.30)
        self.assertAlmostEqual(layer.transform.y, 0.72)
        self.assertAlmostEqual(layer.transform.scale_x, 0.40)
        self.assertAlmostEqual(layer.transform.scale_y, 0.24)
        self.assertEqual(int(ctrl.x_spin.value()), 30)
        self.assertEqual(int(ctrl.y_spin.value()), 72)
        self.assertEqual(int(ctrl.w_spin.value()), 40)
        self.assertEqual(int(ctrl.h_spin.value()), 24)

        ctrl.opacity_slider.setValue(55)
        self.assertAlmostEqual(layer.opacity, 0.55)
        self.assertEqual(ctrl.opacity_value_label.text(), "55%")

        ctrl.chroma_enabled_cb.setChecked(True)
        chroma = layer.filters["chroma_key"]
        self.assertTrue(chroma["enabled"])
        self.assertEqual(chroma["mode"], "green")
        self.assertEqual(chroma["color"], "#00ff00")
        self.assertAlmostEqual(chroma["similarity"], 0.18)
        self.assertAlmostEqual(chroma["blend"], 0.08)

        black_index = ctrl.chroma_mode_combo.findData("black")
        ctrl.chroma_mode_combo.setCurrentIndex(black_index)
        chroma = layer.filters["chroma_key"]
        self.assertEqual(chroma["mode"], "black")
        self.assertEqual(chroma["color"], "#000000")
        self.assertTrue(ctrl.chroma_color_btn.isHidden())

        custom_index = ctrl.chroma_mode_combo.findData("custom")
        ctrl.chroma_mode_combo.setCurrentIndex(custom_index)
        self.assertEqual(layer.filters["chroma_key"]["mode"], "custom")
        self.assertFalse(ctrl.chroma_color_btn.isHidden())

        ctrl.chroma_similarity_slider.setValue(25)
        ctrl.chroma_blend_slider.setValue(12)
        chroma = layer.filters["chroma_key"]
        self.assertAlmostEqual(chroma["similarity"], 0.25)
        self.assertAlmostEqual(chroma["blend"], 0.12)

        ctrl.volume_slider.setValue(150)
        ctrl.mute_cb.setChecked(True)
        self.assertAlmostEqual(layer.volume, 1.5)
        self.assertTrue(layer.muted)

        before_audio_calls = gui.audio_calls
        ctrl.sync_from_preview_drag(layer.id, 0.1, 0.2, 0.4, 0.5)
        self.assertAlmostEqual(layer.transform.x, 0.10)
        self.assertAlmostEqual(layer.transform.y, 0.20)
        self.assertAlmostEqual(layer.transform.scale_x, 0.40)
        self.assertAlmostEqual(layer.transform.scale_y, 0.50)
        self.assertEqual(int(ctrl.x_spin.value()), 10)
        self.assertEqual(int(ctrl.y_spin.value()), 20)
        self.assertEqual(int(ctrl.w_spin.value()), 40)
        self.assertEqual(int(ctrl.h_spin.value()), 50)

        self.assertGreaterEqual(gui.live_preview_calls, 1)
        self.assertEqual(gui.audio_calls, before_audio_calls)
        self.assertTrue(gui.persist_calls)

        ctrl.start_spin.setValue(0.5)
        self.assertAlmostEqual(layer.start, 0.5)
        self.assertGreater(gui.audio_calls, before_audio_calls)

        self.assertTrue(ctrl.delete_layer())
        self.assertFalse(
            any(track.name == PIP_TRACK_NAME for track in model.tracks),
            "empty P1 PiP track must be dropped",
        )
        self.assertEqual(gui.reset_calls, 1)
        self.assertEqual(gui.default_calls, 1)
        self.assertGreater(gui.timeline.redraw_count, 0)

    def test_compact_vietnamese_inspector_keeps_all_buttons_inside_viewport(self):
        previous = i18n._current_language
        i18n._current_language = "vi"
        try:
            layer = VideoLayer(
                name="intro_like_and_subscribe_green_screen_1080p_final_v2.mp4",
                source="C:/videos/intro_like_and_subscribe_green_screen_1080p_final_v2.mp4",
                start=0.0,
                end=2.0,
                transform=Transform(x=0.65, y=0.05, scale_x=0.30, scale_y=0.30),
                filters={},
                metadata={
                    "source_path": "C:/videos/intro_like_and_subscribe_green_screen_1080p_final_v2.mp4",
                    "has_audio": True,
                },
            )
            track = Track(name=PIP_TRACK_NAME, type=LayerType.VIDEO, layers=[layer])
            model = Timeline(duration=4.0, tracks=[track])
            gui = _InspectorGui(model)
            gui.inspector_stack.resize(320, 500)
            gui.inspector_stack.show()
            try:
                ctrl = pip_controller(gui)
                ctrl.show(layer)
                ctrl.chroma_toggle_btn.setChecked(True)
                ctrl.audio_toggle_btn.setChecked(True)
                self.app.processEvents()
                self.app.processEvents()

                viewport = ctrl.inner_scroll.viewport()
                self.assertLessEqual(
                    ctrl.form_content.minimumSizeHint().width(),
                    viewport.width(),
                )
                widgets = (
                    ctrl.replace_btn,
                    *ctrl.preset_buttons.values(),
                    ctrl.start_spin,
                    ctrl.end_spin,
                    ctrl.x_spin,
                    ctrl.y_spin,
                    ctrl.w_spin,
                    ctrl.h_spin,
                    ctrl.chroma_toggle_btn,
                    ctrl.audio_toggle_btn,
                    ctrl.delete_btn,
                )
                for widget in widgets:
                    label = widget.text() if hasattr(widget, "text") else ""
                    msg = (
                        f"{type(widget).__name__} {label!r} clipped: "
                        f"right_x={widget.mapTo(viewport, QPoint(widget.width() - 1, 0)).x()} "
                        f"viewport_right={viewport.rect().right()}"
                    )
                    self.assertTrue(widget.isVisible(), msg)
                    right_x = widget.mapTo(viewport, QPoint(widget.width() - 1, 0)).x()
                    self.assertLessEqual(right_x, viewport.rect().right(), msg)
            finally:
                gui.inspector_stack.close()
                gui.inspector_stack.deleteLater()
        finally:
            i18n._current_language = previous


class PipAudioSelectionTests(unittest.TestCase):
    def _make_gui(self, model, primary_path):
        gui = SimpleNamespace()
        gui._preview_audio_track_switching = False
        gui._project_audio_switching = False
        gui._preview_audio_track_mode = "original"
        gui._native_audio_enabled = False
        gui.video_time_warps = []
        gui.last_preview_video_path = ""
        gui._timeline_waveform_cache_key = "wf"
        gui._timeline_video_thumb_cache_key = "th"
        gui.processed_artifacts = {}
        gui.current_project_state = None
        gui.source_edits = None
        gui.timeline = SimpleNamespace(
            _timeline=model,
            set_playing=lambda *_a, **_k: None,
        )
        gui.refresh_video_dimensions = lambda *_a, **_k: None
        gui.sync_live_subtitle_preview = lambda *_a, **_k: None
        gui.media_player = SimpleNamespace(
            _native_audio_active=True,
            _native_audio_initializing=False,
            _native_audio_engine=object(),
            _source_path="",
            position=lambda: 0,
            is_playing=lambda: False,
        )
        snapshot_calls = []
        gui.media_player.set_audio_tracks_snapshot = (
            lambda tracks, warps: snapshot_calls.append((tracks, warps))
        )
        gui.media_player.set_original_audio_file = lambda *_a, **_k: None
        gui.media_player.set_audio_file = lambda *_a, **_k: None
        gui.media_player.clear_audio = lambda: None
        gui.media_player.pause = lambda: None
        gui.media_player.play = lambda: None
        gui.media_player.setPosition = lambda *_a, **_k: None
        gui.media_player.setSource = lambda *_a, **_k: None
        gui._resolve_preview_original_video_path = lambda: primary_path
        gui._resolve_preview_original_audio_path = lambda: ""
        gui._resolve_preview_voice_only_audio_path = lambda: ""
        gui._preferred_preview_audio_track_mode = lambda: "original"
        gui._resolve_preview_dubbed_playback_source = lambda: ("original", "")
        gui._music_audio_tracks = lambda: []
        gui._compute_audio_track_volume = lambda *_a, **_k: 100.0
        gui._get_audio_track_gain_db = lambda *_a, **_k: 0.0
        gui._audio_total_duration_ms = lambda: 10000
        gui._is_audio_track_muted = lambda *_a, **_k: False
        gui._normalize_local_file_path = lambda value: value
        gui._timeline_waveform_request_signature = lambda: "wf"
        gui._timeline_thumbnail_request_signature = lambda: "th"
        gui.log = lambda *_a, **_k: None
        gui.snapshot_calls = snapshot_calls
        return gui

    def test_pip_audio_snapshot_includes_only_unmuted_clips_with_audio(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            primary = os.path.join(temp_dir, "primary.mp4")
            pip_audio = os.path.join(temp_dir, "pip_audio.mp4")
            pip_video_only = os.path.join(temp_dir, "pip_silent.mp4")
            for path in (primary, pip_audio, pip_video_only):
                with open(path, "wb") as handle:
                    handle.write(b"placeholder")
            layers = [
                VideoLayer(
                    id="pip_audio",
                    name="pip_audio.mp4",
                    source=pip_audio,
                    start=1.0,
                    end=3.0,
                    volume=0.5,
                    muted=False,
                    metadata={"has_audio": True},
                ),
                VideoLayer(
                    id="pip_muted",
                    name="pip_muted.mp4",
                    source=pip_audio,
                    start=1.0,
                    end=3.0,
                    volume=1.0,
                    muted=True,
                    metadata={"has_audio": True},
                ),
                VideoLayer(
                    id="pip_silent",
                    name="pip_silent.mp4",
                    source=pip_video_only,
                    start=1.0,
                    end=3.0,
                    volume=1.0,
                    muted=False,
                    metadata={"has_audio": False},
                ),
            ]
            model = Timeline(
                duration=4.0,
                tracks=[Track(name=PIP_TRACK_NAME, type=LayerType.VIDEO, layers=layers)],
            )
            gui = self._make_gui(model, primary)
            VideoTranslatorGUI._apply_preview_audio_track_selection(gui)

        self.assertEqual(len(gui.snapshot_calls), 1)
        snapshot = gui.snapshot_calls[0][0]
        pip_entries = [entry for entry in snapshot if str(entry.get("id", "")).startswith("pip:")]
        self.assertEqual(len(pip_entries), 1)
        entry = pip_entries[0]
        self.assertEqual(entry["id"], "pip:pip_audio")
        self.assertEqual(entry["path"], pip_audio)
        self.assertAlmostEqual(entry["start"], 1.0)
        self.assertAlmostEqual(entry["end"], 3.0)
        self.assertAlmostEqual(entry["volume"], 50.0)
        self.assertFalse(entry["muted"])
        self.assertFalse(entry["is_original_video"])


class _FakePipView:
    def __init__(self):
        self.calls = []

    def set_pip_items(self, items, *, active_id="", editable=False):
        self.calls.append(
            {
                "items": items,
                "active_id": active_id,
                "editable": editable,
            }
        )

    def clear_pip(self):
        pass


class _FakeDecoder:
    def __init__(self, image):
        self.image = image
        self.request_calls = 0
        self.decodes = 1
        self.return_image = True
        self.frameReady = SimpleNamespace(connect=lambda *_a, **_k: None)

    def request_frame(self, _source_path, _media_time, max_width=420):
        self.request_calls += 1
        if not self.return_image:
            return None
        return self.image

    def close(self):
        pass


class _PipPreviewGui:
    _ensure_pip_overlay_signals_connected = (
        VideoTranslatorGUI._ensure_pip_overlay_signals_connected
    )
    _on_pip_frame_ready = VideoTranslatorGUI._on_pip_frame_ready
    _preview_layer_time = staticmethod(VideoTranslatorGUI._preview_layer_time)

    def __init__(self, model, layer, view, decoder):
        self.timeline = SimpleNamespace(
            _timeline=model,
            _selected_layer_id=layer.id,
        )
        self.video_view = view
        self._pip_frame_decoder = decoder
        self._preview_edit_layer_id = layer.id
        self.playing = False
        self.media_player = SimpleNamespace(position=lambda: 500)

    def _preview_is_playing(self):
        return self.playing

    def persist_current_timeline_project_data(self, **_kwargs):
        pass


class LivePipPreviewEditabilityAndChromaTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_editable_state_and_chroma_toggle_reuses_raw_frame(self):
        layer = VideoLayer(
            id="pip_1",
            name="pip.mp4",
            source="pip.mp4",
            start=0.0,
            end=2.0,
            transform=Transform(x=0.65, y=0.05, scale_x=0.30, scale_y=0.30),
            filters={},
            metadata={"source_path": "pip.mp4", "normalized": True},
        )
        model = Timeline(
            duration=2.0,
            tracks=[Track(name=PIP_TRACK_NAME, type=LayerType.VIDEO, layers=[layer])],
        )
        raw = QImage(12, 12, QImage.Format_RGBA8888)
        raw.fill(QColor(0, 255, 0, 255))
        center = QColor(255, 0, 0, 255)
        for y in range(4, 8):
            for x in range(4, 8):
                raw.setPixelColor(x, y, center)
        view = _FakePipView()
        decoder = _FakeDecoder(raw)
        gui = _PipPreviewGui(model, layer, view, decoder)

        VideoTranslatorGUI._update_live_pip_preview(gui, time_seconds=0.5)
        self.assertEqual(len(view.calls), 1)
        self.assertTrue(view.calls[0]["editable"])
        self.assertEqual(view.calls[0]["active_id"], "pip_1")
        first_pixmap = view.calls[0]["items"][0]["pixmap"]
        self.assertIsNotNone(first_pixmap)
        self.assertEqual(first_pixmap.toImage().pixelColor(1, 1).alpha(), 255)

        gui.playing = True
        decoder.return_image = False
        VideoTranslatorGUI._update_live_pip_preview(gui, time_seconds=0.5)
        self.assertFalse(view.calls[-1]["editable"])
        self.assertEqual(view.calls[-1]["active_id"], "")

        gui.playing = False
        layer.filters["chroma_key"] = {
            "enabled": True,
            "mode": "green",
            "color": "#00ff00",
            "similarity": 0.18,
            "blend": 0.08,
        }
        VideoTranslatorGUI._update_live_pip_preview(gui, time_seconds=0.5)
        self.assertTrue(view.calls[-1]["editable"])
        self.assertEqual(decoder.decodes, 1)
        self.assertGreaterEqual(decoder.request_calls, 3)
        keyed_pixmap = view.calls[-1]["items"][0]["pixmap"]
        self.assertIsNotNone(keyed_pixmap)
        keyed_image = keyed_pixmap.toImage()
        self.assertEqual(keyed_image.pixelColor(1, 1).alpha(), 0)
        self.assertEqual(keyed_image.pixelColor(5, 5).alpha(), 255)


class PipToolbarButtonTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_preview_and_vertical_pip_buttons_wiring_and_refresh_sync(self):
        from unittest.mock import patch

        previous = i18n._current_language
        i18n._current_language = "vi"
        try:
            with patch("ui.main_window.QTimer.singleShot"), patch(
                "ui.main_window.apply_windows_dark_title_bar_impl"
            ):
                gui = VideoTranslatorGUI()
        finally:
            i18n._current_language = previous
        try:
            expected_tip = "Thêm video phủ (PiP) đè lên video"
            self.assertEqual(gui.add_pip_btn.text(), "PiP")
            self.assertEqual(gui.vertical_pip_btn.text(), "PiP")
            self.assertEqual(gui.add_pip_btn.toolTip(), expected_tip)
            self.assertEqual(gui.vertical_pip_btn.toolTip(), expected_tip)
            self.assertIn(gui.add_pip_btn, gui.preview_blur_group_widget.findChildren(type(gui.add_pip_btn)))
            self.assertIn(
                gui.vertical_pip_btn, gui.vertical_layer_toolbar.findChildren(type(gui.vertical_pip_btn))
            )

            calls = []
            gui.on_add_timeline_layer = lambda layer_type="subtitle": calls.append(layer_type)
            gui.add_pip_btn.setEnabled(True)
            self.app.processEvents()
            self.assertTrue(gui.vertical_pip_btn.isEnabled())
            gui.add_pip_btn.click()
            self.assertEqual(calls, ["pip"])
            gui.vertical_pip_btn.click()
            self.assertEqual(calls, ["pip", "pip"])

            with tempfile.TemporaryDirectory() as temp_dir:
                video = os.path.join(temp_dir, "source.mp4")
                with open(video, "wb") as handle:
                    handle.write(b"placeholder")
                gui.video_path_edit.setText(video)
                gui.refresh_ui_state()
                self.assertTrue(gui.add_pip_btn.isEnabled())
                self.assertTrue(gui.vertical_pip_btn.isEnabled())
                gui.video_path_edit.setText("")
                gui.refresh_ui_state()
                self.assertFalse(gui.add_pip_btn.isEnabled())
                self.assertFalse(gui.vertical_pip_btn.isEnabled())
        finally:
            gui.hide()
            gui._terminate_workers()
            gui.deleteLater()


if __name__ == "__main__":
    unittest.main()
