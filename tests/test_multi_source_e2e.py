"""Real FFmpeg acceptance tests for Phase 2 multi-source timelines and clocks."""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent.parent
for directory in (ROOT, ROOT / "app", ROOT / "ui"):
    if str(directory) not in sys.path:
        sys.path.insert(0, str(directory))

import numpy as np

from app.capcut.draft_export import DraftExporter as CapCutDraftExporter
from app.layers.audio import AudioLayer
from app.layers.base import LayerType
from app.layers.timeline import Timeline, Track
from app.layers.video import VideoLayer
from app.services import media_sources as ms
from app.services import render_plan as rp
from app.services import source_render as sr
from app.services.media_sources import (
    PRIMARY_SOURCE_ID,
    find_missing_sources,
    probe_media_source,
    relink_media_source,
)
from app.workflows.export_workflow import ExportWorkflow


FFMPEG = ROOT / "bin/ffmpeg/ffmpeg.exe"
FFPROBE = ROOT / "bin/ffmpeg/ffprobe.exe"
CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _ffmpeg(*args, timeout=60):
    return subprocess.run(
        [str(FFMPEG), "-nostdin", "-v", "error", "-y", *map(str, args)],
        check=True,
        capture_output=True,
        timeout=timeout,
        creationflags=CREATE_NO_WINDOW,
    ).stdout


