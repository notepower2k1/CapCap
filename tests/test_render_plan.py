"""Focused tests for canonical V1/A1 render plan, mapping, and non-unit speed."""
import math
import unittest

from app.layers.audio import AudioLayer
from app.layers.base import LayerType
from app.layers.timeline import Track
from app.layers.video import VideoLayer
from app.services import render_plan as rp
from app.services import source_edits as se
from app.services import source_render as sr


def _tracks(v_layers, a_layers, *, extra_tracks=()):
    return [
        Track(name="V1 Video", type=LayerType.VIDEO, layers=list(v_layers)),
        Track(name="A1 Audio", type=LayerType.AUDIO, layers=list(a_layers)),
        *extra_tracks,
    ]


def _v(start, end, source_start=0.0, *, speed=1.0, meta_source=None, locked=False, clip_id=None):
    meta = {} if meta_source is None else {"source_start": meta_source}
    kwargs = dict(name="V1", start=start, end=end, source_start=source_start, speed=speed, metadata=meta, locked=locked)
    if clip_id is not None:
        kwargs["id"] = clip_id
    return VideoLayer(**kwargs)


def _a(start, end, source_start=0.0, *, speed=1.0, meta_source=None, locked=False, clip_id=None):
    meta = {} if meta_source is None else {"source_start": meta_source}
    kwargs = dict(name="A1", start=start, end=end, source_start=source_start, speed=speed, metadata=meta, locked=locked)
    if clip_id is not None:
        kwargs["id"] = clip_id
    return AudioLayer(**kwargs)


class RenderPlanPublicApiTests(unittest.TestCase):
    def test_public_reexports_share_canonical_definitions(self):
        self.assertIs(se.SOURCE_TRACKS, rp.SOURCE_TRACKS)
        self.assertEqual(se.EPS, rp.EDIT_EPS)
        self.assertIs(se.render_plan, rp.render_plan)
        self.assertIs(sr.SourcePart, rp.SourcePart)
        self.assertIs(sr.source_parts, rp.source_parts)
        self.assertIs(sr._edited_parts, rp.edited_parts)
        self.assertIs(sr.has_source_edits, rp.has_source_edits)
        self.assertIs(sr.warped_source_parts, rp.warped_source_parts)
        self.assertIs(sr.video_gaps, rp.video_gaps)


class RenderPlanWireFormatTests(unittest.TestCase):
    def test_identity_and_split_only_return_empty_dict_and_omit_unit_speed(self):
        tracks = _tracks([_v(0.0, 4.0, 0.0)], [_a(0.0, 4.0, 0.0)])
        self.assertEqual(rp.render_plan(tracks, 4.0), {})
        self.assertEqual(rp.render_plan(tracks, 4.0, keep_splits=True), {})

        split_tracks = _tracks(
            [_v(0.0, 1.5, 0.0), _v(1.5, 4.0, 1.5)],
            [_a(0.0, 2.0, 0.0), _a(2.0, 4.0, 2.0)],
        )
        self.assertEqual(rp.render_plan(split_tracks, 4.0), {})
        kept = rp.render_plan(split_tracks, 4.0, keep_splits=True)
        self.assertEqual(kept, {
            "duration": 4.0,
            "video": [
                {"start": 0.0, "end": 1.5, "source_start": 0.0},
                {"start": 1.5, "end": 4.0, "source_start": 1.5},
            ],
            "audio": [
                {"start": 0.0, "end": 2.0, "source_start": 0.0},
                {"start": 2.0, "end": 4.0, "source_start": 2.0},
            ],
        })
        self.assertNotIn("speed", kept["video"][0])
        self.assertEqual(rp.edited_parts(kept, "video"), [])
        self.assertFalse(rp.has_source_edits(kept, "video"))
        self.assertEqual(rp.edited_parts(kept, "audio"), [])
        self.assertFalse(rp.has_source_edits(kept, "audio"))

    def test_missing_vs_empty_tracks_preserved(self):
        only_video = [Track(name="V1 Video", type=LayerType.VIDEO, layers=[_v(1.0, 3.0, 0.0)])]
        self.assertEqual(rp.render_plan(only_video, 4.0), {})

        empty_audio = _tracks([_v(0.0, 4.0, 0.0)], [])
        plan = rp.render_plan(empty_audio, 4.0)
        self.assertEqual(plan, {
            "duration": 4.0,
            "video": [{"start": 0.0, "end": 4.0, "source_start": 0.0}],
            "audio": [],
        })

        # Missing track -> full identity source, no gaps, not edited.
        partial = {"duration": 4.0}
        self.assertEqual(rp.source_parts(partial, "video"), [rp.SourcePart(0.0, 4.0, 0.0, 1.0)])
        self.assertEqual(rp.edited_parts(partial, "video"), [])
        self.assertFalse(rp.has_source_edits(partial, "video"))
        self.assertEqual(rp.video_gaps(partial), [])

        # Empty track -> full gap, edited.
        empty = {"duration": 4.0, "video": [], "audio": []}
        self.assertEqual(rp.source_parts(empty, "video"), [rp.SourcePart(0.0, 4.0, None, 1.0)])
        self.assertTrue(rp.has_source_edits(empty, "video"))
        self.assertEqual(rp.video_gaps(empty), [(0.0, 4.0)])

        self.assertFalse(rp.has_source_edits({}, "video"))
        self.assertFalse(rp.has_source_edits(None, "video"))
        self.assertEqual(rp.video_gaps(None), [])

    def test_non_source_tracks_ignored_and_extended_duration_kept(self):
        other = Track(name="T1 Text", type=LayerType.TEXT, layers=[_v(0.0, 99.0, 0.0)])
        tracks = _tracks([_v(1.0, 5.0, 0.0)], [_a(0.0, 4.0, 0.0)], extra_tracks=[other])
        plan = rp.render_plan(tracks, 4.0)
        self.assertEqual(plan["duration"], 5.0)
        self.assertEqual(set(plan.keys()), {"duration", "video", "audio"})

    def test_negative_start_is_rejected_by_render_plan(self):
        tracks = _tracks([_v(-0.5, 4.0, 0.0)], [_a(0.0, 4.0, 0.0)])
        with self.assertRaises(ValueError):
            rp.render_plan(tracks, 4.0)

    def test_render_plan_rejects_inverted_clip_range(self):
        tracks = _tracks([_v(2.0, 1.0, 0.0)], [_a(0.0, 4.0, 0.0)])
        with self.assertRaises(ValueError):
            rp.render_plan(tracks, 4.0)

    def test_metadata_source_start_overrides_attribute(self):
        tracks = _tracks([_v(0.0, 4.0, 0.0, meta_source=1.25)], [_a(0.0, 4.0, 0.0)])
        plan = rp.render_plan(tracks, 4.0)
        self.assertEqual(plan["video"][0]["source_start"], 1.25)


