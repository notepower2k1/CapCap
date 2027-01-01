"""Deterministic unit tests for Phase 2 multi-source media identifiers and clocks."""
from __future__ import annotations

import copy
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parent.parent
for directory in (ROOT, ROOT / "app", ROOT / "ui"):
    if str(directory) not in sys.path:
        sys.path.insert(0, str(directory))

from PySide6.QtCore import QObject
from PySide6.QtWidgets import QApplication

from app.layers.audio import AudioLayer
from app.layers.base import LayerType
from app.layers.timeline import Timeline, Track
from app.layers.video import VideoLayer
from app.services import media_sources as ms
from app.services import render_plan as rp
from app.services import source_render as sr
from ui import i18n
from ui.controllers.source_edits import SourceEdits


def _tracks(v_layers, a_layers, *, extra_tracks=()):
    return [
        Track(name="V1 Video", type=LayerType.VIDEO, layers=list(v_layers)),
        Track(name="A1 Audio", type=LayerType.AUDIO, layers=list(a_layers)),
        *extra_tracks,
    ]


def _v(start, end, source_start=0.0, *, speed=1.0, source_id="", metadata=None,
       clip_id=None, source=""):
    meta = {} if metadata is None else dict(metadata)
    if source_id:
        meta.setdefault("source_id", source_id)
    kwargs = dict(
        name="V1", start=start, end=end, source=source, source_start=source_start,
        speed=speed, metadata=meta, source_id=source_id,
    )
    if clip_id is not None:
        kwargs["id"] = clip_id
    return VideoLayer(**kwargs)


def _a(start, end, source_start=0.0, *, speed=1.0, source_id="", metadata=None,
       clip_id=None, source=""):
    meta = {} if metadata is None else dict(metadata)
    if source_id:
        meta.setdefault("source_id", source_id)
    kwargs = dict(
        name="A1", start=start, end=end, source=source, source_start=source_start,
        speed=speed, metadata=meta, source_id=source_id,
    )
    if clip_id is not None:
        kwargs["id"] = clip_id
    return AudioLayer(**kwargs)


def _assert_segments(test, actual, expected):
    test.assertEqual(len(actual), len(expected))
    for got, want in zip(actual, expected):
        sid, source, start, duration, speed, freeze = got
        w_sid, w_source, w_start, w_duration, w_speed, w_freeze = want
        test.assertEqual(sid, w_sid)
        test.assertEqual(freeze, w_freeze)
        if w_source is None:
            test.assertIsNone(source)
        else:
            test.assertIsNotNone(source)
            test.assertAlmostEqual(source, w_source, places=6)
        test.assertAlmostEqual(start, w_start, places=6)
        test.assertAlmostEqual(duration, w_duration, places=6)
        test.assertAlmostEqual(speed, w_speed, places=6)


class LegacyCompatibilityTests(unittest.TestCase):
    def test_legacy_layers_without_source_id_omit_key_and_default_to_primary(self):
        video = VideoLayer(name="V1", start=0.0, end=2.0, source="primary.mp4",
                           source_start=0.5, speed=1.25)
        video_data = video.to_dict()
        self.assertNotIn("source_id", video_data)
        self.assertEqual(video.source_id, "")
        restored_video = VideoLayer.from_dict(video_data)
        self.assertEqual(restored_video.source_id, "")
        self.assertEqual(ms.normalize_source_id(restored_video.source_id), ms.PRIMARY_SOURCE_ID)
        self.assertEqual(rp.layer_source_id(restored_video), ms.PRIMARY_SOURCE_ID)

        audio = AudioLayer(name="A1", start=0.0, end=2.0, source="primary.mp4",
                           source_start=0.5, speed=1.25)
        audio_data = audio.to_dict()
        self.assertNotIn("source_id", audio_data)
        self.assertEqual(audio.source_id, "")
        restored_audio = AudioLayer.from_dict(audio_data)
        self.assertEqual(restored_audio.source_id, "")
        self.assertEqual(ms.normalize_source_id(restored_audio.source_id), ms.PRIMARY_SOURCE_ID)
        self.assertEqual(rp.layer_source_id(restored_audio), ms.PRIMARY_SOURCE_ID)

    def test_legacy_timeline_without_media_sources_omits_key_and_restores_empty(self):
        timeline = Timeline(
            duration=4.0,
            tracks=_tracks([_v(0.0, 4.0)], [_a(0.0, 4.0)]),
        )
        data = timeline.to_dict()
        self.assertNotIn("media_sources", data)
        restored = Timeline.from_dict(data)
        self.assertEqual(restored.media_sources, {})
        self.assertNotIn("media_sources", restored.to_dict())

        timeline.media_sources = {"primary": {"path": "primary.mp4", "label": "primary.mp4"}}
        data = timeline.to_dict()
        self.assertIn("media_sources", data)
        restored = Timeline.from_dict(data)
        self.assertEqual(restored.media_sources, timeline.media_sources)
        self.assertIsNot(restored.media_sources, timeline.media_sources)
        restored.media_sources["primary"]["label"] = "changed"
        self.assertEqual(timeline.media_sources["primary"]["label"], "primary.mp4")

    def test_single_source_primary_render_plan_omits_sources_and_source_id(self):
        tracks = _tracks(
            [_v(0.0, 2.0, 0.0), _v(2.5, 4.0, 2.5)],
            [_a(0.0, 4.0, 0.0)],
        )
        plan = rp.render_plan(tracks, 4.0, sources={"primary": "primary.mp4"})
        self.assertTrue(plan)
        self.assertNotIn("sources", plan)
        self.assertEqual(len(plan["video"]), 2)
        for row in plan["video"] + plan["audio"]:
            self.assertNotIn("source_id", row)
        self.assertEqual(plan["video"][0], {"start": 0.0, "end": 2.0, "source_start": 0.0})
        self.assertEqual(plan["video"][1], {"start": 2.5, "end": 4.0, "source_start": 2.5})


class MediaSourceRegistryTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.primary = self.root / "primary.mp4"
        self.second = self.root / "second.mp4"
        self.primary.write_bytes(b"primary-bytes")
        self.second.write_bytes(b"second-bytes")

    @staticmethod
    def _probe(path):
        return {
            "path": os.path.abspath(path),
            "label": os.path.basename(path),
            "duration": 2.0,
            "width": 320,
            "height": 240,
            "fps": 24.0,
            "has_video": True,
            "has_audio": True,
        }

    def test_register_media_source_deduplicates_normalized_paths(self):
        sources = {}
        calls = []

        def probe(path):
            calls.append(path)
            return self._probe(path)

        sid, entry = ms.register_media_source(sources, str(self.second), probe_fn=probe)
        self.assertTrue(sid.startswith("src_"))
        self.assertEqual(entry["path"], os.path.abspath(self.second))
        self.assertEqual(len(calls), 1)
        self.assertEqual(sources, {sid: entry})

        normalized = str(self.root / "nested" / ".." / self.second.name)
        same_sid, same_entry = ms.register_media_source(sources, normalized, probe_fn=probe)
        self.assertEqual(same_sid, sid)
        self.assertIs(same_entry, entry)
        self.assertEqual(len(calls), 1)
        self.assertEqual(len(sources), 1)

        if os.name == "nt":
            case_variant = str(self.second).upper()
            case_sid, case_entry = ms.register_media_source(
                sources, case_variant, probe_fn=probe
            )
            self.assertEqual(case_sid, sid)
            self.assertIs(case_entry, entry)
            self.assertEqual(len(calls), 1)
            self.assertEqual(len(sources), 1)

        other = self.root / "other.mp4"
        other.write_bytes(b"other")
        other_sid, other_entry = ms.register_media_source(sources, str(other), probe_fn=probe)
        self.assertNotEqual(other_sid, sid)
        self.assertEqual(other_entry["path"], os.path.abspath(other))
        self.assertEqual(len(calls), 2)
        self.assertEqual(set(sources), {sid, other_sid})

    def test_build_media_registry_and_resolve_source_path(self):
        saved = {
            "primary": {"path": str(self.second), "label": "stale.mp4"},
            "src_b": str(self.second),
            "src_c": {"path": str(self.root / "c.mp4")},
            "empty": {"path": "   "},
            "blank": "",
        }
        saved_before = copy.deepcopy(saved)
        registry = ms.build_media_registry(str(self.primary), saved)
        self.assertEqual(set(registry), {"primary", "src_b", "src_c"})
        self.assertEqual(registry["primary"]["path"], os.path.abspath(self.primary))
        self.assertEqual(registry["primary"]["label"], self.primary.name)
        self.assertEqual(registry["src_b"]["path"], str(self.second))
        self.assertEqual(registry["src_b"]["label"], self.second.name)
        self.assertEqual(registry["src_c"]["label"], "c.mp4")
        self.assertEqual(saved, saved_before)

        self.assertEqual(ms.resolve_source_path("", registry), registry["primary"]["path"])
        self.assertEqual(ms.resolve_source_path("primary", registry), registry["primary"]["path"])
        self.assertEqual(ms.resolve_source_path("src_b", registry), str(self.second))
        self.assertEqual(ms.resolve_source_path("missing", registry), "")
        self.assertEqual(
            ms.resolve_source_path("src_str", {"src_str": str(self.second)}),
            str(self.second),
        )
        self.assertEqual(
            ms.resolve_source_path("primary", {}, default_path=str(self.primary)),
            str(self.primary),
        )
        self.assertEqual(ms.resolve_source_path(None, None), "")

    def test_find_missing_sources_groups_clip_ids_and_ignores_other_tracks(self):
        missing_path = self.root / "gone.mp4"
        sources = {
            "primary": {"path": str(self.primary), "label": self.primary.name},
            "src_b": {"path": str(missing_path), "label": missing_path.name},
        }
        other_track = Track(
            name="T1 Text",
            type=LayerType.TEXT,
            layers=[VideoLayer(id="ignored", name="ignored", start=0.0, end=1.0,
                               source="missing.mp4", source_id="missing")],
        )
        tracks = _tracks(
            [
                VideoLayer(id="v_primary", name="primary", start=0.0, end=2.0,
                           source=str(self.primary)),
                VideoLayer(id="v_b", name="b", start=2.0, end=4.0,
                           source=str(missing_path), source_id="src_b",
                           metadata={"source_id": "src_b"}),
            ],
            [
                AudioLayer(id="a_primary", name="primary", start=0.0, end=2.0,
                           source=str(self.primary)),
                AudioLayer(id="a_b", name="b", start=2.0, end=4.0,
                           source=str(missing_path), source_id="src_b",
                           metadata={"source_id": "src_b"}),
            ],
            extra_tracks=[other_track],
        )
        missing = ms.find_missing_sources(tracks, sources, default_path=str(self.primary))
        self.assertEqual(len(missing), 1)
        item = missing[0]
        self.assertEqual(item["source_id"], "src_b")
        self.assertEqual(item["path"], str(missing_path))
        self.assertEqual(item["label"], missing_path.name)
        self.assertEqual(set(item["clip_ids"]), {"v_b", "a_b"})

        # Legacy primary clips fall back to default_path when no registry entry exists.
        legacy = _tracks(
            [VideoLayer(id="legacy_v", name="primary", start=0.0, end=2.0,
                        source=str(missing_path))],
            [],
        )
        missing_primary = ms.find_missing_sources(legacy, {}, default_path=str(missing_path))
        self.assertEqual(len(missing_primary), 1)
        self.assertEqual(missing_primary[0]["source_id"], "primary")
        self.assertEqual(missing_primary[0]["path"], str(missing_path))
        self.assertEqual(missing_primary[0]["clip_ids"], ["legacy_v"])
        self.assertEqual(
            ms.find_missing_sources(legacy, {}, default_path=str(self.primary)),
            [],
        )

    def test_relink_media_source_preserves_edits_and_original_file(self):
        replacement = self.root / "replacement.mp4"
        replacement.write_bytes(b"replacement-bytes")
        old_bytes = self.second.read_bytes()
        sources = {
            "primary": {"path": str(self.primary), "label": self.primary.name},
            "src_b": {"path": str(self.second), "label": self.second.name},
        }
        v_primary = VideoLayer(
            id="v_primary", name="primary", start=0.0, end=2.0, source=str(self.primary),
            source_start=0.1, speed=1.25, metadata={"source_start": 0.1},
        )
        v_b = VideoLayer(
            id="v_b", name="old", start=2.0, end=4.5, source=str(self.second),
            source_start=0.75, speed=0.5, source_id="src_b",
            metadata={"source_start": 0.75, "source_id": "src_b",
                      "source_path": str(self.second)},
        )
        a_b = AudioLayer(
            id="a_b", name="old", start=2.0, end=4.5, source=str(self.second),
            source_start=0.75, speed=0.5, source_id="src_b",
            metadata={"source_start": 0.75, "source_id": "src_b"},
        )
        a_b_meta_only = AudioLayer(
            id="a_b_meta", name="old", start=2.0, end=3.0, source=str(self.second),
            source_start=0.2, speed=1.5, metadata={"source_start": 0.2, "source_id": "src_b"},
        )
        tracks = _tracks([v_primary, v_b], [a_b, a_b_meta_only])

        calls = []

        def probe(path):
            calls.append(path)
            return {
                "path": os.path.abspath(path),
                "label": os.path.basename(path),
                "duration": 2.0,
                "width": 320,
                "height": 240,
                "fps": 25.0,
                "has_video": True,
                "has_audio": True,
            }

        entry = ms.relink_media_source(sources, tracks, "src_b", str(replacement), probe_fn=probe)
        self.assertEqual(calls, [os.path.abspath(replacement)])
        self.assertEqual(entry["path"], os.path.abspath(replacement))
        self.assertIs(sources["src_b"], entry)
        self.assertEqual(sources["primary"]["path"], str(self.primary))

        self.assertEqual(v_primary.source, str(self.primary))
        self.assertEqual(v_primary.start, 0.0)
        self.assertEqual(v_primary.end, 2.0)
        self.assertEqual(v_primary.source_start, 0.1)
        self.assertEqual(v_primary.speed, 1.25)

        for layer in (v_b, a_b, a_b_meta_only):
            self.assertEqual(layer.source, os.path.abspath(replacement))
            self.assertEqual(layer.source_id, "src_b")
            self.assertEqual(layer.name, replacement.name)
            self.assertEqual(layer.metadata["source_path"], os.path.abspath(replacement))
            self.assertEqual(layer.metadata["source_id"], "src_b")
        self.assertEqual(
            (v_b.start, v_b.end, v_b.source_start, v_b.speed),
            (2.0, 4.5, 0.75, 0.5),
        )
        self.assertEqual(
            (a_b.start, a_b.end, a_b.source_start, a_b.speed),
            (2.0, 4.5, 0.75, 0.5),
        )
        self.assertEqual(
            (a_b_meta_only.start, a_b_meta_only.end, a_b_meta_only.source_start,
             a_b_meta_only.speed),
            (2.0, 3.0, 0.2, 1.5),
        )
        self.assertEqual(self.second.read_bytes(), old_bytes)
        self.assertEqual(replacement.read_bytes(), b"replacement-bytes")


