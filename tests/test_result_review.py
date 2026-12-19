"""Advisory checks must be deterministic, read-only and independent of AI/export."""
import json
from copy import deepcopy
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
for directory in (ROOT, ROOT / "app"):
    if str(directory) not in sys.path:
        sys.path.insert(0, str(directory))
from app.services.result_review import (
    ATTENTION_CODES,
    VERSION,
    _find_missed_speech_gaps,
    _load_or_detect_vad_segments,
    evaluate,
    fingerprint,
)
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

    def test_readability_counts_spaces_tightens_thresholds_and_skips_short_cues(self):
        short_text = "Đi thôi nào!"
        self.assertEqual(len(" ".join(short_text.split())), 12)
        self.snapshot["primary"] = [dict(start=0., end=0.4, text=short_text)]
        issues = evaluate(self.snapshot)["issues"]
        codes = [issue["code"] for issue in issues]
        self.assertNotIn("read_speed", codes)
        self.assertIn("short_cue", codes)

        suggestion_text = "word " * 4 + "abcde"
        self.assertEqual(len(" ".join(suggestion_text.split())), 25)
        self.snapshot["primary"] = [dict(start=0., end=1.0, text=suggestion_text)]
        issue = next(issue for issue in evaluate(self.snapshot)["issues"] if issue["code"] == "read_speed")
        self.assertEqual(issue["severity"], "suggestion")
        self.assertAlmostEqual(issue["params"]["speed"], 25.0)

        attention_text = "word " * 5 + "abcde"
        self.assertEqual(len(" ".join(attention_text.split())), 30)
        self.snapshot["primary"] = [dict(start=0., end=1.0, text=attention_text)]
        issue = next(issue for issue in evaluate(self.snapshot)["issues"] if issue["code"] == "read_speed")
        self.assertEqual(issue["severity"], "attention")
        self.assertAlmostEqual(issue["params"]["speed"], 30.0)

        self.snapshot.update(language="zh-Hans", target_language="vi")
        cjk_short = "你好世界啊们"
        self.assertEqual(len(cjk_short), 6)
        self.snapshot["primary"] = [dict(start=0., end=0.1, text=cjk_short)]
        self.assertNotIn("read_speed", [issue["code"] for issue in evaluate(self.snapshot)["issues"]])

        for chars, level in ((14, "suggestion"), (18, "attention")):
            with self.subTest(cjk_chars=chars, expected=level):
                text = "你好" * (chars // 2)
                self.assertEqual(len(text), chars)
                self.snapshot["primary"] = [dict(start=0., end=1.0, text=text)]
                issue = next(issue for issue in evaluate(self.snapshot)["issues"] if issue["code"] == "read_speed")
                self.assertEqual(issue["severity"], level)
                self.assertAlmostEqual(issue["params"]["speed"], float(chars))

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

    def test_missing_whole_translation_reports_single_attention_item_on_transcript(self):
        self.snapshot.update(
            transcript=[
                dict(start=0., end=2., text="First source cue"),
                dict(start=2., end=4., text="Second source cue"),
            ],
            primary=[
                dict(start=0., end=2., text="First source cue"),
                dict(start=2., end=4., text="Second source cue"),
            ],
            has_translation=False,
            translation_expected=True,
            source_language="en",
            target_language="vi",
        )
        issues = evaluate(self.snapshot)["issues"]
        translation_issues = [i for i in issues if i["code"].startswith("missing_translation") or i["code"] in {"empty_translation", "possible_untranslated"}]
        self.assertEqual(len(translation_issues), 1)
        issue = translation_issues[0]
        self.assertEqual(issue["code"], "missing_translation_track")
        self.assertEqual(issue["severity"], "attention")
        self.assertEqual(issue["target"]["kind"], "transcript")
        self.assertEqual(issue["params"]["count"], 2)

    def test_missing_individual_cue_and_empty_translation_report_attention_with_excerpt(self):
        self.snapshot.update(
            transcript=[
                dict(start=0., end=2., text="First spoken sentence"),
                dict(start=3., end=5., text="Missing second sentence"),
                dict(start=6., end=8., text="Third spoken sentence"),
            ],
            primary=[
                dict(start=0., end=2., text="Câu đầu tiên"),
                dict(start=6., end=8., text="   "),
            ],
            has_translation=True,
            translation_expected=True,
            source_language="en",
            target_language="vi",
        )
        issues = evaluate(self.snapshot)["issues"]
        missing = [i for i in issues if i["code"] == "missing_translation"]
        empty = [i for i in issues if i["code"] == "empty_translation"]
        self.assertEqual(len(missing), 1)
        self.assertEqual(missing[0]["severity"], "attention")
        self.assertEqual(missing[0]["target"]["kind"], "transcript")
        self.assertEqual(missing[0]["params"]["excerpt"], "Missing second sentence")
        self.assertEqual(len(empty), 1)
        self.assertEqual(empty[0]["severity"], "attention")
        self.assertEqual(empty[0]["target"]["kind"], "primary")
        self.assertEqual(empty[0]["params"]["excerpt"], "Third spoken sentence")

    def test_untranslated_english_and_cjk_left_in_translation_are_flagged_as_suggestions(self):
        # Untranslated English sentence left in vi translation
        self.snapshot.update(
            transcript=[dict(start=0., end=4., text="This sentence was never translated into Vietnamese.")],
            primary=[dict(start=0., end=4., text="This sentence was never translated into Vietnamese.")],
            has_translation=True,
            translation_expected=True,
            source_language="en",
            target_language="vi",
        )
        issues = [i for i in evaluate(self.snapshot)["issues"] if i["code"] == "possible_untranslated"]
        self.assertEqual(len(issues), 1)
        self.assertEqual(issues[0]["severity"], "suggestion")

        # Full CJK and partial CJK left in vi / en translations
        for src_lang, tgt_lang, src_text, tgt_text in (
            ("zh", "vi", "今天天气非常好我们去公园吧", "今天天气非常好我们去公园吧"),
            ("zh", "vi", "今天天气非常好", "Hôm nay 天气非常 tốt"),
            ("zh", "en", "今天天气非常好", "Today 天气非常 good"),
        ):
            with self.subTest(src_lang=src_lang, tgt_lang=tgt_lang, tgt_text=tgt_text):
                self.snapshot.update(
                    transcript=[dict(start=0., end=4., text=src_text)],
                    primary=[dict(start=0., end=4., text=tgt_text)],
                    has_translation=True,
                    translation_expected=True,
                    source_language=src_lang,
                    target_language=tgt_lang,
                )
                found = [i for i in evaluate(self.snapshot)["issues"] if i["code"] == "possible_untranslated"]
                self.assertEqual(len(found), 1)
                self.assertEqual(found[0]["severity"], "suggestion")

    def test_proper_nouns_numbers_markers_and_tech_terms_are_not_flagged_untranslated(self):
        kept_terms = [
            "iPhone 16 Pro Max",
            "New York City",
            "123,456 USD",
            "OK",
            "Python FastAPI Docker Kubernetes",
            "[music]",
        ]
        for text in kept_terms:
            with self.subTest(text=text):
                self.snapshot.update(
                    transcript=[dict(start=0., end=4., text=text)],
                    primary=[dict(start=0., end=4., text=text)],
                    has_translation=True,
                    translation_expected=True,
                    source_language="en",
                    target_language="vi",
                )
                self.assertNotIn("possible_untranslated", self.codes())

    def test_untranslated_placeholder_and_mode_or_same_language_guards(self):
        self.snapshot.update(
            transcript=[dict(start=0., end=3., text="Hello world")],
            primary=[dict(start=0., end=3., text="[UNTRANSLATED] hello")],
            has_translation=True,
            translation_expected=True,
            source_language="en",
            target_language="vi",
        )
        flagged = [i for i in evaluate(self.snapshot)["issues"] if i["code"] == "possible_untranslated"]
        self.assertEqual(len(flagged), 1)
        self.assertEqual(flagged[0]["severity"], "suggestion")

        # Original-subtitle mode (translation_expected=False) -> not flagged
        self.snapshot.update(
            transcript=[dict(start=0., end=4., text="This sentence was never translated into Vietnamese.")],
            primary=[dict(start=0., end=4., text="This sentence was never translated into Vietnamese.")],
            has_translation=False,
            translation_expected=False,
            source_language="en",
            target_language="vi",
        )
        self.assertEqual(
            [c for c in self.codes() if c in {"missing_translation_track", "missing_translation", "empty_translation", "possible_untranslated"}],
            [],
        )

        # Same source and target language -> not flagged
        self.snapshot.update(
            has_translation=True,
            translation_expected=True,
            source_language="en",
            target_language="en",
        )
        self.assertNotIn("possible_untranslated", self.codes())

    def test_single_line_split_cues_overlapping_one_transcript_cue_are_not_missing(self):
        self.snapshot.update(
            transcript=[dict(start=0., end=4., text="This is a long sentence that gets split.")],
            primary=[
                dict(start=0., end=2., text="Đây là một câu dài"),
                dict(start=2., end=4., text="đã được tách ra."),
            ],
            has_translation=True,
            translation_expected=True,
            source_language="en",
            target_language="vi",
        )
        codes = set(self.codes())
        self.assertFalse(codes & {"missing_translation_track", "missing_translation", "empty_translation", "possible_untranslated"})

    def test_find_missed_speech_gaps_merges_subtracts_and_filters_short_gaps(self):
        vad = [
            {"start": 1.0, "end": 2.0},
            (2.3, 3.5),          # gap 0.3s <= 0.40s -> merged with (1.0, 2.0) to (1.0, 3.5)
            {"start": 5.0, "end": 7.5},
            (9.0, 10.0),         # 1.0s < 1.20s -> ignored
        ]
        transcript = [
            {"start": 1.2, "end": 3.2},  # padded to (0.85, 3.55) -> fully covers (1.0, 3.5)
        ]
        gaps = _find_missed_speech_gaps(vad, transcript)
        self.assertEqual(gaps, [(5.0, 7.5)])

        # Capped by max_gaps
        many_vad = [(float(i * 5), float(i * 5 + 2)) for i in range(60)]
        self.assertEqual(len(_find_missed_speech_gaps(many_vad, transcript, max_gaps=50)), 50)

    def test_evaluate_flags_uncovered_vad_speech_as_suggestion_and_ignores_short_or_covered(self):
        self.assertEqual(VERSION, 5)
        self.assertNotIn("missed_speech", ATTENTION_CODES)
        self.snapshot.update(
            duration=20.0,
            transcript=[dict(start=0.0, end=2.0, text="Hello")],
            primary=[dict(start=0.0, end=2.0, text="Hello")],
            has_translation=True,
            translation_expected=False,
            vad_speech_segments=[
                {"start": 0.1, "end": 1.9},    # covered by transcript
                {"start": 4.0, "end": 4.9},    # 0.9s < 1.20s -> ignored
                {"start": 10.0, "end": 12.0},  # 2.0s >= 1.20s -> flagged
            ],
        )
        issues = [i for i in evaluate(self.snapshot)["issues"] if i["code"] == "missed_speech"]
        self.assertEqual(len(issues), 1)
        issue = issues[0]
        self.assertEqual(issue["category"], "subtitles")
        self.assertEqual(issue["severity"], "suggestion")
        self.assertEqual(issue["target"], {"kind": "missed_speech", "start": 10.0, "end": 12.0})
        self.assertEqual(issue["params"]["start"], "00:10")
        self.assertEqual(issue["params"]["end"], "00:12")
        self.assertAlmostEqual(issue["params"]["seconds"], 2.0, places=3)

    def test_load_or_detect_vad_segments_uses_cache_and_skips_detector_on_hit(self):
        import numpy as np
        import soundfile as sf

        audio_path = self.root / "audio_16k.wav"
        sf.write(str(audio_path), np.zeros(16000, dtype="float32"), 16000)
        expected = [{"start": 0.2, "end": 0.8}]

        with patch("app.vad_processor.get_speech_segments", return_value=expected) as detect:
            first = _load_or_detect_vad_segments(self.root, str(audio_path))
            self.assertEqual(first, expected)
            self.assertEqual(detect.call_count, 1)

            cache_file = self.root / "analysis" / "vad_speech_cache.json"
            self.assertTrue(cache_file.is_file())
            cached_payload = json.loads(cache_file.read_text(encoding="utf-8"))
            self.assertEqual(cached_payload["version"], 1)
            self.assertEqual(cached_payload["segments"], expected)

            second = _load_or_detect_vad_segments(self.root, str(audio_path))
            self.assertEqual(second, expected)
            self.assertEqual(detect.call_count, 1)

            # Changing source audio invalidates cache
            sf.write(str(audio_path), np.zeros(32000, dtype="float32"), 16000)
            third = _load_or_detect_vad_segments(self.root, str(audio_path))
            self.assertEqual(third, expected)
            self.assertEqual(detect.call_count, 2)

        # Missing or non-16kHz audio gracefully returns []
        self.assertEqual(_load_or_detect_vad_segments(self.root, str(self.root / "missing.wav")), [])
        bad_sr = self.root / "audio_44k.wav"
        sf.write(str(bad_sr), np.zeros(4410, dtype="float32"), 44100)
        self.assertEqual(_load_or_detect_vad_segments(self.root, str(bad_sr)), [])
