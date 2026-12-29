"""Phase 3 timeline editing coverage: pure source edits, controller history, and Qt signals."""
from copy import deepcopy
import os
import re
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
for folder in (ROOT, ROOT / "app", ROOT / "ui", ROOT / "tests"):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))

from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox

from app.layers.audio import AudioLayer
from app.layers.base import LayerType
from app.layers.blur import BlurLayer
from app.layers.subtitle import SubtitleLayer
from app.layers.text import TextLayer
from app.layers.timeline import Track
from app.layers.video import VideoLayer
from app.services.source_edits import (
    SOURCE_TRACKS,
    apply_ripple_delete_to_auxiliary_tracks,
    apply_ripple_delete_to_segments,
    copy_source_clips,
    duplicate_source_clips,
    paste_source_clips,
    ripple_delete_sources,
    trim_sources,
)
from ui.views.editor.timeline import EditorTimeline


def _video(lid, start, end, *, source_start=0.0, speed=1.0, locked=False, source_id="primary"):
    layer = VideoLayer(
        id=lid, name=lid, start=start, end=end, source_start=source_start,
        speed=speed, locked=locked, source_id=source_id,
    )
    layer.metadata = {"source_start": float(source_start), "source_id": source_id}
    return layer


def _audio(lid, start, end, *, source_start=0.0, speed=1.0, locked=False, source_id="primary"):
    layer = AudioLayer(
        id=lid, name=lid, start=start, end=end, source_start=source_start,
        speed=speed, locked=locked, source_id=source_id,
    )
    layer.metadata = {"source_start": float(source_start), "source_id": source_id}
    return layer


def _subtitle(lid, start, end, *, locked=False):
    return SubtitleLayer(id=lid, name=lid, text=lid, start=start, end=end, locked=locked)


def _blur(lid, start, end, *, locked=False):
    return BlurLayer(id=lid, name=lid, start=start, end=end, locked=locked)


def _text(lid, start, end, *, locked=False):
    return TextLayer(id=lid, name=lid, text=lid, start=start, end=end, locked=locked)


def _track(name, layers, *, locked=False, layer_type=LayerType.VIDEO):
    return Track(name=name, type=layer_type, layers=list(layers), locked=locked)


def _linked_pair(clip_start=0.0, clip_end=5.0):
    v = _video("v", clip_start, clip_end)
    a = _audio("a", clip_start, clip_end)
    return (
        _track("V1 Video", [v]),
        _track("A1 Audio", [a], layer_type=LayerType.AUDIO),
        v,
        a,
    )


def _spans(layers):
    return [(round(layer.start, 3), round(layer.end, 3)) for layer in layers]


