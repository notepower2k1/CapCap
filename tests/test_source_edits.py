import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).parent))
from PySide6.QtWidgets import QMessageBox
import test_performance_queue as harness


class SourceEditTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        harness.PerformanceQueueTests.setUpClass()

    @classmethod
    def tearDownClass(cls):
        harness.PerformanceQueueTests.tearDownClass()

    def setUp(self):
        self.host = harness.PerformanceQueueTests()
        self.host.setUp()
        self.addCleanup(self.host.tearDown)
        self.path = self.host.source()
        self.gui = self.host.editor(self.path)
        self.tl = self.gui.timeline
        self.ed = self.gui.source_edits
        self.v, self.a = self.ed.tracks()
        self.dur = self.ed.duration()

    def cut(self):
        self.tl._selected_layer_id = self.v.layers[0].id
        self.tl.set_selection_range(.25, .75)
        self.gui.split_selected_timeline_segment()

    def test_linked_split_delete_move_history(self):
        self.cut()
        self.assertEqual([len(tr.layers) for tr in self.ed.tracks()], [3, 3])
        self.assertEqual(self.ed.plan(), {})
        self.tl._selected_layer_id = self.a.layers[1].id
        with patch.object(QMessageBox, "warning", return_value=QMessageBox.No):
            self.gui.delete_selected_timeline_segment()
        self.assertEqual(len(self.a.layers), 3)
        with patch.object(QMessageBox, "warning", return_value=QMessageBox.Yes):
            self.gui.delete_selected_timeline_segment()
        self.assertTrue(self.ed.in_video_gap(500))
        self.assertEqual(len(self.a.layers), 2)
        self.assertEqual(self.a.layers[-1].source_start, .75)
        self.ed.move(self.v.layers[0].id, .25)
        self.assertEqual(self.a.layers[0].start, .25)
        self.assertEqual(self.v.layers[0].source_start, 0)
        self.assertTrue(self.gui.undo_last_timeline_timing_edit())
        self.assertTrue(self.gui.undo_last_timeline_timing_edit())
        self.assertEqual(self.ed.plan(), {})
        self.assertTrue(self.gui.redo_last_timeline_timing_edit())
        self.assertEqual(len(self.v.layers), 2)

    def test_empty_track_persists(self):
        self.ed.set_linked(False)
        self.tl._selected_layer_id = self.a.layers[0].id
        with patch.object(QMessageBox, "warning", return_value=QMessageBox.Yes):
            self.gui.delete_selected_timeline_segment()
        self.tl.set_segments([])
        self.assertEqual(self.a.layers, [])
        other = self.host.editor(self.path)
        self.assertFalse(other.source_edits.linked)
        self.assertEqual(other.source_edits.plan()["audio"], [])
        self.assertEqual(len(other.source_edits.tracks()[0].layers), 1)
        self.assertEqual(other.source_edits.tracks()[1].layers, [])

    def test_relink_ranged_delete_and_lock(self):
        self.ed.set_linked(False)
        self.cut()
        self.assertEqual(len(self.a.layers), 1)
        self.ed.set_linked(True)
        self.tl._selected_layer_id = self.v.layers[1].id
        self.a.locked = True
        self.gui.refresh_ui_state()
        self.assertFalse(self.gui.timeline_delete_btn.isEnabled())
        with patch.object(QMessageBox,"information"):
            self.gui.delete_selected_timeline_segment()
        self.assertEqual(len(self.v.layers), 3)
        self.a.locked = False
        with patch.object(QMessageBox,"warning",return_value=QMessageBox.Yes):
            self.gui.delete_selected_timeline_segment()
        self.assertEqual([(l.start,l.end) for l in self.a.layers], [(0,.25),(.75,self.dur)])

    def test_multi_source_delete(self):
        self.cut()
        self.tl._selected_layer_id = self.v.layers[0].id
        self.tl._selected_layer_ids.add(self.v.layers[2].id)
        with patch.object(QMessageBox,"warning",return_value=QMessageBox.Yes) as confirm:
            self.gui.delete_selected_timeline_segment()
        confirm.assert_called_once()
        self.assertEqual([len(tr.layers) for tr in self.ed.tracks()], [1,1])
        self.assertTrue(self.gui.undo_last_timeline_timing_edit())
        self.assertEqual(len(self.v.layers), 3)
        self.assertTrue(self.gui.redo_last_timeline_timing_edit())
        self.assertEqual(len(self.v.layers), 1)

    def test_replay_multiple_rolls_back_on_partial_failure(self):
        from ui.controllers.source_edits import replay_multiple

        state = []
        undo_stack, redo_stack = [], []

        class FakeGui:
            _timeline_timing_undo_stack = undo_stack
            _timeline_timing_redo_stack = redo_stack

            def undo_last_timeline_timing_edit(self):
                item = self._timeline_timing_undo_stack.pop()
                if item.get("fail"):
                    self._timeline_timing_undo_stack.append(item)
                    return False
                state.append(("undo", item["id"]))
                self._timeline_timing_redo_stack.append(item)
                return True

            def redo_last_timeline_timing_edit(self):
                item = self._timeline_timing_redo_stack.pop()
                state.append(("redo", item["id"]))
                self._timeline_timing_undo_stack.append(item)
                return True

            def _refresh_timeline_history_buttons(self):
                pass

        entry = {"type": "multi_delete", "entries": [{"id": "fail_second", "fail": True}, {"id": "ok_first"}]}
        self.assertFalse(replay_multiple(FakeGui(), entry, True))
        self.assertEqual(state, [("undo", "ok_first"), ("redo", "ok_first")])
        self.assertEqual(undo_stack, [entry])
        self.assertEqual(redo_stack, [])

    def test_split_uses_warped_playhead_and_rejects_multi_id(self):
        self.gui.video_time_warps = [{"type": "freeze", "time": 0.25, "duration": 1.0}]
        self.gui._preview_layer_time = lambda _gui: 1.5
        self.tl._selected_layer_id = self.v.layers[0].id
        self.assertFalse(self.ed.edit("split", {self.v.layers[0].id, self.a.layers[0].id}))
        with patch.object(self.gui.media_player, "position", return_value=1500):
            self.assertTrue(self.ed.edit("split", {self.v.layers[0].id}))
        self.assertEqual(round(self.v.layers[0].end, 3), 0.5)

    def test_muted_a1_returns_silent_gain_in_subtitle_mode(self):
        from ui.controllers.preview_controller import PreviewController

        self.gui.audio_a1_volume_slider.setValue(80)
        with patch.object(self.gui, "_is_audio_track_muted", return_value=True):
            self.assertEqual(PreviewController(self.gui)._original_audio_gain_db_for_render("subtitle"), -60.0)
        with patch.object(self.gui, "_is_audio_track_muted", return_value=False):
            self.assertGreater(PreviewController(self.gui)._original_audio_gain_db_for_render("subtitle"), -60.0)

    def test_split_background_does_not_overwrite_global_layout(self):
        from app.layers.background import BackgroundLayer
        from app.layers.base import LayerType
        from app.layers.timeline import Track
        from ui.controllers.background_controller import controller

        bg1 = BackgroundLayer(name="BG1", start=0, end=1, color="#112233", metadata={"layout_role": "background"})
        bg2 = BackgroundLayer(name="BG2", start=1, end=2, color="#445566", metadata={"layout_role": "background"})
        track = Track(name="Background", type=LayerType.BACKGROUND, layers=[bg1, bg2])
        self.tl._timeline.tracks.insert(0, track)
        layout = self.gui.video_layout_controller
        layout.applied = {"custom_frame": True, "background": "color", "color": "#000000", "image": "", "blur": 12}
        bg_ctrl = controller(self.gui)
        bg_ctrl.finish(bg1.id)
        self.assertEqual(layout.applied["color"], "#000000")
        track.layers.remove(bg2)
        bg_ctrl.finish(bg1.id)
        self.assertEqual(layout.applied["color"], "#112233")

    def test_video_gap_skips_hide_video_when_live_proxy_has_no_background(self):
        layout = self.gui.video_layout_controller
        layout.applied = {}
        self.gui.performance_mode = False
        self.ed.proxy = str(self.path)
        self.assertIsNone(layout.current(0.5, hide_video=True))
        self.gui.performance_mode = True
        self.assertTrue(layout.current(0.5, hide_video=True).get("_hide_video"))

    def test_move_clip_past_original_duration_extends_timeline_and_undoes(self):
        base_dur = self.dur
        # Moving before 0:00 is still rejected.
        with patch.object(QMessageBox, "information"):
            self.assertFalse(self.ed.edit("move", {self.v.layers[0].id}, new_start=-0.5))
        # Moving right past the original duration extends the timeline (leading gap is black/silent).
        self.assertTrue(self.ed.edit("move", {self.v.layers[0].id}, new_start=1.5))
        expected_end = round(1.5 + base_dur, 3)
        self.assertAlmostEqual(self.v.layers[0].start, 1.5, places=3)
        self.assertAlmostEqual(self.v.layers[0].end, expected_end, places=3)
        self.assertAlmostEqual(self.a.layers[0].start, 1.5, places=3)
        self.assertTrue(self.ed.in_video_gap(500))
        plan = self.ed.plan()
        self.assertAlmostEqual(plan["duration"], expected_end, places=3)
        self.assertAlmostEqual(self.tl._duration, expected_end, places=3)
        # Splitting inside the moved portion beyond base_dur works.
        with patch.object(self.gui.media_player, "position", return_value=int((expected_end - 0.5) * 1000)):
            self.assertTrue(self.ed.edit("split", {self.v.layers[0].id}))
        self.assertEqual(len(self.v.layers), 2)
        # Undo split and move restores exact original timeline duration.
        self.assertTrue(self.gui.undo_last_timeline_timing_edit())
        self.assertTrue(self.gui.undo_last_timeline_timing_edit())
        self.assertAlmostEqual(self.tl._duration, base_dur, places=3)
        self.assertEqual(self.ed.plan(), {})

    def test_prepare_preview_cancels_stale_generation_and_limits_threads(self):
        from ui.controllers.source_edits import _PreparePreview
        from app.video_processor import encoding_canceled

        emitted = []
        self.ed.ready.connect(lambda *args: emitted.append(args))
        self.ed._generation = 2
        captured = {}

        def fake_prepared(src, plan, cache, *, include_audio=True, threads=None):
            captured["threads"] = threads
            captured["canceled_when_stale"] = encoding_canceled()
            raise InterruptedError("stale")

        job = _PreparePreview(self.ed, 1, str(self.path), {"duration": 1.0, "video": [], "audio": []}, str(self.path))
        with patch("app.services.source_render.prepared_source", side_effect=fake_prepared):
            job.run()

        self.assertGreaterEqual(captured["threads"], 1)
        self.assertLessEqual(captured["threads"], 2)
        self.assertTrue(captured["canceled_when_stale"])
        self.assertEqual(emitted[-1][4], "")

    def test_direct_edl_preview_skips_ffmpeg_proxy_encode_when_mpv_native_audio(self):
        self.gui.media_player.backend_name = "mpv"
        self.gui.media_player._native_audio_active = True
        self.gui.media_player._native_audio_engine = object()
        self.gui.performance_mode = False
        self.ed._plan = {
            "duration": 2.0,
            "video": [{"start": 0.0, "end": 0.5, "source_start": 0.0}, {"start": 1.0, "end": 2.0, "source_start": 1.0}],
            "audio": [{"start": 0.0, "end": 0.5, "source_start": 0.0}, {"start": 1.0, "end": 2.0, "source_start": 1.0}],
        }
        with patch("app.services.source_render.build_mpv_edl", return_value="edl://!no_chapters;dummy"), \
                patch("ui.controllers.source_edits.QThreadPool.globalInstance") as pool, \
                patch.object(self.gui, "_apply_preview_audio_track_selection") as apply_audio:
            self.ed._prepare()
        pool.assert_not_called()
        self.assertTrue(self.ed.direct_preview)
        self.assertEqual(self.ed.edl_uri, "edl://!no_chapters;dummy")
        self.assertEqual(self.ed.proxy, "")
        self.assertEqual(self.ed.audio_proxy, "")
        apply_audio.assert_called_once()

    def test_preview_audio_worker_source_edit_clips_silence_gap_and_shared_gain(self):
        import numpy as np
        import soundfile as sf
        import tempfile
        from ui.utils.preview_audio import _PreviewAudioWorker

        sr = 16000
        with tempfile.TemporaryDirectory() as d:
            wav = os.path.join(d, "tone.wav")
            t = np.linspace(0.0, 2.0, sr * 2, endpoint=False, dtype=np.float32)
            sf.write(wav, 0.5 * np.sin(2.0 * np.pi * 440.0 * t), sr, format="WAV", subtype="FLOAT")
            worker = _PreviewAudioWorker()
            worker.internal_sr = sr
            worker.block_size = 160
            try:
                worker.set_tracks([
                    {"id": "A1 Audio", "path": wav, "start": 0.0, "end": 0.2, "source_start": 0.0,
                     "volume": 100.0, "muted": False, "is_original_video": True, "source_edit": True},
                    {"id": "A1 Audio", "path": wav, "start": 0.4, "end": 0.8, "source_start": 0.2,
                     "volume": 100.0, "muted": False, "is_original_video": True, "source_edit": True},
                ])
                clip1 = worker._read_mixed_block(0)
                gap = worker._read_mixed_block(int(0.25 * sr))
                clip2 = worker._read_mixed_block(int(0.45 * sr))
                self.assertGreater(float(np.max(np.abs(clip1))), 0.1)
                self.assertEqual(float(np.max(np.abs(gap))), 0.0)
                self.assertGreater(float(np.max(np.abs(clip2))), 0.1)
                # Muting A1 Audio must mute ALL split A1 clips, not just the first one.
                worker.set_track_gain("A1 Audio", 1.0, True)
                self.assertTrue(all(tr["muted"] and tr["target_gain"] == 0.0 for tr in worker._tracks))
            finally:
                worker.close()

    def test_preview_audio_clock_runs_to_timeline_end_when_a1_tail_deleted(self):
        from ui.utils.preview_audio import _PreviewAudioWorker
        import numpy as np
        import soundfile as sf
        import tempfile

        with tempfile.TemporaryDirectory() as d:
            wav = os.path.join(d, "tone.wav")
            sf.write(wav, np.zeros(16000, dtype=np.float32), 16000)
            worker = _PreviewAudioWorker()
            try:
                worker.set_tracks([{"id": "A1 Audio", "path": wav, "start": 0.0, "end": 0.5, "source_start": 0.0,
                                    "is_original_video": True, "source_edit": True, "timeline_end": 3.0}])
                self.assertEqual(worker._max_end_ms, 3000)
            finally:
                worker.close()

    def test_in_video_gap_converts_timeline_time_through_fit_voice(self):
        layout = self.gui.video_layout_controller
        self.ed._plan = {"duration": 3.0, "video": [{"start": 0.0, "end": 1.0, "source_start": 0.0}], "audio": []}
        self.gui.video_time_warps = [{"id": "f", "type": "freeze", "time": 0.5, "duration": 1.0}]
        # Timeline 1.2s maps to media 0.5s (inside the freeze) -> still inside the clip, not a gap.
        self.assertFalse(layout.in_video_gap(1.2))
        # Timeline 2.5s maps to media 1.5s -> beyond the only clip -> gap.
        self.assertTrue(layout.in_video_gap(2.5))

    def test_restore_sets_base_duration_when_missing(self):
        from types import SimpleNamespace

        self.tl._base_video_duration = 0.0
        state = SimpleNamespace(settings={"source_tracks_edited": True, "source_edit_duration": 4.5})
        self.ed.restore(state, True)
        self.assertEqual(self.tl._base_video_duration, 4.5)

    def test_ripple_move_toggle_pushes_downstream_linked_clips_and_undoes(self):
        self.cut()  # splits into [0, .25], [.25, .75], [.75, dur]
        first_id = self.v.layers[0].id
        # Default Ripple OFF rejects moving into the next clip.
        self.assertFalse(self.ed.ripple)
        with patch.object(QMessageBox, "information"):
            self.ed.move(first_id, 0.4)
        self.assertEqual(round(self.v.layers[0].start, 3), 0.0)
        # Turn Ripple ON via toggle and retry -> downstream clips shift cleanly.
        self.ed.set_ripple(True)
        self.ed.move(first_id, 0.4)  # delta = +0.4, collides with [.25, .75] (overlap = 0.4)
        self.assertEqual(
            [(round(c.start, 3), round(c.end, 3)) for c in self.v.layers],
            [(0.4, 0.65), (0.65, 1.15), (1.15, round(self.dur + 0.4, 3))],
        )
        self.assertEqual(
            [(round(c.start, 3), round(c.end, 3)) for c in self.a.layers],
            [(0.4, 0.65), (0.65, 1.15), (1.15, round(self.dur + 0.4, 3))],
        )
        self.assertAlmostEqual(self.tl._duration, self.dur + 0.4, places=3)
        # Undo restores original positions and duration cleanly.
        self.assertTrue(self.gui.undo_last_timeline_timing_edit())
        self.assertEqual(
            [(round(c.start, 3), round(c.end, 3)) for c in self.v.layers],
            [(0.0, 0.25), (0.25, 0.75), (0.75, round(self.dur, 3))],
        )
        self.assertAlmostEqual(self.tl._duration, self.dur, places=3)

    def test_ripple_move_respects_gap_and_locked_downstream_clip(self):
        self.cut()
        self.ed.set_ripple(True)
        self.tl._selected_layer_id = self.v.layers[1].id
        with patch.object(QMessageBox, "warning", return_value=QMessageBox.Yes):
            self.gui.delete_selected_timeline_segment()
        # Gap [.25, .75]: moving [0, .25] -> [.15, .4] does NOT touch [.75, dur].
        self.ed.move(self.v.layers[0].id, 0.15)
        self.assertEqual((round(self.v.layers[0].start, 3), round(self.v.layers[1].start, 3)), (0.15, 0.75))
        # Moving past the gap into a locked downstream clip is rejected.
        self.v.layers[1].locked = True
        with patch.object(QMessageBox, "information"):
            self.assertFalse(self.ed.edit("move", {self.v.layers[0].id}, new_start=0.6, ripple=True))
        self.assertEqual(round(self.v.layers[0].start, 3), 0.15)

    def test_merge_split_source_clips_linked_and_multi_select_and_rejects_gap(self):
        self.cut()  # [0, .25], [.25, .75], [.75, dur]; Split selects the last piece [.75, dur].
        self.assertTrue(self.ed.can_merge_selected())
        self.gui.refresh_ui_state()
        self.assertTrue(self.gui.timeline_merge_btn.isEnabled())
        # Single-selection merge heals the contiguous boundary (fallback to previous for the last piece).
        self.gui.merge_selected_timeline_segment()
        self.assertEqual([len(tr.layers) for tr in self.ed.tracks()], [2, 2])
        self.assertEqual((round(self.v.layers[1].start, 3), round(self.v.layers[1].end, 3)), (0.25, round(self.dur, 3)))
        # Undo restores 3 pieces, then multi-select all 3 and merge into 1.
        self.assertTrue(self.gui.undo_last_timeline_timing_edit())
        self.assertEqual(len(self.v.layers), 3)
        self.tl._selected_layer_id = self.v.layers[0].id
        self.tl._selected_layer_ids = {c.id for c in self.v.layers}
        self.gui.merge_selected_timeline_segment()
        self.assertEqual([len(tr.layers) for tr in self.ed.tracks()], [1, 1])
        self.assertEqual(self.ed.plan(), {})
        # A small gap between source-contiguous clips (e.g. from nudge/ripple) can still merge.
        self.assertTrue(self.gui.undo_last_timeline_timing_edit())
        self.ed.set_ripple(True)
        self.ed.move(self.v.layers[1].id, 0.30)  # leaves 0.05s gap after [0, 0.25], source stays contiguous
        self.tl._selected_layer_id = self.v.layers[0].id
        self.assertTrue(self.ed.can_merge_selected())
        self.gui.merge_selected_timeline_segment()
        self.assertEqual(len(self.v.layers), 2)
        self.assertEqual((round(self.v.layers[0].start, 3), round(self.v.layers[0].end, 3)), (0.0, 0.75))
        # After deleting the middle piece, missing source frames prevent merging.
        self.cut()
        self.tl._selected_layer_id = self.v.layers[1].id
        with patch.object(QMessageBox, "warning", return_value=QMessageBox.Yes):
            self.gui.delete_selected_timeline_segment()
        self.tl._selected_layer_id = self.v.layers[0].id
        self.assertFalse(self.ed.can_merge_selected())

    def test_move_with_ripple_off_clamps_flush_against_neighbor_without_popup(self):
        self.cut()  # [0, .25], [.25, .75], [.75, dur]
        self.ed.set_ripple(False)
        # Create a gap by deleting middle clip [.25, .75]
        self.tl._selected_layer_id = self.v.layers[1].id
        with patch.object(QMessageBox, "warning", return_value=QMessageBox.Yes):
            self.gui.delete_selected_timeline_segment()
        # Dragging [0, .25] far right past .75 clamps flush to [.50, .75] with no dialog!
        with patch.object(QMessageBox, "information", side_effect=AssertionError("Unexpected popup")):
            self.ed.move(self.v.layers[0].id, 0.9)
        self.assertEqual((round(self.v.layers[0].start, 3), round(self.v.layers[0].end, 3)), (0.5, 0.75))
        self.assertEqual((round(self.a.layers[0].start, 3), round(self.a.layers[0].end, 3)), (0.5, 0.75))
        # Dragging [0.5, 0.75] far left past 0:00 clamps flush to [0.0, 0.25] with no dialog!
        with patch.object(QMessageBox, "information", side_effect=AssertionError("Unexpected popup")):
            self.ed.move(self.v.layers[0].id, -0.5)
        self.assertEqual((round(self.v.layers[0].start, 3), round(self.v.layers[0].end, 3)), (0.0, 0.25))

    def test_subtitle_ripple_move_pushes_downstream_cues_and_undoes(self):
        self.gui.current_segments = [
            {"start": 0.0, "end": 1.0, "text": "A"},
            {"start": 1.5, "end": 2.5, "text": "B"},
            {"start": 3.0, "end": 4.0, "text": "C"},
        ]
        self.gui.current_translated_segments = [
            {"start": 0.0, "end": 1.0, "text": "A"},
            {"start": 1.5, "end": 2.5, "text": "B"},
            {"start": 3.0, "end": 4.0, "text": "C"},
        ]
        self.gui.current_segment_models = self.gui._dict_segments_to_models(self.gui.current_segments, translated=False)
        self.gui.current_translated_segment_models = self.gui._dict_segments_to_models(self.gui.current_translated_segments, translated=True)
        self.gui.on_timeline_segment_ripple_move(0, 0.0, 1.0, 1.5, 0.5)
        self.assertEqual(
            [(round(s["start"], 3), round(s["end"], 3)) for s in self.gui.current_segments],
            [(1.0, 2.0), (2.0, 3.0), (3.5, 4.5)],
        )
        self.assertTrue(self.gui.undo_last_timeline_timing_edit())
        self.assertEqual(
            [(round(s["start"], 3), round(s["end"], 3)) for s in self.gui.current_segments],
            [(0.0, 1.0), (1.5, 2.5), (3.0, 4.0)],
        )
        self.assertTrue(self.gui.redo_last_timeline_timing_edit())
        self.assertEqual(
            [(round(s["start"], 3), round(s["end"], 3)) for s in self.gui.current_segments],
            [(1.0, 2.0), (2.0, 3.0), (3.5, 4.5)],
        )

    def test_overlay_ripple_move_persists_and_undoes(self):
        from copy import deepcopy
        from app.layers.base import LayerType
        from app.layers.text import TextLayer
        from app.layers.timeline import Track

        t1 = TextLayer(id="t1", name="T1", text="One", start=1.0, end=2.0)
        t2 = TextLayer(id="t2", name="T2", text="Two", start=2.5, end=3.5)
        track = Track(name="T1 Text", type=LayerType.TEXT, layers=[t1, t2])
        self.tl._timeline.tracks.append(track)
        before = deepcopy(track.layers)
        after = deepcopy(track.layers)
        after[0].start, after[0].end = 2.0, 3.0
        after[1].start, after[1].end = 3.0, 4.0
        self.gui.on_timeline_overlay_ripple_move(track.id, "t1", before, after)
        self.assertEqual([(l.start, l.end) for l in track.layers], [(2.0, 3.0), (3.0, 4.0)])
        self.assertTrue(self.gui.undo_last_timeline_timing_edit())
        self.assertEqual([(l.start, l.end) for l in track.layers], [(1.0, 2.0), (2.5, 3.5)])
        self.assertTrue(self.gui.redo_last_timeline_timing_edit())
        self.assertEqual([(l.start, l.end) for l in track.layers], [(2.0, 3.0), (3.0, 4.0)])

    def test_split_inside_fit_voice_warp_preserves_bar_width_and_undo_duration(self):
        warps = [{"id": "w1", "type": "slow", "time": 0.8, "media_start": 0.3,
                  "media_end": 0.8, "duration": 0.6, "speed": 0.5 / 1.1}]
        self.gui.video_time_warps = warps
        self.tl.set_video_time_warps(warps)
        expected_dur = self.dur + 0.6
        self.tl.set_duration_ms(int(round(expected_dur * 1000)))
        self.tl._selected_layer_id = self.v.layers[0].id
        self.gui._preview_layer_time = lambda _gui: 0.9
        self.assertTrue(self.ed.edit("split", {self.v.layers[0].id}))
        self.assertEqual(len(self.v.layers), 2)
        plan = self.tl._get_compiled_warp_plan()
        _, x0, w0 = self.tl._source_bar_geometry(self.v.layers[0].start, self.v.layers[0].duration, plan)
        _, x1, _ = self.tl._source_bar_geometry(self.v.layers[1].start, self.v.layers[1].duration, plan)
        # Adjacent split bars must meet cleanly in timeline coordinates with no false gap.
        self.assertGreaterEqual(x0 + w0, x1 - 1)
        # Undo restores full warped timeline duration (not shrinking back to base_dur).
        self.assertTrue(self.gui.undo_last_timeline_timing_edit())
        self.assertAlmostEqual(self.tl._duration, expected_dur, places=3)
