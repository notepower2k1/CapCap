"""Recovery contracts; all synthesis and downloads are simulated locally."""
import json
import os
import sys
import tempfile
import threading
import unittest
import wave
from pathlib import Path
from unittest.mock import MagicMock, patch

import requests

ROOT = Path(__file__).resolve().parents[1]
for directory in (ROOT, ROOT / "app"):
    if str(directory) not in sys.path:
        sys.path.insert(0, str(directory))

from app.capcut import tts
from app.services.processing_queue import ProcessingQueue
from app.utils import voice_preview_utils as cache
from app.workflows.voice_workflow import VoiceWorkflow


def write_wav(path, *, silent=False):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as output:
        output.setnchannels(1)
        output.setsampwidth(2)
        output.setframerate(16000)
        output.writeframes((b"\0\0" if silent else b"\x10\x01") * 1600)
    return str(path)


class TTSRecoveryTests(unittest.TestCase):
    def test_second_run_reuses_success_and_retries_only_silent_placeholder(self):
        for voice in ("edge:vi-VN-HoaiMyNeural", "capcut:test"):
            with self.subTest(voice=voice), tempfile.TemporaryDirectory() as folder:
                workflow = VoiceWorkflow(folder)
                calls = []

                def synthesize(**kwargs):
                    calls.append(kwargs["text"])
                    if kwargs["text"] == "retry" and calls.count("retry") == 1:
                        raise requests.Timeout("temporary provider failure")
                    return write_wav(kwargs["wav_path"])

                workflow.engine_runtime.synthesize_segment = MagicMock(side_effect=synthesize)
                arguments = dict(
                    segments=[{"text": "keep", "start": 0, "end": 1},
                              {"text": "retry", "start": 1, "end": 2}],
                    tmp_dir=folder, voice_name=voice, log=False,
                )
                with patch.dict(os.environ, {"CAPCUT_TTS_BATCH_SIZE": "1", "CAPCUT_TTS_WORKERS": "1"}):
                    first_paths = workflow._synthesize_segment_wavs(**arguments)
                    first_manifest = cache.load_manifest(folder)
                    self.assertTrue(first_manifest["segments"]["0"]["synthesis_succeeded"])
                    self.assertFalse(first_manifest["segments"]["1"]["synthesis_succeeded"])
                    self.assertEqual(len(first_manifest["by_cache_key"]), 1)
                    kept_bytes = Path(first_paths[0]).read_bytes()
                    # A fresh workflow mirrors restarting the application.
                    restarted = VoiceWorkflow(folder)
                    restarted.engine_runtime.synthesize_segment = workflow.engine_runtime.synthesize_segment
                    second_paths = restarted._synthesize_segment_wavs(**arguments)

                self.assertEqual(calls, ["keep", "retry", "retry"])
                self.assertEqual(Path(second_paths[0]).read_bytes(), kept_bytes)
                self.assertTrue(all(cache.is_valid_non_silent_wav(p) for p in second_paths))
                self.assertEqual(len(cache.load_manifest(folder)["by_cache_key"]), 2)

    def test_legacy_silent_or_truncated_cache_is_regenerated(self):
        with tempfile.TemporaryDirectory() as folder:
            workflow = VoiceWorkflow(folder)
            workflow.engine_runtime.synthesize_segment = MagicMock(side_effect=lambda **kw: write_wav(kw["wav_path"]))
            arguments = dict(segments=[{"text": "hello", "start": 0, "end": 1}],
                             tmp_dir=folder, voice_name="edge:test", log=False)
            path = workflow._synthesize_segment_wavs(**arguments)[0]
            for corrupted in ("silence", "truncated"):
                with self.subTest(corrupted=corrupted):
                    manifest = cache.load_manifest(folder)
                    for entries in (manifest["segments"], manifest["by_cache_key"]):
                        for entry in entries.values():
                            entry.pop("synthesis_succeeded", None)  # pre-fix manifest
                    cache.save_manifest(folder, manifest)
                    write_wav(path, silent=corrupted == "silence")
                    if corrupted == "truncated":
                        Path(path).write_bytes(Path(path).read_bytes()[:100])
                    self.assertFalse(cache.is_valid_non_silent_wav(path))
                    workflow._synthesize_segment_wavs(**arguments)
                    self.assertTrue(cache.is_valid_non_silent_wav(path))
            self.assertEqual(workflow.engine_runtime.synthesize_segment.call_count, 3)

    def test_cancel_keeps_completed_audio_and_restart_only_requests_remaining(self):
        with tempfile.TemporaryDirectory() as folder:
            workflow = VoiceWorkflow(folder)
            calls = []

            def synthesize(**kwargs):
                calls.append(kwargs["text"])
                result = write_wav(kwargs["wav_path"])
                workflow._cancelled = True
                return result

            workflow.engine_runtime.synthesize_segment = MagicMock(side_effect=synthesize)
            arguments = dict(segments=[{"text": "first", "start": 0, "end": 1},
                                       {"text": "second", "start": 1, "end": 2}],
                             tmp_dir=folder, voice_name="edge:test", log=False)
            result = workflow._synthesize_segment_wavs(**arguments)
            self.assertTrue(cache.is_valid_non_silent_wav(result[0]))
            self.assertEqual(result[1], "")
            self.assertEqual(len(cache.load_manifest(folder)["by_cache_key"]), 1)

            restarted = VoiceWorkflow(folder)
            restarted.engine_runtime.synthesize_segment = workflow.engine_runtime.synthesize_segment
            restarted._synthesize_segment_wavs(**arguments)
            self.assertEqual(calls, ["first", "second"])

    def test_capcut_cancel_retains_downloaded_items_from_incomplete_batch(self):
        with tempfile.TemporaryDirectory() as folder:
            workflow = VoiceWorkflow(folder)

            def batch(jobs, **kwargs):
                write_wav(jobs[0]["wav_path"])
                workflow._cancelled = True
                return []

            with patch.object(tts, "synthesize_capcut_tts_batch", side_effect=batch), \
                 patch.dict(os.environ, {"CAPCUT_TTS_BATCH_SIZE": "30", "CAPCUT_TTS_WORKERS": "1"}):
                paths = workflow._synthesize_segment_wavs(
                    segments=[{"text": "first", "start": 0, "end": 1},
                              {"text": "second", "start": 1, "end": 2}],
                    tmp_dir=folder, voice_name="capcut:test", log=False,
                )
            self.assertTrue(cache.is_valid_non_silent_wav(paths[0]))
            self.assertEqual(paths[1], "")
            self.assertEqual(len(cache.load_manifest(folder)["by_cache_key"]), 1)

    def test_success_is_checkpointed_before_next_job_finishes(self):
        with tempfile.TemporaryDirectory() as folder:
            workflow = VoiceWorkflow(folder)
            checkpoint_observed = threading.Event()

            def synthesize(**kwargs):
                if kwargs["text"] == "second":
                    checkpoint_observed.wait(3)
                return write_wav(kwargs["wav_path"])

            def progress(message):
                if "1/2" in message:
                    try:
                        manifest = cache.load_manifest(folder)
                        self.assertEqual(manifest["segments"]["0"]["text"], "first")
                        self.assertTrue(manifest["segments"]["0"]["synthesis_succeeded"])
                    finally:
                        checkpoint_observed.set()
                    raise RuntimeError("simulated coordinator interruption")

            workflow.engine_runtime.synthesize_segment = MagicMock(side_effect=synthesize)
            with patch("app.workflows.voice_workflow.time.monotonic", side_effect=range(0, 100, 2)):
                with self.assertRaisesRegex(RuntimeError, "coordinator interruption"):
                    workflow._synthesize_segment_wavs(
                        segments=[{"text": "first", "start": 0, "end": 1},
                                  {"text": "second", "start": 1, "end": 2}],
                        tmp_dir=folder, voice_name="edge:test", on_progress=progress, log=False,
                    )
            self.assertEqual(len(cache.load_manifest(folder)["by_cache_key"]), 1)

    def test_failed_atomic_save_keeps_previous_manifest_and_cleans_temporary(self):
        with tempfile.TemporaryDirectory() as folder:
            original = {"segments": {"0": {"text": "keep"}}, "by_cache_key": {}}
            cache.save_manifest(folder, original)
            with patch.object(cache.os, "replace", side_effect=OSError("disk unavailable")):
                with self.assertRaises(OSError):
                    cache.save_manifest(folder, {"segments": {}, "by_cache_key": {}})
            self.assertEqual(cache.load_manifest(folder), original)
            self.assertEqual(list(Path(folder).glob("*.tmp")), [])

    def test_malformed_manifest_maps_do_not_break_resume(self):
        with tempfile.TemporaryDirectory() as folder:
            Path(cache.manifest_path(folder)).write_text(
                json.dumps({"segments": {"0": None, "1": {"text": "keep"}}, "by_cache_key": []}),
                encoding="utf-8",
            )
            self.assertEqual(cache.load_manifest(folder),
                             {"segments": {"1": {"text": "keep"}}, "by_cache_key": {}})

    def test_interrupted_export_retry_remains_export_after_reload(self):
        with tempfile.TemporaryDirectory() as folder:
            store = ProcessingQueue(folder)
            store.jobs = [{"id": "job", "video": "video.mp4", "task": "export", "status": "running"}]
            store.save()
            restored = ProcessingQueue(folder)
            self.assertEqual(restored.jobs[0]["status"], "interrupted")
            restored.retry(restored.jobs[0])
            saved = ProcessingQueue(folder).jobs[0]
            self.assertEqual((saved["status"], saved["task"]), ("pending", "export"))

    def test_capcut_partial_download_failure_resynthesizes_only_missing_item(self):
        with tempfile.TemporaryDirectory() as folder:
            jobs = [{"text": name, "wav_path": str(Path(folder) / f"{name}.wav")} for name in ("one", "two")]
            client = MagicMock()
            client.synthesize.side_effect = lambda texts, **kw: [{"speech_url": name} for name in texts]
            downloads = []

            def download(session, url, cancelled):
                downloads.append(url)
                if url == "two" and downloads.count("two") == 1:
                    raise requests.ConnectionError("download failed")
                return b"audio"

            with patch.object(tts, "CapCutTTSClient", return_value=client), \
                 patch.object(tts, "_download_audio", side_effect=download), \
                 patch.object(tts, "convert_audio_data_to_wav", side_effect=lambda data, path: write_wav(path)):
                result = tts.synthesize_capcut_tts_batch(jobs, voice_id="capcut:test")
            self.assertEqual(result, jobs)
            self.assertEqual([call.args[0] for call in client.synthesize.call_args_list], [["one", "two"], ["two"]])
            self.assertEqual(downloads.count("one"), 1)
            self.assertTrue(all(cache.is_valid_non_silent_wav(job["wav_path"]) for job in jobs))

    def test_capcut_download_retries_transient_get_once(self):
        session = MagicMock()
        session.get.side_effect = [requests.Timeout(), MagicMock(content=b"audio")]
        with patch.object(tts.time, "monotonic", side_effect=[0, 2]):
            self.assertEqual(tts._download_audio(session, "signed-url"), b"audio")
        self.assertEqual(session.get.call_count, 2)
        session.post.assert_not_called()

    def test_capcut_permanent_download_error_is_not_retried(self):
        session = MagicMock()
        session.get.side_effect = requests.HTTPError(response=MagicMock(status_code=401))
        with self.assertRaises(requests.HTTPError):
            tts._download_audio(session, "signed-url")
        session.get.assert_called_once()

    def test_capcut_download_cancellation_prevents_retry(self):
        session = MagicMock()
        session.get.side_effect = requests.Timeout()
        with patch.object(tts.time, "monotonic", return_value=0):
            self.assertIsNone(tts._download_audio(session, "signed-url", MagicMock(side_effect=[False, True])))
        session.get.assert_called_once()


if __name__ == "__main__":
    unittest.main()
