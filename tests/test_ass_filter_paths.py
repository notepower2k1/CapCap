"""Use real FFmpeg to verify Windows paths at both filter parsing levels."""
from pathlib import Path
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))
import video_processor as vp
from preview_processor import render_subtitle_frame_preview
from video_filter_chain import build_video_filter_chain, build_video_lut_chain

FFMPEG = ROOT / "bin/ffmpeg/ffmpeg.exe"
ASS = """[Script Info]
ScriptType: v4.00+
PlayResX: 320
PlayResY: 180
[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,Arial,24,&H00FFFFFF,&H00FFFFFF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,1,0,2,10,10,10,1
[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
Dialogue: 0,0:00:00.00,0:00:01.00,Default,,0,0,0,,CapCap test
"""


@unittest.skipUnless(FFMPEG.is_file(), "Bundled FFmpeg required")
class AssFilterPathTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix="capcap-ass-paths-")
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)

    def run_ffmpeg(self, *args):
        return subprocess.run(
            [str(FFMPEG), "-hide_banner", "-loglevel", "error", "-y", *args],
            capture_output=True, timeout=30,
        )

    def ass_file(self, folder):
        folder.mkdir(parents=True, exist_ok=True)
        ass = folder / "subtitles.ass"
        ass.write_text(ASS, encoding="utf-8")
        return ass

    def render_graph(self, expression):
        return self.run_ffmpeg(
            "-f", "lavfi", "-i", "color=c=black:s=320x180:r=1:d=1",
            "-filter_complex", f"[0:v]{expression}[subbed];[subbed]null[out]",
            "-map", "[out]", "-frames:v", "1", "-pix_fmt", "rgb24",
            "-f", "rawvideo", "pipe:1",
        )

    def assert_rendered(self, result):
        self.assertEqual(result.returncode, 0, result.stderr.decode("utf-8", "replace"))
        self.assertEqual(len(result.stdout), 320 * 180 * 3)
        self.assertGreater(max(result.stdout), 200, "Subtitle glyphs must be visible")

    def test_windows_fonts_fallback_with_drive_and_spaces(self):
        fonts = self.root / "Windows directory with spaces" / "Fonts"
        fonts.mkdir(parents=True)
        ass = self.ass_file(self.root / "Downloads" / "out folder")
        with patch.object(vp, "asset_path", return_value=str(self.root / "missing")), \
                patch.dict(os.environ, WINDIR=str(fonts.parent)):
            expression = vp._ass_filter_expression(str(ass))
        self.assertIn(":fontsdir=", expression)
        self.assert_rendered(self.render_graph(expression))

    @unittest.skipUnless(os.name == "nt", "Windows drive-letter regression")
    def test_unescaped_fonts_drive_reproduces_customer_parse_error(self):
        fonts = self.root / "Fonts"
        fonts.mkdir()
        ass = self.ass_file(self.root / "Downloads")
        expression = f"ass=filename='{vp._escape_path_for_filter(ass)}':fontsdir='{fonts.as_posix()}'"
        result = self.render_graph(expression)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(b"No option name near", result.stderr)

    def test_apostrophe_unicode_and_graph_delimiters_in_paths(self):
        directory = self.root / "Nguy\u1ec5n O'Brien, [draft]; files"
        ass = self.ass_file(directory)
        fonts = directory / "fonts"
        fonts.mkdir()
        font = next((ROOT / "assets/fonts").glob("*.ttf"))
        shutil.copyfile(font, fonts / font.name)
        # Packaged modules can live below _internal/app; asset_path knows the real location.
        with patch.object(vp, "asset_path", return_value=str(fonts)), \
                patch.object(vp, "__file__", str(self.root / "_internal/app/video_processor.py")):
            expression = vp._ass_filter_expression(str(ass))
        self.assertIn(vp._escape_path_for_filter(fonts), expression)
        self.assert_rendered(self.render_graph(expression))

    def test_no_font_directory_still_renders(self):
        ass = self.ass_file(self.root / "plain")
        with patch.object(vp, "asset_path", return_value=str(self.root / "missing")), \
                patch.dict(os.environ, WINDIR=str(self.root / "missing")):
            expression = vp._ass_filter_expression(str(ass))
        self.assertNotIn("fontsdir", expression)
        self.assert_rendered(self.render_graph(expression))

    def test_consecutive_apostrophes_in_ass_filename_and_font_directory(self):
        for name in ("video's", "video''s", "'video'", "''video''"):
            with self.subTest(name=name):
                directory = self.root / name
                ass = self.ass_file(directory)
                ass = ass.rename(directory / f"{name}.ass")
                fonts = directory / f"{name} fonts"
                fonts.mkdir()
                with patch.object(vp, "asset_path", return_value=str(fonts)), \
                        patch.dict(os.environ, WINDIR=str(fonts.parent)):
                    # Also exercise an apostrophe in fontsdir with a real bundled font.
                    font = next((ROOT / "assets/fonts").glob("*.ttf"))
                    shutil.copyfile(font, fonts / font.name)
                    expression = vp._ass_filter_expression(str(ass))
                self.assert_rendered(self.render_graph(expression))

    def test_lut_paths_with_apostrophes_in_export_and_preview_chains(self):
        for name in ("plain", "video's", "video''s", "'video', [draft];"):
            directory = self.root / name
            directory.mkdir()
            lut = directory / f"{name}.cube"
            lut.write_text("LUT_3D_SIZE 2\n" + "\n".join(
                f"{r} {g} {b}" for b in (0, 1) for g in (0, 1) for r in (0, 1)
            ) + "\n", encoding="utf-8")
            state = dict(lut_path=str(lut), lut_strength=1.)
            for builder in (build_video_filter_chain, build_video_lut_chain):
                with self.subTest(name=name, builder=builder.__name__):
                    result = self.render_graph(builder(state))
                    self.assertEqual(result.returncode, 0, result.stderr.decode("utf-8", "replace"))
                    self.assertEqual(len(result.stdout), 320 * 180 * 3)

    def test_frozen_top_level_module_uses_internal_bundled_fonts(self):
        internal = self.root / "_internal"
        fonts = internal / "assets/fonts"
        fonts.mkdir(parents=True)
        font = next((ROOT / "assets/fonts").glob("*.ttf"))
        shutil.copyfile(font, fonts / font.name)
        ass = self.ass_file(self.root / "project")
        with patch.object(sys, "_MEIPASS", str(internal), create=True), \
                patch.object(sys, "frozen", True, create=True), \
                patch("runtime_paths.workspace_root", return_value=str(self.root / "user_data")), \
                patch.object(vp, "__file__", str(internal / "video_processor.py")):
            expression = vp._ass_filter_expression(str(ass))
        self.assertIn(vp._escape_path_for_filter(fonts), expression)
        self.assert_rendered(self.render_graph(expression))

    def test_export_and_frame_preview_with_special_paths(self):
        directory = self.root / "O'Brien, [output]; \u0111\u1ec1 m\u1ee5c"
        ass = self.ass_file(directory)
        video = directory / "source.mp4"
        result = self.run_ffmpeg(
            "-f", "lavfi", "-i", "color=s=320x180:r=10:d=1",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", str(video),
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        output = directory / "export.mp4"
        with patch.object(vp, "_preferred_h264_encoder_args", return_value=["-c:v", "libx264"]):
            self.assertTrue(vp.embed_ass_subtitles(str(video), str(ass), str(output)))
        self.assertGreater(output.stat().st_size, 0)
        srt = directory / "subtitles.srt"
        srt.write_text("1\n00:00:00,000 --> 00:00:01,000\nCapCap test\n", encoding="utf-8")
        preview = directory / "preview.png"
        render_subtitle_frame_preview(str(video), str(srt), str(preview), 0.5)
        self.assertGreater(preview.stat().st_size, 0)
