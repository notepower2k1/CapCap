"""Copy, paste, and batch-apply compatible overlay layer styles."""
from __future__ import annotations

import copy
from typing import Any

from PySide6.QtWidgets import QHBoxLayout, QMessageBox, QPushButton

from app.layers.logo_motion import get_layer_logo_motion, set_layer_logo_motion

try:
    from i18n import t
except ImportError:
    from ui.i18n import t


STYLE_FIELDS_BY_KIND: dict[str, tuple[str, ...]] = {
    "text": (
        "opacity",
        "blend_mode",
        "font_name",
        "font_size",
        "font_color",
        "font_bold",
        "font_italic",
        "font_underline",
        "outline_color",
        "outline_width",
        "background_color",
        "background_opacity",
        "alignment",
        "line_spacing",
        "letter_spacing",
    ),
    "blur": (
        "opacity",
        "blend_mode",
        "blur_strength",
        "blur_opacity",
        "pixelate",
        "pixelate_size",
        "delogo",
    ),
    "mask": (
        "opacity",
        "blend_mode",
        "color",
        "pixelate_size",
        "blur_strength",
    ),
    "logo": (
        "opacity",
        "blend_mode",
        "filters",
    ),
}

_KINDS_WITH_MOTION = frozenset({"text", "logo"})


def _normalize_kind(kind: str) -> str:
    value = str(kind or "").strip().lower()
    if value == "image":
        return "logo"
    return value


def copy_layer_style(layer: Any, kind: str) -> dict[str, Any]:
    """Extract style-only properties from ``layer`` (no timing, id, text, or media path)."""
    norm_kind = _normalize_kind(kind)
    fields = STYLE_FIELDS_BY_KIND.get(norm_kind, ())
    style: dict[str, Any] = {}
    for field in fields:
        if hasattr(layer, field):
            style[field] = copy.deepcopy(getattr(layer, field))
    if norm_kind == "mask":
        mode = str(getattr(layer, "mode", "") or "").strip().lower()
        if mode and mode != "image":
            style["mode"] = mode
    if norm_kind == "logo":
        transform = getattr(layer, "transform", None)
        if transform is not None and hasattr(transform, "rotation"):
            style["rotation"] = float(getattr(transform, "rotation", 0.0) or 0.0)
    if norm_kind in _KINDS_WITH_MOTION:
        style["motion"] = get_layer_logo_motion(layer)
    return {"kind": norm_kind, "style": style}


def apply_layer_style(target_layer: Any, payload: dict[str, Any] | None) -> bool:
    """Apply a copied style payload to ``target_layer``. Skips locked layers."""
    if target_layer is None or not isinstance(payload, dict):
        return False
    if bool(getattr(target_layer, "locked", False)):
        return False
    kind = _normalize_kind(payload.get("kind", ""))
    style = payload.get("style")
    if kind not in STYLE_FIELDS_BY_KIND or not isinstance(style, dict):
        return False

    allowed = set(STYLE_FIELDS_BY_KIND[kind])
    changed = False
    for field, value in style.items():
        if field == "motion":
            continue
        if field == "rotation" and kind == "logo":
            transform = getattr(target_layer, "transform", None)
            if transform is not None and hasattr(transform, "rotation"):
                new_rot = float(value or 0.0)
                if float(getattr(transform, "rotation", 0.0) or 0.0) != new_rot:
                    transform.rotation = new_rot
                    changed = True
            continue
        if field == "mode" and kind == "mask":
            cur_mode = str(getattr(target_layer, "mode", "") or "").strip().lower()
            new_mode = str(value or "").strip().lower()
            if cur_mode != "image" and new_mode and new_mode != "image" and cur_mode != new_mode:
                setattr(target_layer, "mode", new_mode)
                changed = True
            continue
        if field not in allowed or not hasattr(target_layer, field):
            continue
        new_value = copy.deepcopy(value)
        if getattr(target_layer, field) != new_value:
            setattr(target_layer, field, new_value)
            changed = True

    if kind in _KINDS_WITH_MOTION and isinstance(style.get("motion"), dict):
        motion = style["motion"]
        before = get_layer_logo_motion(target_layer)
        after = set_layer_logo_motion(
            target_layer,
            str(motion.get("mode", "none") or "none"),
            motion.get("speed"),
        )
        if before != after:
            changed = True
    return changed


