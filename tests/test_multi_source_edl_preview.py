"""Focused tests for multi-source zero-encode EDL preview and per-clip audio."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
for folder in (ROOT, ROOT / "app", ROOT / "ui", ROOT / "tests"):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))

import numpy as np
from PySide6.QtCore import QPoint
from PySide6.QtGui import QContextMenuEvent
from PySide6.QtWidgets import QApplication, QMenu

from app.runtime_paths import bin_path, subprocess_hidden_kwargs
from app.services import source_render as sr
from ui.controllers.source_edits import SourceEdits
from ui.main_window import VideoTranslatorGUI
from ui.utils.preview_audio import _PreviewAudioWorker
from ui.views.editor.timeline import EditorTimeline


class BuildMpvEdlMultiSourceTests(unittest.TestCase):
    def test_multi_source_plan_encodes_utf8_paths_with_spaces_and_gap_filler(self):
        primary = "C:/Media/Cảnh 1.mp4"
        secondary = "C:/Media/Cảnh hai.mp4"
        filler_path = "C:/Cache/black filler.mp4"
        plan = {
            "duration": 5.0,
            "video": [
                {"start": 0.0, "end": 2.0, "source_start": 1.0},
                {"start": 3.0, "end": 5.0, "source_start": 0.25, "source_id": "src_b"},
            ],
            "audio": [],
            "sources": {"primary": primary, "src_b": secondary},
        }
        with patch("app.services.source_render.ensure_black_filler", return_value=filler_path) as filler:
            edl = sr.build_mpv_edl(primary, plan, "unused-cache")

        filler.assert_called_once_with(primary, "unused-cache")
        self.assertTrue(edl.startswith("edl://!no_chapters;"))
        entries = edl.split(";", 1)[1].split(";")
        expected = [
            f"%{len(primary.encode('utf-8'))}%{primary},1.000000,2.000000",
            f"%{len(filler_path.encode('utf-8'))}%{filler_path},0,1.000000",
            f"%{len(secondary.encode('utf-8'))}%{secondary},0.250000,2.000000",
        ]
        self.assertEqual(entries, expected)

    def test_missing_source_and_unsupported_features_return_empty(self):
        primary = "source.mp4"
        secondary = "clip_b.mp4"
        base_video = [
            {"start": 0.0, "end": 2.0, "source_start": 0.0},
            {"start": 2.0, "end": 4.0, "source_start": 0.0, "source_id": "src_b"},
        ]

        def plan(video=None, include_secondary_source=True):
            sources = {"primary": primary}
            if include_secondary_source:
                sources["src_b"] = secondary
            return {
                "duration": 4.0,
                "video": video if video is not None else [dict(clip) for clip in base_video],
                "audio": [],
                "sources": sources,
            }

        # Sanity: the baseline multi-source plan is supported.
        self.assertTrue(sr.build_mpv_edl(primary, plan(), "unused-cache").startswith("edl://!no_chapters;"))

        with self.subTest("missing secondary source"):
            self.assertEqual(sr.build_mpv_edl(primary, plan(include_secondary_source=False), "unused-cache"), "")
            no_sources_key = plan()
            no_sources_key.pop("sources")
            self.assertEqual(sr.build_mpv_edl(primary, no_sources_key, "unused-cache"), "")

        with self.subTest("speed"):
            video = [dict(base_video[0], speed=1.5), dict(base_video[1])]
            self.assertEqual(sr.build_mpv_edl(primary, plan(video), "unused-cache"), "")

        with self.subTest("freeze"):
            video = [dict(base_video[0]), dict(base_video[1], freeze=True)]
            self.assertEqual(sr.build_mpv_edl(primary, plan(video), "unused-cache"), "")

        with self.subTest("transform"):
            video = [
                dict(base_video[0]),
                dict(base_video[1], transform={
                    "x": 0.0, "y": 0.0, "scale_x": 1.0, "scale_y": 1.0,
                    "rotation": 0.0, "flip_h": True, "flip_v": False,
                }),
            ]
            self.assertEqual(sr.build_mpv_edl(primary, plan(video), "unused-cache"), "")

        with self.subTest("transition"):
            video = [
                dict(base_video[0]),
                dict(base_video[1], transition={"type": "fade", "duration": 0.4}),
            ]
            self.assertEqual(sr.build_mpv_edl(primary, plan(video), "unused-cache"), "")


class _DummyStatusBar:
    def __init__(self):
        self.messages = []
        self.cleared = 0

    def showMessage(self, text, *_args):
        self.messages.append(text)

    def clearMessage(self):
        self.cleared += 1


class _DirectPreviewGui:
    def __init__(self, source_path, temp_dir):
        self.performance_mode = False
        self.video_path_edit = SimpleNamespace(text=lambda: source_path)
        self.media_player = SimpleNamespace(
            backend_name="mpv",
            _native_audio_active=True,
            _native_audio_initializing=False,
            _native_audio_engine=object(),
        )
        self.timeline = SimpleNamespace(
            source_tracks_edited=True,
            _timeline=SimpleNamespace(tracks=[]),
        )
        self._status_bar = _DummyStatusBar()
        self.logs = []
        self.applied = 0
        self.last_preview_video_path = "stale"
        self._temp_dir = temp_dir

    def statusBar(self):
        return self._status_bar

    def get_project_temp_dir(self, _name):
        return self._temp_dir

    def log(self, message):
        self.logs.append(message)

    def _apply_preview_audio_track_selection(self):
        self.applied += 1


class SourceEditsMultiSourceDirectPreviewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_prepare_multi_source_mpv_audio_uses_direct_edl_without_ffmpeg_encode(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            primary = Path(temp_dir) / "Cảnh chính.mp4"
            secondary = Path(temp_dir) / "Cảnh hai.mp4"
            primary.write_bytes(b"primary")
            secondary.write_bytes(b"secondary")
            plan = {
                "duration": 4.0,
                "video": [
                    {"start": 0.0, "end": 2.0, "source_start": 0.0},
                    {"start": 2.0, "end": 4.0, "source_start": 0.5, "source_id": "src_b"},
                ],
                "audio": [
                    {"start": 0.0, "end": 2.0, "source_start": 0.0},
                    {"start": 2.0, "end": 4.0, "source_start": 0.5, "source_id": "src_b"},
                ],
                "sources": {"primary": str(primary), "src_b": str(secondary)},
            }
            gui = _DirectPreviewGui(str(primary), temp_dir)
            edits = SourceEdits.__new__(SourceEdits)
            edits.gui = gui
            edits._plan = plan
            edits._generation = 1
            edits._backend_wait = 0
            edits._running = False
            edits._pending = False
            edits.proxy = ""
            edits.audio_proxy = ""
            edits.edl_uri = ""
            edits.direct_preview = False
            edits._timer = SimpleNamespace(start=lambda _ms: None, stop=lambda: None)

            with patch(
                "ui.controllers.source_edits.QThreadPool.globalInstance",
                side_effect=AssertionError("FFmpeg proxy thread pool must not start"),
            ) as pool, patch(
                "ui.controllers.source_edits._PreparePreview",
                side_effect=AssertionError("FFmpeg proxy encode must not start"),
            ):
                edits._prepare()

            pool.assert_not_called()
            self.assertTrue(edits.direct_preview)
            self.assertEqual(edits.proxy, "")
            self.assertEqual(edits.audio_proxy, "")
            self.assertTrue(edits.edl_uri.startswith("edl://!no_chapters;"))
            self.assertIn(sr._edl_encode(str(primary)), edits.edl_uri)
            self.assertIn(sr._edl_encode(str(secondary)), edits.edl_uri)
            self.assertEqual(gui.applied, 1)
            self.assertEqual(gui.logs, [])


class _ThumbnailSignatureHost:
    _normalize_local_file_path = VideoTranslatorGUI._normalize_local_file_path
    _timeline_thumbnail_request_signature = VideoTranslatorGUI._timeline_thumbnail_request_signature

    def __init__(self, timeline, video_path):
        self.timeline = timeline
        self.video_path_edit = SimpleNamespace(text=lambda: str(video_path))


class PreviewAudioSelectionAndSignatureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _make_gui(self, primary_path, secondary_path, plan):
        gui = MagicMock()
        gui._preview_audio_track_switching = False
        gui._project_audio_switching = False
        gui._preview_audio_track_mode = "dubbed"
        gui._preview_video_has_burned_subtitles = False
        gui.last_preview_video_path = ""
        gui.video_time_warps = []
        gui.media_player = MagicMock()
        gui.media_player._native_audio_active = True
        gui.media_player._native_audio_initializing = False
        gui.media_player._native_audio_engine = object()
        gui.media_player._source_path = ""
        gui.media_player.position.return_value = 0
        gui.media_player.is_playing.return_value = False
        gui._resolve_preview_original_video_path.return_value = primary_path
        gui._resolve_preview_original_audio_path.return_value = primary_path
        gui._resolve_preview_voice_only_audio_path.return_value = ""
        gui._preferred_preview_audio_track_mode.return_value = "dubbed"
        gui._music_audio_tracks.return_value = []
        gui._compute_audio_track_volume.return_value = 100.0
        gui._get_audio_track_gain_db.return_value = 0.0
        gui._audio_total_duration_ms.return_value = 6000
        gui._is_audio_track_muted.return_value = False
        gui._normalize_local_file_path.side_effect = lambda value: value
        gui._timeline_waveform_cache_key = "wf"
        gui._timeline_video_thumb_cache_key = "th"
        gui._timeline_waveform_request_signature.return_value = "wf"
        gui._timeline_thumbnail_request_signature.return_value = "th"
        gui.source_edits = SimpleNamespace(
            direct_preview=True,
            edl_uri="edl://!no_chapters;dummy",
            proxy="",
            audio_proxy="",
            _plan=plan,
        )
        return gui

    def test_apply_preview_audio_track_selection_resolves_per_clip_audio_and_gain(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            primary = str(Path(temp_dir) / "primary.mp4")
            secondary = str(Path(temp_dir) / "secondary.mp4")
            Path(primary).write_bytes(b"primary")
            Path(secondary).write_bytes(b"secondary")
            plan = {
                "duration": 6.0,
                "video": [
                    {"start": 0.0, "end": 2.0, "source_start": 0.0},
                    {"start": 2.0, "end": 4.0, "source_start": 0.5, "source_id": "src_b"},
                ],
                "audio": [
                    {"start": 0.0, "end": 2.0, "source_start": 0.0, "volume": 1.0, "muted": False},
                    {"start": 2.0, "end": 4.0, "source_start": 0.5, "source_id": "src_b",
                     "volume": 0.5, "muted": False},
                    {"start": 4.0, "end": 5.0, "source_start": 1.0, "source_id": "src_b",
                     "volume": 2.0, "freeze": True},
                    {"start": 5.0, "end": 6.0, "source_start": 0.0, "source_id": "missing"},
                ],
                "sources": {"primary": primary, "src_b": secondary},
            }
            gui = self._make_gui(primary, secondary, plan)
            VideoTranslatorGUI._apply_preview_audio_track_selection(gui)

        gui.media_player.set_audio_tracks_snapshot.assert_called_once()
        snapshot = gui.media_player.set_audio_tracks_snapshot.call_args[0][0]
        self.assertEqual(len(snapshot), 3)
        self.assertEqual([t["path"] for t in snapshot], [primary, secondary, secondary])
        self.assertEqual([t["clip_gain"] for t in snapshot], [1.0, 0.5, 2.0])
        self.assertEqual([t["clip_muted"] for t in snapshot], [False, False, True])
        self.assertEqual([t["start"] for t in snapshot], [0.0, 2.0, 4.0])
        self.assertEqual([t["end"] for t in snapshot], [2.0, 4.0, 5.0])
        self.assertEqual([t["source_start"] for t in snapshot], [0.0, 0.5, 1.0])
        for track in snapshot:
            self.assertEqual(track["id"], "A1 Audio")
            self.assertEqual(track["volume"], 100.0)
            self.assertFalse(track["muted"])
            self.assertTrue(track["is_original_video"])
            self.assertTrue(track["source_edit"])
            self.assertEqual(track["timeline_end"], 6.0)

    def test_thumbnail_signature_stable_when_source_tracks_edited_duration_grows(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            primary = os.path.join(temp_dir, "primary.mp4")
            with open(primary, "wb") as handle:
                handle.write(b"primary")
            timeline = SimpleNamespace(
                source_tracks_edited=True,
                _base_video_duration=4.0,
                duration=4000,
            )
            host = _ThumbnailSignatureHost(timeline, primary)
            base_signature = host._timeline_thumbnail_request_signature()
            self.assertIsNotNone(base_signature)

            timeline.duration = 7500
            grown_signature = host._timeline_thumbnail_request_signature()
            self.assertEqual(grown_signature, base_signature)

            # Without a positive base duration, source-edited timelines fall
            # back to the live duration.
            timeline._base_video_duration = 0.0
            timeline.duration = 9000
            fallback_signature = host._timeline_thumbnail_request_signature()
            self.assertIsNotNone(fallback_signature)
            self.assertNotEqual(fallback_signature, base_signature)


class PreviewAudioWorkerClipGainTests(unittest.TestCase):
    def test_set_tracks_and_set_track_gain_respect_clip_gain_and_clip_muted(self):
        import soundfile as sf

        sr_rate = 16000
        with tempfile.TemporaryDirectory() as temp_dir:
            path_a = os.path.join(temp_dir, "clip_a.wav")
            path_b = os.path.join(temp_dir, "clip_b.wav")
            timeline = np.linspace(0.0, 1.0, sr_rate, endpoint=False, dtype=np.float32)
            wave = (0.4 * np.sin(2.0 * np.pi * 440.0 * timeline)).astype(np.float32)
            sf.write(path_a, wave, sr_rate, format="WAV", subtype="FLOAT")
            sf.write(path_b, wave, sr_rate, format="WAV", subtype="FLOAT")
            worker = _PreviewAudioWorker()
            worker.internal_sr = sr_rate
            worker.block_size = 160
            try:
                tracks = [
                    {"id": "A1 Audio", "path": path_a, "start": 0.0, "end": 1.0,
                     "source_start": 0.0, "volume": 100.0, "muted": False,
                     "clip_gain": 0.5, "clip_muted": False,
                     "is_original_video": True, "source_edit": True, "timeline_end": 2.0},
                    {"id": "A1 Audio", "path": path_b, "start": 1.0, "end": 2.0,
                     "source_start": 0.0, "volume": 100.0, "muted": False,
                     "clip_gain": 2.0, "clip_muted": True,
                     "is_original_video": True, "source_edit": True, "timeline_end": 2.0},
                ]
                worker.set_tracks(tracks)
                self.assertEqual(worker._tracks[0]["clip_gain"], 0.5)
                self.assertFalse(worker._tracks[0]["clip_muted"])
                self.assertAlmostEqual(worker._tracks[0]["target_gain"], 0.5)
                self.assertEqual(worker._tracks[1]["clip_gain"], 2.0)
                self.assertTrue(worker._tracks[1]["clip_muted"])
                self.assertEqual(worker._tracks[1]["target_gain"], 0.0)

                block_a = worker._read_mixed_block(0)
                block_b = worker._read_mixed_block(sr_rate)
                max_a = float(np.max(np.abs(block_a)))
                self.assertGreater(max_a, 0.1)
                self.assertLess(max_a, 0.3)
                self.assertLess(float(np.max(np.abs(block_b))), 1e-6)

                worker.set_track_gain("A1 Audio", 0.8, False)
                self.assertFalse(worker._tracks[0]["muted"])
                self.assertAlmostEqual(worker._tracks[0]["target_gain"], 0.4)
                self.assertFalse(worker._tracks[1]["muted"])
                self.assertTrue(worker._tracks[1]["clip_muted"])
                self.assertEqual(worker._tracks[1]["target_gain"], 0.0)

                worker.set_track_gain("A1 Audio", 1.0, True)
                self.assertTrue(all(t["muted"] and t["target_gain"] == 0.0 for t in worker._tracks))

                worker.set_track_gain("A1 Audio", 0.8, False)
                self.assertAlmostEqual(worker._tracks[0]["target_gain"], 0.4)
                self.assertEqual(worker._tracks[1]["target_gain"], 0.0)

                # Smooth gain preservation matches by (id, path, start_ms) first,
                # so two clips sharing A1 Audio do not cross-contaminate.
                worker._tracks[0]["current_gain"] = 0.25
                worker._tracks[1]["current_gain"] = 0.75
                reordered = [
                    dict(tracks[1], clip_gain=1.0, clip_muted=False),
                    dict(tracks[0], clip_gain=1.0, clip_muted=False),
                ]
                worker.set_tracks(reordered)
                self.assertEqual(worker._tracks[0]["path"], path_b)
                self.assertAlmostEqual(worker._tracks[0]["current_gain"], 0.75)
                self.assertEqual(worker._tracks[1]["path"], path_a)
                self.assertAlmostEqual(worker._tracks[1]["current_gain"], 0.25)

                # Fallback to id-only matching when the same clip moves to a new start.
                worker.set_tracks([dict(tracks[0], clip_gain=1.0, clip_muted=False)])
                worker._tracks[0]["current_gain"] = 0.4
                worker.set_tracks([dict(tracks[0], start=0.5, clip_gain=1.0, clip_muted=False)])
                self.assertEqual(worker._tracks[0]["start_ms"], 500)
                self.assertAlmostEqual(worker._tracks[0]["current_gain"], 0.4)
            finally:
                worker.close()


class _NonBlockingMenu(QMenu):
    exec_calls = []

    def exec(self, *args, **kwargs):
        _NonBlockingMenu.exec_calls.append(args)
        return None


class TimelineContextMenuSelectionTests(unittest.TestCase):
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

    def _point(self, seconds, track):
        index = self.timeline._timeline.tracks.index(track)
        y = self.timeline.RULER_HEIGHT + 15 + sum(
            self.timeline._track_heights[item.id]
            for item in self.timeline._timeline.tracks[:index]
        )
        x = self.timeline.CONTENT_LEFT_PAD + round(seconds * self.timeline.pixels_per_second)
        return x, y

    def _right_click(self, seconds, track):
        x, y = self._point(seconds, track)
        event = QContextMenuEvent(QContextMenuEvent.Mouse, QPoint(x, y), QPoint(x, y))
        _NonBlockingMenu.exec_calls.clear()
        with patch("ui.views.editor.timeline.QMenu", _NonBlockingMenu):
            self.timeline.contextMenuEvent(event)
        return list(_NonBlockingMenu.exec_calls)

    def test_right_click_auto_selects_unselected_clip(self):
        video_id = self.video.layers[0].id
        audio_id = self.audio.layers[0].id
        self.timeline._selected_layer_id = audio_id
        emitted = []
        self.timeline.layerSelected.connect(emitted.append)

        exec_calls = self._right_click(2.0, self.video)

        self.assertEqual(len(exec_calls), 1)
        self.assertEqual(self.timeline._selected_layer_id, video_id)
        self.assertEqual(self.timeline._selected_layer_ids, {video_id})
        self.assertEqual(emitted, [video_id])

    def test_right_click_on_already_selected_clip_preserves_multi_selection(self):
        video_id = self.video.layers[0].id
        audio_id = self.audio.layers[0].id
        self.timeline._selected_layer_id = video_id
        self.timeline._selected_layer_ids.add(audio_id)
        emitted = []
        self.timeline.layerSelected.connect(emitted.append)

        exec_calls = self._right_click(2.0, self.video)

        self.assertEqual(len(exec_calls), 1)
        self.assertEqual(self.timeline._selected_layer_id, video_id)
        self.assertEqual(self.timeline._selected_layer_ids, {video_id, audio_id})
        self.assertEqual(emitted, [])


class RealMpvMultiSourceSeamTests(unittest.TestCase):
    @staticmethod
    def _make_video(ffmpeg, path, size, color):
        for codec_args in (
            ["-c:v", "libx264", "-preset", "ultrafast"],
            ["-c:v", "mpeg4", "-q:v", "5"],
        ):
            command = [
                ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
                "-f", "lavfi", "-i", f"color=c={color}:s={size}:r=24:d=2",
                "-t", "2", "-an", *codec_args, "-pix_fmt", "yuv420p", str(path),
            ]
            try:
                result = subprocess.run(
                    command, capture_output=True, text=True, timeout=30,
                    **subprocess_hidden_kwargs(),
                )
            except Exception:
                continue
            if result.returncode == 0 and os.path.isfile(path) and os.path.getsize(path) > 0:
                return True
        return False

    def test_real_libmpv_plays_across_multi_source_edl_seam(self):
        ffmpeg = bin_path("ffmpeg", "ffmpeg.exe") or shutil.which("ffmpeg")
        if not ffmpeg or not os.path.isfile(ffmpeg):
            self.skipTest("ffmpeg unavailable")
        mpv_dir = ROOT / "bin" / "mpv"
        if not (mpv_dir / "libmpv-2.dll").is_file() and not (mpv_dir / "mpv-2.dll").is_file():
            self.skipTest("bundled libmpv DLL unavailable")
        try:
            from ui.utils.media_backend import prepare_mpv_bundle
            prepare_mpv_bundle()
            import mpv
        except Exception as exc:
            self.skipTest(f"libmpv unavailable: {exc}")

        with tempfile.TemporaryDirectory() as temp_dir:
            primary_path = Path(temp_dir) / "Cảnh 1.mp4"
            secondary_path = Path(temp_dir) / "Cảnh 2.mp4"
            if not (
                self._make_video(ffmpeg, primary_path, "320x180", "blue")
                and self._make_video(ffmpeg, secondary_path, "160x90", "green")
            ):
                self.skipTest("ffmpeg could not generate test videos")

            plan = {
                "duration": 4.0,
                "video": [
                    {"start": 0.0, "end": 2.0, "source_start": 0.0},
                    {"start": 2.0, "end": 4.0, "source_start": 0.0, "source_id": "src_b"},
                ],
                "audio": [],
                "sources": {"primary": str(primary_path), "src_b": str(secondary_path)},
            }
            cache_dir = os.path.join(temp_dir, "cache")
            os.makedirs(cache_dir, exist_ok=True)
            edl_uri = sr.build_mpv_edl(str(primary_path), plan, cache_dir)
            self.assertTrue(edl_uri.startswith("edl://!no_chapters;"))

            player = mpv.MPV(vo="null", ao="null", keep_open="yes")
            try:
                player.pause = True
                player.play(edl_uri)

                def wait_until(predicate, timeout):
                    deadline = time.monotonic() + timeout
                    while time.monotonic() < deadline:
                        try:
                            if predicate():
                                return True
                        except Exception:
                            pass
                        time.sleep(0.03)
                    return False

                loaded = wait_until(
                    lambda: player.duration is not None and float(player.duration) > 0.0,
                    timeout=10.0,
                )
                self.assertTrue(loaded, "mpv did not load the EDL")
                self.assertAlmostEqual(float(player.duration), 4.0, delta=0.4)

                player.command("seek", 1.5, "absolute", "exact")
                seeked = wait_until(
                    lambda: player.time_pos is not None and abs(float(player.time_pos) - 1.5) < 0.35,
                    timeout=5.0,
                )
                self.assertTrue(seeked, "mpv did not seek near 1.5s")

                player.pause = False
                observed_time = None
                observed_width = None
                observed_eof = None
                deadline = time.monotonic() + 12.0
                while time.monotonic() < deadline:
                    current_time = player.time_pos
                    if current_time is not None and 2.2 < float(current_time) < 3.9:
                        player.pause = True
                        observed_time = float(current_time)
                        observed_width = player.width
                        observed_eof = player.eof_reached
                        break
                    time.sleep(0.02)

                self.assertIsNotNone(
                    observed_time,
                    f"playback did not cross the 2.0s seam (last time={player.time_pos})",
                )
                self.assertGreater(observed_time, 2.2)
                self.assertEqual(int(observed_width), 160)
                self.assertIs(observed_eof, False)
            finally:
                try:
                    player.terminate()
                except Exception:
                    pass


if __name__ == "__main__":
    unittest.main()
