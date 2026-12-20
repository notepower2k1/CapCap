import json
import subprocess
import sys
import tempfile
import unittest
from dataclasses import replace
from fractions import Fraction
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for path in (ROOT, ROOT / "app", ROOT / "ui"):
    sys.path.insert(0, str(path))

from app.services.recap_render import (
    RecapClip, recap_preview_path, recap_subtitles, recap_timing,
    render_recap_video, save_recap_preview, scene_transition,
)

FFMPEG = ROOT / "bin" / "ffmpeg" / "ffmpeg.exe"
FFPROBE = FFMPEG.with_name("ffprobe.exe")
OPTIONS = dict(progress=lambda *_: None, is_canceled=lambda: False)


class RecapTransitions(unittest.TestCase):
    def test_inspector_apply_and_undo(self):
        from types import SimpleNamespace
        from PySide6.QtWidgets import QApplication, QWidget
        from ui.controllers.recap_studio_controller import RecapStudioController
        from ui.widgets.video_recap_panel import VideoRecapPanel

        app = QApplication.instance() or QApplication(["recap", "-platform", "offscreen"])
        owner = QWidget()
        owner.gui = owner
        owner.job = None
        owner.project_root = ROOT
        owner.recap_voice = SimpleNamespace(cancel=lambda: None, busy=False)
        owner.recap = VideoRecapPanel()
        segments = [dict(narration=label, evidence=[]) for label in "ABC"]
        owner.recap.set_draft(dict(target_seconds=60, segments=segments))
        studio = RecapStudioController(owner)
        studio.transition.effect.setCurrentIndex(1)
        self.assertEqual(segments[0]["transition"]["effect"], "fade")
        studio.transition.apply_button.click()
        self.assertEqual(segments[1]["transition"], segments[0]["transition"])
        self.assertNotIn("transition", segments[-1])
        studio.undo_transition.click()
        self.assertNotIn("transition", segments[1])
        owner.recap.segment_list.setCurrentRow(2)
        self.assertFalse(studio.transition.isEnabled())
        owner.deleteLater()
        app.processEvents()

    def test_cache_and_restore(self):
        with tempfile.TemporaryDirectory() as root:
            source = Path(__file__)
            clip = RecapClip(0, 1000, source, 1000)
            def key(item):
                return recap_preview_path(root, source, [item, clip])
            value = scene_transition({"transition": {"effect": "fade"}})
            edited = replace(clip, transition=value)
            self.assertNotEqual(key(edited), key(clip))
            self.assertNotEqual(key(edited), key(replace(edited, end_ms=700)))
            self.assertEqual(key(edited), key(replace(clip, transition=json.loads(json.dumps(value)))))
            self.assertEqual(scene_transition({"transition": "broken"})["effect"], "none")
            from types import SimpleNamespace
            from ui.controllers.recap_studio_controller import RecapStudioController

            cache = key(clip)
            cache.parent.mkdir(parents=True)
            cache.write_bytes(b"cached straight cut")
            studio = SimpleNamespace(_preview_key=cache, _preview_path=cache,
                                     _cache_key=lambda clips: key(clips[0]))
            self.assertIsNone(RecapStudioController._cached_preview(studio, [edited, clip]))
            self.assertEqual(RecapStudioController._cached_preview(studio, [clip, clip]), cache)
            key(edited).write_bytes(b"cached fade")
            self.assertEqual(RecapStudioController._cached_preview(studio, [edited, clip]), key(edited))

    def test_short_scene_preserves_all_narration(self):
        clip = RecapClip(0, 100, Path("voice.wav"), 120, {"effect": "fade", "duration": 3})
        clips = [clip] * 3
        fps = Fraction(25)
        _, _, timing = recap_timing(clips, fps)
        self.assertEqual(timing.starts, (0, 3, 6))
        self.assertEqual(timing.total_frames, 9)
        self.assertLess(sum(timing.overlaps), 3)
        self.assertEqual(recap_subtitles(clips, "ABC", fps)[2]["start"], .24)

    @unittest.skipUnless(FFMPEG.is_file() and FFPROBE.is_file(), "Bundled FFmpeg integration")
    def test_preview_export_and_project(self):
        with tempfile.TemporaryDirectory() as root:
            source = Path(root) / "test.mp4"
            command = [str(FFMPEG), "-v", "error", "-f", "lavfi", "-i"]
            subprocess.check_call(command + ["testsrc2=s=160x90:r=25:d=6", str(source)])
            clips = []
            for i, effect in enumerate(("fade", "dissolve", "none")):
                audio = Path(root) / f"voice{i}.wav"
                subprocess.check_call(command + [f"sine=f={400*(i+1)}:d=2:r=48000", str(audio)])
                clips.append(RecapClip(2000*i, 2000*(i+1), audio, 2000,
                                       scene_transition({"transition": {"effect": effect}})))
            preview = render_recap_video(source, clips, root, **OPTIONS)
            export = save_recap_preview(preview, source, root, **OPTIONS)
            self.assertEqual(Path(preview).read_bytes(), Path(export).read_bytes())
            rows = recap_subtitles(clips, "ABC", Fraction(25))
            self.assertEqual([row["start"] for row in rows], [0, 2, 4])
            pair = render_recap_video(source, clips, root, boundary=1, **OPTIONS)
            cuts = [replace(clip, transition=None) for clip in clips]
            plain = render_recap_video(source, cuts, root, **OPTIONS)
            mixed = render_recap_video(source, [cuts[0], *clips[1:]], root, **OPTIONS)
            for video, frames in ((preview, 150), (pair, 75), (plain, 150), (mixed, 150)):
                count = subprocess.check_output([str(FFPROBE), "-v", "error", "-select_streams", "v",
                                                 "-show_entries", "stream=nb_frames", "-of", "csv=p=0", video])
                self.assertAlmostEqual(int(count), frames, delta=int(video == pair))
            import array
            pcm = array.array("h", subprocess.check_output(
                [str(FFMPEG), "-v", "error", "-i", export, "-f", "s16le", "-ac", "1", "-ar", "48000", "-"]))
            for index, row in enumerate(rows, 1):
                for offset in (0.01, 1.88):
                    start = round(48000 * (row["start"] + offset))
                    crossings = sum(a < 0 <= b for a, b in zip(pcm[start:start+4800], pcm[start+1:start+4801]))
                    self.assertAlmostEqual(crossings, index * 40, delta=2)
            from unittest.mock import Mock
            from services.gui_project_bridge import GUIProjectBridge
            from services.project_service import ProjectService
            from ui.controllers.recap_studio_controller import RecapStudioController

            studio = Mock()
            gui = studio.gui
            gui.project_service = ProjectService(root)
            gui.project_bridge = GUIProjectBridge(gui.project_service)
            gui.load_video_project.side_effect = lambda path: setattr(gui, "_current_video_path", path)
            RecapStudioController._open_rendered_project(studio, export, rows)
            gui.show_error.assert_not_called()
            gui.load_video_project.assert_called_once_with(export)
            project = gui.project_service.ensure_project(export)
            self.assertTrue(project.settings["recap_project"])
            saved = Path(project.project_root) / "analysis" / "transcript_raw.json"
            self.assertEqual(json.loads(saved.read_text(encoding="utf-8")), rows)
