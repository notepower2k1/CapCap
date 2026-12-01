"""Advisory checks must be deterministic, read-only and independent of AI/export."""
from copy import deepcopy
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app.services.result_review import evaluate, fingerprint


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
        for code in ("short_cue", "read_speed", "long_text", "invalid_timing", "past_end", "empty_text"):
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

    def test_voice_groups_and_optional_speaker_analysis_do_not_produce_false_warnings(self):
        self.snapshot.update(tts_enabled=True, voice_file=str(self.root / "source.mp4"), speaker_voices=False)
        self.snapshot["primary"][0].update(end=1., tts_group_end=3., _audio_end=2.)
        self.assertEqual(self.codes(), [])
        self.snapshot["speaker_voices"] = True
        self.assertIn("unassigned_speaker", self.codes())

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