class MultiSourceMergeIsolationTests(unittest.TestCase):
    def test_contiguous_and_render_plan_never_merge_across_source_ids(self):
        primary = _v(0.0, 2.0, 0.0, source_id="primary", clip_id="a")
        secondary = _v(2.0, 4.0, 2.0, source_id="src_b", clip_id="b")
        self.assertFalse(rp.are_contiguous_layers(primary, secondary))

        same_source = _v(2.0, 4.0, 2.0, source_id="primary", clip_id="c")
        self.assertTrue(rp.are_contiguous_layers(primary, same_source))

        tracks = _tracks(
            [primary, secondary],
            [_a(0.0, 4.0, 0.0)],
        )
        sources = {"primary": "primary.mp4", "src_b": "b.mp4"}
        plan = rp.render_plan(tracks, 4.0, sources=sources)
        self.assertTrue(plan)
        self.assertEqual(len(plan["video"]), 2)
        self.assertEqual(plan["video"][0], {"start": 0.0, "end": 2.0, "source_start": 0.0})
        self.assertEqual(
            plan["video"][1],
            {"start": 2.0, "end": 4.0, "source_start": 2.0, "source_id": "src_b"},
        )
        self.assertEqual(plan["sources"], {"primary": "primary.mp4", "src_b": "b.mp4"})

        # Two adjacent secondary sources with matching source time must also stay separate.
        b = _v(0.0, 2.0, 0.0, source_id="src_b", clip_id="b1")
        c = _v(2.0, 4.0, 2.0, source_id="src_c", clip_id="c1")
        self.assertFalse(rp.are_contiguous_layers(b, c))
        two_secondary = _tracks([b, c], [_a(0.0, 4.0, 0.0)])
        plan = rp.render_plan(two_secondary, 4.0, sources=sources)
        self.assertEqual(len(plan["video"]), 2)
        self.assertEqual(plan["video"][0]["source_id"], "src_b")
        self.assertEqual(plan["video"][1]["source_id"], "src_c")
        self.assertEqual(plan["sources"], {"primary": "primary.mp4", "src_b": "b.mp4"})

    def test_source_parts_merge_true_never_merges_across_source_ids(self):
        plan = {
            "duration": 4.0,
            "video": [
                {"start": 0.0, "end": 2.0, "source_start": 0.0, "speed": 1.0},
                {"start": 2.0, "end": 4.0, "source_start": 2.0, "speed": 1.0,
                 "source_id": "src_b"},
            ],
            "audio": [],
        }
        parts = rp.source_parts(plan, "video", merge=True)
        self.assertEqual(parts, [
            rp.SourcePart(0.0, 2.0, 0.0, 1.0, "primary"),
            rp.SourcePart(2.0, 4.0, 2.0, 1.0, "src_b"),
        ])

        plan_two_secondary = {
            "duration": 4.0,
            "video": [
                {"start": 0.0, "end": 2.0, "source_start": 0.0, "speed": 1.0,
                 "source_id": "src_b"},
                {"start": 2.0, "end": 4.0, "source_start": 2.0, "speed": 1.0,
                 "source_id": "src_c"},
            ],
            "audio": [],
        }
        parts = rp.source_parts(plan_two_secondary, "video", merge=True)
        self.assertEqual(parts, [
            rp.SourcePart(0.0, 2.0, 0.0, 1.0, "src_b"),
            rp.SourcePart(2.0, 4.0, 2.0, 1.0, "src_c"),
        ])


