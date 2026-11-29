from pathlib import Path
import sys
from unittest.mock import patch


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))

from services.speech_timing import SpeechTiming


def test_complete_word_timestamps_trim_long_edges_without_changing_text():
    cue = {
        "start": 2.0,
        "end": 9.0,
        "text": "Chào bạn!",
        "words": [
            {"start": 5.0, "end": 6.1, "text": "Chào"},
            {"start": 6.2, "end": 8.0, "text": "bạn"},
        ],
    }
    [aligned] = SpeechTiming("").align([cue])
    assert (aligned["start"], aligned["end"]) == (4.92, 8.08)
    assert aligned["text"] == cue["text"]
    assert aligned["words"] == cue["words"]
    assert cue["start"] == 2.0


def test_partial_words_do_not_move_a_cue_past_untimed_text():
    cue = {"start": 2.0, "end": 8.0, "text": "Hello world",
           "words": [{"start": 7.0, "end": 8.0, "text": "world"}]}
    assert SpeechTiming("").align([cue]) == [cue]


def test_vad_only_adjusts_cues_with_one_clear_region_and_reuses_detection():
    import numpy as np

    one_region = {"start": 2.0, "end": 9.0, "text": "Hello"}
    two_regions = {"start": 2.0, "end": 16.0, "text": "Hello again"}
    region_list = [{"start": 5.0, "end": 8.0}, {"start": 12.0, "end": 14.0}]
    with patch("soundfile.read", return_value=(np.zeros((8, 1)), 16000)), \
            patch("vad_processor.get_speech_segments", return_value=region_list) as vad:
        timing = SpeechTiming("speech.wav")
        [aligned] = timing.align([one_region])
        assert timing.align([two_regions]) == [two_regions]
    vad.assert_called_once()
    assert (aligned["start"], aligned["end"]) == (4.92, 8.08)