def apply_style_to_track(source_layer: Any, track: Any, kind: str) -> int:
    """Copy style from ``source_layer`` and apply it to all other unlocked layers on ``track``."""
    if source_layer is None or track is None:
        return 0
    if bool(getattr(track, "locked", False)):
        return 0
    payload = copy_layer_style(source_layer, kind)
    updated = 0
    for layer in getattr(track, "layers", []) or []:
        if layer is source_layer or getattr(layer, "id", None) == getattr(source_layer, "id", None):
            continue
        if apply_layer_style(layer, payload):
            updated += 1
    return updated


def _layer_kind(layer: Any) -> str:
    layer_type = getattr(layer, "type", "")
    return _normalize_kind(getattr(layer_type, "value", layer_type))


def apply_style_to_layers(source_layer: Any, targets, kind: str) -> int:
    """Apply a source layer's style to selected compatible unlocked layers."""
    if source_layer is None:
        return 0
    payload = copy_layer_style(source_layer, kind)
    source_id = str(getattr(source_layer, "id", ""))
    updated = 0
    for track, layer in targets:
        if track is None or bool(getattr(track, "locked", False)):
            continue
        if bool(getattr(layer, "locked", False)):
            continue
        if layer is source_layer or str(getattr(layer, "id", "")) == source_id:
            continue
        if _layer_kind(layer) != payload["kind"]:
            continue
        if apply_layer_style(layer, payload):
            updated += 1
    return updated


def _selected_track_and_layer(gui, kind: str):
    timeline = getattr(gui, "timeline", None)
    if timeline is None or not getattr(timeline, "_timeline", None):
        return None, None
    selected_id = str(getattr(timeline, "_selected_layer_id", "") or "")
    if not selected_id:
        return None, None
    find_fn = getattr(timeline, "_find_layer_by_id", None)
    if callable(find_fn):
        track, layer = find_fn(selected_id)
    else:
        track, layer = None, None
        for tr in getattr(timeline._timeline, "tracks", []) or []:
            for candidate in getattr(tr, "layers", []) or []:
                if getattr(candidate, "id", None) == selected_id:
                    track, layer = tr, candidate
                    break
            if layer is not None:
                break
    if track is None or layer is None:
        return None, None
    if _layer_kind(layer) != _normalize_kind(kind):
        return None, None
    return track, layer


def _compatible_targets(gui, kind: str, source_layer) -> list[tuple[Any, Any]]:
    """Return the layers a batch style apply would affect for ``source_layer``.

    A multi-selection is respected when extra layers are selected; otherwise
    the action falls back to every compatible unlocked layer on the source
    layer's track. Locked tracks/layers and incompatible layer types are
    always excluded.
    """
    timeline = getattr(gui, "timeline", None)
    model = getattr(timeline, "_timeline", None) if timeline is not None else None
    source_id = str(getattr(source_layer, "id", "") or "")
    norm_kind = _normalize_kind(kind)
    selected_ids = {
        str(layer_id)
        for layer_id in (getattr(timeline, "_selected_layer_ids", None) or ())
        if str(layer_id) != source_id
    }
    if selected_ids:
        targets: list[tuple[Any, Any]] = []
        for track in getattr(model, "tracks", []) or []:
            if bool(getattr(track, "locked", False)):
                continue
            for layer in getattr(track, "layers", []) or []:
                if str(getattr(layer, "id", "")) not in selected_ids:
                    continue
                if bool(getattr(layer, "locked", False)):
                    continue
                if _layer_kind(layer) != norm_kind:
                    continue
                targets.append((track, layer))
        return targets
    track, _layer = _selected_track_and_layer(gui, kind)
    if track is None or bool(getattr(track, "locked", False)):
        return []
    return [
        (track, other)
        for other in getattr(track, "layers", []) or []
        if other is not source_layer
        and str(getattr(other, "id", "")) != source_id
        and not bool(getattr(other, "locked", False))
        and _layer_kind(other) == norm_kind
    ]


