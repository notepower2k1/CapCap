"""Legacy Windows stdout must not turn Unicode media paths into job failures."""
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import wave

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))
from worker_stdio import configure_worker_text_streams


class WorkerStdioTests(unittest.TestCase):
    def test_legacy_streams_write_utf8_without_losing_unicode(self):
        buffers = [io.BytesIO(), io.BytesIO()]
        streams = [io.TextIOWrapper(buffer, encoding="cp1252", errors="strict") for buffer in buffers]
        text = "\u1ee5_\u4e2d\u6587_\U0001f3ac.mp4"
        with patch.object(sys, "stdout", streams[0]), patch.object(sys, "stderr", streams[1]):
            configure_worker_text_streams()
            for stream in streams:
                print(text, file=stream, flush=True)
        self.assertTrue(all(buffer.getvalue().decode("utf-8").strip() == text for buffer in buffers))

    def test_absent_closed_and_custom_streams_do_not_abort_startup(self):
        closed = io.TextIOWrapper(io.BytesIO())
        closed.close()
        for stream in (None, closed, io.StringIO()):
            with self.subTest(stream=type(stream).__name__), patch.object(sys, "stdout", stream), patch.object(sys, "stderr", stream):
                configure_worker_text_streams()

    def test_queue_entrypoint_extracts_real_unicode_media_with_legacy_streams(self):
        ffmpeg = ROOT / "bin" / "ffmpeg" / "ffmpeg.exe"
        if not ffmpeg.is_file():
            self.skipTest("Bundled FFmpeg unavailable")
        with tempfile.TemporaryDirectory() as folder:
            directory = Path(folder)
            video = directory / "\u4e2d\u6587_\u1ee5_\U0001f3ac.mp4"
            audio = directory / "\u00e2m_thanh.wav"
            subprocess.run([str(ffmpeg), "-v", "error", "-y", "-f", "lavfi", "-i",
                            "sine=frequency=440:duration=0.2", "-c:a", "aac", str(video)], check=True, capture_output=True)
            result = directory / "result.json"
            spec = directory / "job.json"
            spec.write_text(json.dumps(dict(workspace=folder, video=str(video), config={}, result_file=str(result))), encoding="utf-8")
            script = '''
import sys, os, json
from pathlib import Path
sys.path.insert(0, str(Path.cwd() / 'app'))
import queue_worker
import video_processor
sys.stdout.reconfigure(encoding='cp1252', errors='strict')
sys.stderr.reconfigure(encoding='cp1252', errors='strict')
spec = json.loads(Path(os.environ['CAPCAP_QUEUE_JOB_FILE']).read_text(encoding='utf-8'))
audio = str(Path(spec['workspace']) / '\\u00e2m_thanh.wav')
try:
    video_processor.extract_audio(spec['video'], audio)
except UnicodeEncodeError:
    print('LEGACY_LOG_FAILURE_REPRODUCED', flush=True)
else:
    raise AssertionError('Expected the original logging failure with CP1252')
def job(workspace, video, config, progress, **kwargs):
    assert video_processor.extract_audio(video, audio)
    print(video, file=sys.stderr, flush=True)
    return {'status': 'processed', 'output': audio}
queue_worker.run_job = job
queue_worker.main()
'''
            run = subprocess.run([sys.executable, "-c", script], cwd=ROOT,
                                 env=dict(os.environ, CAPCAP_QUEUE_JOB_FILE=str(spec), QT_QPA_PLATFORM="offscreen"),
                                 capture_output=True, timeout=45)
            self.assertEqual(run.returncode, 0, run.stderr.decode("utf-8", errors="replace"))
            self.assertIn("LEGACY_LOG_FAILURE_REPRODUCED", run.stdout.decode("utf-8"))
            self.assertIn(str(video), run.stdout.decode("utf-8"))
            self.assertIn(str(video), run.stderr.decode("utf-8"))
            self.assertEqual(json.loads(result.read_text(encoding="utf-8"))["status"], "processed")
            with wave.open(str(audio)) as wav:
                self.assertEqual((wav.getframerate(), wav.getnchannels()), (16000, 1))
                self.assertGreater(wav.getnframes(), 0)