class SourcePartsAndWarpTests(unittest.TestCase):
    def test_gaps_overlap_clipping_and_speed_merge_rules(self):
        plan = {
            "duration": 6.0,
            "video": [
                {"start": 0.5, "end": 2.0, "source_start": 1.0, "speed": 2.0},
                # Overlapping clip starts at 1.5; clipped to 2.0 with source 4.0 + 0.5 * 2.0 = 5.0 (not contiguous with 1.0 + 1.5*2=4.0).
                {"start": 1.5, "end": 3.0, "source_start": 4.0, "speed": 2.0},
                # Contiguous with previous at speed=2.0 (end=3.0, source=5.0 + 1.0*2.0 = 7.0).
                {"start": 3.0, "end": 4.0, "source_start": 7.0, "speed": 2.0},
                # Different speed must not merge even when source time matches (7.0 + 1.0*2.0 = 9.0).
                {"start": 4.0, "end": 5.0, "source_start": 9.0, "speed": 0.5},
            ],
        }
        merged = rp.source_parts(plan, "video", merge=True)
        self.assertEqual(merged, [
            rp.SourcePart(0.0, 0.5, None, 1.0),
            rp.SourcePart(0.5, 2.0, 1.0, 2.0),
            rp.SourcePart(2.0, 4.0, 5.0, 2.0),
            rp.SourcePart(4.0, 5.0, 9.0, 0.5),
            rp.SourcePart(5.0, 6.0, None, 1.0),
        ])
        unmerged = rp.source_parts(plan, "video", merge=False)
        self.assertEqual(len(unmerged), 6)
        self.assertEqual(unmerged[2], rp.SourcePart(2.0, 3.0, 5.0, 2.0))
        self.assertEqual(unmerged[3], rp.SourcePart(3.0, 4.0, 7.0, 2.0))

    def test_identity_with_explicit_unit_speed_is_noop(self):
        plan = {"duration": 4.0, "video": [{"start": 0.0, "end": 4.0, "source_start": 0.0, "speed": 1.0}]}
        self.assertEqual(rp.edited_parts(plan, "video"), [])
        self.assertFalse(rp.has_source_edits(plan, "video"))

        near_unit = {"duration": 4.0, "video": [{"start": 0.0, "end": 4.0, "source_start": 0.0, "speed": 1.0 + 1e-12}]}
        self.assertEqual(rp.edited_parts(near_unit, "video"), [])

    def test_validation_rejects_invalid_duration_and_clip_ranges(self):
        for bad_dur in (0.0, -2.0, math.nan, math.inf):
            with self.assertRaises(ValueError):
                rp.source_parts({"duration": bad_dur, "video": []}, "video")

        bad_clips = [
            {"start": 0.0, "end": 2.0, "source_start": -0.1},
            {"start": 0.0, "end": 2.0, "source_start": 0.0, "speed": 0.0},
            {"start": 0.0, "end": 2.0, "source_start": 0.0, "speed": -1.5},
            {"start": math.nan, "end": 2.0, "source_start": 0.0},
            {"start": 0.0, "end": 2.0, "source_start": 0.0, "speed": math.inf},
        ]
        for clip in bad_clips:
            with self.assertRaises(ValueError):
                rp.source_parts({"duration": 4.0, "video": [clip]}, "video")

        with self.assertRaises(ValueError):
            rp.render_plan(_tracks([_v(0.0, 2.0, 0.0, speed=0.0)], [_a(0.0, 2.0, 0.0)]), 2.0)
        with self.assertRaises(ValueError):
            rp.render_plan(_tracks([_v(0.0, 2.0, -1.0)], [_a(0.0, 2.0, 0.0)]), 2.0)

    def test_warped_source_parts_and_video_gaps_with_speed_and_freeze(self):
        plan = {
            "duration": 4.0,
            "video": [
                {"start": 0.0, "end": 2.0, "source_start": 1.0, "speed": 1.5},
                # gap [2.0, 3.0]
                {"start": 3.0, "end": 4.0, "source_start": 5.0, "speed": 2.0},
            ],
        }
        parts = rp.source_parts(plan, "video")
        # clock_parts: (media, target, duration, speed, freeze)
        clock = [
            (0.0, 0.0, 2.0, 0.5, False),   # media [0, 1] inside clip 1 -> combined speed 1.5 * 0.5 = 0.75
            (1.0, 2.0, 1.0, 1.0, True),    # freeze at media 1.0 -> source 1.0 + 1.0 * 1.5 = 2.5
            (1.0, 3.0, 2.0, 1.0, False),   # media [1, 3] spans clip 1 [1, 2] and gap [2, 3]
            (2.5, 5.0, 0.5, 1.0, True),    # freeze inside gap -> source None
            (3.0, 5.5, 1.0, 1.0, False),   # media [3, 4] inside clip 2 -> speed 2.0
            (4.0, 6.5, 0.5, 1.0, True),    # freeze at EOF -> clamped to end of clip 2 -> source 5.0 + (4-3)*2 = 7.0
        ]
        warped = list(rp.warped_source_parts(parts, clock))
        self.assertEqual(len(warped), 7)
        expected = [
            (1.0, 0.0, 2.0, 0.75, False),
            (2.5, 2.0, 1.0, 1.0, True),
            (2.5, 3.0, 1.0, 1.5, False),
            (None, 4.0, 1.0, 1.0, False),
            (None, 5.0, 0.5, 1.0, True),
            (5.0, 5.5, 1.0, 2.0, False),
            (7.0 - 2.0 * rp.PLAN_EPS, 6.5, 0.5, 1.0, True),
        ]
        for actual_part, expected_part in zip(warped, expected):
            if expected_part[0] is None:
                self.assertIsNone(actual_part[0])
            else:
                self.assertAlmostEqual(actual_part[0], expected_part[0], places=6)
            self.assertEqual(actual_part[1:], expected_part[1:])

        gaps = rp.video_gaps(plan, [{"type": "freeze", "time": 2.5, "duration": 0.5}])
        self.assertEqual(gaps, [(2.0, 3.5)])

    def test_warped_source_parts_with_empty_parts_yields_nothing(self):
        self.assertEqual(
            list(rp.warped_source_parts([], [(0.0, 0.0, 1.0, 1.0, True)])),
            [],
        )


