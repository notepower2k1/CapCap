"""Independent backgrounds do not require or modify template/subtitle layout."""
import copy
import contextlib
import io
import json
from pathlib import Path
import subprocess
import unittest
from unittest.mock import patch
import test_performance_queue as harness
from app.video_layout import filter_chain, geometry
from runtime_paths import bin_path


class BackgroundTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):harness.PerformanceQueueTests.setUpClass()
    @classmethod
    def tearDownClass(cls):harness.PerformanceQueueTests.tearDownClass()
    def setUp(self):self.host=harness.PerformanceQueueTests();self.host.setUp()
    def tearDown(self):self.host.tearDown()

    def editor(self):
        gui=self.host.editor(self.host.source())
        gui.current_segments=[dict(start=0,end=.8,text='Hello')];gui.apply_segments_to_timeline()
        return gui

    def test_background_button_is_available_before_transcription(self):
        gui=self.host.editor(self.host.source())
        self.assertFalse(gui.current_segments)
        self.assertTrue(gui.add_background_btn.isEnabled())
        gui.add_background_btn.click()
        self.assertEqual(gui.video_layout_controller.current()['template'],'free')
        self.assertIsNone(gui.video_layout_controller.applied)

    def test_preview_button_adds_background_with_own_inspector_without_applying_template(self):
        gui=self.editor()
        before=copy.deepcopy(gui.subtitle_presentation_controller.cfg['styles'])
        self.assertTrue(gui.add_background_btn.isEnabled())
        gui.add_background_btn.click()
        ctrl=gui.background_controller
        self.assertIs(gui.inspector_stack.currentWidget(),ctrl.scroll)
        self.assertIsNone(gui.video_layout_controller.applied)
        self.assertEqual(gui.subtitle_presentation_controller.cfg['styles'],before)
        cfg=gui.video_layout_controller.current()
        self.assertEqual(cfg['template'],'free')
        slot,displayed=geometry(cfg,320,180,320,180)
        self.assertEqual(slot,(0,0,320,180))
        self.assertEqual(displayed,(0,0,320,180))
        ctrl.mode.setCurrentIndex(ctrl.mode.findData('image'))
        ctrl.image.setText(str(harness.ROOT/'assets/capcap.png'));ctrl.commit()
        self.assertEqual(gui.get_video_filter_state()['video_layout']['background'],'image')
        ctrl.visible.setChecked(False);ctrl.commit()
        self.assertIsNone(gui.video_layout_controller.current())
        gui.undo_last_timeline_timing_edit()
        self.assertEqual(gui.video_layout_controller.current()['background'],'image')
        ctrl.delete();self.assertIsNone(gui.video_layout_controller.current())
        gui.undo_last_timeline_timing_edit()
        self.assertEqual(gui.video_layout_controller.current()['background'],'image')
        state=gui.current_project_state
        gui.load_project_context(state)
        self.assertEqual(gui.video_layout_controller.current()['background'],'image')
        self.assertIsNone(gui.video_layout_controller.applied)

    def test_manual_background_survives_template_reset(self):
        gui=self.editor();gui.on_add_timeline_layer('background')
        ctrl=gui.background_controller
        ctrl.color.setText('#FF0000');ctrl.commit()
        manual=ctrl.layer_id
        layout=gui.video_layout_controller;layout.templates.setCurrentRow(3);layout.apply();layout.reset()
        self.assertIsNone(layout.applied)
        self.assertEqual(layout.current()['color'],'#FF0000')
        self.assertIn(manual,[l.id for tr in gui.timeline._timeline.tracks for l in tr.layers])

    def test_split_and_delete_background_update_preview_and_round_trip(self):
        video = self.host.source()
        gui = self.host.editor(video)
        gui.media_player.position = lambda: 500
        gui.add_background_btn.click()
        track, original = gui.background_controller.target()
        self.assertTrue(gui.timeline_split_btn.isEnabled())
        gui.timeline_split_btn.click()
        left, right = track.layers
        self.assertEqual(left.id, original.id)
        self.assertEqual((left.start, left.end, right.start, right.end), (0.0, 0.5, 0.5, 1.0))
        self.assertNotEqual(right.id, left.id)
        self.assertEqual(gui.timeline._selected_layer_id, right.id)

        gui.timeline_delete_btn.click()
        self.assertEqual([layer.id for layer in track.layers], [left.id])
        self.assertIsNone(gui.video_view.video_layout)
        gui.refresh_timed_layer_preview(250)
        self.assertEqual(gui.video_view.video_layout["color"], left.color)
        self.assertTrue(gui.undo_last_timeline_timing_edit())
        self.assertEqual([layer.id for layer in track.layers], [left.id, right.id])
        self.assertTrue(gui.undo_last_timeline_timing_edit())
        self.assertEqual([(layer.id, layer.start, layer.end) for layer in track.layers], [(left.id, 0.0, 1.0)])
        self.assertTrue(gui.redo_last_timeline_timing_edit())
        self.assertTrue(gui.redo_last_timeline_timing_edit())

        reopened = self.host.editor(video)
        layout = reopened.video_layout_controller
        reopened.timeline.select_layer(left.id)
        reopened.on_timeline_layer_selected(left.id)
        self.assertEqual(reopened.background_controller.layer_id, left.id)
        self.assertIsNotNone(layout.current(0.25))
        self.assertIsNone(layout.current(0.75))
        self.assertEqual([(layer["start"], layer["end"]) for layer in layout.export_layout()["_background_layers"]],
                         [(0.0, 0.5)])

    def test_timed_color_image_and_blur_follow_render_clock_through_source_gap(self):
        from PySide6.QtGui import QImage, QColor

        image = QImage(16, 16, QImage.Format_RGB32)
        image.fill(QColor("#00FF00"))
        image_path = self.host.root / "green.png"
        self.assertTrue(image.save(str(image_path)))
        cfg = {
            "template": "frame",
            "color": "#000000",
            "video_height": 50,
            "_video_gaps": [(0.2, 0.6)],
            "_background_layers": [
                {"start": 0.0, "end": 0.25, "background": "color", "color": "#FF0000"},
                {"start": 0.25, "end": 0.5, "background": "image", "image": str(image_path)},
                {"start": 0.5, "end": 0.75, "background": "blur", "blur": 12},
            ],
        }
        graph = filter_chain(cfg, 96, 96, 96, 96)
        frames = subprocess.run(
            [bin_path("ffmpeg", "ffmpeg.exe"), "-v", "error", "-f", "lavfi", "-i",
             "color=c=blue:s=96x96:d=1:r=10", "-vf", graph, "-pix_fmt", "rgb24", "-f", "rawvideo", "-"],
            capture_output=True, check=True, timeout=30,
        ).stdout
        self.assertEqual(len(frames), 96 * 96 * 3 * 10)

        def pixel(index, x, y):
            offset = ((index * 96 + y) * 96 + x) * 3
            return tuple(frames[offset:offset + 3])

        for index, coordinate, dominant in [(0, (0, 0), 0), (0, (48, 48), 2),
                                             (2, (48, 48), 0), (3, (48, 48), 1), (6, (0, 0), 2)]:
            rgb = pixel(index, *coordinate)
            self.assertGreater(rgb[dominant], 220, rgb)
            self.assertLess(sum(rgb) - rgb[dominant], 40, rgb)
        self.assertLess(max(pixel(8, 0, 0)), 20)

    def test_split_music_offsets_delete_undo_and_saved_project(self):
        import numpy as np
        import soundfile as sf

        video = self.host.source()
        music = self.host.root / "music.wav"
        sf.write(music, np.linspace(0.0, 0.5, 3200), 16000)
        gui = self.host.editor(video)
        with patch("ui.main_window.QFileDialog.getOpenFileName", return_value=(str(music), "")):
            gui.add_music_layer()
        track, layer = gui.timeline._find_layer_by_id(gui.timeline._selected_layer_id)
        self.assertEqual(track.name, "A2 Music")
        layer.source_start = 0.025
        gui.media_player.position = lambda: 503
        self.assertTrue(gui.timeline_split_btn.isEnabled())
        gui.timeline_split_btn.click()
        left, right = track.layers
        self.assertEqual([(entry["start"], entry["end"], entry["source_start"]) for entry in gui._music_audio_tracks()],
                         [(0.0, 0.503, 0.025), (0.503, 1.0, 0.528)])
        self.assertEqual(gui.timeline._selected_layer_id, right.id)

        gui.timeline.select_layer(left.id)
        gui.on_timeline_layer_selected(left.id)
        gui.timeline_delete_btn.click()
        self.assertEqual([entry["id"] for entry in gui._music_audio_tracks()], [right.id])
        reopened = self.host.editor(video)
        self.assertEqual([(entry["id"], entry["source_start"]) for entry in reopened._music_audio_tracks()],
                         [(right.id, 0.528)])

        gui.timeline.select_layer(right.id)
        gui.on_timeline_layer_selected(right.id)
        gui.timeline_delete_btn.click()
        self.assertFalse(gui._music_audio_tracks())
        self.assertNotIn("music", gui.current_project_state.artifacts)
        self.assertNotIn("music", gui.processed_artifacts)
        self.assertTrue(gui.undo_last_timeline_timing_edit())
        self.assertEqual([entry["id"] for entry in gui._music_audio_tracks()], [right.id])
        self.assertEqual(gui.current_project_state.artifacts["music"], str(music))
        self.assertTrue(gui.redo_last_timeline_timing_edit())
        self.assertFalse(gui._music_audio_tracks())
        self.assertNotIn("music", gui.current_project_state.artifacts)

    def test_independent_background_export_and_capcut(self):
        from app.workflows.export_workflow import ExportWorkflow
        from app.capcut.draft_export import DraftExporter
        from ui.controllers.capcut_export_controller import capture_snapshot
        gui=self.editor();gui.output_ratio_combo.setCurrentIndex(gui.output_ratio_combo.findData('9:16'))
        gui.on_add_timeline_layer('background');ctrl=gui.background_controller
        ctrl.color.setText('#FF0000');ctrl.commit()
        srt=self.host.root/'cue.srt';srt.write_text('1\n00:00:00,000 --> 00:00:00,800\nHello\n',encoding='utf-8')
        out=self.host.root/'background.mp4'
        with contextlib.redirect_stdout(io.StringIO()):
            ExportWorkflow(str(self.host.root)).run(video_path=gui.video_path_edit.text(),output_path=str(out),mode='subtitle',
                srt_path=str(srt),output_ratio='9:16',video_filter_state=gui.get_video_filter_state(),
                project_temp_dir=str(self.host.root/'render'),subtitle_style=gui.get_subtitle_export_style())
        pixels=subprocess.run([bin_path('ffmpeg','ffmpeg.exe'),'-v','error','-i',str(out),'-frames:v','1',
                               '-pix_fmt','rgb24','-f','rawvideo','-'],capture_output=True,check=True).stdout
        self.assertGreater(pixels[0],220);self.assertLess(pixels[2],50)
        center=(90*100+50)*3
        self.assertGreater(pixels[center+2],220);self.assertLess(pixels[center],50)
        snapshot=capture_snapshot(gui)
        self.assertEqual(snapshot['video_layout']['template'],'free')
        destination=self.host.root/'capcut'
        DraftExporter(ffmpeg=bin_path('ffmpeg','ffmpeg.exe'),ffprobe=bin_path('ffmpeg','ffprobe.exe')).export(snapshot,destination)
        draft=json.loads((destination/'draft_content.json').read_text(encoding='utf-8'))
        self.assertEqual(draft['canvas_config']['height'],180)


if __name__=='__main__':unittest.main()