class TrimSourcesTests(unittest.TestCase):
    def test_left_trim_updates_start_source_start_metadata_and_respects_speed(self):
        clip = _video("v", 1.0, 5.0, source_start=2.0, speed=2.0)
        audio = _audio("a", 1.0, 5.0, source_start=2.0, speed=2.0)
        tracks = [
            _track("V1 Video", [clip]),
            _track("A1 Audio", [audio], layer_type=LayerType.AUDIO),
        ]

        result = trim_sources(tracks, "v", "left", 1.5, False)

        self.assertEqual(set(result), {"V1 Video"})
        edited = result["V1 Video"][0]
        self.assertEqual(edited.id, "v")
        self.assertAlmostEqual(edited.start, 1.5, places=6)
        self.assertAlmostEqual(edited.end, 5.0, places=6)
        self.assertAlmostEqual(edited.source_start, 3.0, places=6)
        self.assertAlmostEqual(edited.metadata["source_start"], 3.0, places=6)
        # The input layers are not mutated.
        self.assertEqual((clip.start, clip.source_start, clip.metadata["source_start"]), (1.0, 2.0, 2.0))

    def test_right_trim_updates_end_without_changing_source_start(self):
        clip = _video("v", 1.0, 4.0, source_start=2.0)
        result = trim_sources([_track("V1 Video", [clip])], "v", "right", 3.0, False)
        edited = result["V1 Video"][0]
        self.assertAlmostEqual(edited.start, 1.0, places=6)
        self.assertAlmostEqual(edited.end, 3.0, places=6)
        self.assertAlmostEqual(edited.source_start, 2.0, places=6)
        self.assertAlmostEqual(edited.metadata["source_start"], 2.0, places=6)

        extended = trim_sources([_track("V1 Video", [_video("v", 1.0, 4.0, source_start=2.0)])],
                                "v", "right", 5.0, False)
        edited_ext = extended["V1 Video"][0]
        self.assertAlmostEqual(edited_ext.end, 5.0, places=6)
        self.assertAlmostEqual(edited_ext.source_start, 2.0, places=6)
        self.assertAlmostEqual(edited_ext.metadata["source_start"], 2.0, places=6)

    def test_trim_clamps_against_neighbors_zero_source_start_and_min_duration(self):
        # Neighbor clamps on both edges.
        prev_clip = _video("prev", 0.0, 1.0)
        target = _video("target", 2.0, 4.0, source_start=2.0)
        next_clip = _video("next", 5.0, 6.0)
        track = _track("V1 Video", [prev_clip, target, next_clip])
        left = trim_sources([track], "target", "left", 0.0, False)["V1 Video"]
        self.assertAlmostEqual({c.id: c for c in left}["target"].start, 1.0, places=6)
        right = trim_sources([track], "target", "right", 10.0, False)["V1 Video"]
        self.assertAlmostEqual({c.id: c for c in right}["target"].end, 5.0, places=6)

        # Clamp at 0.0.
        zero_clip = _video("z", 1.0, 3.0, source_start=2.0)
        zero_result = trim_sources([_track("V1 Video", [zero_clip])], "z", "left", -5.0, False)
        z = zero_result["V1 Video"][0]
        self.assertAlmostEqual(z.start, 0.0, places=6)
        self.assertAlmostEqual(z.source_start, 1.0, places=6)
        self.assertAlmostEqual(z.metadata["source_start"], 1.0, places=6)

        # Clamp so source_start never goes below 0.0.
        src_clip = _video("s", 1.0, 3.0, source_start=0.5)
        src_result = trim_sources([_track("V1 Video", [src_clip])], "s", "left", 0.0, False)
        s = src_result["V1 Video"][0]
        self.assertAlmostEqual(s.start, 0.5, places=6)
        self.assertAlmostEqual(s.source_start, 0.0, places=6)
        self.assertAlmostEqual(s.metadata["source_start"], 0.0, places=6)

        # Clamp to min_duration from both edges.
        min_right = trim_sources(
            [_track("V1 Video", [_video("m", 1.0, 3.0)])], "m", "right", -5.0, False,
            min_duration=0.1,
        )["V1 Video"][0]
        self.assertAlmostEqual(min_right.end - min_right.start, 0.1, places=6)
        min_left = trim_sources(
            [_track("V1 Video", [_video("m", 1.0, 3.0)])], "m", "left", 10.0, False,
            min_duration=0.1,
        )["V1 Video"][0]
        self.assertAlmostEqual(min_left.end - min_left.start, 0.1, places=6)

    def test_right_trim_clamps_to_media_duration_by_source_id_and_speed(self):
        # Primary source duration.
        primary = trim_sources(
            [_track("V1 Video", [_video("v", 0.0, 2.0)])],
            "v", "right", 10.0, False, media_durations={"primary": 4.0},
        )["V1 Video"][0]
        self.assertAlmostEqual(primary.end, 4.0, places=6)

        # Source end uses playback speed.
        fast = trim_sources(
            [_track("V1 Video", [_video("f", 0.0, 1.5, speed=2.0)])],
            "f", "right", 10.0, False, media_durations={"primary": 4.0},
        )["V1 Video"][0]
        self.assertAlmostEqual(fast.end, 2.0, places=6)

        # Secondary source_id lookup wins over primary.
        secondary = trim_sources(
            [_track("V1 Video", [_video("sec", 0.0, 2.0, source_id="src_b")])],
            "sec", "right", 10.0, False,
            media_durations={"src_b": 3.5, "primary": 100.0},
        )["V1 Video"][0]
        self.assertAlmostEqual(secondary.end, 3.5, places=6)

    def test_linked_edges_trim_together_and_unlinked_only_targets_one_track(self):
        v_track, a_track, v, a = _linked_pair()
        linked_left = trim_sources([v_track, a_track], v.id, "left", 1.0, True)
        self.assertEqual(set(linked_left), {"V1 Video", "A1 Audio"})
        for name in ("V1 Video", "A1 Audio"):
            clip = linked_left[name][0]
            self.assertAlmostEqual(clip.start, 1.0, places=6)
            self.assertAlmostEqual(clip.source_start, 1.0, places=6)
            self.assertAlmostEqual(clip.metadata["source_start"], 1.0, places=6)

        v_track, a_track, v, a = _linked_pair()
        linked_right = trim_sources([v_track, a_track], v.id, "right", 4.0, True)
        self.assertEqual(set(linked_right), {"V1 Video", "A1 Audio"})
        for name in ("V1 Video", "A1 Audio"):
            clip = linked_right[name][0]
            self.assertAlmostEqual(clip.end, 4.0, places=6)
            self.assertAlmostEqual(clip.source_start, 0.0, places=6)

        v_track, a_track, v, a = _linked_pair()
        unlinked = trim_sources([v_track, a_track], v.id, "left", 1.0, False)
        self.assertEqual(set(unlinked), {"V1 Video"})
        self.assertAlmostEqual(unlinked["V1 Video"][0].start, 1.0, places=6)
        self.assertAlmostEqual(a.start, 0.0, places=6)

    def test_trim_raises_when_target_or_linked_partner_is_locked(self):
        cases = [
            ("target_track", lambda vt, at, v, a: setattr(vt, "locked", True)),
            ("target_clip", lambda vt, at, v, a: setattr(v, "locked", True)),
            ("partner_track", lambda vt, at, v, a: setattr(at, "locked", True)),
            ("partner_clip", lambda vt, at, v, a: setattr(a, "locked", True)),
        ]
        for label, mutate in cases:
            with self.subTest(label):
                v_track, a_track, v, a = _linked_pair()
                mutate(v_track, a_track, v, a)
                with self.assertRaises(ValueError):
                    trim_sources([v_track, a_track], v.id, "left", 1.0, True)

        # Unlinked trim ignores a locked partner track/clip.
        v_track, a_track, v, a = _linked_pair()
        a_track.locked = True
        result = trim_sources([v_track, a_track], v.id, "left", 1.0, False)
        self.assertEqual(set(result), {"V1 Video"})


