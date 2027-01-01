import os
import math
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QMetaObject, QObject, Qt, QTimer, QUrl, Signal, Slot
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer

from app.services.time_warp_service import TimeWarpService
from runtime_paths import asset_path, bin_path, subprocess_hidden_kwargs, temp_path
from video_processor import srt_to_ass
try:
    # The normal launcher places ``app`` directly on sys.path.
    from experimental_mpv_lut import MpvGpuLutPrototype
except ImportError:  # pragma: no cover - package/import tooling context
    from app.experimental_mpv_lut import MpvGpuLutPrototype


_REALTIME_COLOR_FIELDS = (
    "brightness", "contrast", "saturation", "temperature", "gamma", "hue",
    "highlights", "shadows",
)


# Retain the precise MPV failure even though the application deliberately
# falls back to Qt preview.  The launcher/UI can show a concise explanation,
# while the runtime log keeps the technical loader error for support.
_MPV_STARTUP_DIAGNOSTIC: dict[str, str] = {}
_MPV_DLL_DIRECTORY_HANDLE = None


def _set_mpv_startup_diagnostic(stage: str, summary: str, error: Exception | str = "", *, details: str = "") -> None:
    global _MPV_STARTUP_DIAGNOSTIC
    error_text = str(error or "").strip()
    _MPV_STARTUP_DIAGNOSTIC = {
        "stage": str(stage or "unknown"),
        "summary": str(summary or "Advanced Video Preview is unavailable."),
        "error": error_text,
        "details": str(details or ""),
    }
    # This is intentionally independent of the GUI logger: MPV preflight runs
    # before the main window and its log panel are guaranteed to exist.
    try:
        log_path = temp_path("mpv_startup.log")
        os.makedirs(os.path.dirname(log_path), exist_ok=True)
        with open(log_path, "a", encoding="utf-8") as handle:
            handle.write(f"[{datetime.now().isoformat(timespec='seconds')}] MPV startup failed\n")
            handle.write(f"Stage: {_MPV_STARTUP_DIAGNOSTIC['stage']}\n")
            handle.write(f"Summary: {_MPV_STARTUP_DIAGNOSTIC['summary']}\n")
            if _MPV_STARTUP_DIAGNOSTIC["details"]:
                handle.write(f"Details: {_MPV_STARTUP_DIAGNOSTIC['details']}\n")
            if _MPV_STARTUP_DIAGNOSTIC["error"]:
                handle.write(f"Error: {_MPV_STARTUP_DIAGNOSTIC['error']}\n")
            handle.write("\n")
    except OSError:
        pass


def get_mpv_startup_diagnostic() -> dict[str, str]:
    """Return the most recent MPV startup failure, if Qt fallback was used."""
    return dict(_MPV_STARTUP_DIAGNOSTIC)


def _clear_mpv_startup_diagnostic() -> None:
    _MPV_STARTUP_DIAGNOSTIC.clear()


def _pe_import_dll_names(path: Path) -> list[str]:
    """Read direct PE imports without adding a runtime dependency.

    This cannot expose every transitive dependency, but it lets the diagnostic
    distinguish a missing direct MPV DLL from the generic Windows error 126.
    """
    try:
        data = path.read_bytes()
        pe_offset = int.from_bytes(data[0x3C:0x40], "little")
        if data[pe_offset:pe_offset + 4] != b"PE\0\0":
            return []
        section_count = int.from_bytes(data[pe_offset + 6:pe_offset + 8], "little")
        optional_size = int.from_bytes(data[pe_offset + 20:pe_offset + 22], "little")
        optional_offset = pe_offset + 24
        magic = int.from_bytes(data[optional_offset:optional_offset + 2], "little")
        directory_offset = optional_offset + (112 if magic == 0x20B else 96)
        import_rva = int.from_bytes(data[directory_offset + 8:directory_offset + 12], "little")
        if not import_rva:
            return []
        section_offset = optional_offset + optional_size
        sections = []
        for index in range(section_count):
            offset = section_offset + index * 40
            virtual_size = int.from_bytes(data[offset + 8:offset + 12], "little")
            virtual_address = int.from_bytes(data[offset + 12:offset + 16], "little")
            raw_size = int.from_bytes(data[offset + 16:offset + 20], "little")
            raw_offset = int.from_bytes(data[offset + 20:offset + 24], "little")
            sections.append((virtual_address, max(virtual_size, raw_size), raw_offset))

        def rva_to_offset(rva: int) -> int | None:
            for start, size, raw in sections:
                if start <= rva < start + size:
                    return raw + (rva - start)
            return None

        imports = []
        descriptor_offset = rva_to_offset(import_rva)
        while descriptor_offset is not None and descriptor_offset + 20 <= len(data):
            descriptor = data[descriptor_offset:descriptor_offset + 20]
            if descriptor == b"\0" * 20:
                break
            name_rva = int.from_bytes(descriptor[12:16], "little")
            name_offset = rva_to_offset(name_rva)
            if name_offset is not None:
                end = data.find(b"\0", name_offset)
                if end > name_offset:
                    imports.append(data[name_offset:end].decode("ascii", errors="replace"))
            descriptor_offset += 20
        return imports
    except (OSError, ValueError, IndexError):
        return []


def _missing_direct_mpv_dependencies(mpv_dir: Path, mpv_dll: Path) -> list[str]:
    """Return missing direct DLL candidates from libmpv's PE import table."""
    if not sys.platform.startswith("win"):
        return []
    windows_dir = Path(os.environ.get("WINDIR", r"C:\Windows"))
    search_dirs = [mpv_dir, Path(sys.executable).resolve().parent, windows_dir / "System32"]
    search_dirs.extend(Path(entry) for entry in os.environ.get("PATH", "").split(os.pathsep) if entry)
    missing = []
    for dependency in _pe_import_dll_names(mpv_dll):
        lowered = dependency.lower()
        # API-set DLLs are virtual Windows contracts, not files beside MPV.
        if lowered.startswith(("api-ms-win-", "ext-ms-win-")):
            continue
        if not any((directory / dependency).is_file() for directory in search_dirs):
            missing.append(dependency)
    return sorted(set(missing), key=str.lower)


def _describe_mpv_loader_error(mpv_dir: Path, mpv_dll: Path, exc: OSError) -> tuple[str, str]:
    code = getattr(exc, "winerror", None) or getattr(exc, "errno", None)
    missing = _missing_direct_mpv_dependencies(mpv_dir, mpv_dll)
    details = f"Windows loader error {code}: {exc}" if code else str(exc)
    if missing:
        return (
            "Bundled MPV is missing direct dependency: " + ", ".join(missing),
            details + "; missing direct imports: " + ", ".join(missing),
        )
    if code == 126:
        return (
            "Windows could not load an MPV runtime dependency.",
            details + "; no missing direct import was found (a transitive DLL or VC++ runtime may be missing).",
        )
    if code == 193:
        return ("Bundled MPV has an incompatible Windows architecture.", details)
    if code == 1114:
        return ("MPV runtime initialization was blocked or failed.", details)
    return ("Windows could not load bundled MPV.", details)


def _escape_mpv_filter_path(path: str) -> str:
    value = str(path or "").strip().replace("\\", "/")
    return value.replace(":", "\\:").replace("'", "\\'")


def _realtime_color_graph(state=None) -> str:
    """Build the managed MPV source-color graph in export order."""
    source = state.get("final", state) if isinstance(state, dict) else {}
    if not isinstance(source, dict):
        source = {}
    values = {}
    for field in _REALTIME_COLOR_FIELDS:
        try:
            values[field] = max(-100.0, min(100.0, float(source.get(field, 0.0) or 0.0)))
        except (TypeError, ValueError):
            values[field] = 0.0
    mirror = isinstance(state, dict) and state.get("mirror_horizontal", False) is True
    if not mirror and not any(abs(value) > 0.01 for value in values.values()):
        return ""
    stages = []
    current = ""
    filters = ["hflip"] if mirror else []
    eq_parts = []
    if abs(values["brightness"]) > 0.01:
        eq_parts.append(f"brightness={values['brightness'] / 100.0 * 0.35:.4f}")
    if abs(values["contrast"]) > 0.01:
        eq_parts.append(f"contrast={max(0.4, min(1.8, 1.0 + values['contrast'] / 100.0 * 0.65)):.4f}")
    if abs(values["saturation"]) > 0.01:
        eq_parts.append(f"saturation={max(0.0, min(2.2, 1.0 + values['saturation'] / 100.0 * 1.2)):.4f}")
    if abs(values["gamma"]) > 0.01:
        eq_parts.append(f"gamma={max(0.5, min(2.0, 1.0 + values['gamma'] / 100.0 * 0.75)):.4f}")
    if eq_parts:
        filters.append("eq=" + ":".join(eq_parts))
    if abs(values["hue"]) > 0.01:
        filt = f"hue=h={max(-180.0, min(180.0, values['hue'] * 1.8)):.3f}"
        filters.append(filt)
    if abs(values["temperature"]) > 0.01:
        temp = max(-0.35, min(0.35, values["temperature"] / 100.0 * 0.35))
        filt = f"colorbalance=rs={temp:.4f}:gs={temp * 0.2:.4f}:bs={-temp:.4f}"
        filters.append(filt)
    if abs(values["highlights"]) > 0.01 or abs(values["shadows"]) > 0.01:
        shadow_point = max(0.0, min(0.45, 0.25 + values["shadows"] / 100.0 * 0.18))
        highlight_point = max(0.55, min(1.0, 0.75 + values["highlights"] / 100.0 * 0.18))
        filters.append(
            "curves=master="
            f"'0/0 0.25/{shadow_point:.3f} 0.75/{highlight_point:.3f} 1/1'"
        )
    for index, filt in enumerate(filters):
        output = "color_main" if index == len(filters) - 1 else f"color_stage{index}"
        stages.append(f"[{current}]{filt}[{output}]" if current else f"{filt}[{output}]")
        current = output
    if current and current != "color_main":
        stages.append(f"[{current}]null[color_main]")
    return ";".join(stages)


def _ffprobe_video_duration(video_path: str) -> float:
    """Get video duration using ffprobe as fallback."""
    try:
        from app.video_processor import get_video_duration
        return get_video_duration(video_path)
    except Exception:
        pass
    try:
        ffprobe = os.path.join(bin_path("ffmpeg"), "ffprobe.exe")
        if not os.path.exists(ffprobe):
            return 0.0
        result = subprocess.run(
            [ffprobe, "-v", "error", "-show_entries", "format=duration",
             "-of", "csv=p=0", video_path],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=10,
            **subprocess_hidden_kwargs(),
        )
        if result.returncode == 0 and result.stdout.strip():
            return float(result.stdout.strip())
    except Exception:
        pass
    return 0.0


def _playback_warp_plan(backend):
    return getattr(backend, "_time_warp_plan", getattr(backend, "_video_time_warps", ()))


