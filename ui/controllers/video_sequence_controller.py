"""Project opening and ending controls. Keep source timeline edits independent."""
from copy import deepcopy
import math
from pathlib import Path
from uuid import uuid4

from PySide6.QtCore import QObject, Qt, QSignalBlocker
from PySide6.QtWidgets import (
    QCheckBox, QFileDialog, QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget,
)
from app.video_sequence import KEY, OPENING, active_parts, apply_to_all
from i18n import t
from ui.controllers.sequence_preview import SequencePreview
from ui.widgets.named_presets import NamedPresets
from ui.widgets.sequence_controls import NAMES, SequenceStrip, SourceEditor
from ui.widgets.sequence_transition import TransitionEditor

IMAGES = "*.jpg *.jpeg *.png *.webp *.bmp"


def _valid_scene(scene, duration):
    try:
        start, end = float(scene.get("start", -1)), float(scene.get("end", -1))
    except (TypeError, ValueError):
        return False
    return (math.isfinite(start) and math.isfinite(end) and 0 <= start < end
            and (not duration or end <= duration + 1e-6))


class VideoSequenceController(QObject):
    def __init__(self, gui, layout):
        super().__init__(gui)
        self.gui = gui
        self.cfg = {}
        self.role, self.boundary = "intro", False
        self.player = self.trailer = None
        self.checks, self.buttons = {}, {}
        self.rows, self.up_buttons, self.down_buttons = {}, {}, {}
        layout.addWidget(gui.make_helper_label(t("Enable clips for export. Select a clip to edit it in the Inspector.")))
        self.rows_host = QWidget()
        self.rows_layout = QVBoxLayout(self.rows_host)
        self.rows_layout.setContentsMargins(0, 0, 0, 0)
        self.rows_layout.setSpacing(2)
        layout.addWidget(self.rows_host)
        for role in (*OPENING, "outro"):
            row = QWidget()
            line = QHBoxLayout(row)
            line.setContentsMargins(0, 0, 0, 0)
            line.setSpacing(4)
            check = QCheckBox(t(NAMES[role]))
            check.toggled.connect(lambda active, key=role: self.toggle(key, active))
            self.checks[role] = check
            line.addWidget(check, 1)
            if role in OPENING:
                up = QPushButton("↑")
                down = QPushButton("↓")
                for arrow, tooltip, delta in ((up, "Move up", -1), (down, "Move down", 1)):
                    arrow.setFixedSize(40, 24)
                    arrow.setStyleSheet("QPushButton { padding: 0px 6px; min-width: 0px; }")
                    arrow.setToolTip(t(tooltip))
                    arrow.setAccessibleName(t(tooltip))
                    arrow.clicked.connect(lambda _checked=False, key=role, step=delta: self.move_opening(key, step))
                    line.addWidget(arrow)
                self.up_buttons[role] = up
                self.down_buttons[role] = down
            button = QPushButton(t("Edit"))
            button.clicked.connect(lambda _, key=role: self.select(key))
            self.buttons[role] = button
            line.addWidget(button)
            self.rows[role] = row
        self.preview_added = QPushButton(t("Preview added clips"))
        self.preview_added.clicked.connect(self.preview_added_clips)
        layout.addWidget(self.preview_added)
        layout.addWidget(gui.make_helper_label(t("Presets save media paths and transitions. Trailer scenes stay in this project.")))
        self.presets = NamedPresets(gui, settings=gui.settings, key="sequence_presets_v1",
                                    capture=self.capture_preset, apply=self.apply_preset, compact=True)
        layout.addWidget(self.presets)
        self.status = QLabel()
        self.status.setTextFormat(Qt.PlainText)
        self.status.setWordWrap(True)
        self.status.setObjectName("helperLabel")
        layout.addWidget(self.status)
        self.cancel_button = QPushButton(t("Cancel"))
        self.cancel_button.hide()
        layout.addWidget(self.cancel_button)

    def attach_preview(self, layout):
        self.strip = SequenceStrip()
        self.strip.selected.connect(self.select)
        self.strip.moved.connect(self.reorder)
        layout.addWidget(self.strip)
        self.player = SequencePreview(self.gui, layout, self.status, self.cancel_button)

    def attach_inspector(self, wrap):
        card = QFrame()
        card.setObjectName("statusCard")
        self.column = QVBoxLayout(card)
        self.title = QLabel()
        self.title.setObjectName("sectionTitle")
        self.column.addWidget(self.title)
        self.source = SourceEditor()
        self.source.edited.connect(self.edit_source)
        self.source.choose.connect(self.choose)
        self.source.capture.connect(self.capture)
        self.source.save_image.connect(self.save_image)
        self.source.preview.connect(self.preview_clip)
        self.column.addWidget(self.source)
        self.transition = TransitionEditor()
        self.transition.changed.connect(self.edit_transition)
        self.transition.apply_all.connect(self.apply_transitions)
        self.transition.preview.connect(self.preview_boundary)
        self.column.addWidget(self.transition)
        self.column.addStretch()
        self.scroll = wrap(card)
        self.gui.inspector_stack.addWidget(self.scroll)
        self._sync()

    def parts(self):
        return active_parts({KEY: self.cfg})

    def enabled(self):
        return len(self.parts()) > 1

    def summary(self):
        return " → ".join(t(NAMES[part["role"]]) for part in self.parts())

    def validate(self):
        from ui.widgets.sequence_trailer import trailer_dub_path, trailer_source_duration_seconds
        for part in self.parts():
            role = part["role"]
            reason = ""
            if role == "trailer":
                scenes = part.get("scenes") or []
                duration = trailer_source_duration_seconds(self.gui)
                if not scenes:
                    reason = t("Add a scene or disable the trailer.")
                elif any(not isinstance(scene, dict)
                         or not _valid_scene(scene, duration) for scene in scenes):
                    reason = t("Choose a valid range within the video.")
                elif part.get("audio") == "dub" and not trailer_dub_path(self.gui):
                    reason = t("No dubbed audio is available.")
                elif part.get("subtitles") and not self.gui.get_active_segments():
                    reason = t("No subtitles are available.")
            elif role != "main":
                path = part.get("path", "")
                if not Path(path).is_file():
                    reason = t("Missing file") + " · " + path
                elif role == "cover" or part.get("kind") == "image":
                    try:
                        valid = (math.isfinite(float(part.get("duration", 3)))
                                 and float(part.get("duration", 3)) > 0)
                    except (TypeError, ValueError):
                        valid = False
                    if not valid:
                        reason = t("Duration must be greater than zero.")
                else:
                    try:
                        start = float(part.get("start", 0))
                        end = float(part.get("end") or 0)
                        volume = float(part.get("volume", 1))
                    except (TypeError, ValueError):
                        start = -1
                        end = volume = 0
                    if not (math.isfinite(start) and math.isfinite(end) and math.isfinite(volume)
                            and start >= 0 and (end == 0 or end > start) and 0 <= volume <= 10):
                        reason = t("Choose a valid range within the video.")
            if reason:
                self.select(role)
                self.status.setText(reason)
                return False
        return True

    def restore(self, state):
        if self.player:
            if state is None:
                self.player.shutdown()
            else:
                self.player.cancel()
                self.player.stop()
        if self.trailer:
            if state is None:
                self.trailer.shutdown()
            else:
                self.trailer.cancel()
        self.cfg = deepcopy(state.settings.get(KEY) or {}) if state else {}
        self.role, self.boundary = "intro", False
        self.presets.refresh()
        self.status.clear()
        if hasattr(self, "scroll"):
            if self.gui.inspector_stack.currentWidget() is self.scroll:
                self.gui._switch_inspector("default")
            self._sync()

    def tab_changed(self):
        if not self.player:
            return
        if self.gui.workflow_tab_buttons["sequence"].isChecked():
            self.select(self.role, self.boundary)
        else:
            self.player.cancel()
            self.player.stop()
            if self.gui.inspector_stack.currentWidget() is self.scroll:
                self.gui._switch_inspector("default")

    def _opening_order(self):
        order = list(dict.fromkeys(
            name for name in (self.cfg.get("order") or OPENING) if name in OPENING))
        for name in OPENING:
            if name not in order:
                order.append(name)
        return order

    def _sync(self):
        parts = self.parts()
        order = self._opening_order()
        for row in self.rows.values():
            self.rows_layout.removeWidget(row)
        for role in (*order, "outro"):
            self.rows_layout.addWidget(self.rows[role])
        for index, role in enumerate(order):
            self.up_buttons[role].setEnabled(index > 0)
            self.down_buttons[role].setEnabled(index < len(order) - 1)
        for role, check in self.checks.items():
            part = self.cfg.get(role, {})
            with QSignalBlocker(check):
                check.setChecked(bool(part.get("enabled")))
            path = part.get("path", "")
            button = self.buttons[role]
            button.setToolTip(path)
            missing = path and not Path(path).is_file()
            button.setText(t("Missing file") if missing else t("Edit"))
        self.preview_added.setEnabled(len(parts) > 1)
        self.strip.sync(parts, self.role, self.boundary)

    def _save(self, *, refresh=False):
        if self.player:
            self.player.cancel()
            self.player.stop()
        self.status.clear()
        state = self.gui.current_project_state or self.gui.ensure_current_project()
        if not state:
            return
        state.set_setting(KEY, deepcopy(self.cfg))
        self.gui.project_service.save_project(state)
        self._sync()
        if refresh:
            self.gui.refresh_ui_state()

    def select(self, role, boundary=False):
        if not self.gui.workflow_tab_buttons["sequence"].isChecked():
            self.gui.workflow_tab_buttons["sequence"].setChecked(True)
        self.player.stop()
        self.role, self.boundary = role, boundary
        self._sync()
        if role == "main" and not boundary:
            self.gui._select_video_layer_for_inspector()
            return
        part = self.cfg.get(role, {})
        self.title.setText(t(NAMES[role]))
        self.transition.setVisible(boundary)
        self.source.setVisible(not boundary and role != "trailer")
        if self.trailer:
            self.trailer.hide()
        if boundary:
            names = [p["role"] for p in self.parts()]
            if role not in names[:-1]:
                self.select("intro")
                return
            self.title.setText(t(NAMES[role]) + " → " + t(NAMES[names[names.index(role) + 1]]))
            self.transition.set_value(part.get("transition"))
        elif role == "trailer":
            if not self.trailer:
                from ui.widgets.sequence_trailer import TrailerEditor
                self.trailer = TrailerEditor(self.gui)
                self.trailer.changed.connect(self.edit_trailer)
                self.trailer.preview.connect(self.preview_trailer)
                self.column.insertWidget(self.column.count() - 1, self.trailer)
            self.trailer.set_value(part)
            self.trailer.show()
        else:
            self.source.set_value(role, part)
        self.gui.set_inspector_collapsed(False)
        self.gui.inspector_stack.setCurrentWidget(self.scroll)
        self.scroll.verticalScrollBar().setValue(0)

    def toggle(self, role, active):
        self.select(role)
        part = self.cfg.setdefault(role, {})
        if active and role != "trailer" and not Path(part.get("path", "")).is_file():
            if not self.choose():
                self._sync()
                return
        part["enabled"] = active
        self._save(refresh=True)
        if self.role == role and not active:
            self.select(next((p["role"] for p in self.parts() if p["role"] != "main"), "main"))
        else:
            self.select(role)

    def move_opening(self, role, step):
        if role not in OPENING:
            return
        order = self._opening_order()
        index = order.index(role)
        target = index + step
        if not 0 <= target < len(order):
            return
        order[index], order[target] = order[target], order[index]
        self.cfg["order"] = order
        self._save()

    def reorder(self, source, target):
        order = self._opening_order()
        index = order.index(target)
        order.remove(source)
        order.insert(index, source)
        self.cfg["order"] = order
        self._save()
        self.select(source)

    def edit_source(self, data):
        self.cfg.setdefault(self.role, {}).update(data)
        self._save()

    def edit_trailer(self, data):
        previous = self.cfg.get("trailer", {})
        self.cfg["trailer"] = dict(data, enabled=previous.get("enabled", False),
                                   transition=previous.get("transition", {}))
        self._save()

    def edit_transition(self, data):
        self.edit_source(dict(transition=data))

    def apply_transitions(self, data):
        apply_to_all({KEY: self.cfg}, data)
        self._save()
        self.status.setText(t("Applied to all transitions."))

    def capture_preset(self):
        value = deepcopy(self.cfg)
        trailer = value.get("trailer") if isinstance(value.get("trailer"), dict) else {}
        value["trailer"] = dict(transition=deepcopy(trailer.get("transition", {})))
        return value

    def apply_preset(self, data):
        value = deepcopy(data)
        current = deepcopy(self.cfg.get("trailer") if isinstance(self.cfg.get("trailer"), dict) else {})
        preset = value.get("trailer") if isinstance(value.get("trailer"), dict) else {}
        if "transition" in preset:
            current["transition"] = deepcopy(preset["transition"])
        if current:
            value["trailer"] = current
        else:
            value.pop("trailer", None)
        self.cfg = value
        self._save(refresh=True)
        self.select(next((p["role"] for p in self.parts() if p["role"] != "main"), "main"))

    def choose(self):
        pattern = IMAGES if self.role == "cover" else IMAGES + " *.mp4 *.mov *.mkv *.webm *.avi *.m4v"
        path, _ = QFileDialog.getOpenFileName(self.gui, t("Choose file"), "", f"Media ({pattern})")
        if not path:
            return False
        self._set_path(self.role, path)
        return True

    def _set_path(self, role, path):
        part = self.cfg.setdefault(role, {})
        kind = "image" if "*" + Path(path).suffix.lower() in IMAGES.split() else "video"
        part.update(path=path, kind=kind, start=0, end=0)
        self._save()
        if self.role == role and not self.boundary:
            self.source.set_value(role, part)

    def capture(self):
        from app.services.sequence_thumbnail import save_thumbnail
        source = self.gui.video_path_edit.text().strip()
        seconds = max(0, self.gui.media_player.position() / 1000)
        state = self.gui.current_project_state or self.gui.ensure_current_project()
        if not state:
            return
        output = Path(state.project_root) / "sequence" / f"cover-{uuid4().hex}.png"
        self.player.start(lambda path, cancel, *_: save_thumbnail(source, path, seconds, is_canceled=cancel),
                          t("Capture frame at playhead"), output=output,
                          complete=lambda path: self._set_path("cover", path), temporary_output=True)

    def save_image(self):
        from app.services.sequence_thumbnail import save_thumbnail
        source = self.cfg["cover"]["path"]
        path, selected = QFileDialog.getSaveFileName(
            self.gui, t("Save image as JPG / PNG"), "cover", "PNG (*.png);;JPEG (*.jpg *.jpeg)")
        if path:
            if Path(path).suffix.lower() not in (".png", ".jpg", ".jpeg"):
                path += ".jpg" if "JPEG" in selected else ".png"
            self.player.start(lambda output, cancel, *_: save_thumbnail(
                source, output, is_canceled=cancel), t("Save image as JPG / PNG"),
                output=path, complete=lambda result: self.status.setText(result))

    def preview_clip(self):
        part = dict(self.cfg[self.role], role=self.role)
        self._render([part], t("Source-only clip preview") + " · " + t(NAMES[self.role]))

    def preview_boundary(self):
        parts = self.parts()
        index = [p["role"] for p in parts].index(self.role)
        self._render(parts, t("Preview transition"), boundary=index)

    def preview_trailer(self, scene, boundary):
        part = self.trailer.preview_value()
        if scene >= 0:
            part["scenes"] = [part["scenes"][scene]]
        self._render([dict(part, role="trailer")], t("Trailer"),
                     scene_boundary=boundary if boundary >= 0 else None)

    def _render(self, parts, label, **options):
        from app.services.video_sequence_render import render_sequence
        from ui.widgets.sequence_trailer import trailer_dub_path
        gui = self.gui
        source = gui.video_path_edit.text().strip()
        parts = deepcopy(parts)
        trailer = next((p for p in parts if p["role"] == "trailer"), {})
        if trailer.get("audio") == "dub":
            options["dub_path"] = trailer_dub_path(gui)
        if trailer.get("subtitles"):
            options["subtitle_path"] = gui.live_preview_ass_path or gui.build_full_active_subtitle_srt()[0]
        options["canvas"] = gui.video_layout_controller.canvas_size()
        options["video_time_warps"] = deepcopy(gui.video_time_warps)
        self.player.start(lambda path, cancel, progress: render_sequence(
            source, path, parts, preview=True, is_canceled=cancel, on_progress=progress, **options), label)

    def added_parts(self):
        """Return enabled extra parts in order without the main clip or its adjacent join."""
        parts = self.parts()
        main_index = next((i for i, part in enumerate(parts) if part["role"] == "main"), len(parts))
        extras = []
        for index, part in enumerate(parts):
            if part["role"] == "main":
                continue
            item = deepcopy(part)
            if index + 1 == main_index:
                item.pop("transition", None)
            extras.append(item)
        return extras

    def preview_added_clips(self):
        if not self.validate():
            return
        extras = self.added_parts()
        if extras:
            self._render(extras, t("Preview added clips"))

    def toggle_play(self):
        return self.player and self.player.toggle()

    def stop_preview(self):
        return self.player and self.player.stop()