class NonUnitSpeedSourceEditsTests(unittest.TestCase):
    def test_nonunit_speed_survives_render_plan_and_bypasses_mpv_edl(self):
        tracks = _tracks([_v(0.0, 4.0, 0.0, speed=1.5)], [_a(0.0, 4.0, 0.0, speed=1.5)])
        plan = rp.render_plan(tracks, 4.0)
        self.assertEqual(plan, {
            "duration": 4.0,
            "video": [{"start": 0.0, "end": 4.0, "source_start": 0.0, "speed": 1.5}],
            "audio": [{"start": 0.0, "end": 4.0, "source_start": 0.0, "speed": 1.5}],
        })
        self.assertTrue(rp.has_source_edits(plan, "video"))
        self.assertEqual(sr.build_mpv_edl("source.mp4", plan, "unused_cache"), "")

    def test_partition_split_merge_and_move_preserve_speed_and_source_time(self):
        v = _v(0.0, 4.0, 1.0, speed=2.0, clip_id="v1")
        a = _a(0.0, 4.0, 1.0, speed=2.0, clip_id="a1")
        tracks = _tracks([v], [a])

        # Split at timeline 1.5 -> source start of second piece is 1.0 + 1.5 * 2.0 = 4.0.
        split_changed = se.edit_sources(tracks, {"v1"}, True, "split", cuts=(1.5,))
        v_pieces = split_changed["V1 Video"]
        a_pieces = split_changed["A1 Audio"]
        self.assertEqual([(p.start, p.end, p.source_start, p.speed) for p in v_pieces], [
            (0.0, 1.5, 1.0, 2.0),
            (1.5, 4.0, 4.0, 2.0),
        ])
        self.assertEqual(v_pieces[1].metadata["source_start"], 4.0)
        self.assertEqual([(p.start, p.end, p.source_start, p.speed) for p in a_pieces], [
            (0.0, 1.5, 1.0, 2.0),
            (1.5, 4.0, 4.0, 2.0),
        ])

        split_tracks = _tracks(v_pieces, a_pieces)
        # Coalesces back to one 2.0x clip.
        self.assertEqual(rp.render_plan(split_tracks, 4.0), {
            "duration": 4.0,
            "video": [{"start": 0.0, "end": 4.0, "source_start": 1.0, "speed": 2.0}],
            "audio": [{"start": 0.0, "end": 4.0, "source_start": 1.0, "speed": 2.0}],
        })
        kept = rp.render_plan(split_tracks, 4.0, keep_splits=True)
        self.assertEqual(len(kept["video"]), 2)
        self.assertEqual(kept["video"][1]["source_start"], 4.0)
        self.assertEqual(kept["video"][1]["speed"], 2.0)

        # Clamped move (with small gap) and ripple move preserve speed and source_start.
        moved = se.edit_sources(split_tracks, {v_pieces[1].id}, True, "move", delta=0.25)
        self.assertEqual([(p.start, p.end, p.source_start, p.speed) for p in moved["V1 Video"]], [
            (0.0, 1.5, 1.0, 2.0),
            (1.75, 4.25, 4.0, 2.0),
        ])
        gapped_tracks = _tracks(moved["V1 Video"], moved["A1 Audio"])
        self.assertTrue(se.can_merge_sources(gapped_tracks, {v_pieces[0].id}, True))
        merged = se.merge_sources(gapped_tracks, {v_pieces[0].id}, True)
        self.assertEqual([(p.start, p.end, p.source_start, p.speed) for p in merged["V1 Video"]], [
            (0.0, 4.0, 1.0, 2.0),
        ])
        self.assertEqual([(p.start, p.end, p.source_start, p.speed) for p in merged["A1 Audio"]], [
            (0.0, 4.0, 1.0, 2.0),
        ])

        rippled = se.edit_sources(split_tracks, {v_pieces[0].id}, True, "move", delta=0.5, ripple=True)
        self.assertEqual([(p.start, p.end, p.source_start, p.speed) for p in rippled["V1 Video"]], [
            (0.5, 2.0, 1.0, 2.0),
            (2.0, 4.5, 4.0, 2.0),
        ])

    def test_contiguous_check_requires_matching_speed_and_scaled_source_time(self):
        first = _v(0.0, 1.5, 0.0, speed=2.0, clip_id="a")
        same_speed_wrong_source = _v(1.5, 4.0, 1.5, speed=2.0, clip_id="b")
        diff_speed_matching_source = _v(1.5, 4.0, 3.0, speed=1.0, clip_id="c")
        exact_match = _v(1.5, 4.0, 3.0, speed=2.0, clip_id="d")

        self.assertFalse(rp.are_contiguous_layers(first, same_speed_wrong_source))
        self.assertFalse(rp.are_contiguous_layers(first, diff_speed_matching_source))
        self.assertTrue(rp.are_contiguous_layers(first, exact_match))

        for bad_second in (same_speed_wrong_source, diff_speed_matching_source):
            tracks = _tracks([first, bad_second], [_a(0.0, 4.0, 0.0)])
            self.assertFalse(se.can_merge_sources(tracks, {"a", bad_second.id}, False))
            self.assertEqual(se.merge_sources(tracks, {"a", bad_second.id}, False), {})
            plan = rp.render_plan(tracks, 4.0)
            self.assertEqual(len(plan["video"]), 2)

        ok_tracks = _tracks([first, exact_match], [_a(0.0, 4.0, 0.0)])
        self.assertTrue(se.can_merge_sources(ok_tracks, {"a"}, False))
        plan = rp.render_plan(ok_tracks, 4.0)
        self.assertEqual(plan["video"], [{"start": 0.0, "end": 4.0, "source_start": 0.0, "speed": 2.0}])


if __name__ == "__main__":
    unittest.main()