class UnifiedClockTests(unittest.TestCase):
    def setUp(self):
        self.plan = {
            "duration": 9.0,
            "video": [
                {"start": 0.0, "end": 2.0, "source_start": 1.0, "speed": 2.0},
                {"start": 3.0, "end": 5.0, "source_start": 0.0, "source_id": "src_b"},
                {"start": 5.0, "end": 7.0, "source_start": 4.0, "speed": 0.5,
                 "source_id": "src_b"},
                {"start": 7.0, "end": 9.0, "source_start": 0.0, "source_id": "src_b"},
            ],
            "audio": [],
        }

    def test_timeline_to_source_point_maps_two_sources_speed_and_gaps(self):
        plan = self.plan
        self.assertEqual(rp.timeline_to_source_point(plan, "video", 0.5), ("primary", 2.0))
        self.assertEqual(rp.timeline_to_source_point(plan, "video", 1.5), ("primary", 4.0))
        self.assertIsNone(rp.timeline_to_source_point(plan, "video", 2.5))
        self.assertEqual(rp.timeline_to_source_point(plan, "video", 4.0), ("src_b", 1.0))
        self.assertEqual(rp.timeline_to_source_point(plan, "video", 6.0), ("src_b", 4.5))
        self.assertEqual(rp.timeline_to_source_point(plan, "video", 8.0), ("src_b", 1.0))
        self.assertIsNone(rp.timeline_to_source_point(plan, "video", 9.5))
        self.assertIsNone(rp.timeline_to_source_point(plan, "video", -0.5))

    def test_source_to_timeline_points_returns_all_matching_points(self):
        plan = self.plan
        self.assertEqual(rp.source_to_timeline_points(plan, "video", "src_b", 1.0), [4.0, 8.0])
        self.assertEqual(rp.source_to_timeline_points(plan, "video", "primary", 3.0), [1.0])
        self.assertEqual(rp.source_to_timeline_points(plan, "video", "", 3.0), [1.0])
        self.assertEqual(rp.source_to_timeline_points(plan, "video", "src_b", 4.5), [6.0])
        self.assertEqual(rp.source_to_timeline_points(plan, "video", "src_b", 2.5), [])
        self.assertEqual(rp.source_to_timeline_points(plan, "video", "missing", 0.0), [])

    def test_warped_source_segments_maps_two_sources_speed_gaps_and_freeze(self):
        parts = rp.source_parts(self.plan, "video")
        clock = [
            (0.0, 0.0, 2.0, 0.5, False),
            (1.0, 2.0, 0.5, 1.0, True),
            (1.0, 2.5, 2.0, 1.0, False),
            (2.5, 4.5, 0.25, 1.0, True),
            (3.0, 4.75, 3.0, 1.0, False),
            (6.0, 7.75, 0.5, 1.0, True),
            (6.0, 8.25, 2.0, 1.0, False),
            (8.5, 10.25, 1.0, 2.0, False),
        ]
        expected = [
            ("primary", 1.0, 0.0, 2.0, 1.0, False),
            ("primary", 3.0, 2.0, 0.5, 1.0, True),
            ("primary", 3.0, 2.5, 1.0, 2.0, False),
            ("primary", None, 3.5, 1.0, 1.0, False),
            ("primary", None, 4.5, 0.25, 1.0, True),
            ("src_b", 0.0, 4.75, 2.0, 1.0, False),
            ("src_b", 4.0, 6.75, 1.0, 0.5, False),
            ("src_b", 4.5, 7.75, 0.5, 1.0, True),
            ("src_b", 4.5, 8.25, 1.0, 0.5, False),
            ("src_b", 0.0, 9.25, 1.0, 1.0, False),
            ("src_b", 1.5, 10.25, 0.25, 2.0, False),
        ]
        _assert_segments(self, list(rp.warped_source_segments(parts, clock)), expected)


