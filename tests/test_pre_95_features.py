import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np
import soundfile as sf

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
for folder in (ROOT, ROOT / "app", ROOT / "ui"):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))

from PySide6.QtWidgets import QApplication, QLabel, QTableWidget

from app.audio_mixer import (
    build_voice_track_from_srt_segments,
    normalize_tts_clip_loudness,
    patch_audio_segment_inplace,
)
from app.audio_output import (
    loudnorm_filter,
    normalize_target_lufs,
    normalize_video_audio_lufs,
)
from app.services.cache_cleanup import cleanup_cache, scan_cache_entries, scan_storage_breakdown
from app.services.system_doctor import DoctorCheck, format_doctor_report, run_system_doctor
from ui.views.cache_cleanup_dialog import build_cache_cleanup_dialog
from ui.views.system_doctor_dialog import build_system_doctor_dialog


def _sine(amp: float, seconds: float = 0.5, sr: int = 16000) -> np.ndarray:
    t = np.linspace(0.0, seconds, int(sr * seconds), endpoint=False, dtype=np.float32)
    return (np.sin(2.0 * np.pi * 440.0 * t) * float(amp)).astype(np.float32)


def _rms_db(arr: np.ndarray) -> float:
    rms = float(np.sqrt(np.mean(np.square(arr, dtype=np.float64))))
    return 20.0 * float(np.log10(max(rms, 1e-9)))


