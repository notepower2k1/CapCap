import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[1]
for directory in (ROOT, ROOT / "app", ROOT / "ui"):
    if str(directory) not in sys.path:
        sys.path.insert(0, str(directory))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QLabel,
    QLineEdit,
    QTextEdit,
    QToolButton,
    QWidget,
)

app = QApplication.instance() or QApplication([])

from services import embedded_subtitle_service
from services.gui_project_bridge import GUIProjectBridge
from services.project_service import ProjectService
from ui import i18n
from ui.controllers.subtitle_controller import SubtitleController
from ui.helpers.srt_helpers import (
    format_segments_to_srt,
    parse_ass_to_segments,
    parse_subtitle_file,
    parse_vtt_to_segments,
    read_subtitle_file_text,
    validate_srt_text,
)
from ui.main_window import VideoTranslatorGUI
from workflows.prepare_workflow import PrepareWorkflow


class TestPrepareWorkflowOcrCleanVoice(unittest.TestCase):
    def setUp(self):
        self.folder = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, {"CAPCAP_RUNTIME_PROFILE": "local"}))
        self.video = Path(self.folder) / "video.mp4"
        self.video.write_bytes(b"fake-video-content")
        self.workflow = PrepareWorkflow(self.folder)

    @staticmethod
    def _fake_extract(video_path, audio_output_path):
        output = Path(audio_output_path)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_bytes(b"RIFF-audio-bytes")
        return True

    @staticmethod
    def _fake_separate(audio_path, separated_root, on_progress=None):
        root = Path(separated_root)
        root.mkdir(parents=True, exist_ok=True)
        vocals = root / "vocals.wav"
        music = root / "music.wav"
        vocals.write_bytes(b"vocals-bytes")
        music.write_bytes(b"music-bytes")
        return str(vocals), str(music)

    def _run_patches(self):
        return (
            patch(
                "workflows.prepare_workflow.ResourceDownloadService.validate_pipeline_runtime",
                return_value=[],
            ),
            patch(
                "workflows.prepare_workflow.ResourceDownloadService.validate_ocr_runtime",
                return_value=[],
            ),
        )

    def test_ocr_clean_voice_reuses_cached_extraction_and_separation(self):
        pipeline_patch, ocr_runtime_patch = self._run_patches()
        with pipeline_patch, ocr_runtime_patch, \
                patch.object(
                    self.workflow.engine_runtime,
                    "extract_audio",
                    side_effect=self._fake_extract,
                ) as extract_audio, \
                patch.object(
                    self.workflow.engine_runtime,
                    "separate_vocals",
                    side_effect=self._fake_separate,
                ) as separate_vocals, \
                patch.object(
                    self.workflow.engine_runtime,
                    "transcribe_video_ocr",
                    return_value=[{"start": 0.0, "end": 1.0, "text": "Hello"}],
                ) as transcribe_ocr, \
                redirect_stdout(io.StringIO()):
            workflow = self.workflow
            state = workflow.run(
                str(self.video),
                transcription_engine="ocr",
                mode="both",
                audio_handling_mode="clean",
                skip_translation=True,
            )
            state = workflow.run(
                str(self.video),
                transcription_engine="ocr",
                mode="both",
                audio_handling_mode="clean",
                skip_translation=True,
            )

        self.assertEqual(separate_vocals.call_count, 1)
        self.assertEqual(extract_audio.call_count, 1)
        self.assertEqual(transcribe_ocr.call_count, 1)
        self.assertEqual(state.steps["separate_audio"], "done")
        self.assertIn("vocals", state.artifacts)
        self.assertIn("music", state.artifacts)
        self.assertTrue(Path(state.artifacts["vocals"]).is_file())
        self.assertTrue(Path(state.artifacts["music"]).is_file())
        self.assertGreater(Path(state.artifacts["vocals"]).stat().st_size, 0)
        self.assertGreater(Path(state.artifacts["music"]).stat().st_size, 0)

    def test_ocr_silent_video_skips_audio_extraction_and_separation(self):
        pipeline_patch, ocr_runtime_patch = self._run_patches()
        with pipeline_patch, ocr_runtime_patch, \
                patch.object(
                    self.workflow.engine_runtime,
                    "extract_audio",
                    return_value=False,
                ) as extract_audio, \
                patch.object(
                    self.workflow.engine_runtime,
                    "separate_vocals",
                ) as separate_vocals, \
                patch.object(
                    self.workflow.engine_runtime,
                    "transcribe_video_ocr",
                    return_value=[{"start": 0.0, "end": 1.0, "text": "Silent OCR text"}],
                ) as transcribe_ocr, \
                redirect_stdout(io.StringIO()):
            workflow = self.workflow
            state = workflow.run(
                str(self.video),
                transcription_engine="ocr",
                mode="both",
                audio_handling_mode="clean",
                skip_translation=True,
            )
            saved_segments = workflow.project_service.load_segment_artifact(
                state, "transcript_segments"
            )

        self.assertEqual(extract_audio.call_count, 1)
        self.assertEqual(state.steps["extract_audio"], "skipped")
        separate_vocals.assert_not_called()
        transcribe_ocr.assert_called_once()
        self.assertEqual(state.steps["transcribe"], "completed")
        self.assertNotIn("vocals", state.artifacts)
        self.assertNotIn("music", state.artifacts)
        self.assertEqual([segment.original_text for segment in saved_segments], ["Silent OCR text"])


