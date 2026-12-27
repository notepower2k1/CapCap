import array
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch


ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "app"), str(ROOT / "ui")]
from app.capcut.draft_export import DraftExporter
from app.services.source_render import edited_audio, edited_video, prepared_source, video_gaps


FFMPEG = ROOT / "bin/ffmpeg/ffmpeg.exe"
FFPROBE = ROOT / "bin/ffmpeg/ffprobe.exe"


@unittest.skipUnless(FFMPEG.is_file() and FFPROBE.is_file(), "Bundled FFmpeg required")
class SourceRenderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.directory = tempfile.TemporaryDirectory()
        cls.root = Path(cls.directory.name)
        cls.video = str(cls.root / "source.mp4")
        cls.ffmpeg("-f", "lavfi", "-i", "color=red:s=64x48:r=10:d=2",
                   "-f", "lavfi", "-i", "color=lime:s=64x48:r=10:d=2",
                   "-f", "lavfi", "-i", "sine=frequency=440:duration=4",
                   "-filter_complex", "[0:v][1:v]concat=n=2:v=1:a=0[out]", "-map", "[out]", "-map", "2:a",
                   "-metadata", "title=Source render test", "-c:v", "libx264", "-c:a", "aac", cls.video)

    @classmethod
    def tearDownClass(cls):
        cls.directory.cleanup()

    @staticmethod
    def ffmpeg(*args):
        return subprocess.run([str(FFMPEG), "-nostdin", "-v", "error", "-y", *map(str, args)],
                              check=True, capture_output=True).stdout

    def setUp(self):
        self.cache = self.root / "source_edits"
        self.plan = {
            "duration": 4.0,
            "video": [{"start": 0., "end": 1., "source_start": 2.},
                      {"start": 2., "end": 3., "source_start": 0.}],
            "audio": [{"start": 0., "end": 2., "source_start": 0.},
                      {"start": 3., "end": 4., "source_start": 3.}],
        }

    def pixel(self, path, time):
        return tuple(self.ffmpeg("-ss", time, "-i", path, "-vf", "scale=1:1", "-pix_fmt", "rgb24",
                                 "-an", "-frames:v", "1", "-f", "rawvideo", "-"))

    def amplitude(self, path, time):
        audio = self.ffmpeg("-ss", time, "-i", path, "-t", .15, "-vn", "-f", "s16le", "-")
        return max(abs(sample) for sample in array.array("h", audio))

    def test_split_only_reuses_original_and_does_not_create_cache(self):
        identity = [{"start": 0., "end": 2., "source_start": 0.}, {"start": 2., "end": 4., "source_start": 2.}]
        split = {"duration": 4., "video": identity, "audio": identity}
        unused = self.root / "split_only"
        self.assertEqual(prepared_source(self.video, split, unused), self.video)
        self.assertFalse(unused.exists())

    def test_prepared_source_keeps_v1_and_a1_on_independent_clocks(self):
        prepared = prepared_source(self.video, self.plan, self.cache)
        self.assertEqual(prepared_source(self.video, self.plan, self.cache), prepared)
        self.assertGreater(self.pixel(prepared, .25)[1], 240)
        self.assertLess(max(self.pixel(prepared, 1.25)), 8)
        self.assertGreater(self.pixel(prepared, 2.25)[0], 240)
        self.assertGreater(self.amplitude(prepared, 1.25), 2000)
        self.assertEqual(self.amplitude(prepared, 2.25), 0)
        self.assertGreater(self.amplitude(prepared, 3.25), 2000)

    def test_deleting_all_of_either_track_preserves_clock(self):
        plan = {"duration": 4., "video": [], "audio": []}
        self.assertLess(max(self.pixel(edited_video(self.video, plan, self.cache), 3.5)), 8)
        self.assertEqual(self.amplitude(edited_audio(self.video, plan, self.cache), 3.5), 0)
        self.assertEqual(video_gaps(plan, [{"type": "freeze", "time": 1, "duration": .5}]), [(0, 4.5)])

    def test_draft_keeps_native_segments_and_original_audio_gaps(self):
        draft = self.root / "draft_with_gaps"
        snapshot = {
            "source_video": self.video, "original_audio": self.video, "source_edits": self.plan,
            "timeline": {"composition": {"width": 64, "height": 48, "fps": 10}, "tracks": []},
            "video_layout": {"color": "#000000", "_background_layers": [
                {"start": 1., "end": 1.5, "background": "color", "color": "#0000ff"}]},
        }
        DraftExporter(ffmpeg=FFMPEG, ffprobe=FFPROBE).export(snapshot, draft)
        data = json.loads((draft / "draft_content.json").read_text(encoding="utf-8"))
        tracks = {track["name"]: track["segments"] for track in data["tracks"]}

        def timing(segments):
            return [(s["source_timerange"]["start"], s["target_timerange"]["start"], s["target_timerange"]["duration"])
                    for s in segments]

        self.assertEqual(timing(tracks["V1 Video"]), [(2_000_000, 0, 1_000_000), (0, 2_000_000, 1_000_000)])
        self.assertEqual(timing(tracks["A1 Original"]), [(0, 0, 2_000_000), (3_000_000, 3_000_000, 1_000_000)])
        self.assertEqual(timing(tracks["Canvas Background"]), [(0, 1_000_000, 500_000), (0, 1_500_000, 500_000), (0, 3_000_000, 1_000_000)])
        materials = {entry["id"]: entry["path"] for entry in data["materials"]["videos"]}
        self.assertGreater(self.pixel(materials[tracks["Canvas Background"][0]["material_id"]], 0)[2], 240)
        self.assertEqual(data["duration"], 4_000_000)

    def test_draft_bakes_timed_background_at_destination_of_moved_clip(self):
        draft = self.root / "draft_with_frame"
        snapshot = {
            "source_video": self.video, "source_edits": self.plan,
            "timeline": {"composition": {"width": 80, "height": 64, "fps": 10}, "tracks": []},
            "video_layout": {"custom_frame": True, "inset": 12, "video_height": 58, "color": "#000000",
                             "_background_layers": [{"start": 0., "end": .5, "color": "#0000ff"}]},
        }
        DraftExporter(ffmpeg=FFMPEG, ffprobe=FFPROBE).export(snapshot, draft)
        data = json.loads((draft / "draft_content.json").read_text(encoding="utf-8"))
        first_clip = next(track for track in data["tracks"] if track["name"] == "V1 Video")["segments"][0]
        baked = next(material["path"] for material in data["materials"]["videos"] if material["id"] == first_clip["material_id"])
        edge = self.ffmpeg("-ss", .25, "-i", baked, "-vf", "crop=2:2:0:0,scale=1:1", "-pix_fmt", "rgb24",
                           "-frames:v", "1", "-f", "rawvideo", "-")
        self.assertGreater(edge[2], 240)

    def test_draft_split_boundaries_and_other_audio_survive_source_edits(self):
        draft = self.root / "draft_with_slices"
        voice = self.root / "voice.wav"
        self.ffmpeg("-f", "lavfi", "-i", "sine=frequency=880:duration=4", voice)
        plan = {"duration": 4., "audio": [], "video": [
            {"start": 0., "end": 2., "source_start": 0.}, {"start": 2., "end": 4., "source_start": 2.},
        ]}
        snapshot = {
            "source_video": self.video, "original_audio": self.video, "source_edits": plan,
            "voice_audio": str(voice), "voice_full_track": True,
            "music": [{"path": str(voice), "start": 1., "end": 3., "track_name": "Music"}],
            "timeline": {"composition": {"width": 64, "height": 48, "fps": 10}, "tracks": []},
        }
        DraftExporter(ffmpeg=FFMPEG, ffprobe=FFPROBE).export(snapshot, draft)
        data = json.loads((draft / "draft_content.json").read_text(encoding="utf-8"))
        tracks = {track["name"]: track["segments"] for track in data["tracks"]}
        self.assertEqual([s["target_timerange"]["start"] for s in tracks["V1 Video"]], [0, 2_000_000])
        self.assertNotIn("A1 Original", tracks)
        self.assertEqual(tracks["Imported Voice"][0]["target_timerange"], {"start": 0, "duration": 4_000_000})
        self.assertEqual(tracks["Music"][0]["target_timerange"], {"start": 1_000_000, "duration": 2_000_000})

    def test_quick_preview_and_mp4_apply_source_plan_and_timed_background(self):
        from app.workflows.export_workflow import ExportWorkflow
        from ui.worker_adapters.preview_workers import QuickPreviewWorker

        common_style = {"source_edits": self.plan, "source_edits_cache": str(self.cache)}
        filters = {"video_layout": {"color": "#000000", "_background_layers": [
            {"start": 1., "end": 2., "background": "color", "color": "#0000ff"}]}}
        quick_path = self.root / "quick.mp4"
        worker = QuickPreviewWorker(self.video, str(quick_path), "subtitle", .5, 2.5,
                                    subtitle_style=common_style, video_filter_state=filters, temp_dir=str(self.root))
        results = []
        worker.finished.connect(lambda path, error: results.append((path, error)))
        worker.run()
        self.assertEqual(results, [(str(quick_path), "")])
        self.assertGreater(self.pixel(quick_path, .75)[2], 240)
        self.assertEqual(self.amplitude(quick_path, 1.75), 0)

        srt = self.root / "test.srt"
        srt.write_text("1\n00:00:03,750 --> 00:00:03,900\nTest\n", encoding="utf-8")
        mp4_path = self.root / "full.mp4"
        ExportWorkflow(str(self.root)).run(video_path=self.video, output_path=str(mp4_path), mode="subtitle",
                                           srt_path=str(srt), project_temp_dir=str(self.root), preview_only=True,
                                           subtitle_style=common_style, video_filter_state=filters)
        self.assertGreater(self.pixel(mp4_path, 1.25)[2], 240)
        self.assertGreater(self.pixel(mp4_path, 2.25)[0], 240)
        self.assertEqual(self.amplitude(mp4_path, 2.25), 0)

    def test_export_entry_point_accepts_source_edits_without_subtitles_or_dub(self):
        from ui.controllers.preview_controller import PreviewController

        output = str(self.root / "edited_without_subtitles.mp4")
        empty_srt = str(self.root / "empty_export.srt")
        gui = Mock(
            workspace_root=str(self.root), export_thread=None, sequence_controller=None,
            subtitle_presentation_controller=None, current_project_state=None, timeline=SimpleNamespace(source_tracks_edited=True),
            last_translated_srt_path="", live_preview_ass_path="", _export_cancel_button=None,
        )
        gui.video_path_edit.text.return_value = self.video
        gui.final_output_folder_edit.text.return_value = str(self.root)
        gui.get_output_mode_key.return_value = "both"
        gui.resolve_selected_audio_path.return_value = ""
        gui.get_output_fill_focus.return_value = (.5, .5)
        gui.get_project_temp_path.return_value = empty_srt
        gui.get_project_temp_dir.return_value = str(self.cache)
        gui.get_subtitle_export_style.return_value = {}
        gui.source_edits.plan.return_value = self.plan
        controller = PreviewController(gui)
        with patch.object(controller, "_effective_render_mode_without_tts", return_value="both"), \
                patch.object(controller, "_export_audio_quality", return_value="economy"), \
                patch.object(controller, "_regenerate_mixed_audio_with_current_volumes", return_value=""), \
                patch.object(controller, "_prepare_current_export_srt", return_value=""), \
                patch.object(controller, "_confirm_export_summary", return_value=("medium", False)), \
                patch("ui.controllers.preview_controller.QFileDialog.getSaveFileName", return_value=(output, "")), \
                patch("ui.controllers.preview_controller.FinalExportWorker") as worker:
            controller.export_final_video()
        worker.assert_called_once()
        self.assertEqual(worker.call_args.kwargs["mode"], "subtitle")
        self.assertEqual(worker.call_args.kwargs["srt_path"], "")
        self.assertEqual(worker.call_args.kwargs["subtitle_style"]["subtitle_presentation"], {"mode": "none"})
        self.assertEqual(worker.call_args.kwargs["subtitle_style"]["source_edits"], self.plan)

    def test_draft_split_only_with_background_layers_bakes_once(self):
        draft = self.root / "draft_split_only_bg"
        split_only_plan = {"duration": 4.0, "video": [
            {"start": 0., "end": 2., "source_start": 0.},
            {"start": 2., "end": 4., "source_start": 2.},
        ], "audio": [
            {"start": 0., "end": 4., "source_start": 0.},
        ]}
        snapshot = {
            "source_video": self.video, "source_edits": split_only_plan,
            "timeline": {"composition": {"width": 80, "height": 64, "fps": 10}, "tracks": []},
            "video_layout": {"custom_frame": True, "inset": 12, "video_height": 58, "color": "#000000",
                             "_background_layers": [{"start": 0., "end": 2., "color": "#0000ff"}]},
        }
        exporter = DraftExporter(ffmpeg=FFMPEG, ffprobe=FFPROBE)
        with patch.object(exporter, "_layout_clip", side_effect=AssertionError("Split-only V1 must not re-encode per clip")):
            exporter.export(snapshot, draft)
        self.assertIsNone(exporter._timed_source_layout)
        self.assertIsNotNone(exporter._layout_asset)
        data = json.loads((draft / "draft_content.json").read_text(encoding="utf-8"))
        v1 = next(track for track in data["tracks"] if track["name"] == "V1 Video")["segments"]
        self.assertEqual([s["target_timerange"]["start"] for s in v1], [0, 2_000_000])

    def test_audio_reader_mkv_has_no_pts_rounding_zero_dropouts(self):
        import numpy as np
        from app.media_decode import AudioReader

        src_48k = str(self.root / "sine48k.mp4")
        self.ffmpeg("-f", "lavfi", "-i", "color=black:s=64x48:r=30:d=3",
                    "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=3",
                    "-c:v", "libx264", "-c:a", "aac", src_48k)
        plan = {
            "duration": 3.0,
            "video": [{"start": 0.0, "end": 1.0, "source_start": 0.0},
                      {"start": 2.0, "end": 3.0, "source_start": 2.0}],
            "audio": [{"start": 0.0, "end": 3.0, "source_start": 0.0}],
        }
        mkv = prepared_source(src_48k, plan, self.root / "mkv_click_cache")
        reader = AudioReader(mkv, sample_rate=16000)
        try:
            pcm = np.concatenate([reader.read(i * 160, 160) for i in range(150)])
        finally:
            reader.close()
        self.assertEqual(int(np.sum(pcm[100:] == 0.0)), 0)
        self.assertLess(float(np.max(np.abs(np.diff(pcm)))), 0.05)

    def test_audio_reader_soundfile_streams_resampled_wav_continuously(self):
        import numpy as np
        import soundfile as sf
        from app.media_decode import AudioReader

        sr_in, sr_out = 44100, 48000
        dur = 2.0
        t = np.linspace(0.0, dur, int(sr_in * dur), endpoint=False, dtype=np.float32)
        sine = (0.5 * np.sin(2.0 * np.pi * 440.0 * t)).astype(np.float32)
        wav_path = str(self.root / "sine44k_stereo.wav")
        sf.write(wav_path, np.column_stack([sine, sine]), sr_in, format="WAV", subtype="PCM_16")

        with AudioReader(wav_path, sample_rate=sr_out) as reader:
            # Read 1.5s sequentially across three 500ms chunk boundaries in 10ms blocks.
            blocks = [reader.read(i * 480, 480) for i in range(150)]
            pcm = np.concatenate(blocks)
            # Backward seek and forward seek still match the expected sine wave.
            back = reader.read(4800, 480)
            fwd = reader.read(48000, 480)

        # Allow exact single-sample sine zero-crossings, but no multi-sample dropouts.
        non_zero = np.where(pcm[100:] != 0.0)[0]
        self.assertLessEqual(int(np.max(np.diff(non_zero) - 1)), 1)
        self.assertLess(float(np.max(np.abs(np.diff(pcm)))), 0.05)
        expected_back = 0.5 * np.sin(2.0 * np.pi * 440.0 * (np.arange(4800, 5280) / sr_out))
        expected_fwd = 0.5 * np.sin(2.0 * np.pi * 440.0 * (np.arange(48000, 48480) / sr_out))
        self.assertLess(float(np.max(np.abs(back - expected_back))), 0.08)
        self.assertLess(float(np.max(np.abs(fwd - expected_fwd))), 0.08)

    def test_build_mpv_edl_handles_clips_gaps_and_split_only(self):
        from app.services.source_render import build_mpv_edl

        identity = {"duration": 4.0, "video": [{"start": 0.0, "end": 4.0, "source_start": 0.0}], "audio": []}
        self.assertEqual(build_mpv_edl(self.video, identity, self.cache), "")

        sped = {"duration": 2.0, "video": [{"start": 0.0, "end": 2.0, "source_start": 0.0, "speed": 1.5}], "audio": []}
        self.assertEqual(build_mpv_edl(self.video, sped, self.cache), "")

        gapped = {
            "duration": 5.5,
            "video": [
                {"start": 0.0, "end": 1.0, "source_start": 2.0},
                {"start": 3.5, "end": 5.5, "source_start": 0.0},
            ],
            "audio": [],
        }
        edl = build_mpv_edl(self.video, gapped, self.cache)
        self.assertTrue(edl.startswith("edl://!no_chapters;"))
        self.assertIn(f"%{len(self.video.encode('utf-8'))}%{self.video},2.000000,1.000000", edl)
        self.assertIn(f"%{len(self.video.encode('utf-8'))}%{self.video},0.000000,2.000000", edl)
        # 2.5s gap is split into 1.0 + 1.0 + 0.5 chunks referencing one cached black clip.
        self.assertIn(",0,1.000000;", edl)
        self.assertIn(",0,0.500000;", edl)


if __name__ == "__main__":
    unittest.main()