class CopyPasteDuplicateTests(unittest.TestCase):
    def test_copy_normalizes_offsets_and_partitions_linked_partner(self):
        v = _video("v", 2.0, 4.0)
        a = _audio("a", 0.0, 6.0)
        v_track = _track("V1 Video", [v])
        a_track = _track("A1 Audio", [a], layer_type=LayerType.AUDIO)

        clipboard = copy_source_clips([v_track, a_track], {"v"}, True)

        self.assertTrue(clipboard["linked"])
        self.assertAlmostEqual(clipboard["duration"], 2.0, places=6)
        self.assertEqual(len(clipboard["items"]), 2)
        by_track = {item["track_name"]: item for item in clipboard["items"]}
        self.assertEqual(set(by_track), {"V1 Video", "A1 Audio"})
        for name, item in by_track.items():
            self.assertAlmostEqual(item["offset"], 0.0, places=6)
            layer = item["layer"]
            self.assertAlmostEqual(layer.start, 2.0, places=6)
            self.assertAlmostEqual(layer.end, 4.0, places=6)
        a_piece = by_track["A1 Audio"]["layer"]
        self.assertAlmostEqual(a_piece.source_start, 2.0, places=6)
        self.assertAlmostEqual(a_piece.metadata["source_start"], 2.0, places=6)
        self.assertIsNot(a_piece, a)
        self.assertIsNot(by_track["V1 Video"]["layer"], v)
        # Original partner still spans the whole track.
        self.assertEqual((a.start, a.end), (0.0, 6.0))

        # Non-linked multi-selection keeps relative offsets and normalized base.
        v_track = _track("V1 Video", [_video("v1", 2.0, 3.0), _video("v2", 5.0, 7.0)])
        multi = copy_source_clips([v_track], {"v1", "v2"}, False)
        offsets = sorted(item["offset"] for item in multi["items"])
        self.assertEqual(offsets, [0.0, 3.0])
        self.assertAlmostEqual(multi["duration"], 5.0, places=6)

    def test_paste_at_empty_gap_assigns_fresh_ids_and_unlocked(self):
        source_layer = _video("orig", 0.0, 1.0, locked=True, source_start=4.0)
        clipboard = {
            "items": [{"track_name": "V1 Video", "offset": 0.0, "layer": source_layer}],
            "duration": 1.0,
            "linked": False,
        }
        track = _track("V1 Video", [_video("left", 0.0, 1.0), _video("right", 3.0, 4.0)])

        result = paste_source_clips([track], clipboard, 1.5, False)

        self.assertEqual(set(result), {"V1 Video"})
        layers = result["V1 Video"]
        self.assertEqual(_spans(layers), [(0.0, 1.0), (1.5, 2.5), (3.0, 4.0)])
        pasted = layers[1]
        self.assertNotEqual(pasted.id, "orig")
        self.assertIsNotNone(re.fullmatch(r"[0-9a-f]{12}", pasted.id))
        self.assertFalse(pasted.locked)
        self.assertAlmostEqual(pasted.source_start, 4.0, places=6)
        self.assertAlmostEqual(pasted.metadata["source_start"], 4.0, places=6)
        self.assertTrue(source_layer.locked)

    def test_paste_inside_clip_splits_and_pushes_downstream_on_both_tracks(self):
        payload_v = _video("copy_v", 0.0, 1.5, source_start=3.0)
        payload_a = _audio("copy_a", 0.0, 1.5, source_start=3.0)
        clipboard = {
            "items": [
                {"track_name": "V1 Video", "offset": 0.0, "layer": payload_v},
                {"track_name": "A1 Audio", "offset": 0.0, "layer": payload_a},
            ],
            "duration": 1.5,
            "linked": True,
        }
        v_mid = _video("v_mid", 1.0, 4.0, source_start=1.0)
        v_tail = _video("v_tail", 5.0, 6.0)
        a_mid = _audio("a_mid", 1.0, 4.0, source_start=1.0)
        a_tail = _audio("a_tail", 5.0, 6.0)
        tracks = [
            _track("V1 Video", [v_mid, v_tail]),
            _track("A1 Audio", [a_mid, a_tail], layer_type=LayerType.AUDIO),
        ]
        original_ids = {v_mid.id, v_tail.id, a_mid.id, a_tail.id}

        result = paste_source_clips(tracks, clipboard, 2.0, True)

        self.assertEqual(set(result), {"V1 Video", "A1 Audio"})
        expected_spans = [(1.0, 2.0), (2.0, 3.5), (3.5, 5.5), (6.5, 7.5)]
        for name in ("V1 Video", "A1 Audio"):
            layers = result[name]
            self.assertEqual(_spans(layers), expected_spans)
            pasted = layers[1]
            self.assertNotIn(pasted.id, original_ids)
            self.assertIsNotNone(re.fullmatch(r"[0-9a-f]{12}", pasted.id))
            self.assertFalse(pasted.locked)
            self.assertAlmostEqual(pasted.source_start, 3.0, places=6)
            # The split remainder shifted right while preserving source_start.
            remainder = layers[2]
            self.assertAlmostEqual(remainder.source_start, 2.0, places=6)
            self.assertAlmostEqual(remainder.metadata["source_start"], 2.0, places=6)
        self.assertNotEqual(result["V1 Video"][1].id, result["A1 Audio"][1].id)

    def test_duplicate_pastes_immediately_after_max_end_of_selection(self):
        v1 = _video("v1", 0.0, 2.0)
        v2 = _video("v2", 2.0, 5.0)
        a1 = _audio("a1", 0.0, 2.0)
        a2 = _audio("a2", 2.0, 5.0)
        tracks = [
            _track("V1 Video", [v1, v2]),
            _track("A1 Audio", [a1, a2], layer_type=LayerType.AUDIO),
        ]

        result = duplicate_source_clips(tracks, {v1.id}, True)

        expected = [(0.0, 2.0), (2.0, 4.0), (4.0, 7.0)]
        for name in ("V1 Video", "A1 Audio"):
            layers = result[name]
            self.assertEqual(_spans(layers), expected)
            duplicate = layers[1]
            self.assertEqual(duplicate.id not in {"v1", "v2", "a1", "a2"}, True)
            self.assertIsNotNone(re.fullmatch(r"[0-9a-f]{12}", duplicate.id))
            self.assertFalse(duplicate.locked)
            self.assertEqual(layers[2].id, "v2" if name == "V1 Video" else "a2")

        # Multi-clip selection uses max end (5.0), preserving relative offsets.
        v_track = _track("V1 Video", [_video("x1", 1.0, 2.0), _video("x2", 4.0, 5.0)])
        multi = duplicate_source_clips([v_track], {"x1", "x2"}, False)
        self.assertEqual(
            _spans(multi["V1 Video"]),
            [(1.0, 2.0), (4.0, 5.0), (5.0, 6.0), (8.0, 9.0)],
        )

    def test_paste_raises_for_locked_target_track_or_pushed_downstream_clip(self):
        clipboard = {
            "items": [{"track_name": "V1 Video", "offset": 0.0, "layer": _video("src", 0.0, 1.0)}],
            "duration": 1.0,
            "linked": False,
        }
        locked_track = _track("V1 Video", [_video("existing", 0.0, 1.0)], locked=True)
        with self.assertRaises(ValueError):
            paste_source_clips([locked_track], clipboard, 2.0, False)

        downstream_locked = _track("V1 Video", [
            _video("existing", 0.0, 1.0),
            _video("down_locked", 2.0, 3.0, locked=True),
        ])
        with self.assertRaises(ValueError):
            paste_source_clips([downstream_locked], clipboard, 1.5, False)

        split_locked = _track("V1 Video", [_video("cover", 0.0, 3.0, locked=True)])
        with self.assertRaises(ValueError):
            paste_source_clips([split_locked], clipboard, 1.0, False)


