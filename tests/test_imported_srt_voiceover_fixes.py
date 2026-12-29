import contextlib
import copy
import io
import math
import os
import struct
import sys
import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import MagicMock, patch

PROJECT_ROOT = Path(__file__).resolve().parents[1]
for folder in (PROJECT_ROOT, PROJECT_ROOT / "app", PROJECT_ROOT / "ui"):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QCheckBox, QTextEdit, QWidget

from app.audio_mixer import fit_wav_to_duration
from app.capcut.tts import (
    CapCutVoiceError,
    synthesize_capcut_tts_wav_16k_mono,
)
from app.tts_processor import normalize_text_for_tts, strip_subtitle_markup_for_tts
from app.utils.voice_preview_utils import is_valid_non_silent_wav
from app.workflows.voice_workflow import VoiceWorkflow
from ui.controllers.subtitle_controller import SubtitleController
from ui.helpers.srt_helpers import (
    extract_subtitle_text_entries,
    normalize_imported_srt_segments,
    parse_subtitle_file,
    validate_srt_text,
)

app = QApplication.instance() or QApplication([])


def _write_non_silent_wav(path: str | Path, duration_s: float = 0.25, sample_rate: int = 16000) -> str:
    target = str(path)
    frames = max(1, int(duration_s * sample_rate))
    with wave.open(target, "wb") as wav:
        wav.setparams((1, 2, sample_rate, 0, "NONE", ""))
        wav.writeframes(b"\x01\x02" * frames)
    return target


def _write_two_tone_wav(path: str | Path, sample_rate: int = 16000) -> str:
    target = str(path)
    total_frames = sample_rate  # 1.0 second
    split_frame = sample_rate // 2
    samples = bytearray()
    for frame_idx in range(total_frames):
        frequency = 440.0 if frame_idx < split_frame else 880.0
        sample = int(0.5 * 32767 * math.sin(2.0 * math.pi * frequency * frame_idx / sample_rate))
        samples.extend(struct.pack("<h", sample))
    with wave.open(target, "wb") as wav:
        wav.setparams((1, 2, sample_rate, 0, "NONE", ""))
        wav.writeframes(bytes(samples))
    return target


