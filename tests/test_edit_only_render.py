"""Integration tests for editor-only rendering (no subtitles, no STT/TTS).

Covers ExportWorkflow, PreviewMuxWorker, QuickPreviewWorker, and
ExactFramePreviewWorker / render_subtitle_frame_preview using real FFmpeg
on small synthetic fixtures.
"""

from __future__ import annotations

import json
import math
import os
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parent.parent
APP = ROOT / "app"
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(APP) not in sys.path:
    sys.path.insert(0, str(APP))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication

from app.preview_processor import render_subtitle_frame_preview
from app.runtime_paths import bin_path
from app.workflows.export_workflow import ExportWorkflow
from ui.worker_adapters.preview_workers import (
    ExactFramePreviewWorker,
    PreviewMuxWorker,
    QuickPreviewWorker,
)


def _ffmpeg() -> str:
    path = bin_path("ffmpeg", "ffmpeg.exe")
    return path if os.path.isfile(path) else "ffmpeg"


def _ffprobe() -> str:
    path = bin_path("ffmpeg", "ffprobe.exe")
    return path if os.path.isfile(path) else "ffprobe"


def _probe(path: str | Path) -> dict:
    proc = subprocess.run(
        [_ffprobe(), "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)],
        capture_output=True,
        text=True,
        check=True,
    )
    return json.loads(proc.stdout)


def _streams(path: str | Path, codec_type: str) -> list[dict]:
    return [s for s in _probe(path).get("streams", []) if s.get("codec_type") == codec_type]


def _video_size(path: str | Path) -> tuple[int, int]:
    video = _streams(path, "video")[0]
    return int(video["width"]), int(video["height"])


def _audio_rms(path: str | Path) -> float:
    proc = subprocess.run(
        [
            _ffmpeg(), "-v", "error", "-i", str(path),
            "-map", "0:a:0", "-ac", "1", "-ar", "16000", "-f", "s16le", "-",
        ],
        capture_output=True,
        check=True,
    )
    data = proc.stdout
    if not data:
        return 0.0
    count = len(data) // 2
    samples = struct.unpack(f"<{count}h", data[: count * 2])
    return math.sqrt(sum(s * s for s in samples) / count)


def _audio_zero_crossings(path: str | Path) -> int:
    proc = subprocess.run(
        [
            _ffmpeg(), "-v", "error", "-i", str(path),
            "-map", "0:a:0", "-ac", "1", "-ar", "16000", "-f", "s16le", "-",
        ],
        capture_output=True,
        check=True,
    )
    count = len(proc.stdout) // 2
    samples = struct.unpack(f"<{count}h", proc.stdout[: count * 2])
    return sum(1 for a, b in zip(samples, samples[1:]) if (a < 0 <= b) or (a >= 0 > b))


def _sample_frame_rgb(path: str | Path, time_sec: float = 0.25) -> tuple[int, int, bytes]:
    w, h = _video_size(path)
    proc = subprocess.run(
        [
            _ffmpeg(), "-v", "error", "-ss", f"{time_sec:.3f}", "-i", str(path),
            "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "-",
        ],
        capture_output=True,
        check=True,
    )
    return w, h, proc.stdout


def _pixel(frame: tuple[int, int, bytes], x: int, y: int) -> tuple[int, int, int]:
    w, _h, raw = frame
    idx = (y * w + x) * 3
    return raw[idx], raw[idx + 1], raw[idx + 2]


def _subtitle_artifacts(root: Path) -> list[Path]:
    found = []
    for p in root.rglob("*"):
        if p.name == "presentation_export" or p.name.endswith("_subtitles"):
            found.append(p)
        elif p.is_file() and p.suffix.lower() in {".srt", ".ass"}:
            found.append(p)
    return found


def _run_worker(worker) -> tuple[str, str]:
    result: list[tuple[str, str]] = []
    worker.finished.connect(lambda out, err: result.append((out, err)))
    worker.run()
    return result[0] if result else ("", "worker did not emit finished")


def _no_sub_style(**extra) -> dict:
    style = {"subtitle_presentation": {"mode": "none"}}
    style.update(extra)
    return style


class TestEditOnlyRender(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._app = QApplication.instance() or QApplication([])
        cls._tmp = tempfile.TemporaryDirectory(prefix="capcap-edit-only-")
        cls.fixture_dir = Path(cls._tmp.name)

        # Left half red, right half green, 160x120, 25fps, 1.2s, 440Hz tone.
        cls.source_av = cls.fixture_dir / "source_av.mp4"
        subprocess.run(
            [
                _ffmpeg(), "-v", "error", "-y",
                "-f", "lavfi", "-i", "color=c=0xD02020:s=80x120:r=25:d=1.2",
                "-f", "lavfi", "-i", "color=c=0x20D020:s=80x120:r=25:d=1.2",
                "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=44100:duration=1.2",
                "-filter_complex", "[0:v][1:v]hstack=inputs=2[v]",
                "-map", "[v]", "-map", "2:a",
                "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
                "-c:a", "aac", "-b:a", "128k",
                str(cls.source_av),
            ],
            check=True,
        )

        # Silent source (no audio stream).
        cls.source_silent = cls.fixture_dir / "source_silent.mp4"
        subprocess.run(
            [
                _ffmpeg(), "-v", "error", "-y",
                "-f", "lavfi", "-i", "color=c=0xD02020:s=160x120:r=25:d=1.0",
                "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
                "-an",
                str(cls.source_silent),
            ],
            check=True,
        )

        # Alternate mixed audio (1100Hz tone, clearly distinct from 440Hz source).
        cls.music_wav = cls.fixture_dir / "music_mix.wav"
        subprocess.run(
            [
                _ffmpeg(), "-v", "error", "-y",
                "-f", "lavfi", "-i", "sine=frequency=1100:sample_rate=44100:duration=1.2",
                "-ac", "2", "-c:a", "pcm_s16le",
                str(cls.music_wav),
            ],
            check=True,
        )

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def _new_workdir(self) -> tuple[tempfile.TemporaryDirectory, Path, Path, Path]:
        tmp = tempfile.TemporaryDirectory(prefix="capcap-case-")
        root = Path(tmp.name)
        project = root / "project"
        temp = root / "temp"
        project.mkdir()
        temp.mkdir()
        return tmp, root, project, temp

    def _create_project_state(self, project_dir: Path, *, mask_regions=None) -> Path:
        from app.services.project_service import ProjectService

        service = ProjectService(str(project_dir.parent))
        state = service.ensure_project(str(self.source_av))
        state.set_setting("subtitle_presentation", {"mode": "none"})
        if mask_regions is not None:
            state.set_setting("mask_state", {"enabled": True, "regions": mask_regions})
        return Path(service.save_project(state))

    def test_ensure_subtitle_ass_mode_none_creates_nothing(self):
        tmp, root, _project, _temp = self._new_workdir()
        try:
            stale_srt = root / "stale.srt"
            stale_srt.write_text("1\n00:00:00,000 --> 00:00:01,000\nHello\n", encoding="utf-8")
            workflow = ExportWorkflow(str(root))
            ass = workflow._ensure_subtitle_ass(
                "",
                str(stale_srt),
                _no_sub_style(),
                str(self.source_av),
            )
            self.assertEqual(ass, "")
            self.assertEqual([p.name for p in root.rglob("*") if p.name == "presentation_export" or p.suffix == ".ass"], [])
        finally:
            tmp.cleanup()

    def test_export_subtitle_mode_none_preserves_audio_and_applies_visual_edits(self):
        tmp, root, project, temp = self._new_workdir()
        try:
            state_path = self._create_project_state(
                project,
                mask_regions=[{"x": 0.4, "y": 0.4, "width": 0.2, "height": 0.2, "mode": "solid", "color": "#0000FF"}],
            )
            out = root / "out_subtitle_edit.mp4"
            workflow = ExportWorkflow(str(root))
            result = workflow.run(
                video_path=str(self.source_av),
                output_path=str(out),
                mode="subtitle",
                srt_path="",
                ass_path="",
                subtitle_style=_no_sub_style(source_edits={"clips": [{"start": 0.0, "end": 0.8, "source_start": 0.0}]}),
                output_ratio="9:16",
                video_filter_state={
                    "mirror_horizontal": True,
                    "video_layout": {"enabled": True, "background_mode": "color", "color": "#1144AA"},
                },
                project_state_path=str(state_path),
                project_temp_dir=str(temp),
            )
            self.assertEqual(result, str(out))
            self.assertTrue(out.is_file() and out.stat().st_size > 0)
            self.assertTrue(_streams(out, "audio"), "A1 audio stream should be preserved")
            self.assertGreater(_audio_rms(out), 1000.0)
            w, h = _video_size(out)
            self.assertLess(w, h, f"Expected portrait 9:16 output, got {w}x{h}")
            frame = _sample_frame_rgb(out, 0.25)
            # Top background bar should be close to #1144AA (blue dominant).
            br, bg, bb = _pixel(frame, w // 2, 4)
            self.assertGreater(bb, br + 40, f"Expected blue layout background, got {(br, bg, bb)}")
            # Horizontal mirror puts green on left and red on right inside video slot.
            lr, lg, lb = _pixel(frame, w // 6, h // 2)
            rr, rg, rb = _pixel(frame, (5 * w) // 6, h // 2)
            self.assertGreater(lg, lr + 40, f"Expected mirrored green left, got {(lr, lg, lb)}")
            self.assertGreater(rr, rg + 40, f"Expected mirrored red right, got {(rr, rg, rb)}")
            # Center mask is solid blue.
            mr, mg, mb = _pixel(frame, w // 2, h // 2)
            self.assertGreater(mb, mr + 40, f"Expected blue mask center, got {(mr, mg, mb)}")
            # No generated SRT/ASS artifacts left behind.
            self.assertEqual(_subtitle_artifacts(root), [])
            self.assertEqual(_subtitle_artifacts(self.fixture_dir), [])
        finally:
            tmp.cleanup()

    def test_export_subtitle_mode_none_gain_and_silent_source(self):
        tmp, root, _project, temp = self._new_workdir()
        try:
            workflow = ExportWorkflow(str(root))
            out_normal = root / "normal.mp4"
            out_muted = root / "muted.mp4"
            out_silent = root / "silent.mp4"

            workflow.run(
                video_path=str(self.source_av),
                output_path=str(out_normal),
                mode="subtitle",
                subtitle_style=_no_sub_style(),
                original_audio_gain_db=0.0,
                project_temp_dir=str(temp),
            )
            workflow.run(
                video_path=str(self.source_av),
                output_path=str(out_muted),
                mode="subtitle",
                subtitle_style=_no_sub_style(),
                original_audio_gain_db=-24.0,
                project_temp_dir=str(temp),
            )
            workflow.run(
                video_path=str(self.source_silent),
                output_path=str(out_silent),
                mode="subtitle",
                subtitle_style=_no_sub_style(),
                original_audio_gain_db=-12.0,
                project_temp_dir=str(temp),
            )
            rms_normal = _audio_rms(out_normal)
            rms_muted = _audio_rms(out_muted)
            self.assertGreater(rms_normal, 1000.0)
            self.assertLess(rms_muted, rms_normal * 0.15, f"Expected -24dB attenuation: {rms_muted} vs {rms_normal}")
            self.assertTrue(out_silent.is_file() and out_silent.stat().st_size > 0)
            self.assertEqual(_streams(out_silent, "audio"), [])
            self.assertEqual(_subtitle_artifacts(root), [])
        finally:
            tmp.cleanup()

    def test_export_voice_mode_none_mixed_audio_and_overlay(self):
        tmp, root, project, temp = self._new_workdir()
        try:
            state_path = self._create_project_state(
                project,
                mask_regions=[{"x": 0.4, "y": 0.4, "width": 0.2, "height": 0.2, "mode": "solid", "color": "#0000FF"}],
            )
            out_plain = root / "voice_plain.mp4"
            out_overlay = root / "voice_overlay.mp4"
            workflow = ExportWorkflow(str(root))

            workflow.run(
                video_path=str(self.source_av),
                output_path=str(out_plain),
                mode="voice",
                audio_path=str(self.music_wav),
                subtitle_style=_no_sub_style(),
                output_ratio="9:16",
                project_temp_dir=str(temp),
            )
            workflow.run(
                video_path=str(self.source_av),
                output_path=str(out_overlay),
                mode="voice",
                audio_path=str(self.music_wav),
                subtitle_style=_no_sub_style(),
                project_state_path=str(state_path),
                project_temp_dir=str(temp),
            )
            src_zc = _audio_zero_crossings(self.source_av)
            for out in (out_plain, out_overlay):
                self.assertTrue(out.is_file() and out.stat().st_size > 0)
                self.assertTrue(_streams(out, "audio"))
                # 1100Hz mix has >2x the zero crossings of the 440Hz source.
                self.assertGreater(_audio_zero_crossings(out), src_zc * 1.8)
            w, h = _video_size(out_plain)
            self.assertLess(w, h)
            frame = _sample_frame_rgb(out_overlay, 0.25)
            mr, mg, mb = _pixel(frame, frame[0] // 2, frame[1] // 2)
            self.assertGreater(mb, mr + 40, f"Expected blue mask center, got {(mr, mg, mb)}")
            self.assertEqual(_subtitle_artifacts(root), [])
        finally:
            tmp.cleanup()

    def test_quick_preview_worker_no_subs_gain_and_overlays(self):
        tmp, root, _project, temp = self._new_workdir()
        try:
            stale_srt = root / "stale.srt"
            stale_srt.write_text("1\n00:00:00,000 --> 00:00:01,000\nShouldNotRender\n", encoding="utf-8")
            out_gain = root / "quick_gain.mp4"
            out_norm = root / "quick_norm.mp4"
            out_edit = root / "quick_edit.mp4"

            for out, gain in ((out_norm, 0.0), (out_gain, -24.0)):
                worker = QuickPreviewWorker(
                    video_path=str(self.source_av),
                    output_path=str(out),
                    mode="subtitle",
                    start_seconds=0.0,
                    duration_seconds=0.8,
                    srt_path=str(stale_srt),
                    subtitle_style=_no_sub_style(),
                    original_audio_gain_db=gain,
                    temp_dir=str(temp),
                )
                with patch("services.EngineRuntime.embed_subtitles", side_effect=AssertionError("must not burn subs")):
                    res_path, err = _run_worker(worker)
                self.assertEqual(err, "")
                self.assertEqual(res_path, str(out))

            self.assertLess(_audio_rms(out_gain), _audio_rms(out_norm) * 0.15)

            worker_edit = QuickPreviewWorker(
                video_path=str(self.source_av),
                output_path=str(out_edit),
                mode="subtitle",
                start_seconds=0.0,
                duration_seconds=0.8,
                srt_path="",
                subtitle_style=_no_sub_style(),
                target_width=180,
                target_height=320,
                video_filter_state={"mirror_horizontal": True},
                mask_regions=[{"x": 0.4, "y": 0.4, "width": 0.2, "height": 0.2, "mode": "solid", "color": "#0000FF"}],
                temp_dir=str(temp),
            )
            res_path, err = _run_worker(worker_edit)
            self.assertEqual(err, "")
            self.assertEqual(_video_size(res_path), (180, 320))
            frame = _sample_frame_rgb(res_path, 0.25)
            mr, mg, mb = _pixel(frame, 90, 160)
            self.assertGreater(mb, mr + 40)
            self.assertEqual(_subtitle_artifacts(temp), [])
        finally:
            tmp.cleanup()

    def test_preview_mux_worker_no_subs_applies_visual_edits_and_voice_mask(self):
        tmp, root, _project, temp = self._new_workdir()
        try:
            out_sub = root / "mux_sub.mp4"
            out_voice = root / "mux_voice.mp4"
            mask = [{"x": 0.4, "y": 0.4, "width": 0.2, "height": 0.2, "mode": "solid", "color": "#0000FF"}]

            w_sub = PreviewMuxWorker(
                str(self.source_av), "", str(out_sub),
                mode="subtitle", srt_path="", subtitle_style=_no_sub_style(),
                render_subtitles=False, target_width=180, target_height=320,
                video_filter_state={"mirror_horizontal": True}, mask_regions=mask,
                temp_dir=str(temp),
            )
            path, err = _run_worker(w_sub)
            self.assertEqual(err, "")
            self.assertEqual(_video_size(path), (180, 320))
            self.assertTrue(_streams(path, "audio"))
            mr, mg, mb = _pixel(_sample_frame_rgb(path, 0.25), 90, 160)
            self.assertGreater(mb, mr + 40)

            w_voice = PreviewMuxWorker(
                str(self.source_av), str(self.music_wav), str(out_voice),
                mode="voice", srt_path="", subtitle_style=_no_sub_style(),
                render_subtitles=False, mask_regions=mask,
                temp_dir=str(temp),
            )
            path, err = _run_worker(w_voice)
            self.assertEqual(err, "")
            self.assertGreater(_audio_zero_crossings(path), _audio_zero_crossings(self.source_av) * 1.8)
            frame = _sample_frame_rgb(path, 0.25)
            mr, mg, mb = _pixel(frame, frame[0] // 2, frame[1] // 2)
            self.assertGreater(mb, mr + 40)
            self.assertEqual(_subtitle_artifacts(temp), [])
        finally:
            tmp.cleanup()

    def test_exact_frame_preview_worker_no_ass_and_no_subtitle_artifacts(self):
        tmp, root, _project, _temp = self._new_workdir()
        try:
            out_plain = root / "exact_plain.png"
            out_edit = root / "exact_edit.png"

            # Plain frame with mode=none and no filters/size (must omit empty -vf).
            w_plain = ExactFramePreviewWorker(
                str(self.source_av), str(out_plain), 0.25,
                srt_path="", subtitle_style=_no_sub_style(),
            )
            path, err = _run_worker(w_plain)
            self.assertEqual(err, "")
            img_plain = QImage(path)
            self.assertFalse(img_plain.isNull())
            self.assertEqual((img_plain.width(), img_plain.height()), (160, 120))

            # Transformed + layout frame with mode=none.
            w_edit = ExactFramePreviewWorker(
                str(self.source_av), str(out_edit), 0.25,
                srt_path="", subtitle_style=_no_sub_style(),
                target_width=90, target_height=160,
                video_filter_state={
                    "mirror_horizontal": True,
                    "video_layout": {"enabled": True, "background_mode": "color", "color": "#1144AA"},
                },
            )
            path, err = _run_worker(w_edit)
            self.assertEqual(err, "")
            img_edit = QImage(path)
            self.assertFalse(img_edit.isNull())
            self.assertEqual((img_edit.width(), img_edit.height()), (90, 160))
            bg = img_edit.pixelColor(45, 4)
            self.assertGreater(bg.blue(), bg.red() + 40)
            left = img_edit.pixelColor(15, 80)
            right = img_edit.pixelColor(75, 80)
            self.assertGreater(left.green(), left.red() + 40)
            self.assertGreater(right.red(), right.green() + 40)
            # Confirm zero ASS/SRT artifacts or *_subtitles directory created.
            self.assertEqual(_subtitle_artifacts(root), [])
        finally:
            tmp.cleanup()

    def test_legacy_ensure_subtitle_ass_single_mode_still_works(self):
        tmp, root, _project, _temp = self._new_workdir()
        try:
            srt = root / "legacy.srt"
            srt.write_text("1\n00:00:00,000 --> 00:00:00,800\nHello Legacy\n", encoding="utf-8")
            workflow = ExportWorkflow(str(root))
            ass = workflow._ensure_subtitle_ass("", str(srt), {}, str(self.source_av))
            self.assertTrue(ass and os.path.isfile(ass))
            self.assertIn("Hello Legacy", Path(ass).read_text(encoding="utf-8-sig"))
        finally:
            tmp.cleanup()

    def test_export_explicit_none_overrides_saved_bilingual_without_mutation(self):
        from app.services.project_service import ProjectService

        tmp, root, _project, temp = self._new_workdir()
        try:
            service = ProjectService(str(root))
            state = service.ensure_project(str(self.source_av))
            state.set_setting(
                "subtitle_presentation",
                {"mode": "bilingual", "source": "translate", "language": "en", "secondary_segments": []},
            )
            state_path = Path(service.save_project(state))

            messages: list[str] = []
            out = root / "override_none.mp4"
            workflow = ExportWorkflow(str(root))
            with patch("app.subtitle_presentation.build_secondary", side_effect=AssertionError("must not validate bilingual")):
                workflow.run(
                    video_path=str(self.source_av),
                    output_path=str(out),
                    mode="subtitle",
                    subtitle_style=_no_sub_style(),
                    project_state_path=str(state_path),
                    project_temp_dir=str(temp),
                    on_progress=lambda _pct, msg: messages.append(msg),
                )
            self.assertTrue(out.is_file() and out.stat().st_size > 0)
            self.assertTrue(_streams(out, "audio"))
            self.assertEqual(_subtitle_artifacts(root), [])
            reloaded = service.load_project(str(state_path))
            self.assertEqual(reloaded.settings["subtitle_presentation"]["mode"], "bilingual")
            joined = " | ".join(messages).lower()
            self.assertNotIn("burning subtitles", joined)
            self.assertNotIn("vietnamese audio", joined)

            messages_voice: list[str] = []
            out_voice = root / "override_none_voice.mp4"
            with patch("app.subtitle_presentation.build_secondary", side_effect=AssertionError("must not validate bilingual")):
                workflow.run(
                    video_path=str(self.source_av),
                    output_path=str(out_voice),
                    mode="voice",
                    audio_path=str(self.music_wav),
                    subtitle_style=_no_sub_style(),
                    project_state_path=str(state_path),
                    project_temp_dir=str(temp),
                    on_progress=lambda _pct, msg: messages_voice.append(msg),
                )
            self.assertTrue(out_voice.is_file() and out_voice.stat().st_size > 0)
            joined_v = " | ".join(messages_voice).lower()
            self.assertNotIn("vietnamese audio", joined_v)
            self.assertNotIn("burning", joined_v)
        finally:
            tmp.cleanup()

    def test_workers_apply_transform_once_and_ignore_saved_bilingual_when_none(self):
        tmp, root, _project, temp = self._new_workdir()
        try:
            stale_srt = root / "bilingual.srt"
            stale_srt.write_text("1\n00:00:00,000 --> 00:00:01,000\nHidden\n", encoding="utf-8")
            stale_ass = root / "bilingual.ass"
            stale_ass.write_text("[Script Info]\n", encoding="utf-8")
            style = {
                "subtitle_presentation": {
                    "mode": "none",
                    "source": "translate",
                    "secondary_segments": [{"start": 0.0, "end": 1.0, "text": "Hidden"}],
                }
            }
            mask = [{"x": 0.4, "y": 0.4, "width": 0.2, "height": 0.2, "mode": "solid", "color": "#0000FF"}]

            out_mux = root / "mux_voice_once.mp4"
            w_mux = PreviewMuxWorker(
                str(self.source_av), str(self.music_wav), str(out_mux),
                mode="voice", srt_path=str(stale_srt), subtitle_style=style,
                render_subtitles=True, target_width=180, target_height=320,
                video_filter_state={"mirror_horizontal": True}, mask_regions=mask,
                temp_dir=str(temp),
            )
            with patch("services.EngineRuntime.embed_subtitles", side_effect=AssertionError("must not burn subs")):
                path, err = _run_worker(w_mux)
            self.assertEqual(err, "")
            frame = _sample_frame_rgb(path, 0.25)
            lr, lg, _ = _pixel(frame, 30, 160)
            rr, rg, _ = _pixel(frame, 150, 160)
            self.assertGreater(lg, lr + 40, "mirror_horizontal must be applied exactly once (left green)")
            self.assertGreater(rr, rg + 40, "mirror_horizontal must be applied exactly once (right red)")

            out_quick = root / "quick_voice_once.mp4"
            w_quick = QuickPreviewWorker(
                video_path=str(self.source_av), output_path=str(out_quick),
                mode="voice", start_seconds=0.0, duration_seconds=0.8,
                srt_path=str(stale_srt), ass_path=str(stale_ass),
                audio_path=str(self.music_wav), subtitle_style=style,
                target_width=180, target_height=320,
                video_filter_state={"mirror_horizontal": True},
                temp_dir=str(temp),
            )
            with patch("services.EngineRuntime.embed_subtitles", side_effect=AssertionError("must not burn subs")):
                path_q, err_q = _run_worker(w_quick)
            self.assertEqual(err_q, "")
            frame_q = _sample_frame_rgb(path_q, 0.25)
            lr_q, lg_q, _ = _pixel(frame_q, 30, 160)
            rr_q, rg_q, _ = _pixel(frame_q, 150, 160)
            self.assertGreater(lg_q, lr_q + 40)
            self.assertGreater(rr_q, rg_q + 40)
            self.assertTrue(stale_ass.is_file(), "Unused caller ASS should not be deleted when mode=none")
        finally:
            tmp.cleanup()


if __name__ == "__main__":
    unittest.main()
