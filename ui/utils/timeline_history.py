"""Lightweight edit-history popup built directly on top of the existing Undo/Redo stacks."""
from __future__ import annotations

from PySide6.QtCore import QPoint
from PySide6.QtWidgets import QMenu

try:
    from i18n import t
except ImportError:
    from ui.i18n import t


_STATIC_LABELS = {
    "overlay_order": "Reorder overlay tracks",
    "visual_layers": "Edit visual layer",
    "batch_timing": "Shift subtitles",
    "timing": "Adjust subtitle timing",
    "split": "Split subtitle",
    "merge": "Merge subtitles",
    "delete": "Delete subtitle",
    "insert": "Add subtitle",
    "range_split": "Split range",
    "range_freeze": "Freeze frame",
    "video_layout": "Edit video layout",
    "layout_preset": "Apply layout preset",
    "video_frame": "Adjust video frame",
    "background_layer": "Edit background",
    "logo_source": "Change logo",
    "secondary_subtitle": "Edit secondary subtitle",
    "review_shorten": "Shorten subtitle",
    "ai_qa": "Apply AI QA fix",
}

_SOURCE_OP_LABELS = {
    "split": "Split source clips",
    "delete": "Delete source clips",
    "move": "Move source clips",
    "merge": "Merge source clips",
}


def describe_history_entry(entry: dict) -> str:
    """Return a concise localized label describing one undo/redo history entry."""
    if not isinstance(entry, dict):
        return t("Timeline edit")
    kind = str(entry.get("type", "timing") or "timing")
    if kind == "source_edit":
        op = str(entry.get("op", "") or "")
        if op in _SOURCE_OP_LABELS:
            return t(_SOURCE_OP_LABELS[op])
        before = entry.get("before") or {}
        after = entry.get("after") or {}
        before_n = sum(len(v) for v in before.values()) if isinstance(before, dict) else 0
        after_n = sum(len(v) for v in after.values()) if isinstance(after, dict) else 0
        if after_n > before_n:
            return t("Split source clips")
        if after_n < before_n:
            return t("Delete source clips")
        return t("Move source clips")
    if kind == "multi_delete":
        entries = entry.get("entries") or []
        return t("Delete {count} layers", count=len(entries))
    if kind == "overlay_split":
        before_n = len(entry.get("before_layers") or [])
        after_n = len(entry.get("after_layers") or [])
        if after_n > before_n:
            return t("Split overlay / music layer")
        if after_n < before_n:
            return t("Delete overlay / music layer")
        return t("Move overlay / music layer")
    if kind in _STATIC_LABELS:
        return t(_STATIC_LABELS[kind])
    return t("Timeline edit")


def build_history_menu(gui, parent=None) -> QMenu:
    """Build a QMenu showing Undo (past/current) and Redo (future) edit steps."""
    menu = QMenu(parent)
    menu.setStyleSheet(
        "QMenu { background: #131b29; color: #dde6f4; border: 1px solid #243247; padding: 5px; }"
        "QMenu::item { padding: 6px 18px 6px 12px; border-radius: 4px; }"
        "QMenu::item:selected { background: #1d2f47; color: #ffffff; }"
        "QMenu::item:disabled { color: #6e8096; }"
        "QMenu::separator { height: 1px; background: #243247; margin: 4px 6px; }"
    )
    undo_stack = list(getattr(gui, "_timeline_timing_undo_stack", []) or [])
    redo_stack = list(getattr(gui, "_timeline_timing_redo_stack", []) or [])
    playing = bool(callable(getattr(gui, "_preview_is_playing", None)) and gui._preview_is_playing())

    if not undo_stack and not redo_stack:
        empty = menu.addAction(t("No edit history yet"))
        empty.setEnabled(False)
        return menu

    def _jump_to(target_undo_count: int) -> None:
        if callable(getattr(gui, "_preview_is_playing", None)) and gui._preview_is_playing():
            return
        current = len(getattr(gui, "_timeline_timing_undo_stack", []) or [])
        if target_undo_count < current:
            for _ in range(current - target_undo_count):
                if not gui.undo_last_timeline_timing_edit():
                    break
        elif target_undo_count > current:
            for _ in range(target_undo_count - current):
                if not gui.redo_last_timeline_timing_edit():
                    break

    base_action = menu.addAction(t("Initial state"))
    base_action.setEnabled(not playing and len(undo_stack) > 0)
    if not undo_stack:
        font = base_action.font()
        font.setBold(True)
        base_action.setFont(font)
        base_action.setText(f"●  {t('Initial state')}")
    base_action.triggered.connect(lambda _checked=False: _jump_to(0))

    for idx, entry in enumerate(undo_stack, start=1):
        label = describe_history_entry(entry)
        is_current = idx == len(undo_stack)
        action = menu.addAction(f"●  {idx}. {label}" if is_current else f"{idx}. {label}")
        if is_current:
            font = action.font()
            font.setBold(True)
            action.setFont(font)
            action.setEnabled(False)
        else:
            action.setEnabled(not playing)
            action.triggered.connect(lambda _checked=False, target=idx: _jump_to(target))

    if redo_stack:
        menu.addSeparator()
        for offset, entry in enumerate(reversed(redo_stack), start=1):
            target = len(undo_stack) + offset
            label = describe_history_entry(entry)
            action = menu.addAction(f"↳  {target}. {label}")
            action.setEnabled(not playing)
            action.triggered.connect(lambda _checked=False, tgt=target: _jump_to(tgt))

    return menu


def show_history_popup(gui, anchor_button=None) -> QMenu:
    """Open the edit-history popup anchored below ``anchor_button``."""
    menu = build_history_menu(gui, parent=anchor_button)
    if anchor_button is not None:
        pos = anchor_button.mapToGlobal(QPoint(0, anchor_button.height() + 2))
        menu.exec(pos)
    return menu
