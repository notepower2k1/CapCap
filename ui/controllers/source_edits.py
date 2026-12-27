"""Coordinate original V1/A1 edits, shared history and asynchronous preview."""
from copy import deepcopy
import os

from PySide6.QtCore import QObject, QRunnable, QThreadPool, QTimer, Signal, Slot
from PySide6.QtWidgets import QMessageBox

from app.services.source_edits import SOURCE_TRACKS, can_merge_sources, edit_sources, merge_sources, render_plan
from app.services.time_warp_service import TimeWarpService
from ui.i18n import t


class _PreparePreview(QRunnable):
    def __init__(self, receiver, generation, source, plan, cache):
        super().__init__()
        self.receiver, self.generation = receiver, generation
        self.source, self.plan, self.cache = source, plan, cache

    def run(self):
        try:
            from app.services.source_render import edited_audio, has_source_edits, prepared_source
            from app.video_processor import cancelable_encoding
            preview_threads = max(1, min(2, (os.cpu_count() or 4) // 2))
            is_stale = lambda: self.generation != self.receiver._generation
            with cancelable_encoding(is_stale):
                result = prepared_source(self.source, self.plan, self.cache, threads=preview_threads)
                audio_result = ""
                if has_source_edits(self.plan, "audio"):
                    candidate = edited_audio(self.source, self.plan, self.cache)
                    if candidate and str(candidate) != str(self.source) and str(candidate).lower().endswith(".wav"):
                        audio_result = str(candidate)
            error = ""
        except InterruptedError:
            result, audio_result, error = "", "", ""
        except Exception as exc:
            result, audio_result, error = "", "", str(exc)
        try:
            self.receiver.ready.emit(self.generation, self.source, str(result), audio_result, error)
        except RuntimeError:
            pass  # Window closed while FFmpeg was running.


class SourceEdits(QObject):
    ready = Signal(int, str, str, str, str)

    def __init__(self, gui):
        super().__init__(gui)
        self.gui = gui
        self.linked = True
        self.ripple = False
        self.proxy = ""
        self.audio_proxy = ""
        self.edl_uri = ""
        self.direct_preview = False
        self._backend_wait = 0
        self._plan = {}
        self._generation = 0
        self._running = False
        self._pending = False
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._prepare)
        self.ready.connect(self._prepared)

    def tracks(self):
        return [tr for tr in self.gui.timeline._timeline.tracks if tr.name in SOURCE_TRACKS]

    def plan(self):
        return deepcopy(self._plan)

    @property
    def has_changes(self):
        return bool(self._plan)

    def draft_plan(self):
        if not self.gui.timeline.source_tracks_edited:
            return {}
        return render_plan(self.tracks(), self.duration(), keep_splits=True)

    def in_video_gap(self, position_ms):
        """position_ms is on the source (media) clock."""
        if not self._plan:
            return False
        sec = position_ms / 1000
        return not any(c["start"] <= sec < c["end"] for c in self._plan["video"])

    def _sync_link(self):
        bar = getattr(self.gui, "source_link_bar", None)
        if bar is not None:
            bar.set_source_linked(self.linked)
        btn = getattr(self.gui, "timeline_ripple_btn", None)
        if btn is not None:
            blocked = btn.blockSignals(True)
            btn.setChecked(bool(self.ripple))
            btn.blockSignals(blocked)
        tl = getattr(self.gui, "timeline", None)
        if tl is not None:
            tl.ripple_move = bool(self.ripple)

    def set_ripple(self, enabled):
        self.ripple = bool(enabled)
        self._sync_link()
        self.gui.persist_current_timeline_project_data(include_segments=False)
        self.gui.refresh_ui_state()

    def set_linked(self, linked):
        if self.gui._preview_is_playing():
            self._sync_link()
            return
        self.linked = bool(linked)
        self._sync_link()
        self.gui.persist_current_timeline_project_data(include_segments=False)
        self.gui.refresh_ui_state()

    def reset(self):
        self._generation += 1
        self._pending = False
        self._timer.stop()
        self._plan = {}
        self.proxy = ""
        self.audio_proxy = ""
        self.edl_uri = ""
        self.direct_preview = False
        self.linked = True
        self.ripple = False
        self.gui.timeline.source_tracks_edited = False
        self._sync_link()

    def restore(self, state, restored):
        self.reset()
        settings = state.settings or {}
        self.linked = bool(settings.get("source_tracks_linked", True))
        self.ripple = bool(settings.get("source_tracks_ripple", False))
        self._sync_link()
        if restored and settings.get("source_tracks_edited"):
            tl = self.gui.timeline
            if not tl._base_video_duration:
                tl._base_video_duration = float(settings.get("source_edit_duration") or 0.0)
            tl.source_tracks_edited = True
            self._update_plan(float(settings.get("source_edit_duration") or self.duration()))

    def duration(self):
        tl = self.gui.timeline
        return float(tl._base_video_duration or tl._duration)

    def save(self, state):
        state.set_setting("source_tracks_linked", self.linked)
        state.set_setting("source_tracks_ripple", self.ripple)
        state.set_setting("source_tracks_edited", self.gui.timeline.source_tracks_edited)
        state.set_setting("source_edit_duration", self.duration())

    def _update_plan(self, duration):
        plan = render_plan(self.tracks(), duration) if self.gui.timeline.source_tracks_edited else {}
        if plan == self._plan:
            return
        self._generation += 1
        self._plan = plan
        self.proxy = ""
        self.audio_proxy = ""
        self.edl_uri = ""
        self.direct_preview = False
        self._timer.start(40 if plan else 0)

    def _prepare(self):
        gui = self.gui
        if getattr(gui, "performance_mode", False):
            return
        source = gui.video_path_edit.text().strip()
        if not source or not os.path.isfile(source):
            return
        if not self._plan:
            self._pending = False
            self.edl_uri = ""
            self.direct_preview = False
            gui.statusBar().clearMessage()
            gui.last_preview_video_path = ""
            gui._apply_preview_audio_track_selection()
            return
        player = getattr(gui, "media_player", None)
        # The mpv backend and its native audio sink initialize lazily (e.g. while a
        # project is opening). Wait briefly instead of falling back to a slow FFmpeg proxy.
        backend_name = getattr(player, "backend_name", "")
        if (backend_name == "bootstrap"
                or (backend_name == "mpv" and getattr(player, "_native_audio_initializing", False) is True)):
            if self._backend_wait < 50:
                self._backend_wait += 1
                self._timer.start(200)
                return
        self._backend_wait = 0
        can_direct_preview = (
            getattr(player, "backend_name", "") == "mpv"
            and bool(getattr(player, "_native_audio_active", False))
            and getattr(player, "_native_audio_engine", None) is not None
        )
        if can_direct_preview:
            try:
                from app.services.render_plan import PLAN_EPS, edited_parts
                from app.services.source_render import build_mpv_edl, has_source_edits
                if any(abs(part.speed - 1.0) > PLAN_EPS for part in edited_parts(self._plan, "audio")):
                    raise RuntimeError("Direct audio speed preview unavailable")
                edl_uri = ""
                if has_source_edits(self._plan, "video"):
                    edl_uri = build_mpv_edl(source, self._plan, gui.get_project_temp_dir("source_edits"))
                    if not edl_uri:
                        raise RuntimeError("Direct EDL preview unavailable")
                self._pending = False
                self.proxy = ""
                self.audio_proxy = ""
                self.edl_uri = edl_uri
                self.direct_preview = True
                gui.statusBar().clearMessage()
                gui.last_preview_video_path = ""
                gui._apply_preview_audio_track_selection()
                return
            except Exception as exc:
                gui.log(f"[Timeline] Direct EDL preview fallback: {exc}")
        if self._running:
            self._pending = True
            return
        gui.statusBar().showMessage(t("Preparing edited source preview…"))
        self._running = True
        QThreadPool.globalInstance().start(_PreparePreview(
            self, self._generation, source, self.plan(), gui.get_project_temp_dir("source_edits")))

    @Slot(int, str, str, str, str)
    def _prepared(self, generation, source, path, audio_path, error):
        gui = self.gui
        self._running = False
        if self._pending:
            self._pending = False
            self._timer.start(0)
        if generation != self._generation or source != gui.video_path_edit.text().strip():
            return
        if error:
            gui.log(f"[Timeline] Source preview failed: {error}")
            gui.statusBar().showMessage(t("Could not prepare the edited preview."), 8000)
            return
        gui.statusBar().clearMessage()
        self.proxy = path
        self.audio_proxy = audio_path
        gui.last_preview_video_path = ""
        gui._apply_preview_audio_track_selection()

    def can_merge_selected(self):
        tl = self.gui.timeline
        selected = getattr(tl, "_selected_layer_id", "")
        if not selected or self.gui._preview_is_playing():
            return False
        ids = set(getattr(tl, "_selected_layer_ids", None) or {selected})
        tracks = self.tracks()
        if not any(c.id in ids for tr in tracks for c in tr.layers):
            return False
        if not all(tr.name in SOURCE_TRACKS for i in ids for tr, _ in (tl._find_layer_by_id(i),) if tr is not None):
            return False
        return can_merge_sources(tracks, ids, self.linked)

    def move(self, layer_id, new_start):
        self.edit("move", {layer_id}, new_start=new_start, ripple=self.ripple)

    def edit(self, operation, ids, *, selection=None, new_start=None, ripple=False):
        gui = self.gui
        tl = gui.timeline
        tracks = self.tracks()
        selected = [c for tr in tracks for c in tr.layers if c.id in ids]
        if not selected or gui._preview_is_playing():
            return False
        duration = self.duration()
        cuts, delta = [], 0
        if operation == "split":
            if len(selected) != 1:
                return False
            clip = selected[0]
            if selection:
                points = [TimeWarpService.timeline_to_media_time(s, gui.video_time_warps) for s in selection]
            else:
                preview_time = getattr(gui, "_preview_layer_time", None)
                warps = getattr(gui, "video_time_warps", None)
                if warps and callable(preview_time):
                    points = [TimeWarpService.timeline_to_media_time(preview_time(gui), warps)]
                else:
                    points = [gui.media_player.position() / 1000]
            for point in sorted(points):
                clip_end = clip.end if tl.source_tracks_edited else min(duration, clip.end)
                if (cuts[-1] if cuts else clip.start) + .1 <= point <= clip_end - .1:
                    cuts.append(point)
            if not cuts:
                QMessageBox.information(gui, t("Split Layer"), t("Place the playhead or selection boundary inside the selected layer before splitting."))
                return False
        elif operation == "move":
            delta = round(new_start - selected[0].start, 3)
            if not delta:
                return False
        before = {tr.name: deepcopy(tr.layers) for tr in tracks}
        try:
            # Legacy projects stretched V1/A1 to match the longest subtitle.
            current = deepcopy(tracks)
            if not tl.source_tracks_edited:
                for tr in current:
                    for c in tr.layers:
                        c.end = duration
            if operation == "merge":
                changed = merge_sources(current, ids, self.linked)
            else:
                changed = edit_sources(current, ids, self.linked, operation, cuts=cuts,
                                       delta=delta, duration=duration, ripple=ripple)
        except ValueError as exc:
            QMessageBox.information(gui, t("Timeline"), t(str(exc)))
            return False
        if not changed:
            return False
        if operation == "delete":
            prompt = ("Remove the selected video and audio intervals? Other tracks and source files will be kept."
                      if len(changed) == 2 else
                      "Remove the selected source video clips? Gaps will show the background or black."
                      if "V1 Video" in changed else
                      "Remove the selected source audio clips? Gaps will be silent.")
            if QMessageBox.warning(gui, t("Delete source clips"), t(prompt),
                                   QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
                return False
        selected_after = "" if operation == "delete" else selected[0].id
        if operation == "split":
            src_track = next(tr.name for tr in tracks if any(c.id == selected[0].id for c in tr.layers))
            cut_target = round(cuts[-1], 3)
            new_piece = next((c for c in changed.get(src_track, ()) if abs(c.start - cut_target) <= 0.001), None)
            if new_piece is not None:
                selected_after = new_piece.id
        elif operation == "merge":
            src_track = next(tr.name for tr in tracks if any(c.id == selected[0].id for c in tr.layers))
            surviving = sorted(changed.get(src_track, ()), key=lambda c: c.start)
            anchor = min(c.start for tr, c in [(tr, c) for tr in tracks for c in tr.layers if c.id in ids] if tr.name == src_track)
            pick = next((c for c in surviving if c.start <= anchor <= c.end), surviving[0] if surviving else None)
            if pick is not None:
                selected_after = pick.id
        entry = dict(type="source_edit", op=operation, before=before, after={tr.name: changed.get(tr.name, tr.layers) for tr in current},
                     edited_before=tl.source_tracks_edited, selected_before=tl._selected_layer_id,
                     selected_after=selected_after)
        self.apply(entry, True)
        gui._push_timeline_undo_entry(entry)
        return True

    def apply(self, entry, after):
        gui = self.gui
        tl = gui.timeline
        tl.source_tracks_edited = after or entry["edited_before"]
        side = "after" if after else "before"
        for track in self.tracks():
            track.layers[:] = deepcopy(entry[side][track.name])
        tl._selected_layer_id = entry["selected_" + side]
        tl.clear_selection_range()
        base_dur = self.duration()
        warps = getattr(gui, "video_time_warps", None) or getattr(tl, "_video_time_warps", None)
        warped_base_end = TimeWarpService.media_to_timeline_time(base_dur, warps) if warps else base_dur
        content_end = max(base_dur, warped_base_end, tl._source_tracks_end())
        if tl._timeline is not None:
            other_end = max(
                (float(layer.end) for tr in tl._timeline.tracks if tr.name not in SOURCE_TRACKS for layer in tr.layers),
                default=0.0,
            )
            content_end = max(content_end, other_end)
            tl._timeline.duration = content_end
        tl._duration = content_end
        tl._invalidate_viewport_cache()
        tl._redraw()
        plan_before = self._plan
        self._update_plan(self.duration())
        if self._plan != plan_before:
            gui.schedule_viewport_waveform_refresh()
            gui.schedule_viewport_thumbnail_refresh()
        gui.on_timeline_layer_selected(tl._selected_layer_id)
        gui.persist_current_timeline_project_data(include_segments=False)
        gui.refresh_ui_state()

def layer_editable(gui, track, layer):
    if track is None or layer is None or track.locked or layer.locked:
        return False
    if track.name in SOURCE_TRACKS:
        if gui.source_edits.linked:
            for other in gui.source_edits.tracks():
                if other.locked or any(c.locked and c.start < layer.end and c.end > layer.start
                                       for c in other.layers):
                    return False
        return True
    kind = getattr(layer.type, "value", layer.type)
    return (kind in {"dub_subtitle", "subtitle", "blur", "mask", "text", "background"}
            or (kind == "image" and track.name == "L1 Logo")
            or (kind == "audio" and gui._is_music_layer_track(track)))


def update_edit_buttons(gui, playing):
    if not hasattr(gui, "timeline_split_btn") or not hasattr(gui, "timeline_delete_btn"):
        return
    timeline = gui.timeline
    selected = getattr(timeline, "_selected_layer_id", "")
    allowed = not playing
    ids = getattr(timeline, "_selected_layer_ids", None) or {selected}
    if selected:
        allowed = allowed and all(layer_editable(gui, *timeline._find_layer_by_id(i)) for i in ids)
    else:
        allowed = allowed and bool(gui.get_active_segments())
    gui.timeline_delete_btn.setEnabled(allowed)
    gui.timeline_split_btn.setEnabled(allowed and len(ids) == 1)


def delete_multiple(gui, ids):
    """Resolve selection before any redraw; subtitle IDs may change on rebuild."""
    tl = gui.timeline
    targets = [tl._find_layer_by_id(i) for i in ids]
    if not all(layer_editable(gui, tr, c) for tr, c in targets):
        return
    source_ids = {c.id for tr, c in targets if tr.name in SOURCE_TRACKS}
    entries = []
    gui._collect_timeline_history = entries
    try:
        if source_ids and not gui.source_edits.edit("delete", source_ids):
            return
        for tr, clip in sorted(targets, key=lambda pair: pair[1].start, reverse=True):
            if tr.name in SOURCE_TRACKS:
                continue
            current = tl._find_layer_by_id(clip.id)[1]
            if current is None and tr.name in ("TS1", "TS2", "S1"):
                clip_key = (round(clip.start, 6), round(clip.end, 6), str(getattr(clip, "text", "") or ""))
                current = next((c for track in tl._timeline.tracks if track.name == tr.name
                                for c in track.layers
                                if (round(c.start, 6), round(c.end, 6), str(getattr(c, "text", "") or "")) == clip_key), None)
            if current is not None:
                tl._selected_layer_id = current.id
                gui.delete_selected_timeline_segment()
    finally:
        gui._collect_timeline_history = None
        if entries:
            gui._push_timeline_undo_entry(dict(type="multi_delete", entries=entries))


def replay_multiple(gui, entry, undo):
    # Existing handlers also maintain each layer's inspector and preview.
    origin = gui._timeline_timing_undo_stack if undo else gui._timeline_timing_redo_stack
    dest = gui._timeline_timing_redo_stack if undo else gui._timeline_timing_undo_stack
    replay = gui.undo_last_timeline_timing_edit if undo else gui.redo_last_timeline_timing_edit
    rollback = gui.redo_last_timeline_timing_edit if undo else gui.undo_last_timeline_timing_edit
    inverse = []
    for item in reversed(entry["entries"]):
        origin.append(item)
        if not replay():
            if origin and origin[-1] is item:
                origin.pop()
            for inv in reversed(inverse):
                dest.append(inv)
                if rollback() and origin:
                    origin.pop()
                elif dest and dest[-1] is inv:
                    dest.pop()
            origin.append(entry)
            gui._refresh_timeline_history_buttons()
            return False
        inverse.append(dest.pop())
    dest.append(dict(type="multi_delete", entries=inverse))
    gui._refresh_timeline_history_buttons()
    return True