class TestSubtitleHelpers(unittest.TestCase):
    def setUp(self):
        self.folder = self.enterContext(tempfile.TemporaryDirectory())

    def test_read_subtitle_file_text_encodings_round_trip_without_mojibake(self):
        multilingual = "你好，世界\nXin chào thế giới\nBonjour à tous, café"
        utf16_le_with_bom = b"\xff\xfe" + multilingual.encode("utf-16-le")
        cases = (
            ("utf8.srt", multilingual.encode("utf-8-sig"), multilingual, "utf-8-sig"),
            ("utf16.srt", utf16_le_with_bom, multilingual, "utf-16"),
            ("gb18030.srt", multilingual.encode("gb18030"), multilingual, "gb18030"),
            (
                "cp1252.srt",
                "Bonjour à tous, café\nXin chào".encode("cp1252"),
                "Bonjour à tous, café\nXin chào",
                "cp1252",
            ),
        )
        for name, raw, expected, expected_encoding in cases:
            with self.subTest(encoding=expected_encoding):
                path = Path(self.folder) / name
                path.write_bytes(raw)
                text, encoding = read_subtitle_file_text(str(path))
                self.assertEqual(encoding, expected_encoding)
                self.assertEqual(text, expected)
                self.assertNotIn("\ufffd", text)

    def test_parse_vtt_to_segments_strips_metadata_and_markup(self):
        vtt_text = """WEBVTT

NOTE this block should be ignored
even though it has 00:00:00.000 --> 00:00:01.000

STYLE
::cue { color: yellow; }

REGION
id:fred
width:40%

intro-cue
00:00:01.000 --> 00:00:02.500 align:start position:10%
<v Speaker>Hello &amp; <i>welcome</i></v>

00:00:03.250 --> 00:00:04.000 line:0
<00:00:03.500><c.yellow>Second</c> cue

00:05.000 --> 00:06.250
Short form
"""
        is_valid, segments, error = parse_vtt_to_segments(vtt_text)
        self.assertTrue(is_valid, error)
        self.assertEqual(
            segments,
            [
                {"start": 1.0, "end": 2.5, "text": "Hello & welcome"},
                {"start": 3.25, "end": 4.0, "text": "Second cue"},
                {"start": 5.0, "end": 6.25, "text": "Short form"},
            ],
        )

    def test_parse_ass_to_segments_handles_dynamic_format_and_drawings(self):
        ass_text = """[Script Info]
Title: Test
ScriptType: v4.00+

[Events]
Format: Start, End, Style, Text
Comment: 0:00:00.00,0:00:01.00,Default,Ignored comment
Dialogue: 0:00:00.50,0:00:01.75,Default,{\\i1}Hello, world\\Nline two\\hline three
Dialogue: 0:00:02.05,0:00:03.10,Default,Plain text
Dialogue: 0:00:04.00,0:00:05.00,Default,{\\p1}m 0 0 l 100 0{\\p0}
"""
        is_valid, segments, error = parse_ass_to_segments(ass_text)
        self.assertTrue(is_valid, error)
        self.assertEqual(
            segments,
            [
                {
                    "start": 0.5,
                    "end": 1.75,
                    "text": "Hello, world\nline two line three",
                },
                {"start": 2.05, "end": 3.1, "text": "Plain text"},
            ],
        )

    def test_parse_subtitle_file_dispatches_by_extension_and_content(self):
        cases = (
            (
                "sample.vtt",
                "WEBVTT\n\n00:00:01.000 --> 00:00:02.000\nVTT by extension\n",
                "vtt",
                "VTT by extension",
            ),
            (
                "sample.ass",
                "[Script Info]\nTitle: ASS\n\n[Events]\n"
                "Format: Start, End, Style, Text\n"
                "Dialogue: 0:00:00.00,0:00:01.00,Default,ASS by extension\n",
                "ass",
                "ASS by extension",
            ),
            (
                "sample.srt",
                "1\n00:00:00,000 --> 00:00:01,000\nSRT by extension\n",
                "srt",
                "SRT by extension",
            ),
            (
                "sniffed_vtt.txt",
                "WEBVTT\n\n00:00:01.000 --> 00:00:02.000\nVTT by content\n",
                "vtt",
                "VTT by content",
            ),
            (
                "sniffed_ass.txt",
                "[Script Info]\nTitle: Sniffed\n\n[Events]\n"
                "Format: Start, End, Style, Text\n"
                "Dialogue: 0:00:00.00,0:00:01.00,Default,ASS by content\n",
                "ass",
                "ASS by content",
            ),
        )
        for name, content, expected_fmt, expected_text in cases:
            with self.subTest(file=name):
                path = Path(self.folder) / name
                path.write_text(content, encoding="utf-8-sig")
                is_valid, segments, error, fmt = parse_subtitle_file(str(path))
                self.assertTrue(is_valid, error)
                self.assertEqual(fmt, expected_fmt)
                self.assertEqual(len(segments), 1)
                self.assertEqual(segments[0]["text"], expected_text)


