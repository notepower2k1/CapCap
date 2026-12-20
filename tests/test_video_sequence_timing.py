from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
for path in (ROOT, ROOT / "app", ROOT / "ui"):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

from app.video_sequence import KEY, active_parts, plan_timing


class VideoSequenceTimingTests(unittest.TestCase):
    def assert_timing(self, lengths, transitions, fps, starts, overlaps, total_frames):
        result = plan_timing(lengths, transitions, fps)
        self.assertIsInstance(result.starts, tuple)
        self.assertIsInstance(result.overlaps, tuple)
        self.assertEqual(result.starts, starts)
        self.assertEqual(result.overlaps, overlaps)
        self.assertEqual(result.total_frames, total_frames)

    def test_single_clip(self):
        self.assert_timing([24], [], 24, (0,), (), 24)

    def test_no_effects_keep_full_clip_lengths(self):
        self.assert_timing(
            [30, 45, 60],
            [
                {"effect": "none", "duration": 1.0},
                {"effect": "none", "duration": 2.0},
            ],
            30,
            (0, 30, 75),
            (0, 0),
            135,
        )

    def test_supported_effects_overlap_by_duration_in_frames(self):
        for effect in ("fade", "fadeblack", "fadewhite", "dissolve"):
            with self.subTest(effect=effect):
                self.assert_timing(
                    [40, 50],
                    [{"effect": effect, "duration": 0.5}],
                    20,
                    (0, 30),
                    (10,),
                    80,
                )

    def test_mixed_transitions_have_cumulative_offsets_and_total(self):
        self.assert_timing(
            [40, 50, 60, 70],
            [
                {"effect": "dissolve", "duration": 0.5},
                {"effect": "none", "duration": 0.75},
                {"effect": "fade", "duration": 0.25},
            ],
            20,
            (0, 30, 80, 135),
            (10, 0, 5),
            205,
        )

    def test_external_trailer_is_normalized_to_plain_video_part(self):
        settings = {KEY: {
            "order": ["intro", "trailer"],
            "intro": {"enabled": True, "path": "intro.mp4"},
            "trailer": {
                "enabled": True, "source": "external", "path": "trailer.mp4", "kind": "image",
                "start": .5, "end": 2, "volume": .5, "scale": "fill",
                "scenes": [{"start": 0, "end": 1}], "audio": "dub", "subtitles": True,
                "transition": {"effect": "fade", "duration": .25},
            },
        }}
        parts = active_parts(settings)
        self.assertEqual([part["role"] for part in parts], ["intro", "trailer", "main"])
        trailer = parts[1]
        self.assertEqual((trailer["source"], trailer["kind"], trailer["path"]),
                         ("external", "video", "trailer.mp4"))
        self.assertEqual((trailer["start"], trailer["end"], trailer["volume"], trailer["scale"]),
                         (.5, 2, .5, "fill"))
        self.assertEqual(trailer["transition"], {"effect": "fade", "duration": .25})
        for key in ("scenes", "audio", "subtitles"):
            self.assertNotIn(key, trailer)
        main_trailer = active_parts({KEY: {"trailer": {
            "enabled": True, "scenes": [{"start": 0, "end": .5}], "audio": "dub",
        }}})[0]
        self.assertNotIn("source", main_trailer)
        self.assertEqual(main_trailer["audio"], "dub")
        self.assertEqual(main_trailer["scenes"], [{"start": 0, "end": .5}])

    def test_timing_for_parts_handles_images_trims_inner_transitions_fit_voice_and_external(self):
        from fractions import Fraction
        from app.services.video_sequence_render import timing_for_parts
        fps = Fraction(24)
        main_info = ({"avg_frame_rate": "24/1"}, 10.0, True)
        probes = {
            "/intro.mp4": ({"avg_frame_rate": "24/1"}, 2.0, True),
            "/outro.mp4": ({"avg_frame_rate": "24/1"}, 2.0, True),
            "/external.mp4": ({"avg_frame_rate": "24/1"}, 2.0, True),
        }
        parts = [
            dict(role="cover", kind="image", duration=.5, transition=dict(effect="fade", duration=.2)),
            dict(role="intro", path="/intro.mp4", start=.25, end=0),
            dict(role="outro", path="/outro.mp4", start=0, end=.5),
        ]
        timing = timing_for_parts(parts, "/main.mp4", main_info, fps, probes)
        self.assertEqual(timing.overlaps, (5, 0))
        self.assertEqual(timing.total_frames, 61)
        self.assertEqual(timing_for_parts([parts[0]], "/main.mp4", main_info, fps, probes).total_frames, 12)
        warps = [dict(type="slow", media_start=0, media_end=.5, duration=.5)]
        external = dict(role="trailer", source="external", path="/external.mp4", kind="video",
                        start=.2, end=.7, scenes=[dict(start=0, end=9)], audio="dub", subtitles=True)
        self.assertEqual(timing_for_parts([external], "/main.mp4", main_info, fps, probes, warps).total_frames, 12)
        trailer = dict(role="trailer", source="main", scenes=[
            dict(start=0, end=.5, transition=dict(effect="fade", duration=.25)),
            dict(start=1, end=1.5),
        ])
        self.assertEqual(timing_for_parts([trailer], "/main.mp4", main_info, fps, probes).total_frames, 18)
        self.assertEqual(
            timing_for_parts([dict(trailer, audio="dub")], "/main.mp4", main_info, fps, probes, warps).total_frames,
            30,
        )

    def test_very_short_middle_clip_retains_at_least_one_frame_outside_overlaps(self):
        fps = 10
        transitions = [
            {"effect": "fade", "duration": 2.0},
            {"effect": "dissolve", "duration": 2.0},
        ]
        for middle_length in (1, 2, 10, 25):
            with self.subTest(middle_length=middle_length):
                lengths = [20, middle_length, 20]
                result = plan_timing(lengths, transitions, fps)

                self.assertIsInstance(result.starts, tuple)
                self.assertIsInstance(result.overlaps, tuple)
                self.assertEqual(len(result.starts), 3)
                self.assertEqual(len(result.overlaps), 2)
                self.assertTrue(all(isinstance(value, int) for value in result.starts))
                self.assertTrue(all(isinstance(value, int) for value in result.overlaps))
                self.assertTrue(all(value >= 0 for value in result.overlaps))

                first, second = result.overlaps
                exposed_middle = middle_length - first - second
                self.assertGreaterEqual(exposed_middle, 1)
                self.assertEqual(
                    result.starts,
                    (0, 20 - first, 20 - first + middle_length - second),
                )
                self.assertEqual(result.total_frames, sum(lengths) - first - second)


if __name__ == "__main__":
    unittest.main()
