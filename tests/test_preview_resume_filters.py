"""Pause/resume must retain the combined source-effects/layout graph."""
from pathlib import Path
import sys
from types import SimpleNamespace, MethodType
import unittest
from unittest.mock import MagicMock

ROOT=Path(__file__).resolve().parents[1]
for directory in (ROOT,ROOT/'app',ROOT/'ui'):
    sys.path.insert(0,str(directory))
from main_window import VideoTranslatorGUI as GUI
from utils.bootstrap_media_backend import _BootstrapMediaBackend
from utils.media_backend import MpvMediaPlayerBackend as Backend
from app.layers.base import LayerType
from app.layers.blur import BlurLayer
from app.layers.mask import MaskLayer
from app.layers.text import TextLayer
from app.video_layout import config
from PySide6.QtCore import QPoint, QRectF, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QWidget
from widgets.mpv_video_view import MpvVideoView


class PreviewResumeTests(unittest.TestCase):
    def test_resume_only_applies_current_blur_windows(self):
        player, view = self.backend()
        layers = [SimpleNamespace(id=str(i), start=i*2, end=i*2+1, visible=True,
                                  position_x=.1, position_y=.5, width=.6, height=.1)
                  for i in range(239)]
        model = SimpleNamespace(tracks=[SimpleNamespace(name="B1", layers=layers)])
        gui = SimpleNamespace(media_player=player, video_view=view,
                              timeline=SimpleNamespace(_timeline=model),
                              _blur_effect_enabled=lambda: True,
                              _current_blur_regions_payload=MagicMock(),
                              _deferred_effect_layer_id_for=lambda _: "")
        gui._layer_is_active_at_preview_time = MethodType(GUI._layer_is_active_at_preview_time, gui)
        player.position = MagicMock()
        for ms, count in [(0, 1), (999, 1), (1000, 0), (2000, 1), (477000, 0)]:
            player.position.return_value = ms
            GUI.apply_preview_blur_region(gui, force=True)
            self.assertEqual(player._build_blur_body().count("boxblur="), count)
        layers[0].visible = False
        player.position.return_value = 0
        GUI.apply_preview_blur_region(gui, force=True)
        self.assertIsNone(player._blur_region)
        gui._current_blur_regions_payload.assert_not_called()

    def backend(self):
        cfg=config(dict(template='frame',background='image',image=str(ROOT/'assets/capcap.png'),corner=24,shadow=12))
        cfg.update(_canvas_width=320,_canvas_height=180,_source_width=320,_source_height=180,_mode='fit',_focus=(.5,.5))
        view=SimpleNamespace(video_source_width=320,video_source_height=180,
                             set_blur_track_visible=MagicMock(),set_mask_track_visible=MagicMock())
        player=SimpleNamespace(_is_closed=False,_blur_region=None,_mask_region=None,
                               _color_filter_state={'video_layout':cfg},_managed_vf_label='test',
                               _last_applied_vf_combined=None,_player=MagicMock(),video_view=view,log=MagicMock())
        for name in ('_apply_all_filters','_apply_blur_filter','_apply_mask_filter','_build_blur_body','_build_mask_body',
                     'set_blur_region','clear_blur_region','set_mask_region','clear_mask_region'):
            setattr(player,name,MethodType(getattr(Backend,name),player))
        return player,view

    def test_unchanged_blur_mask_and_background_survive_pause_resume_without_vf_reload(self):
        player,view=self.backend()
        playing=[True]
        blur=[dict(x=.1,y=.1,width=.3,height=.2,blur_strength=4)]
        masks=[dict(x=.5,y=.3,width=.2,height=.2,color='#FF0000',start=0,end=10)]
        gui=SimpleNamespace(media_player=player,video_view=view,_mask_track_preview_visible=True,
            _blur_effect_enabled=lambda:True,_preview_is_playing=lambda:playing[0],
            _deferred_effect_layer_id_for=lambda _: '')
        GUI.apply_preview_blur_region(gui,regions=blur)
        GUI._apply_mask_to_preview(gui,regions=masks)
        before=player._last_applied_vf_combined
        player._player.reset_mock()
        for state in (False,True,False,True):
            playing[0]=state
            GUI.apply_preview_blur_region(gui,regions=blur)
            GUI._apply_mask_to_preview(gui,regions=masks)
            self.assertEqual(player._last_applied_vf_combined,before)
        player._player.command.assert_not_called()

    def test_hiding_effects_still_removes_them(self):
        player,view=self.backend()
        gui=SimpleNamespace(media_player=player,video_view=view,_mask_track_preview_visible=False,
            _blur_effect_enabled=lambda:False,_preview_is_playing=lambda:False,
            _deferred_effect_layer_id_for=lambda _: '')
        player.set_blur_region([dict(x=.1,y=.1,width=.3,height=.2)])
        player.set_mask_region([dict(x=.3,y=.3,width=.3,height=.2)])
        GUI.apply_preview_blur_region(gui,regions=[dict(x=.1,y=.1,width=.3,height=.2)])
        GUI._apply_mask_to_preview(gui,regions=[dict(x=.3,y=.3,width=.3,height=.2)])
        self.assertIsNone(player._blur_region)
        self.assertIsNone(player._mask_region)
        self.assertIn('layout_bg',player._last_applied_vf_combined)

    def test_only_explicit_paused_edit_target_is_suppressed(self):
        player,view=self.backend()
        blur=[dict(x=.1,y=.1,width=.2,height=.2),dict(x=.5,y=.1,width=.2,height=.2)]
        remaining_mask=dict(x=.5,y=.5,width=.2,height=.2)
        masks=MagicMock(return_value=[remaining_mask])
        model=SimpleNamespace(tracks=[SimpleNamespace(name='B1',layers=[SimpleNamespace(id='editing'),SimpleNamespace(id='kept')])])
        gui=SimpleNamespace(media_player=player,video_view=view,timeline=SimpleNamespace(_timeline=model),
            _mask_track_preview_visible=True,_blur_effect_enabled=lambda:True,_preview_is_playing=lambda:False,
            _current_blur_regions_payload=lambda:blur,_current_mask_regions_payload=masks,
            _deferred_effect_layer_id_for=lambda kind:'editing' if kind=='blur' else 'editing-mask')
        GUI.apply_preview_blur_region(gui)
        GUI._apply_mask_to_preview(gui)
        self.assertEqual(player._blur_region,[blur[1]])
        self.assertEqual(player._mask_region,[remaining_mask])
        masks.assert_called_once_with(include_inactive=False,exclude_layer_id='editing-mask')

    def _gui_harness(self, tracks, *, overlay_order=()):
        player, view = self.backend()
        player.position = MagicMock(return_value=500)
        player.is_playing = lambda: False
        view.overlay_order = list(overlay_order)
        view.maskMoved = MagicMock()
        view.maskRegionChanged = MagicMock()
        view.maskDeleted = MagicMock()
        view.set_mask_regions = MagicMock()
        view.set_blur_regions_normalized = MagicMock()
        view.set_blur_active_index = MagicMock()
        view.set_blur_edit_enabled = MagicMock()
        view.clear_logo = MagicMock()
        view.mask_overlay = SimpleNamespace(has_region=lambda: False, _active_index=0)
        view.blur_overlay = SimpleNamespace(_active_index=0)
        model = SimpleNamespace(tracks=tracks, overlay_order=list(overlay_order))
        gui = SimpleNamespace(
            _on_visual_layer_edit_finished=MagicMock(),
            media_player=player,
            video_view=view,
            timeline=SimpleNamespace(_timeline=model, _playing=False, _selected_layer_id=""),
            _deferred_effect_edit_type="",
            _deferred_effect_edit_layer_id="",
            _preview_edit_layer_id="",
            _timed_layer_preview_signature=None,
            _timed_layer_preview_interval=None,
            _mask_track_preview_visible=True,
            _mask_overlay_layer=None,
            _blur_effect_enabled=lambda: True,
            schedule_timeline_project_persist=MagicMock(),
            _refresh_text_layer_preview=MagicMock(),
            _show_blur_inspector_for_track=MagicMock(),
            _show_mask_inspector_for_track=MagicMock(),
            _show_text_inspector_for_track=MagicMock(),
            _show_default_inspector=MagicMock(),
        )
        for name in (
            "_preview_is_playing",
            "_overlay_stack_order",
            "_layer_is_active_at_preview_time",
            "_deferred_effect_layer_id_for",
            "_set_deferred_effect_edit_target",
            "commit_deferred_effect_editing",
            "refresh_timed_layer_preview",
            "apply_preview_blur_region",
            "_current_mask_regions_payload",
            "_apply_mask_to_preview",
            "_show_mask_overlay",
        ):
            setattr(gui, name, MethodType(getattr(GUI, name), gui))
        return gui, player, view, model

    def test_selecting_blur_or_mask_does_not_defer_or_rebuild_mpv_vf(self):
        blur1 = BlurLayer(id="blur1", start=0.0, end=5.0, position_x=0.1, position_y=0.1, width=0.2, height=0.2, blur_strength=10.0)
        mask1 = MaskLayer(id="mask1", start=0.0, end=5.0, position_x=0.5, position_y=0.4, width=0.3, height=0.2, color="#00FF00", mode="solid")
        text1 = SimpleNamespace(id="text1", type=LayerType.TEXT, start=0.0, end=5.0, visible=True, locked=False, text="Hello")
        tracks = [
            SimpleNamespace(name="B1", type=LayerType.BLUR, visible=True, locked=False, layers=[blur1]),
            SimpleNamespace(name="M1", type=LayerType.MASK, visible=True, locked=False, layers=[mask1]),
            SimpleNamespace(name="T1 Text", type=LayerType.TEXT, visible=True, locked=False, layers=[text1]),
        ]
        gui, player, _, _ = self._gui_harness(tracks)
        GUI.apply_preview_blur_region(gui)
        GUI._apply_mask_to_preview(gui)
        before_vf = player._last_applied_vf_combined
        player._player.reset_mock()

        for layer_id in ("blur1", "mask1", "text1", "blur1"):
            gui.timeline._selected_layer_id = layer_id
            GUI.on_timeline_layer_selected(gui, layer_id)
            self.assertEqual(gui._deferred_effect_edit_layer_id, "")
            self.assertEqual(gui._deferred_effect_edit_type, "")
            self.assertEqual(player._last_applied_vf_combined, before_vf)
        player._player.command.assert_not_called()

    def test_blur_drag_start_defers_and_drag_finish_reapplies_once(self):
        blur1 = BlurLayer(id="blur1", start=0.0, end=5.0, position_x=0.1, position_y=0.1, width=0.2, height=0.2, blur_strength=10.0)
        blur2 = BlurLayer(id="blur2", start=0.0, end=5.0, position_x=0.6, position_y=0.2, width=0.25, height=0.25, blur_strength=16.0)
        tracks = [SimpleNamespace(name="B1", type=LayerType.BLUR, visible=True, locked=False, layers=[blur1, blur2])]
        gui, player, _, _ = self._gui_harness(tracks)
        gui.timeline._selected_layer_id = "blur1"
        GUI.apply_preview_blur_region(gui)
        self.assertEqual(len(player._blur_region), 2)

        GUI.on_blur_edit_started(gui)
        self.assertEqual(gui._deferred_effect_edit_type, "blur")
        self.assertEqual(gui._deferred_effect_edit_layer_id, "blur1")
        self.assertEqual(player._blur_region, [GUI._preview_blur_rect(blur2)])

        blur1.position_x = 0.25
        blur1.position_y = 0.35
        player._player.reset_mock()

        GUI.on_blur_edit_finished(gui)
        self.assertEqual(gui._deferred_effect_edit_type, "")
        self.assertEqual(gui._deferred_effect_edit_layer_id, "")
        self.assertEqual(player._blur_region, [GUI._preview_blur_rect(blur1), GUI._preview_blur_rect(blur2)])
        self.assertEqual(player._player.command.call_count, 1)
        gui.schedule_timeline_project_persist.assert_called_once_with(blur_state=True)

    def test_mask_drag_only_defers_mpv_solid_masks_not_qt_overlay_masks(self):
        mask1 = MaskLayer(id="mask1", start=0.0, end=5.0, position_x=0.1, position_y=0.2, width=0.2, height=0.2, color="#FF0000", mode="solid")
        mask2 = MaskLayer(id="mask2", start=0.0, end=5.0, position_x=0.5, position_y=0.5, width=0.2, height=0.2, color="#00FF00", mode="solid")
        tracks = [SimpleNamespace(name="M1", type=LayerType.MASK, visible=True, locked=False, layers=[mask1, mask2])]
        gui, player, _, _ = self._gui_harness(tracks, overlay_order=())
        gui._mask_overlay_layer = mask1
        gui.timeline._selected_layer_id = "mask1"
        GUI._apply_mask_to_preview(gui)
        self.assertEqual(len(player._mask_region), 2)

        GUI.on_mask_edit_started(gui)
        self.assertEqual(gui._deferred_effect_edit_type, "mask")
        self.assertEqual(gui._deferred_effect_edit_layer_id, "mask1")
        self.assertEqual([r["x"] for r in player._mask_region], [0.5])

        mask1.position_x = 0.2
        player._player.reset_mock()
        GUI.on_mask_edit_finished(gui)
        self.assertEqual(gui._deferred_effect_edit_type, "")
        self.assertEqual(gui._deferred_effect_edit_layer_id, "")
        self.assertEqual([r["x"] for r in player._mask_region], [0.2, 0.5])
        self.assertEqual(player._player.command.call_count, 1)
        gui.schedule_timeline_project_persist.assert_called_once_with(mask_state=True)

        for mode, order in (("image", []), ("solid", ["mask", "logo", "text"])):
            with self.subTest(mode=mode, overlay_order=order):
                qt_mask = MaskLayer(id="mask1", start=0.0, end=5.0, position_x=0.1, position_y=0.2, width=0.2, height=0.2, mode=mode)
                qt_tracks = [SimpleNamespace(name="M1", type=LayerType.MASK, visible=True, locked=False, layers=[qt_mask])]
                qt_gui, qt_player, _, _ = self._gui_harness(qt_tracks, overlay_order=order)
                qt_gui._mask_overlay_layer = qt_mask
                qt_gui.timeline._selected_layer_id = "mask1"
                qt_gui._apply_mask_to_preview = MagicMock(wraps=qt_gui._apply_mask_to_preview)
                qt_player._player.reset_mock()

                GUI.on_mask_edit_started(qt_gui)
                self.assertEqual(qt_gui._deferred_effect_edit_layer_id, "")
                qt_player._player.command.assert_not_called()
                qt_gui._apply_mask_to_preview.assert_not_called()

    def test_blur_overlay_emits_edit_started_only_when_drag_begins(self):
        app = QApplication.instance() or QApplication([])
        container = QWidget()
        container.resize(640, 360)
        view = MpvVideoView(container, native_surface=False)
        view.resize(640, 360)
        container.show()
        view.show()
        view.set_video_dimensions(1920, 1080)
        view.set_blur_regions_normalized([dict(x=0.25, y=0.25, width=0.5, height=0.5)])
        view.set_blur_edit_enabled(True)
        app.processEvents()

        started = [0]
        view.blurEditStarted.connect(lambda: started.__setitem__(0, started[0] + 1))

        try:
            QTest.mousePress(view.blur_overlay, Qt.LeftButton, pos=QPoint(5, 5))
            QTest.mouseRelease(view.blur_overlay, Qt.LeftButton, pos=QPoint(5, 5))
            self.assertEqual(started[0], 0)

            view.set_blur_active_index(0)
            inside = view.blur_overlay.region_rect(0).center().toPoint()
            view.set_blur_edit_enabled(False)
            QTest.mousePress(view.blur_overlay, Qt.LeftButton, pos=inside)
            QTest.mouseRelease(view.blur_overlay, Qt.LeftButton, pos=inside)
            self.assertEqual(started[0], 0)

            view.set_blur_edit_enabled(True)
            view.set_blur_active_index(0)
            app.processEvents()
            QTest.mousePress(view.blur_overlay, Qt.LeftButton, pos=inside)
            self.assertEqual(started[0], 1)
            QTest.mouseRelease(view.blur_overlay, Qt.LeftButton, pos=inside)
        finally:
            view.close()
            container.close()
            view.deleteLater()
            container.deleteLater()
            app.processEvents()

    def test_bootstrap_media_backend_handles_mask_and_effect_startup_calls(self):
        bootstrap = _BootstrapMediaBackend()
        gui, _, _, _ = self._gui_harness([])
        gui.media_player = bootstrap

        GUI._apply_mask_to_preview(gui, regions=[dict(x=0.1, y=0.1, width=0.2, height=0.2, mode="solid")])
        GUI._apply_mask_to_preview(gui, regions=[])
        gui._mask_track_preview_visible = False
        GUI._apply_mask_to_preview(gui, regions=[dict(x=0.1, y=0.1, width=0.2, height=0.2, mode="solid")])

        GUI.apply_preview_blur_region(gui, regions=[dict(x=0.1, y=0.1, width=0.2, height=0.2)])
        GUI.apply_preview_blur_region(gui, regions=[])

        bootstrap.set_color_filter_state({})
        bootstrap.set_time_warps([], 1.0)
        bootstrap.set_audio_tracks_snapshot([])
        bootstrap.set_track_gain("track1", 1.0)
        self.assertEqual(bootstrap.timeline_position_ms(), 0)
        bootstrap.freeze_video_frame(True)
        bootstrap.close_native_audio()
        self.assertFalse(bootstrap.is_closed())
        bootstrap.close()

    def test_selecting_blur_or_mask_enables_overlay_handles_without_deferring_mpv(self):
        blur1 = BlurLayer(id="blur1", start=0.0, end=5.0, position_x=0.1, position_y=0.1, width=0.2, height=0.2, blur_strength=10.0)
        mask1 = MaskLayer(id="mask1", start=0.0, end=5.0, position_x=0.5, position_y=0.4, width=0.3, height=0.2, color="#00FF00", mode="solid")
        tracks = [
            SimpleNamespace(name="B1", type=LayerType.BLUR, visible=True, locked=False, layers=[blur1]),
            SimpleNamespace(name="M1", type=LayerType.MASK, visible=True, locked=False, layers=[mask1]),
        ]
        gui, player, view, _ = self._gui_harness(tracks)
        GUI.apply_preview_blur_region(gui)
        GUI._apply_mask_to_preview(gui)
        player._player.command.reset_mock()

        gui.timeline._selected_layer_id = "blur1"
        GUI.on_timeline_layer_selected(gui, "blur1")
        view.set_blur_edit_enabled.assert_called_with(True)
        self.assertEqual(gui._deferred_effect_edit_layer_id, "")
        player._player.command.assert_not_called()

        gui.timeline._selected_layer_id = "mask1"
        GUI.on_timeline_layer_selected(gui, "mask1")
        self.assertTrue(view.set_mask_regions.called)
        self.assertTrue(view.set_mask_regions.call_args.kwargs.get("editable"))
        self.assertEqual(gui._deferred_effect_edit_layer_id, "")
        player._player.command.assert_not_called()

    def test_text_overlay_only_editable_when_active_text_layer_is_selected(self):
        text1 = TextLayer(id="text1", start=0.0, end=5.0, text="Hello")
        blur1 = BlurLayer(id="blur1", start=0.0, end=5.0)
        tracks = [
            SimpleNamespace(name="T1 Text", type=LayerType.TEXT, visible=True, locked=False, layers=[text1]),
            SimpleNamespace(name="B1", type=LayerType.BLUR, visible=True, locked=False, layers=[blur1]),
        ]
        model = SimpleNamespace(tracks=tracks)
        video_view = SimpleNamespace(
            subtitle_render_height=1080,
            get_preview_canvas_rect=lambda: QRectF(0, 0, 640, 360),
            get_video_content_rect=lambda: QRectF(0, 0, 640, 360),
            preview_scale_mode="fit",
            text_overlay=MagicMock(),
            set_text_layers=MagicMock(),
        )
        gui = SimpleNamespace(
            video_view=video_view,
            timeline=SimpleNamespace(_timeline=model, _selected_layer_id=""),
            _text_track_preview_visible=True,
            _project_loading_in_progress=False,
            _subtitle_render_dimensions=lambda: (1920, 1080),
            _preview_is_playing=lambda: False,
            _preview_edit_layer_id="blur1",
        )
        gui._text_layers = MethodType(GUI._text_layers, gui)
        gui._layer_is_active_at_preview_time = MethodType(GUI._layer_is_active_at_preview_time, gui)

        GUI._refresh_text_layer_preview(gui, "blur1", time_seconds=0.5)
        gui.video_view.text_overlay.set_editable.assert_called_once_with(False)
        self.assertEqual(gui.video_view.set_text_layers.call_args.args[1], "")

        gui.video_view.text_overlay.set_editable.reset_mock()
        gui.video_view.set_text_layers.reset_mock()
        gui._preview_edit_layer_id = "text1"
        GUI._refresh_text_layer_preview(gui, "text1", time_seconds=0.5)
        gui.video_view.text_overlay.set_editable.assert_called_once_with(True)
        self.assertEqual(gui.video_view.set_text_layers.call_args.args[1], "text1")


if __name__=='__main__': unittest.main()
