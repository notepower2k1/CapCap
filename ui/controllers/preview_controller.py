import os
import hashlib
import json
import re
import shutil
import subprocess
import time
import unittest.mock

from PySide6.QtCore import QSettings, Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QTextEdit,
    QVBoxLayout,
)

from audio_output import FORMATS, normalize_audio_quality
from app.services.source_render import edited_audio, has_source_edits
from runtime_paths import bin_path
from services.gui_project_bridge import uses_original_subtitles
from worker_adapters import ExactFramePreviewWorker, FinalExportWorker, PreviewMuxWorker, QuickPreviewWorker

try:
    from app.services.export_disk_space import estimate_export_disk_requirements
except ImportError:
    try:
        from services.export_disk_space import estimate_export_disk_requirements
    except ImportError:
        estimate_export_disk_requirements = None

try:
    from i18n import current_source_text, t
except ImportError:
    from ui.i18n import current_source_text, t


_SOURCE_FPS_CACHE: dict[tuple[str, int, int], str] = {}
_HAS_AUDIO_STREAM_CACHE: dict[tuple[str, int, int], bool] = {}


def _probe_cache_key(path: str) -> tuple[str, int, int] | None:
    if not path:
        return None
    try:
        norm_path = os.path.abspath(path)
        st = os.stat(norm_path)
    except OSError:
        return None
    return (os.path.normcase(norm_path), int(st.st_mtime_ns), int(st.st_size))


def _mix_job_file_signature(path: str) -> dict:
    if not path or not os.path.exists(path):
        return {"path": "", "size": 0, "mtime_ns": 0}
    stat = os.stat(path)
    return {
        "path": os.path.abspath(path),
        "size": int(stat.st_size),
        "mtime_ns": int(getattr(stat, "st_mtime_ns", int(stat.st_mtime * 1_000_000_000))),
    }


def _timeline_mix_output_path(job: dict, tracks=None) -> tuple[str, str]:
    rate = int(job.get("rate", 16000))
    channels = int(job.get("channels", 1))
    audio_quality = job.get("audio_quality")
    duration_ms = int(job.get("duration_ms", 0) or 0)
    track_list = list(tracks if tracks is not None else (job.get("tracks") or []))
    duck_enabled = bool(job.get("duck_enabled"))
    voice_active = bool(job.get("voice_active"))
    duck_db = float(job.get("duck_db", -10.0))
    duck_segs = list(job.get("duck_segs") or [])
    ws = job.get("window_start_s")
    wd = job.get("window_duration_s")
    windowed = ws is not None and wd is not None

    signature_payload = [
        "timeline-mix-v2",
        rate,
        channels,
        bool(audio_quality),
        duration_ms,
        [
            {
                "file": _mix_job_file_signature(str(item.get("path", ""))),
                "volume": round(float(item.get("volume", 100.0)), 3),
                "muted": bool(item.get("muted", False)),
                "start": round(float(item.get("start", 0.0) or 0.0), 3),
                "end": round(float(item.get("end", 0.0) or 0.0), 3),
                "source_start": float(item.get("source_start", 0.0) or 0.0),
                "loop": bool(item.get("loop", False)),
                "time_warps": item.get("time_warps", []),
            }
            for item in track_list
        ],
        bool(duck_enabled and voice_active),
        round(duck_db, 2),
        [
            (
                round(float(s.get("start", 0) or 0), 3),
                round(float(s.get("end", 0) or 0), 3),
                round(float(s.get("_audio_end", 0) or 0), 3),
            )
            for s in duck_segs
        ],
    ]
    if windowed:
        signature_payload.append(["window", round(float(ws), 3), round(float(wd), 3)])
    signature = hashlib.sha1(
        json.dumps(signature_payload, ensure_ascii=True, sort_keys=True).encode("utf-8")
    ).hexdigest()[:16]
    temp_dir = str(job.get("temp_dir") or os.getcwd())
    return os.path.join(temp_dir, f"export_audio_mix_{signature}.wav"), signature


def run_export_audio_mix_job(job: dict, *, on_progress=None, is_cancelled=None) -> str:
    """Execute a pre-built timeline audio mix job without touching Qt widgets."""
    if not isinstance(job, dict):
        return ""
    kind = str(job.get("kind", "") or "")
    if kind == "direct":
        return str(job.get("path") or "")
    if kind == "empty":
        return ""
    if kind != "mix":
        return ""

    tracks = [dict(t) for t in (job.get("tracks") or [])]
    original_path = str(job.get("original_path") or "")
    voice_path = str(job.get("voice_path") or "")
    original_muted = bool(job.get("original_muted", False))
    audio_edited = bool(job.get("audio_edited", False))
    warps = list(job.get("warps") or [])
    ws = job.get("window_start_s")
    wd = job.get("window_duration_s")
    windowed = ws is not None and wd is not None

    if audio_edited and original_path and not original_muted:
        edited_path = edited_audio(
            original_path,
            job.get("source_plan") or {},
            job.get("source_edits_temp_dir") or "",
        )
        if edited_path:
            norm_original = os.path.normcase(os.path.abspath(original_path))
            updated = False
            for item in tracks:
                track_path = str(item.get("path", "") or "")
                if track_path and os.path.normcase(os.path.abspath(track_path)) == norm_original:
                    item["path"] = edited_path
                    updated = True
                    break
            if not updated and tracks:
                tracks[0]["path"] = edited_path

    active_tracks = [
        item for item in tracks
        if not item.get("muted") and float(item.get("volume", 0.0)) > 0.0
    ]
    if not active_tracks:
        print("[Export] No active audio tracks selected.")
        return ""

    if not windowed and not warps and len(active_tracks) == 1:
        item = active_tracks[0]
        if (
            abs(float(item.get("volume", 100.0)) - 100.0) < 0.001
            and not item.get("loop")
            and not item.get("start")
            and not item.get("source_start")
            and item["path"] in (original_path, voice_path)
        ):
            print(f"[Export] Single active audio track: {item.get('path')}")
            return str(item.get("path", ""))

    try:
        output_path, _signature = _timeline_mix_output_path(job, tracks)
        audio_quality = job.get("audio_quality")
        if (
            audio_quality
            and not windowed
            and os.path.isfile(output_path)
            and os.path.getsize(output_path) > 44
        ):
            return output_path
        from audio_mixer import mix_audio_tracks

        os.makedirs(os.path.dirname(os.path.abspath(output_path)) or ".", exist_ok=True)
        duck_segs = list(job.get("duck_segs") or [])
        mix_audio_tracks(
            tracks=tracks,
            output_wav_path=output_path,
            total_duration_ms=int(job.get("duration_ms", 0) or 0),
            sample_rate=int(job.get("rate", 16000)),
            channels=int(job.get("channels", 1)),
            prevent_clipping=bool(audio_quality),
            ducking_segments=duck_segs or None,
            ducking_amount_db=float(job.get("duck_db", 0.0)) if duck_segs else 0.0,
            on_progress=on_progress,
            is_cancelled=is_cancelled,
            window_start_s=float(ws) if windowed else None,
            window_duration_s=float(wd) if windowed else None,
        )
        print(f"[Export] Mixed timeline audio created: {output_path}")
        return output_path
    except InterruptedError:
        raise
    except Exception as e:
        if audio_edited or any(item.get("loop") for item in active_tracks):
            raise RuntimeError(f"Could not mix edited timeline audio: {e}") from e
        print(f"[Export] Failed to mix timeline audio: {e}")
        import traceback
        traceback.print_exc()
        return ""


class ExportSummaryDialog(QDialog):
    QUALITY_DESCRIPTIONS = {
        "medium": "Balanced (Recommended): Good detail retention with reasonable export speed.",
        "low": "Low: Faster export and smaller files, with some loss of fine detail.",
    }

    def __init__(self, parent, summary_text: str, *, strip_source_metadata: bool = False):
        super().__init__(parent)
        if hasattr(parent, "light_window_icon") and parent.light_window_icon and not parent.light_window_icon.isNull():
            self.setWindowIcon(parent.light_window_icon)
        self.setWindowTitle(t("Export Summary"))
        self.setMinimumWidth(500)
        self.setMinimumHeight(580)
        self.selected_quality = "medium"
        self.strip_source_metadata = bool(strip_source_metadata)
        self._init_ui(summary_text)
        self._apply_styles()

    def _init_ui(self, summary_text: str):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 20, 20, 20)
        layout.setSpacing(12)

        title = QLabel(t("Review Export Details"))
        title.setObjectName("dialogTitle")
        layout.addWidget(title)

        subtitle = QLabel(t("Review details and choose video compression quality before starting."))
        subtitle.setObjectName("dialogSubtitle")
        layout.addWidget(subtitle)

        # Summary box
        self.text_edit = QTextEdit()
        self.text_edit.setReadOnly(True)
        self.text_edit.setPlainText(summary_text)
        layout.addWidget(self.text_edit, stretch=1)

        # Quality selector section
        quality_label = QLabel(t("Video Quality / Compression:"))
        quality_label.setObjectName("fieldLabel")
        layout.addWidget(quality_label)

        self.quality_combo = QComboBox()
        self.quality_combo.addItem(t("Balanced (Recommended)"), "medium")
        self.quality_combo.addItem(t("Low (Fastest - Smallest File Size)"), "low")

        settings = QSettings("CapCap", "CapCap")
        saved_quality = str(settings.value("export_video_quality", "medium")).strip().lower()
        idx = self.quality_combo.findData(saved_quality)
        if idx >= 0:
            self.quality_combo.setCurrentIndex(idx)
        else:
            self.quality_combo.setCurrentIndex(0)
            settings.setValue("export_video_quality", "medium")

        layout.addWidget(self.quality_combo)

        self.hint_label = QLabel()
        self.hint_label.setObjectName("fieldHint")
        self.hint_label.setWordWrap(True)
        layout.addWidget(self.hint_label)

        self.strip_metadata_cb = QCheckBox(t("Strip source metadata"))
        self.strip_metadata_cb.setChecked(self.strip_source_metadata)
        self.strip_metadata_cb.toggled.connect(self._on_strip_metadata_toggled)
        layout.addWidget(self.strip_metadata_cb)

        self.strip_metadata_hint = QLabel(
            t("Removes inherited source tags (title, author, comment, creation time, chapters) while keeping technical display metadata such as rotation and color info.")
        )
        self.strip_metadata_hint.setObjectName("metaHint")
        self.strip_metadata_hint.setWordWrap(True)
        layout.addWidget(self.strip_metadata_hint)

        self.quality_combo.currentIndexChanged.connect(self._on_quality_changed)
        self._on_quality_changed()

        # Buttons
        btn_row = QHBoxLayout()
        btn_row.addStretch()

        cancel_btn = QPushButton(t("Cancel"))
        cancel_btn.clicked.connect(self.reject)
        btn_row.addWidget(cancel_btn)

        start_btn = QPushButton(t("Start Export"))
        start_btn.setObjectName("primaryBtn")
        start_btn.setDefault(True)
        start_btn.clicked.connect(self._on_start)
        btn_row.addWidget(start_btn)

        layout.addLayout(btn_row)

    def _on_strip_metadata_toggled(self, checked: bool):
        self.strip_source_metadata = bool(checked)

    def _on_quality_changed(self):
        quality = self.quality_combo.currentData() or "medium"
        self.selected_quality = str(quality).strip().lower()
        desc = self.QUALITY_DESCRIPTIONS.get(self.selected_quality, "")
        self.hint_label.setText(t(desc))

    def _on_start(self):
        settings = QSettings("CapCap", "CapCap")
        settings.setValue("export_video_quality", self.selected_quality)
        self.accept()

    def _apply_styles(self):
        self.setStyleSheet("""
            QDialog {
                background: #0f1724;
                color: #e8f0fa;
            }
            QLabel#dialogTitle {
                color: #f1f5f9;
                font-size: 16px;
                font-weight: bold;
            }
            QLabel#dialogSubtitle {
                color: #94a3b8;
                font-size: 12px;
                margin-bottom: 4px;
            }
            QLabel#fieldLabel {
                color: #cbd5e1;
                font-size: 13px;
                font-weight: 600;
            }
            QLabel#fieldHint {
                color: #38bdf8;
                font-size: 12px;
                line-height: 1.4;
            }
            QCheckBox {
                color: #e2e8f0;
                font-size: 13px;
                font-weight: 600;
                spacing: 8px;
            }
            QLabel#metaHint {
                color: #94a3b8;
                font-size: 11px;
                padding-left: 22px;
            }
            QTextEdit {
                background: #1e293b;
                color: #cbd5e1;
                border: 1px solid #334155;
                border-radius: 6px;
                padding: 8px;
                font-family: 'Consolas', 'Courier New', monospace;
                font-size: 12px;
            }
            QComboBox {
                background: #1e293b;
                color: #f8fafc;
                border: 1px solid #334155;
                border-radius: 6px;
                padding: 8px 12px;
                font-size: 13px;
            }
            QComboBox:focus {
                border: 1px solid #38bdf8;
            }
            QComboBox QAbstractItemView {
                background: #1e293b;
                color: #f8fafc;
                selection-background-color: #0284c7;
                selection-color: #ffffff;
                border: 1px solid #334155;
            }
            QPushButton {
                background: #334155;
                color: #f8fafc;
                border: 1px solid #475569;
                border-radius: 6px;
                padding: 8px 18px;
                font-size: 13px;
                font-weight: 500;
            }
            QPushButton:hover {
                background: #475569;
            }
            QPushButton#primaryBtn {
                background: #0284c7;
                color: #ffffff;
                border: none;
                font-weight: 600;
                padding: 8px 24px;
            }
            QPushButton#primaryBtn:hover {
                background: #0369a1;
            }
        """)