class TestFitSegmentWavsToTimeline(unittest.TestCase):
    def test_simultaneous_reversed_tiny_gap_and_normal_sequential(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            workflow = VoiceWorkflow(tmp_dir)
            wav_simultaneous = _write_non_silent_wav(Path(tmp_dir) / "sim.wav")
            wav_sim_zero = _write_non_silent_wav(Path(tmp_dir) / "sim_zero.wav")
            wav_reversed = _write_non_silent_wav(Path(tmp_dir) / "rev.wav")
            wav_tiny = _write_non_silent_wav(Path(tmp_dir) / "tiny.wav")
            wav_normal = _write_non_silent_wav(Path(tmp_dir) / "norm.wav")
            wav_last = _write_non_silent_wav(Path(tmp_dir) / "last.wav")

            segments = [
                # Simultaneous start (0.0s gap), positive own duration -> fallback to 1.5s
                {"start": 1.0, "end": 2.5, "text": "sim"},
                # Simultaneous start (0.0s gap), zero own duration -> keep original wav
                {"start": 1.0, "end": 1.0, "text": "sim_zero"},
                # Reversed next_start < start -> fallback to end - start (1.2s)
                {"start": 1.0, "end": 2.2, "text": "rev"},
                # Tiny < 50ms gap (0.03s) -> keep original wav intact without calling fitter
                {"start": 0.5, "end": 1.5, "text": "tiny"},
                # Normal sequential cue (next_start - start == 1.5s)
                {"start": 0.53, "end": 1.53, "text": "norm"},
                # Last cue uses own duration (1.0s)
                {"start": 2.03, "end": 3.03, "text": "last"},
            ]
            wavs = [wav_simultaneous, wav_sim_zero, wav_reversed, wav_tiny, wav_normal, wav_last]
            recorded_calls = []

            def fake_fit(*, input_wav_path, output_wav_path, target_duration_seconds, mode):
                recorded_calls.append((input_wav_path, output_wav_path, round(target_duration_seconds, 6), mode))
                return _write_non_silent_wav(output_wav_path, duration_s=0.1)

            with patch.object(workflow.engine_runtime, "fit_wav_to_duration", side_effect=fake_fit):
                synced = workflow._fit_segment_wavs_to_timeline(segments=segments, wavs=wavs, tmp_dir=tmp_dir)

            self.assertEqual(len(synced), len(segments))
            for idx, path in enumerate(synced):
                self.assertTrue(path, f"segment {idx} unexpectedly returned empty wav path")
                self.assertTrue(os.path.exists(path), f"segment {idx} wav path missing: {path}")

            # Tiny gap and zero-duration simultaneous cues keep their original WAVs untouched
            self.assertEqual(synced[1], wav_sim_zero)
            self.assertEqual(synced[3], wav_tiny)

            # Verify exact fitter calls for simultaneous (>0 dur), reversed, normal, and last
            self.assertEqual(len(recorded_calls), 4)
            by_input = {call[0]: call for call in recorded_calls}
            self.assertEqual(by_input[wav_simultaneous][2], 1.5)
            self.assertEqual(by_input[wav_simultaneous][3], "timeline")
            self.assertEqual(by_input[wav_reversed][2], 1.2)
            self.assertEqual(by_input[wav_reversed][3], "timeline")
            self.assertEqual(by_input[wav_normal][2], 1.5)
            self.assertEqual(by_input[wav_normal][3], "timeline")
            self.assertEqual(by_input[wav_last][2], 1.0)
            self.assertEqual(by_input[wav_last][3], "timeline")


class TestSubtitleMarkupStripping(unittest.TestCase):
    def test_strip_subtitle_markup_for_tts_removes_html_and_ass_tags(self):
        raw = (
            r'{\an8}{\pos(100,200)}<i>Xin chào</i> <b>bạn</b>'
            '<br/><font color="#ffff00">hello world</font>'
        )
        self.assertEqual(strip_subtitle_markup_for_tts(raw), "Xin chào bạn hello world")

    def test_strip_preserves_normal_vietnamese_and_english_text(self):
        plain = "Xin chào Việt Nam, welcome to CapCap 2.0!"
        self.assertEqual(strip_subtitle_markup_for_tts(plain), plain)

    def test_normalize_text_for_tts_strips_markup_without_external_normalizer(self):
        raw = r'{\an8}<i>Hello</i> <font color="#ffff00"><b>Vietnam</b></font><br/>now'
        self.assertEqual(
            normalize_text_for_tts(raw, provider="edge", language="en"),
            "Hello Vietnam now",
        )
        with patch("app.tts_processor._get_vietnamese_normalizer", return_value=False):
            self.assertEqual(
                normalize_text_for_tts(
                    r'{\pos(10,20)}<i>Xin chào</i><br/><b>Việt Nam</b>',
                    provider="piper",
                    language="vi",
                ),
                "Xin chào Việt Nam",
            )
            plain_vi = "Hôm nay trời đẹp quá."
            self.assertEqual(
                normalize_text_for_tts(plain_vi, provider="piper", language="vi"),
                plain_vi,
            )

    def test_segment_tts_text_strips_markup_without_mutating_segment(self):
        workflow = VoiceWorkflow(str(PROJECT_ROOT))
        raw = r'{\an8}<i>Câu một</i><br/><font color="#ffff00"><b>two</b></font>'
        seg = {"start": 0.0, "end": 2.0, "text": raw}
        self.assertEqual(workflow._segment_tts_text(seg), "Câu một two")
        self.assertEqual(seg["text"], raw)

        edited_raw = r'{\pos(50,60)}<b>Bản đọc</b><br/><i>mới</i>'
        edited_seg = {"start": 0.0, "end": 2.0, "text": raw, "voice_edited": True, "tts_text": edited_raw}
        self.assertEqual(workflow._segment_tts_text(edited_seg), "Bản đọc mới")
        self.assertEqual(edited_seg["text"], raw)
        self.assertEqual(edited_seg["tts_text"], edited_raw)


class TestFailedSegmentTracking(unittest.TestCase):
    def test_non_capcut_failure_writes_silence_and_tracks_failed_segment_only(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            workflow = VoiceWorkflow(tmp_dir)
            segments = [
                {"start": 0.0, "end": 1.0, "text": "Segment one"},
                {"start": 1.0, "end": 2.2, "text": "Segment two fails"},
                {"start": 2.2, "end": 3.0, "text": "Segment three"},
            ]

            def fake_synth(*, text, wav_path, **kwargs):
                if "fails" in text:
                    raise RuntimeError("simulated provider error")
                return _write_non_silent_wav(wav_path)

            with patch.object(workflow.engine_runtime, "synthesize_segment", side_effect=fake_synth):
                wavs = workflow._synthesize_segment_wavs(
                    segments=segments,
                    tmp_dir=tmp_dir,
                    voice_name="edge:vi-VN-HoaiMyNeural",
                    log=False,
                )

            self.assertEqual(workflow._last_failed_segment_indices, [2])
            self.assertNotIn("_tts_failed", segments[0])
            self.assertTrue(segments[1].get("_tts_failed"))
            self.assertNotIn("_tts_failed", segments[2])
            self.assertTrue(is_valid_non_silent_wav(wavs[0]))
            self.assertTrue(os.path.isfile(wavs[1]))
            self.assertFalse(is_valid_non_silent_wav(wavs[1]))  # silence placeholder
            self.assertTrue(is_valid_non_silent_wav(wavs[2]))

    def test_capcut_batch_failure_writes_silence_and_marks_failed_segments(self):
        with tempfile.TemporaryDirectory() as tmp_dir, patch.dict(os.environ, {"CAPCUT_TTS_BATCH_SIZE": "30"}):
            workflow = VoiceWorkflow(tmp_dir)
            segments = [
                {"start": 0.0, "end": 1.0, "text": "CapCut cue 1"},
                {"start": 1.0, "end": 2.0, "text": "CapCut cue 2"},
            ]

            with patch("app.capcut.tts.synthesize_capcut_tts_batch", side_effect=RuntimeError("batch failed")):
                wavs = workflow._synthesize_segment_wavs(
                    segments=segments,
                    tmp_dir=tmp_dir,
                    voice_name="capcut:example_voice",
                    log=False,
                )

            self.assertEqual(workflow._last_failed_segment_indices, [1, 2])
            self.assertTrue(segments[0].get("_tts_failed"))
            self.assertTrue(segments[1].get("_tts_failed"))
            for wav_path in wavs:
                self.assertTrue(os.path.isfile(wav_path))
                self.assertFalse(is_valid_non_silent_wav(wav_path))

    def test_capcut_batch_partial_failure_keeps_already_written_wav_clean(self):
        with tempfile.TemporaryDirectory() as tmp_dir, patch.dict(os.environ, {"CAPCUT_TTS_BATCH_SIZE": "30"}):
            workflow = VoiceWorkflow(tmp_dir)
            segments = [
                {"start": 0.0, "end": 1.0, "text": "CapCut ok"},
                {"start": 1.0, "end": 2.0, "text": "CapCut boom"},
            ]

            def partial_batch(jobs, **kwargs):
                _write_non_silent_wav(jobs[0]["wav_path"])
                raise RuntimeError("failed on second item")

            with patch("app.capcut.tts.synthesize_capcut_tts_batch", side_effect=partial_batch):
                wavs = workflow._synthesize_segment_wavs(
                    segments=segments,
                    tmp_dir=tmp_dir,
                    voice_name="capcut:example_voice",
                    log=False,
                )

            self.assertEqual(workflow._last_failed_segment_indices, [2])
            self.assertNotIn("_tts_failed", segments[0])
            self.assertTrue(segments[1].get("_tts_failed"))
            self.assertTrue(is_valid_non_silent_wav(wavs[0]))
            self.assertTrue(os.path.isfile(wavs[1]))
            self.assertFalse(is_valid_non_silent_wav(wavs[1]))

    def test_successful_synthesis_and_cache_hit_clear_stale_tts_failed(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            workflow = VoiceWorkflow(tmp_dir)
            segments = [{"start": 0.0, "end": 1.0, "text": "Retry me", "_tts_failed": True}]
            synth_calls = []

            def fake_synth(*, wav_path, **kwargs):
                synth_calls.append(wav_path)
                return _write_non_silent_wav(wav_path)

            with patch.object(workflow.engine_runtime, "synthesize_segment", side_effect=fake_synth):
                first_wavs = workflow._synthesize_segment_wavs(
                    segments=segments,
                    tmp_dir=tmp_dir,
                    voice_name="edge:vi-VN-HoaiMyNeural",
                    log=False,
                )
            self.assertEqual(len(synth_calls), 1)
            self.assertEqual(workflow._last_failed_segment_indices, [])
            self.assertNotIn("_tts_failed", segments[0])
            self.assertTrue(is_valid_non_silent_wav(first_wavs[0]))

            # Simulate stale _tts_failed flag on a cache hit
            segments[0]["_tts_failed"] = True
            with patch.object(workflow.engine_runtime, "synthesize_segment", side_effect=fake_synth):
                cached_wavs = workflow._synthesize_segment_wavs(
                    segments=segments,
                    tmp_dir=tmp_dir,
                    voice_name="edge:vi-VN-HoaiMyNeural",
                    log=False,
                )
            self.assertEqual(len(synth_calls), 1)  # served from cache
            self.assertEqual(cached_wavs, first_wavs)
            self.assertEqual(workflow._last_failed_segment_indices, [])
            self.assertNotIn("_tts_failed", segments[0])

    def test_workflow_run_returns_failed_segments_key(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            workflow = VoiceWorkflow(tmp_dir)
            cancelled_result = workflow.run(
                segments=[{"start": 0.0, "end": 1.0, "text": "Hi"}],
                output_dir=tmp_dir,
                is_cancelled=lambda: True,
            )
            self.assertIn("failed_segments", cancelled_result)
            self.assertEqual(cancelled_result["failed_segments"], [])

            sample_segments = [
                {"start": 0.0, "end": 1.0, "text": "One"},
                {"start": 1.0, "end": 2.0, "text": "Two"},
            ]

            def fake_synth_segments(*, segments, tmp_dir, **kwargs):
                workflow._last_failed_segment_indices = [2]
                segments[1]["_tts_failed"] = True
                return [
                    _write_non_silent_wav(Path(tmp_dir) / "s0.wav"),
                    _write_non_silent_wav(Path(tmp_dir) / "s1.wav"),
                ]

            with (
                patch.object(workflow, "_synthesize_segment_wavs", side_effect=fake_synth_segments),
                patch.object(workflow, "_update_manifest_entries"),
                patch.object(workflow, "_save_pre_speed_ratios"),
                patch.object(workflow, "_apply_safe_timing_polish", side_effect=lambda **kw: kw["wavs"]),
                patch.object(workflow, "_log_segment_fit_metrics"),
                patch.object(workflow, "_apply_deficit_timing_polish", side_effect=lambda **kw: (kw["segments"], kw["wavs"])),
                patch.object(workflow, "_extend_segment_ends_to_audio"),
                patch.object(workflow.engine_runtime, "build_voice_track"),
                patch.object(workflow, "_mark_started"),
                patch.object(workflow, "_mark_completed"),
            ):
                result = workflow.run(
                    segments=sample_segments,
                    output_dir=tmp_dir,
                    voice_name="edge:vi-VN-HoaiMyNeural",
                )

            self.assertIn("failed_segments", result)
            self.assertEqual(result["failed_segments"], [2])


class TestSrtValidationNormalizationAndMerge(unittest.TestCase):
    def test_validate_srt_text_rejects_end_before_start(self):
        srt = "1\n00:00:05,000 --> 00:00:03,000\nReversed cue\n"
        is_valid, segments, error = validate_srt_text(srt)
        self.assertFalse(is_valid)
        self.assertEqual(segments, [])
        self.assertIn("ends before it starts", error)

    def test_validate_srt_text_widens_zero_duration_cue(self):
        srt = "1\n00:00:02,250 --> 00:00:02,250\nInstant cue\n"
        is_valid, segments, error = validate_srt_text(srt)
        self.assertTrue(is_valid)
        self.assertEqual(error, "")
        self.assertEqual(len(segments), 1)
        self.assertEqual(segments[0]["start"], 2.25)
        self.assertEqual(segments[0]["end"], round(2.25 + 0.1, 3))

    def test_normalize_imported_srt_segments_orders_stably_and_widens(self):
        raw_out_of_order = [
            {"start": 5.0, "end": 5.0, "text": "late_zero"},
            {"start": 1.0, "end": 0.5, "text": "early_first_rev"},
            {"start": 1.0, "end": 2.0, "text": "early_second"},
        ]
        snapshot = copy.deepcopy(raw_out_of_order)
        normalized, reordered = normalize_imported_srt_segments(raw_out_of_order)

        self.assertTrue(reordered)
        self.assertEqual(raw_out_of_order, snapshot)  # does not mutate inputs
        self.assertEqual(
            [seg["text"] for seg in normalized],
            ["early_first_rev", "early_second", "late_zero"],
        )
        self.assertEqual(normalized[0]["end"], round(1.0 + 0.1, 3))
        self.assertEqual(normalized[1]["end"], 2.0)
        self.assertEqual(normalized[2]["end"], round(5.0 + 0.1, 3))

        ordered = [
            {"start": 0.0, "end": 1.0, "text": "a"},
            {"start": 1.0, "end": 1.0, "text": "b"},
        ]
        norm_ordered, reordered_flag = normalize_imported_srt_segments(ordered)
        self.assertFalse(reordered_flag)
        self.assertEqual([seg["text"] for seg in norm_ordered], ["a", "b"])
        self.assertEqual(norm_ordered[1]["end"], round(1.0 + 0.1, 3))

    def _make_gui_stub(self, *, keep_timeline: bool):
        gui = QWidget()
        self.addCleanup(gui.deleteLater)
        gui.translated_text = QTextEdit(gui)
        gui.keep_timeline_cb = QCheckBox(gui)
        gui.keep_timeline_cb.setChecked(keep_timeline)
        base_segment = {
            "start": 0.0,
            "end": 2.0,
            "text": "Old subtitle",
            "speaker": "SPEAKER_01",
            "words": [{"word": "Old", "start": 0.0, "end": 0.5}],
            "manual_highlights": [{"word": "Old"}],
            "tts_text": "Stale TTS text",
            "tts_group_id": "grp_1",
            "tts_group_start": 0.0,
            "tts_group_end": 2.0,
            "_wav_path": "stale.wav",
            "_audio_end": 2.4,
        }
        gui.current_segments = [copy.deepcopy(base_segment)]
        gui.current_translated_segments = [copy.deepcopy(base_segment)]
        gui.translated_text.setPlainText("1\n00:00:00,000 --> 00:00:02,000\nImported subtitle\n")
        gui.validate_srt_text = validate_srt_text
        gui.extract_subtitle_text_entries = extract_subtitle_text_entries
        gui._completed_translation_provider_label = lambda: "google"
        gui._dict_segments_to_models = lambda segs, translated=True: [MagicMock(metadata={}) for _ in segs]
        for name in ("log", "apply_segments_to_timeline", "refresh_ui_state", "schedule_auto_frame_preview"):
            setattr(gui, name, MagicMock())
        return gui

    def test_apply_edited_translation_preserve_tts_metadata_false_drops_stale_fields(self):
        stale_keys = ("tts_text", "tts_group_id", "tts_group_start", "tts_group_end", "_wav_path", "_audio_end")
        for keep_timeline in (True, False):
            with self.subTest(keep_timeline=keep_timeline):
                gui = self._make_gui_stub(keep_timeline=keep_timeline)
                ok = SubtitleController(gui).apply_edited_translation(
                    show_message=False,
                    force_apply=False,
                    preserve_tts_metadata=False,
                )
                self.assertTrue(ok)
                result = gui.current_translated_segments[0]
                self.assertEqual(result["text"], "Imported subtitle")
                self.assertEqual(result["speaker"], "SPEAKER_01")
                for key in stale_keys:
                    self.assertNotIn(key, result)
                if keep_timeline:
                    self.assertEqual(result["words"], [{"word": "Old", "start": 0.0, "end": 0.5}])
                    self.assertEqual(result["manual_highlights"], [{"word": "Old"}])

    def test_apply_edited_translation_default_preserves_tts_metadata(self):
        stale_keys = ("tts_text", "tts_group_id", "tts_group_start", "tts_group_end", "_wav_path", "_audio_end")
        for keep_timeline in (True, False):
            with self.subTest(keep_timeline=keep_timeline):
                gui = self._make_gui_stub(keep_timeline=keep_timeline)
                original = copy.deepcopy(gui.current_translated_segments[0])
                ok = SubtitleController(gui).apply_edited_translation(
                    show_message=False,
                    force_apply=False,
                )
                self.assertTrue(ok)
                result = gui.current_translated_segments[0]
                self.assertEqual(result["text"], "Imported subtitle")
                self.assertEqual(result["speaker"], "SPEAKER_01")
                for key in stale_keys:
                    self.assertEqual(result[key], original[key])
                if keep_timeline:
                    self.assertEqual(result["words"], original["words"])
                    self.assertEqual(result["manual_highlights"], original["manual_highlights"])


class TestImportedSrtVoiceoverRegressionFixes(unittest.TestCase):
    def test_capcut_single_segment_retries_transient_failure_and_succeeds(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            wav_path = str(Path(tmp_dir) / "single.wav")
            client = MagicMock()
            client.session = MagicMock()
            client.synthesize.side_effect = [
                TimeoutError("transient timeout 1"),
                TimeoutError("transient timeout 2"),
                [{"speech_url": "https://offline.invalid/audio.mp3"}],
            ]

            def fake_convert(_audio_data, path, *_args, **_kwargs):
                return _write_non_silent_wav(path, duration_s=0.25, sample_rate=16000)

            clock = {"now": 0.0}

            def fake_monotonic():
                return clock["now"]

            def fake_sleep(delay):
                clock["now"] += max(float(delay), 0.05)

            with (
                patch("app.capcut.tts.CapCutTTSClient", return_value=client),
                patch("app.capcut.tts._download_audio", return_value=b"dummy-audio-bytes"),
                patch("app.capcut.tts.convert_audio_data_to_wav", side_effect=fake_convert),
                patch("app.capcut.tts.time.sleep", side_effect=fake_sleep),
                patch("app.capcut.tts.time.monotonic", side_effect=fake_monotonic),
            ):
                result = synthesize_capcut_tts_wav_16k_mono(
                    text="Xin chào",
                    wav_path=wav_path,
                    voice_id="capcut:BV421_vivn_streaming",
                )

            self.assertEqual(result, wav_path)
            self.assertEqual(client.synthesize.call_count, 3)
            self.assertTrue(is_valid_non_silent_wav(wav_path))
            with wave.open(wav_path, "rb") as wav:
                self.assertEqual(wav.getnchannels(), 1)
                self.assertEqual(wav.getsampwidth(), 2)
                self.assertEqual(wav.getframerate(), 16000)

            error_wav_path = str(Path(tmp_dir) / "voice_error.wav")
            error_client = MagicMock()
            error_client.session = MagicMock()
            error_client.synthesize.side_effect = CapCutVoiceError("unknown CapCut voice")
            with (
                patch("app.capcut.tts.CapCutTTSClient", return_value=error_client),
                patch("app.capcut.tts._download_audio", return_value=b"unused"),
                patch("app.capcut.tts.convert_audio_data_to_wav", side_effect=AssertionError("must not convert")),
                patch("app.capcut.tts.time.sleep") as mock_sleep,
            ):
                with self.assertRaises(CapCutVoiceError):
                    synthesize_capcut_tts_wav_16k_mono(
                        text="Xin chào",
                        wav_path=error_wav_path,
                        voice_id="capcut:missing_voice",
                    )

            self.assertEqual(error_client.synthesize.call_count, 1)
            mock_sleep.assert_not_called()

    def test_capcut_default_workers_and_batch_size_throttled(self):
        def make_segments(count: int, prefix: str):
            return [
                {"start": float(i), "end": float(i) + 0.9, "text": f"{prefix} {i}"}
                for i in range(count)
            ]

        def run_case(count: int, prefix: str):
            recorded_batches = []

            def fake_batch(batch_jobs, **_kwargs):
                first_idx = min(int(job["idx"]) for job in batch_jobs)
                recorded_batches.append((first_idx, len(batch_jobs)))
                for job in batch_jobs:
                    _write_non_silent_wav(job["wav_path"], duration_s=0.1)
                return batch_jobs

            with tempfile.TemporaryDirectory() as tmp_dir:
                workflow = VoiceWorkflow(tmp_dir)
                segments = make_segments(count, prefix)
                stdout_buffer = io.StringIO()
                with (
                    patch.dict(os.environ, {}, clear=False),
                    patch("app.capcut.tts.synthesize_capcut_tts_batch", side_effect=fake_batch),
                ):
                    os.environ.pop("CAPCUT_TTS_WORKERS", None)
                    os.environ.pop("CAPCUT_TTS_BATCH_SIZE", None)
                    with contextlib.redirect_stdout(stdout_buffer):
                        wavs = workflow._synthesize_segment_wavs(
                            segments=segments,
                            tmp_dir=tmp_dir,
                            voice_name="capcut:BV421_vivn_streaming",
                            log=True,
                        )

                self.assertEqual(len(wavs), count)
                self.assertTrue(all(is_valid_non_silent_wav(path) for path in wavs))
                self.assertEqual(workflow._last_failed_segment_indices, [])
                batch_sizes = [size for _first_idx, size in sorted(recorded_batches)]
                return batch_sizes, stdout_buffer.getvalue()

        batch_sizes_45, stdout_45 = run_case(45, "CapCut cue")
        self.assertEqual(batch_sizes_45, [20, 20, 5])
        self.assertIn("workers=3", stdout_45)

        batch_sizes_125, stdout_125 = run_case(125, "CapCut long cue")
        self.assertEqual(batch_sizes_125, [20, 20, 20, 20, 20, 20, 5])
        self.assertIn("workers=6", stdout_125)

    def test_voice_workflow_punctuation_fallback_rescues_interjection(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            workflow = VoiceWorkflow(tmp_dir)
            segments = [
                {"start": 0.0, "end": 1.0, "text": "Hừ,"},
                {"start": 1.0, "end": 2.0, "text": "Á..."},
            ]
            synth_calls = []

            def fake_synth(*, text, wav_path, **_kwargs):
                synth_calls.append(text)
                if text in {"Hừ,", "Á..."}:
                    raise RuntimeError("provider rejected punctuation")
                if text in {"Hừ", "Á"}:
                    return _write_non_silent_wav(wav_path, duration_s=0.1)
                raise AssertionError(f"unexpected retry text: {text!r}")

            with patch.object(workflow.engine_runtime, "synthesize_segment", side_effect=fake_synth):
                wavs = workflow._synthesize_segment_wavs(
                    segments=segments,
                    tmp_dir=tmp_dir,
                    voice_name="edge:vi-VN-HoaiMyNeural",
                    log=False,
                )

            self.assertEqual(workflow._last_failed_segment_indices, [])
            self.assertIn("Hừ", synth_calls)
            self.assertIn("Á", synth_calls)
            for wav_path in wavs:
                self.assertTrue(is_valid_non_silent_wav(wav_path))

    def test_capcut_batch_failed_item_rescued_by_isolated_retry(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            workflow = VoiceWorkflow(tmp_dir)
            segments = [{"start": 0.0, "end": 1.0, "text": "Ồ..."}]
            batch_texts = []
            synth_texts = []

            def fake_batch(batch_jobs, **_kwargs):
                batch_texts.append([job["text"] for job in batch_jobs])
                return batch_jobs

            def fake_synth(*, text, wav_path, **_kwargs):
                synth_texts.append(text)
                if text == "Ồ":
                    return _write_non_silent_wav(wav_path, duration_s=0.1)
                raise RuntimeError(f"unexpected isolated retry text: {text!r}")

            with (
                patch.dict(os.environ, {"CAPCUT_TTS_BATCH_SIZE": "20", "CAPCUT_TTS_WORKERS": "1"}),
                patch("app.capcut.tts.synthesize_capcut_tts_batch", side_effect=fake_batch),
                patch.object(workflow.engine_runtime, "synthesize_segment", side_effect=fake_synth),
            ):
                wavs = workflow._synthesize_segment_wavs(
                    segments=segments,
                    tmp_dir=tmp_dir,
                    voice_name="capcut:BV421_vivn_streaming",
                    log=False,
                )

            self.assertEqual(batch_texts, [["Ồ..."]])
            self.assertEqual(synth_texts, ["Ồ"])
            self.assertEqual(workflow._last_failed_segment_indices, [])
            self.assertTrue(is_valid_non_silent_wav(wavs[0]))

    def test_timeline_fit_speeds_up_before_truncating_and_keeps_exact_duration(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            input_wav = _write_two_tone_wav(Path(tmp_dir) / "two_tone.wav")
            output_wav = str(Path(tmp_dir) / "fitted.wav")
            target_samples = int(round(0.6 * 16000))

            with (
                patch("subprocess.Popen", side_effect=AssertionError("subprocess.Popen must not be used")),
                patch("subprocess.run", side_effect=AssertionError("subprocess.run must not be used")),
            ):
                result = fit_wav_to_duration(
                    input_wav_path=input_wav,
                    output_wav_path=output_wav,
                    target_duration_seconds=0.6,
                    mode="timeline",
                )

            self.assertEqual(result, output_wav)
            with wave.open(input_wav, "rb") as wav_in:
                input_frames = wav_in.getnframes()
                input_samples = struct.unpack(f"<{input_frames}h", wav_in.readframes(input_frames))
            with wave.open(output_wav, "rb") as wav_out:
                output_frames = wav_out.getnframes()
                output_samples = struct.unpack(f"<{output_frames}h", wav_out.readframes(output_frames))

            self.assertEqual(output_frames, target_samples)
            naive_truncation = input_samples[:target_samples]
            self.assertNotEqual(list(output_samples), list(naive_truncation))

    def test_customer_feedback_srt_parses_normalizes_and_fallback_texts_valid(self):
        feedback_srt = PROJECT_ROOT / "feedback" / "Phần 1 Vietsub.srt"
        if not feedback_srt.exists():
            self.skipTest(f"feedback SRT not available: {feedback_srt}")

        is_valid, segments, error, fmt = parse_subtitle_file(str(feedback_srt))
        self.assertTrue(is_valid, error)
        self.assertEqual(error, "")
        self.assertEqual(fmt, "srt")
        self.assertEqual(len(segments), 3629)

        normalized, _reordered = normalize_imported_srt_segments(segments)
        self.assertEqual(len(normalized), 3629)
        self.assertTrue(all(seg["end"] >= seg["start"] for seg in normalized))
        empty_texts = [
            idx
            for idx, seg in enumerate(normalized)
            if not strip_subtitle_markup_for_tts(seg.get("text", "")).strip()
        ]
        self.assertEqual(empty_texts, [])

        fallback_cases = {
            "Hừ,": "Hừ",
            "Á...": "Á",
            "Ồ...": "Ồ",
            "Hả?!": "Hả",
        }
        for raw_text, expected in fallback_cases.items():
            self.assertEqual(VoiceWorkflow._fallback_tts_text_for_retry(raw_text), expected)


if __name__ == "__main__":
    unittest.main()
