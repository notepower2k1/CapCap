#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""tests/test_playback_tick_perf.py

Unit tests for playback-tick and track-label performance optimizations:
1. TrackLabelBar.set_timeline only connects verticalScrollBar().valueChanged.
2. VideoTranslatorGUI.refresh_timed_layer_preview skips subtitle/audio/non-overlay video tracks.
3. _apply_audio_fade deduplicates unchanged volume/gain/mute calls and resets on stop_video.
"""

from __future__ import annotations

import os
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
APP_DIR = os.path.join(PROJECT_ROOT, "app")
UI_DIR = os.path.join(PROJECT_ROOT, "ui")
for p in (PROJECT_ROOT, APP_DIR, UI_DIR):
    if p not in sys.path:
        sys.path.insert(0, p)

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QScrollBar

app = QApplication.instance() or QApplication([])


class _SignalStub:
    def __init__(self):
        self.slots = []

    def connect(self, slot):
        self.slots.append(slot)

    def emit(self, *args):
        for slot in list(self.slots):
            slot(*args)


class _NoIterLayers:
    """Iterable container that fails if iterated, while still supporting len/bool."""

    def __init__(self, count: int = 1000):
        self._count = count
        self.iter_count = 0

    def __len__(self):
        return self._count

    def __iter__(self):
        self.iter_count += 1
        raise AssertionError("Skipped track layers must not be iterated during playback ticks")


class TestTrackLabelBarScrollConnections(unittest.TestCase):
    def test_set_timeline_connects_vertical_only_not_horizontal(self):
        from ui.views.editor.track_labels import TrackLabelBar

        bar = TrackLabelBar()
        bar.update = MagicMock()

        v_bar = QScrollBar(Qt.Vertical)
        h_bar = QScrollBar(Qt.Horizontal)
        timeline = MagicMock()
        timeline.verticalScrollBar.return_value = v_bar
        timeline.horizontalScrollBar.return_value = h_bar

        bar.set_timeline(timeline)

        v_bar.valueChanged.emit(42)
        self.assertEqual(bar.update.call_count, 1)

        h_bar.valueChanged.emit(120)
        self.assertEqual(bar.update.call_count, 1)
        timeline.horizontalScrollBar.assert_not_called()

    def test_set_timeline_with_signal_stubs(self):
        from ui.views.editor.track_labels import TrackLabelBar

        bar = TrackLabelBar()
        bar.update = MagicMock()

        v_sig = _SignalStub()
        h_sig = _SignalStub()
        v_sb = SimpleNamespace(valueChanged=v_sig)
        h_sb = SimpleNamespace(valueChanged=h_sig)
        timeline = SimpleNamespace(
            verticalScrollBar=lambda: v_sb,
            horizontalScrollBar=lambda: h_sb,
        )

        bar.set_timeline(timeline)
        self.assertEqual(len(v_sig.slots), 1)
        self.assertEqual(len(h_sig.slots), 0)

        v_sig.emit(10)
        h_sig.emit(20)
        bar.update.assert_called_once()


class TestRefreshTimedLayerPreviewPerf(unittest.TestCase):
    def _make_gui(self, tracks):
        from ui.main_window import VideoTranslatorGUI

        gui = MagicMock(spec=VideoTranslatorGUI)
        gui._timed_layer_preview_signature = None
        gui._logo_track_preview_visible = True
        gui._preview_edit_layer_id = ""
        gui.media_player = MagicMock()
        gui.media_player.position.return_value = 0
        gui.media_player.is_playing.return_value = True
        gui.video_view = MagicMock()
        gui.timeline = MagicMock()
        gui.timeline._timeline = SimpleNamespace(tracks=tracks)
        gui.timeline._selected_layer_id = ""
        gui._overlay_stack_order.return_value = ["logo", "blur", "mask", "text"]
        gui._deferred_effect_layer_id_for.return_value = None
        gui._current_mask_regions_payload.return_value = []
        gui._blur_effect_enabled.return_value = True
        gui._preview_is_playing.return_value = True
        gui._layer_is_active_at_preview_time.side_effect = (
            lambda layer, t: float(layer.start_time) <= t <= float(layer.end_time)
        )
        return gui

    def test_fit_voice_resume_uses_one_timeline_clock_for_all_overlays(self):
        from ui.main_window import VideoTranslatorGUI as GUI

        tracks = []
        for name, kind in [("M1", "mask"), ("T1", "text"), ("L1 Logo", "image"), ("B1", "blur")]:
            layers = [SimpleNamespace(id=name+str(i), type=kind, start=i, end=i+1,
                                      position_x=i/10, visible=True) for i in range(3)]
            tracks.append(SimpleNamespace(name=name, type=kind, layers=layers))
        gui = self._make_gui(tracks)
        gui.video_time_warps = [{"time": 0, "duration": 1}]
        gui.media_player.position.return_value = 500
        gui.media_player.timeline_position_ms.return_value = 1500
        gui._layer_is_active_at_preview_time.side_effect = GUI._layer_is_active_at_preview_time.__get__(gui)
        gui._current_mask_regions_payload.side_effect = GUI._current_mask_regions_payload.__get__(gui)
        GUI.refresh_timed_layer_preview(gui)
        gui._refresh_text_layer_preview.assert_called_once_with("", time_seconds=1.5)
        self.assertEqual(gui._show_logo_overlay.call_args.kwargs["active_layers"], [tracks[2].layers[1]])
        for apply in (gui._apply_mask_to_preview, gui.apply_preview_blur_region):
            apply.assert_called_once()
            self.assertEqual([item["x"] for item in apply.call_args.kwargs["regions"]], [.1])
        GUI.refresh_timed_layer_preview(gui, position_ms=3000)
        gui.video_view.clear_logo.assert_called_once()
        gui._apply_mask_to_preview.assert_called_with(regions=[])
        gui.apply_preview_blur_region.assert_called_with(regions=[])

    def test_skips_subtitle_audio_and_video_tracks_while_tracking_overlays(self):
        from ui.main_window import VideoTranslatorGUI

        ts_layers = _NoIterLayers(1000)
        dub_layers = _NoIterLayers(1000)
        audio_layers = _NoIterLayers(200)
        video_layers = _NoIterLayers(50)

        track_ts1 = SimpleNamespace(name="TS1", type="subtitle", layers=ts_layers)
        track_dub = SimpleNamespace(name="TS2", type="dub_subtitle", layers=dub_layers)
        track_a1 = SimpleNamespace(name="A1 Audio", type="audio", layers=audio_layers)
        track_v1 = SimpleNamespace(name="V1 Video", type="video", layers=video_layers)

        logo_layer = SimpleNamespace(id="logo_1", type="image", source="logo.png", start_time=1.0, end_time=3.0)
        blur_layer = SimpleNamespace(
            id="blur_1",
            type="blur",
            start_time=0.0,
            end_time=5.0,
            position_x=0.1,
            position_y=0.1,
            width=0.2,
            height=0.2,
            blur_strength=20.0,
            blur_opacity=1.0,
            pixelate=False,
            pixelate_size=12,
        )
        mask_layer = SimpleNamespace(id="mask_1", type="mask", start_time=0.0, end_time=5.0)
        text_layer = SimpleNamespace(id="text_1", type="text", start_time=0.0, end_time=2.0)

        # Even if L1 Logo / B1 / M1 have track.type == "video", they must still be scanned.
        track_logo = SimpleNamespace(name="L1 Logo", type="video", layers=[logo_layer])
        track_blur = SimpleNamespace(name="B1", type="video", layers=[blur_layer])
        track_mask = SimpleNamespace(name="M1", type="mask", layers=[mask_layer])
        track_text = SimpleNamespace(name="T1", type="text", layers=[text_layer])

        gui = self._make_gui([
            track_v1,
            track_a1,
            track_ts1,
            track_dub,
            track_logo,
            track_blur,
            track_mask,
            track_text,
        ])

        # t = 0.5s: logo inactive; blur, mask, text active
        VideoTranslatorGUI.refresh_timed_layer_preview(gui, position_ms=500)
        self.assertEqual(ts_layers.iter_count, 0)
        self.assertEqual(dub_layers.iter_count, 0)
        self.assertEqual(audio_layers.iter_count, 0)
        self.assertEqual(video_layers.iter_count, 0)
        gui._show_logo_overlay.assert_not_called()
        gui.video_view.clear_logo.assert_called_once()
        gui._refresh_text_layer_preview.assert_called_once_with("", time_seconds=0.5)
        gui.video_view.set_blur_regions_normalized.assert_called_once()
        gui.video_view.set_mask_regions.assert_called_once()

        # t = 0.8s: same active signature -> early return, no extra overlay work
        gui.video_view.clear_logo.reset_mock()
        gui._refresh_text_layer_preview.reset_mock()
        VideoTranslatorGUI.refresh_timed_layer_preview(gui, position_ms=800)
        gui.video_view.clear_logo.assert_not_called()
        gui._refresh_text_layer_preview.assert_not_called()

        # t = 1.5s: logo becomes active -> detected and shown
        VideoTranslatorGUI.refresh_timed_layer_preview(gui, position_ms=1500)
        gui._show_logo_overlay.assert_called_once_with(track_logo, logo_layer, editable=False, active_layers=[logo_layer])
        gui._refresh_text_layer_preview.assert_called_once_with("", time_seconds=1.5)

        # t = 2.5s: text becomes inactive -> signature change detected
        gui._refresh_text_layer_preview.reset_mock()
        VideoTranslatorGUI.refresh_timed_layer_preview(gui, position_ms=2500)
        gui._refresh_text_layer_preview.assert_called_once_with("", time_seconds=2.5)


class TestApplyAudioFadeDedup(unittest.TestCase):
    def _make_audio_gui(self, *, native_audio=True):
        a1 = SimpleNamespace(name="A1 Audio", metadata={"_volume": 80.0, "_fade_in": 0.0, "_fade_out": 0.0, "_muted": False})
        ts1 = SimpleNamespace(name="TS1", metadata={"_volume": 100.0, "_fade_in": 0.0, "_fade_out": 0.0, "_muted": False})
        a2 = SimpleNamespace(name="A2 Music", metadata={"_volume": 60.0, "_fade_in": 0.0, "_fade_out": 0.0, "_muted": False})

        gui = MagicMock()
        gui._last_applied_audio_fade = None
        gui.media_player = MagicMock()
        gui.media_player.duration.return_value = 10000
        gui.media_player._native_audio_active = native_audio
        gui.timeline = MagicMock()
        gui.timeline._timeline = SimpleNamespace(tracks=[a1, ts1, a2])
        gui._music_audio_tracks.return_value = [{"id": "music_1", "path": "bgm.mp3"}]
        gui._is_audio_track_muted.return_value = False
        return gui, a1, ts1, a2

    def test_deduplicates_constant_levels_and_pushes_on_change_fade_or_stop(self):
        from ui.utils.media_utils import _apply_audio_fade, stop_video

        gui, a1, ts1, a2 = self._make_audio_gui(native_audio=True)
        # Fresh MagicMock-like state (even when _last_applied_audio_fade is MagicMock)
        gui._last_applied_audio_fade = MagicMock()

        # First tick pushes all track gains + original/dubbed volumes
        _apply_audio_fade(gui, 2000)
        self.assertIsInstance(gui._last_applied_audio_fade, dict)
        self.assertEqual(gui.media_player.set_track_gain.call_count, 3)
        self.assertEqual(gui.media_player.set_original_volume.call_count, 1)
        self.assertEqual(gui.media_player.set_dubbed_volume.call_count, 1)

        # Subsequent ticks with unchanged levels skip redundant calls
        gui.media_player.set_track_gain.reset_mock()
        gui.media_player.set_original_volume.reset_mock()
        gui.media_player.set_dubbed_volume.reset_mock()

        _apply_audio_fade(gui, 2500)
        _apply_audio_fade(gui, 3000)
        _apply_audio_fade(gui, 3500)
        gui.media_player.set_track_gain.assert_not_called()
        gui.media_player.set_original_volume.assert_not_called()
        gui.media_player.set_dubbed_volume.assert_not_called()

        # Track volume change triggers immediate push only for changed track
        a1.metadata["_volume"] = 40.0
        _apply_audio_fade(gui, 3600)
        gui.media_player.set_track_gain.assert_called_once_with("A1 Audio", 0.4, False)
        gui.media_player.set_original_volume.assert_called_once_with(40.0)
        gui.media_player.set_dubbed_volume.assert_not_called()

        # Track mute change triggers immediate push
        gui.media_player.set_track_gain.reset_mock()
        gui.media_player.set_original_volume.reset_mock()
        a1.metadata["_muted"] = True
        _apply_audio_fade(gui, 3700)
        gui.media_player.set_track_gain.assert_called_once_with("A1 Audio", 0.4, True)
        gui.media_player.set_original_volume.assert_not_called()

        # Fade ramp updates across positions during fade-in window
        gui.media_player.set_track_gain.reset_mock()
        gui.media_player.set_original_volume.reset_mock()
        a1.metadata["_muted"] = False
        a1.metadata["_fade_in"] = 2.0
        _apply_audio_fade(gui, 500)   # 0.5 / 2.0 * 40.0 = 10.0
        _apply_audio_fade(gui, 1000)  # 1.0 / 2.0 * 40.0 = 20.0
        self.assertEqual(gui.media_player.set_track_gain.call_count, 2)
        self.assertEqual(gui.media_player.set_original_volume.call_count, 2)

        # stop_video clears cache so replay pushes fresh levels
        stop_video(gui)
        self.assertEqual(gui._last_applied_audio_fade, {})
        gui.media_player.set_track_gain.reset_mock()
        gui.media_player.set_original_volume.reset_mock()
        gui.media_player.set_dubbed_volume.reset_mock()

        _apply_audio_fade(gui, 1000)
        self.assertEqual(gui.media_player.set_track_gain.call_count, 3)
        self.assertEqual(gui.media_player.set_original_volume.call_count, 1)
        self.assertEqual(gui.media_player.set_dubbed_volume.call_count, 1)

    def test_music_tracks_lookup_cached_until_stop_or_layer_change(self):
        from ui.utils.media_utils import _apply_audio_fade, stop_video

        gui, a1, ts1, a2 = self._make_audio_gui(native_audio=True)
        a2.layers = [SimpleNamespace(id="music_1", source="bgm.mp3")]

        _apply_audio_fade(gui, 1000)
        _apply_audio_fade(gui, 1100)
        _apply_audio_fade(gui, 1200)
        self.assertEqual(gui._music_audio_tracks.call_count, 1)

        stop_video(gui)
        _apply_audio_fade(gui, 1300)
        self.assertEqual(gui._music_audio_tracks.call_count, 2)

        a2.layers = [SimpleNamespace(id="music_1", source="bgm_v2.mp3")]
        _apply_audio_fade(gui, 1400)
        self.assertEqual(gui._music_audio_tracks.call_count, 3)


class TestPlaybackTickWidgetDedup(unittest.TestCase):
    def test_update_duration_label_skips_same_second_ticks(self):
        from ui.utils.media_utils import update_duration_label

        gui = SimpleNamespace(time_label=MagicMock())

        update_duration_label(gui, 2010, 10000)
        update_duration_label(gui, 2100, 10000)
        update_duration_label(gui, 2950, 10000)
        self.assertEqual(gui.time_label.setText.call_count, 1)
        gui.time_label.setText.assert_called_with("00:02 / 00:10")

        update_duration_label(gui, 3000, 10000)
        self.assertEqual(gui.time_label.setText.call_count, 2)
        gui.time_label.setText.assert_called_with("00:03 / 00:10")

        update_duration_label(gui, 3050, 12000)
        self.assertEqual(gui.time_label.setText.call_count, 3)
        gui.time_label.setText.assert_called_with("00:03 / 00:12")

    def test_position_changed_skips_redundant_play_btn_set_enabled(self):
        from ui.utils.media_utils import position_changed

        enabled_state = {"val": True}
        play_btn = MagicMock()
        play_btn.isEnabled.side_effect = lambda: enabled_state["val"]

        def _set_enabled(val):
            enabled_state["val"] = bool(val)

        play_btn.setEnabled.side_effect = _set_enabled

        gui = MagicMock()
        gui._is_scrubbing = False
        gui._preview_has_warps = False
        gui._active_freeze_warp = None
        gui._disable_play_at_end = False
        gui.video_time_warps = []
        gui.media_player = MagicMock()
        gui.media_player.duration.return_value = 10000
        gui.media_player.is_playing.return_value = True
        gui.timeline = MagicMock()
        gui.timeline._timeline = None
        gui.time_label = MagicMock()
        gui.play_btn = play_btn

        # Already enabled (True == not at_end): setEnabled must not be called
        position_changed(gui, 1000)
        position_changed(gui, 5000)
        play_btn.setEnabled.assert_not_called()

        # Enter final 250ms window (at_end=True -> want_enabled=False)
        position_changed(gui, 9800)
        play_btn.setEnabled.assert_called_once_with(False)

        # Stay in final 250ms window (False == False): no redundant call
        play_btn.setEnabled.reset_mock()
        position_changed(gui, 9900)
        play_btn.setEnabled.assert_not_called()

        # Leave final 250ms window (at_end=False -> want_enabled=True)
        position_changed(gui, 2000)
        play_btn.setEnabled.assert_called_once_with(True)


if __name__ == "__main__":
    unittest.main()