class MpvEdlFallbackTests(unittest.TestCase):
    def test_multi_source_plan_builds_edl_with_all_resolved_sources(self):
        with tempfile.TemporaryDirectory() as cache:
            multi = {
                "duration": 4.0,
                "video": [
                    {"start": 0.0, "end": 2.0, "source_start": 0.5},
                    {"start": 2.0, "end": 4.0, "source_start": 0.25, "source_id": "src_b"},
                ],
                "audio": [],
                "sources": {"primary": "source.mp4", "src_b": "clip_b.mp4"},
            }
            edl = sr.build_mpv_edl("source.mp4", multi, cache)
            self.assertTrue(edl.startswith("edl://!no_chapters;"))
            entries = edl.split(";", 1)[1].split(";")
            self.assertEqual(len(entries), 2)
            self.assertEqual(entries[0], f"%{len('source.mp4')}%source.mp4,0.500000,2.000000")
            self.assertEqual(entries[1], f"%{len('clip_b.mp4')}%clip_b.mp4,0.250000,2.000000")
            self.assertIn("source.mp4", edl)
            self.assertIn("clip_b.mp4", edl)

    def test_multi_source_plan_with_unresolvable_source_returns_empty(self):
        with tempfile.TemporaryDirectory() as cache:
            multi = {
                "duration": 4.0,
                "video": [
                    {"start": 0.0, "end": 2.0, "source_start": 0.0},
                    {"start": 2.0, "end": 4.0, "source_start": 0.0, "source_id": "src_b"},
                ],
                "audio": [],
                "sources": {"primary": "source.mp4"},
            }
            self.assertEqual(sr.build_mpv_edl("source.mp4", multi, cache), "")
            missing_sources_key = dict(multi)
            missing_sources_key.pop("sources")
            self.assertEqual(sr.build_mpv_edl("source.mp4", missing_sources_key, cache), "")

    def test_primary_only_plan_keeps_working(self):
        with tempfile.TemporaryDirectory() as cache:
            primary_only = {
                "duration": 4.0,
                "video": [
                    {"start": 0.0, "end": 2.0, "source_start": 1.0},
                    {"start": 2.0, "end": 4.0, "source_start": 0.0},
                ],
                "audio": [],
            }
            edl = sr.build_mpv_edl("source.mp4", primary_only, cache)
            self.assertTrue(edl.startswith("edl://!no_chapters;"))
            self.assertIn("source.mp4", edl)
            entries = edl.split(";", 1)[1].split(";")
            self.assertEqual(len(entries), 2)
            self.assertIn(",1.000000,2.000000", entries[0])
            self.assertIn(",0.000000,2.000000", entries[1])