def sync_layer_style_buttons(gui, kind: str | None = None) -> None:
    """Enable/disable Copy, Paste, and Apply-to-All buttons for overlay inspectors."""
    clipboard = getattr(gui, "_layer_style_clipboard", None)
    clip_kind = _normalize_kind(clipboard.get("kind", "")) if isinstance(clipboard, dict) else ""
    playing = bool(callable(getattr(gui, "_preview_is_playing", None)) and gui._preview_is_playing())
    kinds = [_normalize_kind(kind)] if kind else list(STYLE_FIELDS_BY_KIND.keys())
    for k in kinds:
        track, layer = _selected_track_and_layer(gui, k)
        has_layer = track is not None and layer is not None
        editable = has_layer and not playing and not bool(getattr(track, "locked", False))
        copy_btn = getattr(gui, f"{k}_copy_style_btn", None)
        if copy_btn is not None:
            copy_btn.setEnabled(has_layer)
        paste_btn = getattr(gui, f"{k}_paste_style_btn", None)
        if paste_btn is not None:
            paste_btn.setEnabled(
                editable and not bool(getattr(layer, "locked", False)) and clip_kind == k
            )
        batch_btn = getattr(gui, f"{k}_apply_all_style_btn", None)
        if batch_btn is not None:
            targets = _compatible_targets(gui, k, layer) if has_layer else []
            timeline = getattr(gui, "timeline", None)
            source_id = str(getattr(layer, "id", "") or "") if layer is not None else ""
            multi_selected = any(
                str(layer_id) != source_id
                for layer_id in (getattr(timeline, "_selected_layer_ids", None) or ())
            )
            batch_btn.setText(
                t("Apply to Selected Layers") if multi_selected else t("Apply to All on Track")
            )
            batch_btn.setEnabled(editable and not bool(getattr(layer, "locked", False)) and bool(targets))


def _refresh_after_style_edit(gui, track, layer, kind: str) -> None:
    norm_kind = _normalize_kind(kind)
    gui._timed_layer_preview_signature = None
    if callable(getattr(gui, "refresh_timed_layer_preview", None)):
        try:
            gui.refresh_timed_layer_preview()
        except Exception:
            pass
    if norm_kind == "blur" and callable(getattr(gui, "apply_preview_blur_region", None)):
        try:
            regions = gui._current_blur_regions_payload() if callable(getattr(gui, "_current_blur_regions_payload", None)) else []
            if hasattr(gui, "video_view") and hasattr(gui.video_view, "set_blur_regions_normalized"):
                gui.video_view.set_blur_regions_normalized(regions)
            gui.apply_preview_blur_region(force=True)
            if callable(getattr(gui, "persist_project_blur_state", None)):
                gui.persist_project_blur_state()
        except Exception:
            pass
    elif norm_kind == "mask" and callable(getattr(gui, "_apply_mask_to_preview", None)):
        try:
            gui._apply_mask_to_preview(force=True)
            if callable(getattr(gui, "persist_project_mask_state", None)):
                gui.persist_project_mask_state()
        except Exception:
            pass
    elif norm_kind == "text" and callable(getattr(gui, "_refresh_text_layer_preview", None)):
        try:
            gui._refresh_text_layer_preview(getattr(layer, "id", ""))
        except Exception:
            pass
    elif norm_kind == "logo" and callable(getattr(gui, "_show_logo_overlay", None)):
        try:
            gui._show_logo_overlay(track, layer)
        except Exception:
            pass
    if callable(getattr(gui, "_finish_overlay_timeline_edit", None)):
        gui._finish_overlay_timeline_edit(track, getattr(layer, "id", ""))