class Pre95FeaturesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_tts_loudness_balance_levels_clips_and_limits_peak(self):
        quiet = _sine(0.05)
        loud = _sine(0.85)
        quiet_out = normalize_tts_clip_loudness(quiet)
        loud_out = normalize_tts_clip_loudness(loud)
        self.assertLessEqual(abs(_rms_db(quiet_out) - _rms_db(loud_out)), 3.0)
        self.assertLessEqual(float(np.max(np.abs(quiet_out))), 0.951)
        self.assertLessEqual(float(np.max(np.abs(loud_out))), 0.951)

        # Near-silence must stay untouched (no hiss boosting).
        silence = np.zeros(8000, dtype=np.float32) + 1e-4
        self.assertTrue(np.allclose(normalize_tts_clip_loudness(silence), silence))

        with tempfile.TemporaryDirectory() as tmp:
            p_quiet = os.path.join(tmp, "q.wav")
            p_loud = os.path.join(tmp, "l.wav")
            out_balanced = os.path.join(tmp, "balanced.wav")
            out_raw = os.path.join(tmp, "raw.wav")
            sf.write(p_quiet, quiet, 16000, subtype="PCM_16")
            sf.write(p_loud, loud, 16000, subtype="PCM_16")
            segs = [
                {"start": 0.0, "end": 0.5, "text": "one"},
                {"start": 1.0, "end": 1.5, "text": "two"},
            ]
            build_voice_track_from_srt_segments(
                segments=segs, tts_wav_paths=[p_quiet, p_loud],
                output_wav_path=out_balanced, balance_loudness=True,
            )
            build_voice_track_from_srt_segments(
                segments=segs, tts_wav_paths=[p_quiet, p_loud],
                output_wav_path=out_raw, balance_loudness=False,
            )
            b_data, sr = sf.read(out_balanced, dtype="float32")
            r_data, _ = sf.read(out_raw, dtype="float32")
            b_diff = abs(_rms_db(b_data[:8000]) - _rms_db(b_data[16000:24000]))
            r_diff = abs(_rms_db(r_data[:8000]) - _rms_db(r_data[16000:24000]))
            self.assertLess(b_diff, 3.0)
            self.assertGreater(r_diff, 20.0)

            # In-place patch also applies loudness leveling.
            self.assertTrue(
                patch_audio_segment_inplace(
                    out_balanced, 0.0, 0.5, new_segment_wav_path=p_quiet, balance_loudness=True
                )
            )
            p_data, _ = sf.read(out_balanced, dtype="float32")
            self.assertLess(abs(_rms_db(p_data[:8000]) - _rms_db(p_data[16000:24000])), 3.0)

    def test_lufs_normalization_helpers_and_real_ffmpeg(self):
        self.assertEqual(normalize_target_lufs(None), "off")
        self.assertEqual(normalize_target_lufs("off"), "off")
        self.assertEqual(normalize_target_lufs("-14"), "-14")
        self.assertEqual(normalize_target_lufs(-16.2), "-16")
        self.assertEqual(normalize_target_lufs("invalid"), "off")
        self.assertEqual(loudnorm_filter("off"), "")
        self.assertEqual(loudnorm_filter("-14"), "loudnorm=I=-14.0:TP=-1.5:LRA=11")

        self.assertFalse(normalize_video_audio_lufs("missing.mp4", "-14"))
        self.assertFalse(normalize_video_audio_lufs("missing.mp4", "off"))

        ffmpeg = shutil.which("ffmpeg")
        if ffmpeg:
            with tempfile.TemporaryDirectory() as tmp:
                mp4 = os.path.join(tmp, "sample.mp4")
                subprocess.run(
                    [
                        ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
                        "-f", "lavfi", "-i", "color=c=black:s=64x64:d=1.0",
                        "-f", "lavfi", "-i", "sine=frequency=440:duration=1.0",
                        "-af", "volume=-24dB",
                        "-c:v", "libx264", "-preset", "ultrafast",
                        "-c:a", "aac", mp4,
                    ],
                    check=True,
                )
                self.assertTrue(
                    normalize_video_audio_lufs(mp4, "-14", ffmpeg_path=ffmpeg, audio_quality="standard")
                )
                self.assertTrue(os.path.isfile(mp4) and os.path.getsize(mp4) > 0)

    def test_system_doctor_checks_report_and_dialog(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fake_usage = shutil._ntuple_diskusage(10 * 1024**3, 9.5 * 1024**3, 0.5 * 1024**3)
            with patch("app.services.system_doctor.shutil.disk_usage", return_value=fake_usage):
                checks = run_system_doctor(root)
            by_key = {c.key: c for c in checks}
            self.assertEqual(by_key["disk"].status, "error")
            self.assertEqual(by_key["extension"].status, "warn")
            self.assertEqual(by_key["write"].status, "ok")
            report = format_doctor_report(checks)
            self.assertIn("CapCap System Doctor Report", report)
            self.assertIn("[ERROR] Disk Space", report)

            with patch("ui.views.system_doctor_dialog.run_system_doctor", return_value=checks):
                dialog = build_system_doctor_dialog(tmp)
                self.addCleanup(dialog.deleteLater)
                table = dialog.findChild(QTableWidget, "doctorTable")
                self.assertEqual(table.rowCount(), len(checks))

    def test_normalize_video_audio_lufs_uses_bundled_ffmpeg_path(self):
        import app.video_processor as app_video_processor

        with tempfile.TemporaryDirectory() as tmp:
            fake_ffmpeg = os.path.join(tmp, "ffmpeg.exe")
            Path(fake_ffmpeg).write_bytes(b"fake-ffmpeg")
            video_path = os.path.join(tmp, "sample.mp4")
            Path(video_path).write_bytes(b"fake-video")
            calls = []

            def fake_run(cmd, **_kwargs):
                calls.append(cmd)
                Path(cmd[-1]).write_bytes(b"normalized")
                return SimpleNamespace(returncode=0)

            with patch.object(app_video_processor, "_ffmpeg_path", return_value=fake_ffmpeg), \
                 patch.object(app_video_processor, "_has_audio_stream", return_value=True), \
                 patch("app.audio_output.shutil.which", return_value=None), \
                 patch("app.audio_output.subprocess.run", side_effect=fake_run):
                self.assertTrue(normalize_video_audio_lufs(video_path, "-14"))
            self.assertEqual(calls[0][0], fake_ffmpeg)
            self.assertTrue(os.path.isfile(video_path))

    def test_system_doctor_resolves_ffmpeg_and_ffprobe_via_runtime_getters(self):
        import video_processor

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "root"
            root.mkdir()
            fake_ffmpeg = root / "ffmpeg.exe"
            fake_ffprobe = root / "ffprobe.exe"
            fake_ffmpeg.write_bytes(b"fake-ffmpeg")
            fake_ffprobe.write_bytes(b"fake-ffprobe")
            with patch.object(video_processor, "_ffmpeg_path", return_value=str(fake_ffmpeg)), \
                 patch.object(video_processor, "_ffprobe_path", return_value=str(fake_ffprobe)), \
                 patch("app.services.system_doctor.shutil.which", return_value=None):
                by_key = {c.key: c for c in run_system_doctor(root)}
            self.assertEqual(by_key["ffmpeg"].status, "ok")
            self.assertEqual(by_key["ffmpeg"].detail, str(fake_ffmpeg))
            self.assertEqual(by_key["ffprobe"].status, "ok")
            self.assertEqual(by_key["ffprobe"].detail, str(fake_ffprobe))

    def test_system_doctor_browser_extension_bundled_fallback_only_when_frozen(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "root"
            root.mkdir()
            ext_dir = Path(tmp) / "bundled_extension"
            ext_dir.mkdir()
            (ext_dir / "manifest.json").write_text("{}", encoding="utf-8")
            (ext_dir / "content.js").write_text("//", encoding="utf-8")
            with patch("app.utils.browser_extension_utils.get_browser_extension_dir", return_value=str(ext_dir)):
                with patch.object(sys, "frozen", True, create=True):
                    frozen = {c.key: c for c in run_system_doctor(root)}
                normal = {c.key: c for c in run_system_doctor(root)}
            self.assertEqual(frozen["extension"].status, "ok")
            self.assertEqual(frozen["extension"].detail, str(ext_dir))
            self.assertEqual(normal["extension"].status, "warn")

    def test_voice_workflow_forwards_balance_loudness_from_settings(self):
        from app.workflows.voice_workflow import VoiceWorkflow

        with tempfile.TemporaryDirectory() as tmp:
            wf = VoiceWorkflow.__new__(VoiceWorkflow)
            wf._cancelled = False
            state = SimpleNamespace(settings={"tts_loudness_balance": False})
            wf._load_state = lambda project_state_path="": state
            wf._mark_started = lambda *args, **kwargs: None
            wf._mark_completed = lambda *args, **kwargs: None
            wf._normalizer_dictionary_from_state = lambda _state: {}
            wf._normalizer_signature = lambda _dictionary: ""
            wf._clamp_requested_speed = lambda speed: float(speed)
            wf._voice_provider = lambda _voice_name: "piper"
            wf._prepare_segments_for_tts = lambda segments, **kwargs: [dict(s) for s in segments]
            wf._provider_native_speed = lambda *, provider, requested_speed: float(requested_speed)
            wf._synthesize_segment_wavs = lambda **kwargs: [
                os.path.join(tmp, "seg.wav") for _ in kwargs.get("segments", [])
            ]
            wf._update_manifest_entries = lambda **kwargs: None
            wf._save_pre_speed_ratios = lambda **kwargs: None
            wf._apply_safe_timing_polish = lambda *, segments, wavs, **kwargs: list(wavs)
            wf._log_segment_fit_metrics = lambda **kwargs: None
            wf._apply_deficit_timing_polish = lambda *, segments, wavs, **kwargs: (list(segments), list(wavs))
            wf._extend_segment_ends_to_audio = lambda **kwargs: None
            recorded = {}

            class FakeRuntime:
                def build_voice_track(self, **kwargs):
                    recorded.update(kwargs)
                    return kwargs["output_wav_path"]

            wf.engine_runtime = FakeRuntime()
            result = wf.run(
                segments=[{"start": 0.0, "end": 1.0, "text": "xin chào"}],
                output_dir=tmp,
                voice_name="ngochuyen",
            )
            self.assertTrue(result["voice_track"])
            self.assertIs(recorded.get("balance_loudness"), False)

    def test_voice_signature_tracks_balance_loudness_and_speaker_base_speed(self):
        from app.services.project_service import ProjectService

        with tempfile.TemporaryDirectory() as tmp:
            service = ProjectService(tmp)
            seg = {"start": 0.0, "end": 1.0, "text": "hello"}
            sig_default = service.build_voice_signature([dict(seg)])
            sig_true = service.build_voice_signature([dict(seg)], balance_loudness=True)
            sig_false = service.build_voice_signature([dict(seg)], balance_loudness=False)
            self.assertEqual(sig_default, sig_true)
            self.assertNotEqual(sig_default, sig_false)

            sig_speed_one = service.build_voice_signature([dict(seg, speaker_base_speed=1.0)])
            sig_speed_115 = service.build_voice_signature([dict(seg, speaker_base_speed=1.15)])
            self.assertEqual(sig_default, sig_speed_one)
            self.assertNotEqual(sig_default, sig_speed_115)

    def test_cache_cleanup_protects_active_project_and_logs(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            temp_dir = root / "temp"
            active = temp_dir / "projects" / "proj_active"
            old_proj = temp_dir / "projects" / "proj_old"
            recent_big = temp_dir / "projects" / "proj_recent_big"
            mid_proj = temp_dir / "projects" / "proj_mid"
            for folder in (active, old_proj, recent_big, mid_proj):
                folder.mkdir(parents=True, exist_ok=True)
            (temp_dir / "debug.log").write_text("keep log", encoding="utf-8")

            now = time.time()
            old_ts = now - 30 * 86400
            mid_ts = now - 5 * 86400
            new_ts = now - 1 * 86400

            def _fill(path: Path, size: int, mtime: float):
                path.write_bytes(b"x" * size)
                os.utime(path, (mtime, mtime))

            _fill(active / "a.bin", 2 * 1024 * 1024, old_ts)
            _fill(old_proj / "b.bin", 2 * 1024 * 1024, old_ts)
            _fill(mid_proj / "c.bin", 2 * 1024 * 1024, mid_ts)
            _fill(recent_big / "d.bin", 2 * 1024 * 1024, new_ts)

            entries = scan_cache_entries(root, active_project_id="proj_active")
            names = {e.path.name: e.protected for e in entries}
            self.assertTrue(names["proj_active"])
            self.assertFalse(names["proj_old"])
            self.assertNotIn("debug.log", names)

            # Dry run reports what would be removed without deleting.
            dry = cleanup_cache(
                root, active_project_id="proj_active",
                max_size_mb=4.5, max_age_days=14, dry_run=True, now_ts=now,
            )
            self.assertTrue(old_proj.exists())
            self.assertTrue(mid_proj.exists())
            self.assertIn(str(old_proj), dry.removed_paths)
            self.assertIn(str(mid_proj), dry.removed_paths)
            self.assertNotIn(str(active), dry.removed_paths)

            # Live run deletes expired + oldest over-budget, preserving active & logs.
            res = cleanup_cache(
                root, active_project_id="proj_active",
                max_size_mb=4.5, max_age_days=14, dry_run=False, now_ts=now,
            )
            self.assertFalse(old_proj.exists())
            self.assertFalse(mid_proj.exists())
            self.assertTrue(active.exists())
            self.assertTrue(recent_big.exists())
            self.assertTrue((temp_dir / "debug.log").exists())
            self.assertGreater(res.removed_bytes, 3 * 1024 * 1024)

            dialog = build_cache_cleanup_dialog(tmp, active_project_id="proj_active")
            self.addCleanup(dialog.deleteLater)
            stats = dialog.findChild(QLabel, "cacheStatsLabel")
            self.assertIsNotNone(stats)
            self.assertIn("MB", stats.text())

            # Storage breakdown ranks existing projects and caches largest-first.
            big_proj = root / "projects" / "big_project"
            big_proj.mkdir(parents=True, exist_ok=True)
            (big_proj / "video.bin").write_bytes(b"z" * (3 * 1024 * 1024))
            items = scan_storage_breakdown(root, active_project_id="proj_active")
            self.assertEqual(items[0].label, "big_project")
            self.assertEqual(items[0].group, "project")
            self.assertTrue(any(i.group == "cache" and i.protected for i in items))

            dialog2 = build_cache_cleanup_dialog(tmp, active_project_id="proj_active")
            self.addCleanup(dialog2.deleteLater)
            table = dialog2.findChild(QTableWidget, "storageTable")
            self.assertIsNotNone(table)
            self.assertEqual(table.rowCount(), len(items))
            self.assertEqual(table.item(0, 0).text(), "big_project")

    def test_soft_gender_hint_flow_from_f0_to_character_analysis(self):
        import json
        from app.services.speaker_diarization_service import classify_soft_gender
        from app.workflows.prepare_workflow import PrepareWorkflow
        from app.services.character_workspace import analyze_characters

        self.assertEqual(classify_soft_gender(115.0), "male")
        self.assertEqual(classify_soft_gender(140.0), "unknown")
        self.assertEqual(classify_soft_gender(165.0), "unknown")
        self.assertEqual(classify_soft_gender(190.0), "unknown")
        self.assertEqual(classify_soft_gender(225.0), "female")
        self.assertEqual(classify_soft_gender(None), "unknown")

        segs = [
            {"start": 0.0, "end": 2.0, "text": "a"},
            {"start": 2.0, "end": 4.0, "text": "b"},
            {"start": 4.0, "end": 6.0, "text": "c"},
        ]
        turns = [
            {"start": 0.0, "end": 2.0, "speaker": "SPEAKER_00", "gender": "male"},
            {"start": 2.0, "end": 4.0, "speaker": "SPEAKER_01", "gender": "female"},
            {"start": 4.0, "end": 6.0, "speaker": "SPEAKER_02", "gender": "unknown"},
        ]
        labeled = PrepareWorkflow._apply_speaker_labels(segs, turns)
        self.assertEqual(labeled[0]["speaker_gender"], "male")
        self.assertEqual(labeled[1]["speaker_gender"], "female")
        self.assertNotIn("speaker_gender", labeled[2])

        captured = {}

        class _FakeOrch:
            def _run_video_analysis(self, generate, rows, _provider, progress, is_canceled, **_kw):
                def _fake_gen(system_msg, user_msg, **_gkw):
                    captured["system"] = system_msg
                    captured["user"] = json.loads(user_msg)
                    return json.dumps({
                        "context": "ok",
                        "profiles": {
                            "SPEAKER_00": {"name": "A", "gender": "Nam", "role": "", "description": "", "relations": {}},
                        },
                    })
                return generate(rows, _fake_gen, progress=progress, is_canceled=is_canceled)

        with patch("translation.TranslationOrchestrator", return_value=_FakeOrch()):
            result = analyze_characters(labeled, "zh", "vi")
        self.assertEqual(
            captured["user"]["voice_pitch_hints"],
            {"SPEAKER_00": "low_pitch_hint_male", "SPEAKER_01": "high_pitch_hint_female"},
        )
        self.assertIn("pitch hints", captured["system"])
        self.assertEqual(result["profiles"]["SPEAKER_00"]["gender"], "Nam")


if __name__ == "__main__":
    unittest.main()