class QtMediaPlayerBackend(QObject):
    positionChanged = Signal(int)
    durationChanged = Signal(int)
    stateChanged = Signal(int)  # QMediaPlayer.PlaybackState
    mediaReady = Signal()

    _POLL_INTERVAL_PLAYING_MS = 50
    _POLL_INTERVAL_PAUSED_MS = 250

    def __init__(self, video_view):
        super().__init__(video_view)
        from widgets import VideoView

        self.backend_name = "qt"
        self.video_view = video_view
        self._player = QMediaPlayer()
        self._audio_output = QAudioOutput()
        self._player.setAudioOutput(self._audio_output)
        if isinstance(video_view, VideoView):
            self._player.setVideoOutput(video_view.video_item)
        self._player.positionChanged.connect(self.positionChanged.emit)
        self._player.durationChanged.connect(self.durationChanged.emit)
        def _on_qt_state_changed(s):
            if getattr(self, "_video_frozen", False):
                return
            self.stateChanged.emit(int(s.value))
        if hasattr(self._player, "playbackStateChanged"):
            self._player.playbackStateChanged.connect(_on_qt_state_changed)
        elif hasattr(self._player, "stateChanged"):
            self._player.stateChanged.connect(_on_qt_state_changed)
        # When the clip reaches the end, the QMediaPlayer goes to
        # StoppedState — surface this so the timeline can stop too
        # (Bug 2: video not pausing at end, timeline keeps running).
        self._player.mediaStatusChanged.connect(self._on_media_status)
        self._mute_original = False
        self._mute_dubbed = False
        self._video_frozen = False
        self._video_time_warps = []
        self._base_playback_rate = 1.0
        self._current_applied_speed = 1.0
        self._pending_audio_ducking = ([], 0.0)

    def _get_warp_speed_for_media_time(self, media_time_s: float) -> float:
        return TimeWarpService.speed_at_media_time(media_time_s, _playback_warp_plan(self))

    def _update_video_speed_for_time_warps(self, current_time_s: float) -> None:
        if getattr(self, "_video_frozen", False):
            return
        base_rate = getattr(self, "_base_playback_rate", 1.0)
        warp_speed = self._get_warp_speed_for_media_time(current_time_s)
        target_speed = max(0.01, min(4.0, base_rate * warp_speed))
        current_speed = getattr(self, "_current_applied_speed", 1.0)
        if abs(target_speed - current_speed) > max(1e-6, abs(current_speed) * 0.001):
            self._current_applied_speed = target_speed
            try:
                self._player.setPlaybackRate(float(target_speed))
            except Exception:
                pass

    def _on_media_status(self, status):
        try:
            from PySide6.QtMultimedia import QMediaPlayer as _QMP
            if status in (_QMP.LoadedMedia, _QMP.BufferedMedia):
                self.mediaReady.emit()
            if status == _QMP.EndOfMedia:
                # Pause (hold last frame) and emit StoppedState so the
                # timeline play state is re-synced to "not playing".
                self._player.pause()
                self.stateChanged.emit(int(QMediaPlayer.PausedState.value))
        except Exception:
            pass

    def set_time_warps(self, warps):
        self._video_time_warps = TimeWarpService.normalize_warps(warps or [])
        self._time_warp_plan = TimeWarpService.compile_plan(self._video_time_warps)
        self._update_video_speed_for_time_warps(self.position() / 1000.0)

    def freeze_video_frame(self, anchor_ms):
        self._video_frozen = True
        self._player.pause()
        self._player.setPosition(int(anchor_ms))

    def unfreeze_video_frame(self, resume_pos_ms=None):
        self._video_frozen = False
        if resume_pos_ms is not None:
            self._player.setPosition(int(resume_pos_ms))
        self._player.play()

    def setSource(self, source):
        self._source_path = source.toLocalFile() if isinstance(source, QUrl) else str(source)
        self._player.setSource(source)

    def play(self):
        self._video_frozen = False
        self._update_video_speed_for_time_warps(self.position() / 1000.0)
        self._player.play()

    def pause(self):
        self._video_frozen = False
        self._player.pause()

    def stop(self):
        self._video_frozen = False
        self._current_applied_speed = getattr(self, "_base_playback_rate", 1.0)
        try:
            self._player.setPlaybackRate(float(self._current_applied_speed))
        except Exception:
            pass
        self._player.stop()

    def setPosition(self, position, timeline_pos=None, *, exact: bool = True):
        self._video_frozen = False
        self._player.setPosition(int(position))
        self._update_video_speed_for_time_warps(int(position) / 1000.0)

    def set_playback_rate(self, rate):
        self._base_playback_rate = float(rate)
        self._update_video_speed_for_time_warps(self.position() / 1000.0)

    def playback_rate(self):
        return getattr(self, "_base_playback_rate", 1.0)

    def position(self):
        return self._player.position()

    def duration(self):
        return self._player.duration()

    def playbackState(self):
        if getattr(self, "_video_frozen", False):
            return QMediaPlayer.PlayingState
        return self._player.playbackState()

    def is_playing(self):
        return getattr(self, "_video_frozen", False) or (self.playbackState() == QMediaPlayer.PlayingState)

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

    def set_color_filter_state(self, state=None):
        return None

    def clear_color_filter(self):
        return None

    def set_preview_framing(self, source_ratio=None, canvas_ratio=None, scale_mode="fit", focus_x=0.5, focus_y=0.5):
        return None

    def set_volume(self, percent):
        value = max(0, min(100, int(percent)))
        self._audio_output.setVolume(value / 100.0)

    def set_original_volume(self, percent):
        value = max(0, min(200, int(percent))) / 100.0
        self._audio_output.setVolume(value)

    def set_dubbed_volume(self, percent):
        value = max(0, min(200, int(percent))) / 100.0
        self._audio_output.setVolume(value)

    def original_volume(self):
        return int(round(self._audio_output.volume() * 100.0))

    def dubbed_volume(self):
        return int(round(self._audio_output.volume() * 100.0))

    def volume(self):
        return int(round(self._audio_output.volume() * 100.0))

    def set_muted(self, muted):
        self._mute_original = bool(muted)
        self._mute_dubbed = bool(muted)
        self._audio_output.setMuted(bool(muted))

    def is_muted(self):
        return bool(self._audio_output.isMuted())

    def set_mute_original(self, muted):
        self._mute_original = bool(muted)
        self._audio_output.setMuted(self._mute_original and self._mute_dubbed)

    def set_mute_dubbed(self, muted):
        self._mute_dubbed = bool(muted)
        self._audio_output.setMuted(self._mute_original and self._mute_dubbed)

    def is_original_muted(self):
        return self._mute_original

    def is_dubbed_muted(self):
        return self._mute_dubbed

    def set_playback_rate(self, rate):
        try:
            self._player.setPlaybackRate(float(rate))
        except Exception:
            pass

    def set_audio_tracks_snapshot(self, tracks, warps=None):
        pass

    def set_audio_ducking(self, segments, duck_db: float):
        self._pending_audio_ducking = (list(segments or []), float(duck_db or 0.0))

    def set_track_gain(self, track_id: str, gain: float, muted: bool = False):
        pass

    def close(self):
        pass

    def is_closed(self) -> bool:
        return False


