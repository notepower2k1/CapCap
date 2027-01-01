"""Media backend used while the editor initializes its player."""

from PySide6.QtMultimedia import QMediaPlayer


class _BootstrapMediaBackend:
    backend_name = "bootstrap"
    _source_path = ""

    def setSource(self, source):
        self._source_path = ""

    def play(self):
        return None

    def pause(self):
        return None

    def stop(self):
        return None

    def setPosition(self, position):
        return None

    def position(self):
        return 0

    def duration(self):
        return 0

    def playbackState(self):
        return QMediaPlayer.StoppedState

    def is_playing(self):
        return False

    def set_subtitle_file(self, subtitle_path, subtitle_style=None):
        return None

    def clear_subtitle(self):
        return None

    def set_audio_file(self, audio_path):
        return None

    def clear_audio(self):
        return None

    def set_original_audio_file(self, audio_path):
        return None

    def _clear_original_audio(self):
        return None

    def set_blur_region(self, blur_region=None):
        return None

    def clear_blur_region(self):
        return None

    def set_mask_region(self, mask_region=None):
        return None

    def clear_mask_region(self):
        return None

    def set_color_filter_state(self, state=None):
        return None

    def set_time_warps(self, warps=None, source_duration=None):
        return None

    def set_audio_tracks_snapshot(self, *args, **kwargs):
        return None

    def set_audio_ducking(self, *args, **kwargs):
        return None

    def set_track_gain(self, *args, **kwargs):
        return None

    def timeline_position_ms(self):
        return 0

    def freeze_video_frame(self, *args, **kwargs):
        return None

    def close_native_audio(self):
        return None

    def close(self):
        return None

    def is_closed(self):
        return False

    def set_volume(self, percent):
        return None

    def volume(self):
        return 100

    def set_muted(self, muted):
        return None

    def is_muted(self):
        return False

    def set_mute_original(self, muted):
        return None

    def set_mute_dubbed(self, muted):
        return None

    def is_original_muted(self):
        return False

    def is_dubbed_muted(self):
        return False

    def set_original_volume(self, percent):
        return None

    def set_dubbed_volume(self, percent):
        return None

    def original_volume(self):
        return 100

    def dubbed_volume(self):
        return 100

    def set_playback_rate(self, rate):
        return None

    def playback_rate(self):
        return 1.0
