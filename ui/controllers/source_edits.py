"""Coordinate original V1/A1 edits, shared history and asynchronous preview."""
from copy import deepcopy
import math
import os

from PySide6.QtCore import QObject, QRunnable, QThreadPool, QTimer, Signal, Slot
from PySide6.QtWidgets import QFileDialog, QMessageBox

from app.services.media_sources import (
    PRIMARY_SOURCE_ID,
    build_media_registry,
    find_missing_sources,
    probe_media_source,
    register_media_source,
    relink_media_source,
)
from app.services.render_plan import EDIT_EPS as EPS
from app.services.source_edits import (
    SOURCE_TRACKS,
    apply_ripple_delete_to_auxiliary_tracks,
    apply_ripple_delete_to_segments,
    can_merge_sources,
    copy_source_clips,
    duplicate_source_clips,
    edit_sources,
    merge_sources,
    partition,
    paste_source_clips,
    render_plan,
    ripple_delete_sources,
    trim_sources,
)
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
        self._clipboard = None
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

    def _primary_video_path(self) -> str:
        try:
            edit = getattr(self.gui, "video_path_edit", None)
            return str(edit.text()).strip() if edit is not None and hasattr(edit, "text") else ""
        except Exception:
            return ""

    def media_sources(self) -> dict:
        tl = getattr(getattr(self.gui, "timeline", None), "_timeline", None)
        if tl is None:
            return {}
        tl.media_sources = build_media_registry(
            self._primary_video_path(), getattr(tl, "media_sources", None)
        )
        return tl.media_sources

    def plan_sources(self) -> dict[str, str]:
        return {
            sid: str(entry.get("path") or "")
            for sid, entry in self.media_sources().items()
            if isinstance(entry, dict) and entry.get("path")
        }

    def missing_sources(self) -> list[dict]:
        return find_missing_sources(
            self.tracks(), self.media_sources(), default_path=self._primary_video_path()
        )

    def draft_plan(self):
        if not self.gui.timeline.source_tracks_edited:
            return {}
        return render_plan(self.tracks(), self.duration(), keep_splits=True, sources=self.plan_sources())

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

    def cancel_pending_preview(self):
        self._generation += 1
        timer = getattr(self, "_timer", None)
        stop = getattr(timer, "stop", None)
        if callable(stop):
            stop()
        self._pending = False
        self._running = False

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
        try:
            model = getattr(getattr(self.gui, "timeline", None), "_timeline", None)
            if model is not None:
                saved_sources = getattr(model, "media_sources", None)
                if not saved_sources:
                    saved_sources = settings.get("media_sources")
                model.media_sources = build_media_registry(
                    self._primary_video_path(), saved_sources
                )
            missing = self.missing_sources()
            if missing:
                summary = ", ".join(
                    f"{item.get('label') or item.get('source_id') or '?'} ({item.get('path') or 'missing'})"
                    for item in missing
                )
                self.gui.log(f"[Timeline] Missing media source(s): {summary}")
        except Exception as exc:
            try:
                self.gui.log(f"[Timeline] Could not restore media sources: {exc}")
            except Exception:
                pass

    def duration(self):
        tl = self.gui.timeline
        return float(tl._base_video_duration or tl._duration)

    def save(self, state):
        state.set_setting("source_tracks_linked", self.linked)
        state.set_setting("source_tracks_ripple", self.ripple)
        state.set_setting("source_tracks_edited", self.gui.timeline.source_tracks_edited)
        state.set_setting("source_edit_duration", self.duration())
        state.set_setting("media_sources", deepcopy(self.media_sources()))

    def _update_plan(self, duration):
        plan = (
            render_plan(self.tracks(), duration, sources=self.plan_sources())
            if self.gui.timeline.source_tracks_edited else {}
        )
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
        try:
            missing = self.missing_sources()
        except Exception:
            missing = []
        if missing:
            self._pending = False
            gui.statusBar().showMessage(
                t("Missing media source file. Relink it to preview or export."), 8000
            )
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

    def _media_durations(self) -> dict[str, float]:
        durations: dict[str, float] = {}
        try:
            sources = self.media_sources()
        except Exception:
            return durations
        for source_id, entry in (sources or {}).items():
            if not isinstance(entry, dict):
                continue
            try:
                duration = float(entry.get("duration") or 0.0)
            except (TypeError, ValueError):
                duration = 0.0
            if duration > 0.0:
                durations[str(source_id)] = duration
        return durations

    def _current_playhead_source_time(self) -> float:
        gui = self.gui
        tl = getattr(gui, "timeline", None)
        warps = getattr(gui, "video_time_warps", None)
        if warps:
            preview_time = getattr(gui, "_preview_layer_time", None)
            if callable(preview_time):
                try:
                    timeline_time = float(preview_time(gui))
                except Exception:
                    timeline_time = float(getattr(tl, "_playhead", 0.0) or 0.0)
            else:
                timeline_time = float(getattr(tl, "_playhead", 0.0) or 0.0)
            try:
                return float(TimeWarpService.timeline_to_media_time(timeline_time, warps))
            except Exception:
                return timeline_time
        player = getattr(gui, "media_player", None)
        if player is not None and callable(getattr(player, "position", None)):
            try:
                return float(player.position()) / 1000.0
            except Exception:
                pass
        return float(getattr(tl, "_playhead", 0.0) or 0.0)

    def _selected_source_ids(self) -> set[str]:
        tl = self.gui.timeline
        selected = set(getattr(tl, "_selected_layer_ids", None) or set())
        if not selected:
            selected_id = getattr(tl, "_selected_layer_id", "")
            if selected_id:
                selected = {selected_id}
        present = {c.id for tr in self.tracks() for c in tr.layers}
        return {i for i in selected if i in present}

    def _normalized_current_tracks(self):
        tl = self.gui.timeline
        current = deepcopy(self.tracks())
        if not tl.source_tracks_edited:
            duration = self.duration()
            for tr in current:
                for clip in tr.layers:
                    clip.end = duration
        return current

    def trim(self, layer_id, edge, new_time) -> bool:
        gui = self.gui
        tl = gui.timeline
        if gui._preview_is_playing():
            return False
        if edge not in ("left", "right"):
            return False
        if not any(c.id == layer_id for tr in self.tracks() for c in tr.layers):
            return False
        before = {tr.name: deepcopy(tr.layers) for tr in self.tracks()}
        current = self._normalized_current_tracks()
        try:
            changed = trim_sources(
                current,
                layer_id,
                edge,
                float(new_time),
                self.linked,
                media_durations=self._media_durations(),
            )
        except ValueError as exc:
            QMessageBox.information(gui, t("Timeline"), t(str(exc)))
            return False
        if not changed:
            return False
        entry = dict(
            type="source_edit",
            op="trim",
            before=before,
            after={tr.name: changed.get(tr.name, tr.layers) for tr in current},
            edited_before=tl.source_tracks_edited,
            selected_before=tl._selected_layer_id,
            selected_after=layer_id,
        )
        self.apply(entry, True)
        gui._push_timeline_undo_entry(entry)
        return True

    def copy_selected(self) -> bool:
        ids = self._selected_source_ids()
        if not ids:
            return False
        current = self._normalized_current_tracks()
        self._clipboard = copy_source_clips(current, ids, self.linked)
        count = len(self._clipboard.get("items", [])) if isinstance(self._clipboard, dict) else 0
        status_bar = getattr(self.gui, "statusBar", None)
        if callable(status_bar):
            try:
                status_bar().showMessage(t("Copied {n} clip(s).", n=count), 2500)
            except Exception:
                pass
        return bool(self._clipboard)

    def has_clipboard(self) -> bool:
        return bool(self._clipboard)

    def paste_at_playhead(self, insert_at=None) -> bool:
        gui = self.gui
        tl = gui.timeline
        if gui._preview_is_playing() or not self._clipboard:
            return False
        at = self._current_playhead_source_time() if insert_at is None else float(insert_at)
        before = {tr.name: deepcopy(tr.layers) for tr in self.tracks()}
        current = self._normalized_current_tracks()
        existing_ids = {c.id for tr in current for c in tr.layers}
        try:
            changed = paste_source_clips(current, self._clipboard, at, self.linked)
        except ValueError as exc:
            QMessageBox.information(gui, t("Timeline"), t(str(exc)))
            return False
        if not changed:
            return False
        items = self._clipboard.get("items", []) if isinstance(self._clipboard, dict) else []
        primary_track = items[0].get("track_name") if items and isinstance(items[0], dict) else ""
        candidate_tracks = []
        if "V1 Video" in changed:
            candidate_tracks.append("V1 Video")
        if primary_track in changed and primary_track not in candidate_tracks:
            candidate_tracks.append(primary_track)
        candidate_tracks.extend(
            tr.name for tr in current if tr.name not in candidate_tracks
        )
        selected_after = ""
        for name in candidate_tracks:
            selected_after = next(
                (c.id for c in changed.get(name, ()) if c.id not in existing_ids), ""
            )
            if selected_after:
                break
        entry = dict(
            type="source_edit",
            op="paste",
            before=before,
            after={tr.name: changed.get(tr.name, tr.layers) for tr in current},
            edited_before=tl.source_tracks_edited,
            selected_before=tl._selected_layer_id,
            selected_after=selected_after,
        )
        self.apply(entry, True)
        gui._push_timeline_undo_entry(entry)
        return True

    def duplicate_selected(self) -> bool:
        gui = self.gui
        tl = gui.timeline
        if gui._preview_is_playing():
            return False
        ids = self._selected_source_ids()
        if not ids:
            return False
        before = {tr.name: deepcopy(tr.layers) for tr in self.tracks()}
        current = self._normalized_current_tracks()
        existing_ids = {c.id for tr in current for c in tr.layers}
        try:
            changed = duplicate_source_clips(current, ids, self.linked)
        except ValueError as exc:
            QMessageBox.information(gui, t("Timeline"), t(str(exc)))
            return False
        if not changed:
            return False
        selected_after = tl._selected_layer_id
        for tr in current:
            new_id = next(
                (c.id for c in changed.get(tr.name, ()) if c.id not in existing_ids), ""
            )
            if new_id:
                selected_after = new_id
                break
        entry = dict(
            type="source_edit",
            op="duplicate",
            before=before,
            after={tr.name: changed.get(tr.name, tr.layers) for tr in current},
            edited_before=tl.source_tracks_edited,
            selected_before=tl._selected_layer_id,
            selected_after=selected_after,
        )
        self.apply(entry, True)
        gui._push_timeline_undo_entry(entry)
        return True

    def ripple_delete(self, ids=None) -> bool:
        gui = self.gui
        tl = gui.timeline
        if gui._preview_is_playing():
            return False
        target_ids = self._selected_source_ids() if ids is None else {str(i) for i in ids}
        if not target_ids:
            return False
        before = {tr.name: deepcopy(tr.layers) for tr in self.tracks()}
        current = self._normalized_current_tracks()
        try:
            changed, deleted_intervals = ripple_delete_sources(
                current, target_ids, self.linked
            )
        except ValueError as exc:
            QMessageBox.information(gui, t("Timeline"), t(str(exc)))
            return False
        if not changed:
            return False
        entry = dict(
            type="source_edit",
            op="ripple_delete",
            before=before,
            after={tr.name: changed.get(tr.name, tr.layers) for tr in current},
            edited_before=tl.source_tracks_edited,
            selected_before=tl._selected_layer_id,
            selected_after="",
        )
        model = getattr(tl, "_timeline", None)
        if (self.linked or "V1 Video" in changed) and model is not None:
            model_tracks = list(getattr(model, "tracks", []) or [])
            aux_before_all = {
                tr.name: deepcopy(tr.layers)
                for tr in model_tracks
                if tr.name not in SOURCE_TRACKS
            }
            aux_changed = apply_ripple_delete_to_auxiliary_tracks(
                model_tracks, deleted_intervals
            )
            aux_after = {
                name: deepcopy(layers)
                for name, layers in (aux_changed or {}).items()
                if name in aux_before_all
            }
            aux_before = {name: aux_before_all[name] for name in aux_after}
            if aux_after and aux_after != aux_before:
                entry["aux_before"] = aux_before
                entry["aux_after"] = aux_after
            segs_before = deepcopy(getattr(gui, "current_segments", None))
            if isinstance(segs_before, list):
                segs_after = apply_ripple_delete_to_segments(segs_before, deleted_intervals)
                if segs_after is not None and segs_after != segs_before:
                    entry["segs_before"] = segs_before
                    entry["segs_after"] = segs_after
            trans_before = deepcopy(getattr(gui, "current_translated_segments", None))
            if isinstance(trans_before, list):
                trans_after = apply_ripple_delete_to_segments(trans_before, deleted_intervals)
                if trans_after is not None and trans_after != trans_before:
                    entry["trans_before"] = trans_before
                    entry["trans_after"] = trans_after
        self.apply(entry, True)
        gui._push_timeline_undo_entry(entry)
        return True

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

    def ensure_sources_available(self, parent=None) -> bool:
        missing = self.missing_sources()
        if not missing:
            return True
        owner = parent or self.gui
        for item in missing:
            label = item.get("label") or item.get("source_id") or ""
            answer = QMessageBox.warning(
                owner,
                t("Missing Media Source"),
                t(
                    "Media file for '{label}' could not be found.\n\nDo you want to locate a replacement file?",
                    label=label,
                ),
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.Yes,
            )
            if answer != QMessageBox.Yes:
                return False
            new_path, _ = QFileDialog.getOpenFileName(
                owner,
                t("Relink Source…"),
                "",
                t("Video Files (*.mp4 *.mkv *.avi *.mov *.webm)"),
            )
            if not new_path or not self.relink_source(item["source_id"], new_path):
                return False
        return not self.missing_sources()

    def append_video_clip(self, path: str, *, probe_fn=None) -> bool:
        gui = self.gui
        if gui._preview_is_playing():
            return False
        path = str(path or "").strip()
        if not path or not os.path.isfile(path):
            return False
        try:
            info = (probe_fn or probe_media_source)(path)
        except Exception:
            info = {}
        if not isinstance(info, dict):
            info = {}
        try:
            clip_duration = float(info.get("duration") or 0.0)
        except (TypeError, ValueError):
            clip_duration = 0.0
        if not info.get("has_video") or clip_duration <= 0.0:
            QMessageBox.warning(
                gui, t("Error"), t("Could not read the selected video clip.")
            )
            return False
        tl = gui.timeline
        before = {tr.name: deepcopy(tr.layers) for tr in self.tracks()}
        sources_before = deepcopy(self.media_sources())
        current = deepcopy(self.tracks())
        sources_after = deepcopy(sources_before)
        primary_path = self._primary_video_path()
        if (
            primary_path
            and os.path.isfile(primary_path)
            and PRIMARY_SOURCE_ID not in sources_after
        ):
            sources_after = build_media_registry(primary_path, sources_after)
        sid, entry = register_media_source(
            sources_after, path, probe_fn=lambda _p: info
        )
        if not tl.source_tracks_edited:
            duration = self.duration()
            for tr in current:
                for clip in tr.layers:
                    clip.end = duration
        append_start = round(max(self.duration(), tl._source_tracks_end()), 3)
        append_end = round(append_start + clip_duration, 3)
        from app.layers.audio import AudioLayer
        from app.layers.video import VideoLayer

        v1 = next((tr for tr in current if tr.name == "V1 Video"), None)
        a1 = next((tr for tr in current if tr.name == "A1 Audio"), None)
        if v1 is None:
            return False
        entry_label = entry.get("label") or os.path.basename(entry.get("path") or path)
        entry_path = entry.get("path") or path
        metadata = {"source_start": 0.0, "source_id": sid, "source_path": entry_path}
        new_video = VideoLayer(
            name=entry_label,
            start=append_start,
            end=append_end,
            source=entry_path,
            source_id=sid,
            source_start=0.0,
            metadata=dict(metadata),
        )
        v1.layers.append(new_video)
        if info.get("has_audio") and a1 is not None:
            a1.layers.append(
                AudioLayer(
                    name=entry_label,
                    start=append_start,
                    end=append_end,
                    source=entry_path,
                    source_id=sid,
                    source_start=0.0,
                    metadata=dict(metadata),
                )
            )
        entry_hist = dict(
            type="source_edit",
            op="append_clip",
            before=before,
            after={tr.name: tr.layers for tr in current},
            edited_before=tl.source_tracks_edited,
            selected_before=tl._selected_layer_id,
            selected_after=new_video.id,
            media_sources_before=sources_before,
            media_sources_after=sources_after,
        )
        self.apply(entry_hist, True)
        gui._push_timeline_undo_entry(entry_hist)
        return True

    def relink_source(self, source_id: str, new_path: str, *, probe_fn=None) -> bool:
        if not new_path or not os.path.isfile(new_path):
            return False
        tl = self.gui.timeline
        before = {tr.name: deepcopy(tr.layers) for tr in self.tracks()}
        sources_before = deepcopy(self.media_sources())
        current = deepcopy(self.tracks())
        sources_after = deepcopy(sources_before)
        try:
            relink_media_source(
                sources_after, current, source_id, new_path, probe_fn=probe_fn
            )
        except Exception as exc:
            QMessageBox.warning(self.gui, t("Error"), str(exc))
            return False
        entry_hist = dict(
            type="source_edit",
            op="relink",
            before=before,
            after={tr.name: tr.layers for tr in current},
            edited_before=tl.source_tracks_edited,
            selected_before=tl._selected_layer_id,
            selected_after=tl._selected_layer_id,
            media_sources_before=sources_before,
            media_sources_after=sources_after,
        )
        self.apply(entry_hist, True)
        self.gui._push_timeline_undo_entry(entry_hist)
        return True

    def _show_locked_message(self):
        QMessageBox.information(
            self.gui, t("Timeline"), t("Unlock the source tracks before editing.")
        )

    @staticmethod
    def _has_locked_track_or_clip(pairs) -> bool:
        return any(
            bool(getattr(track, "locked", False)) or bool(getattr(clip, "locked", False))
            for track, clip in pairs
        )

    @staticmethod
    def _find_source_clip(tracks, layer_id):
        for track in tracks:
            for clip in track.layers:
                if clip.id == layer_id:
                    return track, clip
        return None, None

    def _linked_partner_clips(self, tracks, target_track, target_clip):
        if not self.linked:
            return []
        partners = []
        for track in tracks:
            if track is target_track:
                continue
            for clip in track.layers:
                aligned = (
                    abs(clip.start - target_clip.start) <= EPS
                    and abs(clip.end - target_clip.end) <= EPS
                )
                overlaps = (
                    clip.start < target_clip.end - EPS
                    and clip.end > target_clip.start + EPS
                )
                if aligned or overlaps:
                    partners.append((track, clip))
        return partners

    @staticmethod
    def _verify_no_overlaps(tracks, names) -> bool:
        for track in tracks:
            if track.name not in names:
                continue
            ordered = sorted(track.layers, key=lambda c: c.start)
            if any(a.end > b.start + EPS for a, b in zip(ordered, ordered[1:])):
                return False
        return True

    def set_clip_speed(self, layer_id: str, speed: float) -> bool:
        gui = self.gui
        if gui._preview_is_playing():
            return False
        try:
            requested = float(speed)
        except (TypeError, ValueError):
            return False
        if not math.isfinite(requested) or requested <= 0:
            return False
        new_speed = round(max(0.1, min(8.0, requested)), 4)
        tl = gui.timeline
        current = self._normalized_current_tracks()
        target_track, target_clip = self._find_source_clip(current, layer_id)
        if target_clip is None:
            return False
        participants = [(target_track, target_clip)]
        participants.extend(self._linked_partner_clips(current, target_track, target_clip))
        if self._has_locked_track_or_clip(participants):
            self._show_locked_message()
            return False
        before = {tr.name: deepcopy(tr.layers) for tr in self.tracks()}
        changed_any = False
        for track, clip in participants:
            old_speed = float(getattr(clip, "speed", 1.0) or 1.0)
            if not math.isfinite(old_speed) or old_speed <= 0:
                return False
            old_span = float(clip.end - clip.start)
            src_dur = old_span * old_speed
            new_dur = max(0.1, round(src_dur / new_speed, 3))
            old_end = float(clip.end)
            new_end = round(float(clip.start) + new_dur, 3)
            delta_end = new_dur - old_span
            if delta_end > EPS:
                for other in track.layers:
                    if other is clip:
                        continue
                    if other.start >= old_end - EPS:
                        if getattr(track, "locked", False) or getattr(other, "locked", False):
                            self._show_locked_message()
                            return False
                        other.start = round(other.start + delta_end, 3)
                        other.end = round(other.end + delta_end, 3)
            if (
                abs(old_speed - new_speed) > 1e-9
                or abs(delta_end) > EPS
                or float(getattr(clip, "speed", 1.0) or 1.0) != new_speed
                or abs(float(clip.end) - new_end) > EPS
            ):
                changed_any = True
            clip.speed = new_speed
            clip.end = new_end
        if not changed_any:
            return False
        if not self._verify_no_overlaps(current, {tr.name for tr, _ in participants}):
            QMessageBox.information(
                gui,
                t("Timeline"),
                t("Move the clip into an empty space on both affected tracks."),
            )
            return False
        entry = dict(
            type="source_edit",
            op="set_speed",
            before=before,
            after={tr.name: tr.layers for tr in current},
            edited_before=tl.source_tracks_edited,
            selected_before=tl._selected_layer_id,
            selected_after=layer_id,
        )
        self.apply(entry, True)
        gui._push_timeline_undo_entry(entry)
        return True

    def set_clip_volume(self, layer_id: str, volume: float, *, muted: bool | None = None) -> bool:
        gui = self.gui
        if gui._preview_is_playing():
            return False
        try:
            requested = float(volume)
        except (TypeError, ValueError):
            return False
        if not math.isfinite(requested):
            return False
        new_volume = round(max(0.0, min(4.0, requested)), 4)
        tl = gui.timeline
        current = self._normalized_current_tracks()
        target_track, target_clip = self._find_source_clip(current, layer_id)
        if target_clip is None:
            return False
        participants = [(target_track, target_clip)]
        participants.extend(self._linked_partner_clips(current, target_track, target_clip))
        if self._has_locked_track_or_clip(participants):
            self._show_locked_message()
            return False
        before = {tr.name: deepcopy(tr.layers) for tr in self.tracks()}
        changed_any = False
        for _track, clip in participants:
            old_volume = float(getattr(clip, "volume", 1.0) or 0.0)
            if abs(old_volume - new_volume) > 1e-9:
                changed_any = True
            clip.volume = new_volume
            if muted is not None:
                if bool(getattr(clip, "muted", False)) != bool(muted):
                    changed_any = True
                clip.muted = bool(muted)
        if not changed_any:
            return False
        entry = dict(
            type="source_edit",
            op="set_volume",
            before=before,
            after={tr.name: tr.layers for tr in current},
            edited_before=tl.source_tracks_edited,
            selected_before=tl._selected_layer_id,
            selected_after=layer_id,
        )
        self.apply(entry, True)
        gui._push_timeline_undo_entry(entry)
        return True

    def set_clip_transform(
        self,
        layer_id: str,
        *,
        x=None,
        y=None,
        scale_x=None,
        scale_y=None,
        rotation=None,
        flip_h=None,
        flip_v=None,
    ) -> bool:
        gui = self.gui
        if gui._preview_is_playing():
            return False
        tl = gui.timeline
        current = self._normalized_current_tracks()
        v1 = next((tr for tr in current if tr.name == "V1 Video"), None)
        if v1 is None:
            return False
        found_track, found_clip = self._find_source_clip(current, layer_id)
        if found_clip is None:
            return False
        if found_track.name == "V1 Video":
            target_clip = found_clip
        elif found_track.name == "A1 Audio":
            candidates = [
                c for c in v1.layers
                if c.start < found_clip.end - EPS and c.end > found_clip.start + EPS
            ]
            aligned = [
                c for c in candidates
                if abs(c.start - found_clip.start) <= EPS
                and abs(c.end - found_clip.end) <= EPS
            ]
            if aligned:
                target_clip = aligned[0]
            elif candidates:
                target_clip = min(
                    candidates,
                    key=lambda c: (
                        abs(c.start - found_clip.start) + abs(c.end - found_clip.end)
                    ),
                )
            else:
                return False
        else:
            return False
        if getattr(v1, "locked", False) or getattr(target_clip, "locked", False):
            self._show_locked_message()
            return False
        transform = getattr(target_clip, "transform", None)
        if transform is None:
            from app.layers.transform import Transform
            transform = Transform()
            target_clip.transform = transform
        before = {tr.name: deepcopy(tr.layers) for tr in self.tracks()}
        changed_any = False
        for field_name, value in (
            ("x", x),
            ("y", y),
            ("scale_x", scale_x),
            ("scale_y", scale_y),
            ("rotation", rotation),
        ):
            if value is None:
                continue
            try:
                numeric = float(value)
            except (TypeError, ValueError):
                return False
            if not math.isfinite(numeric):
                return False
            if abs(float(getattr(transform, field_name, 0.0) or 0.0) - numeric) > 1e-9:
                changed_any = True
            setattr(transform, field_name, numeric)
        for field_name, value in (("flip_h", flip_h), ("flip_v", flip_v)):
            if value is None:
                continue
            flag = bool(value)
            if bool(getattr(target_clip, field_name, False)) != flag:
                changed_any = True
            setattr(target_clip, field_name, flag)
        if not changed_any:
            return False
        entry = dict(
            type="source_edit",
            op="set_transform",
            before=before,
            after={tr.name: tr.layers for tr in current},
            edited_before=tl.source_tracks_edited,
            selected_before=tl._selected_layer_id,
            selected_after=layer_id,
        )
        self.apply(entry, True)
        gui._push_timeline_undo_entry(entry)
        return True

    def insert_freeze_frame(
        self, layer_id: str, at_time: float | None = None, duration: float = 1.5
    ) -> bool:
        gui = self.gui
        if gui._preview_is_playing():
            return False
        try:
            requested_duration = float(duration)
        except (TypeError, ValueError):
            return False
        if not math.isfinite(requested_duration):
            return False
        dur = max(0.1, round(requested_duration, 3))
        tl = gui.timeline
        current = self._normalized_current_tracks()
        v1 = next((tr for tr in current if tr.name == "V1 Video"), None)
        a1 = next((tr for tr in current if tr.name == "A1 Audio"), None)
        if v1 is None:
            return False
        target_clip = None
        if layer_id:
            found_track, found_clip = self._find_source_clip(current, layer_id)
            if found_clip is not None:
                if found_track.name == "V1 Video":
                    target_clip = found_clip
                elif found_track.name == "A1 Audio":
                    candidates = [
                        c for c in v1.layers
                        if c.start < found_clip.end - EPS and c.end > found_clip.start + EPS
                    ]
                    aligned = [
                        c for c in candidates
                        if abs(c.start - found_clip.start) <= EPS
                        and abs(c.end - found_clip.end) <= EPS
                    ]
                    if aligned:
                        target_clip = aligned[0]
                    elif candidates:
                        target_clip = min(
                            candidates,
                            key=lambda c: (
                                abs(c.start - found_clip.start) + abs(c.end - found_clip.end)
                            ),
                        )
        if at_time is not None:
            try:
                candidate_time = float(at_time)
            except (TypeError, ValueError):
                return False
            if not math.isfinite(candidate_time):
                return False
        else:
            candidate_time = self._current_playhead_source_time()
        if target_clip is None:
            for clip in sorted(v1.layers, key=lambda c: c.start):
                if clip.start - EPS <= candidate_time < clip.end - EPS:
                    target_clip = clip
                    break
            if target_clip is None:
                for clip in sorted(v1.layers, key=lambda c: c.start):
                    if (
                        abs(candidate_time - clip.start) <= EPS
                        or abs(candidate_time - clip.end) <= EPS
                    ):
                        target_clip = clip
                        break
        if target_clip is None:
            return False
        t_at = max(float(target_clip.start), min(float(target_clip.end), candidate_time))
        t_at = round(t_at, 3)
        t_at = max(float(target_clip.start), min(float(target_clip.end), t_at))
        if getattr(v1, "locked", False) or getattr(target_clip, "locked", False):
            self._show_locked_message()
            return False
        for clip in v1.layers:
            if clip is target_clip:
                continue
            if clip.start >= t_at - EPS and getattr(clip, "locked", False):
                self._show_locked_message()
                return False
        a1_affected = bool(self.linked and a1 is not None)
        if a1_affected:
            if getattr(a1, "locked", False):
                self._show_locked_message()
                return False
            for clip in a1.layers:
                mutates_clip = (
                    (clip.start + EPS < t_at < clip.end - EPS)
                    or clip.start >= t_at - EPS
                )
                if mutates_clip and getattr(clip, "locked", False):
                    self._show_locked_message()
                    return False
        metadata = target_clip.metadata if isinstance(target_clip.metadata, dict) else {}
        target_clip.metadata = metadata
        freeze_source_t = round(
            float(metadata.get("source_start", target_clip.source_start))
            + (t_at - float(target_clip.start))
            * float(getattr(target_clip, "speed", 1.0) or 1.0),
            6,
        )
        before = {tr.name: deepcopy(tr.layers) for tr in self.tracks()}

        from app.layers.video import VideoLayer

        v1_layers = []
        for clip in v1.layers:
            if clip is target_clip:
                if clip.start + EPS < t_at < clip.end - EPS:
                    v1_layers.extend(partition(clip, [t_at]))
                else:
                    v1_layers.append(clip)
            else:
                v1_layers.append(clip)
        for clip in v1_layers:
            if clip.start >= t_at - EPS:
                clip.start = round(clip.start + dur, 3)
                clip.end = round(clip.end + dur, 3)
        sid = str(getattr(target_clip, "source_id", "") or "")
        if not sid:
            sid = str(metadata.get("source_id", "") or "")
        freeze_metadata = {
            "source_start": freeze_source_t,
            "source_id": sid,
            "freeze_frame": True,
        }
        new_clip = VideoLayer(
            name=target_clip.name,
            start=t_at,
            end=round(t_at + dur, 3),
            source=target_clip.source,
            source_id=sid,
            source_start=freeze_source_t,
            metadata=freeze_metadata,
        )
        try:
            new_clip.freeze_frame = True
        except Exception:
            pass
        v1_layers.append(new_clip)
        v1_layers.sort(key=lambda c: c.start)
        if any(a.end > b.start + EPS for a, b in zip(v1_layers, v1_layers[1:])):
            QMessageBox.information(
                gui,
                t("Timeline"),
                t("Move the clip into an empty space on both affected tracks."),
            )
            return False
        v1.layers[:] = v1_layers

        if a1_affected:
            a1_layers = []
            for clip in a1.layers:
                if clip.start + EPS < t_at < clip.end - EPS:
                    a1_layers.extend(partition(clip, [t_at]))
                else:
                    a1_layers.append(clip)
            for clip in a1_layers:
                if clip.start >= t_at - EPS:
                    clip.start = round(clip.start + dur, 3)
                    clip.end = round(clip.end + dur, 3)
            a1_layers.sort(key=lambda c: c.start)
            if any(a.end > b.start + EPS for a, b in zip(a1_layers, a1_layers[1:])):
                QMessageBox.information(
                    gui,
                    t("Timeline"),
                    t("Move the clip into an empty space on both affected tracks."),
                )
                return False
            a1.layers[:] = a1_layers

        entry = dict(
            type="source_edit",
            op="freeze_frame",
            before=before,
            after={tr.name: tr.layers for tr in current},
            edited_before=tl.source_tracks_edited,
            selected_before=tl._selected_layer_id,
            selected_after=new_clip.id,
        )
        self.apply(entry, True)
        gui._push_timeline_undo_entry(entry)
        return True

    def insert_clip_at_playhead(
        self, path: str, *, insert_at: float | None = None, probe_fn=None
    ) -> bool:
        gui = self.gui
        if gui._preview_is_playing():
            return False
        path = str(path or "").strip()
        if not path:
            return False
        try:
            info = (probe_fn or probe_media_source)(path)
        except Exception:
            info = {}
        if not isinstance(info, dict):
            info = {}
        try:
            clip_duration = float(info.get("duration") or 0.0)
        except (TypeError, ValueError):
            clip_duration = 0.0
        if not info.get("has_video") or clip_duration <= 0.0:
            QMessageBox.warning(
                gui, t("Error"), t("Could not read the selected video clip.")
            )
            return False
        tl = gui.timeline
        before = {tr.name: deepcopy(tr.layers) for tr in self.tracks()}
        sources_before = deepcopy(self.media_sources())
        current = self._normalized_current_tracks()
        existing_ids = {c.id for tr in current for c in tr.layers}
        sources_after = deepcopy(sources_before)
        primary_path = self._primary_video_path()
        if (
            primary_path
            and os.path.isfile(primary_path)
            and PRIMARY_SOURCE_ID not in sources_after
        ):
            sources_after = build_media_registry(primary_path, sources_after)
        probe_info = dict(info)
        probe_info.setdefault("path", os.path.abspath(path))
        probe_info.setdefault("label", os.path.basename(path))
        sid, media_entry = register_media_source(
            sources_after, path, probe_fn=lambda _p: probe_info
        )
        entry_label = media_entry.get("label") or os.path.basename(
            media_entry.get("path") or path
        )
        entry_path = media_entry.get("path") or path
        if insert_at is None:
            at = self._current_playhead_source_time()
        else:
            try:
                at = max(0.0, round(float(insert_at), 3))
            except (TypeError, ValueError):
                return False
        from app.layers.audio import AudioLayer
        from app.layers.video import VideoLayer

        metadata = {"source_start": 0.0, "source_id": sid, "source_path": entry_path}
        new_video = VideoLayer(
            name=entry_label,
            start=0.0,
            end=clip_duration,
            source=entry_path,
            source_id=sid,
            source_start=0.0,
            metadata=dict(metadata),
        )
        items = [{"track_name": "V1 Video", "offset": 0.0, "layer": new_video}]
        if info.get("has_audio"):
            new_audio = AudioLayer(
                name=entry_label,
                start=0.0,
                end=clip_duration,
                source=entry_path,
                source_id=sid,
                source_start=0.0,
                metadata=dict(metadata),
            )
            items.append({"track_name": "A1 Audio", "offset": 0.0, "layer": new_audio})
        clipboard = {
            "items": items,
            "duration": clip_duration,
            "linked": bool(self.linked),
        }
        try:
            changed = paste_source_clips(current, clipboard, at, self.linked)
        except ValueError as exc:
            QMessageBox.information(gui, t("Timeline"), t(str(exc)))
            return False
        if not changed:
            return False
        selected_after = next(
            (c.id for c in changed.get("V1 Video", ()) if c.id not in existing_ids),
            "",
        )
        entry = dict(
            type="source_edit",
            op="insert_clip",
            before=before,
            after={tr.name: changed.get(tr.name, tr.layers) for tr in current},
            edited_before=tl.source_tracks_edited,
            selected_before=tl._selected_layer_id,
            selected_after=selected_after,
            media_sources_before=sources_before,
            media_sources_after=sources_after,
        )
        self.apply(entry, True)
        gui._push_timeline_undo_entry(entry)
        return True

    def set_clip_transition(
        self, layer_id: str, transition_type: str, duration: float = 0.4
    ) -> bool:
        gui = self.gui
        if gui._preview_is_playing():
            return False
        from app.services.pip_and_transitions import SUPPORTED_TRANSITIONS

        tl = gui.timeline
        current = self._normalized_current_tracks()
        v1 = next((tr for tr in current if tr.name == "V1 Video"), None)
        if v1 is None:
            return False
        found_track, found_clip = self._find_source_clip(current, layer_id)
        if found_clip is None:
            return False
        if found_track.name == "V1 Video":
            target_clip = found_clip
        elif found_track.name == "A1 Audio":
            candidates = [
                c for c in v1.layers
                if c.start < found_clip.end - EPS and c.end > found_clip.start + EPS
            ]
            aligned = [
                c for c in candidates
                if abs(c.start - found_clip.start) <= EPS
                and abs(c.end - found_clip.end) <= EPS
            ]
            if aligned:
                target_clip = aligned[0]
            elif candidates:
                target_clip = min(
                    candidates,
                    key=lambda c: (
                        abs(c.start - found_clip.start) + abs(c.end - found_clip.end)
                    ),
                )
            else:
                return False
        else:
            return False
        if getattr(v1, "locked", False) or getattr(target_clip, "locked", False):
            self._show_locked_message()
            return False
        normalized_type = "" if transition_type in ("", "none", None) else str(transition_type)
        if not normalized_type:
            new_transition = {}
        else:
            if normalized_type not in SUPPORTED_TRANSITIONS:
                return False
            try:
                requested_duration = float(duration)
            except (TypeError, ValueError):
                return False
            if not math.isfinite(requested_duration):
                return False
            if requested_duration <= 0:
                new_transition = {}
            else:
                clamped = max(0.05, min(5.0, round(requested_duration, 3)))
                new_transition = {"type": normalized_type, "duration": clamped}
        old_transition = getattr(target_clip, "transition", None) or {}
        if old_transition == new_transition:
            return False
        before = {tr.name: deepcopy(tr.layers) for tr in self.tracks()}
        target_clip.transition = new_transition
        entry = dict(
            type="source_edit",
            op="set_transition",
            before=before,
            after={tr.name: tr.layers for tr in current},
            edited_before=tl.source_tracks_edited,
            selected_before=tl._selected_layer_id,
            selected_after=layer_id,
        )
        self.apply(entry, True)
        gui._push_timeline_undo_entry(entry)
        return True

    def pip_layers(self) -> list[dict]:
        from app.services.pip_and_transitions import extract_pip_layers

        model = getattr(getattr(self.gui, "timeline", None), "_timeline", None)
        return list(extract_pip_layers(model) or [])

    def add_pip_clip(
        self,
        path: str,
        *,
        start: float | None = None,
        duration: float | None = None,
        x: float = 0.65,
        y: float = 0.05,
        scale_x: float = 0.3,
        scale_y: float = 0.3,
        crop: dict | None = None,
        keyframes: list | None = None,
        probe_fn=None,
    ) -> bool:
        gui = self.gui
        if gui._preview_is_playing():
            return False
        path = str(path or "").strip()
        if not path or not os.path.isfile(path):
            return False
        try:
            info = (probe_fn or probe_media_source)(path)
        except Exception:
            info = {}
        if not isinstance(info, dict):
            info = {}
        try:
            clip_dur = float(info.get("duration") or 0.0)
        except (TypeError, ValueError):
            clip_dur = 0.0
        if not info.get("has_video") or clip_dur <= 0.0:
            return False
        tl = gui.timeline
        model = getattr(tl, "_timeline", None)
        if model is None:
            return False
        from app.services.pip_and_transitions import PIP_TRACK_NAME

        existing_pip_track = next(
            (tr for tr in model.tracks if tr.name == PIP_TRACK_NAME), None
        )
        if existing_pip_track is not None and getattr(existing_pip_track, "locked", False):
            self._show_locked_message()
            return False
        aux_before = (
            deepcopy(existing_pip_track.layers) if existing_pip_track is not None else []
        )
        before = {tr.name: deepcopy(tr.layers) for tr in self.tracks()}
        try:
            if start is None:
                clip_start = self._current_playhead_source_time()
            else:
                clip_start = max(0.0, round(float(start), 3))
            if duration:
                eff_dur = min(clip_dur, float(duration))
            else:
                eff_dur = clip_dur
            if not math.isfinite(clip_start) or not math.isfinite(eff_dur):
                return False
            x_val, y_val = float(x), float(y)
            sx_val, sy_val = float(scale_x), float(scale_y)
            if not all(
                math.isfinite(value)
                for value in (x_val, y_val, sx_val, sy_val)
            ):
                return False
        except (TypeError, ValueError):
            return False
        clip_end = round(clip_start + max(0.1, eff_dur), 3)

        from app.layers.base import LayerType
        from app.layers.keyframe import KeyframeTrack
        from app.layers.timeline import Track
        from app.layers.transform import Transform
        from app.layers.video import VideoLayer

        pip_track_created = existing_pip_track is None
        if existing_pip_track is None:
            pip_track = Track(name=PIP_TRACK_NAME, type=LayerType.VIDEO, height=44)
            v1_index = next(
                (i for i, tr in enumerate(model.tracks) if tr.name == "V1 Video"), None
            )
            if v1_index is not None:
                model.tracks.insert(v1_index + 1, pip_track)
            else:
                model.tracks.append(pip_track)
        else:
            pip_track = existing_pip_track
        keyframe_tracks = []
        for item in keyframes or []:
            if isinstance(item, dict):
                keyframe_tracks.append(KeyframeTrack.from_dict(item))
            else:
                keyframe_tracks.append(deepcopy(item))
        new_pip = VideoLayer(
            name=os.path.basename(path),
            source=path,
            start=clip_start,
            end=clip_end,
            source_start=0.0,
            z_index=10 + len(pip_track.layers),
            transform=Transform(
                x=x_val,
                y=y_val,
                scale_x=sx_val,
                scale_y=sy_val,
                keyframes=keyframe_tracks,
            ),
            filters={"crop": dict(crop)} if crop else {},
            metadata={
                "source_path": path,
                "normalized": True,
                "has_audio": bool(info.get("has_audio")),
            },
        )
        aux_after = deepcopy(aux_before) + [new_pip]
        entry = dict(
            type="source_edit",
            op="add_pip",
            before=before,
            after=deepcopy(before),
            aux_before={PIP_TRACK_NAME: aux_before},
            aux_after={PIP_TRACK_NAME: aux_after},
            edited_before=tl.source_tracks_edited,
            selected_before=tl._selected_layer_id,
            selected_after=new_pip.id,
            pip_track_created=pip_track_created,
        )
        self.apply(entry, True)
        gui._push_timeline_undo_entry(entry)
        return True

    def replace_clip_source(
        self, layer_id: str, new_path: str, *, probe_fn=None
    ) -> bool:
        gui = self.gui
        if gui._preview_is_playing():
            return False
        path = str(new_path or "").strip()
        if not path:
            return False
        try:
            info = (probe_fn or probe_media_source)(path)
        except Exception:
            info = {}
        if not isinstance(info, dict):
            info = {}
        try:
            new_duration = float(info.get("duration") or 0.0)
        except (TypeError, ValueError):
            new_duration = 0.0
        if not info.get("has_video") or new_duration <= 0.0:
            QMessageBox.warning(
                gui, t("Error"), t("Could not read the selected video clip.")
            )
            return False
        tl = gui.timeline
        current = self._normalized_current_tracks()
        target_track, target_clip = self._find_source_clip(current, layer_id)
        if target_clip is None:
            return False
        participants = [(target_track, target_clip)]
        participants.extend(self._linked_partner_clips(current, target_track, target_clip))
        if self._has_locked_track_or_clip(participants):
            self._show_locked_message()
            return False
        before = {tr.name: deepcopy(tr.layers) for tr in self.tracks()}
        sources_before = deepcopy(self.media_sources())
        sources_after = deepcopy(sources_before)
        primary_path = self._primary_video_path()
        if (
            primary_path
            and os.path.isfile(primary_path)
            and PRIMARY_SOURCE_ID not in sources_after
        ):
            sources_after = build_media_registry(primary_path, sources_after)
        probe_info = dict(info)
        probe_info.setdefault("path", os.path.abspath(path))
        probe_info.setdefault("label", os.path.basename(path))
        sid, media_entry = register_media_source(
            sources_after, path, probe_fn=lambda _p: probe_info
        )
        entry_label = media_entry.get("label") or os.path.basename(
            media_entry.get("path") or path
        )
        entry_path = media_entry.get("path") or path
        for _track, clip in participants:
            metadata = clip.metadata if isinstance(clip.metadata, dict) else {}
            clip.metadata = metadata
            clip.name = entry_label
            clip.source = entry_path
            clip.source_id = sid
            metadata["source_id"] = sid
            metadata["source_path"] = entry_path
            source_starts = (
                float(getattr(clip, "source_start", 0.0) or 0.0),
                float(metadata.get("source_start", 0.0) or 0.0),
            )
            if any(value >= new_duration - 0.05 for value in source_starts):
                clip.source_start = 0.0
                metadata["source_start"] = 0.0
        entry = dict(
            type="source_edit",
            op="replace_clip",
            before=before,
            after={tr.name: tr.layers for tr in current},
            edited_before=tl.source_tracks_edited,
            selected_before=tl._selected_layer_id,
            selected_after=layer_id,
            media_sources_before=sources_before,
            media_sources_after=sources_after,
        )
        self.apply(entry, True)
        gui._push_timeline_undo_entry(entry)
        return True

    def apply(self, entry, after):
        gui = self.gui
        tl = gui.timeline
        source_changed = entry.get("before") != entry.get("after")
        tl.source_tracks_edited = bool(
            (after and source_changed) or entry["edited_before"]
        )
        side = "after" if after else "before"
        sources_key = f"media_sources_{side}"
        if sources_key in entry and tl._timeline is not None:
            tl._timeline.media_sources = deepcopy(entry[sources_key])
        for track in self.tracks():
            track.layers[:] = deepcopy(entry[side][track.name])
        if tl._timeline is not None:
            aux_key = f"aux_{side}"
            if "aux_after" in entry and "aux_before" in entry and aux_key in entry:
                from app.services.pip_and_transitions import PIP_TRACK_NAME
                from app.layers.base import LayerType
                from app.layers.timeline import Track

                model = tl._timeline
                for name, layers in entry[aux_key].items():
                    track = next(
                        (tr for tr in model.tracks if tr.name == name), None
                    )
                    if track is None:
                        if name != PIP_TRACK_NAME:
                            continue
                        track = Track(name=PIP_TRACK_NAME, type=LayerType.VIDEO)
                        v1_index = next(
                            (
                                i
                                for i, tr in enumerate(model.tracks)
                                if tr.name == "V1 Video"
                            ),
                            None,
                        )
                        if v1_index is not None:
                            model.tracks.insert(v1_index + 1, track)
                        else:
                            model.tracks.append(track)
                    track.layers[:] = deepcopy(layers)
                if (
                    not after
                    and entry.get("op") == "add_pip"
                    and entry.get("pip_track_created")
                    and not entry[aux_key].get(PIP_TRACK_NAME)
                ):
                    model.tracks[:] = [
                        tr
                        for tr in model.tracks
                        if not (tr.name == PIP_TRACK_NAME and not tr.layers)
                    ]
        if "segs_after" in entry and "segs_before" in entry:
            seg_key = f"segs_{side}"
            if seg_key in entry:
                gui.current_segments = deepcopy(entry[seg_key])
                try:
                    sync_preview = getattr(gui, "sync_live_subtitle_preview", None)
                    if callable(sync_preview):
                        sync_preview()
                except Exception:
                    pass
        if "trans_after" in entry and "trans_before" in entry:
            trans_key = f"trans_{side}"
            if trans_key in entry:
                gui.current_translated_segments = deepcopy(entry[trans_key])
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
        if self._plan != plan_before or "aux_after" in entry:
            gui.schedule_viewport_thumbnail_refresh()
        if "aux_after" in entry:
            refresh_timed = getattr(gui, "refresh_timed_layer_preview", None)
            if callable(refresh_timed):
                refresh_timed()
        gui.on_timeline_layer_selected(tl._selected_layer_id)
        gui.persist_current_timeline_project_data(include_segments="segs_after" in entry)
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
            or (kind == "video" and track.name == "P1 PiP")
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