class TestEmbeddedSubtitleService(unittest.TestCase):
    def setUp(self):
        self.folder = self.enterContext(tempfile.TemporaryDirectory())
        self.video = Path(self.folder) / "video.mkv"
        self.video.write_bytes(b"fake-video")

    def test_probe_filters_text_codecs_and_preserves_subtitle_index(self):
        payload = {
            "streams": [
                {
                    "index": 0,
                    "codec_name": "hdmv_pgs_subtitle",
                    "tags": {"language": "eng"},
                    "disposition": {"default": False, "forced": False},
                },
                {
                    "index": 1,
                    "codec_name": "ass",
                    "tags": {"language": "jpn", "title": "Signs"},
                    "disposition": {"default": True, "forced": False},
                },
                {
                    "index": 2,
                    "codec_name": "dvd_subtitle",
                    "tags": {"language": "eng"},
                    "disposition": {"default": False, "forced": False},
                },
                {
                    "index": 3,
                    "codec_name": "subrip",
                    "tags": {"language": "vie"},
                    "disposition": {"default": False, "forced": True},
                },
                {
                    "index": 4,
                    "codec_name": "mov_text",
                    "tags": {"language": "fra", "title": "French"},
                    "disposition": {"default": False, "forced": False},
                },
                {
                    "index": 5,
                    "codec_name": "webvtt",
                    "tags": {"language": "spa"},
                    "disposition": {"default": False, "forced": False},
                },
            ]
        }
        result = SimpleNamespace(returncode=0, stdout=json.dumps(payload), stderr="")
        with patch.object(embedded_subtitle_service, "_ffprobe_path", return_value="ffprobe"), \
                patch.object(
                    embedded_subtitle_service.subprocess,
                    "run",
                    return_value=result,
                ):
            tracks = embedded_subtitle_service.probe_embedded_subtitles(str(self.video))

        self.assertEqual([track["codec"] for track in tracks], ["ass", "subrip", "mov_text", "webvtt"])
        self.assertEqual([track["subtitle_index"] for track in tracks], [1, 3, 4, 5])
        self.assertEqual([track["stream_index"] for track in tracks], [1, 3, 4, 5])
        self.assertEqual(tracks[0]["language"], "jpn")
        self.assertEqual(tracks[0]["title"], "Signs")
        self.assertTrue(tracks[0]["default"])
        self.assertTrue(tracks[1]["forced"])
        self.assertIn("Track 2", tracks[0]["label"])
        self.assertIn("Signs", tracks[0]["label"])
        self.assertIn("(ASS)", tracks[0]["label"])
        self.assertIn("[Default]", tracks[0]["label"])
        self.assertIn("[Forced]", tracks[1]["label"])

    def test_extract_embedded_subtitle_builds_ffmpeg_command_and_creates_output(self):
        output_path = Path(self.folder) / "nested" / "dir" / "track_1.srt"
        captured = {}

        def fake_run(command, **kwargs):
            captured["command"] = command
            captured["kwargs"] = kwargs
            output = Path(command[-1])
            captured["parent_existed"] = output.parent.is_dir()
            output.write_text(
                "1\n00:00:00,000 --> 00:00:01,000\nExtracted\n",
                encoding="utf-8",
            )
            return SimpleNamespace(returncode=0, stdout="", stderr="")

        with patch.object(embedded_subtitle_service, "_ffmpeg_path", return_value="ffmpeg"), \
                patch.object(
                    embedded_subtitle_service.subprocess,
                    "run",
                    side_effect=fake_run,
                ) as mock_run:
            result = embedded_subtitle_service.extract_embedded_subtitle(
                str(self.video), 1, str(output_path)
            )

        self.assertEqual(result, str(output_path))
        self.assertTrue(output_path.is_file())
        self.assertGreater(output_path.stat().st_size, 0)
        self.assertTrue(captured["parent_existed"])
        self.assertEqual(
            captured["command"],
            [
                "ffmpeg",
                "-y",
                "-i",
                str(self.video),
                "-map",
                "0:s:1",
                "-c:s",
                "srt",
                str(output_path),
            ],
        )
        mock_run.assert_called_once()

    def test_extract_embedded_subtitle_raises_on_nonzero_returncode(self):
        output_path = Path(self.folder) / "out.srt"
        failure = SimpleNamespace(returncode=1, stdout="", stderr="ffmpeg failed badly")
        with patch.object(embedded_subtitle_service, "_ffmpeg_path", return_value="ffmpeg"), \
                patch.object(
                    embedded_subtitle_service.subprocess,
                    "run",
                    return_value=failure,
                ):
            with self.assertRaises(RuntimeError) as raised:
                embedded_subtitle_service.extract_embedded_subtitle(
                    str(self.video), 0, str(output_path)
                )
        message = str(raised.exception)
        self.assertIn("Embedded subtitle extraction failed", message)
        self.assertIn("exit code 1", message)
        self.assertIn("ffmpeg failed badly", message)


