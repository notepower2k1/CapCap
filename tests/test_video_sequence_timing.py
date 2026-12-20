from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.video_sequence import plan_timing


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