def _probe(path):
    proc = subprocess.run(
        [str(FFPROBE), "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)],
        check=True,
        capture_output=True,
        text=True,
        timeout=30,
        creationflags=CREATE_NO_WINDOW,
    )
    return json.loads(proc.stdout)


def _duration(path):
    return float(_probe(path)["format"]["duration"])


def _frame_rgb(path, time_sec):
    raw = _ffmpeg(
        "-ss", f"{time_sec:.3f}", "-i", path,
        "-vf", "scale=1:1:flags=area", "-pix_fmt", "rgb24",
        "-an", "-frames:v", "1", "-f", "rawvideo", "-",
    )
    if len(raw) < 3:
        raise AssertionError(f"Could not decode frame at {time_sec}s from {path}")
    return int(raw[0]), int(raw[1]), int(raw[2])


def _decode_mono(path, start, duration, sr=16000):
    raw = _ffmpeg(
        "-ss", f"{start:.3f}", "-i", path, "-t", f"{duration:.3f}",
        "-map", "0:a:0", "-ac", "1", "-ar", str(sr), "-f", "s16le", "-",
    )
    return np.frombuffer(raw, dtype=np.int16).astype(np.float64)


def _dominant_freq(path, time_sec, window=0.5, sr=16000):
    samples = _decode_mono(path, time_sec, window, sr)
    if samples.size == 0:
        return 0.0
    samples = samples - samples.mean()
    spectrum = np.abs(np.fft.rfft(samples * np.hanning(samples.size)))
    freqs = np.fft.rfftfreq(samples.size, 1.0 / sr)
    return float(freqs[int(np.argmax(spectrum))])


def _audio_peak(path, time_sec, window=0.2):
    samples = _decode_mono(path, time_sec, window)
    if samples.size == 0:
        return 0.0
    return float(np.max(np.abs(samples)))


def _no_sub_style(**extra):
    style = {"subtitle_presentation": {"mode": "none"}}
    style.update(extra)
    return style


def _source_entry(path):
    return probe_media_source(str(path))


def _two_source_timeline(
    path_a,
    path_b,
    *,
    duration=4.0,
    a_end=2.0,
    a_source_start=0.0,
    b_start=2.0,
    b_end=4.0,
    b_source_start=0.0,
    width=320,
    height=240,
    fps=24.0,
):
    sources = {
        PRIMARY_SOURCE_ID: _source_entry(path_a),
        "src_b": _source_entry(path_b),
    }
    a_meta = {
        "source_start": float(a_source_start),
        "source_id": PRIMARY_SOURCE_ID,
        "source_path": os.path.abspath(str(path_a)),
    }
    b_meta = {
        "source_start": float(b_source_start),
        "source_id": "src_b",
        "source_path": os.path.abspath(str(path_b)),
    }
    timeline = Timeline(
        duration=float(duration),
        tracks=[
            Track(
                name="V1 Video",
                type=LayerType.VIDEO,
                layers=[
                    VideoLayer(
                        id="clip_a_v", name=Path(path_a).name,
                        start=0.0, end=float(a_end),
                        source=str(path_a), source_start=float(a_source_start),
                        source_id=PRIMARY_SOURCE_ID, metadata=dict(a_meta),
                    ),
                    VideoLayer(
                        id="clip_b_v", name=Path(path_b).name,
                        start=float(b_start), end=float(b_end),
                        source=str(path_b), source_start=float(b_source_start),
                        source_id="src_b", metadata=dict(b_meta),
                    ),
                ],
            ),
            Track(
                name="A1 Audio",
                type=LayerType.AUDIO,
                layers=[
                    AudioLayer(
                        id="clip_a_a", name=Path(path_a).name,
                        start=0.0, end=float(a_end),
                        source=str(path_a), source_start=float(a_source_start),
                        source_id=PRIMARY_SOURCE_ID, metadata=dict(a_meta),
                    ),
                    AudioLayer(
                        id="clip_b_a", name=Path(path_b).name,
                        start=float(b_start), end=float(b_end),
                        source=str(path_b), source_start=float(b_source_start),
                        source_id="src_b", metadata=dict(b_meta),
                    ),
                ],
            ),
        ],
        composition_width=width,
        composition_height=height,
        fps=fps,
        media_sources=sources,
    )
    plan = rp.render_plan(timeline.tracks, timeline.duration, sources=timeline.media_sources)
    return timeline, plan


@unittest.skipUnless(FFMPEG.is_file() and FFPROBE.is_file(), "Bundled FFmpeg required")
class MultiSourceE2ETests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory(prefix="capcap-multi-source-")
        cls.root = Path(cls._tmp.name)

        # Source A (primary): 320x240, 24 fps, RED, 440 Hz stereo 48000 Hz, 2.0s.
        cls.source_a = cls.root / "source_a.mp4"
        _ffmpeg(
            "-f", "lavfi", "-i", "color=c=red:s=320x240:r=24:d=2",
            "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=2",
            "-ac", "2", "-ar", "48000",
            "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "128k", "-shortest",
            cls.source_a,
        )

        # Source B (src_b): 240x320 portrait, 30 fps, BLUE, 880 Hz mono 22050 Hz, 2.0s.
        cls.source_b = cls.root / "source_b.mp4"
        _ffmpeg(
            "-f", "lavfi", "-i", "color=c=blue:s=240x320:r=30:d=2",
            "-f", "lavfi", "-i", "sine=frequency=880:sample_rate=22050:duration=2",
            "-ac", "1", "-ar", "22050",
            "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "96k", "-shortest",
            cls.source_b,
        )

        # Source C (src_c, relink replacement): 320x240, 25 fps, GREEN, 1200 Hz stereo 44100 Hz.
        cls.source_c = cls.root / "source_c.mp4"
        _ffmpeg(
            "-f", "lavfi", "-i", "color=c=green:s=320x240:r=25:d=2",
            "-f", "lavfi", "-i", "sine=frequency=1200:sample_rate=44100:duration=2",
            "-ac", "2", "-ar", "44100",
            "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "128k", "-shortest",
            cls.source_c,
        )

        # Video-only clip (no audio stream), 1.0s, for silent secondary audio.
        cls.silent_clip = cls.root / "silent_video_only.mp4"
        _ffmpeg(
            "-f", "lavfi", "-i", "color=c=yellow:s=320x240:r=24:d=1",
            "-an", "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p",
            cls.silent_clip,
        )

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def _workdir(self):
        directory = tempfile.TemporaryDirectory(prefix="case-", dir=self.root)
        self.addCleanup(directory.cleanup)
        return Path(directory.name)

    def _assert_two_source_media(self, media, *, second_color, second_freq):
        self.assertTrue(Path(media).is_file(), f"Missing rendered media: {media}")
        self.assertAlmostEqual(_duration(media), 4.0, delta=0.2)

        r0, g0, b0 = _frame_rgb(media, 0.8)
        self.assertGreater(r0, g0 + 50, f"0.8s not red: rgb={(r0, g0, b0)} in {media}")
        self.assertGreater(r0, b0 + 50, f"0.8s not red: rgb={(r0, g0, b0)} in {media}")
        f0 = _dominant_freq(media, 0.8)
        self.assertAlmostEqual(f0, 440.0, delta=15.0,
                               msg=f"0.8s tone was {f0:.1f} Hz in {media}")

        r3, g3, b3 = _frame_rgb(media, 3.0)
        if second_color == "blue":
            self.assertGreater(b3, r3 + 50, f"3.0s not blue: rgb={(r3, g3, b3)} in {media}")
            self.assertGreater(b3, g3 + 50, f"3.0s not blue: rgb={(r3, g3, b3)} in {media}")
        elif second_color == "green":
            self.assertGreater(g3, r3 + 50, f"3.0s not green: rgb={(r3, g3, b3)} in {media}")
            self.assertGreater(g3, b3 + 50, f"3.0s not green: rgb={(r3, g3, b3)} in {media}")
        else:
            raise AssertionError(f"Unknown color {second_color}")
        f3 = _dominant_freq(media, 3.0)
        self.assertAlmostEqual(f3, second_freq, delta=15.0,
                               msg=f"3.0s tone was {f3:.1f} Hz in {media}")

    def _run_export(self, workdir, name, plan, cache_dir):
        output = workdir / name
        ExportWorkflow(str(workdir)).run(
            video_path=str(self.source_a),
            output_path=str(output),
            mode="subtitle",
            srt_path="",
            subtitle_style=_no_sub_style(
                source_edits=plan,
                source_edits_cache=str(cache_dir),
            ),
            video_filter_state={},
            project_temp_dir=str(workdir / "temp"),
            preview_only=True,
        )
        return output

    def test_multi_source_proxy_and_export_workflow_final_mp4(self):
        timeline, plan = _two_source_timeline(self.source_a, self.source_b)
        self.assertEqual(plan["sources"]["src_b"], os.path.abspath(str(self.source_b)))
        self.assertEqual(len(plan["video"]), 2)
        self.assertEqual(len(plan["audio"]), 2)

        workdir = self._workdir()
        cache = workdir / "source_edits"
        prepared = sr.prepared_source(str(self.source_a), plan, str(cache))
        self._assert_two_source_media(prepared, second_color="blue", second_freq=880.0)

        exported = self._run_export(workdir, "multi_export.mp4", plan, cache)
        self._assert_two_source_media(exported, second_color="blue", second_freq=880.0)

    def test_save_reload_round_trip_preserves_sources_and_plan(self):
        timeline, plan = _two_source_timeline(
            self.source_a, self.source_b,
            duration=3.0, a_end=1.5, a_source_start=0.25,
            b_start=1.5, b_end=3.0, b_source_start=0.5,
        )
        self.assertEqual(plan["video"][0]["source_start"], 0.25)
        self.assertEqual(plan["video"][1]["source_id"], "src_b")
        self.assertEqual(plan["video"][1]["source_start"], 0.5)

        workdir = self._workdir()
        saved_path = workdir / "timeline.json"
        saved_path.write_text(json.dumps(timeline.to_dict()), encoding="utf-8")
        restored = Timeline.from_dict(json.loads(saved_path.read_text(encoding="utf-8")))

        self.assertEqual(restored.media_sources, timeline.media_sources)
        original_layers = {
            layer.id: layer for track in timeline.tracks for layer in track.layers
        }
        restored_layers = {
            layer.id: layer for track in restored.tracks for layer in track.layers
        }
        self.assertEqual(set(restored_layers), set(original_layers))
        for layer_id, original in original_layers.items():
            layer = restored_layers[layer_id]
            self.assertEqual(layer.source_id, original.source_id)
            self.assertEqual(layer.source_start, original.source_start)
            self.assertEqual(layer.start, original.start)
            self.assertEqual(layer.end, original.end)
            self.assertEqual(layer.source, original.source)
        self.assertEqual(restored_layers["clip_b_v"].source_id, "src_b")
        self.assertEqual(restored_layers["clip_b_v"].source_start, 0.5)
        self.assertEqual(restored_layers["clip_a_v"].source_start, 0.25)

        restored_plan = rp.render_plan(
            restored.tracks, restored.duration, sources=restored.media_sources
        )
        self.assertEqual(restored_plan, plan)

    def test_missing_source_and_relink_to_replacement(self):
        workdir = self._workdir()
        source_a = workdir / "a.mp4"
        source_b = workdir / "b.mp4"
        source_c = workdir / "c.mp4"
        shutil.copy2(self.source_a, source_a)
        shutil.copy2(self.source_b, source_b)
        shutil.copy2(self.source_c, source_c)
        c_bytes = source_c.read_bytes()

        timeline, plan = _two_source_timeline(source_a, source_b)
        self.assertEqual(find_missing_sources(
            timeline.tracks, timeline.media_sources, default_path=str(source_a)), [])

        source_b.unlink()
        missing = find_missing_sources(
            timeline.tracks, timeline.media_sources, default_path=str(source_a)
        )
        self.assertEqual(len(missing), 1)
        item = missing[0]
        self.assertEqual(item["source_id"], "src_b")
        self.assertEqual(
            os.path.normcase(os.path.abspath(item["path"])),
            os.path.normcase(os.path.abspath(source_b)),
        )
        self.assertEqual(item["label"], source_b.name)
        self.assertEqual(set(item["clip_ids"]), {"clip_b_v", "clip_b_a"})

        with self.assertRaises(FileNotFoundError):
            sr.edited_video(str(source_a), plan, str(workdir / "cache_missing"))

        entry = relink_media_source(
            timeline.media_sources, timeline.tracks, "src_b", str(source_c)
        )
        self.assertEqual(entry["path"], os.path.abspath(str(source_c)))
        self.assertEqual(timeline.media_sources["src_b"]["path"],
                         os.path.abspath(str(source_c)))
        self.assertEqual(find_missing_sources(
            timeline.tracks, timeline.media_sources, default_path=str(source_a)), [])
        for layer in timeline.tracks[0].layers[1:2] + timeline.tracks[1].layers[1:2]:
            self.assertEqual(layer.source, os.path.abspath(str(source_c)))
            self.assertEqual(layer.source_id, "src_b")
            self.assertEqual((layer.start, layer.end, layer.source_start, layer.speed),
                             (2.0, 4.0, 0.0, 1.0))
        self.assertEqual(source_c.read_bytes(), c_bytes)

        relinked_plan = rp.render_plan(
            timeline.tracks, timeline.duration, sources=timeline.media_sources
        )
        self.assertEqual(relinked_plan["sources"]["src_b"], os.path.abspath(str(source_c)))
        exported = self._run_export(
            workdir, "relinked_export.mp4", relinked_plan, workdir / "cache_relinked"
        )
        self._assert_two_source_media(exported, second_color="green", second_freq=1200.0)

    def test_silent_video_only_secondary_clip_produces_silence_and_keeps_primary_tone(self):
        workdir = self._workdir()
        silent_entry = _source_entry(self.silent_clip)
        self.assertFalse(silent_entry["has_audio"])
        sources = {
            PRIMARY_SOURCE_ID: _source_entry(self.source_a),
            "src_silent": silent_entry,
        }
        a_meta = {
            "source_start": 0.0,
            "source_id": PRIMARY_SOURCE_ID,
            "source_path": os.path.abspath(str(self.source_a)),
        }
        silent_meta = {
            "source_start": 0.0,
            "source_id": "src_silent",
            "source_path": os.path.abspath(str(self.silent_clip)),
        }
        timeline = Timeline(
            duration=3.0,
            tracks=[
                Track(
                    name="V1 Video",
                    type=LayerType.VIDEO,
                    layers=[
                        VideoLayer(id="v_a", name=self.source_a.name, start=0.0, end=2.0,
                                   source=str(self.source_a), source_start=0.0,
                                   source_id=PRIMARY_SOURCE_ID, metadata=dict(a_meta)),
                        VideoLayer(id="v_s", name=self.silent_clip.name, start=2.0, end=3.0,
                                   source=str(self.silent_clip), source_start=0.0,
                                   source_id="src_silent", metadata=dict(silent_meta)),
                    ],
                ),
                Track(
                    name="A1 Audio",
                    type=LayerType.AUDIO,
                    layers=[
                        AudioLayer(id="a_a", name=self.source_a.name, start=0.0, end=2.0,
                                   source=str(self.source_a), source_start=0.0,
                                   source_id=PRIMARY_SOURCE_ID, metadata=dict(a_meta)),
                        AudioLayer(id="a_s", name=self.silent_clip.name, start=2.0, end=3.0,
                                   source=str(self.silent_clip), source_start=0.0,
                                   source_id="src_silent", metadata=dict(silent_meta)),
                    ],
                ),
            ],
            media_sources=sources,
        )
        plan = rp.render_plan(timeline.tracks, timeline.duration, sources=timeline.media_sources)
        self.assertEqual(plan["sources"]["src_silent"], os.path.abspath(str(self.silent_clip)))

        wav = sr.edited_audio(str(self.source_a), plan, str(workdir / "cache_audio"))
        self.assertTrue(wav)
        self.assertTrue(str(wav).lower().endswith(".wav"))
        self.assertTrue(Path(wav).is_file())
        self.assertAlmostEqual(_duration(wav), 3.0, delta=0.1)
        self.assertGreater(_audio_peak(wav, 0.8), 2000.0)
        self.assertAlmostEqual(_dominant_freq(wav, 0.8), 440.0, delta=15.0)
        self.assertLess(_audio_peak(wav, 2.5), 50.0)

    def test_capcut_draft_export_maps_two_sources_without_missing_warnings(self):
        timeline, plan = _two_source_timeline(self.source_a, self.source_b)
        snapshot = {
            "source_video": os.path.abspath(str(self.source_a)),
            "original_audio": os.path.abspath(str(self.source_a)),
            "original_volume": 1.0,
            "source_edits": plan,
            "timeline": timeline.to_dict(),
        }
        workdir = self._workdir()
        destination = workdir / "multi_source_draft"
        exporter = CapCutDraftExporter(ffmpeg=str(FFMPEG), ffprobe=str(FFPROBE))
        result = exporter.export(snapshot, destination)
        draft = json.loads((destination / "draft_content.json").read_text(encoding="utf-8"))

        videos = draft["materials"]["videos"]
        self.assertEqual(len(videos), 2)
        video_paths = [Path(material["path"]) for material in videos]
        self.assertEqual(len({str(path).casefold() for path in video_paths}), 2)
        for path in video_paths:
            self.assertTrue(path.is_file())
            self.assertTrue(path.is_relative_to(destination / "media"))
        self.assertEqual(
            {(int(m["width"]), int(m["height"])) for m in videos},
            {(320, 240), (240, 320)},
        )

        tracks = {track["name"]: track["segments"] for track in draft["tracks"]}
        self.assertIn("V1 Video", tracks)
        self.assertEqual(len(tracks["V1 Video"]), 2)
        video_ids = {material["id"] for material in videos}
        self.assertEqual({segment["material_id"] for segment in tracks["V1 Video"]}, video_ids)
        self.assertEqual(
            [segment["target_timerange"] for segment in tracks["V1 Video"]],
            [{"start": 0, "duration": 2_000_000}, {"start": 2_000_000, "duration": 2_000_000}],
        )

        audios = draft["materials"]["audios"]
        audio_ids = {material["id"] for material in audios}
        self.assertIn("A1 Original", tracks)
        self.assertEqual(len(tracks["A1 Original"]), 2)
        self.assertEqual({segment["material_id"] for segment in tracks["A1 Original"]}, audio_ids)
        self.assertEqual(
            [segment["target_timerange"] for segment in tracks["A1 Original"]],
            [{"start": 0, "duration": 2_000_000}, {"start": 2_000_000, "duration": 2_000_000}],
        )
        self.assertEqual(draft["duration"], 4_000_000)
        warnings_text = " ".join(result["warnings"]).lower()
        self.assertNotIn("missing media source", warnings_text)
        self.assertNotIn("audio ends before requested clip", warnings_text)
        self.assertFalse(any("error" in warning.lower() for warning in result["warnings"]),
                         result["warnings"])


if __name__ == "__main__":
    unittest.main()