class TestGuiSubtitleImports(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.application = QApplication.instance() or QApplication([])

    def setUp(self):
        self.folder = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.object(i18n, "_current_language", "en"))
        self.enterContext(patch.dict(os.environ, {"CAPCAP_RUNTIME_PROFILE": "local"}))
        self.enterContext(patch("ui.main_window.QMessageBox.critical"))
        self.enterContext(patch("ui.main_window.QMessageBox.warning"))
        self.video = Path(self.folder) / "video.mp4"
        self.video.write_bytes(b"fake-video")
        self.gui = self._build_gui()

    def _build_gui(self):
        gui = QWidget()
        self.addCleanup(gui.deleteLater)
        gui.workspace_root = self.folder
        gui.video_path_edit = QLineEdit(str(self.video), gui)
        gui.srt_output_folder_edit = QLineEdit(self.folder, gui)
        gui.transcript_text = QTextEdit(gui)
        gui.translated_text = QTextEdit(gui)
        gui.current_segments = []
        gui.current_translated_segments = []
        gui.current_segment_models = []
        gui.current_translated_segment_models = []
        gui.last_original_srt_path = ""
        gui.last_translated_srt_path = ""
        gui.last_voice_vi_path = ""
        gui.last_mixed_vi_path = ""
        gui._pipeline_active = False
        gui._last_translation_provider = "google"
        gui.processed_artifacts = {}
        gui.workflow_stage_labels = {}
        gui.workflow_stage_badges = {
            stage: QLabel(gui) for stage in ("transcript", "translate", "tts", "export")
        }
        gui.run_all_btn = QToolButton(gui)
        gui.timeline = MagicMock()
        gui.project_service = ProjectService(self.folder)
        gui.project_bridge = GUIProjectBridge(gui.project_service)

        def ensure_project():
            gui.current_project_state = gui.project_service.ensure_project(str(self.video))
            return gui.current_project_state

        gui.ensure_current_project = ensure_project
        ensure_project()
        gui.get_output_mode_key = lambda: "subtitle"
        gui.get_transcription_engine = lambda: "ocr"
        gui.get_source_language_code = lambda: "zh"
        gui.get_target_language_code = lambda: "vi"
        gui._completed_transcript_engine_label = lambda: (
            VideoTranslatorGUI._completed_transcript_engine_label(gui)
        )
        gui._completed_translation_provider_label = lambda: "google"
        gui._dict_segments_to_models = lambda segments, **kwargs: gui.project_bridge.dict_segments_to_models(
            segments, **kwargs
        )
        gui._sync_segment_models_from_current_segments = lambda: (
            VideoTranslatorGUI._sync_segment_models_from_current_segments(gui)
        )
        gui.persist_transcription_project_data = lambda segments, srt_path="": (
            VideoTranslatorGUI.persist_transcription_project_data(gui, segments, srt_path)
        )
        gui.persist_translation_project_data = MagicMock()
        gui.update_workflow_stage_badges = lambda: (
            VideoTranslatorGUI.update_workflow_stage_badges(gui)
        )
        gui.refresh_ui_state = gui.update_workflow_stage_badges
        gui.import_original_srt = lambda: VideoTranslatorGUI.import_original_srt(gui)
        gui.import_translated_srt = lambda: VideoTranslatorGUI.import_translated_srt(gui)
        gui.import_embedded_subtitle = (
            lambda tracks=None: VideoTranslatorGUI.import_embedded_subtitle(gui, tracks)
        )
        gui._apply_imported_original_segments = (
            lambda *args, **kwargs: VideoTranslatorGUI._apply_imported_original_segments(
                gui, *args, **kwargs
            )
        )
        gui.validate_srt_text = validate_srt_text
        gui.extract_subtitle_text_entries = lambda srt_text: VideoTranslatorGUI.extract_subtitle_text_entries(
            gui, srt_text
        )
        gui.keep_timeline_cb = QCheckBox(gui)
        gui.keep_timeline_cb.setChecked(False)
        gui.apply_segments_to_timeline = MagicMock()
        gui.schedule_auto_frame_preview = MagicMock()
        gui.refresh_detected_speakers_section = MagicMock()
        gui._refresh_speaker_subtitle_colors_if_needed = MagicMock()
        gui.log = MagicMock()
        gui.show_error = MagicMock()
        gui.schedule_timeline_visual_refresh = MagicMock()

        gui.subtitle_controller = SubtitleController(gui)
        self._apply_calls = []

        def apply_edited_translation(*args, **kwargs):
            self._apply_calls.append((args, kwargs))
            return SubtitleController.apply_edited_translation(
                gui.subtitle_controller, *args, **kwargs
            )

        gui.apply_edited_translation = apply_edited_translation
        return gui

    def test_import_original_srt_supports_ass_vtt_and_gb18030_srt(self):
        ass_path = Path(self.folder) / "original.ass"
        ass_path.write_text(
            "[Script Info]\nTitle: Original\n\n[Events]\n"
            "Format: Start, End, Style, Text\n"
            "Dialogue: 0:00:01.00,0:00:02.50,Default,Hello from ASS\n",
            encoding="utf-8",
        )
        vtt_path = Path(self.folder) / "original.vtt"
        vtt_path.write_text(
            "WEBVTT\n\ncue-1\n00:00:03.000 --> 00:00:04.250 position:50%\n"
            "Second <i>cue</i>\n",
            encoding="utf-8",
        )
        gb_path = Path(self.folder) / "original_gb.srt"
        gb_path.write_bytes(
            "1\n00:00:00,000 --> 00:00:01,000\n你好，世界\n\n"
            "2\n00:00:01,500 --> 00:00:02,500\nXin chào\n".encode("gb18030")
        )
        cases = (
            (
                ass_path,
                [{"start": 1.0, "end": 2.5, "text": "Hello from ASS"}],
                "ass",
            ),
            (
                vtt_path,
                [{"start": 3.0, "end": 4.25, "text": "Second cue"}],
                "vtt",
            ),
            (
                gb_path,
                [
                    {"start": 0.0, "end": 1.0, "text": "你好，世界"},
                    {"start": 1.5, "end": 2.5, "text": "Xin chào"},
                ],
                "srt",
            ),
        )
        for path, expected_segments, fmt in cases:
            with self.subTest(file=path.name):
                with patch(
                    "ui.main_window.QFileDialog.getOpenFileName",
                    return_value=(str(path), ""),
                ), patch("ui.main_window.QMessageBox.information") as info:
                    self.gui.import_original_srt()

                gui = self.gui
                self.assertEqual(
                    [
                        {key: seg[key] for key in ("start", "end", "text")}
                        for seg in gui.current_segments
                    ],
                    expected_segments,
                )
                expected_srt = format_segments_to_srt(expected_segments)
                self.assertEqual(gui.transcript_text.toPlainText(), expected_srt)
                if fmt == "srt":
                    self.assertEqual(gui.last_original_srt_path, str(path))
                else:
                    canonical = Path(gui.current_project_state.project_root) / "subtitle" / "imported_original.srt"
                    self.assertEqual(gui.last_original_srt_path, str(canonical))
                    self.assertTrue(canonical.is_file())
                    self.assertIn(expected_segments[0]["text"], canonical.read_text(encoding="utf-8"))
                self.assertTrue(gui.current_project_state.settings["transcript_imported"])
                info.assert_called_once()

    def test_import_translated_srt_from_ass_applies_canonical_srt(self):
        translated = Path(self.folder) / "translated.ass"
        translated.write_text(
            "[Script Info]\nTitle: Translated\n\n[Events]\n"
            "Format: Start, End, Style, Text\n"
            "Dialogue: 0:00:00.50,0:00:01.75,Default,{\\i1}Xin chào, bạn\\NBonjour\n"
            "Dialogue: 0:00:02.25,0:00:03.00,Default,Second line\n",
            encoding="utf-8",
        )
        expected_segments = [
            {
                "start": 0.5,
                "end": 1.75,
                "text": "Xin chào, bạn\nBonjour",
            },
            {
                "start": 2.25,
                "end": 3.0,
                "text": "Second line",
            },
        ]
        with patch(
            "ui.main_window.QFileDialog.getOpenFileName",
            return_value=(str(translated), ""),
        ), patch("ui.main_window.QMessageBox.information") as info:
            self.gui.import_translated_srt()

        gui = self.gui
        expected_srt = format_segments_to_srt(expected_segments)
        self.assertEqual(gui.translated_text.toPlainText(), expected_srt)
        self.assertEqual(
            [
                {key: seg[key] for key in ("start", "end", "text")}
                for seg in gui.current_translated_segments
            ],
            [
                {"start": seg["start"], "end": seg["end"], "text": seg["text"]}
                for seg in expected_segments
            ],
        )
        self.assertEqual(gui.last_translated_srt_path, str(translated))
        self.assertEqual(gui.processed_artifacts["srt_translated"], str(translated))
        self.assertEqual(len(self._apply_calls), 1)
        _args, kwargs = self._apply_calls[0]
        self.assertIs(kwargs["show_message"], False)
        self.assertIs(kwargs["force_apply"], True)
        self.assertIs(kwargs["preserve_tts_metadata"], False)
        gui.persist_translation_project_data.assert_called_once()
        info.assert_called_once()

    def test_import_embedded_subtitle_happy_path(self):
        track = {
            "subtitle_index": 1,
            "stream_index": 2,
            "codec": "ass",
            "language": "jpn",
            "title": "Signs",
            "default": True,
            "forced": False,
            "label": "Track 2 — jpn · Signs (ASS) [Default]",
        }
        extracted_paths = []

        def fake_extract(video_path, subtitle_index, output_srt_path):
            extracted_paths.append((video_path, subtitle_index, output_srt_path))
            output = Path(output_srt_path)
            output.parent.mkdir(parents=True, exist_ok=True)
            output.write_text(
                "1\n00:00:04,000 --> 00:00:05,500\nEmbedded line\n",
                encoding="utf-8",
            )
            return output_srt_path

        with patch(
            "services.embedded_subtitle_service.probe_embedded_subtitles",
            return_value=[track],
        ) as probe, patch(
            "services.embedded_subtitle_service.extract_embedded_subtitle",
            side_effect=fake_extract,
        ) as extract, patch(
            "ui.main_window.QInputDialog.getItem",
            return_value=(track["label"], True),
        ) as choose, patch(
            "ui.main_window.QMessageBox.information",
        ) as info:
            self.gui.import_embedded_subtitle()

        gui = self.gui
        probe.assert_called_once_with(str(self.video))
        choose.assert_called_once()
        extract.assert_called_once()
        self.assertEqual(len(extracted_paths), 1)
        video_path, subtitle_index, output_srt_path = extracted_paths[0]
        self.assertEqual(video_path, str(self.video))
        self.assertEqual(subtitle_index, 1)
        expected_output = (
            Path(gui.current_project_state.project_root) / "subtitle" / "embedded_track_1.srt"
        )
        self.assertEqual(output_srt_path, str(expected_output))
        self.assertEqual(
            [
                {key: seg[key] for key in ("start", "end", "text")}
                for seg in gui.current_segments
            ],
            [{"start": 4.0, "end": 5.5, "text": "Embedded line"}],
        )
        self.assertEqual(gui.last_original_srt_path, str(expected_output))
        self.assertTrue(gui.current_project_state.settings["transcript_imported"])
        info.assert_called_once()
        message = " ".join(str(arg) for arg in info.call_args.args)
        self.assertIn("1", message)
        self.assertIn(track["label"], message)

    def test_import_embedded_subtitle_no_tracks_mentions_ocr(self):
        with patch(
            "services.embedded_subtitle_service.probe_embedded_subtitles",
            return_value=[],
        ) as probe, patch(
            "services.embedded_subtitle_service.extract_embedded_subtitle",
        ) as extract, patch(
            "ui.main_window.QInputDialog.getItem",
        ) as choose, patch(
            "ui.main_window.QMessageBox.information",
        ) as info:
            self.gui.import_embedded_subtitle()

        probe.assert_called_once_with(str(self.video))
        choose.assert_not_called()
        extract.assert_not_called()
        self.assertEqual(self.gui.current_segments, [])
        info.assert_called_once()
        self.assertTrue(
            any("OCR" in str(arg) for call in info.call_args_list for arg in call.args),
            info.call_args_list,
        )


class TestNewI18nKeys(unittest.TestCase):
    def test_all_eight_new_vietnamese_keys_exist(self):
        new_keys = (
            "Subtitle Files (*.srt *.ass *.ssa *.vtt)",
            "Extract Embedded Subtitle…",
            "Extract Embedded Subtitle",
            "No embedded text subtitle track was found in this video.\n\n"
            "If subtitles are burned into the video image (hardsub), switch Subtitle Source to OCR.",
            "Select an embedded subtitle track to import:",
            "Could not extract the selected subtitle track.",
            "Extracted {count} segments from embedded subtitle track ({label}).",
            "Detected {count} embedded subtitle track(s) in this video. Use Generate → Step-by-Step → "
            "Run to Transcript → Extract Embedded Subtitle… to import.",
        )
        self.assertEqual(len(new_keys), 8)
        for key in new_keys:
            with self.subTest(key=key):
                self.assertIn(key, i18n.VI_TRANSLATIONS)
                self.assertTrue(str(i18n.VI_TRANSLATIONS[key]).strip())


if __name__ == "__main__":
    unittest.main()