class _PathEdit:
    def __init__(self, path):
        self._path = str(path)

    def text(self):
        return self._path


class _TimelineView:
    def __init__(self, model, duration):
        self._timeline = model
        self.source_tracks_edited = False
        self._base_video_duration = float(duration)
        self._duration = float(duration)
        self._selected_layer_id = ""
        self._selected_layer_ids = set()
        self._video_time_warps = []
        self.ripple_move = False
        self.redraw_count = 0

    def _source_tracks_end(self):
        if not self.source_tracks_edited or self._timeline is None:
            return 0.0
        return max(
            (layer.end for track in self._timeline.tracks
             if track.name in ("V1 Video", "A1 Audio") for layer in track.layers),
            default=0.0,
        )

    def clear_selection_range(self):
        pass

    def _invalidate_viewport_cache(self):
        pass

    def _redraw(self):
        self.redraw_count += 1


class _FakeGui(QObject):
    def __init__(self, primary_path, model, duration):
        super().__init__()
        self.video_path_edit = _PathEdit(primary_path)
        self.timeline = _TimelineView(model, duration)
        self.video_time_warps = []
        self.logs = []
        self.undo_entries = []
        self.persisted = 0
        self.refreshed = 0
        self.selected_layers = []
        self.playing = False

    def _preview_is_playing(self):
        return self.playing

    def _push_timeline_undo_entry(self, entry):
        self.undo_entries.append(entry)

    def schedule_viewport_waveform_refresh(self):
        pass

    def schedule_viewport_thumbnail_refresh(self):
        pass

    def on_timeline_layer_selected(self, layer_id):
        self.selected_layers.append(layer_id)

    def persist_current_timeline_project_data(self, *, include_segments=True):
        self.persisted += 1

    def refresh_ui_state(self):
        self.refreshed += 1

    def log(self, message):
        self.logs.append(str(message))


class _SettingsState:
    def __init__(self):
        self.settings = {}

    def set_setting(self, key, value):
        self.settings[key] = copy.deepcopy(value)


class SourceEditsControllerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.primary = self.root / "primary.mp4"
        self.secondary = self.root / "secondary.mp4"
        self.replacement = self.root / "replacement.mp4"
        self.primary.write_bytes(b"primary")
        self.secondary.write_bytes(b"secondary")
        self.replacement.write_bytes(b"replacement")

        self.model = Timeline(
            duration=2.0,
            tracks=_tracks(
                [VideoLayer(id="v0", name="primary.mp4", start=0.0, end=2.0,
                            source=str(self.primary), source_start=0.0,
                            metadata={"source_start": 0.0})],
                [AudioLayer(id="a0", name="primary.mp4", start=0.0, end=2.0,
                            source=str(self.primary), source_start=0.0,
                            metadata={"source_start": 0.0})],
            ),
        )
        self.gui = _FakeGui(self.primary, self.model, 2.0)
        self.ed = SourceEdits(self.gui)
        self.addCleanup(self.ed._timer.stop)

    @staticmethod
    def _probe_info(path, duration):
        return {
            "path": os.path.abspath(path),
            "label": os.path.basename(path),
            "duration": float(duration),
            "width": 320,
            "height": 240,
            "fps": 24.0,
            "has_video": True,
            "has_audio": True,
        }

    def test_append_relink_undo_redo_and_save_restore_preserve_media_sources(self):
        append_info = self._probe_info(self.secondary, 1.5)
        self.assertTrue(
            self.ed.append_video_clip(str(self.secondary), probe_fn=lambda _p: dict(append_info))
        )
        self.assertEqual(len(self.gui.undo_entries), 1)
        append_entry = self.gui.undo_entries[0]
        self.assertEqual(append_entry["op"], "append_clip")
        self.assertIn("media_sources_before", append_entry)
        self.assertIn("media_sources_after", append_entry)

        v_track, a_track = self.ed.tracks()
        self.assertEqual(len(v_track.layers), 2)
        self.assertEqual(len(a_track.layers), 2)
        sid = next(key for key in self.model.media_sources if key != ms.PRIMARY_SOURCE_ID)
        self.assertTrue(sid.startswith("src_"))
        self.assertEqual(self.model.media_sources[ms.PRIMARY_SOURCE_ID]["path"],
                         os.path.abspath(self.primary))
        self.assertEqual(self.model.media_sources[sid]["path"],
                         os.path.abspath(self.secondary))
        self.assertEqual(self.ed.missing_sources(), [])

        new_video, new_audio = v_track.layers[1], a_track.layers[1]
        for layer in (new_video, new_audio):
            self.assertEqual(layer.start, 2.0)
            self.assertEqual(layer.end, 3.5)
            self.assertEqual(layer.source_start, 0.0)
            self.assertEqual(layer.source_id, sid)
            self.assertEqual(layer.source, os.path.abspath(self.secondary))
            self.assertEqual(layer.metadata["source_id"], sid)
            self.assertEqual(layer.metadata["source_path"], os.path.abspath(self.secondary))
        self.assertEqual(v_track.layers[0].source, str(self.primary))
        self.assertEqual(a_track.layers[0].source, str(self.primary))

        plan = self.ed.plan()
        self.assertTrue(plan)
        self.assertEqual(plan["sources"][sid], os.path.abspath(self.secondary))
        self.assertEqual(plan["sources"][ms.PRIMARY_SOURCE_ID], os.path.abspath(self.primary))
        self.assertEqual(len(plan["video"]), 2)
        self.assertEqual(plan["video"][1]["source_id"], sid)
        self.assertEqual(len(plan["audio"]), 2)
        self.assertEqual(plan["audio"][1]["source_id"], sid)

        # Undo then redo the append through the shared history entry.
        self.ed.apply(append_entry, False)
        self.assertEqual(set(self.model.media_sources), {ms.PRIMARY_SOURCE_ID})
        self.assertEqual(len(self.ed.tracks()[0].layers), 1)
        self.assertEqual(len(self.ed.tracks()[1].layers), 1)
        self.assertEqual(self.ed.plan(), {})
        self.ed.apply(append_entry, True)
        self.assertEqual(self.model.media_sources[sid]["path"], os.path.abspath(self.secondary))
        self.assertEqual(len(self.ed.tracks()[0].layers), 2)
        self.assertEqual(len(self.ed.tracks()[1].layers), 2)
        self.assertEqual(self.ed.plan()["sources"][sid], os.path.abspath(self.secondary))

        relink_info = self._probe_info(self.replacement, 2.0)
        self.assertTrue(
            self.ed.relink_source(sid, str(self.replacement),
                                  probe_fn=lambda _p: dict(relink_info))
        )
        self.assertEqual(len(self.gui.undo_entries), 2)
        relink_entry = self.gui.undo_entries[1]
        self.assertEqual(relink_entry["op"], "relink")
        self.assertEqual(self.model.media_sources[sid]["path"],
                         os.path.abspath(self.replacement))
        self.assertEqual(self.secondary.read_bytes(), b"secondary")
        for layer in (self.ed.tracks()[0].layers[1], self.ed.tracks()[1].layers[1]):
            self.assertEqual(layer.source, os.path.abspath(self.replacement))
            self.assertEqual(layer.source_id, sid)
            self.assertEqual(layer.name, self.replacement.name)
            self.assertEqual((layer.start, layer.end, layer.source_start, layer.speed),
                             (2.0, 3.5, 0.0, 1.0))
            self.assertEqual(layer.metadata["source_path"], os.path.abspath(self.replacement))
        self.assertEqual(self.ed.plan()["sources"][sid], os.path.abspath(self.replacement))
        self.assertEqual(self.ed.missing_sources(), [])

        # Undo then redo the relink without disturbing clip timing or edits.
        self.ed.apply(relink_entry, False)
        self.assertEqual(self.model.media_sources[sid]["path"], os.path.abspath(self.secondary))
        self.assertEqual(self.ed.tracks()[0].layers[1].source, os.path.abspath(self.secondary))
        self.assertEqual(self.ed.plan()["sources"][sid], os.path.abspath(self.secondary))
        self.ed.apply(relink_entry, True)
        self.assertEqual(self.model.media_sources[sid]["path"], os.path.abspath(self.replacement))
        self.assertEqual(self.ed.tracks()[0].layers[1].source, os.path.abspath(self.replacement))
        self.assertEqual(self.ed.plan()["sources"][sid], os.path.abspath(self.replacement))

        state = _SettingsState()
        self.ed.save(state)
        self.assertTrue(state.settings["source_tracks_edited"])
        self.assertEqual(state.settings["source_edit_duration"], 2.0)
        self.assertEqual(state.settings["media_sources"], self.model.media_sources)
        self.assertIsNot(state.settings["media_sources"], self.model.media_sources)

        restored_model = Timeline.from_dict(self.model.to_dict())
        restored_gui = _FakeGui(self.primary, restored_model, 2.0)
        restored_ed = SourceEdits(restored_gui)
        self.addCleanup(restored_ed._timer.stop)
        restored_ed.restore(state, True)
        self.assertEqual(restored_model.media_sources, self.model.media_sources)
        self.assertTrue(restored_gui.timeline.source_tracks_edited)
        self.assertEqual(restored_ed.missing_sources(), [])
        self.assertFalse(any("Missing media source" in line for line in restored_gui.logs))
        restored_layers = restored_ed.tracks()[0].layers
        self.assertEqual([layer.source_id for layer in restored_layers],
                         ["", sid])
        self.assertEqual(restored_layers[1].source, os.path.abspath(self.replacement))
        self.assertEqual(restored_ed.plan()["sources"][sid],
                         os.path.abspath(self.replacement))

        # Missing files are logged during restore without crashing.
        self.replacement.unlink()
        restored_ed.restore(state, True)
        self.assertEqual(restored_model.media_sources, state.settings["media_sources"])
        self.assertTrue(any("Missing media source(s)" in line and self.replacement.name in line
                            for line in restored_gui.logs), restored_gui.logs)
        missing = restored_ed.missing_sources()
        self.assertEqual(len(missing), 1)
        self.assertEqual(missing[0]["source_id"], sid)
        self.assertEqual(set(missing[0]["clip_ids"]), {new_video.id, new_audio.id})


class I18nMultiSourceKeysTests(unittest.TestCase):
    def test_all_eight_new_vietnamese_keys_exist(self):
        keys = [
            "Add Video Clip…",
            "Relink Source…",
            "Missing Media Source",
            "Media file for '{label}' could not be found.\n\nDo you want to locate a replacement file?",
            "Could not read the selected video clip.",
            "Replace Missing Source",
            "Missing media source file. Relink it to preview or export.",
            "Video Files (*.mp4 *.mkv *.avi *.mov *.webm)",
        ]
        self.assertEqual(len(keys), 8)
        for key in keys:
            with self.subTest(key=key):
                self.assertIn(key, i18n.VI_TRANSLATIONS)
                value = str(i18n.VI_TRANSLATIONS[key])
                self.assertTrue(value.strip())
                self.assertNotEqual(value, key)


if __name__ == "__main__":
    unittest.main()