class RippleDeleteTests(unittest.TestCase):
    def _three_clip_tracks(self):
        v_layers = [
            _video("v0", 0.0, 2.0, source_start=0.0),
            _video("v1", 2.0, 4.0, source_start=2.0),
            _video("v2", 4.0, 6.0, source_start=4.0),
        ]
        a_layers = [
            _audio("a0", 0.0, 2.0, source_start=0.0),
            _audio("a1", 2.0, 4.0, source_start=2.0),
            _audio("a2", 4.0, 6.0, source_start=4.0),
        ]
        return [
            _track("V1 Video", v_layers),
            _track("A1 Audio", a_layers, layer_type=LayerType.AUDIO),
        ]

    def test_ripple_delete_removes_range_and_shifts_downstream_v1_a1(self):
        tracks = self._three_clip_tracks()
        affected, intervals = ripple_delete_sources(tracks, {"v1"}, True)
        self.assertEqual(intervals, [(2.0, 4.0)])
        self.assertEqual(set(affected), {"V1 Video", "A1 Audio"})
        for name in ("V1 Video", "A1 Audio"):
            layers = affected[name]
            self.assertEqual(_spans(layers), [(0.0, 2.0), (2.0, 4.0)])
            self.assertAlmostEqual(layers[1].source_start, 4.0, places=6)
            self.assertAlmostEqual(layers[1].metadata["source_start"], 4.0, places=6)

    def test_ripple_delete_partitions_linked_partner_spanning_beyond(self):
        selected = _video("sel", 2.0, 4.0, source_start=2.0)
        partner = _audio("partner", 1.0, 5.0, source_start=0.0)
        tracks = [
            _track("V1 Video", [selected]),
            _track("A1 Audio", [partner], layer_type=LayerType.AUDIO),
        ]
        affected, intervals = ripple_delete_sources(tracks, {"sel"}, True)
        self.assertEqual(intervals, [(2.0, 4.0)])
        self.assertEqual(affected["V1 Video"], [])
        a_layers = affected["A1 Audio"]
        self.assertEqual(_spans(a_layers), [(1.0, 2.0), (2.0, 3.0)])
        self.assertAlmostEqual(a_layers[0].source_start, 0.0, places=6)
        self.assertAlmostEqual(a_layers[1].source_start, 3.0, places=6)
        self.assertAlmostEqual(a_layers[1].metadata["source_start"], 3.0, places=6)

    def test_ripple_delete_raises_for_locked_affected_or_downstream_items(self):
        # Locked affected track.
        v_track = _track("V1 Video", [_video("v0", 0.0, 2.0)], locked=True)
        a_track = _track("A1 Audio", [_audio("a0", 0.0, 2.0)], layer_type=LayerType.AUDIO)
        with self.assertRaises(ValueError):
            ripple_delete_sources([v_track, a_track], {"v0"}, True)

        # Locked affected clip.
        v_track = _track("V1 Video", [_video("v0", 0.0, 2.0, locked=True)])
        a_track = _track("A1 Audio", [_audio("a0", 0.0, 2.0)], layer_type=LayerType.AUDIO)
        with self.assertRaises(ValueError):
            ripple_delete_sources([v_track, a_track], {"v0"}, True)

        # Locked downstream track.
        v_track = _track("V1 Video", [_video("v0", 0.0, 2.0)])
        a_track = _track(
            "A1 Audio",
            [_audio("a0", 0.0, 2.0), _audio("a1", 4.0, 6.0)],
            locked=True, layer_type=LayerType.AUDIO,
        )
        with self.assertRaises(ValueError):
            ripple_delete_sources([v_track, a_track], {"v0"}, True)

        # Locked downstream clip on the linked partner track.
        v_track = _track("V1 Video", [_video("v0", 0.0, 2.0)])
        a_track = _track(
            "A1 Audio",
            [_audio("a0", 0.0, 2.0), _audio("a1", 4.0, 6.0, locked=True)],
            layer_type=LayerType.AUDIO,
        )
        with self.assertRaises(ValueError):
            ripple_delete_sources([v_track, a_track], {"v0"}, True)

    def test_auxiliary_ripple_delete_shifts_trims_drops_and_skips_locked(self):
        deleted = [(2.0, 4.0)]
        v1 = _track("V1 Video", [_video("v1", 0.0, 6.0)])
        a1 = _track("A1 Audio", [_audio("a1", 0.0, 6.0)], layer_type=LayerType.AUDIO)
        subs = _track(
            "S1 Subtitles",
            [
                _subtitle("sb", 0.5, 1.5),
                _subtitle("ss", 1.0, 3.0),
                _subtitle("si", 2.5, 3.5),
                _subtitle("sa", 5.0, 6.0),
            ],
            layer_type=LayerType.SUBTITLE,
        )
        tts = _track(
            "TTS",
            [
                _audio("tspan", 1.0, 4.5),
                _audio("tinside", 2.2, 3.8),
                _audio("tafter", 5.0, 7.0),
            ],
            layer_type=LayerType.AUDIO,
        )
        blur = _track(
            "B1 Blur",
            [_blur("bspan", 0.0, 5.0), _blur("bafter", 6.0, 7.0)],
            layer_type=LayerType.BLUR,
        )
        overlay = _track(
            "T2 Overlay",
            [_text("otext_after", 5.0, 6.0), _text("otext_inside", 3.0, 4.0)],
            layer_type=LayerType.TEXT,
        )
        locked_track_layer = _text("locked_track_layer", 2.5, 3.5)
        locked_track = _track("T3 Locked", [locked_track_layer], locked=True, layer_type=LayerType.TEXT)
        locked_layer = _text("locked_layer", 2.5, 3.5, locked=True)
        mixed = _track(
            "T4 Mixed",
            [locked_layer, _text("unlocked_inside", 2.2, 2.8), _text("unlocked_after", 5.0, 6.0)],
            layer_type=LayerType.TEXT,
        )
        locked_only_layer = _text("locked_only_layer", 3.0, 3.5, locked=True)
        locked_only = _track("T5 LockedOnly", [locked_only_layer], layer_type=LayerType.TEXT)
        static = _track("T6 Static", [_text("static_layer", 0.0, 1.0)], layer_type=LayerType.TEXT)

        tracks = [v1, a1, subs, tts, blur, overlay, locked_track, mixed, locked_only, static]
        result = apply_ripple_delete_to_auxiliary_tracks(tracks, deleted)

        self.assertEqual(
            set(result),
            {"S1 Subtitles", "TTS", "B1 Blur", "T2 Overlay", "T4 Mixed"},
        )
        self.assertTrue(set(SOURCE_TRACKS).isdisjoint(result))
        self.assertNotIn("T3 Locked", result)
        self.assertNotIn("T5 LockedOnly", result)
        self.assertNotIn("T6 Static", result)

        subs_by_id = {layer.id: layer for layer in result["S1 Subtitles"]}
        self.assertEqual(set(subs_by_id), {"sb", "ss", "sa"})
        self.assertAlmostEqual(subs_by_id["sb"].start, 0.5, places=6)
        self.assertAlmostEqual(subs_by_id["sb"].end, 1.5, places=6)
        self.assertAlmostEqual(subs_by_id["ss"].start, 1.0, places=6)
        self.assertAlmostEqual(subs_by_id["ss"].end, 2.0, places=6)
        self.assertAlmostEqual(subs_by_id["sa"].start, 3.0, places=6)
        self.assertAlmostEqual(subs_by_id["sa"].end, 4.0, places=6)

        tts_by_id = {layer.id: layer for layer in result["TTS"]}
        self.assertEqual(set(tts_by_id), {"tspan", "tafter"})
        self.assertEqual(_spans([tts_by_id["tspan"], tts_by_id["tafter"]]), [(1.0, 2.5), (3.0, 5.0)])
        self.assertEqual(set(layer.id for layer in result["B1 Blur"]), {"bspan", "bafter"})
        self.assertEqual(_spans(result["B1 Blur"]), [(0.0, 3.0), (4.0, 5.0)])
        self.assertEqual(set(layer.id for layer in result["T2 Overlay"]), {"otext_after"})
        self.assertEqual(_spans(result["T2 Overlay"]), [(3.0, 4.0)])

        mixed_by_id = {layer.id: layer for layer in result["T4 Mixed"]}
        self.assertEqual(set(mixed_by_id), {"locked_layer", "unlocked_after"})
        self.assertAlmostEqual(mixed_by_id["locked_layer"].start, 2.5, places=6)
        self.assertAlmostEqual(mixed_by_id["locked_layer"].end, 3.5, places=6)
        self.assertTrue(mixed_by_id["locked_layer"].locked)
        self.assertEqual(_spans([mixed_by_id["unlocked_after"]]), [(3.0, 4.0)])

        # Locked tracks/layers and untouched tracks remain unchanged.
        self.assertEqual((locked_track_layer.start, locked_track_layer.end), (2.5, 3.5))
        self.assertEqual((locked_only_layer.start, locked_only_layer.end), (3.0, 3.5))
        self.assertTrue(locked_track.locked)
        self.assertEqual((static.layers[0].start, static.layers[0].end), (0.0, 1.0))
        # Input tracks were not mutated.
        self.assertEqual((subs.layers[1].start, subs.layers[1].end), (1.0, 3.0))
        self.assertEqual((blur.layers[1].start, blur.layers[1].end), (6.0, 7.0))

    def test_segments_ripple_delete_preserves_tts_metadata_and_locked_segments(self):
        segments = [
            {"start": 0.5, "end": 1.5, "text": "Before", "audio_path": "tts/before.wav", "translation": "Before"},
            {"start": 1.0, "end": 3.0, "text": "Span", "audio_path": "tts/span.wav", "translation": "Span"},
            {"start": 2.5, "end": 3.5, "text": "Inside", "audio_path": "tts/inside.wav", "translation": "Inside"},
            {"start": 5.0, "end": 6.0, "text": "After", "audio_path": "tts/after.wav", "translation": "After"},
            {
                "start": 2.5, "end": 3.5, "text": "Locked", "locked": True,
                "audio_path": "tts/locked.wav", "translation": "Locked",
            },
            {"start": 5.0, "end": 6.0, "text": "LockedAfter", "locked": True},
        ]
        original = deepcopy(segments)

        result = apply_ripple_delete_to_segments(segments, [(2.0, 4.0)])

        self.assertEqual([seg["text"] for seg in result], ["Before", "Span", "After", "Locked", "LockedAfter"])
        by_text = {seg["text"]: seg for seg in result}
        self.assertEqual((by_text["Before"]["start"], by_text["Before"]["end"]), (0.5, 1.5))
        self.assertEqual((by_text["Span"]["start"], by_text["Span"]["end"]), (1.0, 2.0))
        self.assertEqual(by_text["Span"]["audio_path"], "tts/span.wav")
        self.assertEqual(by_text["Span"]["translation"], "Span")
        self.assertEqual((by_text["After"]["start"], by_text["After"]["end"]), (3.0, 4.0))
        self.assertEqual(by_text["After"]["audio_path"], "tts/after.wav")
        self.assertEqual(by_text["After"]["translation"], "After")
        self.assertEqual((by_text["Locked"]["start"], by_text["Locked"]["end"]), (2.5, 3.5))
        self.assertTrue(by_text["Locked"]["locked"])
        self.assertEqual(by_text["Locked"]["audio_path"], "tts/locked.wav")
        self.assertEqual((by_text["LockedAfter"]["start"], by_text["LockedAfter"]["end"]), (5.0, 6.0))
        self.assertEqual(segments, original)
        self.assertIsNot(result[0], segments[0])

        empty = apply_ripple_delete_to_segments(segments, [])
        self.assertEqual(empty, segments)
        self.assertIsNot(empty[0], segments[0])


class SourceEditControllerSequenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import test_performance_queue as harness
        cls.harness = harness
        harness.PerformanceQueueTests.setUpClass()

    @classmethod
    def tearDownClass(cls):
        cls.harness.PerformanceQueueTests.tearDownClass()

    def setUp(self):
        host = self.harness.PerformanceQueueTests()
        host.setUp()
        self.addCleanup(host.tearDown)
        self.path = host.source()
        self.gui = host.editor(self.path)
        self.tl = self.gui.timeline
        self.ed = self.gui.source_edits
        self.v_track, self.a_track = self.ed.tracks()

    def _snapshot(self):
        model = self.tl._timeline
        source = {}
        for track in self.ed.tracks():
            source[track.name] = {
                "locked": bool(track.locked),
                "layers": [deepcopy(layer.to_dict()) for layer in track.layers],
            }
        aux = {}
        for track in model.tracks:
            if track.name in SOURCE_TRACKS:
                continue
            aux[track.name] = {
                "locked": bool(track.locked),
                "layers": [deepcopy(layer.to_dict()) for layer in track.layers],
            }
        return {
            "source": source,
            "aux": aux,
            "segments": deepcopy(self.gui.current_segments),
            "translated": deepcopy(self.gui.current_translated_segments),
            "edited": bool(self.tl.source_tracks_edited),
            "selected": self.tl._selected_layer_id,
            "plan": self.ed.plan(),
            "duration": self.tl._duration,
            "model_duration": model.duration,
        }

    def _prepare_sequence(self):
        self.tl._base_video_duration = 6.0
        self.tl._duration = 8.0
        self.tl._timeline.duration = 8.0
        self.tl._timeline.media_sources = {
            "primary": {"path": str(self.path), "label": os.path.basename(str(self.path)), "duration": 6.0}
        }
        self.v_track.locked = False
        self.a_track.locked = False
        for track in (self.v_track, self.a_track):
            self.assertEqual(len(track.layers), 1)
            clip = track.layers[0]
            clip.start = 0.0
            clip.end = 6.0
            clip.source_start = 0.0
            clip.locked = False
            clip.source = str(self.path)
            clip.source_id = "primary"
            clip.metadata = {
                "source_start": 0.0,
                "source_id": "primary",
                "source_path": str(self.path),
            }

        self.blur_track = Track(
            name="B1 Blur",
            type=LayerType.BLUR,
            layers=[
                BlurLayer(id="blur_inside", name="BI", start=2.0, end=4.0),
                BlurLayer(id="blur_span", name="BS", start=0.5, end=2.0),
                BlurLayer(id="blur_after", name="BA", start=7.0, end=8.0),
            ],
        )
        self.locked_track = Track(
            name="T1 Locked",
            type=LayerType.TEXT,
            locked=True,
            layers=[TextLayer(id="locked_track_layer", name="LT", text="Locked", start=2.0, end=3.0)],
        )
        self.mixed_track = Track(
            name="T2 Mixed",
            type=LayerType.TEXT,
            layers=[
                TextLayer(id="locked_layer", name="LL", text="LockedLayer", start=4.5, end=5.0, locked=True),
                TextLayer(id="mixed_after", name="MA", text="After", start=7.0, end=8.0),
            ],
        )
        self.tl._timeline.tracks.extend([self.blur_track, self.locked_track, self.mixed_track])

        segments = [
            {"start": 0.0, "end": 1.0, "text": "Intro", "audio_path": "tts/intro.wav", "translation": "Intro"},
            {"start": 0.5, "end": 2.0, "text": "Span", "audio_path": "tts/span.wav", "translation": "Span"},
            {"start": 2.5, "end": 4.0, "text": "Inside", "audio_path": "tts/in.wav", "translation": "In"},
            {
                "start": 3.0, "end": 4.0, "text": "Locked", "locked": True,
                "audio_path": "tts/lock.wav", "translation": "Lock",
            },
            {"start": 7.0, "end": 8.0, "text": "Outro", "audio_path": "tts/out.wav", "translation": "Out"},
        ]
        self.gui.current_segments = deepcopy(segments)
        self.gui.current_translated_segments = [
            dict(seg, text="T:" + seg["text"], translation="TR:" + seg["translation"])
            for seg in segments
        ]
        self.gui._sync_segment_models_from_current_segments()

        self.v_id = self.v_track.layers[0].id
        self.tl._selected_layer_id = self.v_id
        self.tl._selected_layer_ids = {self.v_id}

    def test_trim_duplicate_ripple_delete_undo_redo_restores_exact_state(self):
        self._prepare_sequence()

        def unexpected_dialog(*args, **kwargs):
            raise AssertionError(f"Unexpected dialog: {args}")

        with patch.object(QMessageBox, "information", side_effect=unexpected_dialog):
            state0 = self._snapshot()

            self.assertTrue(self.ed.trim(self.v_id, "left", 1.5))
            state1 = self._snapshot()
            self.assertEqual(
                [(round(l.start, 3), round(l.end, 3), round(l.source_start, 3)) for l in self.v_track.layers],
                [(1.5, 6.0, 1.5)],
            )
            self.assertEqual(
                [(round(l.start, 3), round(l.end, 3), round(l.source_start, 3)) for l in self.a_track.layers],
                [(1.5, 6.0, 1.5)],
            )
            self.assertAlmostEqual(self.v_track.layers[0].metadata["source_start"], 1.5, places=6)

            self.assertTrue(self.ed.duplicate_selected())
            state2 = self._snapshot()
            for track in (self.v_track, self.a_track):
                self.assertEqual(_spans(track.layers), [(1.5, 6.0), (6.0, 10.5)])
                self.assertNotEqual(track.layers[1].id, track.layers[0].id)
                self.assertAlmostEqual(track.layers[1].source_start, 1.5, places=6)

            self.assertTrue(self.ed.ripple_delete(ids={self.v_id}))
            state3 = self._snapshot()

            # Ripple delete removes [1.5, 6.0] and shifts the duplicate left.
            for track in (self.v_track, self.a_track):
                self.assertEqual(_spans(track.layers), [(1.5, 6.0)])
                self.assertAlmostEqual(track.layers[0].start, 1.5, places=6)
                self.assertAlmostEqual(track.layers[0].source_start, 1.5, places=6)
                self.assertAlmostEqual(track.layers[0].metadata["source_start"], 1.5, places=6)

            # Unlocked blur trims/shifts and drops the layer fully inside the deletion.
            blur_by_id = {layer.id: layer for layer in self.blur_track.layers}
            self.assertEqual(set(blur_by_id), {"blur_span", "blur_after"})
            self.assertEqual(_spans([blur_by_id["blur_span"]]), [(0.5, 1.5)])
            self.assertEqual(_spans([blur_by_id["blur_after"]]), [(2.5, 3.5)])

            # Locked track, locked layer and locked segment stay untouched.
            self.assertTrue(self.locked_track.locked)
            self.assertEqual(_spans(self.locked_track.layers), [(2.0, 3.0)])
            mixed_by_id = {layer.id: layer for layer in self.mixed_track.layers}
            self.assertEqual(set(mixed_by_id), {"locked_layer", "mixed_after"})
            self.assertTrue(mixed_by_id["locked_layer"].locked)
            self.assertEqual(_spans([mixed_by_id["locked_layer"]]), [(4.5, 5.0)])
            self.assertEqual(_spans([mixed_by_id["mixed_after"]]), [(2.5, 3.5)])

            seg_by_text = {seg["text"]: seg for seg in self.gui.current_segments}
            self.assertEqual(set(seg_by_text), {"Intro", "Span", "Locked", "Outro"})
            self.assertEqual((seg_by_text["Span"]["start"], seg_by_text["Span"]["end"]), (0.5, 1.5))
            self.assertEqual(seg_by_text["Span"]["audio_path"], "tts/span.wav")
            self.assertEqual(seg_by_text["Span"]["translation"], "Span")
            self.assertEqual((seg_by_text["Outro"]["start"], seg_by_text["Outro"]["end"]), (2.5, 3.5))
            self.assertEqual(seg_by_text["Outro"]["audio_path"], "tts/out.wav")
            self.assertEqual(seg_by_text["Outro"]["translation"], "Out")
            self.assertEqual((seg_by_text["Locked"]["start"], seg_by_text["Locked"]["end"]), (3.0, 4.0))
            self.assertTrue(seg_by_text["Locked"]["locked"])
            self.assertEqual(seg_by_text["Locked"]["audio_path"], "tts/lock.wav")
            trans_by_text = {seg["text"]: seg for seg in self.gui.current_translated_segments}
            self.assertEqual(set(trans_by_text), {"T:Intro", "T:Span", "T:Locked", "T:Outro"})
            self.assertEqual((trans_by_text["T:Locked"]["start"], trans_by_text["T:Locked"]["end"]), (3.0, 4.0))
            self.assertTrue(trans_by_text["T:Locked"]["locked"])

            # Undo x3 walks ripple -> duplicate -> trim exactly.
            for expected in (state2, state1, state0):
                self.assertTrue(self.gui.undo_last_timeline_timing_edit())
                self.assertEqual(self._snapshot(), expected)
            self.assertEqual(len(self.v_track.layers), 1)
            self.assertAlmostEqual(self.v_track.layers[0].start, 0.0, places=6)
            self.assertAlmostEqual(self.v_track.layers[0].source_start, 0.0, places=6)
            self.assertFalse(self.tl.source_tracks_edited)
            self.assertEqual(self.ed.plan(), {})

            # Redo x3 walks trim -> duplicate -> ripple exactly.
            for expected in (state1, state2, state3):
                self.assertTrue(self.gui.redo_last_timeline_timing_edit())
                self.assertEqual(self._snapshot(), expected)


class EditorTimelineTrimSignalTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.timeline = EditorTimeline()
        self.timeline.resize(900, 350)
        self.timeline.set_video_source("original.mp4", 8)
        self.timeline.pixels_per_second = 100
        self.timeline.show()
        self.app.processEvents()
        self.addCleanup(self.timeline.close)
        self.video, self.audio = self.timeline._timeline.tracks
        self.clip = self.video.layers[0]

    def _point(self, seconds, track):
        index = self.timeline._timeline.tracks.index(track)
        y = self.timeline.RULER_HEIGHT + 15 + sum(
            self.timeline._track_heights[item.id]
            for item in self.timeline._timeline.tracks[:index]
        )
        x = self.timeline.CONTENT_LEFT_PAD + round(seconds * self.timeline.pixels_per_second)
        return QPoint(x, y)

    def _connect(self):
        trimmed, moved = [], []
        self.timeline.sourceTrimRequested.connect(lambda *args: trimmed.append(args))
        self.timeline.sourceMoveRequested.connect(lambda *args: moved.append(args))
        return trimmed, moved

    def _drag(self, start_seconds, end_seconds):
        viewport = self.timeline.viewport()
        QTest.mousePress(viewport, Qt.LeftButton, pos=self._point(start_seconds, self.video))
        QTest.mouseMove(viewport, self._point(end_seconds, self.video))
        QTest.mouseRelease(viewport, Qt.LeftButton, pos=self._point(end_seconds, self.video))

    def test_left_edge_drag_emits_source_trim_requested(self):
        trimmed, moved = self._connect()
        # Press near the left handle (within HANDLE_W of the bar's left edge).
        self._drag(0.02, 1.0)
        self.assertEqual(moved, [])
        self.assertEqual(len(trimmed), 1)
        layer_id, edge, new_time = trimmed[0]
        self.assertEqual(layer_id, self.clip.id)
        self.assertEqual(edge, "left")
        self.assertAlmostEqual(new_time, 1.0, places=3)

    def test_right_edge_drag_emits_source_trim_requested(self):
        trimmed, moved = self._connect()
        # Press just inside the right handle; the bar end is exclusive in hit-testing.
        self._drag(7.99, 6.5)
        self.assertEqual(moved, [])
        self.assertEqual(len(trimmed), 1)
        layer_id, edge, new_time = trimmed[0]
        self.assertEqual(layer_id, self.clip.id)
        self.assertEqual(edge, "right")
        self.assertAlmostEqual(new_time, 6.5, places=3)

    def test_body_drag_still_emits_source_move_requested(self):
        trimmed, moved = self._connect()
        self._drag(4.0, 5.0)
        self.assertEqual(trimmed, [])
        self.assertEqual(moved, [(self.clip.id, 1.0)])


if __name__ == "__main__":
    unittest.main()
