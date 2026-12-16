import os
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
for p in (PROJECT_ROOT, os.path.join(PROJECT_ROOT, "app"), os.path.join(PROJECT_ROOT, "ui")):
    if p not in sys.path:
        sys.path.insert(0, p)

from PySide6.QtWidgets import QApplication

from app.layers.base import LayerType
from app.layers.blur import BlurLayer
from app.layers.follow_subtitles import (
    build_follow_layers, merge_subtitle_windows, replace_group, sync_follow_groups,
)
from app.layers.sync_bridge import sync_blur_regions_to_layers
from app.layers.timeline import Timeline, Track
from main_window import VideoTranslatorGUI

app = QApplication.instance() or QApplication([])


def seg(s, e, text="hi"):
    return {"start": s, "end": e, "text": text}


class TestMerge(unittest.TestCase):
    def test_gap_merge(self):
        w = merge_subtitle_windows([seg(1, 2), seg(2.2, 3), seg(5, 6)], pad=0)
        self.assertEqual(w, [(1, 3), (5, 6)])

    def test_pad_clamp(self):
        w = merge_subtitle_windows([seg(0.01, 1), seg(9.98, 10)], pad=0.05, duration=10, gap=0.1, min_duration=0.01)
        self.assertEqual(w[0][0], 0.0)
        self.assertEqual(w[-1][1], 10)

    def test_min_duration_drop(self):
        self.assertEqual(merge_subtitle_windows([seg(1, 1.05)], pad=0), [])

    def test_invalid_ignored(self):
        segs = [seg(1, 1), seg(2, 1), seg(1, 2, "  "), {"start": "x", "end": 2, "text": "a"}, seg(3, 4)]
        self.assertEqual(merge_subtitle_windows(segs, pad=0), [(3, 4)])


class TestBuild(unittest.TestCase):
    def test_clone(self):
        tpl = BlurLayer(name="Blur 1", start=0, end=10, position_x=.1, position_y=.2,
                        width=.3, height=.4, blur_strength=33, pixelate=True, z_index=2)
        out = build_follow_layers(tpl, [(1, 2), (3, 4)])
        self.assertEqual(len(out), 2)
        self.assertEqual(out[1].name, "Blur 1 (sub 2)")
        self.assertEqual((out[0].start, out[0].end), (1, 2))
        self.assertTrue(all(l.metadata["_follow_subtitles"] for l in out))
        self.assertEqual(out[0].blur_strength, 33)
        self.assertTrue(out[0].pixelate)
        self.assertEqual(out[0].z_index, 2)
        self.assertEqual(len({l.id for l in out} | {tpl.id}), 3)
        self.assertNotIn("_follow_subtitles", tpl.metadata)


class TestSync(unittest.TestCase):
    def test_preserves_timing_and_flag(self):
        tl = Timeline()
        tl.duration = 10.0
        sync_blur_regions_to_layers(tl, [
            {"x": .1, "y": .1, "width": .2, "height": .2, "start": 1.0, "end": 2.0, "follow_subtitles": True},
            {"x": .1, "y": .1, "width": .2, "height": .2, "start": 3.0, "end": 4.0},
        ])
        layers = [t for t in tl.tracks if t.name == "B1"][0].layers
        self.assertEqual((layers[0].start, layers[0].end), (1.0, 2.0))
        self.assertTrue(layers[0].metadata["_follow_subtitles"])
        self.assertNotIn("_follow_subtitles", layers[1].metadata)


