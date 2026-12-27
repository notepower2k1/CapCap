import array
from contextlib import contextmanager
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.services import source_render
from app.services.source_render import SourcePart, _assemble, edited_audio, edited_video
from app.services.source_segment_cache import SourceSegmentCache, build_segment_key


FFMPEG = ROOT / "bin/ffmpeg/ffmpeg.exe"
FFPROBE = ROOT / "bin/ffmpeg/ffprobe.exe"


def _is_concat_cmd(args) -> bool:
    return "-f" in args and "concat" in args


def _segment_files(cache_dir: Path) -> list[Path]:
    seg_dir = Path(cache_dir) / "segments"
    if not seg_dir.is_dir():
        return []
    return sorted(p for p in seg_dir.iterdir() if p.is_file() and p.name.startswith("seg_"))


def _tmp_files(cache_dir: Path) -> list[Path]:
    seg_dir = Path(cache_dir) / "segments"
    if not seg_dir.is_dir():
        return []
    return sorted(p for p in seg_dir.iterdir() if ".tmp." in p.name)


class SegmentKeyAndCacheUnitTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.cache_dir = self.root / "source_edits"
        self.sig = ("D:/video.mp4", 12345, 999999)
        self.v_settings = (64, 48, "1:1", "10/1", ("-color_range", "tv"), "tv")
        self.a_settings = (44100, 2, "stereo")

    def tearDown(self):
        self._tmp.cleanup()

    def test_key_ignores_destination_time_and_invalidates_on_relevant_fields(self):
        base = build_segment_key("video", "v1", self.sig, 2.0, 1.0, 10, self.v_settings)
        # Same source_start, speed, rounded count, settings -> identical key.
        same = build_segment_key("video", "v1", self.sig, 2.0, 1.0, 10, self.v_settings)
        self.assertEqual(base, same)
        self.assertEqual(
            build_segment_key("video", "v1", self.sig, -0.0, 1.0, 10, self.v_settings),
            build_segment_key("video", "v1", self.sig, 0.0, 1.0, 10, self.v_settings),
        )

        # Every relevant field changes the key.
        self.assertNotEqual(base, build_segment_key("audio", "v1", self.sig, 2.0, 1.0, 10, self.v_settings))
        self.assertNotEqual(base, build_segment_key("video", "v2", self.sig, 2.0, 1.0, 10, self.v_settings))
        self.assertNotEqual(base, build_segment_key("video", "v1", ("D:/video.mp4", 12346, 999999), 2.0, 1.0, 10, self.v_settings))
        self.assertNotEqual(base, build_segment_key("video", "v1", ("D:/video.mp4", 12345, 1000000), 2.0, 1.0, 10, self.v_settings))
        self.assertNotEqual(base, build_segment_key("video", "v1", self.sig, 2.1, 1.0, 10, self.v_settings))
        self.assertNotEqual(base, build_segment_key("video", "v1", self.sig, None, 1.0, 10, self.v_settings))
        self.assertNotEqual(base, build_segment_key("video", "v1", self.sig, 2.0, 1.5, 10, self.v_settings))
        self.assertNotEqual(base, build_segment_key("video", "v1", self.sig, 2.0, 1.0, 11, self.v_settings))
        self.assertNotEqual(base, build_segment_key("video", "v1", self.sig, 2.0, 1.0, 10, (128, 48, "1:1", "10/1", ("-color_range", "tv"), "tv")))
        self.assertNotEqual(base, build_segment_key("audio", "a1", self.sig, 2.0, 1.0, 1000, self.a_settings))
        self.assertNotEqual(
            build_segment_key("audio", "a1", self.sig, 2.0, 1.0, 1000, (44100, 2, "stereo")),
            build_segment_key("audio", "a1", self.sig, 2.0, 1.0, 1000, (48000, 2, "stereo")),
        )
        # Gap key ignores speed difference and cannot collide with source_start=0.0.
        gap_a = build_segment_key("video", "v1", self.sig, None, 1.0, 10, self.v_settings)
        gap_b = build_segment_key("video", "v1", self.sig, None, 2.5, 10, self.v_settings)
        src_zero = build_segment_key("video", "v1", self.sig, 0.0, 1.0, 10, self.v_settings)
        self.assertEqual(gap_a, gap_b)
        self.assertNotEqual(gap_a, src_zero)

    def test_store_and_materialize_prefer_hardlink_and_fallback_cleanly(self):
        cache = SourceSegmentCache(self.cache_dir, max_bytes=1024 * 1024)
        key = build_segment_key("video", "v1", self.sig, 0.0, 1.0, 10, self.v_settings)
        src = self.root / "encoded.mp4"
        src.write_bytes(b"video-bytes" * 100)

        self.assertTrue(cache.store("video", ".mp4", key, src))
        cached = cache.entry_path("video", ".mp4", key)
        self.assertTrue(cached.is_file())
        self.assertTrue(cached.resolve().is_relative_to(self.cache_dir.resolve()))
        self.assertTrue(os.path.samefile(src, cached))

        dst = self.root / "out.mp4"
        self.assertTrue(cache.materialize("video", ".mp4", key, dst))
        self.assertTrue(os.path.samefile(cached, dst))
        self.assertEqual(dst.read_bytes(), src.read_bytes())

        # Simulate unsupported hardlinks -> falls back to copy without leftover temp files.
        key2 = build_segment_key("video", "v1", self.sig, 1.0, 1.0, 10, self.v_settings)
        dst2 = self.root / "out2.mp4"
        with patch("app.services.source_segment_cache.os.link", side_effect=OSError("no link")):
            self.assertTrue(cache.store("video", ".mp4", key2, src))
            self.assertTrue(cache.materialize("video", ".mp4", key2, dst2))
        self.assertEqual(dst2.read_bytes(), src.read_bytes())
        self.assertEqual(_tmp_files(self.cache_dir), [])

    def test_materialize_replaces_existing_target_with_hardlink_without_copy_fallback(self):
        cache = SourceSegmentCache(self.cache_dir, max_bytes=1024 * 1024)
        key = build_segment_key("video", "v1", self.sig, 0.0, 1.0, 10, self.v_settings)
        src = self.root / "encoded_link.mp4"
        src.write_bytes(b"video-bytes" * 100)
        self.assertTrue(cache.store("video", ".mp4", key, src))
        cached = cache.entry_path("video", ".mp4", key)

        dst = self.root / "existing_target.mp4"
        dst.write_bytes(b"stale-target-bytes")
        with patch("app.services.source_segment_cache.shutil.copy2", side_effect=AssertionError("copy2 must not run")):
            self.assertTrue(cache.materialize("video", ".mp4", key, dst))
        self.assertTrue(os.path.samefile(cached, dst))
        self.assertEqual(dst.read_bytes(), src.read_bytes())

    def test_store_copy_fallback_runs_outside_cache_lock(self):
        cache = SourceSegmentCache(self.cache_dir, max_bytes=1024 * 1024)
        key = build_segment_key("video", "v1", self.sig, 2.0, 1.0, 10, self.v_settings)
        src = self.root / "encoded_copy_fallback.mp4"
        src.write_bytes(b"copy-fallback-bytes" * 50)
        copy_lock_depths = []
        original_lock = cache._lock
        lock_depth = 0

        @contextmanager
        def tracked_lock():
            nonlocal lock_depth
            lock_depth += 1
            try:
                with original_lock() as root_resolved:
                    yield root_resolved
            finally:
                lock_depth -= 1

        def fake_copyfile(source, target):
            copy_lock_depths.append(lock_depth)
            Path(target).write_bytes(Path(source).read_bytes())
            return str(target)

        with patch.object(cache, "_lock", tracked_lock), \
                patch("app.services.source_segment_cache.os.link", side_effect=OSError("no link")), \
                patch("app.services.source_segment_cache.shutil.copyfile", side_effect=fake_copyfile):
            self.assertTrue(cache.store("video", ".mp4", key, src))

        self.assertEqual(len(copy_lock_depths), 1)
        self.assertEqual(copy_lock_depths[0], 0)
        self.assertTrue(cache.entry_path("video", ".mp4", key).is_file())

    def test_prune_bounds_bytes_entries_cleans_stale_tmp_and_preserves_other_files(self):
        cache = SourceSegmentCache(self.cache_dir, max_bytes=250, max_entries=2, stale_tmp_seconds=60.0)
        cache.root.mkdir(parents=True, exist_ok=True)

        # Unrelated files inside cache_dir and cache_dir/segments must survive.
        parent_other = self.cache_dir / "source_video_deadbeef.mp4"
        parent_other.write_bytes(b"keep-parent")
        seg_other = cache.root / "notes.txt"
        seg_other.write_bytes(b"keep-child")

        keys = [build_segment_key("video", "v1", self.sig, float(i), 1.0, 10, self.v_settings) for i in range(3)]
        for i, key in enumerate(keys):
            src = self.root / f"seg_{i}.mp4"
            src.write_bytes(bytes([65 + i]) * 100)
            self.assertTrue(cache.store("video", ".mp4", key, src))
            time.sleep(0.02)

        # Touch key 0 so LRU evicts key 1 instead of key 0.
        hit = self.root / "hit0.mp4"
        self.assertTrue(cache.materialize("video", ".mp4", keys[0], hit))

        # Stale temp file removed; fresh temp file preserved.
        digest = "a" * 24
        stale_tmp = cache.root / f".seg_video_{digest}.1234.{'b' * 32}.tmp.mp4"
        fresh_tmp = cache.root / f".seg_video_{digest}.1234.{'c' * 32}.tmp.mp4"
        stale_tmp.write_bytes(b"stale")
        fresh_tmp.write_bytes(b"fresh")
        old_time = time.time() - 120.0
        os.utime(stale_tmp, (old_time, old_time))

        # Oversized single segment is skipped without breaking existing cache.
        huge = self.root / "huge.mp4"
        huge.write_bytes(b"X" * 500)
        huge_key = build_segment_key("video", "v1", self.sig, 99.0, 1.0, 10, self.v_settings)
        self.assertFalse(cache.store("video", ".mp4", huge_key, huge))

        cache.prune()

        remaining = _segment_files(self.cache_dir)
        self.assertLessEqual(len(remaining), 2)
        self.assertLessEqual(sum(p.stat().st_size for p in remaining), 250)
        self.assertTrue(cache.entry_path("video", ".mp4", keys[0]).is_file())
        self.assertFalse(cache.entry_path("video", ".mp4", keys[1]).is_file())
        self.assertTrue(cache.entry_path("video", ".mp4", keys[2]).is_file())
        self.assertFalse(stale_tmp.exists())
        self.assertTrue(fresh_tmp.exists())
        self.assertTrue(parent_other.is_file())
        self.assertTrue(seg_other.is_file())

    def test_corrupt_zero_byte_entry_is_removed_and_missed(self):
        cache = SourceSegmentCache(self.cache_dir)
        key = build_segment_key("video", "v1", self.sig, 0.0, 1.0, 10, self.v_settings)
        cached = cache.entry_path("video", ".mp4", key)
        cached.parent.mkdir(parents=True, exist_ok=True)
        cached.write_bytes(b"")

        dst = self.root / "dst.mp4"
        self.assertFalse(cache.materialize("video", ".mp4", key, dst))
        self.assertFalse(cached.exists())

    def test_symlink_safety_mocked_and_real(self):
        cache = SourceSegmentCache(self.cache_dir, max_bytes=1, max_entries=0)
        link_key = build_segment_key("video", "v1", self.sig, 5.0, 1.0, 10, self.v_settings)
        link_path = cache.entry_path("video", ".mp4", link_key)
        link_path.parent.mkdir(parents=True, exist_ok=True)
        link_path.write_bytes(b"pretend-symlink")
        dst = self.root / "dst.mp4"

        orig_is_symlink = Path.is_symlink

        def fake_is_symlink(self_path):
            return self_path == link_path or orig_is_symlink(self_path)

        with patch.object(Path, "is_symlink", fake_is_symlink):
            self.assertFalse(cache.materialize("video", ".mp4", link_key, dst))
            self.assertEqual(cache.prune(), 0)
        self.assertTrue(link_path.is_file())

    def test_real_symlink_safety(self):
        cache = SourceSegmentCache(self.cache_dir, max_bytes=1, max_entries=0)
        outside = self.root / "outside.mp4"
        outside.write_bytes(b"secret-outside")
        link_key = build_segment_key("video", "v1", self.sig, 6.0, 1.0, 10, self.v_settings)
        link_path = cache.entry_path("video", ".mp4", link_key)
        link_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.symlink(outside, link_path)
        except OSError:
            self.skipTest("Symlinks require elevated privileges on this Windows host")
        self.assertFalse(cache.materialize("video", ".mp4", link_key, self.root / "dst.mp4"))
        cache.prune()
        self.assertTrue(outside.is_file())
        self.assertTrue(link_path.is_symlink())

    def test_lock_body_oserror_propagates_once_and_unlocks(self):
        cache = SourceSegmentCache(self.cache_dir, lock_timeout=0.2)
        with self.assertRaisesRegex(OSError, "body boom"):
            with cache._lock() as root_resolved:
                self.assertIsNotNone(root_resolved)
                raise OSError("body boom")
        with cache._lock() as root_resolved:
            self.assertIsNotNone(root_resolved)

    def test_cancel_midway_leaves_no_broken_entry_and_next_render_reuses_first_segment(self):
        output = self.root / "canceled.mp4"
        cache = SourceSegmentCache(self.root, max_bytes=1024 * 1024)
        parts = [SourcePart(0.0, 1.0, 0.0), SourcePart(1.0, 2.0, 1.0)]
        calls = []

        def seg_key(part, count):
            return build_segment_key("video", "v1", self.sig, part.source_start, part.speed, count, self.v_settings)

        def flaky_segment(part, count, target):
            calls.append(part.source_start)
            if part.source_start == 1.0 and len(calls) == 2:
                target.write_bytes(b"partial")
                raise InterruptedError("canceled")
            target.write_bytes(f"ok-{part.source_start}".encode("ascii"))

        def fake_run(args):
            Path(args[-1]).write_bytes(b"concat")

        with patch.object(source_render, "_ffmpeg", return_value=["ffmpeg"]), \
                patch.object(source_render, "_run", side_effect=fake_run):
            with self.assertRaises(InterruptedError):
                _assemble(parts, output, 10, flaky_segment, segment_key=seg_key, segment_kind="video", segment_cache=cache)
            self.assertFalse(output.exists())
            self.assertTrue(cache.entry_path("video", ".mp4", seg_key(parts[0], 10)).is_file())
            self.assertFalse(cache.entry_path("video", ".mp4", seg_key(parts[1], 10)).exists())
            self.assertEqual(_tmp_files(self.root), [])

            calls.clear()
            result = _assemble(parts, output, 10, flaky_segment, segment_key=seg_key, segment_kind="video", segment_cache=cache)
        self.assertEqual(result, str(output))
        self.assertEqual(calls, [1.0])  # First segment reused; only canceled segment encoded.
        self.assertTrue(cache.entry_path("video", ".mp4", seg_key(parts[1], 10)).is_file())

    def test_cross_process_concurrent_store_materialize_prune(self):
        worker = self.root / "race_worker.py"
        worker.write_text(
            "import sys\n"
            "from pathlib import Path\n"
            f"sys.path.insert(0, {str(ROOT)!r})\n"
            "from app.services.source_segment_cache import SourceSegmentCache, build_segment_key\n"
            "cache_dir, src_dir, worker_id = Path(sys.argv[1]), Path(sys.argv[2]), int(sys.argv[3])\n"
            "cache = SourceSegmentCache(cache_dir, max_bytes=4096, max_entries=6, lock_timeout=5.0)\n"
            "sig = ('race.mp4', 100, 200)\n"
            "for i in range(12):\n"
            "    k = build_segment_key('video', 'v1', sig, float(i % 8), 1.0, 10, (64, 48))\n"
            "    dst = src_dir / f'dst_{worker_id}_{i}.mp4'\n"
            "    if not cache.materialize('video', '.mp4', k, dst):\n"
            "        src = src_dir / f'src_{worker_id}_{i}.mp4'\n"
            "        src.write_bytes((f'{i:02d}' * 250).encode('ascii'))\n"
            "        cache.store('video', '.mp4', k, src)\n"
            "    cache.prune()\n",
            encoding="utf-8",
        )
        src_dir = self.root / "race_io"
        src_dir.mkdir()
        procs = [
            subprocess.Popen([sys.executable, str(worker), str(self.cache_dir), str(src_dir), str(idx)],
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            for idx in range(3)
        ]
        for proc in procs:
            _, stderr = proc.communicate(timeout=30)
            self.assertEqual(proc.returncode, 0, stderr)
        segs = _segment_files(self.cache_dir)
        self.assertLessEqual(len(segs), 6)
        self.assertLessEqual(sum(p.stat().st_size for p in segs), 4096)
        for seg in segs:
            self.assertGreater(seg.stat().st_size, 0)
        self.assertEqual(_tmp_files(self.cache_dir), [])

    def test_assemble_keeps_existing_signature_and_no_cache_behavior(self):
        output = self.root / "legacy.mp4"
        calls = []

        def make_segment(part, count, target):
            calls.append((part.source_start, count))
            target.write_bytes(b"ok")

        def fake_run(args):
            Path(args[-1]).write_bytes(b"concat")

        with patch.object(source_render, "_ffmpeg", return_value=["ffmpeg"]), \
                patch.object(source_render, "_run", side_effect=fake_run):
            result = _assemble([SourcePart(0.0, 1.0, 0.0)], output, 10, make_segment)
        self.assertEqual(result, str(output))
        self.assertEqual(calls, [(0.0, 10)])
        self.assertFalse((self.root / "segments").exists())


@unittest.skipUnless(FFMPEG.is_file() and FFPROBE.is_file(), "Bundled FFmpeg required")
class SourceSegmentCacheFFmpegTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        path_patch = patch.object(sys, "path", [str(ROOT / "app"), *sys.path])
        path_patch.start()
        cls.addClassCleanup(path_patch.stop)
        cls.directory = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.directory.cleanup)
        cls.root = Path(cls.directory.name)
        cls.video = str(cls.root / "source.mp4")
        cls.ffmpeg(
            "-f", "lavfi", "-i", "color=red:s=64x48:r=10:d=2",
            "-f", "lavfi", "-i", "color=lime:s=64x48:r=10:d=2",
            "-f", "lavfi", "-i", "sine=frequency=440:duration=4",
            "-filter_complex", "[0:v][1:v]concat=n=2:v=1:a=0[out]",
            "-map", "[out]", "-map", "2:a",
            "-c:v", "libx264", "-c:a", "aac", cls.video,
        )

    @classmethod
    def tearDownClass(cls):
        pass

    @staticmethod
    def ffmpeg(*args):
        return subprocess.run(
            [str(FFMPEG), "-nostdin", "-v", "error", "-y", *map(str, args)],
            check=True, capture_output=True,
        ).stdout

    def pixel(self, path, time_s):
        return tuple(self.ffmpeg(
            "-ss", time_s, "-i", path, "-vf", "scale=1:1", "-pix_fmt", "rgb24",
            "-an", "-frames:v", "1", "-f", "rawvideo", "-",
        ))

    def amplitude(self, path, time_s):
        audio = self.ffmpeg("-ss", time_s, "-i", path, "-t", 0.15, "-vn", "-f", "s16le", "-")
        return max(abs(sample) for sample in array.array("h", audio))

    def test_video_reuses_unaffected_segments_across_changed_plans_speed_and_threads(self):
        cache_dir = self.root / "vid_reuse"
        real_run = source_render._run
        encodes = []

        def spy_run(args):
            if not _is_concat_cmd(args):
                encodes.append(list(args))
            return real_run(args)

        plan_a = {
            "duration": 4.0,
            "video": [
                {"start": 0.0, "end": 1.0, "source_start": 0.0},
                # gap [1.0..2.0]
                {"start": 2.0, "end": 3.0, "source_start": 2.0, "speed": 1.5},
            ],
        }
        plan_b = {
            "duration": 4.0,
            "video": [
                # gap [0.0..1.0] (1.0s gap reused)
                {"start": 1.0, "end": 2.0, "source_start": 0.5},  # changed clip
                # gap [2.0..3.0] (1.0s gap reused)
                {"start": 3.0, "end": 4.0, "source_start": 2.0, "speed": 1.5},  # shifted destination (reused)
            ],
        }
        # Same rounded frame counts on shifted destinations; proxy threads=2 then export threads=None.
        with patch.object(source_render, "_run", side_effect=spy_run):
            out_a = edited_video(self.video, plan_a, cache_dir, threads=2)
            self.assertEqual(len(encodes), 3)  # red, 1.0s gap, lime@1.5x

            encodes.clear()
            out_a_export = edited_video(self.video, plan_a, cache_dir, threads=None)
            self.assertEqual(out_a_export, out_a)
            self.assertEqual(len(encodes), 0)  # final output cache hit

            encodes.clear()
            out_b = edited_video(self.video, plan_b, cache_dir, threads=None)
            # Only changed clip [1..2] <- src[0.5..1.5] encoded; shifted lime@1.5x and 1.0s gaps reused!
            self.assertEqual(len(encodes), 1)

        self.assertLess(max(self.pixel(out_b, 0.25)), 8)
        self.assertGreater(self.pixel(out_b, 1.25)[0], 240)
        self.assertLess(max(self.pixel(out_b, 2.25)), 8)
        self.assertGreater(self.pixel(out_b, 3.25)[1], 240)

        # Changing speed invalidates that segment.
        plan_c = {
            "duration": 4.0,
            "video": [
                {"start": 1.0, "end": 2.0, "source_start": 0.5},  # reused
                {"start": 3.0, "end": 4.0, "source_start": 2.0, "speed": 0.5},  # speed changed
            ],
        }
        encodes.clear()
        with patch.object(source_render, "_run", side_effect=spy_run):
            out_c = edited_video(self.video, plan_c, cache_dir, threads=None)
        self.assertEqual(len(encodes), 1)
        self.assertGreater(self.pixel(out_c, 3.25)[1], 240)

    def test_video_proxy_and_export_share_segments_on_cache_miss(self):
        cache_dir = self.root / "proxy_export"
        real_run = source_render._run
        encodes = []

        def spy_run(args):
            if not _is_concat_cmd(args):
                encodes.append(list(args))
            return real_run(args)

        plan_proxy = {
            "duration": 3.0,
            "video": [{"start": 0.0, "end": 1.0, "source_start": 2.0}],
        }
        plan_export = {
            "duration": 4.0,
            "video": [{"start": 1.0, "end": 2.0, "source_start": 2.0}],
        }
        with patch.object(source_render, "_run", side_effect=spy_run):
            edited_video(self.video, plan_proxy, cache_dir, threads=2)
            self.assertEqual(len(encodes), 2)  # lime 1s + gap 2s
            encodes.clear()
            out_export = edited_video(self.video, plan_export, cache_dir, threads=None)
            # Only the 1s gap is new? Wait: plan_export has 1s gap + 1s lime (reused) + 2s gap (reused).
            self.assertEqual(len(encodes), 1)
        self.assertGreater(self.pixel(out_export, 1.25)[1], 240)

    def test_audio_reuses_unaffected_segments_and_handles_speed_and_gaps(self):
        cache_dir = self.root / "aud_reuse"
        real_run = source_render._run
        encodes = []

        def spy_run(args):
            if not _is_concat_cmd(args):
                encodes.append(list(args))
            return real_run(args)

        plan_a = {
            "duration": 3.0,
            "audio": [
                {"start": 0.0, "end": 1.0, "source_start": 0.0, "speed": 0.5},
                # gap [1.0..2.0]
                {"start": 2.0, "end": 3.0, "source_start": 1.0, "speed": 1.0},
            ],
        }
        plan_b = {
            "duration": 4.0,
            "audio": [
                {"start": 1.0, "end": 2.0, "source_start": 0.0, "speed": 0.5},  # shifted (reused)
                {"start": 3.0, "end": 4.0, "source_start": 2.0, "speed": 1.0},  # changed clip
            ],
        }
        with patch.object(source_render, "_run", side_effect=spy_run):
            edited_audio(self.video, plan_a, cache_dir)
            self.assertEqual(len(encodes), 3)  # 0.5x clip, 1s gap, 1.0x clip
            encodes.clear()
            out_b = edited_audio(self.video, plan_b, cache_dir)
            # Both 1s gaps and the shifted 0.5x clip are reused; only src[2..3] is encoded!
            self.assertEqual(len(encodes), 1)

        self.assertEqual(self.amplitude(out_b, 0.25), 0)
        self.assertGreater(self.amplitude(out_b, 1.25), 2000)
        self.assertEqual(self.amplitude(out_b, 2.25), 0)
        self.assertGreater(self.amplitude(out_b, 3.25), 2000)

    def test_cache_failure_does_not_break_video_or_audio_render(self):
        cache_dir = self.root / "broken_cache"
        cache_dir.mkdir(parents=True, exist_ok=True)
        # Blocking segments path with a regular file simulates unwritable/corrupt cache dir.
        blocker = cache_dir / "segments"
        blocker.write_bytes(b"not-a-directory")
        plan = {
            "duration": 2.0,
            "video": [{"start": 0.0, "end": 1.0, "source_start": 2.0}],
            "audio": [{"start": 1.0, "end": 2.0, "source_start": 0.0}],
        }
        vid = edited_video(self.video, plan, cache_dir)
        aud = edited_audio(self.video, plan, cache_dir)
        self.assertGreater(self.pixel(vid, 0.25)[1], 240)
        self.assertLess(max(self.pixel(vid, 1.25)), 8)
        self.assertEqual(self.amplitude(aud, 0.25), 0)
        self.assertGreater(self.amplitude(aud, 1.25), 2000)
        self.assertEqual(blocker.read_bytes(), b"not-a-directory")


if __name__ == "__main__":
    unittest.main()
