import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np
import soundfile as sf

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "ui"), str(ROOT / "app"), str(ROOT)]

from app.audio_mixer import apply_ducking_envelope_np, build_ducking_windows, mix_audio_tracks
from app.capcut.draft_audio import apply_ducking_keyframes, duck_gain_at
from app.capcut.draft_keyframes import value_at


class AutoDuckingTests(unittest.TestCase):
    def test_build_ducking_windows_merges_close_gaps_and_respects_audio_end(self):
        segments = [
            {"start": 1.0, "end": 2.0},
            {"start": 2.4, "end": 3.0},  # 0.4s gap <= 0.45s -> merged
            {"start": 3.6, "end": 4.0},  # 0.6s gap -> separate
            {"start": 5.0, "end": 5.2, "_audio_end": 6.0},
            {"start": 7.0, "end": 7.0, "metadata": {"_audio_end": 8.0}},
            {"start": 9.0, "end": 8.5},  # invalid (end <= start)
            {"start": float("nan"), "end": 10.0},  # invalid
            {"start": 11.0, "end": 12.0, "_audio_end": float("inf")},
            "not a dict",
        ]
        windows = build_ducking_windows(segments)
        self.assertEqual(windows, [(1.0, 3.0), (3.6, 4.0), (5.0,6.0), (7.0, 8.0), (11.0, 12.0)])
        self.assertEqual(build_ducking_windows([]), [])
        self.assertEqual(build_ducking_windows(None), [])
        # A smaller merge gap keeps the windows separate.
        self.assertEqual(
            build_ducking_windows([{"start": 1.0, "end": 2.0}, {"start": 2.4, "end": 3.0}],
                                  attack_s=0.05, release_s=0.05),
            [(1.0, 2.0), (2.4, 3.0)],
        )

    def test_mix_audio_tracks_ducks_background_and_music_without_ducking_voice(self):
        sample_rate = 16000
        duration = 4.0
        n = int(sample_rate * duration)
        t = np.arange(n, dtype=np.float32) / sample_rate
        bg = (0.2 * np.sin(2 * np.pi * 100.0 * t)).astype(np.float32)
        voice = np.zeros(n, dtype=np.float32)
        start_burst = int(1.2 * sample_rate)
        end_burst = int(2.0 * sample_rate)
        voice[start_burst:end_burst] = (
            0.5 * np.sin(2 * np.pi * 440.0 * t[: end_burst - start_burst])
        ).astype(np.float32)

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            bg_path = root / "bg.wav"
            voice_path = root / "voice.wav"
            sf.write(bg_path, bg, sample_rate, subtype="PCM_16")
            sf.write(voice_path, voice, sample_rate, subtype="PCM_16")
            duck_segments = [{"start": 1.0, "end": 2.5}]
            duck_db = -12.0

            def mix(name, tracks):
                out = root / name
                mix_audio_tracks(
                    tracks=tracks,
                    output_wav_path=str(out),
                    total_duration_ms=int(duration * 1000),
                    sample_rate=sample_rate,
                    channels=1,
                    ducking_segments=duck_segments,
                    ducking_amount_db=duck_db,
                )
                data, rate = sf.read(out, dtype="float32")
                self.assertEqual(rate, sample_rate)
                return data

            bg_track = {"path": str(bg_path), "start": 0.0, "end": duration, "volume": 100.0, "duck": True}
            voice_track = {"path": str(voice_path), "start": 0.0, "end": duration, "volume": 100.0}
            ducked_bg = mix("ducked_bg.wav", [bg_track])
            mixed = mix("mixed.wav", [bg_track, voice_track])

        def rms(samples):
            return float(np.sqrt(np.mean(np.square(samples, dtype=np.float64))))

        reference_rms = float(np.sqrt(np.mean(np.square(bg, dtype=np.float64))))
        inside = ducked_bg[int(1.1 * sample_rate): int(2.4 * sample_rate)]
        before = ducked_bg[int(0.1 * sample_rate): int(0.7 * sample_rate)]
        after = ducked_bg[int(3.0 * sample_rate): int(3.8 * sample_rate)]

        expected_gain = 10.0 ** (duck_db / 20.0)
        self.assertAlmostEqual(rms(inside) / reference_rms, expected_gain, delta=0.02)
        self.assertAlmostEqual(rms(before) / reference_rms, 1.0, delta=0.02)
        self.assertAlmostEqual(rms(after) / reference_rms, 1.0, delta=0.02)

        # The non-ducked voice track passes through untouched: subtracting the
        # ducked background leaves the original voice burst.
        voice_contribution = mixed - ducked_bg
        np.testing.assert_allclose(voice_contribution, voice, atol=1.5e-3, rtol=0.0)

        # Voice-only region is not attenuated and silence remains silent.
        self.assertLess(rms(voice_contribution[: int(0.5 * sample_rate)]), 1e-3)
        self.assertGreater(rms(voice_contribution[start_burst:end_burst]), 0.3)

    def test_capcut_apply_ducking_keyframes_generates_attenuated_volume_envelope(self):
        segment = {
            "target_timerange": {"start": 2_000_000, "duration": 6_000_000},
            "volume": 0.5,
            "common_keyframes": [],
        }
        duck_db = -12.0
        apply_ducking_keyframes(segment, [(4.0, 5.0)], duck_db, lambda: "id")
        self.assertEqual(len(segment["common_keyframes"]), 1)
        group = segment["common_keyframes"][0]
        self.assertEqual(group["property_type"], "KFTypeVolume")
        keys = group["keyframe_list"]
        self.assertGreaterEqual(len(keys), 6)
        points = [(k["time_offset"] / 1e6, k["values"][0], "linear") for k in keys]

        expected_ducked = 0.5 * (10.0 ** (duck_db / 20.0))
        # Local times on the segment (project time minus 2s).
        self.assertAlmostEqual(value_at(points, 0.0), 0.5, places=4)
        self.assertAlmostEqual(value_at(points, 2.5), expected_ducked, places=4)  # project 4.5s
        self.assertAlmostEqual(value_at(points, 5.5), 0.5, places=4)
        # Attack reaches full ducking at window start, release returns to base.
        self.assertAlmostEqual(value_at(points, 2.0), expected_ducked, places=4)  # project 4.0s
        self.assertAlmostEqual(value_at(points, 3.0), expected_ducked, places=4)  # project 5.0s
        self.assertAlmostEqual(value_at(points, 1.85), 0.5, places=4)  # project 3.85s (attack start)
        self.assertAlmostEqual(value_at(points, 3.3), 0.5, places=4)  # project 5.3s (release end)

        # Exact helper checks.
        gain = 10.0 ** (duck_db / 20.0)
        self.assertAlmostEqual(duck_gain_at(3.85, [(4.0, 5.0)], gain), 1.0)
        self.assertAlmostEqual(duck_gain_at(4.0, [(4.0, 5.0)], gain), gain)
        self.assertAlmostEqual(duck_gain_at(5.3, [(4.0, 5.0)], gain), 1.0)
        self.assertAlmostEqual(duck_gain_at(4.0, [(4.15, 5.0)], gain), 1.0)
        self.assertAlmostEqual(duck_gain_at(4.15, [(4.15, 5.0)], gain), gain)

        # A segment outside all windows is left untouched, and positive db is a no-op.
        untouched = {
            "target_timerange": {"start": 10_000_000, "duration": 1_000_000},
            "volume": 0.5,
            "common_keyframes": [],
        }
        apply_ducking_keyframes(untouched, [(4.0, 5.0)], duck_db, lambda: "id")
        self.assertEqual(untouched["common_keyframes"], [])
        positive = {
            "target_timerange": {"start": 2_000_000, "duration": 6_000_000},
            "volume": 0.5,
            "common_keyframes": [],
        }
        apply_ducking_keyframes(positive, [(4.0, 5.0)], 0.0, lambda: "id")
        self.assertEqual(positive["common_keyframes"], [])

    def test_apply_ducking_envelope_np_supports_stereo_and_noop_cases(self):
        samples = np.ones((16000, 2), dtype=np.float32)
        self.assertIs(apply_ducking_envelope_np(samples, 16000, duck_windows=[], duck_db=-12.0), samples)
        self.assertIs(apply_ducking_envelope_np(samples, 16000, duck_windows=[(0.5, 1.0)], duck_db=0.0), samples)
        ducked = apply_ducking_envelope_np(samples, 16000, duck_windows=[(0.5, 1.0)], duck_db=-12.0)
        self.assertEqual(ducked.shape, samples.shape)
        self.assertEqual(ducked.dtype, np.float32)
        gain = 10.0 ** (-12.0 / 20.0)
        self.assertAlmostEqual(float(ducked[int(0.75 * 16000), 0]), gain, places=4)
        self.assertAlmostEqual(float(ducked[int(0.75 * 16000), 1]), gain, places=4)
        self.assertAlmostEqual(float(ducked[0, 0]), 1.0, places=4)


if __name__ == "__main__":
    unittest.main()