class MpvMediaPlayerBackend(QObject):
    """Three-track design with truly independent mute:

    - mpv plays the source video with NO audio (`ao=null`) — video only
    - QMediaPlayer sidecar #1 plays the original audio file (extracted_audio)
    - QMediaPlayer sidecar #2 plays the generated TTS + Music Layer mix

    A1 and the combined TTS/music sidecar remain separate so the Original
    and TTS controls stay independent; Music is mixed into the dubbed sidecar
    with its own track volume before playback. A sync timer
    keeps all three playheads aligned.

    The mpv Python bindings in this build reject `audio-add`, `lavfi=*`
    af chains, and multi-value `aid`, so we cannot mix both tracks inside
    one mpv. Using two QMediaPlayer sidecars avoids the audio-device
    conflict of two-mpv design and works with the bundled libmpv.
    """

    positionChanged = Signal(int)
    durationChanged = Signal(int)
    stateChanged = Signal(int)  # QMediaPlayer.PlaybackState
    mediaReady = Signal()

    _POLL_INTERVAL_PLAYING_MS = 50
    _POLL_INTERVAL_PAUSED_MS = 250

    @Slot()
    def _emit_media_ready(self):
        self.mediaReady.emit()

    @Slot()
    def _sync_loaded_video_dimensions(self):
        if getattr(self, "_is_closed", False):
            return
        player = getattr(self, "_player", None)
        vp = getattr(player, "video_params", None)
        if not isinstance(vp, dict):
            return
        try:
            w = int(vp.get("w") or 0)
            h = int(vp.get("h") or 0)
        except (TypeError, ValueError):
            return
        if w <= 0 or h <= 0:
            return
        try:
            raw_dw = int(vp.get("dw") or 0)
            raw_dh = int(vp.get("dh") or 0)
        except (TypeError, ValueError):
            raw_dw, raw_dh = 0, 0
        if raw_dw > 0 and raw_dh > 0:
            dw, dh = raw_dw, raw_dh
        else:
            try:
                aspect = float(vp.get("aspect") or 0)
            except (TypeError, ValueError):
                aspect = 0.0
            if aspect > 0:
                if aspect >= (w / h):
                    dw, dh = max(2, int(round(h * aspect))), h
                else:
                    dw, dh = w, max(2, int(round(w / aspect)))
            else:
                dw, dh = w, h
        view = getattr(self, "video_view", None)
        if view is None:
            return
        current = (
            int(getattr(view, "video_source_width", 0) or 0),
            int(getattr(view, "video_source_height", 0) or 0),
            int(getattr(view, "video_display_width", 0) or 0),
            int(getattr(view, "video_display_height", 0) or 0),
        )
        if current == (w, h, dw, dh):
            return
        try:
            view.set_video_dimensions(w, h, display_width=dw, display_height=dh)
        except TypeError:
            view.set_video_dimensions(w, h)
        state = self._color_filter_state if isinstance(getattr(self, "_color_filter_state", None), dict) else {}
        if (
            getattr(self, "_blur_region", None)
            or getattr(self, "_mask_region", None)
            or state.get("transform")
            or state.get("video_layout")
        ):
            self._apply_all_filters()

    def __init__(self, video_view):
        super().__init__(video_view)
        self.backend_name = "libmpv"
        self.video_view = video_view
        self._position_ms = 0
        self._duration_ms = 0
        self._state = QMediaPlayer.StoppedState
        self._source_path = ""
        self._audio_path = ""        # dubbed audio
        self._original_audio_path = ""  # original audio (extracted)
        self._subtitle_ass_path = ""
        self._applied_subtitle_path = ""
        self._sub_track_id = -1
        self._blur_region = None
        self._mask_region = None
        self._color_filter_state = {}
        self._managed_vf_label = "capcap-managed"
        self._last_applied_vf_combined: str | None = None
        self._gpu_lut = None
        self.supports_native_lut = False
        self._mute_original = False
        self._mute_dubbed = False
        self._video_frozen = False
        self._video_time_warps = []
        self._base_playback_rate = 1.0
        self._current_applied_speed = 1.0
        self._is_closed = False

        prepare_mpv_bundle()
        try:
            import mpv
        except Exception as exc:
            _set_mpv_startup_diagnostic(
                "Python MPV import",
                "The bundled Python MPV component could not load.",
                exc,
            )
            raise

        # gpu-next is the preferred production renderer. Set
        # MPV_GPU_NEXT_ENABLED=false/0 to force the stable gpu backend while
        # diagnosing a driver or libplacebo compatibility issue.
        gpu_next_enabled = str(os.environ.get("MPV_GPU_NEXT_ENABLED", "true") or "true").strip().lower() not in {
            "0", "false", "no", "off"
        }
        self._gpu_next_enabled = gpu_next_enabled

        target_wid = video_view.get_mpv_target_winid() if hasattr(video_view, "get_mpv_target_winid") else video_view.winId()
        try:
            target_wid = int(target_wid)
        except Exception:
            target_wid = 0
        if sys.platform.startswith("win"):
            target_wid &= 0xFFFFFFFF

        bundled_font_dir = asset_path("fonts")
        player_options = {
            "wid": str(target_wid),
            "vo": "gpu-next" if gpu_next_enabled else "gpu",
            "ao": "null",  # No audio output from mpv — we use QMediaPlayer sidecars / PreviewAudioEngine
            "aid": "no",  # Skip demuxing/decoding audio in mpv (also prevents EDL PTS warnings on silent gap fillers)
            "input_default_bindings": False,
            "input_vo_keyboard": False,
            "force_window": "no",
            "osc": False,
            "pause": True,
            "keep_open": "always",
            "sub_auto": "no",
            "sub_ass_override": "no",
        }
        # FFmpeg export passes this directory to libass. Give MPV the same
        # bundled faces so subtitle wrapping and the full-block background
        # use matching font metrics in Preview and Export.
        if bundled_font_dir and os.path.isdir(bundled_font_dir):
            player_options["sub_fonts_dir"] = bundled_font_dir
        try:
            self._player = mpv.MPV(**player_options)
        except Exception as exc:
            if not gpu_next_enabled:
                _set_mpv_startup_diagnostic(
                    "MPV video output",
                    "MPV could not initialize the selected video output.",
                    exc,
                )
                raise
            # gpu-next is experimental and may be unavailable with a
            # particular driver/libplacebo combination. Keep startup safe by
            # falling back to the stable renderer.
            self.log(f"[Preview] MPV gpu-next unavailable; falling back to gpu: {exc}")
            player_options["vo"] = "gpu"
            self._gpu_next_enabled = False
            try:
                self._player = mpv.MPV(**player_options)
            except Exception as fallback_exc:
                _set_mpv_startup_diagnostic(
                    "MPV GPU/video output",
                    "MPV could not initialize gpu-next or its compatible gpu fallback.",
                    fallback_exc,
                    details=f"gpu-next error: {exc}; gpu fallback error: {fallback_exc}",
                )
                raise
        if self._gpu_next_enabled:
            try:
                self._gpu_lut = MpvGpuLutPrototype(
                    self._player,
                    Path("temp/mpv_lut_cache").resolve(),
                )
                self.supports_native_lut = True
            except Exception as exc:
                self.log(f"[Preview] Native MPV LUT unavailable: {exc}")
        self.log(f"[Preview] MPV video output: {'gpu-next' if gpu_next_enabled else 'gpu'}")

        @self._player.event_callback("file-loaded")
        def _on_file_loaded(event):
            self._loading_source = False
            pending = getattr(self, "_pending_seek", None)
            self._pending_seek = None
            if pending:
                try:
                    self._player.command("seek", pending[0], "absolute", pending[1])
                except Exception:
                    pass
            self._apply_current_subtitle()
            self._apply_blur_filter()
            try:
                QMetaObject.invokeMethod(self, "_emit_media_ready", Qt.QueuedConnection)
            except Exception:
                pass
            try:
                QMetaObject.invokeMethod(self, "_sync_loaded_video_dimensions", Qt.QueuedConnection)
            except Exception:
                pass

        @self._player.event_callback("video-reconfig")
        def _on_video_reconfig(event):
            if getattr(self, "_is_closed", False):
                return
            try:
                QMetaObject.invokeMethod(self, "_sync_loaded_video_dimensions", Qt.QueuedConnection)
            except Exception:
                pass

        @self._player.event_callback("end-file")
        def _on_end_file(event):
            # mpv emits this when the source reaches EOF. With
            # `keep_open="always"` the player self-pauses instead of
            # quitting, but the event still fires. Surface it as a
            # PausedState so the timeline stops running (Bug 2).
            try:
                reason = None
                if isinstance(event, dict):
                    reason = event.get("reason")
                else:
                    reason = getattr(event, "reason", None)
                if reason == "eof":
                    self._pause_all_audio_sidecars()
                    self._state = QMediaPlayer.PausedState
                    try:
                        self.stateChanged.emit(int(QMediaPlayer.PausedState.value))
                    except Exception:
                        pass
            except Exception:
                pass

        # --- Original audio sidecar ---
        self._original_output = QAudioOutput()
        self._original_output.setVolume(1.0)
        self._original_player = QMediaPlayer()
        self._original_player.setAudioOutput(self._original_output)
        self._original_loaded_path = ""
        self._original_position_ms = 0
        self._original_player.positionChanged.connect(self._on_original_position_changed)

        # --- Dubbed audio sidecar ---
        self._dubbed_output = QAudioOutput()
        self._dubbed_output.setVolume(1.0)
        self._dubbed_player = QMediaPlayer()
        self._dubbed_player.setAudioOutput(self._dubbed_output)
        self._dubbed_loaded_path = ""
        self._dubbed_position_ms = 0
        self._dubbed_player.positionChanged.connect(self._on_dubbed_position_changed)
        self._dubbed_player.mediaStatusChanged.connect(self._on_dubbed_status_changed)

        # --- Native PCM PreviewAudioEngine (enabled by default, opt-out via CAPCAP_NATIVE_AUDIO=0) ---
        self._native_audio_engine = None
        self._native_audio_active = False
        self._native_audio_initializing = False
        self._last_tracks_snapshot = None
        self._pending_audio_ducking = ([], 0.0)
        self._last_play_mono = 0.0
        native_opt = str(os.environ.get("CAPCAP_NATIVE_AUDIO", "1")).strip().lower()
        if native_opt not in {"0", "false", "no", "off"}:
            try:
                from .preview_audio import PreviewAudioEngine
                self._native_audio_engine = PreviewAudioEngine(self)
                self._native_audio_engine.sinkReady.connect(self._on_native_audio_sink_ready)
                self._native_audio_engine.error.connect(self._on_native_audio_error)
                self._native_audio_engine.timelinePositionChanged.connect(self._on_native_audio_position_changed)
                if self._native_audio_engine.is_ready():
                    self._native_audio_active = True
                    self._native_audio_initializing = False
                else:
                    self._native_audio_initializing = True
                self.log("[Preview] Native PCM PreviewAudioEngine enabled")
            except Exception as exc:
                self.log(f"[Preview] Native audio initialization failed, using legacy sidecars: {exc}")
                self._native_audio_engine = None
                self._native_audio_active = False
                self._native_audio_initializing = False

        # --- Timers ---
        self._poll_timer = QTimer(self)
        self._poll_timer.setInterval(self._POLL_INTERVAL_PAUSED_MS)
        self._poll_timer.timeout.connect(self._poll_state)
        self._poll_timer.start()

        self._sync_timer = QTimer(self)
        self._sync_timer.setInterval(500)
        self._sync_timer.timeout.connect(self._sync_audio_to_video)
        self._sync_timer.start()

    def _set_poll_interval(self, playing: bool) -> None:
        timer = getattr(self, "_poll_timer", None)
        if timer is None:
            return
        target = self._POLL_INTERVAL_PLAYING_MS if playing else self._POLL_INTERVAL_PAUSED_MS
        if timer.interval() != target:
            timer.setInterval(target)

    def _read_property(self, primary_name, fallback_name=None, default=None):
        names = [primary_name]
        if fallback_name:
            names.append(fallback_name)
        for name in names:
            try:
                value = self._player.property(name)
                if value is not None:
                    return value
            except Exception:
                pass
            attr_name = name.replace("-", "_")
            try:
                value = getattr(self._player, attr_name)
                if value is not None:
                    return value
            except Exception:
                pass
        return default

    def _normalize_source(self, source):
        if isinstance(source, QUrl):
            return source.toLocalFile() or source.toString()
        if isinstance(source, str):
            return source
        return ""

    def _is_warped_preview(self) -> bool:
        gui = getattr(self, "gui", None)
        if not gui or not getattr(gui, "_preview_has_warps", False):
            return False
        preview_source = str(getattr(gui, "last_preview_video_path", "") or "")
        return bool(
            self._source_path
            and preview_source
            and os.path.exists(preview_source)
            and os.path.abspath(self._source_path) == os.path.abspath(preview_source)
        )

    def _effective_timeline_duration_ms(self) -> int:
        dur_ms = int(getattr(self, "_duration_ms", 0) or 0)
        if dur_ms <= 0:
            return 0
        is_warped_preview = getattr(self, "_is_warped_preview", lambda: False)()
        warps = getattr(self, "_video_time_warps", []) or []
        if warps and not is_warped_preview:
            extra_ms = int(round(sum(float(w.get("duration", 0.0)) for w in warps) * 1000.0))
            return max(0, dur_ms + extra_ms)
        return dur_ms

    def _pause_all_audio_sidecars(self) -> None:
        if getattr(self, "_native_audio_engine", None) is not None:
            try:
                self._native_audio_engine.pause()
            except Exception:
                pass
        if getattr(self, "_original_loaded_path", "") and getattr(self, "_original_player", None) is not None:
            try:
                self._original_player.pause()
            except Exception:
                pass
        if getattr(self, "_dubbed_loaded_path", "") and getattr(self, "_dubbed_player", None) is not None:
            try:
                self._dubbed_player.pause()
            except Exception:
                pass

    def _get_warp_speed_for_media_time(self, media_time_s: float) -> float:
        if self._is_warped_preview():
            return 1.0
        return TimeWarpService.speed_at_media_time(media_time_s, _playback_warp_plan(self))

    def _update_video_speed_for_time_warps(self, current_time_s: float) -> None:
        if not getattr(self, "_source_path", None) or getattr(self, "_video_frozen", False) or not hasattr(self, "_player"):
            return
        base_rate = getattr(self, "_base_playback_rate", 1.0)
        is_warped = self._is_warped_preview()
        warp_speed = 1.0 if is_warped else self._get_warp_speed_for_media_time(current_time_s)
        nominal_speed = max(0.01, min(4.0, base_rate * warp_speed))

        # When native audio engine is active and playing, slave MPV's video timing to the audio clock
        has_warps = bool(getattr(self, "_video_time_warps", []))
        if (
            (has_warps or is_warped)
            and getattr(self, "_native_audio_active", False)
            and self._native_audio_engine is not None
            and getattr(self, "_state", None) == QMediaPlayer.PlayingState
            and not (time.monotonic() - getattr(self, "_last_seek_mono", 0.0) < 0.25)
        ):
            a_pos_ms = self._native_audio_engine.timeline_position_ms()
            if is_warped:
                expected_v_s = a_pos_ms / 1000.0
            else:
                expected_v_s = TimeWarpService.timeline_to_media_time(a_pos_ms / 1000.0, _playback_warp_plan(self))
            drift_s = expected_v_s - float(current_time_s)

            if abs(drift_s) > 0.40:
                # Video is significantly out of sync (> 400ms). Snap MPV video frame to audio clock!
                try:
                    self._player.command("seek", expected_v_s, "absolute", "exact")
                except Exception:
                    pass
                target_speed = nominal_speed
            elif abs(drift_s) > 0.06:
                # Video has moderate drift (60ms - 400ms).
                # Gently nudge MPV speed by up to ±12% so video smoothly locks onto audio without seeking.
                steer = max(-0.12, min(0.12, drift_s * 0.8))
                target_speed = max(0.01, min(4.0, nominal_speed * (1.0 + steer)))
            else:
                target_speed = nominal_speed
        else:
            target_speed = nominal_speed

        current_speed = getattr(self, "_current_applied_speed", 1.0)
        if abs(target_speed - current_speed) > max(1e-6, abs(current_speed) * 0.001):
            self._current_applied_speed = target_speed
            try:
                self._player.speed = float(target_speed)
            except Exception:
                pass

    def _poll_state(self):
        # The timer remains allocated for backend lifetime, but querying mpv
        # properties every 200 ms while no media is loaded is needless work.
        if not self._source_path:
            return
        if getattr(self, "_video_frozen", False):
            return
        try:
            time_pos = self._read_property("time-pos", "time_pos", default=None)
            duration = self._read_property("duration", default=None)
            pause = bool(self._read_property("pause", default=True))
            # `eof-reached` is mpv's authoritative end-of-stream flag.
            # It stays reliable even when a vf change transiently
            # zeroes the `duration` property (e.g. after applying a
            # mask filter) — Bug 2 / "video plays past duration".
            eof = bool(self._read_property("eof-reached", "eof_reached", False))
            core_idle = bool(self._read_property("core-idle", "core_idle", False))
            seeking = bool(self._read_property("seeking", default=False))
        except Exception:
            return

        is_seeking_grace = (time.monotonic() - getattr(self, "_last_seek_mono", 0.0)) < 0.25
        if not (seeking or is_seeking_grace):
            if time_pos is not None:
                next_position = int(float(time_pos) * 1000)
                self._update_video_speed_for_time_warps(float(time_pos))
                if not self._native_audio_active:
                    if next_position != self._position_ms:
                        self._position_ms = next_position
                        self.positionChanged.emit(next_position)

        if duration is not None:
            next_duration = int(float(duration) * 1000)
            if next_duration != self._duration_ms:
                self._duration_ms = next_duration
                self.durationChanged.emit(next_duration)
                if next_duration > 0 and getattr(self, "_last_tracks_snapshot", None):
                    snapshot_tracks, snapshot_warps = self._last_tracks_snapshot
                    updated_any = False
                    eff_dur_s = self._effective_timeline_duration_ms() / 1000.0
                    for t in snapshot_tracks:
                        if float(t.get("end", 0.0) or 0.0) <= 0.0:
                            t["end"] = eff_dur_s
                            updated_any = True
                    if updated_any and getattr(self, "_native_audio_active", False) and getattr(self, "_native_audio_engine", None) is not None:
                        self._native_audio_engine.set_tracks(snapshot_tracks, snapshot_warps)

        next_state = QMediaPlayer.PausedState if pause else QMediaPlayer.PlayingState
        prev_state = self._state
        self._state = next_state
        if next_state != prev_state:
            set_poll = getattr(self, "_set_poll_interval", None)
            if callable(set_poll):
                set_poll(next_state == QMediaPlayer.PlayingState)
        # Surface EOF per the end-file event handler as well, but the
        # poller also catches the transition here as a safety net. We
        # only emit when we were actively Playing and mpv now reports
        # EOF (or paused *at* the duration) — not on transient
        # pause readings immediately after play() to avoid racing
        # the explicit state change and killing the audio sidecars.
        if (
            prev_state == QMediaPlayer.PlayingState
            and next_state == QMediaPlayer.PausedState
            and (eof or core_idle or self._duration_ms <= 0
                 or self._position_ms >= self._duration_ms - 250)
        ):
            self._pause_all_audio_sidecars()
            try:
                self.stateChanged.emit(int(next_state.value))
            except Exception:
                pass

    def setSource(self, source):
        if getattr(self, "_is_closed", False):
            return
        self._last_applied_vf_combined = None
        source_path = self._normalize_source(source)
        if not source_path:
            self.stop()
            self.clear_subtitle()
            try:
                self._player.command("stop")
            except Exception:
                pass
            self._clear_original_audio()
            self.clear_audio()
            self._last_tracks_snapshot = None
            if self._native_audio_engine is not None:
                try:
                    self._native_audio_engine.stop()
                    self._native_audio_engine.seek(0)
                    self._native_audio_engine.set_tracks([])
                except Exception:
                    pass
            self._source_path = ""
            return

        self._source_path = source_path
        self._position_ms = 0
        self._duration_ms = 0
        self._pending_seek = None
        self._loading_source = True
        self._load_started_mono = time.monotonic()
        self._state = QMediaPlayer.PausedState
        self._set_poll_interval(False)
        self._player.pause = True
        self._player.command("loadfile", source_path, "replace")
        self._last_tracks_snapshot = None
        if self._native_audio_engine is not None:
            try:
                self._native_audio_engine.stop()
                self._native_audio_engine.seek(0)
                self._native_audio_engine.set_tracks([])
            except Exception:
                pass
        
        # Use ffprobe as fallback for duration detection
        # mpv might not report duration immediately after loading
        if not source_path.startswith("edl://"):
            ffprobe_duration = _ffprobe_video_duration(source_path)
            if ffprobe_duration > 0:
                self._duration_ms = int(ffprobe_duration * 1000)
                self.durationChanged.emit(self._duration_ms)
        
        # Reset applied tracking on source change
        self._applied_subtitle_path = ""
        # Pause both audio sidecars at 0 until user plays.
        if self._original_loaded_path:
            try:
                self._original_player.pause()
                self._original_player.setPosition(0)
            except Exception:
                pass
        if self._dubbed_loaded_path:
            try:
                self._dubbed_player.pause()
                self._dubbed_player.setPosition(0)
            except Exception:
                pass
        self._apply_blur_filter()
        self._apply_current_subtitle()

    def play(self):
        if not self._source_path:
            return
        self._video_frozen = False
        self._last_play_mono = time.monotonic()
        self._update_video_speed_for_time_warps(self._position_ms / 1000.0)
        if self._native_audio_active and self._native_audio_engine is not None:
            warps = getattr(self, "_video_time_warps", [])
            is_warped = getattr(self, "_is_warped_preview", lambda: False)()
            if warps and not is_warped:
                expected_tl_ms = int(round(TimeWarpService.media_to_timeline_time(self._position_ms / 1000.0, _playback_warp_plan(self)) * 1000.0))
            else:
                expected_tl_ms = int(self._position_ms)
            a_pos = self._native_audio_engine.timeline_position_ms()
            if abs(int(a_pos) - expected_tl_ms) > 30:
                self._native_audio_engine.seek(expected_tl_ms)
            try:
                v_time = self._player.time_pos
            except Exception:
                v_time = None
            if v_time is not None and abs(int(float(v_time) * 1000) - int(self._position_ms)) > 40:
                self._last_seek_mono = time.monotonic()
                try:
                    self._player.command("seek", max(0.0, self._position_ms / 1000.0), "absolute", "exact")
                except Exception:
                    pass
            self._native_audio_engine.play()
            self._player.pause = False
        else:
            self._player.pause = False
            if self._original_loaded_path:
                try:
                    self._original_player.play()
                except Exception:
                    pass
            if self._dubbed_loaded_path:
                try:
                    self._dubbed_player.play()
                except Exception:
                    pass
        self._state = QMediaPlayer.PlayingState
        set_poll = getattr(self, "_set_poll_interval", None)
        if callable(set_poll):
            set_poll(True)
        try:
            self.stateChanged.emit(int(self._state.value))
        except Exception:
            pass

    def pause(self):
        was_playing = (getattr(self, "_state", None) == QMediaPlayer.PlayingState)
        self._video_frozen = False
        self._player.pause = True
        if self._native_audio_active and self._native_audio_engine is not None:
            self._native_audio_engine.pause()
            if was_playing and getattr(self, "_source_path", ""):
                target_media_ms = max(0, int(getattr(self, "_position_ms", 0) or 0))
                try:
                    v_time = self._player.time_pos
                except Exception:
                    v_time = None
                if v_time is not None and abs(int(float(v_time) * 1000) - target_media_ms) > 40:
                    self._last_seek_mono = time.monotonic()
                    try:
                        self._player.command("seek", target_media_ms / 1000.0, "absolute", "exact")
                    except Exception:
                        pass
        else:
            if self._original_loaded_path:
                try:
                    self._original_player.pause()
                except Exception:
                    pass
            if self._dubbed_loaded_path:
                try:
                    self._dubbed_player.pause()
                except Exception:
                    pass
        self._state = QMediaPlayer.PausedState
        set_poll = getattr(self, "_set_poll_interval", None)
        if callable(set_poll):
            set_poll(False)
        try:
            self.stateChanged.emit(int(self._state.value))
        except Exception:
            pass

    def stop(self):
        self._video_frozen = False
        self._player.pause = True
        self._last_applied_vf_combined = None
        self._current_applied_speed = getattr(self, "_base_playback_rate", 1.0)
        try:
            self._player.speed = float(self._current_applied_speed)
        except Exception:
            pass
        if self._native_audio_active and self._native_audio_engine is not None:
            self._native_audio_engine.stop()
        else:
            if self._original_loaded_path:
                try:
                    self._original_player.pause()
                    self._original_player.setPosition(0)
                except Exception:
                    pass
            if self._dubbed_loaded_path:
                try:
                    self._dubbed_player.pause()
                    self._dubbed_player.setPosition(0)
                except Exception:
                    pass
        try:
            self._player.command("seek", 0, "absolute")
        except Exception:
            pass
        self._position_ms = 0
        self._state = QMediaPlayer.StoppedState
        self._set_poll_interval(False)
        self.positionChanged.emit(0)
        try:
            self.stateChanged.emit(int(self._state.value))
        except Exception:
            pass

    def set_time_warps(self, warps):
        self._video_time_warps = TimeWarpService.normalize_warps(warps or [])
        self._time_warp_plan = TimeWarpService.compile_plan(self._video_time_warps)
        native_engine = getattr(self, "_native_audio_engine", None)
        if native_engine is not None and hasattr(native_engine, "set_warps"):
            native_engine.set_warps(self._video_time_warps)
        pos_ms = getattr(self, "_position_ms", 0)
        self._update_video_speed_for_time_warps(pos_ms / 1000.0)

    def freeze_video_frame(self, anchor_ms):
        """Freezes the video frame at anchor_ms while keeping dubbed audio (TTS/music) playing."""
        self._video_frozen = True
        self._position_ms = int(anchor_ms)
        seek_s = max(0.0, (int(anchor_ms) - 20) / 1000.0)
        try:
            self._player.command("seek", seek_s, "absolute", "exact")
            self._player.pause = True
        except Exception:
            pass
        if not self._native_audio_active:
            if self._original_loaded_path:
                try:
                    self._original_player.pause()
                except Exception:
                    pass
            if self._dubbed_loaded_path:
                try:
                    self._dubbed_player.play()
                except Exception:
                    pass
        else:
            if self._native_audio_engine is not None:
                self._native_audio_engine.play()

    def unfreeze_video_frame(self, resume_pos_ms=None):
        """Unfreezes the video frame and resumes synchronized playback."""
        self._video_frozen = False
        if resume_pos_ms is not None:
            self._position_ms = int(resume_pos_ms)
            try:
                self._player.command("seek", resume_pos_ms / 1000.0, "absolute", "exact")
            except Exception:
                pass
            if self._original_loaded_path:
                try:
                    self._original_player.setPosition(int(resume_pos_ms))
                except Exception:
                    pass
        try:
            self._player.pause = False
        except Exception:
            pass
        if not self._native_audio_active:
            if self._original_loaded_path:
                try:
                    self._original_player.play()
                except Exception:
                    pass
            if self._dubbed_loaded_path:
                try:
                    self._dubbed_player.play()
                except Exception:
                    pass
        else:
            if self._native_audio_engine is not None:
                self._native_audio_engine.play()
        self._state = QMediaPlayer.PlayingState

    def setPosition(self, position, timeline_pos=None, *, exact: bool = True):
        self._video_frozen = False
        self._position_ms = int(position)
        self._update_video_speed_for_time_warps(self._position_ms / 1000.0)
        self._last_seek_mono = time.monotonic()
        if not self._source_path:
            self.positionChanged.emit(self._position_ms)
            return
        seconds = max(0.0, position / 1000.0)
        flag = "exact" if exact else "keyframes"
        if getattr(self, "_loading_source", False) and (time.monotonic() - getattr(self, "_load_started_mono", 0.0)) < 5.0:
            # loadfile is asynchronous; a seek issued now would be dropped, so replay it on file-loaded.
            self._pending_seek = (seconds, flag)
        else:
            try:
                self._player.command("seek", seconds, "absolute", flag)
            except Exception:
                try:
                    self._player.command("seek", seconds, "absolute")
                except Exception:
                    pass

        warps = getattr(self, "_video_time_warps", [])
        if timeline_pos is not None:
            dubbed_pos = int(timeline_pos)
        elif self._is_warped_preview():
            dubbed_pos = int(position)
        elif warps:
            dubbed_pos = int(round(TimeWarpService.media_to_timeline_time(position / 1000.0, _playback_warp_plan(self)) * 1000))
        else:
            dubbed_pos = int(position)

        if self._native_audio_active and self._native_audio_engine is not None:
            self._native_audio_engine.seek(dubbed_pos)
        else:
            if self._original_loaded_path:
                try:
                    self._original_player.setPosition(int(position))
                except Exception:
                    pass
            if self._dubbed_loaded_path:
                try:
                    self._dubbed_player.setPosition(dubbed_pos)
                except Exception:
                    pass
        self.positionChanged.emit(self._position_ms)

    def timeline_position_ms(self) -> int:
        """Return timeline position in ms taking into account time warps and audio clock."""
        if self._native_audio_active and self._native_audio_engine is not None:
            return self._native_audio_engine.timeline_position_ms()
        if self._is_warped_preview():
            return self._position_ms
        warps = getattr(self, "_video_time_warps", [])
        if warps:
            return int(round(TimeWarpService.media_to_timeline_time(self._position_ms / 1000.0, _playback_warp_plan(self)) * 1000))
        return self._position_ms

    def set_audio_tracks_snapshot(self, tracks, warps=None):
        """Send tracks snapshot to native PCM audio engine."""
        effective_warps = TimeWarpService.normalize_warps(warps if warps is not None else getattr(self, "_video_time_warps", []))
        self._video_time_warps = effective_warps
        self._time_warp_plan = TimeWarpService.compile_plan(effective_warps)
        eff_dur_s = self._effective_timeline_duration_ms() / 1000.0
        tracks_list = [dict(t) for t in tracks]
        if eff_dur_s > 0:
            for t in tracks_list:
                if t.get("id") in ("A1 Audio", "TS1") and float(t.get("end", 0.0) or 0.0) <= 0.0:
                    t["end"] = eff_dur_s
        self._last_tracks_snapshot = (tracks_list, effective_warps)
        if self._native_audio_active and self._native_audio_engine is not None:
            self._native_audio_engine.set_tracks(tracks_list, effective_warps)
            self._apply_pending_native_ducking()

    def set_audio_ducking(self, segments, duck_db: float) -> None:
        """Store ducking settings and forward them to the native engine."""
        self._pending_audio_ducking = (list(segments or []), float(duck_db or 0.0))
        engine = getattr(self, "_native_audio_engine", None)
        if engine is not None:
            engine.set_ducking(*self._pending_audio_ducking)

    def _apply_pending_native_ducking(self) -> None:
        engine = getattr(self, "_native_audio_engine", None)
        if engine is None:
            return
        pending = getattr(self, "_pending_audio_ducking", ([], 0.0))
        try:
            segments, duck_db = pending
        except (TypeError, ValueError):
            return
        if segments and float(duck_db) < -0.1:
            engine.set_ducking(list(segments), float(duck_db))

    def set_track_gain(self, track_id: str, gain: float, muted: bool = False):
        """Update track volume without regenerating media files."""
        if self._native_audio_active and self._native_audio_engine is not None:
            self._native_audio_engine.set_track_gain(track_id, gain, muted)

    def _on_native_audio_sink_ready(self, ready: bool):
        if getattr(self, "_is_closed", False):
            return
        self._native_audio_initializing = False
        self._native_audio_active = bool(ready)
        gui = getattr(self, "gui", None)
        if ready:
            self.log("[Preview] Native PCM PreviewAudioEngine sink ready and active")
            if gui and hasattr(gui, "sync_preview_audio_track_to_output"):
                gui.sync_preview_audio_track_to_output(apply_to_player=True, force=True)
            elif getattr(self, "_last_tracks_snapshot", None) and self._native_audio_engine is not None:
                tracks, warps = self._last_tracks_snapshot
                self._native_audio_engine.set_tracks(tracks, warps)
            self._apply_pending_native_ducking()
        else:
            self.log("[Preview] Native PCM sink initialization failed, falling back to sidecars")
            if gui and hasattr(gui, "sync_preview_audio_track_to_output"):
                gui.sync_preview_audio_track_to_output(apply_to_player=True, force=True)

    def _on_native_audio_error(self, err_msg: str):
        self.log(f"[Preview] Native audio engine error: {err_msg}; falling back to legacy sidecars")
        self._native_audio_initializing = False
        self._native_audio_active = False
        engine = getattr(self, "_native_audio_engine", None)
        if engine is not None:
            try:
                engine.pause()
                engine.stop()
            except Exception:
                pass

    def _on_native_audio_position_changed(self, pos_ms: int):
        if getattr(self, "_native_audio_active", False):
            dur_ms = int(getattr(self, "_duration_ms", 0) or 0)
            warps = getattr(self, "_video_time_warps", []) or []
            is_warped_preview = getattr(self, "_is_warped_preview", lambda: False)()
            max_tl_ms = dur_ms + (int(round(sum(float(w.get("duration", 0.0)) for w in warps) * 1000.0)) if (warps and not is_warped_preview) else 0)
            if dur_ms > 0 and pos_ms > max_tl_ms:
                pos_ms = max_tl_ms
                if getattr(self, "_native_audio_engine", None) is not None and getattr(self, "_state", None) != QMediaPlayer.PlayingState:
                    if int(getattr(self, "_position_ms", 0) or 0) >= dur_ms - 50:
                        try:
                            self._native_audio_engine.pause()
                        except Exception:
                            pass
                        return

            self._dubbed_position_ms = pos_ms
            # A rendered preview already uses expanded timeline time. Mapping
            # it back to source time here makes its playhead stick, then jump.
            if warps and not is_warped_preview:
                media_pos_s = TimeWarpService.timeline_to_media_time(pos_ms / 1000.0, _playback_warp_plan(self))
                self._position_ms = int(round(media_pos_s * 1000))
            else:
                self._position_ms = pos_ms

            if dur_ms > 0:
                self._position_ms = max(0, min(int(self._position_ms), dur_ms))

            # Use 60 Hz slots so 10/16ms audio ticks do not halve the UI refresh rate.
            frame = int(time.monotonic() * 60)
            if getattr(self, "_state", None) == QMediaPlayer.PlayingState and frame == getattr(self, "_last_audio_pos_emit_frame", None):
                return
            self._last_audio_pos_emit_frame = frame
            self.positionChanged.emit(self._position_ms)

    def close_native_audio(self):
        """Release native audio engine and workers cleanly."""
        if getattr(self, "_native_audio_engine", None) is not None:
            try:
                self._native_audio_engine.close()
            except Exception:
                pass
            self._native_audio_engine = None
        self._native_audio_active = False

    def close(self):
        """Release backend resources cleanly."""
        self._is_closed = True
        if hasattr(self, "_poll_timer") and self._poll_timer.isActive():
            try:
                self._poll_timer.stop()
            except Exception:
                pass
        if hasattr(self, "_sync_timer") and self._sync_timer.isActive():
            try:
                self._sync_timer.stop()
            except Exception:
                pass
        try:
            if hasattr(self, "_original_player"):
                self._original_player.stop()
            if hasattr(self, "_dubbed_player"):
                self._dubbed_player.stop()
        except Exception:
            pass
        self.close_native_audio()
        if hasattr(self, "_player") and self._player is not None:
            try:
                self._player.terminate()
            except Exception:
                pass

    def is_closed(self) -> bool:
        return getattr(self, "_is_closed", False)

    def position(self):
        return self._position_ms

    def duration(self):
        return self._duration_ms

    def playbackState(self):
        if getattr(self, "_video_frozen", False):
            return QMediaPlayer.PlayingState
        return self._state

    def is_playing(self):
        return self._state == QMediaPlayer.PlayingState or getattr(self, "_video_frozen", False)

    def clear_subtitle(self):
        # Hiding a selected MPV subtitle track is not sufficient here: its
        # renderer can remain visible briefly while the editable Qt subtitle
        # overlay is being positioned. Remove the track completely.
        track_id = self._sub_track_id
        if isinstance(track_id, int) and track_id >= 0:
            try:
                self._player.command("sub-remove", track_id)
            except Exception:
                pass
        self._sub_track_id = -1
        if self._subtitle_ass_path and os.path.exists(self._subtitle_ass_path):
            try:
                os.remove(self._subtitle_ass_path)
            except OSError:
                pass
        self._subtitle_ass_path = ""
        self._applied_subtitle_path = ""
        try:
            self._player.sub_visibility = False
        except Exception:
            pass

    def _live_video_frame_size(self) -> tuple[int, int]:
        player = getattr(self, "_player", None)
        vp = getattr(player, "video_params", None)
        if isinstance(vp, dict):
            try:
                w = int(vp.get("w") or 0)
                h = int(vp.get("h") or 0)
            except (TypeError, ValueError):
                w, h = 0, 0
            if w > 0 and h > 0:
                return (w, h)
        view = getattr(self, "video_view", None)
        return (
            int(getattr(view, "video_source_width", 0) or 0),
            int(getattr(view, "video_source_height", 0) or 0),
        )

    def _build_blur_filter(self):
        """Return a `lavfi=[...]` string for the blur effect, or ''."""
        body = self._build_blur_body()
        return f"lavfi=[{body}]" if body else ""

    def _build_blur_body(self, source_label: str | None = None) -> str:
        """Return the lavfi graph body (no `lavfi=[` wrapper) for
        the blur effect. The body takes the source video as input
        and outputs the blurred video on a named label `[b0]`
        (or unnamed if there are no regions) so it can be chained
        with the mask body in a single lavfi graph.
        """
        raw_regions = self._blur_region or []
        if isinstance(raw_regions, dict):
            raw_regions = [raw_regions]
        if not isinstance(raw_regions, list) or not raw_regions:
            return ""
        getter = getattr(self, "_live_video_frame_size", None)
        if callable(getter):
            video_width, video_height = getter()
        else:
            video_width = int(self.video_view.video_source_width or 0)
            video_height = int(self.video_view.video_source_height or 0)
        if video_width <= 0 or video_height <= 0:
            return ""
        regions = []
        for blur in raw_regions:
            if not isinstance(blur, dict):
                continue
            try:
                x = max(0, min(video_width - 2, int(round(float(blur.get("x", 0.0)) * video_width))))
                y = max(0, min(video_height - 2, int(round(float(blur.get("y", 0.0)) * video_height))))
                w = max(2, min(video_width - x, int(round(float(blur.get("width", 0.0)) * video_width))))
                h = max(2, min(video_height - y, int(round(float(blur.get("height", 0.0)) * video_height))))
            except (TypeError, ValueError):
                continue
            try:
                strength_raw = blur.get("blur_strength", blur.get("strength"))
                if strength_raw is None:
                    min_dimension = min(w, h)
                    luma_radius = max(1, min(20, int(min_dimension // 2)))
                else:
                    luma_radius = max(1, min(20, int(round(float(strength_raw)))))
            except (TypeError, ValueError):
                luma_radius = max(1, min(20, int(min(w, h) // 2)))
            chroma_radius = max(0, min(20, luma_radius // 2))
            try:
                opacity = float(blur.get("blur_opacity", blur.get("opacity", 1.0)))
            except (TypeError, ValueError):
                opacity = 1.0
            opacity = max(0.0, min(1.0, opacity))
            pixelate = bool(blur.get("pixelate", False))
            delogo = bool(blur.get("delogo", False))
            try:
                pixel_size = int(blur.get("pixelate_size", 12))
            except (TypeError, ValueError):
                pixel_size = 12
            pixel_size = max(2, min(60, pixel_size))
            regions.append((x, y, w, h, luma_radius, chroma_radius, opacity, pixelate, pixel_size, delogo))
        if not regions:
            return ""

        delogo_parts = []
        normal_regions = []
        for region in regions:
            x, y, w, h, luma_radius, chroma_radius, opacity, pixelate, pixel_size, delogo = region
            if delogo:
                dx = max(1, min(video_width - 3, x))
                dy = max(1, min(video_height - 3, y))
                dw = max(2, min(video_width - 1 - dx, w))
                dh = max(2, min(video_height - 1 - dy, h))
                delogo_parts.append(f"delogo=x={dx}:y={dy}:w={dw}:h={dh}")
            else:
                normal_regions.append(region)

        split_inputs = f"[{source_label}]" if source_label else ""
        if not normal_regions:
            return f"{split_inputs}{','.join(delogo_parts)}[b_last]"

        crop_parts = []
        overlay_parts = []
        for index, region in enumerate(normal_regions):
            x, y, w, h, luma_radius, chroma_radius, opacity, pixelate, pixel_size, _delogo = region
            if pixelate:
                cell_w = max(1, w // pixel_size)
                cell_h = max(1, h // pixel_size)
                effect = (
                    f"scale={cell_w}:{cell_h}:flags=neighbor,"
                    f"scale={w}:{h}:flags=neighbor"
                )
            else:
                sigma = max(1.0, round(luma_radius * 0.9, 1))
                effect = f"gblur=sigma={sigma}"
            if opacity < 0.999:
                effect = (
                    f"format=yuva420p,{effect},"
                    f"colorchannelmixer=aa={opacity:.3f}"
                )
            crop_parts.append(
                f"[tmp{index}]crop=w={w}:h={h}:x={x}:y={y},{effect}[blur{index}]"
            )
            base_label = "main" if index == 0 else f"b{index - 1}"
            # Always name the output. The last region outputs to
            # `[b_last]` so the mask body can chain from it; the
            # intermediate regions output to `[b{index}]` so the
            # next region's `[base_label]` (= `b{index-1}`) finds
            # its input.
            output_label = "[b_last]" if index == len(normal_regions) - 1 else f"[b{index}]"
            overlay_parts.append(f"[{base_label}][blur{index}]overlay={x}:{y}{output_label}")
        prefix = f"{split_inputs}{','.join(delogo_parts)}," if delogo_parts else split_inputs
        split_outputs = "[main]" + "".join(f"[tmp{i}]" for i in range(len(normal_regions)))
        return (
            f"{prefix}split={len(normal_regions) + 1}{split_outputs};"
            + ";".join(crop_parts + overlay_parts)
        )

    def _apply_blur_filter(self):
        if getattr(self, "_is_closed", False):
            return
        self._apply_all_filters()

    def _apply_mask_filter(self):
        if getattr(self, "_is_closed", False):
            return
        self._apply_all_filters()

    def _apply_all_filters(self):
        if getattr(self, "_is_closed", False):
            return
        """Build a single combined lavfi filter for blur + mask and
        push it as one `vf add`.

        Previously the blur and mask were pushed as two separate
        `vf add` commands. Each `lavfi=[...]` creates its own
        internal graph, and the second one's `[main]` label is not
        reliably connected to the first one's output — the mask
        would draw on the source video instead of on the blurred
        video, and the blur was effectively dropped.

        Combining them into a single lavfi graph (with the blur
        output labelled `[b0]` and the mask taking `[b0]` as input)
        makes the chain deterministic: blur first, then mask on top.
        """
        color_body = _realtime_color_graph(self._color_filter_state)
        blur_body = self._build_blur_body(source_label="color_main" if color_body else None)
        mask_body = self._build_mask_body(
            input_label=("b_last" if blur_body else ("color_main" if color_body else None))
        )
        transform_body = ""
        tx_w = int(self.video_view.video_source_width or 0)
        tx_h = int(self.video_view.video_source_height or 0)
        raw_transform = self._color_filter_state.get("transform") if isinstance(self._color_filter_state, dict) else None
        if isinstance(raw_transform, dict) and tx_w > 0 and tx_h > 0:
            from app.video_transform import build_transform_filter
            effective_transform = dict(raw_transform)
            if self._color_filter_state.get("suspend_crop_for_edit"):
                effective_transform["crop_x"] = 0.0
                effective_transform["crop_y"] = 0.0
                effective_transform["crop_w"] = 1.0
                effective_transform["crop_h"] = 1.0
            transform_body, tx_w, tx_h = build_transform_filter(effective_transform, tx_w, tx_h)
        layout = self._color_filter_state.get("video_layout")
        if layout:
            from app.video_layout import layout_is_passthrough
            layout_src_w = tx_w or layout["_source_width"]
            layout_src_h = tx_h or layout["_source_height"]
            if layout_is_passthrough(layout, layout["_canvas_width"], layout["_canvas_height"],
                                     layout_src_w, layout_src_h):
                layout = None
        if not color_body and not blur_body and not mask_body and not transform_body and not layout:
            if getattr(self, "_last_applied_vf_combined", None) == "":
                return
            self._last_applied_vf_combined = ""
            try:
                self._player.command("vf", "remove", f"@{self._managed_vf_label}")
            except Exception:
                try:
                    self._player.vf = []
                except Exception:
                    pass
            return
        if blur_body and mask_body:
            # The blur body ends with a named output `[b0]` (or the
            # last `[bN]` for multiple regions). The mask body takes
            # `[b0]` as input. We just concatenate the two bodies
            # with a `;` separator — the `[b0]` label carries the
            # blur output into the mask.
            combined = f"{blur_body};{mask_body}"
        elif blur_body:
            combined = blur_body
        else:
            combined = mask_body
        if color_body:
            combined = f"{color_body};{combined}" if combined else color_body
        if transform_body:
            tx_out = "[tx_main]" if layout else ""
            if combined:
                if mask_body:
                    combined += "," + transform_body
                else:
                    src_lbl = "[b_last]" if blur_body else "[color_main]"
                    combined += ";" + src_lbl + transform_body + tx_out
            else:
                combined = transform_body + tx_out
        if layout:
            from app.video_layout import filter_chain
            body = filter_chain(layout, layout["_canvas_width"], layout["_canvas_height"],
                tx_w or layout["_source_width"], tx_h or layout["_source_height"], layout["_mode"], layout["_focus"])
            if combined:
                if transform_body and not mask_body:
                    combined += ";[tx_main]" + body
                elif mask_body:
                    combined += "," + body
                else:
                    combined += ";" + ("[b_last]" if blur_body else "[color_main]") + body
            else:
                combined = body
        if getattr(self, "_last_applied_vf_combined", None) == combined:
            return
        try:
            self._player.command("vf", "set", f"@{self._managed_vf_label}:lavfi=[{combined}]")
        except Exception as first_error:
            try:
                self._player.vf = f"lavfi=[{combined}]"
            except Exception as fallback_error:
                self.log(f"[Preview] Visual filter failed: {first_error}; fallback: {fallback_error}; layout_image={(layout or {}).get('image', '')!r}")
                return
        self._last_applied_vf_combined = combined

    def set_color_filter_state(self, state=None):
        """Update realtime Brightness/Contrast/Saturation state."""
        self._color_filter_state = dict(state or {}) if isinstance(state, dict) else {}
        self._apply_all_filters()
        self._apply_native_lut(self._color_filter_state)

    def clear_color_filter(self):
        self._color_filter_state = {}
        self._apply_all_filters()
        self._apply_native_lut({})

    def set_preview_framing(self, source_ratio=None, canvas_ratio=None, scale_mode="fit", focus_x=0.5, focus_y=0.5):
        """Apply preview-only crop framing inside the native MPV canvas."""
        try:
            source_ratio = float(source_ratio or 0.0)
            canvas_ratio = float(canvas_ratio or 0.0)
            mode = str(scale_mode or "fit").strip().lower()
            if mode != "fill" or source_ratio <= 0.0 or canvas_ratio <= 0.0:
                zoom = 0.0
                pan_x = pan_y = 0.0
            else:
                crop_factor = max(source_ratio / canvas_ratio, canvas_ratio / source_ratio)
                zoom = max(0.0, math.log(crop_factor, 2.0))
                pan_x = (max(0.0, min(1.0, float(focus_x))) - 0.5) * 2.0
                pan_y = (max(0.0, min(1.0, float(focus_y))) - 0.5) * 2.0
            self._player.command("set", "video-zoom", str(zoom))
            self._player.command("set", "video-pan-x", str(pan_x))
            self._player.command("set", "video-pan-y", str(pan_y))
        except Exception as exc:
            self.log(f"[Preview] Framing update failed: {exc}")

    def _apply_native_lut(self, state=None):
        if not self._gpu_lut:
            return
        state = state if isinstance(state, dict) else {}
        lut_path = str(state.get("lut_path", "") or "").strip()
        try:
            strength = float(state.get("lut_strength", 0.0) or 0.0)
        except (TypeError, ValueError):
            strength = 0.0
        if not lut_path or strength <= 0.001 or not os.path.exists(lut_path):
            self._gpu_lut.clear()
            return
        try:
            self._gpu_lut.apply(lut_path, strength * 100.0)
        except Exception as exc:
            self.log(f"[Filter] Native MPV LUT update failed: {exc}")

    def set_blur_region(self, blur_region=None):
        if isinstance(blur_region, list):
            self._blur_region = [dict(region) for region in blur_region if isinstance(region, dict)]
        else:
            self._blur_region = dict(blur_region or {}) if blur_region else None
        self._apply_blur_filter()

    def clear_blur_region(self):
        self._blur_region = None
        self._apply_blur_filter()

    # ---- Mask regions (solid/pixelate/blur) ----
    def set_mask_region(self, mask_region=None):
        if isinstance(mask_region, list):
            self._mask_region = [dict(r) for r in mask_region if isinstance(r, dict)]
        else:
            self._mask_region = dict(mask_region or {}) if mask_region else None
        self._apply_mask_filter()

    def clear_mask_region(self):
        self._mask_region = None
        self._apply_mask_filter()

    def _build_mask_filter(self):
        """Build the lavfi filter chain for the M1 mask track.

        The mask is always a solid-colour rectangle. Pixelate and blur
        modes were removed; the only effect is changing the colour of
        the selected region.
        """
        body = self._build_mask_body(input_label="main")
        return f"lavfi=[{body}]" if body else ""

    def _build_mask_body(self, input_label: str | None = None) -> str:
        """Return the lavfi graph body (no `lavfi=[` wrapper) for the mask."""
        raw = self._mask_region or []
        if isinstance(raw, dict):
            raw = [raw]
        if not isinstance(raw, list) or not raw:
            return ""
        getter = getattr(self, "_live_video_frame_size", None)
        if callable(getter):
            video_width, video_height = getter()
        else:
            video_width = int(self.video_view.video_source_width or 0)
            video_height = int(self.video_view.video_source_height or 0)
        if video_width <= 0 or video_height <= 0:
            return ""
        items = []
        for mask in raw:
            if not isinstance(mask, dict):
                continue
            try:
                x_norm = max(0.0, min(1.0, float(mask.get("x", 0.0))))
                y_norm = max(0.0, min(1.0, float(mask.get("y", 0.0))))
                w_norm = max(0.0, min(1.0 - x_norm, float(mask.get("width", 0.0))))
                h_norm = max(0.0, min(1.0 - y_norm, float(mask.get("height", 0.0))))
            except (TypeError, ValueError):
                continue
            if w_norm <= 0 or h_norm <= 0:
                continue
            color = str(mask.get("color", "#000000") or "#000000")
            hex_color = color.lstrip("#")
            if len(hex_color) == 3:
                hex_color = "".join(c * 2 for c in hex_color)
            if len(hex_color) != 6:
                hex_color = "000000"
            try:
                opacity = float(mask.get("opacity", mask.get("mask_opacity", 1.0)))
            except (TypeError, ValueError):
                opacity = 1.0
            opacity = max(0.0, min(1.0, opacity))
            try:
                start = max(0.0, float(mask.get("start", 0.0) or 0.0))
                end = float(mask.get("end", 0.0) or 0.0)
            except (TypeError, ValueError):
                start, end = 0.0, 0.0
            timing = ""
            if end > start:
                timing = f":enable='between(t,{start:.3f},{end:.3f})'"
            items.append((x_norm, y_norm, w_norm, h_norm, hex_color, opacity, timing))
        if not items:
            return ""
        body = ",".join(
            f"drawbox=x=floor(iw*{x_norm:.6f}):y=floor(ih*{y_norm:.6f}):"
            f"w=ceil(iw*{w_norm:.6f}):h=ceil(ih*{h_norm:.6f}):"
            f"color=0x{hex_color}@{opacity:.3f}:t=fill{timing}"
            for x_norm, y_norm, w_norm, h_norm, hex_color, opacity, timing in items
        )
        return f"[{input_label}]{body}" if input_label else body

    def set_audio_file(self, audio_path):
        """Load the dubbed audio file into the QMediaPlayer sidecar."""
        if not audio_path or not os.path.exists(audio_path):
            self.clear_audio()
            return
        self._audio_path = audio_path
        self._apply_current_dubbed()

    def set_original_audio_file(self, audio_path):
        """Load the original audio file into the QMediaPlayer sidecar."""
        if not audio_path or not os.path.exists(audio_path):
            self._clear_original_audio()
            return
        self._original_audio_path = audio_path
        self._apply_current_original()

    def _clear_original_audio(self):
        self._original_audio_path = ""
        self._original_loaded_path = ""
        try:
            self._original_player.stop()
        except Exception:
            pass
        # QMediaPlayer can retain an OS-level file handle after stop().
        # Release the source explicitly so project cleanup can remove an
        # extracted WAV on Windows without requiring a second attempt.
        try:
            self._original_player.setSource(QUrl())
        except Exception:
            pass
        self._apply_original_mute()

    def clear_audio(self):
        """Unload the dubbed audio sidecar."""
        self._audio_path = ""
        self._dubbed_loaded_path = ""
        try:
            self._dubbed_player.stop()
        except Exception:
            pass
        try:
            self._dubbed_player.setSource(QUrl())
        except Exception:
            pass
        self._apply_dubbed_mute()

    def _apply_current_dubbed(self):
        if not self._audio_path or not os.path.exists(self._audio_path):
            return
        if self._dubbed_loaded_path == self._audio_path:
            self._apply_dubbed_mute()
            return
        try:
            self._dubbed_player.setSource(QUrl.fromLocalFile(self._audio_path))
            self._dubbed_loaded_path = self._audio_path
        except Exception as exc:
            self.log(f"[Backend] Dubbed audio load failed: {exc}")
            return
        self._apply_dubbed_mute()

    def _apply_current_original(self):
        if not self._original_audio_path or not os.path.exists(self._original_audio_path):
            return
        if self._original_loaded_path == self._original_audio_path:
            self._apply_original_mute()
            return
        try:
            self._original_player.setSource(QUrl.fromLocalFile(self._original_audio_path))
            self._original_loaded_path = self._original_audio_path
        except Exception as exc:
            self.log(f"[Backend] Original audio load failed: {exc}")
            return
        self._apply_original_mute()

    def _on_original_position_changed(self, position):
        self._original_position_ms = int(position or 0)

    def _on_dubbed_position_changed(self, position):
        self._dubbed_position_ms = int(position or 0)

    def _on_dubbed_status_changed(self, status):
        try:
            from PySide6.QtMultimedia import QMediaPlayer as _QMP
            if status == _QMP.EndOfMedia:
                if not self._player.pause and self._state == QMediaPlayer.PlayingState:
                    self._player.pause = True
        except Exception:
            pass

    def _apply_dubbed_mute(self):
        """Mute the dubbed audio QMediaPlayer sidecar."""
        try:
            self._dubbed_output.setMuted(bool(self._mute_dubbed))
        except Exception as exc:
            self.log(f"[Backend] Dubbed mute failed: {exc}")

    def _apply_original_mute(self):
        """Mute the original audio QMediaPlayer sidecar."""
        try:
            self._original_output.setMuted(bool(self._mute_original))
        except Exception as exc:
            self.log(f"[Backend] Original mute failed: {exc}")

    def _apply_video_mute(self):
        # mpv uses ao=null so this is a no-op. Kept for API compatibility.
        pass

    def _resync_audio_position(self):
        try:
            v_pos_ms = int(float(self._player.time_pos or 0) * 1000)
        except Exception:
            v_pos_ms = 0
        if v_pos_ms < 0:
            v_pos_ms = 0
        if self._original_loaded_path:
            try:
                self._original_player.setPosition(int(v_pos_ms))
            except Exception:
                pass
        if self._dubbed_loaded_path:
            try:
                self._dubbed_player.setPosition(int(v_pos_ms))
            except Exception:
                pass

    def _sync_audio_to_video(self):
        if not self._source_path:
            return
        if getattr(self, "_video_frozen", False):
            return
        if (time.monotonic() - getattr(self, "_last_seek_mono", 0.0)) < 0.25:
            return
        if (time.monotonic() - getattr(self, "_last_play_mono", 0.0)) < 0.60:
            return

        # When video is paused and native audio is active, skip sync unless
        # there is a large drift that needs correcting (e.g. audio runaway at EOF).
        current_state = getattr(self, "_state", QMediaPlayer.PausedState)
        native_active = getattr(self, "_native_audio_active", False) and self._native_audio_engine is not None
        if native_active and current_state != QMediaPlayer.PlayingState:
            try:
                v_time = self._player.time_pos
                if v_time is None:
                    return
                v_pos_ms = int(float(v_time) * 1000)
                a_pos = self._native_audio_engine.timeline_position_ms()
                warps = getattr(self, "_video_time_warps", [])
                if warps and not self._is_warped_preview():
                    expected_a_pos_ms = int(round(TimeWarpService.media_to_timeline_time(v_pos_ms / 1000.0, _playback_warp_plan(self)) * 1000.0))
                else:
                    expected_a_pos_ms = v_pos_ms
                if abs(a_pos - expected_a_pos_ms) <= 300:
                    if getattr(self._native_audio_engine, "is_playing", lambda: False)():
                        try:
                            self._native_audio_engine.pause()
                        except Exception:
                            pass
                    return
            except Exception:
                return
        try:
            v_time = self._player.time_pos
            if v_time is None:
                return
            v_pos_ms = int(float(v_time) * 1000)
        except Exception:
            return
        try:
            v_paused = bool(self._player.pause)
        except Exception:
            return
        if getattr(self, "_native_audio_active", False) and self._native_audio_engine is not None:
            if self._original_loaded_path:
                try:
                    if self._original_player.playbackState() == QMediaPlayer.PlayingState:
                        self._original_player.pause()
                except Exception:
                    pass
            if self._dubbed_loaded_path:
                try:
                    if self._dubbed_player.playbackState() == QMediaPlayer.PlayingState:
                        self._dubbed_player.pause()
                except Exception:
                    pass

            # Only slave native audio play/pause state to MPV when the user
            # has already started playback (backend _state == PlayingState).
            # Emitting pause() when video is in an initial paused/loaded state
            # floods the cross-thread signal queue with stale pause() calls that
            # then override any subsequent play() call, silencing audio entirely.
            current_state = getattr(self, "_state", QMediaPlayer.PausedState)
            if current_state == QMediaPlayer.PlayingState:
                if v_paused:
                    self._native_audio_engine.pause()
                else:
                    self._native_audio_engine.play()

            a_pos = self._native_audio_engine.timeline_position_ms()
            warps = getattr(self, "_video_time_warps", [])
            # During warped playback audio owns the timeline clock; the video
            # speed controller above follows it. Seeking audio back/forward
            # to a delayed MPV frame creates a feedback loop and teleports the
            # playhead through Fit Voice sections. Keep paused/EOF correction.
            if current_state == QMediaPlayer.PlayingState and not v_paused and warps:
                return
            if warps and not self._is_warped_preview():
                expected_a_pos_ms = int(round(TimeWarpService.media_to_timeline_time(v_pos_ms / 1000.0, _playback_warp_plan(self)) * 1000.0))
            else:
                expected_a_pos_ms = v_pos_ms

            threshold_ms = 300
            drift = abs(expected_a_pos_ms - a_pos)
            if drift > threshold_ms:
                # Correct large audio drift regardless of playback state.
                # When MPV reaches end-of-file and pauses, the native audio engine
                # continues advancing; we must seek it back and pause it to prevent
                # runaway playback that leaves the engine beyond the clip end, which
                # causes subsequent Play presses to start from past-end -> silence.
                self._native_audio_engine.seek(expected_a_pos_ms)
                if v_paused and current_state != QMediaPlayer.PlayingState:
                    self._native_audio_engine.pause()
            return

        if self._original_loaded_path:
            try:
                a_state = self._original_player.playbackState()
                a_paused = a_state == QMediaPlayer.PausedState or a_state == QMediaPlayer.StoppedState
            except Exception:
                a_paused = True
            if v_paused != a_paused:
                try:
                    if v_paused:
                        self._original_player.pause()
                    else:
                        self._original_player.play()
                except Exception:
                    pass
            try:
                a_pos_ms = int(self._original_player.position() or 0)
            except Exception:
                a_pos_ms = 0
            if abs(v_pos_ms - a_pos_ms) > 300:
                try:
                    self._original_player.setPosition(int(v_pos_ms))
                except Exception:
                    pass
        if self._dubbed_loaded_path:
            try:
                a_state = self._dubbed_player.playbackState()
                a_paused = a_state == QMediaPlayer.PausedState or a_state == QMediaPlayer.StoppedState
            except Exception:
                a_paused = True
            if v_paused != a_paused:
                try:
                    if v_paused:
                        self._dubbed_player.pause()
                    else:
                        self._dubbed_player.play()
                except Exception:
                    pass
            try:
                a_pos_ms = int(self._dubbed_player.position() or 0)
            except Exception:
                a_pos_ms = 0

            target_a_pos = v_pos_ms
            warps = getattr(self, "_video_time_warps", [])
            if warps and not self._is_warped_preview():
                try:
                    target_a_pos = int(round(TimeWarpService.media_to_timeline_time(v_pos_ms / 1000.0, _playback_warp_plan(self)) * 1000))
                except Exception:
                    target_a_pos = v_pos_ms

            if abs(target_a_pos - a_pos_ms) > 300:
                try:
                    self._dubbed_player.setPosition(int(target_a_pos))
                except Exception:
                    pass

    def log(self, text):
        # We can reach out to the gui if needed
        video_view = getattr(self, "video_view", None)
        if video_view is not None and hasattr(video_view, "parent") and hasattr(video_view.parent(), "log"):
             video_view.parent().log(text)
        elif hasattr(self, "gui") and hasattr(self.gui, "log"):
             self.gui.log(text)

    def set_subtitle_file(self, subtitle_path, subtitle_style=None):
        if not subtitle_path or not os.path.exists(subtitle_path):
            self.clear_subtitle()
            return

        if subtitle_path.lower().endswith(".ass"):
            ass_path = subtitle_path
        else:
            subtitle_style = subtitle_style or {}
            video_width = self.video_view.video_source_width or 1920
            video_height = self.video_view.video_source_height or 1080
            ass_path = srt_to_ass(
                subtitle_path,
                video_width=video_width,
                video_height=video_height,
                alignment=subtitle_style.get("alignment", 2),
                margin_v=subtitle_style.get("margin_v", 30),
                font_name=subtitle_style.get("font_name", "Arial"),
                font_size=subtitle_style.get("font_size", 18),
                font_color=subtitle_style.get("font_color", "&H00FFFFFF"),
                background_box=subtitle_style.get("background_box", False),
                animation_style=subtitle_style.get("animation", "Static"),
                highlight_color=subtitle_style.get("highlight_color", subtitle_style.get("font_color", "&H00FFFFFF")),
                outline_color=subtitle_style.get("outline_color", "&H00000000"),
                outline_width=subtitle_style.get("outline_width", 2.0),
                shadow_color=subtitle_style.get("shadow_color", "&H80000000"),
                shadow_depth=subtitle_style.get("shadow_depth", 1.0),
                background_color=subtitle_style.get("background_color", "&H80000000"),
                background_alpha=subtitle_style.get("background_alpha", 0.5),
                bold=subtitle_style.get("bold", False),
                preset_key=subtitle_style.get("preset_key", ""),
                animation_duration=subtitle_style.get("animation_duration", 0.22),
                manual_highlights=subtitle_style.get("manual_highlights", []),
                speaker_colors=subtitle_style.get("speaker_colors", []),
                custom_position_enabled=subtitle_style.get("custom_position_enabled", False),
                custom_position_x=subtitle_style.get("custom_position_x", 50),
                custom_position_y=subtitle_style.get("custom_position_y", 86),
                single_line=subtitle_style.get("single_line", False),
            )
        self._subtitle_ass_path = ass_path
        self._apply_current_subtitle()

    def _apply_current_subtitle(self):
        if getattr(self, "_is_closed", False):
            return
        if not self._source_path:
            return
        if not self._subtitle_ass_path or not os.path.exists(self._subtitle_ass_path):
            try:
                self._player.sub_visibility = False
            except Exception:
                pass
            self._applied_subtitle_path = ""
            return
        try:
            # Remove old subtitle track first to avoid accumulation
            if self._applied_subtitle_path and self._applied_subtitle_path != self._subtitle_ass_path:
                try:
                    self._player.command("sub-remove", self._sub_track_id)
                except Exception:
                    pass
            if self._applied_subtitle_path == self._subtitle_ass_path:
                self._player.command("sub-reload")
            else:
                track_id = self._player.command("sub-add", self._subtitle_ass_path, "select")
                self._sub_track_id = track_id
            self._player.sub_visibility = True
            self._applied_subtitle_path = self._subtitle_ass_path
        except Exception:
            pass

    def set_volume(self, percent):
        try:
            v = max(0, min(100, int(percent)))
            # Legacy global volume: apply to both sidecars.
            try:
                self._original_output.setVolume(v / 100.0)
            except Exception:
                pass
            try:
                self._dubbed_output.setVolume(v / 100.0)
            except Exception:
                pass
        except Exception:
            pass

    def set_original_volume(self, percent):
        try:
            v = max(0.0, min(200.0, float(percent))) / 100.0
            self._original_output.setVolume(v)
        except Exception:
            v = 1.0
        if getattr(self, "_native_audio_active", False) and self._native_audio_engine is not None:
            self.set_track_gain("A1 Audio", v, bool(self._mute_original))

    def set_dubbed_volume(self, percent):
        try:
            v = max(0.0, min(200.0, float(percent))) / 100.0
            self._dubbed_output.setVolume(v)
        except Exception:
            v = 1.0
        if getattr(self, "_native_audio_active", False) and self._native_audio_engine is not None:
            self.set_track_gain("TS1", v, bool(self._mute_dubbed))

    def original_volume(self):
        try:
            return int(round(self._original_output.volume() * 100.0))
        except Exception:
            return 100

    def dubbed_volume(self):
        try:
            return int(round(self._dubbed_output.volume() * 100.0))
        except Exception:
            return 100

    def volume(self):
        try:
            return int(round(self._original_output.volume() * 100.0))
        except Exception:
            return 100

    def set_muted(self, muted):
        # Legacy: apply to BOTH tracks so existing callers keep working.
        self.set_mute_original(bool(muted))
        self.set_mute_dubbed(bool(muted))

    def is_muted(self):
        return self._mute_original and self._mute_dubbed

    def set_mute_original(self, muted):
        self._mute_original = bool(muted)
        self._apply_original_mute()
        if getattr(self, "_native_audio_active", False) and self._native_audio_engine is not None:
            v = self.original_volume() / 100.0
            self.set_track_gain("A1 Audio", v, bool(muted))

    def set_mute_dubbed(self, muted):
        self._mute_dubbed = bool(muted)
        self._apply_dubbed_mute()
        if getattr(self, "_native_audio_active", False) and self._native_audio_engine is not None:
            v = self.dubbed_volume() / 100.0
            self.set_track_gain("TS1", v, bool(muted))

    def is_original_muted(self):
        return self._mute_original

    def is_dubbed_muted(self):
        return self._mute_dubbed

    def set_playback_rate(self, rate):
        self._base_playback_rate = float(rate)
        self._update_video_speed_for_time_warps(self._position_ms / 1000.0)
        if getattr(self, "_native_audio_active", False) and self._native_audio_engine is not None:
            try:
                self._native_audio_engine.set_rate(float(rate))
            except Exception:
                pass

    def playback_rate(self):
        return getattr(self, "_base_playback_rate", 1.0)


LibMpvMediaBackend = MpvMediaPlayerBackend


def create_media_backend(video_view):
    # preview_panel selected VideoView only after MPV preflight failed. Do not
    # retry MPV against that Qt-specific widget: it could obscure the original
    # diagnostic and leave an incompatible player/view pairing.
    if not hasattr(video_view, "get_mpv_target_winid"):
        return QtMediaPlayerBackend(video_view)
    try:
        backend = MpvMediaPlayerBackend(video_view)
        _clear_mpv_startup_diagnostic()
        return backend
    except Exception as exc:
        if not _MPV_STARTUP_DIAGNOSTIC:
            _set_mpv_startup_diagnostic(
                "MPV initialization",
                "MPV could not initialize its video output.",
                exc,
            )
        return QtMediaPlayerBackend(video_view)


def get_mpv_bundle_dir():
    return Path(bin_path("mpv"))


def is_mpv_backend_available():
    try:
        prepare_mpv_bundle()
    except FileNotFoundError as exc:
        _set_mpv_startup_diagnostic("MPV bundle", "Bundled MPV files are missing.", exc)
        return False
    except RuntimeError as exc:
        # prepare_mpv_bundle has already recorded the more precise loader
        # diagnostic, including any direct dependency candidates.
        if not _MPV_STARTUP_DIAGNOSTIC:
            _set_mpv_startup_diagnostic("MPV DLL dependency", "Windows could not load bundled MPV.", exc)
        return False
    except OSError as exc:
        mpv_dir = get_mpv_bundle_dir()
        mpv_dll = mpv_dir / "libmpv-2.dll"
        if not mpv_dll.exists():
            mpv_dll = mpv_dir / "mpv-2.dll"
        summary, details = _describe_mpv_loader_error(mpv_dir, mpv_dll, exc)
        _set_mpv_startup_diagnostic("MPV DLL dependency", summary, exc, details=details)
        return False
    try:
        import mpv  # noqa: F401
    except Exception as exc:
        _set_mpv_startup_diagnostic(
            "Python MPV import",
            "The bundled Python MPV component could not load.",
            exc,
        )
        return False
    else:
        _clear_mpv_startup_diagnostic()
        return True


def prepare_mpv_bundle():
    global _MPV_DLL_DIRECTORY_HANDLE
    mpv_dir = get_mpv_bundle_dir()
    if not mpv_dir.exists():
        raise FileNotFoundError(f"Bundled mpv directory not found: {mpv_dir}")

    mpv_dll = mpv_dir / "libmpv-2.dll"
    if not mpv_dll.exists():
        alt_dll = mpv_dir / "mpv-2.dll"
        if alt_dll.exists():
            mpv_dll = alt_dll
        else:
            raise FileNotFoundError(f"Bundled libmpv DLL not found in {mpv_dir}")

    if hasattr(os, "add_dll_directory") and _MPV_DLL_DIRECTORY_HANDLE is None:
        # Keep the handle alive.  Dropping it immediately removes this DLL
        # search path again, which can make later python-mpv loading depend on
        # an individual machine's PATH/environment.
        _MPV_DLL_DIRECTORY_HANDLE = os.add_dll_directory(str(mpv_dir))

    os.environ["PATH"] = str(mpv_dir) + os.pathsep + os.environ.get("PATH", "")

    if sys.platform.startswith("win"):
        try:
            import ctypes

            ctypes.WinDLL(str(mpv_dll))
        except OSError as exc:
            summary, details = _describe_mpv_loader_error(mpv_dir, mpv_dll, exc)
            _set_mpv_startup_diagnostic("MPV DLL dependency", summary, exc, details=details)
            raise RuntimeError(
                f"{summary} ({details})"
            ) from exc