def attach_layer_style_actions(gui, layout, kind: str) -> QHBoxLayout:
    """Attach compact Copy Style / Paste Style / Apply to All buttons to an inspector layout."""
    norm_kind = _normalize_kind(kind)
    row = QHBoxLayout()
    row.setSpacing(6)

    copy_btn = QPushButton(t("Copy Style"))
    paste_btn = QPushButton(t("Paste Style"))
    batch_btn = QPushButton(t("Apply to All on Track"))
    paste_btn.setEnabled(False)
    batch_btn.setEnabled(False)

    def _on_copy():
        _track, layer = _selected_track_and_layer(gui, norm_kind)
        if layer is None:
            return
        gui._layer_style_clipboard = copy_layer_style(layer, norm_kind)
        sync_layer_style_buttons(gui)
        status = getattr(gui, "statusBar", None)
        if callable(status):
            bar = status()
            if bar is not None:
                bar.showMessage(t("Layer properties copied."), 2500)

    def _on_paste():
        if callable(getattr(gui, "_preview_is_playing", None)) and gui._preview_is_playing():
            return
        track, layer = _selected_track_and_layer(gui, norm_kind)
        if track is None or layer is None:
            return
        if bool(getattr(track, "locked", False)) or bool(getattr(layer, "locked", False)):
            QMessageBox.information(gui, t("Layer Locked"), t("Unlock this timeline layer before editing it."))
            return
        payload = getattr(gui, "_layer_style_clipboard", None)
        before_layers = copy.deepcopy(track.layers)
        if not apply_layer_style(layer, payload):
            return
        gui._push_timeline_undo_entry({
            "type": "overlay_split",
            "track_id": track.id,
            "before_layers": before_layers,
            "after_layers": copy.deepcopy(track.layers),
            "before_selection": layer.id,
            "after_selection": layer.id,
        })
        _refresh_after_style_edit(gui, track, layer, norm_kind)
        sync_layer_style_buttons(gui, norm_kind)

    def _on_apply_all():
        if callable(getattr(gui, "_preview_is_playing", None)) and gui._preview_is_playing():
            return
        track, layer = _selected_track_and_layer(gui, norm_kind)
        if track is None or layer is None:
            return
        if bool(getattr(track, "locked", False)) or bool(getattr(layer, "locked", False)):
            QMessageBox.information(gui, t("Layer Locked"), t("Unlock this timeline layer before editing it."))
            return
        targets = _compatible_targets(gui, norm_kind, layer)
        affected_tracks = {id(target_track): target_track for target_track, _target_layer in targets}
        before = {track_id: copy.deepcopy(target_track.layers) for track_id, target_track in affected_tracks.items()}
        count = apply_style_to_layers(layer, targets, norm_kind)
        if count <= 0:
            return
        for target_track in affected_tracks.values():
            before_layers = before[id(target_track)]
            after_layers = target_track.layers
            changed_track = len(before_layers) != len(after_layers) or any(
                (b.to_dict() if hasattr(b, "to_dict") else b) != (a.to_dict() if hasattr(a, "to_dict") else a)
                for b, a in zip(before_layers, after_layers)
            )
            if not changed_track:
                continue
            gui._push_timeline_undo_entry({
                "type": "overlay_split",
                "track_id": target_track.id,
                "before_layers": before_layers,
                "after_layers": copy.deepcopy(after_layers),
                "before_selection": layer.id,
                "after_selection": layer.id,
            })
        timeline = getattr(gui, "timeline", None)
        selected_ids_before = set(getattr(timeline, "_selected_layer_ids", None) or ())
        primary_before = str(getattr(timeline, "_selected_layer_id", "") or "")
        _refresh_after_style_edit(gui, track, layer, norm_kind)
        refreshed = {(str(getattr(track, "id", "")), str(getattr(layer, "id", "")))}
        for target_track, target_layer in targets:
            key = (str(getattr(target_track, "id", "")), str(getattr(target_layer, "id", "")))
            if key in refreshed:
                continue
            refreshed.add(key)
            _refresh_after_style_edit(gui, target_track, target_layer, norm_kind)
        if timeline is not None and selected_ids_before:
            timeline._selected_layer_id = primary_before
            timeline._selected_layer_ids = selected_ids_before
        sync_layer_style_buttons(gui, norm_kind)
        status = getattr(gui, "statusBar", None)
        if callable(status):
            bar = status()
            if bar is not None:
                bar.showMessage(t("Applied properties to {count} layer(s).", count=count), 3000)

    copy_btn.clicked.connect(_on_copy)
    paste_btn.clicked.connect(_on_paste)
    batch_btn.clicked.connect(_on_apply_all)

    setattr(gui, f"{norm_kind}_copy_style_btn", copy_btn)
    setattr(gui, f"{norm_kind}_paste_style_btn", paste_btn)
    setattr(gui, f"{norm_kind}_apply_all_style_btn", batch_btn)

    row.addWidget(copy_btn)
    row.addWidget(paste_btn)
    row.addWidget(batch_btn)
    row.addStretch(1)
    layout.addLayout(row)
    return row