class TestApply(unittest.TestCase):
    def test_add_second_region_while_only_one_window_visible(self):
        layers = build_follow_layers(BlurLayer(name="A", width=.4), [(1,2),(4,5)])
        track = Track(name="B1", type=LayerType.BLUR, layers=layers)
        gui = MagicMock(spec=VideoTranslatorGUI)
        gui.timeline = SimpleNamespace(_timeline=SimpleNamespace(tracks=[track], duration=10),
                                       _selected_layer_id="", _redraw=MagicMock())
        gui._preview_is_playing.return_value = False
        gui._layer_is_active_at_preview_time.side_effect = lambda layer: layer.start == 1
        gui._adding_blur_region = True
        gui.video_view = MagicMock()
        gui.video_view.get_blur_region_normalized.return_value = [
            dict(x=.1,y=.2,width=.4,height=.1), dict(x=.2,y=.6,width=.5,height=.1)]
        VideoTranslatorGUI.on_preview_blur_region_changed(gui)
        self.assertEqual(len(track.layers), 3)
        self.assertEqual(track.layers[1].start, 4)
        self.assertEqual(track.layers[2].position_y, .6)
        self.assertEqual(gui.timeline._selected_layer_id, track.layers[2].id)
        gui.video_view.get_blur_region_normalized.return_value = None
        payload = VideoTranslatorGUI._current_blur_regions_payload(gui)
        self.assertEqual(len(payload), 3)
        self.assertEqual(payload[0]["_blur_original"]["name"], "A")

    def test_replaces_template(self):
        tpl = BlurLayer(name="Blur 1", start=0, end=10, width=.5, height=.1)
        track = Track(name="B1", type=LayerType.BLUR)
        track.layers.append(tpl)
        model = SimpleNamespace(tracks=[track], duration=10.0)
        gui = MagicMock(spec=VideoTranslatorGUI)
        gui.timeline = SimpleNamespace(_timeline=model, _selected_layer_id=tpl.id, _redraw=MagicMock())
        gui.current_project_state = None
        gui.current_translated_segments = []
        gui.current_segments = [seg(1, 2), seg(4, 5), seg(7, 8)]
        VideoTranslatorGUI.apply_blur_follow_subtitles(gui)
        self.assertEqual(len(track.layers), 3)
        self.assertTrue(all(l.metadata.get("_follow_subtitles") for l in track.layers))
        self.assertNotIn(tpl, track.layers)
        self.assertEqual(gui.timeline._selected_layer_id, track.layers[0].id)
        gui.refresh_timed_layer_preview.assert_called_once()
        gui.timeline._redraw.assert_called_once()

    def test_main_translation_and_restore_after_project_reload(self):
        tpl = BlurLayer(name="A", start=.5, end=9, width=.3, height=.2, blur_strength=36)
        other = BlurLayer(name="B", start=0, end=10)
        track = Track(name="B1", type=LayerType.BLUR, layers=[tpl, other])
        gui = MagicMock(spec=VideoTranslatorGUI)
        gui.timeline = SimpleNamespace(_timeline=SimpleNamespace(tracks=[track], duration=10),
                                       _selected_layer_id=tpl.id, _redraw=MagicMock())
        gui.current_segments = [seg(1, 2)]
        gui.current_translated_segments = [seg(4, 5), seg(7, 8)]
        VideoTranslatorGUI.apply_blur_follow_subtitles(gui)
        self.assertAlmostEqual(track.layers[0].start, 3.95)
        gui.timeline._selected_layer_id = other.id
        VideoTranslatorGUI.apply_blur_follow_subtitles(gui)
        self.assertEqual(len(track.layers), 4)
        track = Track.from_dict(track.to_dict())
        gui.timeline._timeline.tracks = [track]
        gui.timeline._selected_layer_id = track.layers[1].id
        VideoTranslatorGUI.apply_blur_follow_subtitles(gui, restore=True)
        self.assertEqual(track.layers[0].to_dict(), tpl.to_dict())
        self.assertEqual(len(track.layers), 3)
        self.assertEqual(gui.timeline._selected_layer_id, tpl.id)

    def test_timing_edits_merge_and_split_without_touching_locked_groups(self):
        a, b = BlurLayer(name="A"), BlurLayer(name="B")
        track = Track(name="B1", type=LayerType.BLUR, layers=[a,b])
        model = SimpleNamespace(tracks=[track], duration=10)
        first = replace_group(track, a, [(1,2),(4,5)])
        second = replace_group(track, b, [(1,2),(4,5)])
        second[1].locked = True
        changed, selected = sync_follow_groups(model, [seg(2,3)], first[1].id)
        self.assertTrue(changed)
        self.assertEqual(track.layers[0].id, selected)
        self.assertEqual([(l.start,l.end) for l in track.layers], [(1.95,3.05),(1,2),(4,5)])
        self.assertIsInstance(replace_group(track, second[0], restore=True), str)
        track.locked = True
        self.assertFalse(sync_follow_groups(model, [seg(6,7)], selected)[0])
        self.assertIsInstance(replace_group(track, track.layers[0], restore=True), str)
        track.locked = False
        second[1].locked = False
        sync_follow_groups(model, [seg(1,2),seg(6,7)], selected)
        self.assertEqual(len(track.layers), 4)
        self.assertEqual([l.start for l in track.layers], [.95,5.95,.95,5.95])

    def test_preview_drag_propagates_geometry_across_follow_group(self):
        layers = build_follow_layers(
            BlurLayer(name="A", position_x=0.1, position_y=0.2, width=0.4, height=0.1),
            [(1, 2), (4, 5), (7, 8)],
        )
        layers[2].locked = True
        b = BlurLayer(name="B", start=0, end=10, position_x=0.05, position_y=0.05, width=0.2, height=0.08)
        track = Track(name="B1", type=LayerType.BLUR, layers=[*layers, b])
        gui = MagicMock(spec=VideoTranslatorGUI)
        gui.timeline = SimpleNamespace(_timeline=SimpleNamespace(tracks=[track], duration=10))
        gui._preview_is_playing.return_value = False
        gui._adding_blur_region = False
        gui._layer_is_active_at_preview_time.side_effect = lambda l: l.start in (0, 4)
        gui.video_view = MagicMock()
        gui.video_view.get_blur_region_normalized.return_value = [
            dict(x=0.25, y=0.75, width=0.5, height=0.15),
            dict(x=0.05, y=0.05, width=0.2, height=0.08),
        ]
        VideoTranslatorGUI.on_preview_blur_region_changed(gui)
        self.assertEqual((layers[0].position_x, layers[0].position_y, layers[0].width, layers[0].height), (0.25, 0.75, 0.5, 0.15))
        self.assertEqual((layers[1].position_x, layers[1].position_y, layers[1].width, layers[1].height), (0.25, 0.75, 0.5, 0.15))
        self.assertEqual((layers[2].position_x, layers[2].position_y, layers[2].width, layers[2].height), (0.1, 0.2, 0.4, 0.1))
        self.assertEqual((b.position_x, b.position_y, b.width, b.height), (0.05, 0.05, 0.2, 0.08))

    def test_inspector_style_edit_propagates_across_follow_group(self):
        layers = build_follow_layers(
            BlurLayer(name="A", blur_strength=20, blur_opacity=1.0, pixelate=False, pixelate_size=12),
            [(1, 2), (4, 5)],
        )
        b = BlurLayer(name="B", blur_strength=20, blur_opacity=1.0, pixelate=False, pixelate_size=12)
        track = Track(name="B1", type=LayerType.BLUR, layers=[*layers, b])
        gui = MagicMock(spec=VideoTranslatorGUI)
        gui.timeline = SimpleNamespace(_timeline=SimpleNamespace(tracks=[track], duration=10))
        clip2 = layers[1]
        clip2.blur_strength = 12
        clip2.blur_opacity = 0.6
        clip2.pixelate = True
        clip2.pixelate_size = 16
        VideoTranslatorGUI._sync_blur_layer_to_preview(gui, clip2)
        self.assertEqual((layers[0].blur_strength, layers[0].blur_opacity, layers[0].pixelate, layers[0].pixelate_size), (12, 0.6, True, 16))
        self.assertEqual((b.blur_strength, b.blur_opacity, b.pixelate, b.pixelate_size), (20, 1.0, False, 12))

    def test_current_blur_regions_payload_preserves_inactive_normal_timed_blur(self):
        layer = BlurLayer(start=5.0, end=10.0, position_x=0.2, position_y=0.8, width=0.4, height=0.1)
        track = Track(name="B1", type=LayerType.BLUR, layers=[layer])
        gui = MagicMock(spec=VideoTranslatorGUI)
        gui.timeline = SimpleNamespace(_timeline=SimpleNamespace(tracks=[track], duration=10))
        gui.video_view = MagicMock()
        gui.video_view.get_blur_region_normalized.return_value = None
        gui._layer_is_active_at_preview_time.return_value = False
        payload = VideoTranslatorGUI._current_blur_regions_payload(gui)
        self.assertEqual(len(payload), 1)
        self.assertEqual((payload[0]["start"], payload[0]["end"]), (5.0, 10.0))
        gui._layer_is_active_at_preview_time.return_value = True
        self.assertEqual(VideoTranslatorGUI._current_blur_regions_payload(gui), [])


if __name__ == "__main__":
    unittest.main()