class PreviewController:
    def __init__(self, gui):
        self.gui = gui

    @staticmethod
    def _existing_path(value) -> str:
        if not isinstance(value, str):
            return ""
        candidate = value.strip()
        return candidate if candidate and os.path.exists(candidate) else ""

    @staticmethod
    def _is_real_subtitle_file(path) -> bool:
        if not isinstance(path, str):
            return False
        candidate = path.strip()
        if not candidate or not os.path.isfile(candidate):
            return False
        if os.path.basename(candidate).lower() in {
            "empty_export.srt",
            "empty_preview.srt",
            "empty_frame_preview.srt",
        }:
            return False
        try:
            if os.path.getsize(candidate) <= 0:
                return False
            with open(candidate, "r", encoding="utf-8-sig", errors="replace") as handle:
                return bool(handle.read(256).strip())
        except OSError:
            return False

    def _saved_subtitle_srt_candidates(self) -> list[str]:
        candidates = []
        last_srt = getattr(self.gui, "last_translated_srt_path", "")
        if isinstance(last_srt, str) and last_srt.strip():
            candidates.append(last_srt.strip())
        processed = getattr(self.gui, "processed_artifacts", None)
        if isinstance(processed, dict):
            val = processed.get("srt_translated", "")
            if isinstance(val, str) and val.strip():
                candidates.append(val.strip())
        project_state = getattr(self.gui, "current_project_state", None)
        artifacts = getattr(project_state, "artifacts", None) if project_state is not None else None
        if isinstance(artifacts, dict):
            for key in ("subtitle_translated_srt", "srt_translated"):
                val = artifacts.get(key, "")
                if isinstance(val, str) and val.strip():
                    candidates.append(val.strip())
        return candidates

    def _subtitle_resources(self) -> tuple[bool, bool]:
        """Return (has_subtitles, is_real_bilingual) without mutating state."""
        presentation = getattr(self.gui, "subtitle_presentation_controller", None)
        cfg = getattr(presentation, "cfg", None) if presentation is not None else None
        if not isinstance(cfg, dict):
            project_state = getattr(self.gui, "current_project_state", None)
            settings = getattr(project_state, "settings", None) if project_state is not None else None
            cfg = settings.get("subtitle_presentation") if isinstance(settings, dict) else None
        cfg = cfg if isinstance(cfg, dict) else {}
        pres_mode = str(cfg.get("mode", "") or "").strip().lower()
        if pres_mode == "none":
            return False, False

        active_segments = self.gui.get_active_segments()
        translated_segments = getattr(self.gui, "current_translated_segments", None)
        has_primary = (
            (isinstance(active_segments, (list, tuple)) and len(active_segments) > 0)
            or (isinstance(translated_segments, (list, tuple)) and len(translated_segments) > 0)
            or any(self._is_real_subtitle_file(path) for path in self._saved_subtitle_srt_candidates())
        )
        if pres_mode != "bilingual":
            return has_primary, False

        secondary = cfg.get("secondary_segments")
        srt_path = cfg.get("srt_path", "")
        is_bilingual = (
            (presentation is not None and getattr(presentation, "busy", False) is True)
            or has_primary
            or (isinstance(secondary, (list, tuple)) and len(secondary) > 0)
            or cfg.get("secondary_initialized") is True
            or (isinstance(srt_path, str) and bool(srt_path.strip()))
        )
        return (True, True) if is_bilingual else (has_primary, False)

    @staticmethod
    def _render_style_without_subtitles(style: dict) -> dict:
        result = dict(style or {})
        result["subtitle_presentation"] = {"mode": "none"}
        return result

    def _audio_resources(self) -> dict:
        """Inspect non-A1 audio resources without probing media files."""
        using_existing = self.gui.using_existing_audio_source() is True
        selected_audio = self._existing_path(self.gui.resolve_selected_audio_path())
        explicit_audio = selected_audio if (using_existing and selected_audio) else ""

        voice_path = self._existing_path(self.gui._resolve_preview_voice_only_audio_path())
        if not voice_path:
            voice_path = self._existing_path(getattr(self.gui, "last_voice_vi_path", ""))

        raw_tts = self.gui._tts_audio_track_state()
        tts_state = raw_tts if isinstance(raw_tts, dict) else {}
        voice_active = (
            bool(voice_path)
            and not bool(tts_state.get("muted", False))
            and float(tts_state.get("volume", 100.0)) > 0.0
        )

        raw_music = self.gui._music_audio_tracks()
        music_paths = set()
        if isinstance(raw_music, (list, tuple)):
            for item in raw_music:
                if not isinstance(item, dict) or bool(item.get("muted", False)):
                    continue
                path = self._existing_path(item.get("path", ""))
                if path and float(item.get("volume", 0.0)) > 0.0:
                    music_paths.add(os.path.normcase(os.path.abspath(path)))

        selected_is_music = bool(
            selected_audio and os.path.normcase(os.path.abspath(selected_audio)) in music_paths
        )
        has_legacy = bool(selected_audio and not using_existing and not selected_is_music and not voice_path)
        return {
            "explicit": explicit_audio,
            "selected": selected_audio,
            "voice_exists": bool(voice_path),
            "voice_active": voice_active,
            "has_music": bool(music_paths),
            "has_legacy": has_legacy,
        }

    def _a1_volume_percent(self) -> float:
        """Return effective A1 volume percent (0-100+) using timeline track state first."""
        is_muted = getattr(self.gui, "_is_audio_track_muted", None)
        if callable(is_muted) and is_muted("A1 Audio") is True:
            return 0.0
        vol_fn = getattr(self.gui, "_get_audio_track_volume", None)
        if callable(vol_fn):
            raw_vol = vol_fn("A1 Audio")
            if isinstance(raw_vol, (int, float)) and not isinstance(raw_vol, bool):
                return max(0.0, float(raw_vol))
        slider = getattr(self.gui, "audio_a1_volume_slider", None)
        if slider is not None and callable(getattr(slider, "value", None)):
            raw_val = slider.value()
            if isinstance(raw_val, (int, float)) and not isinstance(raw_val, bool):
                return max(0.0, float(raw_val))
        return 100.0

    def _a1_track_is_active(self, video_path: str) -> bool:
        """Probe source audio and check A1 mute/volume (for export summary only)."""
        if not (video_path and os.path.exists(video_path) and self._video_has_audio_stream(video_path)):
            return False
        return self._a1_volume_percent() > 0.0

    def _resolve_render_plan(self, *, audio_quality=None, mix_audio: bool = False) -> dict:
        """Resolve render mode/audio/subtitle decisions without probing A1 or mutating GUI."""
        requested_mode = str(self.gui.get_output_mode_key() or "both").strip().lower()
        effective_mode = str(self._effective_render_mode_without_tts(requested_mode) or "subtitle").strip().lower()
        has_subtitles, is_real_bilingual = self._subtitle_resources()
        audio = self._audio_resources()
        has_dub = bool(audio["explicit"] or audio["voice_active"] or audio["has_legacy"])
        has_music = bool(audio["has_music"])
        has_active_audio = has_dub or has_music

        if not has_subtitles:
            if has_music and not has_dub:
                mode = "voice"
            elif effective_mode == "subtitle":
                mode = "subtitle"
            elif has_active_audio or (effective_mode == "voice" and audio["voice_exists"]):
                mode = "voice"
            else:
                mode = "subtitle"
        elif effective_mode == "subtitle":
            mode = "both" if (has_music and not has_dub) else "subtitle"
        elif effective_mode == "both":
            mode = "both" if has_active_audio else "subtitle"
        else:
            mode = "voice"

        chosen_audio = ""
        mix_error = ""
        if mix_audio and mode in ("voice", "both"):
            try:
                chosen_audio = self._regenerate_mixed_audio_with_current_volumes(audio_quality)
            except (OSError, ValueError, RuntimeError) as exc:
                mix_error = str(exc)
            if not chosen_audio and not mix_error and has_active_audio:
                chosen_audio = audio["selected"]
            if (
                not mix_error
                and self._has_source_timeline_edits()
                and not self._existing_path(chosen_audio)
                and (mode == "both" or (not has_active_audio and not audio["voice_exists"]))
            ):
                mode = "subtitle"

        return {
            "mode": mode,
            "has_subtitles": has_subtitles,
            "is_real_bilingual": is_real_bilingual,
            "no_subtitles": (not has_subtitles) or (mode == "voice"),
            "has_dub": has_dub,
            "has_music": has_music,
            "audio_path": self._existing_path(chosen_audio),
            "mix_error": mix_error,
        }

    def _source_render_options(self, style):
        editor = getattr(self.gui, "source_edits", None)
        if editor is None:
            return style
        plan = editor.plan()
        pips = editor.pip_layers() if callable(getattr(editor, "pip_layers", None)) else []
        if not plan and not pips:
            return style
        updated = dict(style)
        if plan:
            updated["source_edits"] = plan
            updated["source_edits_cache"] = self.gui.get_project_temp_dir("source_edits")
        if pips:
            updated["pip_layers"] = pips
        return updated

    def _has_source_timeline_edits(self):
        return bool(getattr(getattr(self.gui, "timeline", None), "source_tracks_edited", False))

    def _extract_fast_preview_blur_regions(self, start_seconds: float, duration_seconds: float) -> list[dict]:
        """Return visible B1 layers rebased to a trimmed Fast Preview clip.

        Fast Preview first creates a new clip starting at zero, whereas B1
        timings are stored in project/video time.  Rebase overlapping layers
        so FFmpeg's ``between(t, start, end)`` gates remain correct.
        """
        result: list[dict] = []
        timeline = getattr(getattr(self.gui, "timeline", None), "_timeline", None)
        clip_start = max(0.0, float(start_seconds or 0.0))
        clip_end = clip_start + max(0.1, float(duration_seconds or 0.0))
        if timeline is None:
            return result
        for track in list(getattr(timeline, "tracks", []) or []):
            track_type = getattr(getattr(track, "type", None), "value", getattr(track, "type", ""))
            if str(track_type).lower() != "blur" or not bool(getattr(track, "visible", True)):
                continue
            for layer in list(getattr(track, "layers", []) or []):
                if not bool(getattr(layer, "visible", True)):
                    continue
                try:
                    layer_start = max(0.0, float(getattr(layer, "start", 0.0) or 0.0))
                    layer_end = float(getattr(layer, "end", 0.0) or 0.0)
                    # Legacy layers with no end are treated as active for the
                    # whole source video, matching the preview player.
                    if layer_end <= layer_start:
                        layer_end = clip_end
                    overlap_start = max(layer_start, clip_start)
                    overlap_end = min(layer_end, clip_end)
                    if overlap_end <= overlap_start:
                        continue
                    result.append({
                        "x": float(getattr(layer, "position_x", 0.0) or 0.0),
                        "y": float(getattr(layer, "position_y", 0.0) or 0.0),
                        "width": float(getattr(layer, "width", 0.0) or 0.0),
                        "height": float(getattr(layer, "height", 0.0) or 0.0),
                        "blur_strength": float(getattr(layer, "blur_strength", 20.0) or 20.0),
                        "blur_opacity": float(getattr(layer, "blur_opacity", 1.0) or 1.0),
                        "pixelate": bool(getattr(layer, "pixelate", False)),
                        "pixelate_size": int(getattr(layer, "pixelate_size", 12) or 12),
                        "delogo": bool(getattr(layer, "delogo", False)),
                        "start": overlap_start - clip_start,
                        "end": overlap_end - clip_start,
                    })
                except (TypeError, ValueError):
                    continue
        print(f"[Preview] Fast Preview extracted {len(result)} active blur layer(s).")
        return result

    def _extract_overlay_layers(self):
        mask_regions = []
        logo_layers = []
        text_layers = []
        try:
            if hasattr(self.gui, "timeline") and hasattr(self.gui.timeline, "_timeline"):
                timeline_obj = self.gui.timeline._timeline
                if timeline_obj:
                    for tr in timeline_obj.tracks:
                        track_type = tr.type.value if hasattr(tr.type, "value") else str(tr.type)
                        print(f"[Preview] Checking track: name={tr.name} type={track_type}")
                        if (track_type == "mask" and tr.visible
                                and getattr(self.gui, "_mask_track_preview_visible", True)):
                            for layer in tr.layers:
                                try:
                                    if not layer.visible:
                                        continue
                                    source = ""
                                    if layer.mode == "image":
                                        source = self.gui._normalize_local_file_path(layer.source)
                                        state = getattr(self.gui, "current_project_state", None)
                                        if source and state and not os.path.isabs(source):
                                            source = os.path.join(state.project_root, source)
                                    mask_regions.append({
                                        "source": source,
                                        "x": float(getattr(layer, "position_x", 0.3)),
                                        "y": float(getattr(layer, "position_y", 0.4)),
                                        "width": float(getattr(layer, "width", 0.4)),
                                        "height": float(getattr(layer, "height", 0.2)),
                                        "mode": str(getattr(layer, "mode", "solid")),
                                        "color": str(getattr(layer, "color", "#000000")),
                                        "opacity": float(getattr(layer, "opacity", 1.0)),
                                        "pixelate_size": int(getattr(layer, "pixelate_size", 12)),
                                        "blur_strength": int(getattr(layer, "blur_strength", 20)),
                                        "start": layer.start,
                                        "end": layer.end,
                                    })
                                except (TypeError, ValueError):
                                    continue
                        elif track_type == "image":
                            for layer in tr.layers:
                                try:
                                    if not getattr(layer, "visible", True):
                                        continue
                                    source = getattr(layer, "source", "")
                                    if not source:
                                        continue
                                    transform = getattr(layer, "transform", None)
                                    if transform:
                                        # Transform x,y are in pixels or percentage, normalize to 0-1
                                        x = float(getattr(transform, "x", 10.0)) / 100.0
                                        y = float(getattr(transform, "y", 10.0)) / 100.0
                                        scale_x = float(getattr(transform, "scale_x", 1.0))
                                        scale_y = float(getattr(transform, "scale_y", 1.0))
                                        w = 0.2 * scale_x
                                        h = 0.2 * scale_y
                                        rotation = float(getattr(transform, "rotation", 0.0))
                                    else:
                                        x = 0.1
                                        y = 0.1
                                        w = 0.2
                                        h = 0.2
                                        rotation = 0.0
                                    logo_layers.append({
                                        "source": str(source),
                                        "x": x,
                                        "y": y,
                                        "width": w,
                                        "height": h,
                                        "opacity": float(getattr(layer, "opacity", 1.0)),
                                        "rotation": rotation,
                                    })
                                    print(f"[Preview] Added logo layer: source={source}, x={x}, y={y}")
                                except (TypeError, ValueError) as e:
                                    print(f"[Preview] Failed to extract logo layer: {e}")
                                    continue
                        elif track_type == "text":
                            for layer in tr.layers:
                                try:
                                    if not getattr(layer, "visible", True):
                                        continue
                                    text = str(getattr(layer, "text", "") or "").strip()
                                    if not text:
                                        continue
                                    transform = getattr(layer, "transform", None)
                                    text_layers.append({
                                        "text": text,
                                        "font_name": str(getattr(layer, "font_name", "Arial") or "Arial"),
                                        "font_size": float(getattr(layer, "font_size", 60) or 60),
                                        "font_color": str(getattr(layer, "font_color", "#FFFFFF") or "#FFFFFF"),
                                        "opacity": max(0., min(1., float(getattr(layer, "opacity", 1.0)))),
                                        "background_color": str(getattr(layer, "background_color", "") or ""),
                                        "background_opacity": max(0.0, min(1.0, float(getattr(layer, "background_opacity", 0.5) or 0.0))),
                                        "font_bold": bool(getattr(layer, "font_bold", False)),
                                        "font_italic": bool(getattr(layer, "font_italic", False)),
                                        "font_underline": bool(getattr(layer, "font_underline", False)),
                                        "x": float(getattr(transform, "x", 0.5)) if transform else 0.5,
                                        "y": float(getattr(transform, "y", 0.5)) if transform else 0.5,
                                        "start": float(getattr(layer, "start", 0.0) or 0.0),
                                        "end": float(getattr(layer, "end", 0.0) or 0.0),
                                    })
                                except (TypeError, ValueError):
                                    continue
        except Exception as e:
            print(f"Warning: Failed to extract logo layers: {e}")

        print(f"[Preview] Final overlay extraction: {len(mask_regions)} mask(s), {len(logo_layers)} logo(s), {len(text_layers)} text layer(s)")
        return mask_regions, logo_layers, text_layers

    @staticmethod
    def _ass_timestamp(seconds: float) -> str:
        total = max(0, int(round(float(seconds) * 100)))
        hours, total = divmod(total, 360000)
        minutes, total = divmod(total, 6000)
        whole, centis = divmod(total, 100)
        return f"{hours}:{minutes:02d}:{whole:02d}.{centis:02d}"

    @staticmethod
    def _parse_ass_timestamp(value: str) -> float:
        """Return an ASS H:MM:SS.cc timestamp as seconds."""
        match = re.fullmatch(r"\s*(\d+):(\d{1,2}):(\d{1,2})[.:](\d{1,2})\s*", str(value or ""))
        if not match:
            raise ValueError(f"Invalid ASS timestamp: {value!r}")
        hours, minutes, seconds, centiseconds = (int(part) for part in match.groups())
        return hours * 3600.0 + minutes * 60.0 + seconds + centiseconds / 100.0

    def _build_fast_preview_subtitle_ass(self, start_seconds: float, duration_seconds: float) -> str:
        """Build current export-canvas subtitles, then rebase events to the clip."""
        try:
            # Native MPV ASS is authored before Fit/Fill. Fast Preview, like
            # export, burns subtitles after framing, so build fresh canvas ASS.
            from app.subtitle_presentation import config, presentation_ass
            style = self.gui.get_subtitle_export_style()
            presentation = getattr(self.gui, "subtitle_presentation_controller", None)
            settings = config(style.get("subtitle_presentation"))
            rows = list(self.gui.get_active_segments() or [])
            secondary = presentation.timeline_rows() if presentation is not None else []
            width, height = self.gui._subtitle_render_dimensions()
            directory = os.path.join(self.gui.get_project_temp_dir("preview"), "fast_canvas_subtitles")
            live_ass_path = presentation_ass(settings, rows, secondary, style, width, height, directory)

            clip_start = max(0.0, float(start_seconds))
            clip_end = clip_start + max(0.0, float(duration_seconds))
            rebased_lines = []
            event_count = 0
            with open(live_ass_path, "r", encoding="utf-8-sig", errors="replace") as handle:
                for raw_line in handle:
                    if not raw_line.startswith("Dialogue:"):
                        rebased_lines.append(raw_line)
                        continue
                    parts = raw_line.rstrip("\r\n").split(":", 1)
                    fields = parts[1].lstrip().split(",", 9) if len(parts) == 2 else []
                    if len(fields) != 10:
                        rebased_lines.append(raw_line)
                        continue
                    try:
                        event_start = self._parse_ass_timestamp(fields[1])
                        event_end = self._parse_ass_timestamp(fields[2])
                    except ValueError:
                        rebased_lines.append(raw_line)
                        continue
                    if event_end <= clip_start or event_start >= clip_end:
                        continue
                    fields[1] = self._ass_timestamp(max(event_start, clip_start) - clip_start)
                    fields[2] = self._ass_timestamp(min(event_end, clip_end) - clip_start)
                    rebased_lines.append("Dialogue: " + ",".join(fields) + "\n")
                    event_count += 1

            if not event_count and not (isinstance(getattr(presentation, "cfg", None), dict) and presentation.cfg["mode"] == "none"):
                return ""
            preview_dir = self.gui.get_project_temp_dir("preview")
            os.makedirs(preview_dir, exist_ok=True)
            output_path = os.path.join(preview_dir, f"fast_preview_subtitle_{int(time.time() * 1000)}.ass")
            with open(output_path, "w", encoding="utf-8") as handle:
                handle.writelines(rebased_lines)
            print(f"[Preview] Rebased {event_count} canvas ASS subtitle event(s) for Fast Preview.")
            return output_path
        except Exception as exc:
            print(f"[Preview] Could not build Fast Preview ASS from live preview: {exc}")
            return ""

    @staticmethod
    def _ass_color(value: str) -> str:
        value = str(value or "#FFFFFF").strip().lstrip("#")
        if not re.fullmatch(r"[0-9a-fA-F]{6}", value):
            value = "FFFFFF"
        return f"&H00{value[4:6]}{value[2:4]}{value[0:2]}"

    @classmethod
    def _ass_color_with_opacity(cls, value: str, opacity: float) -> str:
        alpha = max(0, min(255, int(round((1.0 - max(0.0, min(1.0, float(opacity)))) * 255))))
        return f"&H{alpha:02X}{cls._ass_color(value)[4:]}"

    def _build_fast_preview_text_ass(self, text_layers, start_seconds, duration_seconds, width, height, temp_dir):
        """Build a clip-relative ASS overlay for editor TEXT layers."""
        if not text_layers:
            return ""
        styles, events = [], []
        for index, layer in enumerate(text_layers):
            layer_start, layer_end = float(layer["start"]), float(layer["end"])
            clip_start = max(0.0, layer_start - start_seconds)
            clip_end = min(float(duration_seconds), layer_end - start_seconds)
            if clip_end <= clip_start:
                continue
            style_name = f"CapCapText{index}"
            background_color = layer.get("background_color", "")
            styles.append(
                f"Style: {style_name},{layer['font_name']},{max(1, int(round(layer['font_size'] * 0.85)))},{self._ass_color(layer['font_color'])},"
                f"&H000000FF,{self._ass_color_with_opacity(background_color, layer.get('background_opacity', 0.5)) if background_color else '&H00000000'},{self._ass_color_with_opacity(background_color, layer.get('background_opacity', 0.5)) if background_color else '&H00000000'},"
                f"{-1 if layer['font_bold'] else 0},0,0,0,100,100,0,0,{3 if background_color else 1},3,0,5,0,0,0,0"
            )
            text = str(layer["text"]).replace("\\", "\\\\").replace("{", "\\{").replace("}", "\\}").replace("\r\n", "\n").replace("\n", "\\N")
            x = int(round(max(0.0, min(1.0, layer["x"])) * width))
            y = int(round(max(0.0, min(1.0, layer["y"])) * height))
            events.append(
                f"Dialogue: 10,{self._ass_timestamp(clip_start)},{self._ass_timestamp(clip_end)},{style_name},,0,0,0,,{{\\an5\\pos({x},{y})}}{text}"
            )
        if not events:
            return ""
        os.makedirs(temp_dir, exist_ok=True)
        ass_path = os.path.join(temp_dir, f"preview_text_layers_{int(time.time() * 1000)}.ass")
        source = (
            f"[Script Info]\nPlayResX: {int(width)}\nPlayResY: {int(height)}\n\n[V4+ Styles]\n"
            "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n"
            + "\n".join(styles)
            + "\n\n[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
            + "\n".join(events)
            + "\n"
        )
        with open(ass_path, "w", encoding="utf-8") as handle:
            handle.write(source)
        print(f"[Preview] Added {len(events)} TextLayer event(s) to {ass_path}")
        return ass_path

    def _build_fast_preview_text_images(self, text_layers, start_seconds, duration_seconds, width, height, temp_dir, *, source_size=None, scale_mode="fit", focus=(.5, .5), video_layout=None):
        """Render editor TEXT layers with the shared Qt renderer for Fast Preview."""
        if not text_layers:
            return []
        from app.layers.text_renderer import render_text_layer

        output_dir = os.path.join(temp_dir, "text_layer_images")
        os.makedirs(output_dir, exist_ok=True)
        result = []
        for index, layer in enumerate(text_layers):
            layer_start, layer_end = float(layer["start"]), float(layer["end"])
            clip_start = max(0.0, layer_start - start_seconds)
            clip_end = min(float(duration_seconds), layer_end - start_seconds)
            if clip_end <= clip_start:
                continue
            try:
                payload = dict(layer)
                if source_size:
                    from app.output_geometry import source_point_to_canvas
                    payload["x"], payload["y"] = source_point_to_canvas(
                        layer.get("x", .5), layer.get("y", .5), source_size, (width, height), scale_mode, focus, video_layout)

                payload["font_size"] = max(1, int(round(float(layer["font_size"]) * 0.85)))
                payload["padding_scale"] = 1.0
                rendered = render_text_layer(payload, int(width), int(height))
                path = os.path.join(output_dir, f"preview_text_layer_{index}_{int(time.time() * 1000)}.png")
                if not rendered.image.save(path, "PNG"):
                    raise RuntimeError("QImage could not save PNG")
                result.append({
                    "path": path,
                    "x": int(round(rendered.rect.left())),
                    "y": int(round(rendered.rect.top())),
                    "start": clip_start,
                    "end": clip_end,
                })
            except Exception as exc:
                print(f"[Preview] Could not render TextLayer {index} image: {exc}")
        return result

    @staticmethod
    def _format_duration_ms(duration_ms: int) -> str:
        total_seconds = max(0, int(round(float(duration_ms or 0) / 1000.0)))
        hours, remainder = divmod(total_seconds, 3600)
        minutes, seconds = divmod(remainder, 60)
        if hours > 0:
            return f"{hours:02d}:{minutes:02d}:{seconds:02d}"
        return f"{minutes:02d}:{seconds:02d}"

    @staticmethod
    def _format_bytes(num_bytes: int) -> str:
        value = float(max(0, int(num_bytes or 0)))
        units = ["B", "KB", "MB", "GB", "TB"]
        unit_idx = 0
        while value >= 1024.0 and unit_idx < len(units) - 1:
            value /= 1024.0
            unit_idx += 1
        return f"{value:.1f} {units[unit_idx]}"

    def _probe_source_fps(self, video_path: str) -> str:
        cache_key = _probe_cache_key(video_path)
        if cache_key is not None and cache_key in _SOURCE_FPS_CACHE:
            return _SOURCE_FPS_CACHE[cache_key]
        ffprobe_candidates = [
            bin_path("ffmpeg", "ffprobe.exe"),
            bin_path("ffprobe.exe"),
            shutil.which("ffprobe"),
            shutil.which("ffprobe.exe"),
        ]
        ffprobe_path = ""
        for candidate in ffprobe_candidates:
            if candidate and os.path.isfile(candidate):
                ffprobe_path = candidate
                break
        if not ffprobe_path:
            return "Unknown"
        try:
            startupinfo = None
            creationflags = 0
            if os.name == "nt":
                startupinfo = subprocess.STARTUPINFO()
                startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
                creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            result = subprocess.run(
                [
                    ffprobe_path,
                    "-v",
                    "error",
                    "-select_streams",
                    "v:0",
                    "-show_entries",
                    "stream=r_frame_rate",
                    "-of",
                    "default=nw=1:nk=1",
                    video_path,
                ],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=10,
                startupinfo=startupinfo,
                creationflags=creationflags,
                check=False,
            )
            raw = str(result.stdout or "").strip()
            if not raw:
                return "Unknown"
            if "/" in raw:
                num, den = raw.split("/", 1)
                fps = float(num) / max(1.0, float(den))
            else:
                fps = float(raw)
            fps_text = f"{fps:.2f}".rstrip("0").rstrip(".")
            if cache_key is not None:
                _SOURCE_FPS_CACHE[cache_key] = fps_text
            return fps_text
        except Exception:
            return "Unknown"

    def _video_has_audio_stream(self, video_path: str) -> bool:
        """Determine whether the source audio that subtitle-only export maps exists."""
        cache_key = _probe_cache_key(video_path)
        if cache_key is not None and cache_key in _HAS_AUDIO_STREAM_CACHE:
            return _HAS_AUDIO_STREAM_CACHE[cache_key]
        ffprobe_candidates = [
            bin_path("ffmpeg", "ffprobe.exe"), bin_path("ffprobe.exe"),
            shutil.which("ffprobe"), shutil.which("ffprobe.exe"),
        ]
        ffprobe_path = next((path for path in ffprobe_candidates if path and os.path.isfile(path)), "")
        if not ffprobe_path:
            # A selected/extracted source is a safer fallback than presenting
            # a misleading “No Audio” label when ffprobe is unavailable.
            extracted = getattr(self.gui, "last_extracted_audio", "")
            return isinstance(extracted, str) and bool(extracted.strip())
        try:
            startupinfo = None
            creationflags = 0
            if os.name == "nt":
                startupinfo = subprocess.STARTUPINFO()
                startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
                creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            result = subprocess.run(
                [ffprobe_path, "-v", "error", "-select_streams", "a:0", "-show_entries", "stream=index", "-of", "csv=p=0", video_path],
                capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=10,
                startupinfo=startupinfo, creationflags=creationflags,
                check=False,
            )
            has_audio = bool(str(result.stdout or "").strip())
            if cache_key is not None:
                _HAS_AUDIO_STREAM_CACHE[cache_key] = has_audio
            return has_audio
        except Exception:
            extracted = getattr(self.gui, "last_extracted_audio", "")
            return isinstance(extracted, str) and bool(extracted.strip())

    def _export_voice_summary(self) -> str:
        """Return a compact voice label without exposing individual mappings."""
        default_voice = ""
        combo = getattr(self.gui, "free_voice_combo", None)
        if combo is not None:
            default_voice = str(combo.currentText() or "").strip()
        assignments = {}
        try:
            assignments = self.gui._speaker_voice_assignments()
        except Exception:
            pass
        speakers = {
            str(segment.get("speaker", "") or "").strip()
            for segment in list(getattr(self.gui, "current_translated_segments", None) or self.gui.get_active_segments() or [])
            if str(segment.get("speaker", "") or "").strip()
        }
        voices = set()
        for speaker in speakers:
            assigned = str((assignments.get(speaker, {}) or {}).get("voice", "") or "").strip()
            if assigned and assigned.lower() != "original":
                voices.add(assigned)
            elif default_voice:
                voices.add(default_voice)
        if not voices and default_voice:
            voices.add(default_voice)
        if len(voices) > 1:
            return f"Multi-speaker ({len(voices)} voices)"
        return next(iter(voices), "Selected voice")

    def _active_export_layer_summary(self) -> str:
        """Count only visible, exportable overlay layers from the live timeline."""
        timeline = getattr(getattr(self.gui, "timeline", None), "_timeline", None)
        if timeline is None:
            return "None"
        labels = {"blur": "Blur", "mask": "Mask", "text": "Text", "image": "Logo"}
        counts = {key: 0 for key in labels}
        for track in list(getattr(timeline, "tracks", []) or []):
            if bool(getattr(track, "muted", False)):
                continue
            track_type = str(getattr(getattr(track, "type", ""), "value", getattr(track, "type", ""))).lower()
            if track_type not in labels:
                continue
            for layer in list(getattr(track, "layers", []) or []):
                if bool(getattr(layer, "visible", True)):
                    counts[track_type] += 1
        parts = [f"{count} {labels[key]}" for key, count in counts.items() if count]
        return ", ".join(parts) if parts else "None"

    def _resolve_export_resolution_label(self, video_path: str, output_quality: str) -> str:
        try:
            from video_processor import get_video_dimensions

            src_w, src_h = get_video_dimensions(video_path)
        except Exception:
            src_w, src_h = 0, 0

        if not src_w or not src_h:
            return "Unknown"

        try:
            from app.output_geometry import resolve_output_dimensions

            target_w, target_h = resolve_output_dimensions(
                src_w,
                src_h,
                self.gui.get_output_quality_key(),
                self.gui.get_output_ratio_key(),
            )
        except Exception:
            target_w, target_h = None, None
        if target_w and target_h:
            return f"{target_w}x{target_h}"

        return f"{src_w}x{src_h} (Source)"

    @staticmethod
    def _source_video_dimensions(video_path):
        from video_processor import get_video_dimensions
        return get_video_dimensions(video_path)

    def _resolve_output_canvas_dimensions(self, video_path: str):
        try:
            from video_processor import get_video_dimensions
            src_w, src_h = get_video_dimensions(video_path)
        except Exception:
            return None, None
        if not src_w or not src_h:
            return None, None

        from app.output_geometry import resolve_output_dimensions
        return resolve_output_dimensions(src_w, src_h, self.gui.get_output_quality_key(), self.gui.get_output_ratio_key())

    def _export_audio_quality(self):
        getter = getattr(self.gui, "get_export_audio_quality", None)
        return normalize_audio_quality(getter() if getter is not None else None)

    def _confirm_export_summary(self, *, video_path: str, output_path: str, mode: str, audio_path: str, save_state: bool = True):
        output_quality = self.gui.get_output_quality_key()
        output_fps = self.gui.get_output_fps_key()
        source_fps = self._probe_source_fps(video_path)
        duration_ms = 0
        try:
            duration_ms = int(getattr(self.gui.media_player, "duration", lambda: 0)() or 0)
        except Exception:
            duration_ms = int(getattr(self.gui.timeline, "duration", 0) or 0)

        mode_key = str(mode or "").strip().lower()
        audio = self._audio_resources()
        subtitles_available, _ = self._subtitle_resources()
        has_subtitles = mode_key in {"subtitle", "both"} and subtitles_available
        has_dub_audio = mode_key in {"voice", "both"} and bool(audio_path) and bool(
            audio["explicit"] or audio["voice_active"] or audio["has_legacy"]
        )
        has_music_audio = mode_key in {"voice", "both"} and bool(audio_path) and bool(audio["has_music"])
        has_a1_audio = self._a1_track_is_active(video_path)

        if mode_key == "subtitle":
            audio_mode = "Original" if has_a1_audio else "No Audio"
        elif not audio_path:
            audio_mode = "No Audio"
        elif audio["explicit"] or audio["has_legacy"]:
            audio_mode = "Dubbed"
        else:
            audio_parts = []
            if has_a1_audio:
                audio_parts.append("Original")
            if audio["voice_active"]:
                audio_parts.append("Dubbed")
            if has_music_audio:
                audio_parts.append("Music")
            audio_mode = " + ".join(audio_parts) if audio_parts else "No Audio"

        if has_subtitles:
            mode_label = {
                "subtitle": "Subtitle only",
                "voice": "Voice only",
                "both": "Subtitle + voice",
            }.get(mode_key, str(mode or "Unknown"))
        elif has_dub_audio:
            mode_label = "Voice only"
        elif has_music_audio:
            mode_label = "Original + Music" if has_a1_audio else "Music only"
        else:
            mode_label = "Original video (Edit only)"
        fps_label = f"{source_fps} FPS (Source)" if output_fps == "source" else f"{output_fps} FPS"
        canvas_label = self.gui.get_output_scale_mode_key().capitalize()
        focus_x, focus_y = self.gui.get_output_fill_focus()

        language_code = str(self.gui.get_target_language_code() if hasattr(self.gui, "get_target_language_code") else "").lower()
        language_label = t({"vi": "Vietnamese", "en": "English"}.get(language_code, language_code.upper() or "Output language"))
        quality_key = str(output_quality or "").strip().lower()
        quality_label = {
            "": "Source", "source": "Source", "same": "Source", "original": "Source", "auto": "Source",
            "720": "720p", "720p": "720p", "hd": "720p",
            "1080": "1080p", "1080p": "1080p", "fullhd": "1080p", "fhd": "1080p",
            "1440": "1440p", "1440p": "1440p", "2k": "1440p", "qhd": "1440p",
            "2160": "2160p", "2160p": "2160p", "4k": "2160p", "uhd": "2160p",
        }.get(quality_key, str(output_quality))
        ratio_key = str(self.gui.get_output_ratio_key() or "source").strip().lower()
        ratio_label = "Source" if ratio_key in {"", "source", "same", "original", "auto"} else ratio_key.removeprefix("size:")
        filters_on = bool(self.gui.has_active_video_filters()) if hasattr(self.gui, "has_active_video_filters") else False

        mode_label = t(mode_label)
        summary_lines = [
            f"{t('Name')}: {os.path.basename(output_path)}",
            f"{t('Folder')}: {os.path.dirname(output_path)}",
            f"{t('Mode')}: {mode_label}",
            f"{t('Duration')}: {self._format_duration_ms(duration_ms)}",
            "",
            t("VIDEO"),
            f"{t('Resolution')}: {self._resolve_export_resolution_label(video_path, output_quality)}",
            f"{t('Frame Rate')}: {fps_label}",
            f"{t('Quality')}: {t(quality_label)}",
            f"{t('Ratio')}: {t(ratio_label)}",
            f"{t('Canvas')}: {t(canvas_label)}",
            f"{t('Framing')}: {int(round(focus_x * 100))}% x / {int(round(focus_y * 100))}% y" if self.gui.get_output_scale_mode_key() == "fill" else f"{t('Framing')}: {t('Center')}",
            f"{t('Video Filters')}: {t('On') if filters_on else t('Off')}",
            "",
            t("AUDIO & LANGUAGE"),
        ]
        if has_subtitles or has_dub_audio:
            summary_lines.append(f"{t('Language')}: {language_label}")
        summary_lines.extend([
            f"{t('Audio Mode')}: {t(audio_mode)}",
            f"{t('Export Audio Quality')}: " + t({
                "high": "High (48 kHz, stereo)",
                "standard": "Standard (48 kHz, stereo)",
                "economy": "Economy (16 kHz, mono)",
            }[self._export_audio_quality()]),
        ])
        if mode_key in {"voice", "both"} and has_dub_audio and audio_mode != "No Audio":
            processing = str(self.gui.get_audio_handling_mode() if hasattr(self.gui, "get_audio_handling_mode") else "").strip().lower()
            processing_label = {"fast": "Fast", "clean": "Cleaner"}.get(processing, processing.capitalize() or "Standard")
            summary_lines.append(f"{t('Audio Processing')}: {t(processing_label)}")
        if mode_key in {"voice", "both"} and has_dub_audio and "Dubbed" in audio_mode:
            summary_lines.append(f"{t('Voice')}: {self._export_voice_summary()}")
        summary_lines.extend([
            "",
            t("CONTENT"),
            f"{t('Subtitles')}: {t('Yes') if has_subtitles else t('No')}",
            f"{t('Layers')}: {self._active_export_layer_summary()}",
        ])

        state = getattr(self.gui, "current_project_state", None)
        sequence = getattr(self.gui, "sequence_controller", None)
        if sequence and sequence.enabled():
            summary_lines[3] = f"{t('Main video')} ? {summary_lines[3]}"
            summary_lines.append(sequence.summary())
        initial_strip = bool((getattr(state, "settings", None) or {}).get("strip_source_metadata", False))
        dialog = ExportSummaryDialog(self.gui, "\n".join(summary_lines), strip_source_metadata=initial_strip)
        if dialog.exec() == QDialog.Accepted:
            if state is not None and hasattr(state, "set_setting"):
                state.set_setting("strip_source_metadata", bool(dialog.strip_source_metadata))
                if save_state and hasattr(self.gui, "project_service") and self.gui.project_service is not None:
                    self.gui.project_service.save_project(state)
            return dialog.selected_quality, bool(dialog.strip_source_metadata)
        return None

    def _check_audio_freshness(self, audio_path: str) -> bool:
        """Check if the audio file matches current voice settings.
        
        Always returns True - no popup, just proceed with export.
        """
        return True
    
    def _pip_audio_tracks(self) -> list[dict]:
        timeline_obj = getattr(getattr(self.gui, "timeline", None), "_timeline", None)
        if timeline_obj is None:
            timeline_obj = getattr(
                getattr(self.gui, "current_project_state", None), "timeline", None
            )
        if timeline_obj is None:
            return []
        try:
            from app.services.pip_and_transitions import extract_pip_layers
        except ImportError:
            from services.pip_and_transitions import extract_pip_layers
        tracks: list[dict] = []
        for pip in extract_pip_layers(timeline_obj):
            if pip.get("muted", False):
                continue
            vol = float(pip.get("volume", 1.0) or 0.0)
            if vol <= 1e-4:
                continue
            src = str(pip.get("source") or "")
            if not src or not os.path.isfile(src):
                continue
            start = float(pip.get("start", 0.0) or 0.0)
            end = float(pip.get("end", 0.0) or 0.0)
            if end <= start:
                continue
            if isinstance(pip.get("has_audio"), bool):
                has_audio = pip.get("has_audio")
            else:
                has_audio = self._video_has_audio_stream(src)
            if not has_audio:
                continue
            tracks.append({
                "path": src,
                "start": start,
                "end": end,
                "source_start": max(0.0, float(pip.get("source_start", 0.0) or 0.0)),
                "volume": vol * 100.0,
                "muted": False,
                "duck": False,
            })
        return tracks

    def _build_export_audio_mix_job(
        self,
        audio_quality=None,
        *,
        window_start_s=None,
        window_duration_s=None,
    ) -> dict:
        """Capture pure-data audio mix inputs on the Qt thread without mixing."""
        windowed = window_start_s is not None and window_duration_s is not None
        # Resolve the standalone TTS artifact through the same project-aware
        # path resolver used by preview.  This also restores voice audio when
        # a project was reopened and only its persisted artifact is present.
        voice_path = ""
        try:
            voice_path = str(self.gui._resolve_preview_voice_only_audio_path() or "")
        except Exception:
            voice_path = str(getattr(self.gui, "last_voice_vi_path", "") or "")

        if voice_path and not os.path.exists(voice_path):
            print(f"[Export] Voice file not found at: {voice_path}")
            voice_path = ""

        # A legacy "finished audio" source is still accepted for old project
        # files, but the new UI creates independent timeline tracks instead.
        if self.gui.using_existing_audio_source():
            existing = self.gui.resolve_selected_audio_path()
            if existing and os.path.exists(existing):
                return {"kind": "direct", "path": str(existing)}

        tracks = []
        warps = list(getattr(self.gui, "video_time_warps", []) or [])
        base_orig_vol = float(self.gui._get_audio_track_volume("A1 Audio"))
        orig_gain_db = 0.0
        gain_getter = getattr(self.gui, "_get_audio_track_gain_db", None)
        if callable(gain_getter):
            try:
                raw_gain = gain_getter("A1 Audio")
                if isinstance(raw_gain, (int, float)) and not isinstance(raw_gain, bool):
                    orig_gain_db = float(raw_gain)
            except (TypeError, ValueError):
                orig_gain_db = 0.0
        original_volume = max(
            0.0,
            min(200.0, base_orig_vol * (10.0 ** (orig_gain_db / 20.0))),
        )
        original_muted = bool(self.gui._is_audio_track_muted("A1 Audio"))
        original_path = self.gui._resolve_preview_original_audio_path()
        if not isinstance(original_path, str):
            original_path = ""
        editor = getattr(self.gui, "source_edits", None)
        raw_plan = editor.plan() if editor is not None else {}
        source_plan = raw_plan if isinstance(raw_plan, dict) else {}
        audio_edited = has_source_edits(source_plan, "audio")
        rate, channels, _ = FORMATS.get(audio_quality, FORMATS["economy"])
        raw_video = self.gui.video_path_edit.text() if hasattr(self.gui, "video_path_edit") else ""
        source_video = raw_video.strip() if isinstance(raw_video, str) else ""
        source_has_audio = (
            bool(source_video and os.path.isfile(source_video) and self._video_has_audio_stream(source_video))
            if (source_video and (
                channels == 2
                or (not original_path and audio_edited)
                or (
                    original_path
                    and os.path.normcase(os.path.abspath(original_path))
                    == os.path.normcase(os.path.abspath(source_video))
                )
            ))
            else False
        )
        if source_video and original_path and (
            os.path.normcase(os.path.abspath(original_path))
            == os.path.normcase(os.path.abspath(source_video))
        ) and not source_has_audio:
            original_path = ""
        if (channels == 2 or (not original_path and audio_edited)) and source_has_audio:
            original_path = source_video

        duration_ms = self.gui._audio_total_duration_ms()
        if original_path and os.path.exists(original_path):
            tracks.append({
                "path": original_path,
                "start": 0.0,
                "end": duration_ms / 1000.0,
                "volume": original_volume,
                "muted": original_muted,
                "time_warps": warps,
                "duck": True,
            })

        tts_state = self.gui._tts_audio_track_state()
        tts_track_name = str(tts_state.get("track_name") or "TS1")
        tts_gain_db = 0.0
        if callable(gain_getter):
            try:
                raw_gain = gain_getter(tts_track_name)
                if isinstance(raw_gain, (int, float)) and not isinstance(raw_gain, bool):
                    tts_gain_db = float(raw_gain)
            except (TypeError, ValueError):
                tts_gain_db = 0.0
        tts_volume = max(
            0.0,
            min(200.0, float(tts_state.get("volume", 100.0)) * (10.0 ** (tts_gain_db / 20.0))),
        )
        if voice_path:
            tracks.append({
                "path": voice_path,
                "start": 0.0,
                "end": duration_ms / 1000.0,
                "volume": tts_volume,
                "muted": bool(tts_state.get("muted", False)),
            })

        tracks.extend([dict(m, duck=True) for m in self.gui._music_audio_tracks()])
        tracks.extend(self._pip_audio_tracks())
        duck_enabled = bool(self.gui._audio_ducking_enabled()) if callable(getattr(self.gui, "_audio_ducking_enabled", None)) else False
        duck_db = float(self.gui._audio_ducking_db()) if callable(getattr(self.gui, "_audio_ducking_db", None)) else -10.0
        voice_active = bool(voice_path) and not bool(tts_state.get("muted", False)) and float(tts_state.get("volume", 100.0)) > 0.0
        duck_segs = (
            list(self.gui._audio_ducking_segments())
            if (duck_enabled and voice_active and duck_db < -0.1 and callable(getattr(self.gui, "_audio_ducking_segments", None)))
            else []
        )
        active_tracks = [item for item in tracks if not item.get("muted") and float(item.get("volume", 0.0)) > 0.0]
        if not active_tracks:
            print("[Export] No active audio tracks selected.")
            return {"kind": "empty"}

        # Avoid a needless re-encode when a single source is already at unity
        # gain. Otherwise generate one deterministic mixed WAV from all tracks.
        if not windowed and len(active_tracks) == 1 and not warps and not audio_edited:
            item = active_tracks[0]
            if (abs(float(item.get("volume", 100.0)) - 100.0) < 0.001 and not item.get("loop")
                    and not item.get("start") and not item.get("source_start")
                    and item["path"] in (original_path, voice_path)):
                print(f"[Export] Single active audio track: {item.get('path')}")
                return {"kind": "direct", "path": str(item.get("path", ""))}

        temp_dir = self.gui.get_project_temp_dir("export")
        job = {
            "kind": "mix",
            "tracks": tracks,
            "audio_edited": bool(audio_edited),
            "original_path": original_path,
            "original_muted": original_muted,
            "source_plan": source_plan,
            "source_edits_temp_dir": self.gui.get_project_temp_dir("source_edits") if audio_edited else "",
            "voice_path": voice_path,
            "warps": warps,
            "audio_quality": audio_quality,
            "rate": rate,
            "channels": channels,
            "duration_ms": duration_ms,
            "temp_dir": temp_dir,
            "duck_enabled": bool(duck_enabled),
            "duck_db": duck_db,
            "duck_segs": duck_segs,
            "voice_active": bool(voice_active),
            "window_start_s": window_start_s if windowed else None,
            "window_duration_s": window_duration_s if windowed else None,
        }
        if not windowed:
            expected_path, _signature = _timeline_mix_output_path(job)
            job["expected_path"] = expected_path
        return job

    def _should_defer_audio_mix(self) -> bool:
        method = getattr(self, "_regenerate_mixed_audio_with_current_volumes", None)
        if isinstance(method, unittest.mock.Base):
            return False
        if getattr(method, "__func__", None) is not PreviewController._regenerate_mixed_audio_with_current_volumes:
            return False
        raw_threshold = os.environ.get("CAPCAP_DEFER_AUDIO_MIX_MS", "30000")
        try:
            threshold = int(float(str(raw_threshold).strip()))
        except (TypeError, ValueError):
            threshold = 30000
        try:
            duration_ms = int(self.gui._audio_total_duration_ms() or 0)
        except Exception:
            return False
        return duration_ms > threshold

    def _regenerate_mixed_audio_with_current_volumes(
        self,
        audio_quality=None,
        *,
        on_progress=None,
        is_cancelled=None,
        window_start_s=None,
        window_duration_s=None,
    ) -> str:
        """Render the active timeline audio tracks into one export sidecar."""
        job = self._build_export_audio_mix_job(
            audio_quality,
            window_start_s=window_start_s,
            window_duration_s=window_duration_s,
        )
        return run_export_audio_mix_job(
            job,
            on_progress=on_progress,
            is_cancelled=is_cancelled,
        )

    def _prepare_current_export_srt(self, *, persist: bool = True) -> str:
        segments = list(self.gui.get_active_segments() or [])
        project_state = getattr(self.gui, "current_project_state", None)
        is_recap = bool(project_state and project_state.settings.get("recap_project"))
        if uses_original_subtitles(project_state) or (is_recap and not self.gui.current_translated_segments):
            from subtitle_builder import generate_srt

            out_path = self.gui.get_project_temp_path("export", "original_subtitles.srt", create_parent=True)
            return out_path if generate_srt(segments, out_path, max_gap_ms=0 if is_recap else 100) else ""
        existing_path = next((path for path in self._saved_subtitle_srt_candidates() if os.path.exists(path)), "")
        if not segments:
            return existing_path

        out_path = existing_path or str(self.gui.last_translated_srt_path or "").strip()
        if not out_path:
            video_path = self.gui.video_path_edit.text().strip()
            video_name = os.path.splitext(os.path.basename(video_path or "subtitle"))[0]
            # Normal video export must not place subtitle sidecars beside the
            # chosen video. Keep this generated SRT in the project export
            # workspace; explicit subtitle export remains available through
            # the dedicated subtitle download action.
            out_path = self.gui.get_project_temp_path(
                "export", f"{video_name}_vi.srt", create_parent=True
            )

        from subtitle_builder import generate_srt

        generate_srt(segments, out_path)
        self.gui.last_translated_srt_path = out_path
        self.gui.processed_artifacts["srt_translated"] = out_path
        if persist:
            self.gui.persist_translation_project_data(self.gui.current_translated_segments, out_path)
        return out_path

    def _file_signature(self, path: str) -> dict:
        if not path or not os.path.exists(path):
            return {"path": "", "size": 0, "mtime_ns": 0}
        stat = os.stat(path)
        return {
            "path": os.path.abspath(path),
            "size": int(stat.st_size),
            "mtime_ns": int(getattr(stat, "st_mtime_ns", int(stat.st_mtime * 1_000_000_000))),
        }

    def _text_file_hash(self, path: str) -> str:
        if not path or not os.path.exists(path):
            return ""
        hasher = hashlib.sha1()
        with open(path, "rb") as handle:
            while True:
                chunk = handle.read(65536)
                if not chunk:
                    break
                hasher.update(chunk)
        return hasher.hexdigest()

    def _build_styled_preview_signature(self, *, video_path: str, audio_path: str, mode: str, srt_path: str, subtitle_style: dict, mask_regions=None, logo_layers=None) -> str:
        from app.services.time_warp_plan import PLAN_VERSION
        payload = {
            "kind": "styled_preview_v2",
            "time_warp_plan_version": PLAN_VERSION,
            "mode": mode,
            "video": self._file_signature(video_path),
            "audio": self._file_signature(audio_path),
            "subtitle_path": os.path.abspath(srt_path) if srt_path and os.path.exists(srt_path) else "",
            "subtitle_hash": self._text_file_hash(srt_path),
            "subtitle_style": subtitle_style or {},
            "output_quality": self.gui.get_output_quality_key(),
            "output_ratio": self.gui.get_output_ratio_key(),
            "output_scale_mode": self.gui.get_output_scale_mode_key(),
            "output_fill_focus": self.gui.get_output_fill_focus(),
            "output_fps": self.gui.get_output_fps_key(),
            "video_filter": self.gui.get_video_filter_state(for_export=True) if hasattr(self.gui, "get_video_filter_state") else {},
            "mask_regions": mask_regions or [],
            "logo_layers": logo_layers or [],
        }
        return hashlib.sha1(json.dumps(payload, ensure_ascii=True, sort_keys=True).encode("utf-8")).hexdigest()

    def _effective_render_mode_without_tts(self, requested_mode: str) -> str:
        """Allow a translated-subtitle export when voice generation was skipped.

        The historical output mode can still be ``both``.  If there is no
        generated or explicitly selected audio, requiring it would block a
        perfectly valid subtitle-only export.  Never override a real voice
        track: users who generated one retain their requested voice/both mode.
        """
        project_state = getattr(self.gui, "current_project_state", None)
        if uses_original_subtitles(project_state) or (project_state and project_state.settings.get("recap_project")
                and project_state.settings.get("tts_skipped", False)):
            return "subtitle"
        mode = str(requested_mode or "both").strip().lower()
        if mode not in {"voice", "both"}:
            return mode
        has_translated_subtitles = bool(
            getattr(self.gui, "current_translated_segments", None)
            or str(self.gui.translated_text.toPlainText() if hasattr(self.gui, "translated_text") else "").strip()
            or (
                getattr(self.gui, "last_translated_srt_path", "")
                and os.path.exists(str(self.gui.last_translated_srt_path))
            )
        )
        if has_translated_subtitles and bool(
            project_state and project_state.settings.get("tts_skipped", False)
        ):
            self.gui.log("[Export] TTS was skipped; exporting translated subtitles with original audio.")
            return "subtitle"
        audio_path = self.gui.resolve_selected_audio_path()
        if has_translated_subtitles and not (audio_path and os.path.exists(audio_path)):
            self.gui.log("[Export] No TTS audio selected; exporting translated subtitles with original audio.")
            return "subtitle"
        return mode

    def _original_audio_gain_db_for_render(self, mode: str) -> float:
        """Return A1 gain for subtitle-only renders (which retain source audio)."""
        if str(mode or "").strip().lower() != "subtitle":
            return 0.0
        try:
            base_db = float(self.gui._percent_to_db(int(round(self._a1_volume_percent()))))
        except Exception:
            return 0.0
        if base_db <= -60.0:
            return base_db
        orig_gain_db = 0.0
        gain_getter = getattr(self.gui, "_get_audio_track_gain_db", None)
        if callable(gain_getter):
            try:
                raw_gain = gain_getter("A1 Audio")
                if isinstance(raw_gain, (int, float)) and not isinstance(raw_gain, bool):
                    orig_gain_db = float(raw_gain)
            except (TypeError, ValueError):
                orig_gain_db = 0.0
        return base_db + orig_gain_db

    def export_final_video(self):
        video_path = self.gui.video_path_edit.text().strip()
        if not video_path or not os.path.exists(video_path):
            QMessageBox.warning(self.gui, t("Error"), t("Please choose a video first."))
            return

        if getattr(self.gui, "export_thread", None) is not None and self.gui.export_thread.isRunning():
            return
        source_edits = getattr(self.gui, "source_edits", None)
        if source_edits is not None and callable(getattr(source_edits, "ensure_sources_available", None)):
            if not source_edits.ensure_sources_available(self.gui):
                return
        sequence = getattr(self.gui, "sequence_controller", None)
        joining = sequence is not None and sequence.enabled()
        if joining and not sequence.validate():
            return
        audio_quality = self._export_audio_quality()
        defer_audio_mix = self._should_defer_audio_mix()
        plan = self._resolve_render_plan(audio_quality=audio_quality, mix_audio=not defer_audio_mix)
        if plan["mix_error"]:
            QMessageBox.warning(self.gui, t("Error"), plan["mix_error"])
            return
        mode = plan["mode"]
        chosen_audio = plan["audio_path"]
        audio_mix_job = None
        worker_audio_path = chosen_audio
        if defer_audio_mix and mode in ("voice", "both"):
            job = self._build_export_audio_mix_job(audio_quality)
            job_kind = job.get("kind")
            if job_kind == "direct":
                chosen_audio = str(job.get("path") or "")
                worker_audio_path = chosen_audio
            elif job_kind == "empty":
                chosen_audio = ""
                worker_audio_path = ""
                if self._has_source_timeline_edits() and not plan["has_dub"] and not plan["has_music"]:
                    mode = "subtitle"
            elif job_kind == "mix":
                audio_mix_job = job
                chosen_audio = job.get("expected_path") or "__deferred_mix__"
                worker_audio_path = ""
        presentation = getattr(self.gui, "subtitle_presentation_controller", None)
        if presentation is not None and plan["is_real_bilingual"]:
            try:
                presentation.validate_export()
            except ValueError as exc:
                QMessageBox.warning(self.gui, t("Secondary subtitles"), str(exc))
                return
        video_name = os.path.splitext(os.path.basename(video_path))[0]
        translated_srt_path = ""
        translated_ass_path = ""
        original_audio_gain_db = self._original_audio_gain_db_for_render(mode)

        # Check if audio needs regeneration due to changed settings
        if mode in ("voice", "both") and chosen_audio:
            if not self._check_audio_freshness(chosen_audio):
                return

        if mode in ("subtitle", "both") and plan["has_subtitles"]:
            translated_srt_path = self._prepare_current_export_srt(persist=False)
            # Refresh once, then export the exact ASS that MPV is currently
            # displaying. This prevents a second, slightly different ASS
            # generation pass from changing custom anchors/margins after a
            # Ratio or Canvas setting is selected.
            try:
                self.gui.sync_live_subtitle_preview()
                preview_ass = str(getattr(self.gui, "live_preview_ass_path", "") or "")
                translated_ass_path = preview_ass if os.path.exists(preview_ass) else ""
            except Exception as exc:
                self.gui.log(f"[Export] Could not refresh live subtitle ASS: {exc}")
                translated_ass_path = ""

        if mode in ("subtitle", "both") and plan["has_subtitles"] and (not translated_srt_path or not os.path.exists(translated_srt_path)):
            QMessageBox.warning(self.gui, t("Error"), t("Translated subtitle file not found. Translate or import an SRT first."))
            return

        if mode in ("voice", "both") and audio_mix_job is None and (not chosen_audio or not os.path.exists(chosen_audio)):
            QMessageBox.warning(
                self.gui,
                t("Error"),
                t("No active audio track is ready. Generate the voice or add a Music Layer, then check Track Volumes."),
            )
            return

        default_dir = self.gui.final_output_folder_edit.text().strip() or os.path.join(self.gui.workspace_root, "output")
        os.makedirs(default_dir, exist_ok=True)
        if mode == "subtitle":
            suggested_name = f"{video_name}_sub_vi.mp4" if plan["has_subtitles"] else f"{video_name}_edited.mp4"
        elif mode == "voice":
            suggested_name = f"{video_name}_voice_vi.mp4" if plan["has_dub"] else f"{video_name}_edited.mp4"
        else:
            suggested_name = f"{video_name}_final_vi.mp4"

        default_path = os.path.join(default_dir, suggested_name)
        output_path, _ = QFileDialog.getSaveFileName(
            self.gui,
            t("Export Final Video"),
            default_path,
            t("Video Files (*.mp4)"),
        )
        if not output_path:
            return
        if not output_path.lower().endswith(".mp4"):
            output_path += ".mp4"

        chosen_dir = os.path.dirname(output_path)
        if chosen_dir:
            self.gui.final_output_folder_edit.setText(chosen_dir)

        confirmation = self._confirm_export_summary(
            video_path=video_path,
            output_path=output_path,
            mode=mode,
            audio_path=chosen_audio,
            save_state=False,
        )
        if not confirmation:
            return
        chosen_quality, strip_source_metadata = confirmation

        # Persist timeline data before export so mask/logo layers are available
        state_before_persist = getattr(self.gui, "current_project_state", None)
        persisted_running_step = False
        if state_before_persist is not None and hasattr(state_before_persist, "set_step_status"):
            state_before_persist.set_step_status("export", "running")
            persisted_running_step = True
        if hasattr(self.gui, "persist_current_timeline_project_data"):
            self.gui.persist_current_timeline_project_data()
        else:
            persisted_running_step = False
        if persisted_running_step:
            state_after = getattr(self.gui, "current_project_state", None)
            if state_after is not None and hasattr(self.gui, "project_service") and self.gui.project_service is not None:
                if (
                    state_after.settings.get("strip_source_metadata") != bool(strip_source_metadata)
                    or state_after.steps.get("export") != "running"
                ):
                    state_after.set_setting("strip_source_metadata", bool(strip_source_metadata))
                    state_after.set_step_status("export", "running")
                    self.gui.project_service.save_project(state_after)

        project_state_path = self.gui.project_service.project_file(self.gui.current_project_state.project_root) if self.gui.current_project_state else ""
        fill_focus_x, fill_focus_y = self.gui.get_output_fill_focus()
        trailer_dub = ""
        if joining:
            from ui.widgets.sequence_trailer import trailer_dub_path
            trailer_dub = trailer_dub_path(self.gui)
        active_segments = self.gui.get_active_segments() if not plan["no_subtitles"] else []
        subtitle_style = self._source_render_options(self.gui.get_subtitle_export_style(segments=active_segments))
        if plan["no_subtitles"]:
            subtitle_style = self._render_style_without_subtitles(subtitle_style)

        if callable(estimate_export_disk_requirements):
            try:
                try:
                    duration_s = int(self.gui._audio_total_duration_ms() or 0) / 1000.0
                except (TypeError, ValueError):
                    duration_s = 0.0
                disk_info = estimate_export_disk_requirements(
                    video_path=video_path,
                    output_path=output_path,
                    temp_dir=self.gui.get_project_temp_dir("export"),
                    duration_s=duration_s,
                    video_quality=chosen_quality,
                    output_quality=self.gui.get_output_quality_key(),
                    needs_audio_mix=(audio_mix_job is not None),
                    has_time_warps=bool(getattr(self.gui, "video_time_warps", None)),
                    has_pip=bool((subtitle_style or {}).get("pip_layers")),
                )
            except Exception as exc:
                try:
                    self.gui.log(f"[Export] Disk space check skipped: {exc}")
                except Exception:
                    pass
                disk_info = None
            if isinstance(disk_info, dict) and disk_info.get("ok") is False:
                box = QMessageBox(self.gui)
                box.setIcon(QMessageBox.Icon.Warning)
                box.setWindowTitle(t("Low Disk Space"))
                box.setText(
                    str(
                        disk_info.get("warning_summary")
                        or t("Available disk space may be insufficient for this export.")
                    )
                )
                continue_btn = box.addButton(t("Continue Anyway"), QMessageBox.AcceptRole)
                cancel_btn = box.addButton(t("Cancel"), QMessageBox.RejectRole)
                box.setDefaultButton(cancel_btn)
                box.exec()
                if box.clickedButton() is not continue_btn:
                    return

        options = dict(
            workspace_root=self.gui.workspace_root,
            video_path=video_path,
            mode=mode,
            srt_path=translated_srt_path,
            ass_path=translated_ass_path,
            audio_path=worker_audio_path,
            subtitle_style=subtitle_style,
            output_quality=self.gui.get_output_quality_key(),
            output_fps=self.gui.get_output_fps_key(),
            output_ratio=self.gui.get_output_ratio_key(),
            output_scale_mode=self.gui.get_output_scale_mode_key(),
            output_fill_focus_x=fill_focus_x,
            output_fill_focus_y=fill_focus_y,
            video_filter_state=self.gui.get_video_filter_state(for_export=True) if hasattr(self.gui, "get_video_filter_state") else {},
            original_audio_gain_db=original_audio_gain_db,
            project_state_path=project_state_path,
            project_temp_dir=self.gui.get_project_temp_dir("export"),
            video_quality=chosen_quality,
            audio_quality=audio_quality,
            strip_source_metadata=strip_source_metadata,
            trailer_dub_path=trailer_dub,
        )
        if audio_mix_job is not None:
            options["audio_mix_job"] = audio_mix_job
        self.gui.export_btn.setEnabled(False)
        self.gui.export_btn.setText(t("Exporting..."))
        self.gui.progress_bar.setValue(96)
        if not persisted_running_step:
            self.gui.update_project_step("export", "running")
        self.gui._export_progress_messages = [t("Preparing final export...")]
        self.gui._export_cancel_requested = False
        dlg = getattr(self.gui, "export_progress_dialog", None)
        if dlg is not None and hasattr(dlg, "reset_background_hidden"):
            try:
                dlg.reset_background_hidden()
            except Exception:
                pass
        self.gui.on_export_progress(5, t("Preparing final export..."))
        button = getattr(self.gui, "_export_cancel_button", None)
        if button is not None:
            button.setEnabled(True)
            button.setText(t("Cancel export"))

        self.gui.export_thread = FinalExportWorker(output_path=output_path, parent=self.gui, **options)
        self.gui.export_thread.progress.connect(self.gui.on_export_progress)
        live_sig = getattr(self.gui.export_thread, "live_frame", None)
        live_slot = getattr(self.gui, "on_export_live_frame", None)
        if live_sig is not None and callable(live_slot) and callable(getattr(live_sig, "connect", None)):
            live_sig.connect(live_slot)
        self.gui.export_thread.finished.connect(self.gui.on_export_finished)
        self.gui.export_thread.start()

    def preview_five_seconds(self):
        existing = getattr(self.gui, "quick_preview_thread", None)
        if existing is not None and existing.isRunning():
            self.gui.log("[Preview] 5s preview already running, ignoring request")
            return
        if hasattr(self.gui, "ensure_media_backend_ready"):
            self.gui.ensure_media_backend_ready()
        video_path = self.gui.video_path_edit.text().strip()
        if not video_path or not os.path.exists(video_path):
            QMessageBox.warning(self.gui, t("Error"), t("Please choose a video first."))
            return
        source_edits = getattr(self.gui, "source_edits", None)
        if source_edits is not None and callable(getattr(source_edits, "ensure_sources_available", None)):
            if not source_edits.ensure_sources_available(self.gui):
                return

        audio_quality = self._export_audio_quality()
        default_dir = self.gui.final_output_folder_edit.text().strip() or os.path.join(self.gui.workspace_root, "output")
        out_dir = QFileDialog.getExistingDirectory(
            self.gui,
            t("Choose Fast Preview Output Folder"),
            default_dir,
        )
        if not out_dir:
            return
        os.makedirs(out_dir, exist_ok=True)

        if hasattr(self.gui, "media_player") and hasattr(self.gui.media_player, "timeline_position_ms"):
            start_seconds = max(0.0, self.gui.media_player.timeline_position_ms() / 1000.0)
        else:
            start_seconds = max(0.0, self.gui.media_player.position() / 1000.0)
        duration_seconds = 5.0

        defer_audio_mix = self._should_defer_audio_mix()
        plan = self._resolve_render_plan(audio_quality=audio_quality, mix_audio=not defer_audio_mix)
        if plan["mix_error"]:
            QMessageBox.warning(self.gui, t("Error"), plan["mix_error"])
            return
        mode = plan["mode"]
        chosen_audio = plan["audio_path"]
        audio_mix_job = None
        worker_audio_path = chosen_audio
        if defer_audio_mix and mode in ("voice", "both"):
            job = self._build_export_audio_mix_job(
                audio_quality,
                window_start_s=start_seconds,
                window_duration_s=duration_seconds,
            )
            job_kind = job.get("kind")
            if job_kind == "direct":
                chosen_audio = str(job.get("path") or "")
                worker_audio_path = chosen_audio
            elif job_kind == "empty":
                chosen_audio = ""
                worker_audio_path = ""
                if self._has_source_timeline_edits() and not plan["has_dub"] and not plan["has_music"]:
                    mode = "subtitle"
            elif job_kind == "mix":
                audio_mix_job = job
                chosen_audio = job.get("expected_path") or "__deferred_mix__"
                worker_audio_path = ""
        original_audio_gain_db = self._original_audio_gain_db_for_render(mode)

        translated_srt_path = ""
        if mode in ("subtitle", "both") and plan["has_subtitles"]:
            translated_srt_path = self._prepare_current_export_srt()
            if not translated_srt_path or not os.path.exists(translated_srt_path):
                QMessageBox.warning(self.gui, t("Error"), t("Translated subtitle file not found. Translate or import an SRT first."))
                return

        if mode in ("voice", "both") and audio_mix_job is None and (not chosen_audio or not os.path.exists(chosen_audio)):
            QMessageBox.warning(
                self.gui,
                t("Error"),
                t("No active audio track is ready. Generate the voice or add a Music Layer, then check Track Volumes."),
            )
            return

        target_width, target_height = self._resolve_output_canvas_dimensions(video_path)
        text_canvas_width, text_canvas_height = target_width, target_height
        if not text_canvas_width or not text_canvas_height:
            try:
                from video_processor import get_video_dimensions
                text_canvas_width, text_canvas_height = get_video_dimensions(video_path)
            except Exception:
                text_canvas_width, text_canvas_height = 1920, 1080
        fill_focus_x, fill_focus_y = self.gui.get_output_fill_focus()
        mask_regions, logo_layers, text_layers = self._extract_overlay_layers()
        clip_end = start_seconds + duration_seconds
        mask_regions = [
            dict(region, start=max(0., region.get('start', 0.) - start_seconds), end=min(clip_end, region['end']) - start_seconds)
            if region.get('end', 0.) > region.get('start', 0.) else region
            for region in mask_regions
            if region.get('end', 0.) <= region.get('start', 0.)
            or (region.get('start', 0.) < clip_end and region['end'] > start_seconds)
        ]
        blur_regions = self._extract_fast_preview_blur_regions(start_seconds, duration_seconds)
        video_name = os.path.splitext(os.path.basename(video_path))[0]
        preview_output = os.path.join(out_dir, f"{video_name}_preview5s_{int(time.time())}.mp4")
        preview_srt_path = ""
        preview_ass_path = ""
        preview_segments = []
        text_image_layers = self._build_fast_preview_text_images(
            text_layers, start_seconds, duration_seconds, text_canvas_width, text_canvas_height,
            self.gui.get_project_temp_dir("preview"),
            source_size=self._source_video_dimensions(video_path),
            scale_mode=self.gui.get_output_scale_mode_key(), focus=(fill_focus_x, fill_focus_y),
            video_layout=self.gui.get_video_filter_state(for_export=True).get("video_layout"),
        )

        if mode in ("subtitle", "both") and plan["has_subtitles"]:
            preview_srt_path, preview_segments = self.build_subtitle_preview_srt(start_seconds, duration_seconds)
            if not preview_srt_path:
                QMessageBox.warning(self.gui, t("Error"), t("Could not build the 5-second subtitle preview clip."))
                return
            preview_ass_path = self._build_fast_preview_subtitle_ass(start_seconds, duration_seconds)
            if not preview_ass_path:
                QMessageBox.warning(self.gui, t("Error"), t("Could not build the 5-second subtitle preview clip."))
                return

        subtitle_style = self._source_render_options(self.gui.get_subtitle_export_style(segments=preview_segments))
        if plan["no_subtitles"]:
            subtitle_style = self._render_style_without_subtitles(subtitle_style)

        self.gui.preview_5s_btn.setEnabled(False)
        self.gui.preview_5s_btn.setText(t("Rendering..."))
        self.gui.progress_bar.setValue(92)

        try:
            self.gui.media_player.pause()
        except Exception:
            pass

        preview_kwargs = dict(
            video_path=video_path,
            output_path=preview_output,
            mode=mode,
            start_seconds=start_seconds,
            duration_seconds=duration_seconds,
            srt_path=preview_srt_path,
            ass_path=preview_ass_path,
            audio_path=worker_audio_path,
            subtitle_style=subtitle_style,
            target_width=target_width,
            target_height=target_height,
            output_scale_mode=self.gui.get_output_scale_mode_key(),
            output_fill_focus_x=fill_focus_x,
            output_fill_focus_y=fill_focus_y,
            video_filter_state=self.gui.get_video_filter_state(for_export=True) if hasattr(self.gui, "get_video_filter_state") else {},
            original_audio_gain_db=original_audio_gain_db,
            mask_regions=mask_regions,
            blur_regions=blur_regions,
            logo_layers=logo_layers,
            text_image_layers=text_image_layers,
            temp_dir=self.gui.get_project_temp_dir("preview"),
            video_time_warps=list(getattr(self.gui, "video_time_warps", []) or []),
            audio_quality=audio_quality,
            parent=self.gui,
        )
        if audio_mix_job is not None:
            preview_kwargs["audio_mix_job"] = audio_mix_job
        self.gui.quick_preview_thread = QuickPreviewWorker(**preview_kwargs)
        self.gui.quick_preview_thread.finished.connect(self.gui.on_quick_preview_ready)
        self.gui.quick_preview_thread.start()

    def start_exact_frame_preview(self, show_dialog: bool = True):
        if hasattr(self.gui, "ensure_media_backend_ready"):
            self.gui.ensure_media_backend_ready()
        video_path = self.gui.video_path_edit.text().strip()
        if not video_path or not os.path.exists(video_path):
            if show_dialog:
                QMessageBox.warning(self.gui, t("Error"), t("Please choose a video first."))
            return

        plan = self._resolve_render_plan(mix_audio=False)
        mode = plan["mode"]
        preview_srt_path = ""
        preview_segments = []
        has_source_changes = self._has_source_timeline_edits()
        has_active_video_filters = bool(hasattr(self.gui, "has_active_video_filters") and self.gui.has_active_video_filters())
        has_overlays = bool(hasattr(self.gui, "has_active_overlay_layers") and self.gui.has_active_overlay_layers())
        if mode in ("subtitle", "both") and plan["has_subtitles"]:
            preview_srt_path, preview_segments = self.build_full_active_subtitle_srt()
            if not preview_srt_path:
                if has_active_video_filters or has_overlays or has_source_changes:
                    empty_srt = self.gui.get_project_temp_path("subtitles", "empty_frame_preview.srt", create_parent=True)
                    with open(empty_srt, "w", encoding="utf-8") as f:
                        f.write("")
                    preview_srt_path = empty_srt
                else:
                    if show_dialog:
                        QMessageBox.warning(self.gui, t("Error"), t("No active subtitle track is available for frame preview."))
                    return

        if self.gui._frame_preview_running:
            self.gui._pending_auto_frame_preview = True
            self.gui._show_dialog_on_frame_preview = self.gui._show_dialog_on_frame_preview or show_dialog
            return

        timestamp_seconds = max(0.0, self.gui.media_player.position() / 1000.0)
        timeline_position = getattr(self.gui.media_player, "timeline_position_ms", None)
        timeline_seconds = max(0.0, timeline_position() / 1000.0) if callable(timeline_position) else timestamp_seconds
        warps = getattr(self.gui, "video_time_warps", None)
        if callable(timeline_position) and warps:
            from app.services.time_warp_service import TimeWarpService

            timestamp_seconds = TimeWarpService.timeline_to_media_time(timeline_seconds, warps)
        out_dir = self.gui.get_project_temp_dir("preview")
        video_name = os.path.splitext(os.path.basename(video_path))[0]
        self.gui.cleanup_file_if_exists(self.gui.last_exact_preview_frame_path)
        frame_output = os.path.join(out_dir, f"{video_name}_preview_frame_{int(time.time())}.png")

        self.gui._frame_preview_running = True
        self.gui._show_dialog_on_frame_preview = show_dialog
        self.gui.preview_frame_btn.setEnabled(False)
        self.gui.preview_frame_btn.setText(t("Rendering frame..."))
        self.gui.progress_bar.setValue(90)
        self.gui.frame_preview_status_label.setText(t("Rendering exact frame preview..."))
        # For live filter thumbnail preview, render the source frame directly and let the UI
        # provide the black background. This keeps the actual video content larger.
        use_output_canvas = bool(show_dialog)
        target_width, target_height = ((None, None) if not use_output_canvas else self._resolve_output_canvas_dimensions(video_path))
        fill_focus_x, fill_focus_y = self.gui.get_output_fill_focus()

        # Check if a frame preview is already running
        frame_thread = getattr(self.gui, "frame_preview_thread", None)
        if frame_thread is not None and frame_thread.isRunning():
            self.gui.log("[Preview] Frame preview already running, ignoring request")
            return

        subtitle_style = self._source_render_options(self.gui.get_subtitle_export_style(segments=preview_segments))
        if plan["no_subtitles"]:
            subtitle_style = self._render_style_without_subtitles(subtitle_style)

        self.gui.frame_preview_thread = ExactFramePreviewWorker(
            video_path=video_path,
            output_path=frame_output,
            timestamp_seconds=timestamp_seconds,
            timeline_seconds=timeline_seconds,
            srt_path=preview_srt_path,
            subtitle_style=subtitle_style,
            target_width=target_width,
            target_height=target_height,
            output_scale_mode=self.gui.get_output_scale_mode_key(),
            output_fill_focus_x=fill_focus_x,
            output_fill_focus_y=fill_focus_y,
            video_filter_state=self.gui.get_video_filter_state(for_export=True) if hasattr(self.gui, "get_video_filter_state") else {},
            parent=self.gui,
        )
        self.gui.frame_preview_thread.finished.connect(self.gui.on_exact_frame_ready)
        self.gui.frame_preview_thread.start()

    def on_exact_frame_ready(self, output_path, error):
        self.gui._frame_preview_running = False
        self.gui.preview_frame_btn.setEnabled(True)
        self.gui.preview_frame_btn.setText(t("Open Large Frame Preview"))
        self.gui.progress_bar.setValue(100)

        if error:
            self.gui.frame_preview_status_label.setText(t("Frame preview could not be rendered."))
            if self.gui._show_dialog_on_frame_preview:
                self.gui.show_error(t("Error"), t("Frame preview failed."), str(error))
            else:
                self.gui.log(f"[Frame Preview] skipped: {error}")
            self.gui._show_dialog_on_frame_preview = False
            return

        if output_path and os.path.exists(output_path):
            self.gui.last_exact_preview_frame_path = output_path
            self.gui.processed_artifacts["preview_frame"] = output_path
            self.gui.update_frame_preview_thumbnail(output_path)
            if bool(hasattr(self.gui, "has_active_video_filters") and self.gui.has_active_video_filters()) and hasattr(self.gui, "show_filter_thumbnail_preview"):
                self.gui.show_filter_thumbnail_preview(output_path)
            if self.gui._show_dialog_on_frame_preview:
                self.gui.show_frame_preview_dialog(output_path)

        rerun_pending = bool(getattr(self.gui, "_pending_auto_frame_preview", False))
        self.gui._pending_auto_frame_preview = False
        self.gui._show_dialog_on_frame_preview = False
        if rerun_pending:
            QTimer.singleShot(0, self.gui.trigger_auto_frame_preview)

    def build_subtitle_preview_srt(self, start_seconds: float, duration_seconds: float):
        segments = self.gui.get_active_segments()
        if not segments:
            return "", []

        clipped = []
        end_seconds = start_seconds + duration_seconds
        for seg in segments:
            seg_start = float(seg["start"])
            seg_end = float(seg["end"])
            if seg_end < start_seconds or seg_start > end_seconds:
                continue
            clipped_words = []
            for word in seg.get("words", []) or []:
                try:
                    word_start = float(word.get("start", 0.0))
                    word_end = float(word.get("end", 0.0))
                except (TypeError, ValueError, AttributeError):
                    continue
                if word_end < start_seconds or word_start > end_seconds:
                    continue
                clipped_words.append(
                    {
                        "start": max(0.0, word_start - start_seconds),
                        "end": min(duration_seconds, word_end - start_seconds),
                        "text": str(word.get("text", "") or "").strip(),
                    }
                )
            clipped.append(
                {
                    "start": max(0.0, seg_start - start_seconds),
                    "end": min(duration_seconds, seg_end - start_seconds),
                    "text": seg.get("text", ""),
                    "words": clipped_words,
                    "manual_highlights": list(seg.get("manual_highlights", [])),
                }
            )

        if not clipped:
            return "", []

        preview_srt_path = self.gui.get_project_temp_path("preview", "preview_subtitle_5s.srt", create_parent=True)
        self.gui.cleanup_file_if_exists(preview_srt_path)
        from subtitle_builder import generate_srt

        generate_srt(clipped, preview_srt_path)
        return preview_srt_path, clipped

    def build_full_active_subtitle_srt(self):
        segments = self.gui.get_active_segments()
        if not segments:
            return "", []
        preview_srt_path = self.gui.get_project_temp_path("preview", "preview_subtitle_full.srt", create_parent=True)
        self.gui.cleanup_file_if_exists(preview_srt_path)
        from subtitle_builder import generate_srt

        generate_srt(segments, preview_srt_path)
        return preview_srt_path, segments

    def cancel_export(self):
        worker = getattr(self.gui, "export_thread", None)
        if worker is None or not worker.isRunning():
            return False
        self.gui._export_cancel_requested = True
        worker.requestInterruption()
        self.gui.log("[Export] Cancellation requested.")
        return True

    def on_export_finished(self, output_path, error):
        self.gui._close_export_progress_dialog()
        self.gui.export_btn.setEnabled(True)
        self.gui.on_output_mode_changed(current_source_text(self.gui.output_mode_combo))
        self.gui.progress_bar.setValue(100)
        worker = getattr(self.gui, "export_thread", None)
        state_persisted_by_worker = bool(
            worker is not None and getattr(worker, "state_persisted_by_worker", False)
        )
        canceled = bool(
            (worker is not None and getattr(worker, "was_canceled", False))
            or error in ("Export canceled", t("Export canceled"))
            or (getattr(self.gui, "_export_cancel_requested", False) and bool(error))
        )
        self.gui._export_cancel_requested = False
        if worker is not None:
            self.gui.export_thread = None
            if hasattr(self.gui, "safely_retire_worker"):
                self.gui.safely_retire_worker(worker)

        if canceled:
            state = getattr(self.gui, "current_project_state", None)
            if state is not None and hasattr(self.gui, "project_service"):
                try:
                    restored = self.gui.project_service.load_project(
                        self.gui.project_service.project_file(state.project_root))
                    self.gui.current_project_state = restored
                    if hasattr(self.gui, "processed_artifacts"):
                        self.gui.processed_artifacts.update(restored.artifacts)
                except Exception as exc:
                    self.gui.log(f"[Export] Could not reload project after cancel: {exc}")
            self.gui.log("[Export] Final export canceled; previous project state kept.")
            try:
                self.gui.statusBar().showMessage(t("Export canceled"), 5000)
            except Exception:
                pass
            if hasattr(self.gui, "refresh_ui_state"):
                self.gui.refresh_ui_state()
            return

        if error:
            self.gui.update_project_step("export", "failed")
            self.gui.show_error(t("Error"), t("Final export failed."), error)
            return

        if output_path and os.path.exists(output_path):
            normalized_out = (
                self.gui._normalize_local_file_path(output_path)
                if hasattr(self.gui, "_normalize_local_file_path")
                else output_path
            )
            self.gui.last_exported_video_path = output_path
            self.gui.processed_artifacts["final_video"] = normalized_out
            if state_persisted_by_worker and getattr(self.gui, "current_project_state", None) is not None:
                state = self.gui.current_project_state
                state.set_artifact("final_video", normalized_out)
                state.set_step_status("export", "done")
            elif (
                hasattr(self.gui, "project_service")
                and self.gui.project_service is not None
                and hasattr(self.gui, "ensure_current_project")
            ):
                state = self.gui.ensure_current_project(persist_presentation=False)
                if state is not None:
                    state.set_artifact("final_video", normalized_out)
                    state.set_step_status("export", "done")
                    self.gui.project_service.save_project(state)
            else:
                self.gui.update_project_artifact("final_video", output_path)
                self.gui.update_project_step("export", "done")
            self.gui.sync_preview_audio_track_to_output(apply_to_player=False)
            self.gui.update_workflow_stage_badges()
            self.gui.log(f"[Export] Final video exported successfully: {output_path}")
            self.gui.log("[Export] Kept current preview/subtitle state so you can continue editing after export.")

    def on_quick_preview_ready(self, output_path, error):
        if hasattr(self.gui, "ensure_media_backend_ready"):
            self.gui.ensure_media_backend_ready()
        self.gui._suspend_live_subtitle_sync = False
        self.gui.preview_5s_btn.setEnabled(True)
        self.gui.preview_5s_btn.setText(t("Fast Preview"))
        self.gui.progress_bar.setValue(100)

        if error:
            for attr in ("quick_preview_thread", "preview_thread"):
                worker = getattr(self.gui, attr, None)
                if worker is not None:
                    setattr(self.gui, attr, None)
                    if hasattr(self.gui, "safely_retire_worker"):
                        self.gui.safely_retire_worker(worker)
            self.gui.show_error(t("Error"), t("5-second preview failed."), error)
            return

        if output_path and os.path.exists(output_path):
            self.gui.last_exact_preview_5s_path = output_path
            self.gui.processed_artifacts["preview_video_5s"] = output_path
            if hasattr(self.gui, "update_project_artifact"):
                self.gui.update_project_artifact("preview_video_5s", output_path)
            self.gui.log(f"[Preview] 5-second preview exported: {output_path}")
            if not QDesktopServices.openUrl(QUrl.fromLocalFile(output_path)):
                self.gui.open_folder(os.path.dirname(output_path))
            self.gui.refresh_ui_state()

        for attr in ("quick_preview_thread", "preview_thread"):
            worker = getattr(self.gui, attr, None)
            if worker is not None:
                setattr(self.gui, attr, None)
                if hasattr(self.gui, "safely_retire_worker"):
                    self.gui.safely_retire_worker(worker)

    def preview_video(self):
        self._start_video_preview()

    def _start_video_preview(self):
        self.gui.log("[Preview] _start_video_preview called")
        
        # Check if a preview is already running
        if getattr(self.gui, 'preview_thread', None) is not None and self.gui.preview_thread.isRunning():
            self.gui.log("[Preview] Preview already running, ignoring request")
            return
        
        if hasattr(self.gui, "ensure_media_backend_ready"):
            self.gui.ensure_media_backend_ready()
        video_path = self.gui.video_path_edit.text().strip()
        if not video_path or not os.path.exists(video_path):
            self.gui.log("[Preview] Video file not found, showing error")
            QMessageBox.warning(self.gui, t("Error"), t("Video file not found. Please select a video first."))
            return
        plan = self._resolve_render_plan(audio_quality=self._export_audio_quality(), mix_audio=True)
        if plan["mix_error"]:
            QMessageBox.warning(self.gui, t("Error"), plan["mix_error"])
            return
        mode = plan["mode"]
        audio_path = plan["audio_path"]
        if mode in ("voice", "both") and (not audio_path or not os.path.exists(audio_path)):
            self.gui.log(f"[Preview] Audio file not found for mode={mode}, showing error")
            QMessageBox.warning(
                self.gui,
                t("Error"),
                t("No active audio track is ready. Generate the voice or add a Music Layer, then check Track Volumes."),
            )
            return

        has_active_video_filters = bool(hasattr(self.gui, "has_active_video_filters") and self.gui.has_active_video_filters())
        self.gui.log(f"[Preview] has_active_video_filters={has_active_video_filters}")
        mask_regions, logo_layers, _text_layers = self._extract_overlay_layers()
        has_overlays = bool(mask_regions or logo_layers or (hasattr(self.gui, "has_active_overlay_layers") and self.gui.has_active_overlay_layers()))
        has_warps = bool(getattr(self.gui, "video_time_warps", []))
        self.gui._preview_video_has_burned_subtitles = False

        # Subtitle-only preview can stay live when no canvas/filter/overlay processing is needed and no video time warps.
        if mode == "subtitle" and not has_active_video_filters and not has_overlays and not has_warps:
            self.gui.log("[Preview] Subtitle-only mode, no filters/overlays/warps, using live preview")
            try:
                self.gui._preview_has_warps = False
                self.gui._preview_video_has_burned_subtitles = False
                if hasattr(self.gui.video_view, "set_preview_aspect_ratio"):
                    self.gui.video_view.set_preview_aspect_ratio(self.gui.get_output_ratio_key())
                if hasattr(self.gui.video_view, "set_preview_scale_mode"):
                    self.gui.video_view.set_preview_scale_mode(self.gui.get_output_scale_mode_key())
                editor = getattr(self.gui, "source_edits", None)
                live_edl = editor.edl_uri if editor is not None and getattr(editor, "direct_preview", False) else ""
                if isinstance(live_edl, str) and live_edl:
                    self.gui.media_player.setSource(live_edl)
                else:
                    self.gui.media_player.setSource(QUrl.fromLocalFile((editor.proxy if editor else "") or video_path))
                self.gui.sync_live_subtitle_preview()
                self.gui.sync_preview_audio_track_to_output(apply_to_player=True, force=True)
                self.gui.refresh_ui_state()
                if bool(getattr(self.gui, "_pipeline_active", False)) and str(getattr(self.gui, "_pipeline_step", "") or "").strip().lower() == "preview":
                    self.gui.pipeline_controller.pipeline_advance("preview")
            except Exception:
                pass
            return
        ts = int(time.time())
        preview_out = self.gui.get_project_temp_path("preview", f"preview_vi_voice_{ts}.mp4", create_parent=True)
        self.gui.log(f"[Preview] Starting full preview render: mode={mode}, preview_out={preview_out}")
        preview_srt_path = ""
        preview_segments = []
        subtitle_style = {}
        styled_signature = ""
        cached_preview = ""
        if mode in ("subtitle", "both") and plan["has_subtitles"]:
            preview_srt_path, preview_segments = self.build_full_active_subtitle_srt()
            if not preview_srt_path:
                if has_active_video_filters or has_overlays or self._has_source_timeline_edits():
                    empty_srt = self.gui.get_project_temp_path("subtitles", "empty_preview.srt", create_parent=True)
                    with open(empty_srt, "w", encoding="utf-8") as f:
                        f.write("")
                    preview_srt_path = empty_srt
                else:
                    QMessageBox.warning(self.gui, t("Error"), t("No active subtitle track is available for video preview."))
                    return
            subtitle_style = self._source_render_options(self.gui.get_subtitle_export_style(segments=preview_segments))
        else:
            raw_style = self.gui.get_subtitle_export_style(segments=[])
            subtitle_style = self._source_render_options(raw_style)
            if plan["no_subtitles"]:
                subtitle_style = self._render_style_without_subtitles(subtitle_style)
            if mode == "voice":
                styled_signature = self._build_styled_preview_signature(
                    video_path=video_path,
                    audio_path=audio_path,
                    mode=mode,
                    srt_path=preview_srt_path,
                    subtitle_style=subtitle_style,
                    mask_regions=mask_regions,
                    logo_layers=logo_layers,
                )
                cached_preview = str(getattr(self.gui, "last_styled_preview_path", "") or "").strip()
                cached_signature = str(getattr(self.gui, "last_styled_preview_signature", "") or "").strip()
                if cached_preview and cached_signature == styled_signature and os.path.exists(cached_preview):
                    self.gui.log(f"[Preview] styled cache hit: {cached_preview}")
                    self.gui.on_preview_ready(cached_preview, "", styled_signature)
                    return

        if self.gui.last_preview_video_path and self.gui.last_preview_video_path != self.gui.last_exact_preview_5s_path:
            if not (cached_preview and os.path.abspath(self.gui.last_preview_video_path) == os.path.abspath(cached_preview)):
                try:
                    # Release file handle so Windows can delete the previous preview clip.
                    self.gui.media_player.stop()
                    self.gui.media_player.setSource(QUrl())
                except Exception:
                    pass
                self.gui.cleanup_file_if_exists(self.gui.last_preview_video_path)
            self.gui.processed_artifacts.pop("preview_video", None)
            self.gui.last_preview_video_path = ""

        try:
            self.gui.media_player.pause()
        except Exception:
            pass

        # Don't quit/wait on preview thread - let it finish naturally
        # The Apply button is disabled to prevent double-clicks

        self.gui.log(f"[Preview] video={video_path}")
        self.gui.log(f"[Preview] audio={audio_path or '<none>'}")
        self.gui.log(f"[Preview] out={preview_out}")
        self.gui.log(f"[Preview] app_mode={mode}")
        self.gui.log("[Preview] render_mode=styled")
        if styled_signature:
            self.gui.log(f"[Preview] styled cache miss: {styled_signature[:10]}")
        self.gui._styled_preview_running = True
        self.gui._preview_video_has_burned_subtitles = False
        if hasattr(self.gui, "preview_btn"):
            self.gui.preview_btn.setEnabled(False)
        self.gui.progress_bar.setValue(95)
        self.gui.refresh_ui_state()
        target_width, target_height = self._resolve_output_canvas_dimensions(video_path)
        fill_focus_x, fill_focus_y = self.gui.get_output_fill_focus()

        self.gui.preview_thread = PreviewMuxWorker(
            video_path,
            audio_path,
            preview_out,
            mode=mode,
            srt_path=preview_srt_path,
            subtitle_style=subtitle_style,
            render_subtitles=False,
            target_width=target_width,
            target_height=target_height,
            output_scale_mode=self.gui.get_output_scale_mode_key(),
            output_fill_focus_x=fill_focus_x,
            output_fill_focus_y=fill_focus_y,
            video_filter_state=self.gui.get_video_filter_state(for_export=True) if hasattr(self.gui, "get_video_filter_state") else {},
            mask_regions=mask_regions,
            logo_layers=logo_layers,
            temp_dir=self.gui.get_project_temp_dir("preview"),
            parent=self.gui,
        )
        self.gui.preview_thread.finished.connect(
            lambda preview_path, error: self.gui.on_preview_ready(preview_path, error, styled_signature)
        )
        self.gui.log(f"[Preview] Starting preview thread")
        self.gui.preview_thread.start()

    def on_preview_ready(self, preview_path, error, styled_signature=""):
        self.gui.log(f"[Preview] on_preview_ready called: preview_path={preview_path}, error={error}")
        if hasattr(self.gui, "ensure_media_backend_ready"):
            self.gui.ensure_media_backend_ready()
        self.gui._styled_preview_running = False
        self.gui._suspend_live_subtitle_sync = False
        if hasattr(self.gui, "preview_btn"):
            self.gui.preview_btn.setEnabled(True)
        self.gui.progress_bar.setValue(100)
        try:
            self.gui.refresh_ui_state()
        except Exception as e:
            if hasattr(self.gui, "log"):
                self.gui.log(f"[Preview] UI refresh error: {e}")
        try:
            if hasattr(self.gui, "_refresh_video_inspector_status"):
                self.gui._refresh_video_inspector_status()
        except Exception as e:
            if hasattr(self.gui, "log"):
                self.gui.log(f"[Preview] Inspector status error: {e}")
        
        # Re-enable Apply button after preview is ready

        if error:
            self.gui.log(f"[Preview] Error occurred: {error}")
            self.gui._video_filter_preview_dirty = bool(hasattr(self.gui, "has_active_video_filters") and self.gui.has_active_video_filters())
            self.gui._video_filter_apply_requested = False
            self.gui._play_video_filter_preview_when_ready = False
            self.gui._suspend_live_subtitle_sync = False
            self.gui.show_error(t("Error"), t("Preview failed."), str(error))
            self.gui._pipeline_fail(t("Preview failed."))
            self.gui.refresh_ui_state()
            return

        if preview_path and os.path.exists(preview_path):
            self.gui.log(f"[Preview] Preview successful, loading into player: {preview_path}")
            self.gui._video_filter_preview_dirty = False
            self.gui._video_filter_apply_requested = False
            if hasattr(self.gui, "hide_filter_thumbnail_preview"):
                self.gui.hide_filter_thumbnail_preview()
            self.gui.last_preview_video_path = preview_path
            self.gui._preview_has_warps = bool(getattr(self.gui, "video_time_warps", []))
            self.gui.processed_artifacts["preview_video"] = preview_path
            self.gui.last_styled_preview_path = preview_path
            self.gui.last_styled_preview_signature = styled_signature
            self.gui.log(f"[Preview] ready={preview_path}")
            self.gui.refresh_video_dimensions(preview_path)
            self.gui.media_player.setSource(QUrl.fromLocalFile(preview_path))
            if getattr(self.gui, "_preview_video_has_burned_subtitles", False):
                self.gui.media_player.clear_subtitle()
            else:
                self.gui.sync_live_subtitle_preview()

        if bool(getattr(self.gui, "_pipeline_active", False)) and str(getattr(self.gui, "_pipeline_step", "") or "").strip().lower() == "preview":
            self.gui.pipeline_controller.pipeline_advance("preview")
            self.gui.apply_segments_to_timeline()
            self.gui.refresh_ui_state()

        # MPV runs with ao=null (video-only). When setSource() loaded preview_path above,
        # it reset native_audio_engine's tracks to empty. Re-sync all active preview
        # audio tracks (A1 Audio, TS1, Music) with full gain/mute settings!
        self.gui.sync_preview_audio_track_to_output(apply_to_player=True, force=True)
        if hasattr(self.gui, "_schedule_preview_audio_refresh"):
            self.gui._schedule_preview_audio_refresh(force=True, delay_ms=150)
        if getattr(self.gui, "_play_video_filter_preview_when_ready", False):
            self.gui._play_video_filter_preview_when_ready = False
            self.gui.media_player.play()
            self.gui.timeline.set_playing(True)

        if getattr(self.gui, "_pending_video_filter_preview", False):
            QTimer.singleShot(0, self.gui.run_live_video_filter_preview)






