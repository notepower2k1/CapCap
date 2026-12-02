"""Advisory checks must be deterministic, read-only and independent of AI/export."""
from copy import deepcopy
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app.services.result_review import evaluate, fingerprint
from app.voice_timing_status import voice_timing_status


class ResultReviewTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        video = self.root / "source.mp4"
        video.write_bytes(b"source")
        self.snapshot = dict(root=str(self.root), video=str(video), duration=10., canvas=[320, 180],
            primary=[dict(start=0., end=2., text="Hello")], secondary=[], primary_visible=True,
            secondary_visible=False, tts_enabled=False, layers=[], styles={}, bounds={}, fonts=["Arial"],
            limits=dict(min_free_bytes=0))

    def codes(self, snapshot=None):
        return [issue["code"] for issue in evaluate(snapshot or self.snapshot)["issues"]]

    def test_bilingual_tracks_do_not_overlap_each_other_and_hidden_track_is_ignored(self):
        self.snapshot.update(secondary=deepcopy(self.snapshot["primary"]), secondary_visible=True)
        self.assertNotIn("overlap", self.codes())
        self.snapshot["primary"].append(dict(start=1., end=3., text="Other"))
        self.assertEqual(self.codes().count("overlap"), 1)
        self.snapshot.update(secondary=[], secondary_visible=False)
        self.assertNotIn("empty_track", self.codes())
        self.snapshot.update(primary=[], primary_visible=False)
        self.assertEqual(self.codes(), [])

    def test_timing_readability_and_empty_text_are_explained_without_mutating_rows(self):
        self.snapshot["primary"] = [dict(start=0., end=.2, text="A"*100),
            dict(start=float("nan"), end=1., text="Invalid"), dict(start=8., end=12., text=""),
            dict(start=4., end=3., text="Backwards")]
        signature = fingerprint(self.snapshot)
        result = evaluate(self.snapshot)
        for code in ("short_cue", "read_speed", "invalid_timing", "past_end", "empty_text"):
            self.assertIn(code, [row["code"] for row in result["issues"]])
        self.assertEqual(fingerprint(self.snapshot), signature)
        self.assertNotIn("can_export", result)
        self.assertNotIn("blocked", result)
        self.assertTrue(all(row["detail"] for row in result["issues"]))

    def test_skipped_voice_ignores_missing_and_stale_cue_audio(self):
        self.snapshot["primary"][0].update(_tts_dirty=True, _wav_path="missing.wav", voice_speed=2., _audio_end=5.)
        self.assertEqual(self.codes(), [])
        self.snapshot["tts_enabled"] = True
        for code in ("stale_voice", "fast_voice", "voice_overflow", "missing_file"):
            self.assertIn(code, self.codes())
        self.snapshot["voice_timeline_priority"] = True
        self.assertNotIn("voice_overflow", self.codes())

    def test_timeline_status_overrides_row_audio_cache_and_optional_speaker_analysis(self):
        self.snapshot.update(tts_enabled=True, voice_file=str(self.root / "source.mp4"), speaker_voices=False)
        self.snapshot["primary"][0].update(end=1., tts_group_end=3., _audio_end=9.)
        self.snapshot["voice_status"] = {"0": voice_timing_status(end=3., audio_end=2.)}
        self.assertEqual(self.codes(), [])
        self.snapshot["speaker_voices"] = True
        self.assertIn("unassigned_speaker", self.codes())

    def test_readability_escalates_only_when_well_above_suggested_speed(self):
        for chars, level in ((25, "suggestion"), (40, "attention")):
            self.snapshot["primary"] = [dict(start=0., end=1., text="A"*chars)]
            issue = next(issue for issue in evaluate(self.snapshot)["issues"] if issue["code"] == "read_speed")
            self.assertEqual(issue["severity"], level)

    def test_voice_overflow_matches_timeline_threshold_fitted_state_and_sync_mode(self):
        self.snapshot.update(tts_enabled=True, voice_file=str(self.root / "source.mp4"))
        row = self.snapshot["primary"][0]
        row.update(end=2., _audio_end=2.07)
        self.assertIn("voice_overflow", self.codes())
        row["extended_duration"] = .5
        self.assertNotIn("voice_overflow", self.codes())
        row["extended_duration"] = 0.
        self.snapshot["voice_sync_mode"] = "Timeline Priority"
        self.assertNotIn("voice_overflow", self.codes())

    def test_grouping_preserves_all_findings_and_orders_attention_before_suggestions(self):
        self.snapshot.update(tts_enabled=True, voice_file=str(self.root / "source.mp4"))
        self.snapshot["primary"] = [dict(start=0., end=.2, text="Hello", _audio_end=.3),
                                    dict(start=2., end=3., text="", _audio_end=4., _tts_dirty=True)]
        self.snapshot["secondary"] = [dict(start=2., end=3., text="")]
        self.snapshot["secondary_visible"] = True
        report = evaluate(self.snapshot)
        self.assertEqual(len(report["items"]), 3)
        self.assertEqual(sum(len(item["findings"]) for item in report["items"]), len(report["issues"]))
        self.assertEqual(report["items"][0]["severity"], "attention")
        self.assertEqual(report["items"][-1]["severity"], "suggestion")
        self.assertEqual(report["severity_counts"], dict(attention=2, suggestion=1))
        main = next(item for item in report["items"] if item["target"].get("index") == 1)
        self.assertEqual(set(main["categories"]), {"subtitles", "voice"})

    def test_voice_collision_and_past_end_escalate_but_do_not_hide_overflow(self):
        self.snapshot.update(tts_enabled=True, voice_file=str(self.root / "source.mp4"))
        self.snapshot["primary"] = [dict(start=0., end=1., text="First", _audio_end=3.),
                                    dict(start=2., end=3., text="Next", _audio_end=11.)]
        report = evaluate(self.snapshot)
        codes = {issue["code"]: issue for issue in report["issues"]}
        self.assertEqual(codes["voice_overlap"]["params"]["cue"], 2)
        self.assertEqual(codes["voice_overlap"]["severity"], "attention")
        self.assertEqual(codes["voice_past_end"]["severity"], "attention")
        self.assertEqual(codes["voice_overflow"]["severity"], "suggestion")
        self.snapshot["primary"][1]["start"] = 4.
        self.assertNotIn("voice_overlap", self.codes())
        self.assertIn("voice_overflow", self.codes())

    def test_fitted_and_timeline_priority_audio_do_not_report_the_old_raw_tail(self):
        self.snapshot.update(tts_enabled=True, voice_file=str(self.root / "source.mp4"))
        self.snapshot["primary"] = [dict(start=0., end=1., text="First", _audio_end=12., extended_duration=.5),
                                    dict(start=2., end=3., text="Next", _audio_end=3.)]
        self.assertNotIn("voice_overlap", self.codes())
        self.assertNotIn("voice_past_end", self.codes())
        self.snapshot["primary"][0]["extended_duration"] = 0.
        self.snapshot["voice_sync_mode"] = "Timeline Priority"
        self.assertNotIn("voice_overlap", self.codes())
        self.assertNotIn("voice_past_end", self.codes())

    def test_split_subtitles_in_same_voice_group_do_not_collide_with_themselves(self):
        self.snapshot.update(tts_enabled=True, voice_file=str(self.root / "source.mp4"))
        self.snapshot["primary"] = [dict(start=0., end=1., text="First", _audio_end=3., tts_group_id="same"),
                                    dict(start=1., end=2., text="Second", _audio_end=3., tts_group_id="same"),
                                    dict(start=4., end=5., text="Other", _audio_end=5., tts_group_id="other")]
        self.assertNotIn("voice_overlap", self.codes())

    def test_text_length_uses_font_and_canvas_metrics_instead_of_character_count(self):
        sys.path.insert(0, str(ROOT / "app"))
        from video_processor import measure_subtitle_layout
        self.snapshot.update(canvas=[1920, 1080], render_styles={"primary": dict(
            font_name="Montserrat", font_size=30, font_scale=1., bold=False)})
        self.snapshot["primary"][0].update(end=10., text="A readable subtitle with more than fifty-two characters that fits the frame.")
        def layout_codes():
            return {issue["code"] for issue in evaluate(self.snapshot, measure_layout=measure_subtitle_layout)["issues"]}
        self.assertNotIn("long_text", layout_codes())
        self.snapshot["canvas"] = [320, 180]
        self.snapshot["render_styles"]["primary"]["font_size"] = 60
        self.assertIn("long_text", layout_codes())
        self.snapshot["render_styles"]["primary"]["single_line"] = True
        codes = layout_codes()
        self.assertIn("text_overflow", codes)
        self.assertNotIn("long_text", codes)

    def test_external_voice_audio_is_checked_without_requesting_per_cue_tts(self):
        self.snapshot.update(external_voice_enabled=True, voice_file="missing.wav", tts_enabled=False)
        self.snapshot["primary"][0].update(_tts_dirty=True)
        self.assertEqual(self.codes(), ["missing_file"])

    def test_canvas_bounds_include_letterbox_and_media_files_are_deduplicated(self):
        self.snapshot["layers"] = [dict(id="text", type="text", text="Title", font_name="Arial", start=0., end=10.),
            dict(id="mask", type="mask", start=0., end=10.)]
        self.snapshot["bounds"] = dict(text=[0, 170, 50, 9], mask=[500, 0, 50, 50])
        result = evaluate(self.snapshot)
        outside = [issue for issue in result["issues"] if issue["code"] == "off_canvas"]
        self.assertEqual([issue["target"]["id"] for issue in outside], ["mask"])
        self.snapshot.update(tts_enabled=True, voice_file="missing.wav")
        self.snapshot["primary"][0]["_wav_path"] = "missing.wav"
        self.assertEqual(self.codes().count("missing_file"), 1)

    def test_assessment_can_be_canceled_and_progress_finishes(self):
        with self.assertRaises(InterruptedError):
            evaluate(self.snapshot, canceled=lambda: True)
        progress = []
        evaluate(self.snapshot, progress=lambda *args: progress.append(args))
        self.assertEqual(progress[-1], ("resources", 1, 1))
        self.assertEqual({step[0] for step in progress}, {"subtitles", "voice", "layers", "resources"})
        self.assertEqual(sorted(path.name for path in self.root.iterdir()), ["source.mp4"])
