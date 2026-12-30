import copy
import math
import os
from collections import OrderedDict
from contextlib import contextmanager
from bisect import bisect_right
from PySide6.QtCore import QAbstractAnimation, QEasingCurve, QEvent, QPointF, QPropertyAnimation, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QBrush, QColor, QFont, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import QFrame, QGraphicsScene, QGraphicsView, QMenu, QPushButton, QToolTip


from app.layers.base import BaseLayer, LayerType
from app.layers.timeline import Timeline, Track, Clip
from app.layers.dub_subtitle import DubSubtitleLayer
from app.services.media_sources import PRIMARY_SOURCE_ID, resolve_source_path
from app.services.render_plan import layer_source_id, layer_speed
from app.services.time_warp_service import TimeWarpService
from app.voice_timing_status import layer_voice_timing_status
from app.runtime_paths import subprocess_hidden_kwargs
from ui.views.editor.timeline_palette import SECONDARY_SUBTITLE_FILL, SECONDARY_SUBTITLE_BORDER, SECONDARY_SUBTITLE_ACCENT, SELECTED_LAYER_ACCENT, LOCK_ACCENT, speaker_timeline_hue
try:
    from i18n import t
except ImportError:
    from ui.i18n import t


class EditorTimeline(QGraphicsView):
    """Dynamic multi-track timeline for layer-based video editing."""

    seekRequested = Signal(float)
    seekRequestedMs = Signal(int)
    scrubStarted = Signal()
    scrubFinished = Signal(int)
    layerSelected = Signal(str)
    sourceMoveRequested = Signal(str, float)
    sourceTrimRequested = Signal(str, str, float)
    segmentRippleMoveRequested = Signal(int, float, float, float, float)  # idx, orig_start, new_start, push_anchor, push
    overlayRippleMoveRequested = Signal(str, str, object, object)  # track_id, layer_id, before_layers, after_layers
    layerMoved = Signal(str, float, float)
    playheadMoved = Signal(float)
    segmentSelected = Signal(int)
    segmentTimingChanged = Signal(int, float, float)
    # Emitted for every layer after its left/right timeline handle is dragged.
    # Subtitle segments keep their index-based signal above for the existing
    # transcript editor, while overlay layers are addressed by their id.
    layerTimingChanged = Signal(str, float, float)
    segmentTimingEditStarted = Signal(int, float, float)
    zoomChanged = Signal(int)
    layoutChanged = Signal()
    addLayerRequested = Signal()
    selectionRangeChanged = Signal(float, float)
    selectionRangeCleared = Signal()
    splitRequested = Signal()
    SOURCE_TRACK_NAMES = frozenset({"V1 Video", "A1 Audio"})
    retranscribeRangeRequested = Signal()
    extendRangeRequested = Signal()

    RULER_HEIGHT = 30
    TRACK_HEADER_W = 0
    # Keep a small grab area before time-zero bars. Track labels live in a
    # separate fixed widget, so this is content padding rather than header
    # width.
    CONTENT_LEFT_PAD = 8
    TRACK_LABEL_H = 24
    TRACK_MIN_H = 32
    TRACK_DEFAULT_H = 56
    CHILD_TRACK_H = 48
    CHROME_H = 24
    HANDLE_W = 8
    MIN_DUR = 0.1
    SNAP_THRESHOLD = 0.05
    DEFAULT_PPS = 100
    MIN_PPS = 30
    MAX_PPS = 500
    _CONTEXT_MENU_STYLESHEET = (
        "QMenu { background-color: #131b29; color: #e6eef9; border: 1px solid #30425b; padding: 5px; }"
        "QMenu::item { background-color: transparent; color: #e6eef9; padding: 7px 20px 7px 12px; border-radius: 5px; }"
        "QMenu::item:selected { background-color: #26486e; color: #ffffff; }"
        "QMenu::item:disabled { color: #6e8096; background-color: transparent; }"
        "QMenu::item:disabled:selected { background-color: transparent; color: #6e8096; }"
        "QMenu::separator { height: 1px; background: #2b425c; margin: 5px 8px; }"
    )

    def __init__(self, parent=None, *, data_only=False):
        super().__init__(parent)
        self._data_only = bool(data_only)
        self._batch_depth = 0
        self._redraw_pending = False
        self.setFrameShape(QFrame.NoFrame)
        self.setStyleSheet("QGraphicsView { background-color: #0d1220; border: none; }")
        self.setAlignment(Qt.AlignLeft | Qt.AlignTop)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOn)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOn)
        self.setRenderHint(QPainter.Antialiasing)
        self.setDragMode(QGraphicsView.NoDrag)
        self.setMouseTracking(True)
        self.setViewportUpdateMode(QGraphicsView.FullViewportUpdate)

        self._scene = None if self._data_only else QGraphicsScene(self)
        if self._scene is not None:
            self.setScene(self._scene)

        self.pixels_per_second = self.DEFAULT_PPS
        self._duration = 10.0
        self._duration_explicit = False
        self._base_video_duration = 0.0
        self._playhead = 0.0
        self._last_playhead_px = None
        self._last_active_request = None
        self._selection_range: tuple[float, float] | None = None
        self._selection_drag = None
        self._range_action_busy = False
        self._playing = False
        self._timeline: Timeline | None = None
        self._track_heights: dict[str, int] = {}
        self._drag_state = None
        self._hover_layer_id: str = ""
        self._selected_layer_ids: set[str] = set()
        self._selected_layer_id: str = ""
        self.source_tracks_edited = False
        self.ripple_move = False
        # Playback may highlight the current subtitle, but a subtitle that
        # the user explicitly clicks or edits must remain selected.
        self._manual_subtitle_selection = False
        self._highlighted_speaker: str = ""
        # Presentation-only track hiding. Never write this to Track.visible:
        # preview and export must continue using the real project visibility.
        self._timeline_hidden_track_ids: set[str] = set()
        self._resize_refresh_pending = False
        self._segment_indices: dict[str, int] = {}
        # Playback repaints occur several times per second. Keep the static
        # subtitle overlap layout between edits instead of sorting every TS1
        # segment again on every paint.
        # Per overlap-stacked track: row assignment, row count, start-sorted
        # layers, their starts, and a monotonic prefix of maximum end times.
        # The latter three let playback paint only cues that can intersect
        # the viewport instead of walking a whole long TS1 track per repaint.
        self._overlap_layout_cache: dict[str, tuple[dict[str, int], int, list, list[float], list[float]]] = {}
        self._track_viewport_index_cache: dict[str, tuple[list, list[float], list[float]]] = {}
        # Preserve subtitle row assignments by layer identity across model
        # refreshes.  This prevents inserting an earlier cue from reflowing
        # every existing cue to different rows.
        self._overlap_row_assignments: dict[str, dict[str, int]] = {}
        self._snap_guide_time: float | None = None
        self._explicit_drag_mode: str | None = None
        self._waveform_samples: list[float] = []
        self._waveform_duration_s = 0.0
        self._waveform_detail_window: tuple[float, float, list[float]] | None = None
        self._waveform_pixmap_cache: tuple | None = None  # tuple: (key, QPixmap)
        self._waveform_clip_pixmap_cache: OrderedDict = OrderedDict()
        self._waveform_tile_cache: OrderedDict = OrderedDict()
        self._video_thumbnails: list[tuple[float, object]] = []
        self._thumbnail_signature: list[tuple[float, int]] = []
        self._source_video_thumbnails: dict[str, list[tuple[float, object]]] = {}
        self._source_thumbnail_signatures: dict[str, list[tuple[float, int]]] = {}
        self._thumbnails_pixmap_cache: tuple | None = None  # tuple: (key, QPixmap)
        self._thumbnails_clip_pixmap_cache: OrderedDict = OrderedDict()
        self._thumbnails_tile_cache: OrderedDict = OrderedDict()
        self._CLIP_PIXMAP_CACHE_MAX_ENTRIES = 16
        self._TILE_CACHE_WIDTH = 1024
        self._TILE_CACHE_MAX_ENTRIES = 8
        self._video_time_warps: list[dict] = []
        self._compiled_warp_plan: tuple | None = ()
        self._warp_timeline_spans_cache: list[dict] | None = None
        self._content_revision = 0
        self._viewport_backing_cache: tuple | None = None
        self._last_cursor_shape = None
        self._font_ruler = QFont("Segoe UI", 9)
        self._font_bar_label = QFont("Segoe UI", 8)
        self._font_badge_bold = QFont("Segoe UI", 7, QFont.Bold)
        self._font_lock_bold = QFont("Segoe UI", 8, QFont.Bold)
        self._has_add_btn = False
        self._voice_sync_mode: str = "Smart"
        self._playhead_follow_animation = QPropertyAnimation(self.horizontalScrollBar(), b"value", self)
        self._playhead_follow_animation.setDuration(180)
        self._playhead_follow_animation.setEasingCurve(QEasingCurve.OutCubic)
        self._manual_navigation_active = False
        self._return_to_playhead_button = QPushButton("Return to Playhead", self.viewport())
        self._return_to_playhead_button.setCursor(Qt.PointingHandCursor)
        self._return_to_playhead_button.setStyleSheet(
            "QPushButton { background:#1b3852; color:#d9f3ff; border:1px solid #4a8cff; "
            "border-radius:9px; padding:4px 9px; font:600 10px 'Segoe UI'; }"
            "QPushButton:hover { background:#244b6d; }"
        )
        self._return_to_playhead_button.clicked.connect(self._return_to_playhead)
        self._return_to_playhead_button.hide()
        self.horizontalScrollBar().sliderPressed.connect(self._begin_manual_navigation)
        self.horizontalScrollBar().actionTriggered.connect(self._on_horizontal_scroll_action)
        self.horizontalScrollBar().valueChanged.connect(lambda _value: self._update_return_to_playhead_button())

        self._init_default_tracks()

        self.horizontalScrollBar().setStyleSheet(
            "QScrollBar:horizontal{border:none;background:#142030;height:12px;margin:0}"
            "QScrollBar::handle:horizontal{background:#35506f;min-width:30px;border-radius:6px}"
            "QScrollBar::handle:horizontal:hover{background:#416287}"
            "QScrollBar::add-line:horizontal,QScrollBar::sub-line:horizontal{width:0}"
        )
        self.verticalScrollBar().setStyleSheet(
            "QScrollBar:vertical{border:none;background:#142030;width:12px;margin:0}"
            "QScrollBar::handle:vertical{background:#35506f;min-height:30px;border-radius:6px}"
            "QScrollBar::handle:vertical:hover{background:#416287}"
            "QScrollBar::add-line:vertical,QScrollBar::sub-line:vertical{height:0}"
        )

    @staticmethod
    def range_tooltip() -> str:
        return t("Shift+drag the ruler to select a range. Drag either end to adjust; Esc clears. Right-click the ruler or selection for more actions.")

    def viewportEvent(self, event) -> bool:
        if event.type() == QEvent.Type.ToolTip:
            ruler = self.viewport().rect()
            ruler.setHeight(self.RULER_HEIGHT)
            if ruler.contains(event.pos()):
                QToolTip.showText(event.globalPos(), self.range_tooltip(), self.viewport(), ruler)
                event.accept()
                return True
        return super().viewportEvent(event)

    def _init_default_tracks(self) -> None:
        self._timeline = Timeline(duration=self._duration)
        self._timeline.tracks = [
            Track(name="V1 Video", type=LayerType.VIDEO, height=80),
            Track(name="A1 Audio", type=LayerType.AUDIO, height=80),
        ]
        for t in self._timeline.tracks:
            self._track_heights[t.id] = t.height
        self._redraw()

    def reset_timeline(self) -> None:
        """Completely reset the timeline widget to fresh initial default tracks."""
        self.source_tracks_edited = False
        self.ripple_move = False
        self._selected_layer_id = ""
        self._manual_subtitle_selection = False
        self._hover_layer_id = ""
        self._highlighted_speaker = ""
        self._drag_state = None
        self._snap_guide_time = None
        self._explicit_drag_mode = None
        self._timeline_hidden_track_ids.clear()
        self._segment_indices.clear()
        self._overlap_layout_cache.clear()
        self._track_viewport_index_cache.clear()
        self._overlap_row_assignments.clear()
        self._waveform_samples = []
        self._waveform_duration_s = 0.0
        self._waveform_detail_window = None
        self._waveform_pixmap_cache = None
        self._waveform_clip_pixmap_cache.clear()
        self._waveform_tile_cache.clear()
        self._video_thumbnails = []
        self._thumbnail_signature = []
        self._source_video_thumbnails.clear()
        self._source_thumbnail_signatures.clear()
        self._thumbnails_pixmap_cache = None
        self._thumbnails_clip_pixmap_cache.clear()
        self._thumbnails_tile_cache.clear()
        self._video_time_warps = []
        self._compiled_warp_plan = ()
        self._warp_timeline_spans_cache = None
        self._duration = 0.0
        self._duration_explicit = False
        self._base_video_duration = 0.0
        self._playhead = 0.0
        self._playing = False
        self._selection_range = None
        self._selection_drag = None
        self._range_action_busy = False
        self._track_heights.clear()
        if hasattr(self, "_return_to_playhead_button"):
            self._return_to_playhead_button.hide()
        if hasattr(self, "horizontalScrollBar"):
            self.horizontalScrollBar().setValue(0)
        self._invalidate_viewport_cache()
        self._init_default_tracks()

    def _invalidate_viewport_cache(self) -> None:
        self._content_revision += 1
        self._viewport_backing_cache = None

    def _set_cursor_if_changed(self, cursor_shape) -> None:
        if self._last_cursor_shape != cursor_shape:
            self._last_cursor_shape = cursor_shape
            self.setCursor(cursor_shape)


    def is_track_shown_on_timeline(self, track) -> bool:
        return bool(getattr(track, "visible", True) and track.id not in self._timeline_hidden_track_ids)

    def set_track_shown_on_timeline(self, track_id: str, shown: bool) -> None:
        track_id = str(track_id or "")
        if not track_id:
            return
        if shown:
            self._timeline_hidden_track_ids.discard(track_id)
        else:
            self._timeline_hidden_track_ids.add(track_id)
            track = next((item for item in self._timeline.tracks if item.id == track_id), None) if self._timeline else None
            if track is not None:
                self._selected_layer_ids.difference_update(layer.id for layer in track.layers)
                if self._selected_layer_id not in self._selected_layer_ids:
                    self._primary_selected_layer_id = min(self._selected_layer_ids, default="")
        self._redraw()

    def set_video_time_warps(self, warps: list[dict]) -> None:
        updated = [dict(warp) for warp in warps or []]
        if updated == self._video_time_warps:
            return
        self._video_time_warps = updated
        self._compiled_warp_plan = None if updated else ()
        self._warp_timeline_spans_cache = None
        self._waveform_pixmap_cache = None
        self._waveform_clip_pixmap_cache.clear()
        self._waveform_tile_cache.clear()
        self._thumbnails_pixmap_cache = None
        self._thumbnails_clip_pixmap_cache.clear()
        self._thumbnails_tile_cache.clear()
        self._invalidate_viewport_cache()
        # Time mapping changes the ribbons/media drawings; cue geometry is
        # updated separately by set_segments. Preserve its overlap cache.
        self.viewport().update()

    def get_video_time_warps(self) -> list[dict]:
        return list(self._video_time_warps)

    def _get_compiled_warp_plan(self) -> tuple:
        if self._compiled_warp_plan is None:
            self._compiled_warp_plan = TimeWarpService.compile_plan(self._video_time_warps) if self._video_time_warps else ()
        return self._compiled_warp_plan

    def compute_warp_timeline_spans(self) -> list[dict]:
        if self._warp_timeline_spans_cache is not None:
            return list(self._warp_timeline_spans_cache)
        warps = getattr(self, "_video_time_warps", [])
        if not warps:
            self._warp_timeline_spans_cache = []
            return []
        spans = []
        for span in TimeWarpService.compile_plan(warps):
            w = warps[span.indices[0]]
            w_type, dur, speed_val = span.type, span.duration, span.speed
            badge_text = f"🐢 {speed_val:.2f}x (+{dur:.1f}s)" if w_type == "slow" else f"⏸ +{dur:.1f}s"
            spans.append({
                "id": w.get("id", ""), "type": w_type,
                "t_start": round(span.timeline_start, 3), "t_end": round(span.timeline_end, 3),
                "duration": dur, "speed": speed_val, "badge_text": badge_text,
                "segment_index": w.get("segment_index"),
            })
        self._warp_timeline_spans_cache = spans
        return list(spans)

    # ---- Legacy API (drop-in replacement for existing TimelineWidget) ----

    def set_segments(self, segments: list) -> None:
        from app.layers.sync_bridge import sync_segments_to_dub_subtitle_layers
        if not self._timeline:
            self._init_default_tracks()

        self._overlap_layout_cache.clear()
        self._track_viewport_index_cache.clear()
        self._last_active_request = None
        # Preserve existing row assignments rather than clearing all of them,
        # so user-assigned rows are not reset when segments are refreshed.

        seg_dicts = []
        for seg in segments:
            d = seg if isinstance(seg, dict) else (seg.to_dict() if hasattr(seg, "to_dict") else {})
            seg_dicts.append(d)

        sync_segments_to_dub_subtitle_layers(self._timeline, seg_dicts)

        # Register any new tracks in _track_heights (height adapts
        # to the number of layers in the track).
        for t in self._timeline.tracks:
            if t.id not in self._track_heights:
                self._track_heights[t.id] = self._compute_track_height(t)

        self._segment_indices.clear()
        for t in self._timeline.tracks:
            # Older/restored projects can keep TS1 as a regular Subtitle
            # track. Both subtitle track types use the same segment metadata.
            if self._is_subtitle_track(t):
                for layer in t.layers:
                    if (getattr(layer, "metadata", {}) or {}).get("secondary_subtitle"):
                        continue
                    # Prefer the original segment index stored in metadata
                    # (set by sync_segments_to_dub_subtitle_layers). Falls
                    # back to z_index for layers created without metadata.
                    seg_idx = None
                    if isinstance(layer.metadata, dict):
                        raw = layer.metadata.get("_seg_index")
                        if raw is not None:
                            try:
                                seg_idx = int(raw)
                            except (TypeError, ValueError):
                                seg_idx = None
                    if seg_idx is None:
                        seg_idx = int(getattr(layer, "z_index", 0) or 0)
                    self._segment_indices[layer.id] = seg_idx

        base_dur = float(getattr(self, "_base_video_duration", 0.0) or 0.0)
        if base_dur <= 0.0 and self._timeline is not None:
            for t in self._timeline.tracks:
                if t.type == LayerType.VIDEO and t.layers:
                    try:
                        base_dur = max(base_dur, float(getattr(t.layers[0], "end", 0.0) or 0.0))
                    except (TypeError, ValueError):
                        pass
        if base_dur <= 0.0:
            base_dur = float(self._duration or 0.0)

        end_times = [float(d.get("end", 0.0)) for d in seg_dicts if float(d.get("end", 0.0)) > 0]
        max_seg_end = max(end_times) if end_times else base_dur
        self._duration = max(base_dur, max_seg_end, self._source_tracks_end())
        self._duration_explicit = True
        if self._timeline is not None:
            self._timeline.duration = self._duration
            for t in self._timeline.tracks:
                if self._uses_legacy_source_layer(t):
                    for layer in t.layers:
                        layer.end = self._duration

        self._ensure_tracks_populated()
        self._invalidate_viewport_cache()
        self._redraw()

    def segment_index_for_layer_id(self, layer_id: str) -> int:
        """Return the canonical subtitle index for a timeline layer.

        Prefer the current layer metadata over the cache so a selection stays
        correct while TS1 is being rebuilt after an edit or project restore.
        """
        track, layer = self._find_layer_by_id(str(layer_id or ""))
        if layer is not None and (getattr(layer, "metadata", {}) or {}).get("secondary_subtitle"):
            return -1
        if layer is not None and self._is_subtitle_track(track):
            metadata = getattr(layer, "metadata", {}) or {}
            try:
                return int(metadata.get("_seg_index", getattr(layer, "z_index", -1)))
            except (TypeError, ValueError):
                pass
        return int(self._segment_indices.get(str(layer_id or ""), -1))

    def update_segment_timing(self, index, segments, *, blur_changed=False) -> bool:
        """Update an existing TS1 cue in place. Structural changes need set_segments."""
        if not self._timeline or not 0 <= index < len(segments):
            return False
        track = next((t for t in self._timeline.tracks if t.name == "TS1"), None)
        if not track or len(track.layers) != len(segments):
            return False
        pos = next((i for i, item in enumerate(track.layers) if item.metadata.get("_seg_index") == index), None)
        if pos is None or not isinstance(track.layers[pos], DubSubtitleLayer):
            return False
        layer = track.layers[pos]
        seg = segments[index]
        start, end = float(seg["start"]), float(seg["end"])
        if end > self._duration or (self._base_video_duration > 0 and self._duration > self._base_video_duration):
            return False
        seg["_seg_index"] = index
        layer.start, layer.end = start, end
        layer.metadata["row_index"] = int(seg.get("row_index", 0))
        layer.metadata["_seg_dict"] = {k: v for k, v in seg.items() if k != "text"}
        layer.text = str(seg.get("text", ""))
        layer.dub_text = str(seg.get("dubbing_vi") or seg.get("tts_text") or layer.text)
        # Preserve the measured voice end even when it exceeds the new cue end.
        # Layers are stored in chronological order even when cues on
        # different rows cross. Their canonical segment indices stay fixed.
        def order(item):
            return item.start, int(item.metadata.get("_seg_index", 0))

        if ((pos and order(track.layers[pos - 1]) > order(layer)) or
                (pos + 1 < len(track.layers) and order(track.layers[pos + 1]) < order(layer))):
            track.layers.pop(pos)
            track.layers.insert(bisect_right(track.layers, order(layer), key=order), layer)
        changed = {track.id}
        if blur_changed:
            changed.update(t.id for t in self._timeline.tracks if t.name == "B1")
        self._redraw(changed_tracks=changed)
        return True

    def update_subtitle_segment(self, index: int, segment: dict) -> bool:
        """Refresh one text/voice label without invalidating timing/layout."""
        for track in self._timeline.tracks if self._timeline else []:
            if not self._is_subtitle_track(track):
                continue
            for layer in track.layers:
                meta = getattr(layer, "metadata", {}) or {}
                if meta.get("secondary_subtitle") or meta.get("_seg_index") != index:
                    continue
                if float(segment.get("start", 0.)) != layer.start or float(segment.get("end", 0.)) != layer.end:
                    return False
                layer.text = str(segment.get("text", ""))
                if hasattr(layer, "dub_text"):
                    layer.dub_text = str(segment.get("dubbing_vi") or segment.get("tts_text") or layer.text)
                layer.metadata["_seg_dict"] = {key: value for key, value in segment.items() if key != "text"}
                layer.metadata["_tts_dirty"] = bool(segment.get("_tts_dirty", False))
                self._invalidate_viewport_cache()
                self.viewport().update()
                return True
        return False

    def set_highlighted_speaker(self, speaker: str = "") -> None:
        new_speaker = str(speaker or "").strip()
        if new_speaker == self._highlighted_speaker:
            return
        self._highlighted_speaker = new_speaker
        self._invalidate_viewport_cache()
        self.viewport().update()

    def _uses_legacy_source_layer(self, track) -> bool:
        return not self.source_tracks_edited and track.name in self.SOURCE_TRACK_NAMES

    def _source_tracks_end(self) -> float:
        if not self.source_tracks_edited or self._timeline is None:
            return 0.0
        media_end = max(
            (layer.end for track in self._timeline.tracks if track.name in self.SOURCE_TRACK_NAMES
             for layer in track.layers),
            default=0.0,
        )
        return TimeWarpService.media_to_timeline_time(media_end, self._video_time_warps) if media_end else 0.0

    def _source_bar_geometry(self, start: float, duration: float, plan) -> tuple[float, int, int]:
        end = start + duration
        if plan:
            start = TimeWarpService.media_to_timeline_time(start, plan)
            end = TimeWarpService.media_to_timeline_time(end, plan)
        pps = self.pixels_per_second
        start_px = round(start * pps)
        return start, self.CONTENT_LEFT_PAD + start_px, max(1, round(end * pps) - start_px)

    def _ensure_tracks_populated(self):
        if not self._timeline or self.source_tracks_edited:
            return
        from app.layers.audio import AudioLayer
        from app.layers.video import VideoLayer
        from app.layers.transform import Transform

        v1 = a1 = None
        for t in self._timeline.tracks:
            if t.name == "V1 Video":
                v1 = t
            elif t.name == "A1 Audio":
                a1 = t

        dur = self._duration
        if not self._duration_explicit or dur <= 0.0:
            for t in self._timeline.tracks:
                for l in t.layers:
                    dur = max(dur, l.end)
            self._duration = dur

        if v1 and not v1.layers:
            v1.layers.append(VideoLayer(
                name="V1 Video", source="",
                start=0.0, end=dur,
                transform=Transform(x=0, y=0, scale_x=1.0, scale_y=1.0),
            ))
        elif v1 and v1.layers:
            for l in v1.layers:
                l.end = dur

        if a1 and not a1.layers:
            a1.layers.append(AudioLayer(
                name="A1 Audio",
                source="",
                start=0.0, end=dur,
                volume=1.0,
            ))
        elif a1 and a1.layers:
            for l in a1.layers:
                l.end = dur

    def set_duration_ms(self, ms: int) -> None:
        new_dur = max(0, ms / 1000.0)
        old_dur = self._duration
        content_dur = self._source_tracks_end()
        if self._timeline:
            for t in self._timeline.tracks:
                if t.name not in ("V1 Video", "A1 Audio"):
                    for l in t.layers:
                        content_dur = max(content_dur, float(getattr(l, "end", 0.0) or 0.0))

        if new_dur > 0:
            self._duration = max(new_dur, content_dur)
            self._duration_explicit = True
        else:
            self._duration = max(content_dur, old_dur)

        if self._timeline is not None:
            self._timeline.duration = self._duration
            for t in self._timeline.tracks:
                if self._uses_legacy_source_layer(t):
                    for layer in t.layers:
                        layer.end = self._duration
                elif t.type == LayerType.MASK:
                    for layer in t.layers:
                        try:
                            prev_end = float(layer.end)
                        except Exception:
                            prev_end = 0.0
                        if prev_end <= 0 or abs(prev_end - old_dur) < 0.05:
                            layer.end = self._duration
        self._warp_timeline_spans_cache = None
        self._ensure_tracks_populated()
        self._invalidate_viewport_cache()
        self._redraw()

    set_duration = set_duration_ms

    def set_playing(self, playing: bool) -> None:
        self._playing = bool(playing)
        if self._playing:
            # Playback is review mode. Never carry an in-progress segment
            # drag/resize into it; seeking remains handled separately below.
            if self._drag_state is not None:
                self._invalidate_viewport_cache()
            self._drag_state = None
            self._selection_drag = None
            self._manual_subtitle_selection = False
            self._set_cursor_if_changed(Qt.ArrowCursor)
        if not playing:
            self._manual_navigation_active = False
            self._return_to_playhead_button.hide()
        self.viewport().update()

    def set_active_segment_index(self, index: int) -> None:
        if not self._timeline or len(self._selected_layer_ids) > 1:
            return
        request = (index, self._selected_layer_id, self._manual_subtitle_selection)
        if request == self._last_active_request:
            return
        self._last_active_request = request
        # Do not override a user-selected non-subtitle layer. The auto-select
        # is only meant to highlight the currently playing subtitle. If the
        # user has selected an audio/video/blur layer, leave it alone.
        current_id = str(self._selected_layer_id or "")
        if current_id:
            current_track = None
            for t in self._timeline.tracks:
                for l in t.layers:
                    if l.id == current_id:
                        current_track = t
                        break
                if current_track is not None:
                    break
            # If the previously selected layer no longer exists in the
            # timeline (e.g. a stale BlurLayer from a previous project),
            # clear the selection so the auto-select can proceed and the
            # inspector shows the correct card.
            if current_track is None:
                self._selected_layer_id = ""
                self._manual_subtitle_selection = False
                self._invalidate_viewport_cache()
            elif current_track.type not in (
                LayerType.SUBTITLE,
                LayerType.DUB_SUBTITLE,
            ):
                return
            elif self._manual_subtitle_selection:
                return
            elif current_track.name == "TS2":
                return
        for lid, idx in self._segment_indices.items():
            if idx == index:
                if self._selected_layer_id == lid:
                    return
                self._selected_layer_id = lid
                self._last_active_request = (index, lid, self._manual_subtitle_selection)
                self._invalidate_viewport_cache()
                self.viewport().update()
                return

    @property
    def playhead(self) -> float:
        return self._playhead

    @property
    def waveform_samples(self) -> list[float]:
        return self._waveform_samples

    @property
    def video_thumbnails(self) -> list[tuple[float, object]]:
        return self._video_thumbnails

    @property
    def _drag_mode(self) -> str | None:
        if hasattr(self, "_explicit_drag_mode") and self._explicit_drag_mode is not None:
            return self._explicit_drag_mode
        if self._drag_state and isinstance(self._drag_state, dict):
            return self._drag_state.get("type")
        return None

    @_drag_mode.setter
    def _drag_mode(self, val: str | None) -> None:
        self._explicit_drag_mode = val

    def set_waveform_data(self, samples: list, duration_s: float) -> None:
        normalized_samples = [
            max(0.0, min(1.0, float(value)))
            for value in (samples or [])
            if isinstance(value, (int, float))
        ]
        duration_s = max(0.0, float(duration_s or 0.0))
        if (
            duration_s == self._waveform_duration_s
            and normalized_samples == self._waveform_samples
            and (bool(normalized_samples) or self._waveform_detail_window is None)
        ):
            return
        self._waveform_samples = normalized_samples
        self._waveform_duration_s = duration_s
        if not normalized_samples:
            self._waveform_detail_window = None
        self._waveform_pixmap_cache = None
        self._waveform_clip_pixmap_cache.clear()
        self._waveform_tile_cache.clear()
        self._invalidate_viewport_cache()
        self.viewport().update()

    def set_waveform_detail_window(self, start_s: float, end_s: float, samples: list | None) -> None:
        if not samples or float(end_s) <= float(start_s):
            if self._waveform_detail_window is not None:
                self._waveform_detail_window = None
                self._waveform_pixmap_cache = None
                self._waveform_clip_pixmap_cache.clear()
                self._waveform_tile_cache.clear()
                self._invalidate_viewport_cache()
                self.viewport().update()
            return
        normalized = [
            max(0.0, min(1.0, float(v)))
            for v in samples
            if isinstance(v, (int, float))
        ]
        if not normalized:
            if self._waveform_detail_window is not None:
                self._waveform_detail_window = None
                self._waveform_pixmap_cache = None
                self._waveform_clip_pixmap_cache.clear()
                self._waveform_tile_cache.clear()
                self._invalidate_viewport_cache()
                self.viewport().update()
            return
        new_val = (max(0.0, float(start_s)), float(end_s), normalized)
        if self._waveform_detail_window == new_val:
            return
        self._waveform_detail_window = new_val
        self._waveform_pixmap_cache = None
        self._waveform_clip_pixmap_cache.clear()
        self._waveform_tile_cache.clear()
        self._invalidate_viewport_cache()
        self.viewport().update()

    def set_waveform(self, *args, **kwargs) -> None:
        """Alias for set_waveform_data."""
        return self.set_waveform_data(*args, **kwargs)

    def visible_time_range(self) -> tuple[float, float, float]:
        pps = max(0.001, float(getattr(self, "pixels_per_second", self.DEFAULT_PPS) or self.DEFAULT_PPS))
        scroll_x = self.horizontalScrollBar().value() if hasattr(self, "horizontalScrollBar") and self.horizontalScrollBar() is not None else 0
        view_w = self.viewport().width() if hasattr(self, "viewport") and self.viewport() is not None else 800
        start_s = max(0.0, (float(scroll_x) - self.CONTENT_LEFT_PAD) / pps)
        end_s = max(start_s, (float(scroll_x + max(0, view_w)) - self.CONTENT_LEFT_PAD) / pps)
        if self._duration > 0.0:
            start_s = min(start_s, self._duration)
            end_s = min(end_s, self._duration)
        return (start_s, end_s, pps)

    def visible_source_ranges(self, track_name: str, *, ahead=False) -> list[tuple[float, float]]:
        """Return source-media intervals represented by a track in the viewport."""
        start, end, _ = self.visible_time_range()
        if not self.source_tracks_edited or self._timeline is None:
            return [(start, end)]
        track = next((item for item in self._timeline.tracks if item.name == track_name), None)
        if track is None or not self.is_track_shown_on_timeline(track):
            return []
        if ahead:
            end = min(self._duration, end + max(0.0, end - start))
        plan = TimeWarpService.compile_plan(self._video_time_warps)
        media_start = TimeWarpService.timeline_to_media_time(start, plan)
        media_end = TimeWarpService.timeline_to_media_time(end, plan)
        ranges = []
        for layer in track.layers:
            if layer_source_id(layer) != PRIMARY_SOURCE_ID:
                continue
            clip_start, clip_end = max(layer.start, media_start), min(layer.end, media_end)
            if not layer.visible or clip_end < clip_start:
                continue
            source_start = float(layer.metadata.get("source_start", getattr(layer, "source_start", 0.0)))
            speed = layer_speed(layer)
            ranges.append((
                source_start + (clip_start - layer.start) * speed,
                source_start + (clip_end - layer.start) * speed,
            ))
        return ranges

    @staticmethod
    def _normalize_thumb_source_key(source_path: str) -> str:
        raw = str(source_path or "").strip()
        if not raw:
            return ""
        try:
            return os.path.normcase(os.path.abspath(raw))
        except Exception:
            return raw

    def _resolve_layer_source_path(self, layer, sid: str) -> str:
        source_path = str(getattr(layer, "source", "") or "")
        sources = getattr(self._timeline, "media_sources", None) if self._timeline is not None else None
        try:
            return resolve_source_path(sid, sources, default_path=source_path) or source_path
        except Exception:
            return source_path

    def set_source_video_thumbnails(self, source_path: str, thumbnails: list) -> None:
        key = self._normalize_thumb_source_key(source_path)
        if not key:
            return
        normalized = [
            (max(0.0, float(timestamp)), pixmap)
            for timestamp, pixmap in (thumbnails or [])
            if pixmap is not None and not getattr(pixmap, "isNull", lambda: True)()
        ]
        normalized.sort(key=lambda item: item[0])
        signature = [
            (timestamp, pixmap.cacheKey() if isinstance(pixmap, QPixmap) else id(pixmap))
            for timestamp, pixmap in normalized
        ]
        if not normalized:
            if key not in self._source_video_thumbnails:
                return
            self._source_video_thumbnails.pop(key, None)
            self._source_thumbnail_signatures.pop(key, None)
        else:
            if signature == self._source_thumbnail_signatures.get(key):
                return
            self._source_video_thumbnails[key] = normalized
            self._source_thumbnail_signatures[key] = signature
        self._thumbnails_pixmap_cache = None
        self._thumbnails_clip_pixmap_cache.clear()
        self._thumbnails_tile_cache.clear()
        self._invalidate_viewport_cache()
        self.viewport().update()

    def clear_source_video_thumbnails(self) -> None:
        if not self._source_video_thumbnails and not self._source_thumbnail_signatures:
            return
        self._source_video_thumbnails.clear()
        self._source_thumbnail_signatures.clear()
        self._thumbnails_pixmap_cache = None
        self._thumbnails_clip_pixmap_cache.clear()
        self._thumbnails_tile_cache.clear()
        self._invalidate_viewport_cache()
        self.viewport().update()

    def visible_secondary_video_ranges(self, *, ahead: bool = False) -> list[tuple[str, str, float, list[tuple[float, float]]]]:
        start, end, _ = self.visible_time_range()
        if self._timeline is None:
            return []
        tracks: list[tuple[object, bool]] = []
        for track_name, is_pip in (("V1 Video", False), ("P1 PiP", True)):
            track = next((item for item in self._timeline.tracks if item.name == track_name), None)
            if track is not None and self.is_track_shown_on_timeline(track):
                tracks.append((track, is_pip))
        if not tracks:
            return []
        if ahead:
            end = min(self._duration, end + max(0.0, end - start))
        plan = TimeWarpService.compile_plan(self._video_time_warps)
        media_start = TimeWarpService.timeline_to_media_time(start, plan)
        media_end = TimeWarpService.timeline_to_media_time(end, plan)
        media_sources = getattr(self._timeline, "media_sources", None)
        grouped: dict[str, list] = {}
        for track, is_pip in tracks:
            for layer in track.layers:
                if not layer.visible:
                    continue
                sid = layer_source_id(layer)
                if is_pip:
                    resolved = str(getattr(layer, "source", "") or "").strip()
                    if not (resolved and os.path.isfile(resolved)):
                        continue
                else:
                    if sid == PRIMARY_SOURCE_ID:
                        continue
                    resolved = self._resolve_layer_source_path(layer, sid)
                    if not (resolved and os.path.isfile(resolved)):
                        continue
                clip_start = max(layer.start, media_start)
                clip_end = min(layer.end, media_end)
                if clip_end < clip_start:
                    continue
                metadata = getattr(layer, "metadata", {}) or {}
                source_start = float(metadata.get("source_start", getattr(layer, "source_start", 0.0)))
                speed = layer_speed(layer)
                if is_pip:
                    src_dur = 0.0
                    if isinstance(media_sources, dict):
                        if isinstance(media_sources.get(sid), dict):
                            src_dur = float(media_sources.get(sid, {}).get("duration", 0.0) or 0.0)
                        if src_dur <= 0.0:
                            resolved_key = self._normalize_thumb_source_key(resolved)
                            for source_entry in media_sources.values():
                                if not isinstance(source_entry, dict):
                                    continue
                                candidate = str(source_entry.get("path") or "")
                                if candidate and self._normalize_thumb_source_key(candidate) == resolved_key:
                                    src_dur = float(source_entry.get("duration", 0.0) or 0.0)
                                    break
                elif (
                    isinstance(media_sources, dict)
                    and isinstance(media_sources.get(sid), dict)
                ):
                    src_dur = float(media_sources.get(sid, {}).get("duration", 0.0) or 0.0)
                else:
                    src_dur = 0.0
                norm_key = self._normalize_thumb_source_key(resolved)
                group = grouped.get(norm_key)
                if group is None:
                    group = [sid, resolved, src_dur, []]
                    grouped[norm_key] = group
                elif group[2] <= 0.0 and src_dur > 0.0:
                    group[2] = src_dur
                group[3].append((
                    source_start + (clip_start - layer.start) * speed,
                    source_start + (clip_end - layer.start) * speed,
                ))
        result = []
        for sid, resolved, src_dur, ranges in grouped.values():
            if src_dur <= 0.0 and ranges:
                src_dur = max(b for _, b in ranges)
            result.append((sid, resolved, float(src_dur), ranges))
        return result

    def visible_waveform_source_range(self) -> tuple[float, float]:
        ranges = self.visible_source_ranges("A1 Audio")
        if not ranges:
            return 0.0, 0.0
        start, end = min(a for a, _ in ranges), max(b for _, b in ranges)
        if end - start <= 90.0:
            return start, end
        return max(ranges, key=lambda interval: interval[1] - interval[0])

    def set_video_thumbnails(self, thumbnails: list) -> None:
        normalized = [
            (max(0.0, float(timestamp)), pixmap)
            for timestamp, pixmap in (thumbnails or [])
            if pixmap is not None and not getattr(pixmap, "isNull", lambda: True)()
        ]
        normalized.sort(key=lambda item: item[0])
        # Qt changes the cache key when pixels change, even on the same QPixmap.
        signature = [
            (timestamp, pixmap.cacheKey() if isinstance(pixmap, QPixmap) else id(pixmap))
            for timestamp, pixmap in normalized
        ]
        if signature == self._thumbnail_signature:
            return
        self._video_thumbnails = normalized
        self._thumbnail_signature = signature
        self._thumbnails_pixmap_cache = None
        self._thumbnails_clip_pixmap_cache.clear()
        self._thumbnails_tile_cache.clear()
        self._invalidate_viewport_cache()
        self.viewport().update()

    def set_video_source(self, path: str, duration_s: float) -> None:
        from app.layers.sync_bridge import ensure_v1_a1_tracks
        if not self._timeline:
            self._init_default_tracks()
        if duration_s <= 0:
            duration_s = self._probe_video_duration(path)
        if duration_s > 0:
            slider = getattr(self.window(), "audio_a1_volume_slider", None)
            if not self.source_tracks_edited:
                ensure_v1_a1_tracks(self._timeline, path, duration_s,
                                    original_volume=slider.value() if slider is not None else 50.0)
            self._base_video_duration = float(duration_s)
            content_dur = self._source_tracks_end()
            if self._timeline:
                for t in self._timeline.tracks:
                    if t.name not in ("V1 Video", "A1 Audio"):
                        for l in t.layers:
                            content_dur = max(content_dur, float(getattr(l, "end", 0.0) or 0.0))
            self._duration = max(float(duration_s), content_dur)
            self._duration_explicit = True
            # Keep the Timeline model's duration in sync so layers that
            # span the whole video (Mask track) use the real length.
            self._timeline.duration = self._duration
            for t in self._timeline.tracks:
                if self._uses_legacy_source_layer(t):
                    for layer in t.layers:
                        layer.end = self._duration
        self._redraw()

    @staticmethod
    def _probe_video_duration(path: str) -> float:
        if not path or not os.path.exists(path):
            return 0.0
        try:
            import av
            c = av.open(path)
            dur = float(c.duration) / 1000000.0 if c.duration is not None else 0.0
            c.close()
            if dur > 0.0:
                return dur
        except Exception:
            pass

        try:
            import subprocess
            from app.video_processor import _ffprobe_path
            ffprobe = _ffprobe_path()
            if not os.path.exists(ffprobe):
                return 0.0
            result = subprocess.run(
                [ffprobe, "-v", "error", "-show_entries", "format=duration",
                 "-of", "csv=p=0", path],
                capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30,
                **subprocess_hidden_kwargs(),
            )
            if result.returncode == 0:
                return float(result.stdout.strip() or 0)
        except Exception:
            pass
        return 0.0

    @property
    def duration(self) -> int:
        return int(self._duration * 1000)

    def enable_add_layer_button(self) -> None:
        self._has_add_btn = True

    def sync_blur_regions(self, blur_regions: list[dict] | None) -> None:
        from app.layers.sync_bridge import sync_blur_regions_to_layers
        if not self._timeline:
            self._init_default_tracks()
        sync_blur_regions_to_layers(self._timeline, blur_regions)
        self._redraw()

    def sync_tts_track(self, voice_track_path: str, duration: float = 0.0, segments: list | None = None) -> None:
        from app.layers.sync_bridge import sync_tts_to_dub_subtitle_layers
        if not self._timeline:
            self._init_default_tracks()
        sync_tts_to_dub_subtitle_layers(
            self._timeline, voice_track_path, segments=segments
        )
        # Register track height (adapts to the number of layers)
        for t in self._timeline.tracks:
            if t.id not in self._track_heights:
                self._track_heights[t.id] = self._compute_track_height(t)
        self._redraw()

    # ---- End legacy API ----

    def set_playhead(self, seconds: float) -> None:
        max_dur = float(getattr(self, "_duration", 0.0) or 0.0)
        if max_dur > 0.0:
            seconds = max(0.0, min(float(seconds), max_dur))
        else:
            seconds = max(0.0, float(seconds))
        self._playhead = seconds
        self._follow_playhead_during_playback()
        viewport = self.viewport()
        if viewport:
            scroll_x = self.horizontalScrollBar().value() if self.horizontalScrollBar() else 0
            cur_px = self.CONTENT_LEFT_PAD + int(seconds * self.pixels_per_second) - scroll_x
            last_px = getattr(self, "_last_playhead_px", None)
            if last_px is None or cur_px != last_px:
                self._last_playhead_px = cur_px
                viewport.update()
        self.playheadMoved.emit(seconds)

    def selection_range(self):
        return self._selection_range

    def set_range_action_busy(self, busy: bool) -> None:
        self._range_action_busy = bool(busy)

    def _selection_edge_at(self, x: float, scroll_x: int) -> str | None:
        if not self._selection_range:
            return None
        start, end = self._selection_range
        start_x = self.CONTENT_LEFT_PAD + start * self.pixels_per_second - scroll_x
        end_x = self.CONTENT_LEFT_PAD + end * self.pixels_per_second - scroll_x
        if abs(x - start_x) <= 8:
            return "start"
        if abs(x - end_x) <= 8:
            return "end"
        return None

    def _in_range_context_region(self, pos, scroll_x: int) -> bool:
        if not self._selection_range:
            return False
        if pos.y() < self.RULER_HEIGHT:
            return True
        start, end = self._selection_range
        start_x = self.CONTENT_LEFT_PAD + start * self.pixels_per_second - scroll_x
        end_x = self.CONTENT_LEFT_PAD + end * self.pixels_per_second - scroll_x
        return start_x - 2 <= pos.x() <= end_x + 2

    def _create_context_menu(self) -> QMenu:
        menu = QMenu(self)
        menu.setObjectName("timelineContextMenu")
        menu.setStyleSheet(self._CONTEXT_MENU_STYLESHEET)
        return menu

    def _build_range_context_menu(self) -> QMenu:
        menu = self._create_context_menu()
        can_edit = not self._playing
        has_range = self._selection_range is not None
        if not has_range:
            return menu
        split_action = menu.addAction(t("Split"))
        split_action.setEnabled(can_edit and getattr(self, "split_action_enabled", lambda: False)())
        split_action.triggered.connect(lambda _checked=False: self.splitRequested.emit())
        retranscribe_action = menu.addAction(t("Retranscribe Range"))
        retranscribe_action.setEnabled(can_edit and has_range and not self._range_action_busy)
        retranscribe_action.triggered.connect(lambda _checked=False: self.retranscribeRangeRequested.emit())
        extend_action = menu.addAction(t("Extend Video"))
        extend_action.setEnabled(can_edit and has_range)
        extend_action.triggered.connect(lambda _checked=False: self.extendRangeRequested.emit())
        menu.addSeparator()
        clear_action = menu.addAction(t("Clear Range"))
        clear_action.setShortcut("Esc")
        clear_action.setEnabled(can_edit)
        clear_action.triggered.connect(lambda _checked=False: self.clear_selection_range())
        return menu

    def _track_at_pos(self, pos):
        if not self._timeline:
            return None
        click_y = pos.y() + self.verticalScrollBar().value()
        y = self.RULER_HEIGHT
        for track in self._timeline.tracks:
            if not self.is_track_shown_on_timeline(track):
                continue
            th = self._track_heights.get(track.id, self.TRACK_DEFAULT_H)
            if y <= click_y <= y + th:
                return track
            y += th
        return None

    def _invoke_window_method(self, name: str) -> None:
        host = self.window()
        callback = getattr(host, name, None) if host is not None else None
        if not callable(callback):
            gui = getattr(self, "gui", None)
            callback = getattr(gui, name, None) if gui is not None else None
        if callable(callback):
            callback()

    def _build_source_track_context_menu(self) -> QMenu:
        menu = self._create_context_menu()
        add_action = menu.addAction(t("Add Video Clip…"))
        add_action.triggered.connect(
            lambda _checked=False: self._invoke_window_method("add_video_clip_to_timeline")
        )
        relink_action = menu.addAction(t("Relink Source…"))
        relink_action.triggered.connect(
            lambda _checked=False: self._invoke_window_method("relink_selected_source_clip")
        )
        menu.addSeparator()
        copy_action = menu.addAction(t("Copy Clip"))
        copy_action.triggered.connect(
            lambda _checked=False: self._invoke_window_method("copy_selected_source_clips")
        )
        duplicate_action = menu.addAction(t("Duplicate Clip"))
        duplicate_action.triggered.connect(
            lambda _checked=False: self._invoke_window_method("duplicate_selected_source_clips")
        )
        paste_action = menu.addAction(t("Paste at Playhead"))
        paste_action.triggered.connect(
            lambda _checked=False: self._invoke_window_method("paste_source_clips_at_playhead")
        )
        ripple_delete_action = menu.addAction(t("Ripple Delete"))
        ripple_delete_action.triggered.connect(
            lambda _checked=False: self._invoke_window_method("ripple_delete_selected_source_clips")
        )
        menu.addSeparator()
        speed_action = menu.addAction(t("Clip Speed…"))
        speed_action.triggered.connect(
            lambda _checked=False: self._invoke_window_method("edit_selected_source_clip_speed")
        )
        volume_action = menu.addAction(t("Clip Volume…"))
        volume_action.triggered.connect(
            lambda _checked=False: self._invoke_window_method("edit_selected_source_clip_volume")
        )
        transform_action = menu.addAction(t("Clip Transform…"))
        transform_action.triggered.connect(
            lambda _checked=False: self._invoke_window_method("edit_selected_source_clip_transform")
        )
        freeze_action = menu.addAction(t("Insert Freeze Frame"))
        freeze_action.triggered.connect(
            lambda _checked=False: self._invoke_window_method("insert_freeze_frame_at_playhead")
        )
        insert_clip_action = menu.addAction(t("Insert Clip at Playhead…"))
        insert_clip_action.triggered.connect(
            lambda _checked=False: self._invoke_window_method("insert_video_clip_at_playhead")
        )
        replace_source_action = menu.addAction(t("Replace Clip Source…"))
        replace_source_action.triggered.connect(
            lambda _checked=False: self._invoke_window_method("replace_selected_source_clip_source")
        )
        menu.addSeparator()
        transition_action = menu.addAction(t("Clip Transition…"))
        transition_action.triggered.connect(
            lambda _checked=False: self._invoke_window_method("edit_selected_source_clip_transition")
        )
        pip_action = menu.addAction(t("Add PiP Clip…"))
        pip_action.triggered.connect(
            lambda _checked=False: self._invoke_window_method("add_pip_clip_to_timeline")
        )
        return menu

    def contextMenuEvent(self, event) -> None:
        pos = event.pos()
        scroll_x = self.horizontalScrollBar().value()
        if not self._in_range_context_region(pos, scroll_x):
            track = self._track_at_pos(pos)
            if track is not None and track.name in self.SOURCE_TRACK_NAMES:
                scroll_y = self.verticalScrollBar().value()
                hit_id = self._hit_test_layer(pos, scroll_x, scroll_y)
                if hit_id and hit_id not in self._selected_layer_ids:
                    self.select_layer(hit_id)
                    self.layerSelected.emit(hit_id)
                menu = self._build_source_track_context_menu()
                menu.exec(event.globalPos())
                menu.deleteLater()
                event.accept()
                return
            super().contextMenuEvent(event)
            return
        menu = self._build_range_context_menu()
        menu.exec(event.globalPos())
        menu.deleteLater()
        event.accept()

    def set_selection_range(self, start: float, end: float) -> None:
        start, end = sorted((max(0.0, float(start)), min(self._duration, float(end))))
        if end - start < self.MIN_DUR:
            self.clear_selection_range()
            return
        self._selection_range = (start, end)
        self.selectionRangeChanged.emit(start, end)
        self.viewport().update()

    def clear_selection_range(self) -> None:
        if self._selection_range is None:
            return
        self._selection_range = None
        self.selectionRangeCleared.emit()
        self.viewport().update()

    def set_position(self, ms: int) -> None:
        if self._selection_drag is not None and self._selection_drag.get("mode") == "scrub":
            return
        self.set_playhead(ms / 1000.0)

    def _follow_playhead_during_playback(self) -> None:
        """Keep a playing playhead comfortably inside the visible timeline.

        This only moves the horizontal viewport; it never seeks media or
        changes timeline content. The short scrollbar animation avoids abrupt
        jumps once the playhead reaches the right-side follow threshold.
        """
        if not self._playing:
            return
        if self._manual_navigation_active:
            self._update_return_to_playhead_button()
            return
        viewport = self.viewport()
        scroll_bar = self.horizontalScrollBar()
        if viewport is None or scroll_bar is None:
            return
        view_width = max(1, viewport.width())
        playhead_x = self.CONTENT_LEFT_PAD + self._playhead * self.pixels_per_second - scroll_bar.value()
        follow_threshold = view_width * 0.78
        if playhead_x <= follow_threshold:
            return
        target = int(self.CONTENT_LEFT_PAD + self._playhead * self.pixels_per_second - view_width * 0.70)
        target = max(scroll_bar.minimum(), min(target, scroll_bar.maximum()))
        if target <= scroll_bar.value():
            return
        if self._playhead_follow_animation.state() == QAbstractAnimation.Running:
            self._playhead_follow_animation.stop()
        self._playhead_follow_animation.setStartValue(scroll_bar.value())
        self._playhead_follow_animation.setEndValue(target)
        self._playhead_follow_animation.start()

    def _begin_manual_navigation(self) -> None:
        if not self._playing:
            return
        if self._playhead_follow_animation.state() == QAbstractAnimation.Running:
            self._playhead_follow_animation.stop()
        self._manual_navigation_active = True
        self._update_return_to_playhead_button()

    def _on_horizontal_scroll_action(self, _action: int) -> None:
        # Scrollbar arrows, page clicks, keyboard navigation, and dragging
        # all enter the same playback-only manual navigation mode.
        self._begin_manual_navigation()

    def _update_return_to_playhead_button(self) -> None:
        button = self._return_to_playhead_button
        viewport = self.viewport()
        if not self._manual_navigation_active or not self._playing or viewport is None:
            button.hide()
            return
        playhead_x = self.CONTENT_LEFT_PAD + self._playhead * self.pixels_per_second - self.horizontalScrollBar().value()
        is_visible = 0 <= playhead_x <= viewport.width()
        if is_visible:
            button.hide()
            return
        button.adjustSize()
        button.move(
            max(6, viewport.width() - button.width() - 10),
            self.RULER_HEIGHT + 6,
        )
        button.show()
        button.raise_()

    def _return_to_playhead(self) -> None:
        viewport = self.viewport()
        if viewport is None:
            return
        scroll_bar = self.horizontalScrollBar()
        target = int(self.CONTENT_LEFT_PAD + self._playhead * self.pixels_per_second - viewport.width() * 0.70)
        target = max(scroll_bar.minimum(), min(target, scroll_bar.maximum()))
        self._manual_navigation_active = False
        self._return_to_playhead_button.hide()
        if self._playhead_follow_animation.state() == QAbstractAnimation.Running:
            self._playhead_follow_animation.stop()
        self._playhead_follow_animation.setStartValue(scroll_bar.value())
        self._playhead_follow_animation.setEndValue(target)
        self._playhead_follow_animation.start()

    def set_voice_sync_mode(self, mode: str) -> None:
        """Update the active voice-timing sync mode and re-stack the
        tracks. Timeline Priority disables row stacking because the
        audio is always cut to the segment window.
        """
        mode_key = (mode or "").strip()
        if mode_key == self._voice_sync_mode:
            return
        self._voice_sync_mode = mode_key
        self._redraw()

    def _effective_min_pps(self) -> float:
        """Dynamic minimum pixels-per-second to allow fitting and zooming out on long media."""
        if self._duration <= 0.0:
            return float(self.MIN_PPS)
        viewport_w = (self.viewport().width() - self.CONTENT_LEFT_PAD - 40) if self.viewport() else 800
        viewport_w = max(200, viewport_w)
        fit_pps = viewport_w / max(1.0, self._duration)
        return max(0.001, min(float(self.MIN_PPS), fit_pps))

    def _apply_zoom(self, new_pps: float, *, anchor_x: float | None = None, scroll_to_zero: bool = False) -> None:
        old_pps = max(0.001, float(self.pixels_per_second))
        sb = self.horizontalScrollBar() if hasattr(self, "horizontalScrollBar") else None
        anchor_time = 0.0
        if anchor_x is not None and sb is not None:
            anchor_time = max(0.0, (float(anchor_x) + sb.value() - self.CONTENT_LEFT_PAD) / old_pps)
        self.pixels_per_second = new_pps
        self._refresh_scene_bounds_for_viewport()
        if sb is not None:
            if scroll_to_zero:
                sb.setValue(0)
            elif anchor_x is not None:
                target_scroll = int(round(self.CONTENT_LEFT_PAD + anchor_time * float(self.pixels_per_second) - float(anchor_x)))
                sb.setValue(max(sb.minimum(), min(target_scroll, sb.maximum())))
        self.zoomChanged.emit(self.zoom_percent())

    def zoom_in(self, *, anchor_x: float | None = None) -> None:
        new_pps = min(float(self.MAX_PPS), self.pixels_per_second * 1.25)
        new_pps = round(new_pps, 4) if new_pps < 1.0 else max(1, int(round(new_pps)))
        self._apply_zoom(new_pps, anchor_x=anchor_x)

    def zoom_out(self, *, anchor_x: float | None = None) -> None:
        min_pps = self._effective_min_pps()
        new_pps = max(min_pps, self.pixels_per_second * 0.8)
        new_pps = round(new_pps, 4) if new_pps < 1.0 else max(1, int(round(new_pps)))
        self._apply_zoom(new_pps, anchor_x=anchor_x)

    def fit_timeline(self) -> None:
        if self._duration > 0.0:
            viewport = self.viewport()
            viewport_w = (viewport.width() - self.CONTENT_LEFT_PAD - 50) if viewport else 800
            viewport_w = max(200, viewport_w)
            target_pps = max(0.001, min(float(self.MAX_PPS), viewport_w / self._duration))
            new_pps = round(target_pps, 4) if target_pps < 1.0 else max(1, int(round(target_pps)))
            self._apply_zoom(new_pps, scroll_to_zero=True)
        else:
            self._apply_zoom(self.pixels_per_second)

    def toggle_fit_or_reset_zoom(self) -> None:
        if self._duration <= 0.0:
            self.reset_zoom()
            return
        viewport = self.viewport()
        viewport_w = (viewport.width() - self.CONTENT_LEFT_PAD - 50) if viewport else 800
        viewport_w = max(200, viewport_w)
        fit_pps = max(0.001, min(float(self.MAX_PPS), viewport_w / self._duration))
        # If currently within 15% of fit PPS, toggle back to 100% default zoom
        if abs(self.pixels_per_second - fit_pps) < 0.15 * max(0.001, fit_pps):
            self.reset_zoom()
        else:
            self.fit_timeline()

    def reset_zoom(self) -> None:
        self._apply_zoom(self.DEFAULT_PPS)

    def zoom_percent(self) -> int:
        return max(1, int(round(self.pixels_per_second / self.DEFAULT_PPS * 100)))

    @property
    def _selected_layer_id(self) -> str:
        return self._primary_selected_layer_id

    @_selected_layer_id.setter
    def _selected_layer_id(self, layer_id: str) -> None:
        self._primary_selected_layer_id = layer_id
        self._selected_layer_ids.clear()
        if layer_id:
            self._selected_layer_ids.add(layer_id)

    def select_layer(self, layer_id: str) -> None:
        self._selected_layer_id = layer_id
        track, _layer = self._find_layer_by_id(layer_id)
        self._manual_subtitle_selection = bool(
            layer_id and track is not None and self._is_subtitle_track(track)
        )
        self._invalidate_viewport_cache()
        self.viewport().update()

    def reveal_position(self, seconds: float, layer_id: str = "") -> None:
        """Reveal an explicit navigation target without seeking or rebuilding layout."""
        if self._data_only or not math.isfinite(seconds):
            return
        viewport = self.viewport()
        self._playhead_follow_animation.stop()
        self._manual_navigation_active = False
        self._return_to_playhead_button.hide()
        scroll_x = self.horizontalScrollBar()
        x = self.CONTENT_LEFT_PAD + max(0., seconds) * self.pixels_per_second
        margin = min(24, viewport.width() // 4)
        if not margin <= x - scroll_x.value() <= viewport.width() - margin:
            scroll_x.setValue(round(x - viewport.width() * .25))

        track, layer = self._find_layer_by_id(layer_id)
        if layer is None or not layer.visible or not self.is_track_shown_on_timeline(track):
            return
        top = self.RULER_HEIGHT
        for candidate in self._timeline.tracks:
            if not self.is_track_shown_on_timeline(candidate):
                continue
            height = self._track_heights.get(candidate.id, self.TRACK_DEFAULT_H)
            if candidate.id == track.id:
                break
            top += height
        if self._should_overlap_stack(track):
            row = self._track_overlap_layout(track)[0].get(str(layer.id), 0)
            top += 4 + row * self.CHILD_TRACK_H
            height = self.CHILD_TRACK_H - 8
        scroll_y = self.verticalScrollBar()
        visible_top = scroll_y.value() + self.RULER_HEIGHT + 4
        visible_bottom = scroll_y.value() + viewport.height() - 4
        if top < visible_top:
            scroll_y.setValue(round(top - self.RULER_HEIGHT - 4))
        elif top + height > visible_bottom:
            available = max(1, viewport.height() - self.RULER_HEIGHT - 8)
            if height > available:
                scroll_y.setValue(round(top - self.RULER_HEIGHT - 4))
            else:
                scroll_y.setValue(round(top + height - viewport.height() + 4))

    @contextmanager
    def batch_update(self):
        """Finish related model updates before calculating layout once."""
        self._batch_depth += 1
        try:
            yield
        finally:
            self._batch_depth -= 1
            if not self._batch_depth and self._redraw_pending:
                self._redraw_pending = False
                self._redraw()

    def refresh_track_appearance(self):
        """Refresh badges/labels without discarding cue geometry."""
        self._invalidate_viewport_cache()
        self.layoutChanged.emit()
        self.viewport().update()

    def redraw_track(self, track):
        self._redraw(changed_tracks={track.id})

    def _redraw(self, *, changed_tracks=None) -> None:
        self._last_active_request = None
        if self._batch_depth:
            self._redraw_pending = True
            return
        if self._data_only:
            return
        if not self._timeline:
            return
        self._invalidate_viewport_cache()
        if changed_tracks is None:
            self._overlap_layout_cache.clear()
            self._track_viewport_index_cache.clear()
            self._overlap_row_assignments.clear()
        else:
            for track_id in changed_tracks:
                self._overlap_layout_cache.pop(track_id, None)
                self._track_viewport_index_cache.pop(track_id, None)
                self._overlap_row_assignments.pop(str(track_id), None)
        tl = self._timeline
        if tl.overlay_order and changed_tracks is None:
            from app.layers.stack import sync_overlay_rows
            sync_overlay_rows(tl)
        tracks = [t for t in tl.tracks if self.is_track_shown_on_timeline(t)]
        # Recompute each track's height based on its layer count so
        # tracks with more layers (e.g. multiple blur regions) expand.
        for t in tracks:
            self._track_heights[t.id] = self._compute_track_height(t)
        # The ruler is painted as a sticky viewport overlay. Reserve one
        # additional ruler-height in the scene so QGraphicsView's vertical
        # scrollbar does not count that covered area as usable track space.
        # Without this, the final track stops underneath the horizontal
        # scrollbar and cannot be clicked even after scrolling to the end.
        total_h = self.RULER_HEIGHT * 2 + sum(
            self._track_heights.get(t.id, self.TRACK_DEFAULT_H) for t in tracks
        )
        content_w = int(round(self._duration * self.pixels_per_second))
        view_w = self.viewport().width() if self.viewport() else 800
        scene_w = max(self.CONTENT_LEFT_PAD + content_w + 50, view_w)
        self._scene.setSceneRect(0, 0, scene_w, total_h)
        self.layoutChanged.emit()
        self.viewport().update()

    def _refresh_scene_bounds_for_viewport(self) -> None:
        if self._data_only:
            return
        """Refresh scroll extents after a pure widget resize.

        Track/layer data has not changed in this path, so preserve the costly
        overlap-row cache used by long subtitle tracks.  Only the scene bounds
        and viewport paint need updating.
        """
        if not self._timeline:
            return
        tracks = [t for t in self._timeline.tracks if self.is_track_shown_on_timeline(t)]
        total_h = self.RULER_HEIGHT * 2 + sum(
            self._track_heights.get(t.id, self.TRACK_DEFAULT_H) for t in tracks
        )
        content_w = int(round(self._duration * self.pixels_per_second))
        view_w = self.viewport().width() if self.viewport() else 800
        scene_w = max(self.CONTENT_LEFT_PAD + content_w + 50, view_w)
        self._scene.setSceneRect(0, 0, scene_w, total_h)
        self._invalidate_viewport_cache()
        self.viewport().update()

    def _compute_duration(self, timeline: Timeline) -> float:
        dur = 0.0
        for track in timeline.tracks:
            for layer in track.layers:
                dur = max(dur, float(getattr(layer, "end", 0.0) or 0.0))
        return max(dur, 10.0)

    def _rebuild_track_heights(self) -> None:
        if not self._timeline:
            return
        self._overlap_layout_cache.clear()
        self._track_viewport_index_cache.clear()
        for track in self._timeline.tracks:
            self._track_heights[track.id] = self._compute_track_height(track)

    @staticmethod
    def _layer_effective_end(layer) -> float:
        try:
            layer_end = float(getattr(layer, "end", 0.0) or 0.0)
        except (TypeError, ValueError):
            layer_end = 0.0
        meta = getattr(layer, "metadata", None)
        if isinstance(meta, dict):
            raw_ae = meta.get("_audio_end")
            if raw_ae is not None:
                try:
                    layer_end = max(layer_end, float(raw_ae))
                except (TypeError, ValueError):
                    pass
        return layer_end

    def _track_overlap_layout(self, track):
        cached_layout = self._overlap_layout_cache.get(track.id)
        if cached_layout is None:
            visible_layers = [layer for layer in track.layers if layer.visible]
            # Sort by start time for proper overlap detection. This is
            # deliberately cached: doing it for a long TS1 on every
            # playhead repaint was a major source of stutter.
            visible_layers_sorted = sorted(
                visible_layers, key=lambda layer: float(getattr(layer, "start", 0.0))
            )
            if self._is_region_track(track):
                # Overlay clips have no user-assigned rows. Reuse the
                # lowest free row even after a previous overlap disappears.
                from heapq import heappop, heappush
                busy, free, layer_rows = [], [], []
                cached_num_rows = 0
                for layer in visible_layers_sorted:
                    while busy and busy[0][0] <= layer.start:
                        heappush(free, heappop(busy)[1])
                    if free:
                        row = heappop(free)
                    else:
                        row = cached_num_rows
                        cached_num_rows += 1
                    layer_rows.append(row)
                    end = layer.end if layer.end > layer.start else float("inf")
                    heappush(busy, (end, row))
            else:
                layer_rows, cached_num_rows = self._compute_overlap_rows(visible_layers_sorted, track_id=track.id)
            # ``list.index(layer)`` inside the draw loop made subtitle-
            # track painting quadratic. Precompute the assignment once.
            layer_row_by_id = {
                str(getattr(layer, "id", "")): row
                for layer, row in zip(visible_layers_sorted, layer_rows)
            }
            if self._is_region_track(track):
                self._overlap_row_assignments[str(track.id)] = layer_row_by_id.copy()
            sorted_starts = [float(getattr(layer, "start", 0.0) or 0.0)
                             for layer in visible_layers_sorted]
            prefix_max_ends: list[float] = []
            max_end = float("-inf")
            for layer in visible_layers_sorted:
                max_end = max(max_end, self._layer_effective_end(layer))
                prefix_max_ends.append(max_end)
            cached_layout = (
                layer_row_by_id,
                max(1, cached_num_rows),
                visible_layers_sorted,
                sorted_starts,
                prefix_max_ends,
            )
            self._overlap_layout_cache[track.id] = cached_layout
        return cached_layout

    def _compute_track_height(self, track) -> int:
        """Size stacked tracks by simultaneous visible clips."""
        base = int(getattr(track, "height", None) or self.TRACK_DEFAULT_H)
        if self._should_overlap_stack(track):
            num_rows = self._track_overlap_layout(track)[1]
            return self.CHILD_TRACK_H * max(1, num_rows)
        return base

    @staticmethod
    def _is_region_track(track) -> bool:
        """Overlay clips can overlap freely; their rows are purely visual."""
        if track.type in (LayerType.SUBTITLE, LayerType.DUB_SUBTITLE):
            return False
        prefix = (track.name or "").lower().split(" ")[0]
        return prefix in ("b1", "l1", "m1", "t1") or track.type in (
            LayerType.BLUR, LayerType.MASK, LayerType.TEXT
        )

    @staticmethod
    def _is_subtitle_track(track) -> bool:
        track_type = getattr(track, "type", None)
        if track_type in (LayerType.SUBTITLE, LayerType.DUB_SUBTITLE):
            return True
        return any(
            getattr(l, "type", None) in (LayerType.SUBTITLE, LayerType.DUB_SUBTITLE)
            for l in getattr(track, "layers", [])
        )

    @staticmethod
    def _is_dub_track(track) -> bool:
        # Legacy A2 Dub name prefix kept for projects that still have
        # a separate audio track from the old two-track layout.
        name = (track.name or "").lower()
        prefix = name.split(" ")[0] if name else ""
        if prefix == "a2":
            return True
        return False

    def _should_overlap_stack(self, track) -> bool:
        """True for tracks whose overlapping layers should stack vertically
        inside the same track. The new TS1 DubSubtitle layout inherits
        the stacking; legacy A2 Dub still does.

        In Timeline Priority mode the audio is always cut to the
        segment window, so no two layers can overlap in audio time.
        Stacking is disabled and the track collapses to a single row.
        """
        is_subtitle = self._is_subtitle_track(track)
        if is_subtitle:
            sync_mode = (self._voice_sync_mode or "").strip().lower()
            if sync_mode == "timeline priority":
                return False
        return is_subtitle or self._is_dub_track(track) or self._is_region_track(track)

    def _apply_track_ripple_preview(self, track, layer, proposed_start: float, duration: float, drag: dict) -> float:
        """Slide downstream unlocked layers on the same track during a ripple drag."""
        snap = drag.get("ripple_snapshot") or {}
        for other, orig_s, orig_e in snap.values():
            other.start, other.end = orig_s, orig_e
        new_start = max(0.0, proposed_start)
        prev_end = drag.get("prev_end")
        if prev_end is not None and not self._is_region_track(track):
            new_start = max(new_start, float(prev_end))
        new_end = new_start + duration
        eps = 0.0005
        push = 0.0
        anchor = None
        for other, orig_s, orig_e in snap.values():
            if new_start < orig_e - eps and new_end > orig_s + eps:
                overlap = round(new_end - orig_s, 3)
                if overlap > eps:
                    push = max(push, overlap)
                    anchor = orig_s if anchor is None else min(anchor, orig_s)
        if push > eps and anchor is not None:
            # Never push a locked downstream layer; clamp flush against it instead.
            for other, orig_s, _orig_e in snap.values():
                if orig_s >= anchor - eps and bool(getattr(other, "locked", False)):
                    new_start = max(0.0, min(new_start, orig_s - duration))
                    drag["ripple_push"] = 0.0
                    drag["ripple_anchor"] = None
                    return new_start
            for other, orig_s, orig_e in snap.values():
                if orig_s >= anchor - eps:
                    other.start = round(orig_s + push, 3)
                    other.end = round(orig_e + push, 3)
            drag["ripple_push"] = push
            drag["ripple_anchor"] = anchor
            self._overlap_layout_cache.pop(track.id, None)
            self._track_viewport_index_cache.pop(track.id, None)
        else:
            drag["ripple_push"] = 0.0
            drag["ripple_anchor"] = None
        return round(new_start, 3)

    def _compute_overlap_rows(self, visible_layers, track_id=""):
        """Greedy overlap-aware row assignment.

        Returns (layer_rows, num_rows) where layer_rows is a list of
        row indices (0-based) in the same order as visible_layers.
        Dynamically allocates as many rows as needed to represent true
        concurrent overlapping segments without hardcoded limits.
        A new row is started only when a layer overlaps with every
        existing row's last segment. Used for subtitle tracks so
        overlapping Sub N layers stack vertically inside the same TS1
        track, mirroring how Blur 1 and Blur 2 stack inside B1.

        Overlap detection uses `_audio_end` from layer metadata when
        present (the actual TTS audio length), so a layer whose
        generated voice bleeds past its segment end still triggers
        row stacking. The bar itself is drawn from layer.start to
        layer.end — only the overlap comparison sees the audio end.
        """
        previous = self._overlap_row_assignments.get(str(track_id), {})
        row_intervals: list[list[tuple[float, float]]] = []
        row_starts: list[list[float]] = []
        layer_rows_by_id: dict[str, int] = {}

        def can_use(row_index, start, end):
            items = row_intervals[row_index]
            if not items:
                return True
            # Fast O(1) check for sequential cues
            if start >= items[-1][1] - 0.001:
                return True
            # Fallback to bisect for out-of-order/restored layers
            idx = bisect_right(row_starts[row_index], start)
            if idx > 0 and start < items[idx - 1][1] - 0.001:
                return False
            if idx < len(items) and end > items[idx][0] + 0.001:
                return False
            return True

        def assign(layer, preferred=None, *, force_preferred=False):
            try:
                start = float(getattr(layer, "start", 0.0))
                end = float(getattr(layer, "end", 0.0))
            except (TypeError, ValueError):
                start = end = 0.0
            audio_end = end
            meta = getattr(layer, "metadata", None) or {}
            if isinstance(meta, dict):
                raw = meta.get("_audio_end")
                if raw is not None:
                    try:
                        audio_end = max(end, float(raw))
                    except (TypeError, ValueError):
                        audio_end = end
            end = max(end, audio_end)

            row_index = -1
            if preferred is not None and preferred >= 0:
                while len(row_intervals) <= preferred:
                    row_intervals.append([])
                    row_starts.append([])
                if can_use(preferred, start, end):
                    row_index = preferred

            if row_index < 0:
                for idx in range(len(row_intervals)):
                    if can_use(idx, start, end):
                        row_index = idx
                        break

            if row_index < 0:
                row_index = len(row_intervals)
                row_intervals.append([])
                row_starts.append([])

            items = row_intervals[row_index]
            if not items or start >= items[-1][0]:
                items.append((start, end))
                row_starts[row_index].append(start)
            else:
                idx = bisect_right(row_starts[row_index], start)
                items.insert(idx, (start, end))
                row_starts[row_index].insert(idx, start)
            layer_rows_by_id[str(getattr(layer, "id", ""))] = row_index

        ordered = sorted(visible_layers, key=lambda layer: float(getattr(layer, "start", 0.0)))
        active_drag = getattr(self, "_drag_state", None) or {}
        selected_id = str(active_drag.get("layer_id", "") or "")
        pinned_row = -1
        if str(active_drag.get("track_id", "") or "") == str(track_id):
            try:
                pinned_row = int(active_drag.get("row_index", -1))
            except (TypeError, ValueError):
                pinned_row = -1
        # Existing, non-selected layers retain their old rows first. A layer
        # being edited keeps the row it had when the drag began; collisions
        # are clamped by the drag code instead of moving it to another row.
        stable = []
        stable_ids = set()
        for layer in ordered:
            lid = str(getattr(layer, "id", ""))
            pref = previous.get(lid)
            meta = getattr(layer, "metadata", None) or {}
            if isinstance(meta, dict) and meta.get("row_index") is not None:
                try:
                    pref = int(meta["row_index"])
                except (TypeError, ValueError):
                    pass
            if pref is not None and pref >= 0 and lid != selected_id:
                stable.append(layer)
                stable_ids.add(lid)
        adaptive = [layer for layer in ordered if str(getattr(layer, "id", "")) not in stable_ids]
        for layer in stable:
            lid = str(getattr(layer, "id", ""))
            pref = previous.get(lid)
            meta = getattr(layer, "metadata", None) or {}
            if isinstance(meta, dict) and meta.get("row_index") is not None:
                try:
                    pref = int(meta["row_index"])
                except (TypeError, ValueError):
                    pass
            assign(layer, pref)
            if isinstance(getattr(layer, "metadata", None), dict):
                layer.metadata["row_index"] = layer_rows_by_id.get(lid, 0)
        for layer in adaptive:
            lid = str(getattr(layer, "id", ""))
            is_selected = lid == selected_id
            pref = pinned_row if is_selected and pinned_row >= 0 else previous.get(lid)
            meta = getattr(layer, "metadata", None) or {}
            if not is_selected and isinstance(meta, dict) and meta.get("row_index") is not None:
                try:
                    pref = int(meta["row_index"])
                except (TypeError, ValueError):
                    pass
            assign(
                layer,
                pref,
                force_preferred=bool(is_selected and pinned_row >= 0),
            )
            if isinstance(getattr(layer, "metadata", None), dict):
                layer.metadata["row_index"] = layer_rows_by_id.get(lid, 0)
        layer_rows = [layer_rows_by_id.get(str(getattr(layer, "id", "")), 0) for layer in ordered]
        self._overlap_row_assignments[str(track_id)] = layer_rows_by_id
        return layer_rows, max(1, len(row_intervals))

    def _drag_pinned_row(self, track, layer):
        """Return the subtitle row captured at drag start, if applicable."""
        drag = getattr(self, "_drag_state", None) or {}
        if (
            str(drag.get("layer_id", "") or "") != str(getattr(layer, "id", "") or "")
            or str(drag.get("track_id", "") or "") != str(getattr(track, "id", "") or "")
        ):
            return None
        try:
            row = int(drag.get("row_index", -1))
        except (TypeError, ValueError):
            return None
        return row if row >= 0 else None

    def _layer_row_index(self, track, layer) -> int:
        """Resolve the current overlap row before an edit begins."""
        if track is None or not self._should_overlap_stack(track):
            return 0
        visible = [item for item in track.layers if item.visible]
        row_map = self._overlap_row_assignments.get(str(track.id), {})
        if str(getattr(layer, "id", "")) not in row_map:
            self._compute_overlap_rows(visible, track_id=track.id)
            row_map = self._overlap_row_assignments.get(str(track.id), {})
        try:
            return max(0, int(row_map.get(str(getattr(layer, "id", "")), 0)))
        except (TypeError, ValueError):
            return 0

    def _compute_row_neighbor_bounds(self, track, layer, row: int) -> tuple[float | None, float | None]:
        """Compute (prev_end, next_start) on ``row`` relative to ``layer``'s current span."""
        if track is None or layer is None:
            return None, None
        overlap_stack = self._should_overlap_stack(track)
        if self._is_region_track(track):
            return None, None
        visible = [item for item in track.layers if item.visible and item is not layer]
        if overlap_stack:
            row_map = self._overlap_row_assignments.get(str(track.id), {})
            if str(getattr(layer, "id", "")) not in row_map:
                self._compute_overlap_rows([*visible, layer], track_id=track.id)
                row_map = self._overlap_row_assignments.get(str(track.id), {})
            neighbors = [item for item in visible if row_map.get(str(getattr(item, "id", ""))) == row]
        else:
            neighbors = visible

        original_start = float(getattr(layer, "start", 0.0) or 0.0)
        original_end = float(self._get_effective_layer_end(layer))
        prev_end = None
        next_start = None
        for item in neighbors:
            item_start = float(getattr(item, "start", 0.0) or 0.0)
            item_end = float(self._get_effective_layer_end(item))
            if item_end <= original_start + 0.001:
                if item_end > 0.0 and (prev_end is None or item_end > prev_end):
                    prev_end = item_end
            elif item_start >= original_end - 0.001:
                if next_start is None or item_start < next_start:
                    next_start = item_start
        return prev_end, next_start

    def _clamp_layer_resize(self, track, layer, edge: str, value: float) -> float:
        """Keep an edited layer inside its current row's neighbors.

        Resizing is intentionally local: the edited layer stops at the
        neighboring layer boundary and no other layer is moved, trimmed, or
        reassigned to another row.
        """
        self._snap_guide_time = None
        if track is None:
            return value
        overlap_stack = self._should_overlap_stack(track)
        if self._is_region_track(track):
            # Each overlay row is independent, so it has no same-row
            # neighbors to constrain against.
            threshold = getattr(self, "SNAP_THRESHOLD", 0.05)
            if abs(value - self._playhead) <= threshold:
                self._snap_guide_time = self._playhead
                return self._playhead
            return value

        drag = getattr(self, "_drag_state", None)
        used_cached_bounds = False
        prev_end = None
        next_start = None
        if (
            isinstance(drag, dict)
            and str(drag.get("track_id", "") or "") == str(getattr(track, "id", "") or "")
            and str(drag.get("layer_id", "") or "") == str(getattr(layer, "id", "") or "")
            and "prev_end" in drag
        ):
            row = self._drag_pinned_row(track, layer)
            if not overlap_stack:
                row = 0
            if row is not None and drag.get("bounds_row") == row:
                used_cached_bounds = True
                prev_end = drag["prev_end"]
                next_start = drag["next_start"]

        if used_cached_bounds:
            if edge == "left":
                left_boundary = max(0.0, prev_end) if prev_end is not None else 0.0
            else:
                right_boundary = min(self._duration, next_start) if next_start is not None else self._duration
        else:
            visible = [item for item in track.layers if item.visible]
            row_map = self._overlap_row_assignments.get(str(track.id), {})
            if overlap_stack:
                if str(getattr(layer, "id", "")) not in row_map:
                    self._compute_overlap_rows(visible, track_id=track.id)
                    row_map = self._overlap_row_assignments.get(str(track.id), {})
            else:
                # A normal single-row track (including legacy layer tracks) uses
                # one collision row for all visible layers.
                row_map = {str(getattr(item, "id", "")): 0 for item in visible}
            row = self._drag_pinned_row(track, layer)
            if row is None:
                row = row_map.get(str(getattr(layer, "id", "")))
            if row is None:
                threshold = getattr(self, "SNAP_THRESHOLD", 0.05)
                if abs(value - self._playhead) <= threshold:
                    self._snap_guide_time = self._playhead
                    return self._playhead
                return value
            neighbors = [item for item in visible
                         if item is not layer and row_map.get(str(getattr(item, "id", ""))) == row]
            if edge == "left":
                left_boundary = max(
                    (float(getattr(item, "end", 0.0) or 0.0) for item in neighbors
                     if float(getattr(item, "end", 0.0) or 0.0) <= float(layer.start) + 0.001),
                    default=0.0,
                )
            else:
                right_boundary = min(
                    (float(getattr(item, "start", self._duration) or self._duration) for item in neighbors
                     if float(getattr(item, "start", self._duration) or self._duration) >= float(layer.end) - 0.001),
                    default=self._duration,
                )

        threshold = getattr(self, "SNAP_THRESHOLD", 0.05)
        if edge == "left":
            snaps = []
            if abs(value - self._playhead) <= threshold:
                snaps.append((abs(value - self._playhead), self._playhead))
            if left_boundary > 0.0 and abs(value - left_boundary) <= threshold:
                snaps.append((abs(value - left_boundary), left_boundary))
            if snaps:
                snaps.sort(key=lambda s: s[0])
                snap_time = snaps[0][1]
                if snap_time >= left_boundary:
                    value = snap_time
                    self._snap_guide_time = snap_time
            clamped = max(value, left_boundary)
            if self._snap_guide_time is not None and abs(clamped - self._snap_guide_time) > 1e-4:
                self._snap_guide_time = None
            return clamped

        snaps = []
        if abs(value - self._playhead) <= threshold:
            snaps.append((abs(value - self._playhead), self._playhead))
        if right_boundary < self._duration and abs(value - right_boundary) <= threshold:
            snaps.append((abs(value - right_boundary), right_boundary))
        if snaps:
            snaps.sort(key=lambda s: s[0])
            snap_time = snaps[0][1]
            if snap_time <= right_boundary:
                value = snap_time
                self._snap_guide_time = snap_time
        clamped = min(value, right_boundary)
        if self._snap_guide_time is not None and abs(clamped - self._snap_guide_time) > 1e-4:
            self._snap_guide_time = None
        return clamped

    def _clamp_subtitle_resize(self, track, layer, edge: str, value: float) -> float:
        """Backward-compatible alias for subtitle timing callers."""
        return self._clamp_layer_resize(track, layer, edge, value)

    def _can_place_layer_on_row(self, track, layer, row_index: int, proposed_start: float, duration: float) -> tuple[bool, float]:
        """Check if layer can fit on row_index around proposed_start without overlapping other layers on that row.
        Returns (can_fit: bool, clamped_start: float).
        """
        if not self._should_overlap_stack(track):
            return True, proposed_start

        row_map = self._overlap_row_assignments.get(str(getattr(track, "id", "")), {})
        other_layers = [
            item for item in getattr(track, "layers", [])
            if item is not layer and getattr(item, "visible", True) and (
                row_map.get(str(getattr(item, "id", "")), (getattr(item, "metadata", None) or {}).get("row_index", 0)) == row_index
            )
        ]
        if not other_layers:
            clamped = max(0.0, min(proposed_start, max(0.0, self._duration - duration)))
            return True, clamped

        sorted_items = sorted(other_layers, key=lambda x: float(getattr(x, "start", 0.0) or 0.0))

        # Build all empty gaps on row_index: list of (g_start, g_end)
        gaps: list[tuple[float, float]] = []
        first_start = float(getattr(sorted_items[0], "start", 0.0) or 0.0)
        if first_start > 0.001:
            gaps.append((0.0, first_start))

        for i in range(len(sorted_items) - 1):
            left_end = float(self._get_effective_layer_end(sorted_items[i]))
            right_start = float(getattr(sorted_items[i + 1], "start", 0.0) or 0.0)
            if right_start > left_end + 0.001:
                gaps.append((left_end, right_start))

        last_end = float(self._get_effective_layer_end(sorted_items[-1]))
        if last_end < self._duration - 0.001:
            gaps.append((last_end, self._duration))

        proposed_mid = proposed_start + duration / 2.0

        # Find the gap that contains proposed_mid (or closest gap)
        target_gap = None
        min_dist = float("inf")
        for g_start, g_end in gaps:
            if g_start - 0.001 <= proposed_mid <= g_end + 0.001:
                target_gap = (g_start, g_end)
                break
            gap_mid = (g_start + g_end) / 2.0
            dist = abs(proposed_mid - gap_mid)
            if dist < min_dist:
                min_dist = dist
                target_gap = (g_start, g_end)

        if target_gap is not None:
            g_start, g_end = target_gap
            gap_size = g_end - g_start
            if gap_size < duration - 0.001:
                # The gap is strictly smaller than the segment duration! Cannot fit!
                return False, proposed_start
            clamped = max(g_start, min(proposed_start, g_end - duration))
            return True, clamped

        return False, proposed_start

    def _clamp_layer_move(self, track, layer, start: float, end: float) -> float:
        """Clamp a body drag without moving any neighboring layer."""
        self._snap_guide_time = None
        if track is None:
            return start
        overlap_stack = self._should_overlap_stack(track)
        if self._is_region_track(track):
            threshold = getattr(self, "SNAP_THRESHOLD", 0.05)
            duration = max(self.MIN_DUR, end - start)
            snaps = []
            if abs(start - self._playhead) <= threshold:
                snaps.append((abs(start - self._playhead), self._playhead, self._playhead))
            if abs(end - self._playhead) <= threshold:
                snaps.append((abs(end - self._playhead), self._playhead - duration, self._playhead))
            if snaps:
                snaps.sort(key=lambda s: s[0])
                self._snap_guide_time = snaps[0][2]
                return max(0.0, snaps[0][1])
            return start

        duration = max(self.MIN_DUR, end - start)
        lower = 0.0
        upper = self._duration - duration
        prev_end = None
        next_start = None

        drag = getattr(self, "_drag_state", None)
        used_cached_bounds = False
        if (
            isinstance(drag, dict)
            and str(drag.get("track_id", "") or "") == str(getattr(track, "id", "") or "")
            and str(drag.get("layer_id", "") or "") == str(getattr(layer, "id", "") or "")
            and "prev_end" in drag
        ):
            row = self._drag_pinned_row(track, layer)
            if not overlap_stack:
                row = 0
            if row is not None and drag.get("bounds_row") == row:
                used_cached_bounds = True
                cached_prev = drag["prev_end"]
                cached_next = drag["next_start"]
                if cached_prev is not None and cached_prev > lower:
                    lower = cached_prev
                    prev_end = cached_prev
                if cached_next is not None and (cached_next - duration) < upper:
                    upper = cached_next - duration
                    next_start = cached_next

        if not used_cached_bounds:
            visible = [item for item in track.layers if item.visible and item is not layer]
            row_map = self._overlap_row_assignments.get(str(track.id), {})
            if overlap_stack:
                if str(getattr(layer, "id", "")) not in row_map:
                    self._compute_overlap_rows([*visible, layer], track_id=track.id)
                    row_map = self._overlap_row_assignments.get(str(track.id), {})
                row = self._drag_pinned_row(track, layer)
                if row is None:
                    row = row_map.get(str(getattr(layer, "id", "")))
                visible = [item for item in visible
                           if row_map.get(str(getattr(item, "id", ""))) == row]
            original_start = float(getattr(layer, "start", start) or start)
            original_end = float(getattr(layer, "end", end) or end)
            for item in visible:
                item_start = float(getattr(item, "start", 0.0) or 0.0)
                item_end = float(self._get_effective_layer_end(item))
                if item_end <= original_start + 0.001:
                    if item_end > lower:
                        lower = item_end
                        prev_end = item_end
                elif item_start >= original_end - 0.001:
                    cand_upper = item_start - duration
                    if cand_upper < upper:
                        upper = cand_upper
                        next_start = item_start

        threshold = getattr(self, "SNAP_THRESHOLD", 0.05)
        snaps = []
        if abs(start - self._playhead) <= threshold:
            snaps.append((abs(start - self._playhead), self._playhead, self._playhead))
        if abs(end - self._playhead) <= threshold:
            snaps.append((abs(end - self._playhead), self._playhead - duration, self._playhead))
        if prev_end is not None and abs(start - prev_end) <= threshold:
            snaps.append((abs(start - prev_end), prev_end, prev_end))
        if next_start is not None and abs(end - next_start) <= threshold:
            snaps.append((abs(end - next_start), next_start - duration, next_start))

        target_start = start
        guide_time = None
        if snaps:
            snaps.sort(key=lambda s: s[0])
            target_start = snaps[0][1]
            guide_time = snaps[0][2]

        if lower > upper:
            # The gap between lower and upper is smaller than duration!
            # Layer cannot fit between them; keep it on its original valid side
            if target_start <= (lower + upper) / 2.0:
                clamped = min(target_start, upper)
            else:
                clamped = max(target_start, lower)
        else:
            clamped = max(lower, min(target_start, upper))

        if guide_time is not None:
            if guide_time == self._playhead:
                if abs(clamped - self._playhead) < 1e-4 or abs((clamped + duration) - self._playhead) < 1e-4:
                    self._snap_guide_time = guide_time
            elif guide_time == prev_end:
                if abs(clamped - prev_end) < 1e-4:
                    self._snap_guide_time = guide_time
            elif guide_time == next_start:
                if abs((clamped + duration) - next_start) < 1e-4:
                    self._snap_guide_time = guide_time

        return clamped

    def _paint_static_content(
        self,
        painter: QPainter,
        tracks,
        scroll_x: int,
        scroll_y: int,
        view_w: int,
        view_h: int,
    ) -> None:
        y = self.RULER_HEIGHT - scroll_y

        for track in tracks:
            th = self._track_heights.get(track.id, self.TRACK_DEFAULT_H)
            if y + th >= 0 and y <= view_h:
                self._draw_track_body(painter, track, scroll_x, y, th)
                self._draw_track_layers(painter, track, scroll_x, y, th)
                if track.name == "V1 Video":
                    self._draw_video_timewarp_overlays(painter, 0, y + 4, view_w, max(0, th - 8), view_w)
            y += th

        # Draw the sticky ruler LAST so it stays on top of any
        # scrolled tracks that might overlap the ruler area.
        self._draw_ruler_sticky(painter, scroll_x, view_w)

    def _draw_drag_overlay(self, painter, tracks, scroll_x, scroll_y, view_w):
        drag = self._drag_state or {}
        painter.save()
        painter.setClipRect(0, self.RULER_HEIGHT, view_w, self.viewport().height())
        y = self.RULER_HEIGHT - scroll_y
        for track in tracks:
            height = self._track_heights.get(track.id, self.TRACK_DEFAULT_H)
            if track.id == drag.get("track_id"):
                self._draw_track_layers(painter, track, scroll_x, y, height, dragged_only=True)
                break
            y += height
        # Draw magnetic snap visual guide line right before playhead
        if self._drag_mode in ("move", "resize_left", "resize_right") and self._snap_guide_time is not None:
            snap_raw_x = int(self._snap_guide_time * self.pixels_per_second)
            snap_x = self.CONTENT_LEFT_PAD + snap_raw_x - scroll_x
            if 0 <= snap_x <= view_w:
                h = max(self.viewport().height() if self.viewport() else 0, int(self._scene.height()) if self._scene else 0)
                painter.setPen(QPen(QColor("#6ee7d6"), 1, Qt.DashLine))
                painter.drawLine(int(snap_x), 28, int(snap_x), int(h))

        painter.restore()

    def paintEvent(self, event):
        if self._data_only:
            return
        super().paintEvent(event)
        if not self._timeline:
            return

        painter = QPainter(self.viewport())
        painter.setRenderHint(QPainter.Antialiasing, True)

        tracks = [t for t in self._timeline.tracks if self.is_track_shown_on_timeline(t)]
        scroll_x = self.horizontalScrollBar().value()
        # Apply the vertical scroll offset so the tracks scroll within
        # the viewport while the ruler stays sticky at the top.
        scroll_y = self.verticalScrollBar().value()
        view_w = self.viewport().width()
        view_h = self.viewport().height()

        if self._explicit_drag_mode is None and view_w > 0 and view_h > 0:
            dpr = float(self.viewport().devicePixelRatioF() or 1.0)
            cache_key = (
                view_w,
                view_h,
                round(dpr, 2),
                scroll_x,
                scroll_y,
                round(float(self.pixels_per_second), 4),
                self._content_revision,
                (self._drag_state or {}).get("layer_id"),
                self._selected_layer_id,
                self._highlighted_speaker,
                self._voice_sync_mode,
                len(tracks),
                tuple(
                    (
                        t.id,
                        len(t.layers),
                        t.locked,
                        t.visible,
                        self._track_heights.get(t.id, self.TRACK_DEFAULT_H),
                    )
                    for t in tracks
                ),
            )
            if self._viewport_backing_cache is not None and self._viewport_backing_cache[0] == cache_key:
                backing = self._viewport_backing_cache[1]
            else:
                backing = QPixmap(max(1, int(round(view_w * dpr))), max(1, int(round(view_h * dpr))))
                backing.setDevicePixelRatio(dpr)
                backing.fill(QColor("#0d1220"))
                bp = QPainter(backing)
                bp.setRenderHint(QPainter.Antialiasing, True)
                self._paint_static_content(bp, tracks, scroll_x, scroll_y, view_w, view_h)
                bp.end()
                self._viewport_backing_cache = (cache_key, backing)
            painter.drawPixmap(0, 0, backing)
        else:
            self._paint_static_content(painter, tracks, scroll_x, scroll_y, view_w, view_h)

        if self._drag_state or self._explicit_drag_mode:
            self._draw_drag_overlay(painter, tracks, scroll_x, scroll_y, view_w)

        # Playhead and selection range draw cleanly on top of the backing buffer
        self._draw_selection_range(painter, scroll_x)
        self._draw_playhead(painter, scroll_x)

        painter.end()

    def _draw_ruler_sticky(self, painter: QPainter, scroll_x: int, view_w: int, scroll_y: int = 0) -> None:
        # The ruler is sticky at the top of the viewport (scroll_y
        # is accepted for API compatibility but not applied here).
        ruler_y = 0
        painter.fillRect(0, ruler_y, view_w, self.RULER_HEIGHT, QColor("#0a0f1a"))
        painter.setPen(QColor("#35506f"))
        painter.drawLine(0, ruler_y + self.RULER_HEIGHT - 1, view_w, ruler_y + self.RULER_HEIGHT - 1)

        painter.setFont(self._font_ruler)
        major_interval = self._tick_interval()

        pps = max(0.001, self.pixels_per_second)
        if major_interval >= 5 and (major_interval / 5.0) * pps >= 10.0:
            tick_step = major_interval / 5.0
        elif major_interval >= 2 and (major_interval / 2.0) * pps >= 10.0:
            tick_step = major_interval / 2.0
        else:
            tick_step = float(major_interval)

        start_sec = max(0.0, (float(scroll_x) - self.CONTENT_LEFT_PAD - 20.0) / pps)
        t = math.floor(start_sec / tick_step) * tick_step
        max_t = self._duration + 5.0

        while t <= max_t:
            x = self.CONTENT_LEFT_PAD + int(round(t * self.pixels_per_second)) - scroll_x
            if x > view_w + 50:
                break
            if x > -40:
                is_major = (abs(round(t / major_interval) * major_interval - t) < 1e-4)
                if is_major:
                    painter.setPen(QColor("#35506f"))
                    painter.drawLine(x, ruler_y + self.RULER_HEIGHT - 10, x, ruler_y + self.RULER_HEIGHT)
                    if t >= 3600.0:
                        h = int(t // 3600)
                        m = int((t % 3600) // 60)
                        s = int(t % 60)
                        ts = f"{h}:{m:02d}:{s:02d}"
                    else:
                        ts = f"{int(t // 60)}:{int(t % 60):02d}"
                    painter.setPen(QColor("#6b8cb8"))
                    painter.drawText(int(x) + 2, ruler_y + 16, ts)
                else:
                    painter.setPen(QColor("#1e2d42"))
                    painter.drawLine(x, ruler_y + self.RULER_HEIGHT - 5, x, ruler_y + self.RULER_HEIGHT)
            t += tick_step

        # Highlight Fit Voice (slow/freeze) spans directly on the global ruler
        # so users clearly see they follow the project/TS1 clock, not individual V1 clips.
        spans = self.compute_warp_timeline_spans()
        if spans and self._duration > 0.0:
            for span in spans:
                px_start = self.CONTENT_LEFT_PAD + int(round(span["t_start"] * pps)) - scroll_x
                px_end = self.CONTENT_LEFT_PAD + int(round(span["t_end"] * pps)) - scroll_x
                if px_end < 0 or px_start > view_w:
                    continue
                px_w = max(3, px_end - px_start)
                band_color = QColor(167, 139, 250, 220) if span["type"] == "slow" else QColor(45, 212, 191, 220)
                painter.fillRect(QRectF(px_start, ruler_y + self.RULER_HEIGHT - 4, px_w, 3), band_color)

    def _draw_track_header(self, painter: QPainter, track: Track,
                           y: int, h: int) -> None:
        header_rect = QRectF(0, y, self.TRACK_HEADER_W, h)
        painter.fillRect(header_rect, QColor("#142030"))
        painter.setPen(QColor("#1e2d42"))
        painter.drawRect(header_rect)

        font = QFont("Segoe UI", 9, QFont.Bold)
        painter.setFont(font)
        painter.setPen(QColor("#6b8cb8"))
        icon = {"video": "\u25b6", "audio": "\u266b", "subtitle": "T",
                "text": "Aa", "image": "\u25a3", "sticker": "\u2605",
                "blur": "\u25a3"}
        label = f"  {icon.get(track.type.value, '?')} {track.name or track.type.value.title()}"
        painter.drawText(QRectF(4, y + 4, self.TRACK_HEADER_W - 8, self.TRACK_LABEL_H),
                         Qt.AlignLeft, label)

        if track.locked:
            painter.setPen(QColor("#e04040"))
            painter.drawText(QRectF(self.TRACK_HEADER_W - 24, y + 4, 20, self.TRACK_LABEL_H),
                             Qt.AlignRight, "\U0001f512")

    def _draw_track_body(self, painter: QPainter, track: Track,
                         scroll_x: int, y: int, h: int) -> None:
        view_w = self.viewport().width()
        body_rect = QRectF(0, y, view_w, h)
        painter.fillRect(body_rect, QColor("#0a0f1a"))
        painter.setPen(QColor("#1e2d42"))
        painter.drawRect(body_rect)

        painter.setPen(QColor("#1e2d42"))
        # Draw only interval markers that can reach the current viewport.
        # Align with ruler tick interval so gridlines match time markers
        # and don't overwhelm the viewport on long projects or zoomed-out views.
        interval = max(1, self._tick_interval())
        pps = max(0.001, self.pixels_per_second)
        start_sec = max(0.0, (float(scroll_x) - self.CONTENT_LEFT_PAD) / pps)
        first_tick = max(interval, int(math.floor(start_sec / interval)) * interval)

        t = first_tick
        duration_limit = int(self._duration) + 1
        while t <= duration_limit:
            x = self.CONTENT_LEFT_PAD + int(round(t * self.pixels_per_second)) - scroll_x
            if x > view_w:
                break
            if x > 0:
                painter.drawLine(x, y, x, y + h)
            t += interval

    def _layers_intersecting_viewport(
        self,
        sorted_layers: list,
        sorted_starts: list[float],
        prefix_max_ends: list[float],
        scroll_x: int,
        view_w: int,
    ) -> list:
        """Return only cached subtitle layers that can paint in this viewport.

        ``prefix_max_ends`` stays monotonic, so it also finds cues that
        started before the viewport but extend into it.  Include one bar's
        minimum visual width as a small left-side guard; this preserves the
        existing 20-pixel minimum-width drawing behavior at the viewport edge.
        """
        if not sorted_layers or self.pixels_per_second <= 0:
            return []
        viewport_start = (float(scroll_x) - self.CONTENT_LEFT_PAD) / self.pixels_per_second
        viewport_end = (float(scroll_x + max(0, view_w)) - self.CONTENT_LEFT_PAD) / self.pixels_per_second
        minimum_bar_seconds = 20.0 / self.pixels_per_second
        left_time = max(0.0, viewport_start - minimum_bar_seconds)
        first = bisect_right(prefix_max_ends, left_time)
        last = bisect_right(sorted_starts, max(0.0, viewport_end))
        if first >= last:
            return []
        return sorted_layers[first:last]

    def _visible_layers_for_non_overlap_track(self, track: Track, scroll_x: int, view_w: int) -> list:
        """Return visible layers on a non-overlap track intersecting the viewport."""
        if len(track.layers) <= 32 or (self.source_tracks_edited and self._video_time_warps
                                      and track.name in self.SOURCE_TRACK_NAMES):
            return [layer for layer in track.layers if layer.visible]
        cached = self._track_viewport_index_cache.get(track.id)
        if cached is None:
            visible_sorted = sorted(
                (l for l in track.layers if l.visible),
                key=lambda l: (float(getattr(l, "start", 0.0) or 0.0), float(getattr(l, "end", 0.0) or 0.0)),
            )
            sorted_starts = [float(getattr(l, "start", 0.0) or 0.0) for l in visible_sorted]
            prefix_max_ends: list[float] = []
            max_end = 0.0
            for l in visible_sorted:
                end_t = float(getattr(l, "end", 0.0) or 0.0)
                if end_t > max_end:
                    max_end = end_t
                prefix_max_ends.append(max_end)
            cached = (visible_sorted, sorted_starts, prefix_max_ends)
            self._track_viewport_index_cache[track.id] = cached
        return self._layers_intersecting_viewport(cached[0], cached[1], cached[2], scroll_x, view_w)

    def _tick_interval(self) -> int:
        """Calculate optimal major tick interval in seconds based on current zoom level."""
        pps = max(0.001, self.pixels_per_second)
        candidate_intervals = [
            1, 2, 5, 10, 15, 30,           # seconds
            60, 120, 300, 600, 900, 1800,  # 1m, 2m, 5m, 10m, 15m, 30m
            3600, 7200, 14400, 28800       # 1h, 2h, 4h, 8h
        ]
        for interval in candidate_intervals:
            if interval * pps >= 60.0:
                return interval
        return candidate_intervals[-1]

    def _draw_track_layers(self, painter: QPainter, track: Track,
                           scroll_x: int, y: int, h: int, *, dragged_only=False) -> None:
        margin = 4
        view_w = self.viewport().width()
        overlap_stack = self._should_overlap_stack(track)
        # Force every bar on a subtitle track to share the same orange
        # color, regardless of the layer's runtime class or type. This
        # guarantees the track reads as a single uniform subtitle strip
        # even if a layer was hydrated with the wrong type (e.g. a
        # stale SubtitleLayer rather than a DubSubtitleLayer from an
        # older project file).
        force_subtitle_color = self._is_subtitle_track(track)
        drag = self._drag_state or {}
        dragged_id = drag.get("layer_id") if drag.get("track_id") == track.id else None
        if dragged_only:
            layer = drag.get("layer")
            if layer is None:
                _, layer = self._find_layer_by_id(dragged_id)
            if not layer or not layer.visible:
                return
            visible_layers = [layer]
            if overlap_stack:
                layer_row_by_id = {str(layer.id): 0}
                row_slots = [(y + margin + drag["row_index"] * self.CHILD_TRACK_H, self.CHILD_TRACK_H)]
        elif overlap_stack:
            cached_layout = self._track_overlap_layout(track)
            (
                layer_row_by_id,
                num_rows,
                visible_layers_sorted,
                sorted_starts,
                prefix_max_ends,
            ) = cached_layout
            # TS1 can contain thousands of cues.  During playback the
            # timeline repaints roughly five times per second, but only a
            # handful of cues can reach the current viewport.  Find that
            # subset in O(log n + visible cues), including any long cue that
            # began before the viewport, instead of traversing all cues.
            visible_layers = self._layers_intersecting_viewport(
                visible_layers_sorted,
                sorted_starts,
                prefix_max_ends,
                scroll_x,
                view_w,
            )
            num_rows = max(1, num_rows)
            # All rows (primary + overlap-child) share the same small
            # CHILD_TRACK_H height so the whole track stays compact.
            row_slots: list[tuple[int, int]] = []
            cursor = y + margin
            for r in range(num_rows):
                row_slots.append((cursor, self.CHILD_TRACK_H))
                cursor += self.CHILD_TRACK_H
        else:
            visible_layers = self._visible_layers_for_non_overlap_track(track, scroll_x, view_w)
        pps = max(0.001, self.pixels_per_second)
        source_track = track.name in self.SOURCE_TRACK_NAMES
        warp_plan = self._get_compiled_warp_plan() if source_track else ()
        source_plan = warp_plan if self.source_tracks_edited else ()
        source_dragged = dragged_only and drag.get("type") == "source_move"
        if dragged_id and not dragged_only:
            visible_layers = [item for item in visible_layers if item.id != dragged_id]
        visible_count = len(visible_layers)
        is_voice_track = bool(
            self._is_subtitle_track(track)
            or getattr(track, "type", None) in (LayerType.DUB_SUBTITLE, LayerType.SUBTITLE)
        )
        for i, layer in enumerate(visible_layers):
            start = drag["preview_start"] if source_dragged else layer.start
            if source_track:
                draw_start, x, actual_w = self._source_bar_geometry(start, layer.duration, source_plan)
                if source_dragged and not self.source_tracks_edited and warp_plan:
                    draw_start = TimeWarpService.media_to_timeline_time(start, warp_plan)
                    x = self.CONTENT_LEFT_PAD + round(draw_start * pps)
                x -= scroll_x
            else:
                draw_start = start
                x = self.CONTENT_LEFT_PAD + int(round(start * pps)) - scroll_x
                actual_w = max(1, int(round(layer.duration * pps)))
            if source_track or pps < 30.0:
                w = actual_w
            else:
                w = max(actual_w, 20)

            # Prevent a bar from overlapping or bleeding into the next bar on the same row
            if overlap_stack:
                row = layer_row_by_id.get(str(getattr(layer, "id", "")), 0)
                for j in range(i + 1, min(i + 10, visible_count)):
                    if layer_row_by_id.get(str(getattr(visible_layers[j], "id", "")), 0) == row:
                        next_x = self.CONTENT_LEFT_PAD + int(round(visible_layers[j].start * pps)) - scroll_x
                        if next_x > x:
                            max_allowed = (next_x - x - 1) if pps < 30.0 else (next_x - x)
                            w = max(1, min(w, max_allowed))
                        break
            elif i + 1 < visible_count:
                if source_track:
                    next_x = self._source_bar_geometry(
                        visible_layers[i + 1].start, visible_layers[i + 1].duration, source_plan
                    )[1] - scroll_x
                else:
                    next_x = self.CONTENT_LEFT_PAD + int(round(visible_layers[i + 1].start * pps)) - scroll_x
                if next_x > x:
                    max_allowed = (next_x - x - 1) if pps < 30.0 else (next_x - x)
                    w = max(1, min(w, max_allowed))
            if is_voice_track:
                voice_status = layer_voice_timing_status(layer, self._voice_sync_mode)
                overflow_w = int(round(voice_status["overflow"] * pps))
            else:
                voice_status = {"status": "ok", "overflow": 0.0}
                overflow_w = 0
            # Off-screen bars have no visual effect. Skip row assignment,
            # QPainter path creation, labels, and glyph work for them.
            clip_x = max(x, 0)
            clip_w = min(x + w + overflow_w, view_w) - clip_x
            if clip_w <= 0:
                continue
            if overlap_stack:
                row = layer_row_by_id.get(str(getattr(layer, "id", "")), 0)
                bar_y, slot_h = row_slots[row]
                bar_h = max(slot_h - margin * 2, 8)
            else:
                bar_y = y + margin
                bar_h = h - margin * 2
            is_selected = layer.id in self._selected_layer_ids
            locked = bool(track.locked or getattr(layer, "locked", False))
            track_name = (getattr(track, "name", "") or "").split(" ")[0]
            is_subtitle_track_name = track_name in ("TS1", "S1")
            if layer.type == LayerType.BLUR:
                self._draw_blur_layer_bar(painter, layer, x, bar_y, w, bar_h, is_selected, locked=locked)
            else:
                self._draw_standard_layer_bar(
                    painter, layer, x, bar_y, w, bar_h, view_w,
                    is_selected, force_subtitle_color=force_subtitle_color,
                    force_subtitle_track=is_subtitle_track_name,
                    hide_label=(track.type == LayerType.AUDIO),
                    force_secondary_track=(track_name == "TS2"), locked=locked,
                    voice_status=voice_status,
                )
            # V1/A1 visuals are precomputed when media is opened. Drawing
            # uses only the cached data and clips to the current viewport, so
            # playback never decodes video or reads audio samples.
            source_start = None
            speed = 1.0
            if self.source_tracks_edited and source_track:
                source_start = float(layer.metadata.get("source_start", getattr(layer, "source_start", 0.0)))
                speed = layer_speed(layer)
            sid = layer_source_id(layer)
            if track.name == "V1 Video":
                if sid == PRIMARY_SOURCE_ID:
                    self._draw_video_thumbnails(painter, x, bar_y, w, bar_h, view_w, source_start=source_start,
                                                media_start=start, draw_start=draw_start, source_plan=source_plan,
                                                speed=speed)
                else:
                    sec_resolved = self._resolve_layer_source_path(layer, sid)
                    sec_missing = not (sec_resolved and os.path.isfile(sec_resolved))
                    sec_thumbs = (
                        self._source_video_thumbnails.get(self._normalize_thumb_source_key(sec_resolved))
                        if not sec_missing else None
                    )
                    if sec_thumbs:
                        if source_start is not None:
                            sec_source_start = source_start
                            sec_speed = speed
                        else:
                            sec_source_start = float(layer.metadata.get("source_start", getattr(layer, "source_start", 0.0)))
                            sec_speed = layer_speed(layer)
                        self._draw_video_thumbnails(
                            painter, x, bar_y, w, bar_h, view_w,
                            source_start=sec_source_start, media_start=start,
                            draw_start=draw_start, source_plan=source_plan,
                            speed=sec_speed, thumbnails=sec_thumbs,
                        )
                    self._draw_secondary_source_pill(
                        painter, layer, x, bar_y, w, bar_h, view_w, sid,
                        has_thumbnails=bool(sec_thumbs),
                    )
            elif track.name == "A1 Audio":
                if sid == PRIMARY_SOURCE_ID:
                    self._draw_waveform(painter, x, bar_y, w, bar_h, view_w, source_start=source_start,
                                        media_start=start, draw_start=draw_start, source_plan=source_plan,
                                        speed=speed)
                else:
                    self._draw_secondary_source_pill(painter, layer, x, bar_y, w, bar_h, view_w, sid)
            elif track.name == "P1 PiP":
                pip_path = str(getattr(layer, "source", "") or "").strip()
                pip_missing = not (pip_path and os.path.isfile(pip_path))
                pip_thumbs = (
                    self._source_video_thumbnails.get(self._normalize_thumb_source_key(pip_path))
                    if not pip_missing else None
                )
                if pip_thumbs:
                    pip_source_start = float(
                        (getattr(layer, "metadata", {}) or {}).get(
                            "source_start", getattr(layer, "source_start", 0.0)
                        )
                    )
                    pip_speed = layer_speed(layer)
                    self._draw_video_thumbnails(
                        painter, x, bar_y, w, bar_h, view_w,
                        source_start=pip_source_start, media_start=start,
                        draw_start=draw_start, source_plan=(),
                        speed=pip_speed, thumbnails=pip_thumbs,
                    )
                    self._draw_secondary_source_pill(
                        painter, layer, x, bar_y, w, bar_h, view_w, sid,
                        has_thumbnails=True,
                    )
                elif pip_missing:
                    self._draw_secondary_source_pill(
                        painter, layer, x, bar_y, w, bar_h, view_w, sid,
                        has_thumbnails=False,
                    )
            if is_selected and track.type in (LayerType.VIDEO, LayerType.AUDIO):
                painter.setPen(QPen(QColor(SELECTED_LAYER_ACCENT), 2))
                painter.setBrush(Qt.NoBrush)
                painter.drawRoundedRect(QRectF(x, bar_y, w, bar_h), 4, 4)
            if locked:
                self._draw_locked_layer(painter, x, bar_y, w, bar_h, view_w, is_selected)

    def _draw_secondary_source_pill(
        self, painter: QPainter, layer, x, y, w, h, view_w, sid: str,
        *, has_thumbnails: bool = False,
    ) -> None:
        source_path = str(getattr(layer, "source", "") or "")
        resolved = self._resolve_layer_source_path(layer, sid)
        missing = not (resolved and os.path.isfile(resolved))
        label = str(getattr(layer, "name", "") or "").strip()
        if label:
            base = os.path.basename(label)
            if base:
                label = base
        if not label:
            label = os.path.basename(source_path)
        if missing:
            label = f"[Missing] {label}".strip()
        rect = QRectF(x, y, max(1, w), h)
        path = QPainterPath()
        path.addRoundedRect(rect, 4, 4)
        painter.save()
        if has_thumbnails and not missing:
            painter.setBrush(Qt.NoBrush)
            painter.setPen(QPen(QColor("#38bdf8"), 1))
            painter.drawPath(path)
            if w > 24 and h > 16:
                chip_x = max(x + 4, 4)
                max_chip_w = min(x + w - 4, view_w - 4) - chip_x
                if max_chip_w > 12:
                    painter.setFont(self._font_bar_label)
                    fm = painter.fontMetrics()
                    text_w = fm.horizontalAdvance(label)
                    chip_w = min(max_chip_w, max(20, text_w + 10))
                    chip_h = 16
                    chip_y = y + 4
                    chip_rect = QRectF(chip_x, chip_y, chip_w, chip_h)
                    chip_path = QPainterPath()
                    chip_path.addRoundedRect(chip_rect, 3, 3)
                    painter.fillPath(chip_path, QColor(15, 23, 42, 175))
                    painter.setPen(QColor("#e0f2fe"))
                    text_rect = QRectF(chip_x + 5, chip_y, max(1, chip_w - 10), chip_h)
                    elided = fm.elidedText(label, Qt.ElideRight, int(text_rect.width()))
                    painter.drawText(text_rect, Qt.AlignVCenter | Qt.AlignLeft, elided)
        else:
            painter.fillPath(path, QColor(56, 189, 248, 55))
            painter.setBrush(Qt.NoBrush)
            painter.setPen(QPen(QColor("#ef4444") if missing else QColor("#38bdf8"), 2 if missing else 1))
            painter.drawPath(path)
            if w > 4 and h > 4:
                painter.setPen(QColor("#fecaca") if missing else QColor("#e0f2fe"))
                painter.setFont(self._font_bar_label)
                text_rect = QRectF(x + 5, y, max(1, w - 10), h)
                elided = painter.fontMetrics().elidedText(label, Qt.ElideRight, int(text_rect.width()))
                painter.drawText(text_rect, Qt.AlignVCenter | Qt.AlignLeft, elided)
        painter.restore()

    def _draw_waveform(self, painter: QPainter, *args, **kwargs) -> None:
        if len(args) == 6:
            y, h, left, right, x, w = args
            view_w = kwargs.get("view_w", right)
        elif len(args) == 5:
            x, y, w, h, view_w = args
            left = kwargs.get("left", max(0, x))
            right = kwargs.get("right", min(view_w, x + w))
        else:
            x = kwargs.get("x", 0)
            y = kwargs.get("y", 0.0)
            w = kwargs.get("w", 0)
            h = kwargs.get("h", 0.0)
            view_w = kwargs.get("view_w", 0)
            left = kwargs.get("left", max(0, x))
            right = kwargs.get("right", min(view_w, x + w))

        samples = self._waveform_samples
        duration_s = self._waveform_duration_s or self._duration
        source_start = kwargs.get("source_start")
        raw_speed = kwargs.get("speed", 1.0)
        clip_speed = 1.0 if source_start is None or raw_speed is None else float(raw_speed)
        if clip_speed <= 0.0:
            return
        sample_start = source_start if source_start is not None else 0.0
        seconds_per_pixel = 1.0 / self.pixels_per_second if source_start is not None else duration_s / max(1, w)
        source_plan = kwargs.get("source_plan", ())
        media_start = kwargs.get("media_start", 0.0) if source_plan else 0.0
        draw_start = kwargs.get("draw_start", 0.0)
        detail = self._waveform_detail_window
        has_detail = bool(detail is not None and detail[2])
        if (not samples and not has_detail) or duration_s <= 0.0 or h <= 4:
            return

        vis_l = max(x, left)
        vis_r = min(x + w, right)
        if vis_r <= vis_l:
            return

        detail_sig = (round(detail[0], 2), round(detail[1], 2), len(detail[2]), id(detail[2])) if detail is not None else None
        n_samples = len(samples)

        def _sample_time(local_x: int) -> float:
            offset = local_x * seconds_per_pixel
            if source_plan:
                offset = TimeWarpService.timeline_to_media_time(draw_start + offset, source_plan) - media_start
            return sample_start + offset * clip_speed

        def _sample_amplitude(time_s: float, max_amp: float) -> float:
            if detail is not None and detail[0] <= time_s <= detail[1] and detail[2]:
                d_start, d_end, d_samples = detail
                d_idx = min(
                    len(d_samples) - 1,
                    max(0, int(((time_s - d_start) / max(1e-6, d_end - d_start)) * len(d_samples))),
                )
                raw_amp = d_samples[d_idx]
            elif n_samples == 0:
                return 0.0
            else:
                index = min(n_samples - 1, max(0, int((time_s / duration_s) * n_samples)))
                raw_amp = samples[index]
            return raw_amp * max_amp

        cache_key = (int(w), int(h), round(float(self.pixels_per_second), 3), n_samples, id(samples),
                     detail_sig, source_start, duration_s, source_plan, media_start, round(clip_speed, 6))

        if w <= 8192:
            if self._waveform_pixmap_cache is not None and self._waveform_pixmap_cache[0] == cache_key:
                pix = self._waveform_pixmap_cache[1]
            elif cache_key in self._waveform_clip_pixmap_cache:
                pix = self._waveform_clip_pixmap_cache[cache_key]
                self._waveform_clip_pixmap_cache.move_to_end(cache_key)
                self._waveform_pixmap_cache = (cache_key, pix)
            else:
                w_int = max(1, int(w))
                h_int = max(1, int(h))
                pix = QPixmap(w_int, h_int)
                pix.fill(Qt.transparent)
                p = QPainter(pix)
                center_y = h_int / 2.0
                max_amp = max(2.0, (h_int - 8.0) / 2.0)
                p.setPen(QPen(QColor("#248d82"), 1))
                p.drawLine(0, int(center_y), w_int, int(center_y))

                waveform_gradient = QLinearGradient(0, 0, 0, h_int)
                waveform_gradient.setColorAt(0.0, QColor(18, 108, 102, 135))
                waveform_gradient.setColorAt(0.5, QColor(41, 151, 136, 185))
                waveform_gradient.setColorAt(1.0, QColor(8, 67, 76, 155))
                soft_pen = QPen(QBrush(waveform_gradient), 3)
                soft_pen.setCapStyle(Qt.RoundCap)
                detail_pen = QPen(QColor("#083946"), 1)
                detail_pen.setCapStyle(Qt.RoundCap)

                strokes = []
                for local_x in range(0, w_int, 2):
                    time_s = _sample_time(local_x)
                    amplitude = _sample_amplitude(time_s, max_amp)
                    strokes.append((local_x, int(center_y - amplitude), int(center_y + amplitude)))
                p.setPen(soft_pen)
                for local_x, top_y, bottom_y in strokes:
                    p.drawLine(local_x, top_y, local_x, bottom_y)
                p.setPen(detail_pen)
                for local_x, top_y, bottom_y in strokes:
                    p.drawLine(local_x, top_y, local_x, bottom_y)
                p.end()
                self._waveform_pixmap_cache = (cache_key, pix)
                self._waveform_clip_pixmap_cache[cache_key] = pix
                self._waveform_clip_pixmap_cache.move_to_end(cache_key)
                while len(self._waveform_clip_pixmap_cache) > self._CLIP_PIXMAP_CACHE_MAX_ENTRIES:
                    self._waveform_clip_pixmap_cache.popitem(last=False)

            painter.drawPixmap(vis_l, int(y), pix, vis_l - x, 0, vis_r - vis_l, int(h))
            return

        # Tiled LRU cache for extreme zoom w > 8192
        tile_w_max = int(self._TILE_CACHE_WIDTH)
        w_int = max(1, int(w))
        h_int = max(1, int(h))
        local_l = max(0, int(vis_l - x))
        local_r = min(w_int, int(vis_r - x))
        if local_r <= local_l:
            return

        first_tile = local_l // tile_w_max
        last_tile = (local_r - 1) // tile_w_max

        for tile_idx in range(first_tile, last_tile + 1):
            tile_start = tile_idx * tile_w_max
            tile_end = min(w_int, tile_start + tile_w_max)
            tile_w = max(1, tile_end - tile_start)
            tile_key = (tile_idx,) + cache_key

            if tile_key in self._waveform_tile_cache:
                tile_pix = self._waveform_tile_cache[tile_key]
                self._waveform_tile_cache.move_to_end(tile_key)
            else:
                tile_pix = QPixmap(tile_w, h_int)
                tile_pix.fill(Qt.transparent)
                p = QPainter(tile_pix)
                center_y = h_int / 2.0
                max_amp = max(2.0, (h_int - 8.0) / 2.0)
                p.setPen(QPen(QColor("#248d82"), 1))
                p.drawLine(0, int(center_y), tile_w, int(center_y))

                waveform_gradient = QLinearGradient(0, 0, 0, h_int)
                waveform_gradient.setColorAt(0.0, QColor(18, 108, 102, 135))
                waveform_gradient.setColorAt(0.5, QColor(41, 151, 136, 185))
                waveform_gradient.setColorAt(1.0, QColor(8, 67, 76, 155))
                soft_pen = QPen(QBrush(waveform_gradient), 3)
                soft_pen.setCapStyle(Qt.RoundCap)
                detail_pen = QPen(QColor("#083946"), 1)
                detail_pen.setCapStyle(Qt.RoundCap)

                strokes = []
                for local_x in range(tile_start + (tile_start % 2), tile_end, 2):
                    time_s = _sample_time(local_x)
                    amplitude = _sample_amplitude(time_s, max_amp)
                    strokes.append((local_x - tile_start, int(center_y - amplitude), int(center_y + amplitude)))
                p.setPen(soft_pen)
                for tx, top_y, bottom_y in strokes:
                    p.drawLine(tx, top_y, tx, bottom_y)
                p.setPen(detail_pen)
                for tx, top_y, bottom_y in strokes:
                    p.drawLine(tx, top_y, tx, bottom_y)
                p.end()

                self._waveform_tile_cache[tile_key] = tile_pix
                while len(self._waveform_tile_cache) > self._TILE_CACHE_MAX_ENTRIES:
                    self._waveform_tile_cache.popitem(last=False)

            slice_l = max(local_l, tile_start)
            slice_r = min(local_r, tile_end)
            if slice_r > slice_l:
                painter.drawPixmap(
                    int(x + slice_l),
                    int(y),
                    tile_pix,
                    int(slice_l - tile_start),
                    0,
                    int(slice_r - slice_l),
                    int(h),
                )

    def _draw_video_thumbnails(self, painter: QPainter, *args, **kwargs) -> None:
        if len(args) == 6:
            y, h, left, right, x, w = args
            view_w = kwargs.get("view_w", right)
        elif len(args) == 5:
            x, y, w, h, view_w = args
            left = kwargs.get("left", max(0, x))
            right = kwargs.get("right", min(view_w, x + w))
        else:
            x = kwargs.get("x", 0)
            y = kwargs.get("y", 0.0)
            w = kwargs.get("w", 0)
            h = kwargs.get("h", 0.0)
            view_w = kwargs.get("view_w", 0)
            left = kwargs.get("left", max(0, x))
            right = kwargs.get("right", min(view_w, x + w))

        thumbnails = kwargs.get("thumbnails")
        if thumbnails is None:
            thumbnails = self._video_thumbnails
        if not thumbnails or self._duration <= 0.0 or h <= 8:
            return

        vis_l = max(x, left)
        vis_r = min(x + w, right)
        if vis_r <= vis_l:
            return

        source_start = kwargs.get("source_start")
        raw_speed = kwargs.get("speed", 1.0)
        clip_speed = 1.0 if source_start is None or raw_speed is None else float(raw_speed)
        if clip_speed <= 0.0:
            return
        pps_val = float(self.pixels_per_second)
        start_s = source_start if source_start is not None else 0.0
        source_plan = kwargs.get("source_plan", ())
        media_start = kwargs.get("media_start", 0.0) if source_plan else 0.0
        draw_start = kwargs.get("draw_start", 0.0)
        if source_plan:
            end_s = start_s + (TimeWarpService.timeline_to_media_time(draw_start + w / pps_val, source_plan) - media_start) * clip_speed
        elif source_start is not None:
            end_s = start_s + (w / pps_val) * clip_speed
        else:
            end_s = self._duration

        def _source_pixel(timestamp: float) -> int:
            offset = (timestamp - start_s) / clip_speed
            if source_plan:
                offset = TimeWarpService.media_to_timeline_time(media_start + offset, source_plan) - draw_start
            return int(offset * pps_val)

        cache_key = (int(w), int(h), round(pps_val, 3), len(thumbnails), id(thumbnails),
                     start_s, end_s, source_plan, media_start, round(clip_speed, 6))

        if w <= 8192:
            if self._thumbnails_pixmap_cache is not None and self._thumbnails_pixmap_cache[0] == cache_key:
                pix = self._thumbnails_pixmap_cache[1]
            elif cache_key in self._thumbnails_clip_pixmap_cache:
                pix = self._thumbnails_clip_pixmap_cache[cache_key]
                self._thumbnails_clip_pixmap_cache.move_to_end(cache_key)
                self._thumbnails_pixmap_cache = (cache_key, pix)
            else:
                w_int = max(1, int(w))
                h_int = max(1, int(h))
                target_h = max(12, int(h_int - 8))
                pix = QPixmap(w_int, h_int)
                pix.fill(Qt.transparent)
                p = QPainter(pix)
                p.setRenderHint(QPainter.SmoothPixmapTransform, True)
                for index, (timestamp_s, pixmap) in enumerate(thumbnails):
                    if timestamp_s >= end_s:
                        break
                    block_end_s = (
                        thumbnails[index + 1][0]
                        if index + 1 < len(thumbnails)
                        else end_s
                    )
                    if block_end_s <= start_s:
                        continue
                    block_left = max(0, _source_pixel(timestamp_s))
                    block_right = min(w_int, _source_pixel(block_end_s))
                    if block_right <= 0 or block_left >= w_int:
                        continue
                    source_w = max(1, int(pixmap.width()))
                    source_h = max(1, int(pixmap.height()))
                    max_tile_w = max(48, source_w * 2)
                    tile_left = block_left
                    while tile_left < block_right:
                        tile_right = min(block_right, tile_left + max_tile_w)
                        if tile_right > 0 and tile_left < w_int:
                            target_w = max(1, tile_right - tile_left)
                            target_ratio = target_w / max(1, target_h)
                            source_ratio = source_w / source_h
                            if source_ratio > target_ratio:
                                crop_h = source_h
                                crop_w = crop_h * target_ratio
                                crop_x = (source_w - crop_w) / 2.0
                                crop_y = 0.0
                            else:
                                crop_w = source_w
                                crop_h = crop_w / target_ratio
                                crop_x = 0.0
                                crop_y = (source_h - crop_h) / 2.0
                            rect = QRectF(tile_left, 4, target_w, target_h)
                            p.drawPixmap(rect, pixmap, QRectF(crop_x, crop_y, crop_w, crop_h))
                        tile_left = tile_right
                    if 0 < block_right < w_int:
                        fade_w = 14
                        edge_fade = QLinearGradient(block_right - fade_w, 0, block_right + fade_w, 0)
                        edge_fade.setColorAt(0.0, QColor(10, 18, 30, 0))
                        edge_fade.setColorAt(0.5, QColor(10, 18, 30, 44))
                        edge_fade.setColorAt(1.0, QColor(10, 18, 30, 0))
                        p.fillRect(QRectF(block_right - fade_w, 4, fade_w * 2, target_h), QBrush(edge_fade))
                        p.setPen(QPen(QColor(207, 232, 239, 42), 1))
                        p.drawLine(block_right, 4, block_right, 4 + target_h)
                p.end()
                self._thumbnails_pixmap_cache = (cache_key, pix)
                self._thumbnails_clip_pixmap_cache[cache_key] = pix
                self._thumbnails_clip_pixmap_cache.move_to_end(cache_key)
                while len(self._thumbnails_clip_pixmap_cache) > self._CLIP_PIXMAP_CACHE_MAX_ENTRIES:
                    self._thumbnails_clip_pixmap_cache.popitem(last=False)

            painter.drawPixmap(vis_l, int(y), pix, vis_l - x, 0, vis_r - vis_l, int(h))
            return

        # Tiled LRU cache for extreme zoom w > 8192
        tile_w_max = int(self._TILE_CACHE_WIDTH)
        w_int = max(1, int(w))
        h_int = max(1, int(h))
        local_l = max(0, int(vis_l - x))
        local_r = min(w_int, int(vis_r - x))
        if local_r <= local_l:
            return

        target_h = max(12, int(h_int - 8))
        first_tile = local_l // tile_w_max
        last_tile = (local_r - 1) // tile_w_max
        n_thumbs = len(thumbnails)

        for tile_idx in range(first_tile, last_tile + 1):
            tile_start = tile_idx * tile_w_max
            tile_end = min(w_int, tile_start + tile_w_max)
            tile_w = max(1, tile_end - tile_start)
            tile_key = (tile_idx,) + cache_key

            if tile_key in self._thumbnails_tile_cache:
                tile_pix = self._thumbnails_tile_cache[tile_key]
                self._thumbnails_tile_cache.move_to_end(tile_key)
            else:
                tile_pix = QPixmap(tile_w, h_int)
                tile_pix.fill(Qt.transparent)
                p = QPainter(tile_pix)
                p.setRenderHint(QPainter.SmoothPixmapTransform, True)
                for index, (timestamp_s, pixmap) in enumerate(thumbnails):
                    if timestamp_s >= end_s:
                        break
                    block_end_s = (
                        thumbnails[index + 1][0]
                        if index + 1 < n_thumbs
                        else end_s
                    )
                    if block_end_s <= start_s:
                        continue
                    block_left = max(0, _source_pixel(timestamp_s))
                    block_right = min(w_int, _source_pixel(block_end_s))
                    if block_right <= tile_start - 14 or block_left >= tile_end:
                        continue
                    source_w = max(1, int(pixmap.width()))
                    source_h = max(1, int(pixmap.height()))
                    max_tile_w = max(48, source_w * 2)
                    tile_left = block_left + max(0, (tile_start - block_left) // max_tile_w) * max_tile_w
                    while tile_left < min(block_right, tile_end):
                        tile_right = min(block_right, tile_left + max_tile_w)
                        if tile_right > tile_start and tile_left < tile_end:
                            target_w = max(1, tile_right - tile_left)
                            target_ratio = target_w / max(1, target_h)
                            source_ratio = source_w / source_h
                            if source_ratio > target_ratio:
                                crop_h = source_h
                                crop_w = crop_h * target_ratio
                                crop_x = (source_w - crop_w) / 2.0
                                crop_y = 0.0
                            else:
                                crop_w = source_w
                                crop_h = crop_w / target_ratio
                                crop_x = 0.0
                                crop_y = (source_h - crop_h) / 2.0
                            rect = QRectF(tile_left - tile_start, 4, target_w, target_h)
                            p.drawPixmap(rect, pixmap, QRectF(crop_x, crop_y, crop_w, crop_h))
                        tile_left = tile_right
                    local_block_right = block_right - tile_start
                    if 0 < local_block_right < tile_w:
                        fade_w = 14
                        edge_fade = QLinearGradient(local_block_right - fade_w, 0, local_block_right + fade_w, 0)
                        edge_fade.setColorAt(0.0, QColor(10, 18, 30, 0))
                        edge_fade.setColorAt(0.5, QColor(10, 18, 30, 44))
                        edge_fade.setColorAt(1.0, QColor(10, 18, 30, 0))
                        p.fillRect(QRectF(local_block_right - fade_w, 4, fade_w * 2, target_h), QBrush(edge_fade))
                        p.setPen(QPen(QColor(207, 232, 239, 42), 1))
                        p.drawLine(local_block_right, 4, local_block_right, 4 + target_h)
                p.end()

                self._thumbnails_tile_cache[tile_key] = tile_pix
                while len(self._thumbnails_tile_cache) > self._TILE_CACHE_MAX_ENTRIES:
                    self._thumbnails_tile_cache.popitem(last=False)

            slice_l = max(local_l, tile_start)
            slice_r = min(local_r, tile_end)
            if slice_r > slice_l:
                painter.drawPixmap(
                    int(x + slice_l),
                    int(y),
                    tile_pix,
                    int(slice_l - tile_start),
                    0,
                    int(slice_r - slice_l),
                    int(h),
                )

    def _draw_video_timewarp_overlays(
        self, painter: QPainter, x: int, y: float, w: int, h: float, view_w: int
    ) -> None:
        spans = self.compute_warp_timeline_spans()
        if not spans or self._duration <= 0.0 or h <= 8:
            return
        pps = max(0.001, self.pixels_per_second)
        scroll_x = self.horizontalScrollBar().value() if self.horizontalScrollBar() else 0

        painter.save()
        clip_left = max(0, x)
        clip_right = min(view_w, x + w)
        if clip_right <= clip_left:
            painter.restore()
            return
        painter.setClipRect(QRectF(clip_left, y, clip_right - clip_left, h))

        for span in spans:
            t_start = span["t_start"]
            t_end = span["t_end"]
            w_type = span["type"]
            px_start = self.CONTENT_LEFT_PAD + int(round(t_start * pps)) - scroll_x
            px_end = self.CONTENT_LEFT_PAD + int(round(t_end * pps)) - scroll_x
            px_w = max(4, px_end - px_start)

            if px_end < 0 or px_start > view_w:
                continue

            rect = QRectF(px_start, y + 2, px_w, max(4.0, h - 4))

            if w_type == "slow":
                fill_color = QColor(139, 92, 246, 65)
                border_color = QColor(167, 139, 250, 200)
                hatch_color = QColor(196, 181, 253, 40)
                badge_bg = QColor(67, 24, 115, 220)
                badge_fg = QColor("#e9d5ff")
            else:
                fill_color = QColor(6, 182, 212, 65)
                border_color = QColor(45, 212, 191, 200)
                hatch_color = QColor(110, 231, 214, 40)
                badge_bg = QColor(14, 66, 80, 220)
                badge_fg = QColor("#a7f3d0")

            painter.fillRect(rect, fill_color)

            hatch_brush = QBrush(hatch_color, Qt.BDiagPattern)
            painter.fillRect(rect, hatch_brush)

            painter.setPen(QPen(border_color, 1.5))
            painter.drawLine(int(px_start), int(y + 2), int(px_end), int(y + 2))
            painter.drawLine(int(px_start), int(y + h - 2), int(px_end), int(y + h - 2))

            painter.setPen(QPen(QColor(255, 255, 255, 230), 2))
            painter.drawLine(int(px_start), int(y), int(px_start), int(y + h))
            painter.drawLine(int(px_end), int(y), int(px_end), int(y + h))

            if px_w >= 26:
                badge_text = span["badge_text"]
                painter.setFont(self._font_badge_bold)
                text_rect = painter.fontMetrics().boundingRect(badge_text)
                pill_w = text_rect.width() + 8
                pill_h = 15
                if px_w < pill_w:
                    short_text = f"🐢 {span['speed']:.2f}x" if w_type == "slow" else f"⏸ +{span['duration']:.1f}s"
                    text_rect = painter.fontMetrics().boundingRect(short_text)
                    if px_w >= text_rect.width() + 6:
                        badge_text = short_text
                        pill_w = text_rect.width() + 6
                    else:
                        continue
                pill_rect = QRectF(px_start + 3, y + 4, pill_w, pill_h)
                pill_path = QPainterPath()
                pill_path.addRoundedRect(pill_rect, 3, 3)
                painter.fillPath(pill_path, badge_bg)
                painter.setPen(QPen(border_color, 1))
                painter.drawPath(pill_path)
                painter.setPen(badge_fg)
                painter.drawText(pill_rect, Qt.AlignCenter, badge_text)

        painter.restore()

    def _draw_standard_layer_bar(self, painter, layer, x, y, w, h, view_w, is_selected, is_overflow_row: bool = False, force_subtitle_color: bool = False, force_subtitle_track: bool = False, hide_label: bool = False, force_secondary_track: bool = False, locked: bool = False, voice_status=None):
        # Every subtitle bar (DubSubtitleLayer, SubtitleLayer, or any
        # layer drawn on the TS1 track) uses the exact same fill +
        # border constants so the track reads as one uniform subtitle
        # strip regardless of which row the layer is on or whether
        # it's the currently playing/selected segment. No lighter()
        # or darker() is called on the fill — selection is shown only
        # by an accent border drawn on top.
        # Use type-based check as the primary signal so the fill is
        # uniform even if the layer was hydrated as a plain BaseLayer
        # (whose default type is VIDEO) by an older class map. The
        # isinstance and track-name checks are kept as belt-and-braces
        # for layers that have already been re-instantiated correctly.
        # The dub_text attribute sniff is a final fallback so a
        # pre-existing DubSubtitleLayer whose `type` was clobbered
        # still renders as a subtitle bar.
        layer_type = getattr(layer, "type", None)
        is_subtitle_type = layer_type in (LayerType.SUBTITLE, LayerType.DUB_SUBTITLE)
        layer_metadata = getattr(layer, "metadata", None) or {}
        secondary = force_secondary_track or bool(isinstance(layer_metadata, dict) and layer_metadata.get("secondary_subtitle"))
        selection_color = QColor(SECONDARY_SUBTITLE_ACCENT if secondary else SELECTED_LAYER_ACCENT)
        segment_metadata = layer_metadata.get("_seg_dict", {}) if isinstance(layer_metadata, dict) else {}
        is_tts_dirty = bool(
            (layer_metadata.get("_tts_dirty", False) if isinstance(layer_metadata, dict) else False)
            or (segment_metadata.get("_tts_dirty", False) if isinstance(segment_metadata, dict) else False)
        )
        speaker = str(
            (segment_metadata.get("speaker", "") if isinstance(segment_metadata, dict) else "")
            or (layer_metadata.get("speaker", "") if isinstance(layer_metadata, dict) else "")
            or ""
        ).strip()
        has_dub_marker = bool(
            getattr(layer, "dub_text", None) or getattr(layer, "_seg_dict", None)
        )
        if secondary:
            fill = QColor.fromHsv(speaker_timeline_hue(speaker), 155, 205) if speaker else QColor(SECONDARY_SUBTITLE_FILL)
            border = QColor(SECONDARY_SUBTITLE_BORDER)
        elif speaker:
            fill = QColor.fromHsv(speaker_timeline_hue(speaker), 155, 205)
            border = fill.darker(140)
        elif is_subtitle_type or force_subtitle_color or force_subtitle_track or has_dub_marker:
            fill = QColor(201, 107, 42)   # #c96b2a — exact RGB, no derivation
            border = QColor(141, 75, 29)  # #8d4b1d — color.darker(140) baked in
        else:
            fill = self._layer_color(layer.type)
            border = fill.darker(140)

        # Fast path for low-zoom overview bars (Level of Detail)
        if w <= 6:
            painter.fillRect(QRectF(x, y, max(1, w), h), fill)
            if is_tts_dirty:
                painter.setPen(QPen(QColor("#f59e0b"), 1, Qt.DashLine if not is_selected else Qt.SolidLine))
                painter.drawRect(QRectF(x, y, max(1, w), h))
            elif is_selected:
                painter.setPen(QPen(selection_color, 1))
                painter.drawRect(QRectF(x, y, max(1, w), h))
            elif speaker and speaker == self._highlighted_speaker:
                painter.setPen(QPen(QColor("#ffe082"), 1))
                painter.drawRect(QRectF(x, y, max(1, w), h))
            elif w >= 2:
                # Distinct divider line on the right edge so adjacent bars remain visually separated
                painter.setPen(QPen(border, 1))
                painter.drawLine(int(x + w - 1), int(y), int(x + w - 1), int(y + h))
            return

        # Check for video time-warp / freeze frame extension
        extended_duration = 0.0
        warp_type = "freeze"
        warp_speed = None
        if isinstance(layer_metadata, dict):
            extended_duration = float(layer_metadata.get("extended_duration", 0.0) or 0.0)
            warp_type = layer_metadata.get("warp_type", warp_type)
            warp_speed = layer_metadata.get("warp_speed", warp_speed)
            if extended_duration <= 0.0:
                extended_duration = float(segment_metadata.get("extended_duration", 0.0) or 0.0)
                warp_type = segment_metadata.get("warp_type", warp_type)
                warp_speed = segment_metadata.get("warp_speed", warp_speed)
        if extended_duration <= 0.0:
            extended_duration = float(getattr(layer, "extended_duration", 0.0) or 0.0)

        # Assessment and timeline must agree on already-fitted/timeline-priority voices.
        if voice_status is None:
            voice_status = layer_voice_timing_status(layer, self._voice_sync_mode)
        excess_voice = voice_status["overflow"]

        rect = QRectF(x, y, w, h)
        path = QPainterPath()
        path.addRoundedRect(rect, 4, 4)

        w_ext = 0
        w_base = w
        if extended_duration > 0.0:
            w_ext = int(round(extended_duration * self.pixels_per_second))
            # Ensure base part has at least 15px so text/cue is visible
            w_ext = min(w_ext, max(0, w - 15))
            w_base = w - w_ext

        if w_ext > 4:
            base_rect = QRectF(x, y, w_base, h)
            ext_rect = QRectF(x + w_base, y, w_ext, h)

            # Draw base bar
            base_path = QPainterPath()
            base_path.addRoundedRect(base_rect, 4, 4)
            painter.fillPath(base_path, fill)
            painter.setPen(QPen(border, 1))
            painter.drawPath(base_path)

            # Draw extended tail with distinct pattern: purple for slow, cyan for freeze
            ext_path = QPainterPath()
            ext_path.addRoundedRect(ext_rect, 4, 4)
            if warp_type == "slow":
                ext_fill = QColor(76, 29, 149)
                ext_border = QColor(139, 92, 246)
                hatch_brush = QBrush(QColor(196, 181, 253, 50), Qt.BDiagPattern)
                fg_color = QColor("#e9d5ff")
                sp_str = f"{float(warp_speed):.2f}x" if warp_speed else "slow"
                badge_text = f"🐢 {sp_str}" if w_ext < 50 else f"🐢 {sp_str} (+{extended_duration:.1f}s)"
            else:
                ext_fill = QColor(14, 66, 80)
                ext_border = QColor(20, 115, 135)
                hatch_brush = QBrush(QColor(110, 231, 214, 50), Qt.BDiagPattern)
                fg_color = QColor("#a7f3d0")
                badge_text = f"⏸ +{extended_duration:.1f}s" if w_ext >= 50 else f"+{extended_duration:.1f}s"

            painter.fillPath(ext_path, ext_fill)
            painter.fillPath(ext_path, hatch_brush)
            painter.setBrush(Qt.NoBrush)
            painter.setPen(QPen(ext_border, 1))
            painter.drawPath(ext_path)

            # Draw icon/duration on extended tail
            if w_ext >= 24:
                painter.setPen(fg_color)
                painter.setFont(self._font_badge_bold)
                painter.drawText(ext_rect, Qt.AlignCenter, badge_text)
        elif excess_voice > 0.05:
            w_overflow = int(round(excess_voice * self.pixels_per_second))

            # Draw base bar with warning amber border if not selected
            painter.fillPath(path, fill)
            warning_border = QColor("#f59e0b") if not is_selected else border
            painter.setPen(QPen(warning_border, 1.5 if not is_selected else 1))
            painter.drawPath(path)

            # Draw overflow ghost tail extending past the segment end
            if w_overflow > 4:
                overflow_rect = QRectF(x + w, y, w_overflow, h)
                overflow_path = QPainterPath()
                overflow_path.addRoundedRect(overflow_rect, 4, 4)

                # Warm dark amber background + diagonal hatch
                overflow_fill = QColor(68, 42, 10, 200)
                overflow_border = QColor(245, 158, 11)  # #f59e0b Amber
                painter.fillPath(overflow_path, overflow_fill)

                hatch_brush = QBrush(QColor(251, 191, 36, 75), Qt.BDiagPattern)
                painter.fillPath(overflow_path, hatch_brush)
                painter.setBrush(Qt.NoBrush)
                painter.setPen(QPen(overflow_border, 1, Qt.DashLine))
                painter.drawPath(overflow_path)

                # Badge text inside the overflow tail
                if w_overflow >= 22:
                    painter.setPen(QColor("#fde68a"))
                    painter.setFont(self._font_badge_bold)
                    badge_text = f"⚡ +{excess_voice:.1f}s" if w_overflow >= 45 else f"+{excess_voice:.1f}s"
                    painter.drawText(overflow_rect, Qt.AlignCenter, badge_text)
        else:
            painter.fillPath(path, fill)
            painter.setPen(QPen(border, 1))
            painter.drawPath(path)

        if w > 40 and not hide_label:
            painter.setPen(QColor("#ffffff"))
            painter.setFont(self._font_bar_label)
            if getattr(layer, "type", None) in (LayerType.SUBTITLE, LayerType.DUB_SUBTITLE):
                # Default: show dub_text (the voice-spoken text) on the
                # timeline bar so the user sees what the dub voice is
                # actually saying. Fall back to text, then layer name.
                label = (
                    str(getattr(layer, "dub_text", "") or "").strip()
                    or str(getattr(layer, "text", "") or "").strip()
                    or layer.name
                )
            else:
                label = layer.name or layer.type.value.title()
            is_subtitle = getattr(layer, "type", None) in (LayerType.SUBTITLE, LayerType.DUB_SUBTITLE)
            short_label = os.path.basename(label) if not is_subtitle and os.path.sep in label else label
            badge_space = 16 if (is_tts_dirty and w >= 28) else 0
            max_label_w = min(w_base - 8 - badge_space, view_w - x - 4) if w_ext > 4 else min(w - 8 - badge_space, view_w - x - 4)
            inset = self._lock_label_inset(x, w, h, view_w) if locked else 0
            text_rect = QRectF(max(x, 0) + 4 + inset if locked else x + 4, y, max(max_label_w - inset, 1), h)
            elided = painter.fontMetrics().elidedText(short_label, Qt.ElideRight, int(text_rect.width()))
            painter.drawText(text_rect, Qt.AlignVCenter | Qt.AlignLeft, elided)

            # Audio glyph on DubSubtitleLayer bars that have generated
            # voice audio. Small speaker shape on the right edge of
            # the bar.
            if (
                getattr(layer, "type", None) == LayerType.DUB_SUBTITLE
                and getattr(layer, "audio_path", "")
                and h >= 14
            ):
                # Tint glyph amber if voice is overflowing and needs sync
                offset_right = 14 + badge_space
                glyph_x = x + w_base - offset_right if w_ext > 4 else x + w - offset_right
                glyph_color = QColor("#fbbf24") if excess_voice > 0.05 else QColor("#ffffff")
                self._draw_audio_glyph(painter, glyph_x, y + (h - 10) / 2, glyph_color)
                painter.setBrush(Qt.NoBrush)

        if is_tts_dirty and w >= 28:
            painter.save()
            painter.setPen(QColor("#fbbf24"))
            painter.setFont(self._font_lock_bold)
            badge_x = x + w_base - 15 if w_ext > 4 else x + w - 15
            badge_rect = QRectF(badge_x, y, 14, h)
            painter.drawText(badge_rect, Qt.AlignCenter, "⚡")
            painter.restore()

        if is_tts_dirty:
            painter.setPen(QPen(QColor("#f59e0b"), 2, Qt.DashLine if not is_selected else Qt.SolidLine))
            painter.setBrush(Qt.NoBrush)
            painter.drawPath(path)
        elif is_selected:
            painter.setPen(QPen(selection_color, 2))
            painter.setBrush(Qt.NoBrush)
            painter.drawPath(path)
        elif speaker and speaker == self._highlighted_speaker:
            painter.setPen(QPen(QColor("#ffe082"), 2))
            painter.setBrush(Qt.NoBrush)
            painter.drawPath(path)

    @staticmethod
    def _draw_audio_glyph(painter, x, y, color):
        """Draw a small speaker glyph at (x, y) to indicate the layer
        has generated voice audio. The colour is lightened to be
        visible on the bar fill.
        """
        from PySide6.QtGui import QColor as _QC
        glyph_color = _QC(
            min(color.red() + 120, 255),
            min(color.green() + 120, 255),
            min(color.blue() + 120, 255),
        )
        painter.setPen(glyph_color)
        painter.setBrush(glyph_color)
        x0 = float(x)
        y0 = float(y)
        h = 10.0
        w_box = 4.0
        # Speaker cone
        speaker = QPainterPath()
        speaker.moveTo(x0, y0 + h * 0.25)
        speaker.lineTo(x0 + w_box, y0 + h * 0.25)
        speaker.lineTo(x0 + w_box + 3, y0)
        speaker.lineTo(x0 + w_box + 3, y0 + h)
        speaker.lineTo(x0 + w_box, y0 + h * 0.75)
        speaker.lineTo(x0, y0 + h * 0.75)
        speaker.closeSubpath()
        painter.drawPath(speaker)
        # Sound waves
        for w_off, w_amp in ((6, 0.35), (8, 0.55), (10, 0.75)):
            wave = QPainterPath()
            wave.moveTo(x0 + w_box + 2 + w_off * 0.3, y0 + h * (0.5 - w_amp * 0.3))
            wave.quadTo(
                x0 + w_box + 2 + w_off,
                y0 + h * 0.5,
                x0 + w_box + 2 + w_off * 0.3,
                y0 + h * (0.5 + w_amp * 0.3),
            )
            painter.drawPath(wave)

    def _draw_blur_layer_bar(self, painter, layer, x, y, w, h, is_selected, locked=False):
        color = QColor("#6b5b7b")

        rect = QRectF(x, y, w, h)
        painter.fillRect(rect, QColor(color.red(), color.green(), color.blue(), 60))
        pen = QPen(QColor("#9b8bae"), 1.5, Qt.DashLine)
        painter.setPen(pen)
        painter.drawRect(rect)

        painter.setPen(QColor("#b8a8c8"))
        painter.setFont(self._font_bar_label)
        label = layer.name or "Blur"
        inset = self._lock_label_inset(x, w, h, self.viewport().width()) if locked else 0
        painter.drawText(QRectF(max(x, 0) + 4 + inset if locked else x + 4, y, max(w - 8 - inset, 0), h),
                         Qt.AlignVCenter | Qt.AlignLeft, label)

        if is_selected:
            painter.setPen(QPen(QColor(SELECTED_LAYER_ACCENT), 2))
            painter.drawRect(rect)

    @staticmethod
    def _lock_label_inset(x, w, h, view_w):
        visible = min(x + w, view_w) - max(0, x)
        if visible < 22 or h < 16:
            return 0
        return 72 if visible >= 130 else 23

    def _draw_locked_layer(self, painter, x, y, w, h, view_w, selected):
        """Draw lock chrome after media thumbnails/waveforms on every layer."""
        left, right = max(0, x), min(view_w, x + w)
        if right <= left:
            return
        rect = QRectF(left, y, right - left, h)
        if rect.width() <= 6:
            # Overview mode may show thousands of tiny cues at once.
            painter.fillRect(rect, QColor(255, 255, 255, 200) if selected else QColor(251, 191, 36, 85))
            return
        painter.save()
        painter.setClipRect(rect, Qt.IntersectClip)
        painter.fillRect(rect, QColor(8, 15, 26, 65))
        painter.fillRect(rect, QBrush(QColor(251, 191, 36, 45), Qt.BDiagPattern))
        painter.setPen(QPen(QColor("#ffffff" if selected else LOCK_ACCENT), 2 if selected else 1, Qt.SolidLine if selected else Qt.DashLine))
        painter.setBrush(Qt.NoBrush)
        painter.drawRoundedRect(rect.adjusted(1, 1, -1, -1), 3, 3)
        inset = self._lock_label_inset(x, w, h, view_w)
        if inset:
            badge = QRectF(left + 4, y + (h - 18) / 2, inset - 4, 18)
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor("#45371b"))
            painter.drawRoundedRect(badge, 4, 4)
            painter.setPen(QPen(QColor(LOCK_ACCENT), 1.5))
            painter.setBrush(Qt.NoBrush)
            gx, gy = badge.left() + 5, badge.center().y()
            painter.drawArc(QRectF(gx + 1, gy - 6, 6, 8), 0, 180 * 16)
            painter.drawRoundedRect(QRectF(gx, gy - 1, 8, 7), 1, 1)
            if inset > 23:
                painter.setFont(self._font_lock_bold)
                painter.drawText(badge.adjusted(18, 0, -3, 0), Qt.AlignVCenter | Qt.AlignLeft, t("Locked"))
        painter.restore()

    @staticmethod
    def _layer_color(layer_type: LayerType) -> QColor:
        colors = {
            LayerType.VIDEO: QColor("#2a6bcf"),
            LayerType.BACKGROUND: QColor("#405a70"),
            LayerType.AUDIO: QColor("#2a9d3f"),
            LayerType.SUBTITLE: QColor("#c96b2a"),
            LayerType.DUB_SUBTITLE: QColor("#c96b2a"),
            LayerType.TEXT: QColor("#9b4dca"),
            LayerType.IMAGE: QColor("#2a9baa"),
            LayerType.STICKER: QColor("#d4a028"),
            LayerType.BLUR: QColor("#6b5b7b"),
        }
        return colors.get(layer_type, QColor("#4a5568"))


    def _draw_playhead(self, painter: QPainter, scroll_x: int) -> None:
        x = self.CONTENT_LEFT_PAD + int(self._playhead * self.pixels_per_second) - scroll_x
        if x < 0 or x > self.viewport().width():
            return
        h = max(self.viewport().height() if self.viewport() else 0, int(self._scene.height()))
        painter.setPen(QPen(QColor("#e04040"), 2))
        painter.drawLine(int(x), 0, int(x), int(h))
        painter.setBrush(QColor("#e04040"))
        painter.setPen(Qt.NoPen)
        painter.drawPolygon([QPointF(x - 6, 0), QPointF(x + 6, 0), QPointF(x, 8)])

    def _draw_selection_range(self, painter: QPainter, scroll_x: int) -> None:
        if not self._selection_range:
            return
        start, end = self._selection_range
        x1 = self.CONTENT_LEFT_PAD + int(start * self.pixels_per_second) - scroll_x
        x2 = self.CONTENT_LEFT_PAD + int(end * self.pixels_per_second) - scroll_x
        if x2 < 0 or x1 > self.viewport().width():
            return
        height = max(self.RULER_HEIGHT, self.viewport().height() if self.viewport() else 0, int(self._scene.height()))
        painter.fillRect(max(0, x1), 0, max(1, x2 - x1), height, QColor(74, 140, 255, 45))
        painter.setPen(QPen(QColor("#71adff"), 2))
        painter.drawLine(x1, 0, x1, height)
        painter.drawLine(x2, 0, x2, height)
        painter.setBrush(QColor("#71adff")); painter.setPen(Qt.NoPen)
        painter.drawPolygon([QPointF(x1 - 5, 2), QPointF(x1 + 5, 2), QPointF(x1, 10)])
        painter.drawPolygon([QPointF(x2 - 5, 2), QPointF(x2 + 5, 2), QPointF(x2, 10)])

    def _get_effective_layer_end(self, layer) -> float:
        """Get the effective end time for a layer."""
        return float(layer.end)

    def _overlap_candidates_in_row(
        self,
        track,
        pos_x: float,
        click_y: float,
        track_y: int,
        margin: int,
        scroll_x: int,
        pps: float,
        min_bar_w: int,
    ) -> list:
        (
            layer_row_by_id,
            num_rows,
            visible_layers_sorted,
            sorted_starts,
            prefix_max_ends,
        ) = self._track_overlap_layout(track)
        num_rows = max(1, num_rows)
        row = -1
        cursor = track_y + margin
        for r in range(num_rows):
            if cursor <= click_y <= cursor + self.CHILD_TRACK_H:
                row = r
                break
            cursor += self.CHILD_TRACK_H
        if row < 0:
            return []
        mouse_time = (float(pos_x) + scroll_x - self.CONTENT_LEFT_PAD) / pps
        pad_sec = (max(min_bar_w, self.HANDLE_W) + 8.0) / pps
        first = bisect_right(prefix_max_ends, max(0.0, mouse_time - pad_sec))
        last = bisect_right(sorted_starts, max(0.0, mouse_time + pad_sec))
        return [
            l for l in visible_layers_sorted[first:last]
            if layer_row_by_id.get(str(getattr(l, "id", "")), 0) == row
        ]

    def _hit_test_edge(self, pos, scroll_x: int, scroll_y: int = 0):
        """Return ('left'|'right', layer_id) if pos is near a bar edge,
        or ('body', layer_id) if inside the bar, or (None, '')."""
        if not self._timeline:
            return None, ""
        click_y = pos.y() + scroll_y
        y = self.RULER_HEIGHT
        margin = 4
        for track in self._timeline.tracks:
            if not self.is_track_shown_on_timeline(track):
                continue
            th = self._track_heights.get(track.id, self.TRACK_DEFAULT_H)
            if not (y <= click_y <= y + th):
                y += th
                continue
            overlap_stack = self._should_overlap_stack(track)
            pps = max(0.001, self.pixels_per_second)
            source_track = track.name in self.SOURCE_TRACK_NAMES
            min_bar_w = 1 if source_track or pps < 30.0 else 20
            source_plan = TimeWarpService.compile_plan(self._video_time_warps) if source_track and self.source_tracks_edited else ()
            if overlap_stack:
                layers_in_row = self._overlap_candidates_in_row(
                    track, pos.x(), click_y, y, margin, scroll_x, pps, min_bar_w
                )
            else:
                layers_in_row = [l for l in track.layers if l.visible]

            for layer in layers_in_row:
                if source_track:
                    _, lx, lw = self._source_bar_geometry(layer.start, layer.duration, source_plan)
                    if lx <= pos.x() + scroll_x < lx + lw:
                        dx = pos.x() + scroll_x - lx
                        if dx <= self.HANDLE_W:
                            return "left", layer.id
                        if 0 <= lw - dx <= self.HANDLE_W:
                            return "right", layer.id
                        return "body", layer.id
                    continue
                lx = self.CONTENT_LEFT_PAD + int(round(layer.start * pps)) - scroll_x
                lw = max(int(round(layer.duration * pps)), min_bar_w)
                lw_hit = lw
                meta = getattr(layer, "metadata", None)
                if isinstance(meta, dict):
                    raw_ae = meta.get("_audio_end")
                    if raw_ae is not None:
                        try:
                            ex = float(raw_ae) - float(getattr(layer, "end", 0.0) or 0.0)
                            if ex > 0.05 and float(getattr(layer, "extended_duration", 0.0) or 0.0) <= 0.001:
                                lw_hit += int(round(ex * pps))
                        except (TypeError, ValueError):
                            pass
                if lx - 4 <= pos.x() <= lx + lw_hit + 4:
                    dx = pos.x() - lx
                    if dx <= self.HANDLE_W:
                        return "left", layer.id
                    if 0 <= lw - dx <= self.HANDLE_W:
                        return "right", layer.id
                    return "body", layer.id
            return None, ""
        return None, ""

    def _find_layer_by_id(self, layer_id: str):
        if not self._timeline:
            return None, None
        for track in self._timeline.tracks:
            for layer in track.layers:
                if layer.id == layer_id:
                    return track, layer
        return None, None

    def _toggle_layer_selection(self, layer_id: str) -> None:
        if layer_id in self._selected_layer_ids:
            self._selected_layer_ids.remove(layer_id)
            if self._selected_layer_id == layer_id:
                self._primary_selected_layer_id = min(self._selected_layer_ids, default="")
        else:
            self._selected_layer_ids.add(layer_id)
            self._primary_selected_layer_id = layer_id
        track, _ = self._find_layer_by_id(self._selected_layer_id)
        self._manual_subtitle_selection = track is not None and self._is_subtitle_track(track)
        self._invalidate_viewport_cache()
        self.layerSelected.emit(self._selected_layer_id)
        self.viewport().update()

    def _source_drag_start(self, drag: dict, x: float, scroll_x: int) -> float:
        delta_x = x + scroll_x - drag["anchor_x"]
        if abs(delta_x) < 6:
            return drag["start_time"]
        plan = TimeWarpService.compile_plan(self._video_time_warps)
        start = TimeWarpService.media_to_timeline_time(drag["start_time"], plan)
        return TimeWarpService.timeline_to_media_time(start + delta_x / self.pixels_per_second, plan)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.LeftButton:
            pos = event.position()
            scroll_x = self.horizontalScrollBar().value()
            scroll_y = self.verticalScrollBar().value()
            in_ruler = pos.y() < self.RULER_HEIGHT
            if self._playing:
                # Review mode: any click in the timed content area is
                # navigation only. Segment bodies and resize edges must never
                # start an edit while video playback is active.
                if pos.x() >= self.CONTENT_LEFT_PAD:
                    t = self._pos_to_time(pos.x(), scroll_x)
                    if t >= 0:
                        self._manual_subtitle_selection = False
                        self.set_playhead(t)
                        self.seekRequested.emit(t)
                        self.seekRequestedMs.emit(int(t * 1000))
                        self._selection_drag = {"mode": "scrub"}
                        self.scrubStarted.emit()
                event.accept()
                return
            if in_ruler:
                t = self._pos_to_time(pos.x(), scroll_x)
                if t >= 0:
                    shift_held = bool(event.modifiers() & Qt.ShiftModifier)
                    drag_mode = None
                    if shift_held:
                        drag_mode = "new"
                    else:
                        edge_mode = self._selection_edge_at(pos.x(), scroll_x)
                        if edge_mode is not None:
                            drag_mode = edge_mode
                    if drag_mode is not None:
                        # Do not seek yet. A plain click is navigation, but a
                        # drag is range editing; defer the click seek until
                        # release so a selection never moves the playhead.
                        self._selection_drag = {
                            "anchor": t, "initial": self._selection_range,
                            "mode": drag_mode, "changed": False,
                        }
                        event.accept()
                        return
                    # A plain ruler click is explicit playback navigation, so
                    # return control of the subtitle highlight to the playhead
                    # after a previous manual segment edit.
                    self._manual_subtitle_selection = False
                    self.set_playhead(t)
                    self.seekRequested.emit(t)
                    self.seekRequestedMs.emit(int(t * 1000))
                    self._selection_drag = {"mode": "scrub"}
                    self.scrubStarted.emit()
                    event.accept()
                    return

            edge, lid = self._hit_test_edge(pos, scroll_x, scroll_y)
            if lid:
                track, layer = self._find_layer_by_id(lid)
                if track.locked:
                    if len(self._selected_layer_ids) > 1 and not (event.modifiers() & Qt.ControlModifier):
                        self.select_layer("")
                        self.layerSelected.emit("")
                    event.accept()
                    return
                if event.modifiers() & Qt.ControlModifier:
                    self._toggle_layer_selection(lid)
                    event.accept()
                    return
                if track.name in self.SOURCE_TRACK_NAMES:
                    self.select_layer(lid)
                    self.layerSelected.emit(lid)
                    if edge in ("left", "right"):
                        if not layer.locked:
                            self._drag_state = {
                                "type": f"source_resize_{edge}",
                                "layer_id": lid,
                                "track_id": track.id,
                                "layer": layer,
                                "edge": edge,
                                "anchor_x": pos.x() + scroll_x,
                                "start_time": layer.start,
                                "end_time": layer.end,
                                "preview_time": layer.start if edge == "left" else layer.end,
                            }
                        event.accept()
                        return
                    if not layer.locked:
                        self._drag_state = {
                            "type": "source_move",
                            "layer_id": lid,
                            "track_id": track.id,
                            "layer": layer,
                            "anchor_x": pos.x() + scroll_x,
                            "start_time": layer.start,
                            "preview_start": layer.start,
                        }
                    event.accept()
                    return
            if lid and edge in ("left", "right"):
                track, layer = self._find_layer_by_id(lid)
                if layer:
                    if bool(getattr(track, "locked", False)):
                        event.accept()
                        return
                    if bool(getattr(layer, "locked", False)) or layer.type == LayerType.BACKGROUND:
                        if self._selected_layer_id != lid or len(self._selected_layer_ids) > 1:
                            self._selected_layer_id = lid
                            self._invalidate_viewport_cache()
                        self.layerSelected.emit(lid)
                        self.viewport().update()
                        event.accept()
                        return
                    effective_end = self._get_effective_layer_end(layer)
                    row_idx = self._layer_row_index(track, layer)
                    prev_end, next_start = self._compute_row_neighbor_bounds(track, layer, row_idx)
                    self._drag_state = {
                        "type": f"resize_{edge}",
                        "layer_id": lid,
                        "track_id": str(getattr(track, "id", "") or ""),
                        "track": track,
                        "layer": layer,
                        "row_index": row_idx,
                        "bounds_row": row_idx,
                        "prev_end": prev_end,
                        "next_start": next_start,
                        "start_time": float(layer.start),
                        "end_time": float(effective_end),
                        "layer_start_x": float(self.CONTENT_LEFT_PAD + int(layer.start * self.pixels_per_second) - scroll_x),
                    }
                    setattr(layer, "row_index", row_idx)
                    self._selected_layer_id = lid
                    self._invalidate_viewport_cache()
                    self.layerSelected.emit(lid)
                    idx = self.segment_index_for_layer_id(lid)
                    if idx >= 0:
                        self._manual_subtitle_selection = True
                        self.segmentSelected.emit(idx)
                    self.viewport().update()
                    event.accept()
                    return

            elif lid:
                track, layer = self._find_layer_by_id(lid)
                if bool(getattr(track, "locked", False)):
                    event.accept()
                    return
                if bool(getattr(layer, "locked", False)) or layer.type == LayerType.BACKGROUND:
                    if self._selected_layer_id != lid or len(self._selected_layer_ids) > 1:
                        self._selected_layer_id = lid
                        self._invalidate_viewport_cache()
                    self.layerSelected.emit(lid)
                    self.viewport().update()
                    event.accept()
                    return
                self._selected_layer_id = lid
                self._invalidate_viewport_cache()
                self.layerSelected.emit(lid)
                idx = self.segment_index_for_layer_id(lid)
                if idx >= 0:
                    self._manual_subtitle_selection = True
                    self.segmentSelected.emit(idx)
                row_idx = self._layer_row_index(track, layer)
                prev_end, next_start = self._compute_row_neighbor_bounds(track, layer, row_idx)
                self._drag_state = {
                    "type": "move",
                    "layer_id": lid,
                    "track_id": str(getattr(track, "id", "") or ""),
                    "track": track,
                    "layer": layer,
                    "row_index": row_idx,
                    "bounds_row": row_idx,
                    "prev_end": prev_end,
                    "next_start": next_start,
                    "anchor_time": self._pos_to_time(pos.x(), scroll_x),
                    "start_time": float(layer.start),
                    "end_time": float(self._get_effective_layer_end(layer)),
                    "anchor_y": pos.y() + scroll_y,
                    "initial_row": row_idx,
                }
                if self.ripple_move and not (getattr(layer, "metadata", None) or {}).get("secondary_subtitle"):
                    self._drag_state["ripple_before_layers"] = copy.deepcopy(track.layers)
                    self._drag_state["ripple_snapshot"] = {
                        other.id: (other, float(other.start), float(other.end))
                        for other in track.layers
                        if other.id != lid and float(other.start) >= float(layer.start) - 0.0005
                    }
                    self._drag_state["ripple_push"] = 0.0
                    self._drag_state["ripple_anchor"] = None
                    self._drag_state["ripple_base_duration"] = float(self._duration)
                setattr(layer, "row_index", row_idx)
                self.viewport().update()
                event.accept()
                return

            if pos.x() >= self.CONTENT_LEFT_PAD:
                if len(self._selected_layer_ids) > 1:
                    self.select_layer("")
                    self.layerSelected.emit("")
                t = self._pos_to_time(pos.x(), scroll_x)
                if t >= 0:
                    self._manual_subtitle_selection = False
                    self.set_playhead(t)
                    self.seekRequested.emit(t)
                    self.seekRequestedMs.emit(int(t * 1000))
                    self._selection_drag = {"mode": "scrub"}
                    self.scrubStarted.emit()
                    event.accept()
                    return

        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        self._snap_guide_time = None
        if self._selection_drag is not None and event.button() == Qt.LeftButton:
            drag = self._selection_drag
            self._selection_drag = None
            if drag.get("mode") == "scrub":
                self.scrubFinished.emit(int(self._playhead * 1000))
                event.accept()
                return
            if not drag.get("changed", False) and drag.get("mode") == "new":
                t = float(drag["anchor"])
                self.set_playhead(t)
                self.seekRequested.emit(t)
                self.seekRequestedMs.emit(int(t * 1000))
            event.accept()
            return
        if self._drag_state and event.button() == Qt.LeftButton:
            drag = self._drag_state
            self._drag_state = None
            self._snap_guide_time = None
            self._set_cursor_if_changed(Qt.ArrowCursor)
            lid = drag["layer_id"]
            track, layer = self._find_layer_by_id(lid)
            if drag["type"] == "source_move":
                self._invalidate_viewport_cache()
                self.viewport().update()
                start = self._source_drag_start(drag, event.position().x(), self.horizontalScrollBar().value())
                if (not self._playing and layer is drag["layer"] and not track.locked and not layer.locked
                        and layer.start == drag["start_time"] and start != layer.start):
                    self.sourceMoveRequested.emit(lid, start)
                event.accept()
                return
            if drag["type"] in ("source_resize_left", "source_resize_right"):
                self._invalidate_viewport_cache()
                self.viewport().update()
                edge = drag.get("edge") or ("left" if drag["type"].endswith("left") else "right")
                orig_edge = drag.get("start_time") if edge == "left" else drag.get("end_time")
                new_time = drag.get("preview_time", orig_edge)
                if (new_time is not None and orig_edge is not None and not self._playing
                        and layer is not None and layer is drag["layer"]
                        and track is not None and not track.locked and not layer.locked
                        and abs(float(new_time) - float(orig_edge)) > 0.001):
                    self.sourceTrimRequested.emit(lid, edge, float(new_time))
                event.accept()
                return
            if layer and str(getattr(track, "id", "") or "") == str(drag.get("track_id", "") or ""):
                start = float(layer.start)
                end = float(self._get_effective_layer_end(layer))
                final_row = int(drag.get("row_index", 0) or 0)
                if (start == drag["start_time"] and end == drag["end_time"]
                        and final_row == drag.get("initial_row", final_row)):
                    self._invalidate_viewport_cache()
                    self.viewport().update()
                    event.accept()
                    return
                setattr(layer, "row_index", final_row)
                if isinstance(getattr(layer, "metadata", None), dict):
                    layer.metadata["row_index"] = final_row
                self._overlap_row_assignments.setdefault(str(track.id), {})[lid] = final_row
                # Compact overlay rows only on release. Keep the geometry of
                # unrelated tracks, particularly long subtitle tracks, intact.
                idx = self.segment_index_for_layer_id(lid)
                ripple_push = float(drag.get("ripple_push", 0.0) or 0.0)
                ripple_anchor = drag.get("ripple_anchor")
                if ripple_push > 0.0005 and ripple_anchor is not None:
                    before_layers = drag.get("ripple_before_layers") or []
                    after_layers = copy.deepcopy(track.layers)
                    if idx >= 0:
                        # Restore temporary visual positions so main_window applies the authoritative update cleanly.
                        for _other, orig_s, orig_e in (drag.get("ripple_snapshot") or {}).values():
                            _other.start, _other.end = orig_s, orig_e
                        self._overlap_layout_cache.pop(track.id, None)
                        self._track_viewport_index_cache.pop(track.id, None)
                        self.segmentRippleMoveRequested.emit(
                            idx, float(drag["start_time"]), start, float(ripple_anchor), ripple_push
                        )
                    else:
                        max_end = max((float(l.end) for l in track.layers), default=self._duration)
                        if max_end > self._duration:
                            self._duration = max_end
                            if self._timeline is not None:
                                self._timeline.duration = max(float(self._timeline.duration or 0.0), max_end)
                        self.overlayRippleMoveRequested.emit(
                            str(track.id), lid, before_layers, after_layers
                        )
                    self._invalidate_viewport_cache()
                    self.viewport().update()
                    self.update()
                    event.accept()
                    return
                if idx >= 0:
                    # Only actual edits should enter undo history or clear redo.
                    self.segmentTimingEditStarted.emit(idx, drag["start_time"], drag["end_time"])
                    # The segment callback updates TS1 together with linked blur.
                    self._overlap_layout_cache.pop(track.id, None)
                    self._track_viewport_index_cache.pop(track.id, None)
                else:
                    self.redraw_track(track)
                self.layerTimingChanged.emit(lid, start, end)
                if idx >= 0:
                    self.segmentTimingChanged.emit(idx, start, end)
            self._invalidate_viewport_cache()
            self.viewport().update()
            self.update()
        super().mouseReleaseEvent(event)

    def mouseMoveEvent(self, event) -> None:
        pos = event.position()
        scroll_x = self.horizontalScrollBar().value()
        scroll_y = self.verticalScrollBar().value()
        if self._playing:
            # The only allowed left-button interaction during playback is
            # scrub navigation established by mousePressEvent.
            if event.buttons() & Qt.LeftButton and self._selection_drag is not None:
                t = self._pos_to_time(pos.x(), scroll_x)
                if t >= 0:
                    self.set_playhead(t)
                    self.seekRequested.emit(t)
                    self.seekRequestedMs.emit(int(t * 1000))
            self._set_cursor_if_changed(Qt.ArrowCursor)
            event.accept()
            return

        if self._drag_state:
            drag = self._drag_state
            if drag["type"] == "source_move":
                drag["preview_start"] = self._source_drag_start(drag, pos.x(), scroll_x)
                self._set_cursor_if_changed(Qt.SizeAllCursor)
                self.viewport().update()
                event.accept()
                return
            if drag["type"] in ("source_resize_left", "source_resize_right"):
                target_time = self._pos_to_time(pos.x(), scroll_x)
                if self._video_time_warps:
                    target_time = TimeWarpService.timeline_to_media_time(
                        target_time, self._video_time_warps
                    )
                drag["preview_time"] = float(target_time)
                self._set_cursor_if_changed(Qt.SizeHorCursor)
                self.viewport().update()
                event.accept()
                return
            t = self._pos_to_time(pos.x(), scroll_x)
            t = max(0.0, min(t, self._duration))
            track = drag.get("track")
            layer = drag.get("layer")
            if track is None or layer is None:
                track, layer = self._find_layer_by_id(drag["layer_id"])
            if layer and str(getattr(track, "id", "") or "") == str(drag.get("track_id", "") or ""):
                if not hasattr(layer, "row_index"):
                    meta_row = (getattr(layer, "metadata", None) or {}).get("row_index") if isinstance(getattr(layer, "metadata", None), dict) else None
                    setattr(layer, "row_index", int(meta_row if meta_row is not None else (drag.get("row_index", 0) or 0)))
                old_row = getattr(layer, "row_index", 0)
                old_start, old_end = layer.start, layer.end
                old_snap_guide = self._snap_guide_time

                if drag["type"] == "move":
                    delta = t - float(drag["anchor_time"])
                    original_start = float(drag["start_time"])
                    original_end = float(drag["end_time"])
                    duration = max(self.MIN_DUR, original_end - original_start)
                    proposed_start = original_start + delta

                    if self._should_overlap_stack(track) and not self._is_region_track(track):
                        delta_y = (pos.y() + scroll_y) - float(drag.get("anchor_y", pos.y() + scroll_y))
                        row_delta = int(round(delta_y / float(max(1, self.CHILD_TRACK_H))))
                        target_row = max(0, int(drag.get("initial_row", 0)) + row_delta)
                        current_row = int(drag.get("row_index", drag.get("initial_row", 0)) or 0)
                        if target_row != current_row:
                            can_fit, _ = self._can_place_layer_on_row(track, layer, target_row, proposed_start, duration)
                            if can_fit:
                                drag["row_index"] = target_row
                                setattr(layer, "row_index", target_row)
                                if isinstance(getattr(layer, "metadata", None), dict):
                                    layer.metadata["row_index"] = target_row
                                self._overlap_row_assignments.setdefault(str(track.id), {})[drag["layer_id"]] = target_row
                                self.redraw_track(track)
                            else:
                                # Target row does not have enough room in this gap; keep on initial/current row
                                fallback_row = int(drag.get("initial_row", 0) or 0)
                                if drag.get("row_index") != fallback_row:
                                    drag["row_index"] = fallback_row
                                    setattr(layer, "row_index", fallback_row)
                                    if isinstance(getattr(layer, "metadata", None), dict):
                                        layer.metadata["row_index"] = fallback_row
                                    self._overlap_row_assignments.setdefault(str(track.id), {})[drag["layer_id"]] = fallback_row
                                    self.redraw_track(track)

                    ripple_snap = drag.get("ripple_snapshot")
                    if ripple_snap is not None and proposed_start > original_start:
                        new_start = self._apply_track_ripple_preview(
                            track, layer, proposed_start, duration, drag
                        )
                    else:
                        if ripple_snap is not None:
                            for other, orig_s, orig_e in ripple_snap.values():
                                other.start, other.end = orig_s, orig_e
                            drag["ripple_push"] = 0.0
                            drag["ripple_anchor"] = None
                        new_start = self._clamp_layer_move(
                            track, layer, proposed_start, proposed_start + duration
                        )
                    layer.start = new_start
                    layer.end = new_start + duration
                elif drag["type"] == "resize_left":
                    new_start = min(t, drag["end_time"] - self.MIN_DUR)
                    new_start = max(0.0, new_start)
                    new_start = self._clamp_layer_resize(track, layer, "left", new_start)
                    new_start = min(new_start, drag["end_time"] - self.MIN_DUR)
                    layer.start = new_start
                elif drag["type"] == "resize_right":
                    new_end = max(t, drag["start_time"] + self.MIN_DUR)
                    new_end = min(new_end, self._duration)
                    new_end = self._clamp_layer_resize(track, layer, "right", new_end)
                    new_end = max(new_end, drag["start_time"] + self.MIN_DUR)
                    layer.end = new_end

                row_changed = getattr(layer, "row_index", 0) != old_row
                start_changed = layer.start != old_start
                if not row_changed and not start_changed and layer.end == old_end:
                    if self._snap_guide_time != old_snap_guide:
                        self.viewport().update()
                    event.accept()
                    return

                if row_changed:
                    self._overlap_layout_cache.pop(track.id, None)
                    self._track_viewport_index_cache.pop(track.id, None)
                    new_row = getattr(layer, "row_index", 0)
                    prev_end, next_start = self._compute_row_neighbor_bounds(track, layer, new_row)
                    drag["bounds_row"] = new_row
                    drag["prev_end"] = prev_end
                    drag["next_start"] = next_start
                    drag.pop("_sorted_idx", None)
                else:
                    entry = self._overlap_layout_cache.get(track.id)
                    if entry is not None:
                        _sub_row_map, _max_rows, sorted_layers, sorted_starts, prefix_max_ends = entry
                        cur_idx = drag.get("_sorted_idx")
                        if not (isinstance(cur_idx, int) and 0 <= cur_idx < len(sorted_layers) and sorted_layers[cur_idx] is layer):
                            try:
                                cur_idx = sorted_layers.index(layer)
                            except ValueError:
                                cur_idx = -1
                        if cur_idx >= 0:
                            old_idx = cur_idx
                            new_idx = cur_idx
                            if start_changed:
                                new_start_val = float(getattr(layer, "start", 0.0) or 0.0)
                                sorted_starts[cur_idx] = new_start_val
                                while new_idx > 0 and sorted_starts[new_idx - 1] > new_start_val:
                                    sorted_starts[new_idx], sorted_starts[new_idx - 1] = sorted_starts[new_idx - 1], sorted_starts[new_idx]
                                    sorted_layers[new_idx], sorted_layers[new_idx - 1] = sorted_layers[new_idx - 1], sorted_layers[new_idx]
                                    new_idx -= 1
                                n_len = len(sorted_layers)
                                while new_idx + 1 < n_len and sorted_starts[new_idx + 1] < new_start_val:
                                    sorted_starts[new_idx], sorted_starts[new_idx + 1] = sorted_starts[new_idx + 1], sorted_starts[new_idx]
                                    sorted_layers[new_idx], sorted_layers[new_idx + 1] = sorted_layers[new_idx + 1], sorted_layers[new_idx]
                                    new_idx += 1
                            drag["_sorted_idx"] = new_idx
                            k_start = min(old_idx, new_idx)
                            k_end_forced = max(old_idx, new_idx)
                            max_end = prefix_max_ends[k_start - 1] if k_start > 0 else float("-inf")
                            for k in range(k_start, len(sorted_layers)):
                                old_val = prefix_max_ends[k]
                                max_end = max(max_end, self._layer_effective_end(sorted_layers[k]))
                                prefix_max_ends[k] = max_end
                                if k > k_end_forced and max_end == old_val:
                                    break
                        else:
                            self._overlap_layout_cache.pop(track.id, None)
                            self._track_viewport_index_cache.pop(track.id, None)
                self.viewport().update()
            event.accept()
            return

        if event.buttons() & Qt.LeftButton and self._selection_drag is not None:
            mode = self._selection_drag.get("mode")
            if mode == "scrub":
                t = self._pos_to_time(pos.x(), scroll_x)
                if t >= 0:
                    self.set_playhead(t)
                    self.seekRequested.emit(t)
                    self.seekRequestedMs.emit(int(t * 1000))
                # Auto-scroll when scrubbing near viewport edges
                viewport = self.viewport()
                if viewport:
                    vw = viewport.width()
                    if pos.x() < 30 and scroll_x > 0:
                        self.horizontalScrollBar().setValue(max(0, scroll_x - 40))
                    elif pos.x() > vw - 30:
                        max_scroll = self.horizontalScrollBar().maximum()
                        self.horizontalScrollBar().setValue(min(max_scroll, scroll_x + 40))
                self._set_cursor_if_changed(Qt.ArrowCursor)
                event.accept()
                return
            else:
                in_ruler = pos.y() < self.RULER_HEIGHT
                if in_ruler:
                    t = self._pos_to_time(pos.x(), scroll_x)
                    if t >= 0:
                        anchor = self._selection_drag["anchor"]
                        existing = self._selection_drag.get("initial")
                        if mode == "start" and existing:
                            self.set_selection_range(min(t, existing[1] - self.MIN_DUR), existing[1])
                            self._selection_drag["changed"] = True
                        elif mode == "end" and existing:
                            self.set_selection_range(existing[0], max(t, existing[0] + self.MIN_DUR))
                            self._selection_drag["changed"] = True
                        elif abs(t - anchor) >= self.MIN_DUR:
                            self.set_selection_range(anchor, t)
                            self._selection_drag["changed"] = True
                self._set_cursor_if_changed(Qt.ArrowCursor)
                event.accept()
                return

        edge, lid = self._hit_test_edge(pos, scroll_x, scroll_y)
        if lid and edge in ("left", "right"):
            self._set_cursor_if_changed(Qt.SizeHorCursor)
        elif lid and edge == "body":
            self._set_cursor_if_changed(Qt.SizeAllCursor)
        else:
            self._set_cursor_if_changed(Qt.ArrowCursor)
        super().mouseMoveEvent(event)

    def keyPressEvent(self, event) -> None:
        if self._playing:
            # Selection Range creation/clearing changes editing state; keep
            # it unavailable in review mode while allowing normal playback
            # shortcuts to propagate to the parent application.
            event.ignore()
            return
        if event.key() == Qt.Key_Escape:
            if (self._drag_state or {}).get("type") == "source_move":
                self._drag_state = None
                self._set_cursor_if_changed(Qt.ArrowCursor)
                self._invalidate_viewport_cache()
                self.viewport().update()
                event.accept()
                return
            if len(self._selected_layer_ids) > 1:
                self.select_layer("")
                self.layerSelected.emit("")
            self.clear_selection_range(); event.accept(); return
        if event.modifiers() & Qt.ControlModifier and event.key() == Qt.Key_BracketLeft:
            current = self._selection_range or (self._playhead, self._playhead + self.MIN_DUR)
            self.set_selection_range(self._playhead, current[1]); event.accept(); return
        if event.modifiers() & Qt.ControlModifier and event.key() == Qt.Key_BracketRight:
            current = self._selection_range or (max(0.0, self._playhead - self.MIN_DUR), self._playhead)
            self.set_selection_range(current[0], self._playhead); event.accept(); return
        super().keyPressEvent(event)

    def wheelEvent(self, event) -> None:
        if event.modifiers() & Qt.ControlModifier:
            delta = event.angleDelta().y()
            anchor_x = float(event.position().x())
            if delta > 0:
                self.zoom_in(anchor_x=anchor_x)
            elif delta < 0:
                self.zoom_out(anchor_x=anchor_x)
            event.accept()
        else:
            super().wheelEvent(event)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if self._data_only:
            return
        # A splitter can emit many resize events per drag. Coalesce them to
        # one refresh per UI frame and keep the subtitle overlap cache intact.
        if not self._resize_refresh_pending:
            self._resize_refresh_pending = True
            QTimer.singleShot(16, self._flush_resize_refresh)

    def _flush_resize_refresh(self) -> None:
        self._resize_refresh_pending = False
        self._refresh_scene_bounds_for_viewport()
        self._update_return_to_playhead_button()

    def scrollContentsBy(self, dx: int, dy: int) -> None:
        # Some platforms update the horizontal scrollbar directly for a
        # shift-wheel/trackpad gesture without emitting a slider action.
        # Treat that as manual navigation too, but never interrupt our own
        # short follow/return animation.
        if (
            dx
            and self._playing
            and self._playhead_follow_animation.state() != QAbstractAnimation.Running
        ):
            self._begin_manual_navigation()
        super().scrollContentsBy(dx, dy)

    def _pos_to_time(self, x: float, scroll_x: int) -> float:
        t = (x + scroll_x - self.CONTENT_LEFT_PAD) / self.pixels_per_second
        return max(0.0, min(t, self._duration))

    def _hit_test_layer(self, pos, scroll_x: int, scroll_y: int = 0) -> str:
        if not self._timeline:
            return ""
        click_y = pos.y() + scroll_y
        y = self.RULER_HEIGHT
        margin = 4
        for track in self._timeline.tracks:
            if not self.is_track_shown_on_timeline(track):
                continue
            th = self._track_heights.get(track.id, self.TRACK_DEFAULT_H)
            if not (y <= click_y <= y + th):
                y += th
                continue
            if track.name in self.SOURCE_TRACK_NAMES:
                plan = TimeWarpService.compile_plan(self._video_time_warps) if self.source_tracks_edited else ()
                for layer in track.layers:
                    if layer.visible:
                        _, x, w = self._source_bar_geometry(layer.start, layer.duration, plan)
                        if x <= pos.x() + scroll_x < x + w:
                            return layer.id
                return ""
            overlap_stack = self._should_overlap_stack(track)
            pps = max(0.001, self.pixels_per_second)
            min_bar_w = 1 if pps < 30.0 else 20
            if overlap_stack:
                candidates = self._overlap_candidates_in_row(
                    track, pos.x(), click_y, y, margin, scroll_x, pps, min_bar_w
                )
                for layer in candidates:
                    lx = self.CONTENT_LEFT_PAD + int(round(layer.start * pps)) - scroll_x
                    lw = max(int(round(layer.duration * pps)), min_bar_w)
                    if lx - 4 <= pos.x() <= lx + lw + 4:
                        return layer.id
                return ""
            for layer in track.layers:
                if not layer.visible:
                    continue
                lx = self.CONTENT_LEFT_PAD + int(round(layer.start * pps)) - scroll_x
                lw = max(int(round(layer.duration * pps)), min_bar_w)
                if lx - 4 <= pos.x() <= lx + lw + 4:
                    return layer.id
            return ""
        return ""

    def get_segment_row_index(self, index: int) -> int:
        """Return the current overlap row index for the segment at the given index."""
        if not self._timeline:
            return 0
        for track in self._timeline.tracks:
            if self._is_subtitle_track(track):
                for layer in track.layers:
                    meta = getattr(layer, "metadata", None) or {}
                    seg_idx = -1
                    if isinstance(meta, dict):
                        try:
                            seg_idx = int(meta.get("_seg_index", -1))
                        except (TypeError, ValueError):
                            seg_idx = -1
                    if seg_idx == -1:
                        try:
                            seg_idx = int(getattr(layer, "z_index", -1))
                        except (TypeError, ValueError):
                            seg_idx = -1
                    if seg_idx == index:
                        try:
                            return int(meta.get("row_index", 0) or 0)
                        except (TypeError, ValueError):
                            return 0
        return 0


TimelineView = EditorTimeline

