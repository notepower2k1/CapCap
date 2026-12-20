"""Central help controller: widget bindings, F1/Shift+F1 shortcuts, Inspect Mode, and Locate."""

from __future__ import annotations

import weakref

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtGui import QCursor
from PySide6.QtWidgets import (
    QApplication,
    QScrollArea,
    QStackedWidget,
    QTabWidget,
    QWidget,
)

try:
    from ui.i18n import current_language
except ImportError:
    from i18n import current_language

from .catalog import HELP_CATALOG, HELP_SCENARIOS, HelpEntry, get_entry, localized_copy
from .guide_dialog import HelpGuideDialog
from .spotlight import (
    InspectHoverOverlay,
    InspectPopoverCard,
    SpotlightOverlay,
    is_valid_qt,
)

HELP_ID_PROPERTY = "capcap_help_id"

_EDITOR_TAB_ORDER: tuple[str, ...] = (
    "media",
    "audio",
    "language",
    "characters",
    "voice",
    "style",
    "layout",
    "sequence",
    "summary",
    "review",
    "advanced",
)


def get_help_controller(app: QApplication | None = None) -> "HelpController":
    """Return the singleton HelpController attached to *app* (or QApplication.instance())."""
    qapp = app or QApplication.instance()
    if qapp is None:
        raise RuntimeError("A QApplication instance must exist before calling get_help_controller().")
    ctrl = getattr(qapp, "_capcap_help_controller", None)
    if not isinstance(ctrl, HelpController) or not is_valid_qt(ctrl):
        ctrl = HelpController(qapp)
        setattr(qapp, "_capcap_help_controller", ctrl)
        qapp.installEventFilter(ctrl)
    return ctrl


class HelpController(QObject):
    """Coordinates F1 context help, Shift+F1 Inspect Mode, and Spotlight Locate."""

    def __init__(self, parent: QApplication | None = None):
        super().__init__(parent)
        self._registry: dict[str, list[weakref.ref[QWidget]]] = {}
        self._guide_dialog: HelpGuideDialog | None = None
        self._modal_guide_dialog: HelpGuideDialog | None = None
        self._anchor_window_ref: weakref.ref[QWidget] | None = None

        self._inspect_active: bool = False
        self._cursor_overridden: bool = False
        self._hover_overlay: InspectHoverOverlay | None = None
        self._popover: InspectPopoverCard | None = None
        self._spotlight: SpotlightOverlay | None = None

    def _get_anchor_window(self) -> QWidget | None:
        ref = self._anchor_window_ref
        if ref is None:
            return None
        widget = ref()
        if is_valid_qt(widget):
            return widget
        self._anchor_window_ref = None
        return None

    def _set_anchor_window(self, widget: QWidget | None) -> None:
        if is_valid_qt(widget):
            self._anchor_window_ref = weakref.ref(widget)
        else:
            self._anchor_window_ref = None

    def _get_live_attr(self, attr: str):
        obj = getattr(self, attr)
        if is_valid_qt(obj):
            return obj
        if obj is not None:
            setattr(self, attr, None)
        return None

    def _clear_stale_attr(self, attr: str, expected_ref: weakref.ref) -> None:
        cur = getattr(self, attr, None)
        expected = expected_ref()
        if cur is not None and (cur is expected or not is_valid_qt(cur)):
            setattr(self, attr, None)

    def _track_qt_attr(self, attr: str, obj) -> None:
        if not is_valid_qt(obj):
            setattr(self, attr, None)
            return
        setattr(self, attr, obj)
        self_ref = weakref.ref(self)
        obj_ref = weakref.ref(obj)

        def _on_destroyed(*_args) -> None:
            ctrl = self_ref()
            if ctrl is not None:
                ctrl._clear_stale_attr(attr, obj_ref)

        obj.destroyed.connect(_on_destroyed)

    def bind(self, widget: QWidget, help_id: str) -> None:
        """Associate *widget* with *help_id* via Qt property and weakref registry."""
        if not is_valid_qt(widget):
            return
        hid = str(help_id or "").strip()
        if not hid:
            return
        widget.setProperty(HELP_ID_PROPERTY, hid)

        refs = self._registry.setdefault(hid, [])
        alive: list[weakref.ref[QWidget]] = []
        already = False
        for ref in refs:
            obj = ref()
            if is_valid_qt(obj):
                alive.append(ref)
                if obj is widget:
                    already = True
        if not already:
            alive.append(weakref.ref(widget))
        self._registry[hid] = alive

    def resolve_help_id(self, widget: QWidget | None) -> tuple[str | None, QWidget | None]:
        """Walk up *widget*'s parent chain to find the nearest valid catalog help_id."""
        cur = widget
        while is_valid_qt(cur):
            val = cur.property(HELP_ID_PROPERTY)
            if isinstance(val, str) and val in HELP_CATALOG:
                return val, cur
            cur = cur.parentWidget()
        return None, None

    def find_live_widget(
        self,
        help_id: str,
        preferred_window: QWidget | None = None,
    ) -> QWidget | None:
        """Return the best live widget bound to *help_id*, pruning dead weakrefs."""
        hid = str(help_id or "").strip()
        refs = self._registry.get(hid)
        if not refs:
            return None

        alive_refs: list[weakref.ref[QWidget]] = []
        candidates: list[QWidget] = []
        for ref in refs:
            obj = ref()
            if is_valid_qt(obj):
                alive_refs.append(ref)
                candidates.append(obj)
        self._registry[hid] = alive_refs

        if not candidates:
            return None

        pref_win: QWidget | None = None
        if is_valid_qt(preferred_window):
            pref_win = preferred_window.window()
        else:
            anchor_win = self._get_anchor_window()
            if anchor_win is not None:
                pref_win = anchor_win.window()

        def _score(w: QWidget) -> tuple[int, int, int]:
            win = w.window()
            same_win = 1 if (is_valid_qt(pref_win) and win is pref_win) else 0
            win_visible = 1 if (is_valid_qt(win) and win.isVisible()) else 0
            w_visible = 1 if w.isVisible() else 0
            return (same_win, win_visible, w_visible)

        candidates.sort(key=_score, reverse=True)
        return candidates[0]

    def _resolve_locate_target(
        self,
        help_id: str,
        anchor_window: QWidget | None = None,
    ) -> tuple[QWidget | None, str | None]:
        pref = anchor_window if is_valid_qt(anchor_window) else self._get_anchor_window()
        direct = self.find_live_widget(help_id, preferred_window=pref)
        if is_valid_qt(direct):
            return direct, help_id

        entry = get_entry(help_id)
        if entry is not None:
            for lid in entry.locate_ids:
                w = self.find_live_widget(lid, preferred_window=pref)
                if is_valid_qt(w):
                    return w, lid
        return None, None

    def can_locate(self, help_id: str, anchor_window: QWidget | None = None) -> bool:
        """Return True if *help_id* (or any of its locate_ids) resolves to a live widget."""
        target, _ = self._resolve_locate_target(help_id, anchor_window=anchor_window)
        return is_valid_qt(target)

    def locate(
        self,
        help_id: str,
        *,
        anchor_window: QWidget | None = None,
        duration_ms: int = 2500,
    ) -> bool:
        """Reveal and spotlight the live widget matching *help_id*."""
        target, resolved_id = self._resolve_locate_target(help_id, anchor_window=anchor_window)
        if not is_valid_qt(target):
            return False

        win = target.window()
        if not is_valid_qt(win):
            return False

        # 1. Auto-expand Editor left sidebar if collapsed
        sidebar_btn = getattr(win, "sidebar_collapse_tab", None)
        sidebar_wrapper = getattr(win, "sidebar_wrapper", None)
        if (
            is_valid_qt(sidebar_btn)
            and not sidebar_btn.isChecked()
            and hasattr(win, "toggle_sidebar_panel")
        ):
            in_sidebar = (
                is_valid_qt(sidebar_wrapper)
                and (target is sidebar_wrapper or sidebar_wrapper.isAncestorOf(target))
            )
            left_scroll = getattr(win, "left_panel_scroll_area", None)
            if not in_sidebar and is_valid_qt(left_scroll):
                in_sidebar = target is left_scroll or left_scroll.isAncestorOf(target)
            if in_sidebar:
                win.toggle_sidebar_panel()

        # 2. Auto-switch Editor left_panel_stack workflow tab
        stack = getattr(win, "left_panel_stack", None)
        tab_buttons = getattr(win, "workflow_tab_buttons", None)
        if is_valid_qt(stack) and isinstance(tab_buttons, dict):
            matched_idx: int | None = None
            for idx, key in enumerate(_EDITOR_TAB_ORDER):
                if tab_buttons.get(key) is target:
                    matched_idx = idx
                    break
            if matched_idx is None:
                for _key, candidate_btn in tab_buttons.items():
                    if candidate_btn is target:
                        page_idx = candidate_btn.property("page_index")
                        if isinstance(page_idx, int) and not isinstance(page_idx, bool):
                            matched_idx = page_idx
                        break
            if matched_idx is None:
                for idx in range(stack.count()):
                    page = stack.widget(idx)
                    if is_valid_qt(page) and (target is page or page.isAncestorOf(target)):
                        matched_idx = idx
                        break
            if matched_idx is not None:
                tab_btn = None
                if 0 <= matched_idx < len(_EDITOR_TAB_ORDER):
                    tab_btn = tab_buttons.get(_EDITOR_TAB_ORDER[matched_idx])
                if not is_valid_qt(tab_btn):
                    for _key, candidate_btn in tab_buttons.items():
                        if (
                            is_valid_qt(candidate_btn)
                            and candidate_btn.property("page_index") == matched_idx
                        ):
                            tab_btn = candidate_btn
                            break
                if is_valid_qt(tab_btn):
                    if tab_btn.isEnabled():
                        tab_btn.setChecked(True)
                        if stack.currentIndex() != matched_idx:
                            stack.setCurrentIndex(matched_idx)
                    else:
                        target = tab_btn
                else:
                    if stack.currentIndex() != matched_idx:
                        stack.setCurrentIndex(matched_idx)

        # 3. Auto-switch any ancestor QTabWidget
        cur = target.parentWidget()
        while is_valid_qt(cur):
            parent = cur.parentWidget()
            if isinstance(parent, QStackedWidget) and isinstance(
                parent.parentWidget(), QTabWidget
            ):
                tab_widget = parent.parentWidget()
                tab_idx = tab_widget.indexOf(cur)
                if tab_idx >= 0 and tab_widget.currentIndex() != tab_idx:
                    tab_widget.setCurrentIndex(tab_idx)
            cur = parent

        # 4. Launcher hidden QueuePanel guard (never change ui_work_mode automatically)
        queue_panel = getattr(win, "_queue_panel", None)
        if (
            is_valid_qt(queue_panel)
            and (target is queue_panel or queue_panel.isAncestorOf(target))
            and not queue_panel.isVisible()
        ):
            mode_combo = getattr(win, "ui_mode_combo", None)
            if is_valid_qt(mode_combo):
                target = mode_combo

        # 5. Scroll into view if inside left_panel_scroll_area or any QScrollArea
        left_scroll = getattr(win, "left_panel_scroll_area", None)
        left_container = getattr(win, "left_panel_container", None)
        if (
            is_valid_qt(left_scroll)
            and is_valid_qt(left_container)
            and left_container.isAncestorOf(target)
        ):
            left_scroll.ensureWidgetVisible(target, 20, 40)

        cur = target.parentWidget()
        while is_valid_qt(cur):
            if isinstance(cur, QScrollArea):
                cur.ensureWidgetVisible(target, 20, 40)
            cur = cur.parentWidget()

        # 6. Stop previous spotlight, raise target window, and start new spotlight
        spotlight = self._get_live_attr("_spotlight")
        if spotlight is not None:
            spotlight.stop()
            self._spotlight = None

        if win.isVisible():
            win.raise_()

        entry = get_entry(help_id) or (get_entry(resolved_id) if resolved_id else None)
        title = localized_copy(entry, current_language()).title if entry is not None else help_id

        spotlight = SpotlightOverlay(win)
        self._track_qt_attr("_spotlight", spotlight)
        spotlight.start(target, title, duration_ms=duration_ms)
        return True

    def _non_help_window(self, widget: QWidget | None) -> QWidget | None:
        if not is_valid_qt(widget):
            return None
        win = widget.window()
        if not is_valid_qt(win) or isinstance(win, HelpGuideDialog):
            return None
        return win

    def _is_help_ui(self, widget: QWidget | None) -> bool:
        cur = widget
        while is_valid_qt(cur):
            if isinstance(cur, (HelpGuideDialog, InspectPopoverCard)):
                return True
            cur = cur.parentWidget()
        return False

    def open_guide(
        self,
        help_id: str | None = None,
        *,
        context_widget: QWidget | None = None,
    ) -> HelpGuideDialog:
        """Open the non-modal (or modal-scoped) CapCap Guide dialog."""
        target_kind: str | None = None
        if help_id == "quickstart":
            target_id = None
        elif help_id and help_id in HELP_SCENARIOS:
            target_kind = "scenario"
            target_id = help_id
        elif help_id and help_id in HELP_CATALOG:
            target_kind = "entry"
            target_id = help_id
        else:
            probe = context_widget or QApplication.focusWidget() or QApplication.activeWindow()
            target_id, _ = self.resolve_help_id(probe)
            if target_id:
                target_kind = "entry"

        active_modal = QApplication.activeModalWidget()
        if isinstance(active_modal, HelpGuideDialog):
            active_modal = self._non_help_window(active_modal.parentWidget())

        anchor_candidate = (
            self._non_help_window(context_widget)
            or self._non_help_window(active_modal)
            or self._non_help_window(QApplication.activeWindow())
        )
        if is_valid_qt(anchor_candidate):
            self._set_anchor_window(anchor_candidate)

        if is_valid_qt(active_modal) and not isinstance(active_modal, HelpGuideDialog):
            modal_dialog = self._get_live_attr("_modal_guide_dialog")
            if modal_dialog is not None and modal_dialog.parentWidget() is not active_modal:
                modal_dialog.close()
                modal_dialog.deleteLater()
                self._modal_guide_dialog = None
                modal_dialog = None
            if modal_dialog is None:
                modal_dialog = HelpGuideDialog(
                    self, parent=active_modal, modal_mode=True
                )
                modal_dialog.setWindowModality(Qt.WindowModal)
                self._track_qt_attr("_modal_guide_dialog", modal_dialog)
            dialog = modal_dialog
        else:
            guide_dialog = self._get_live_attr("_guide_dialog")
            if guide_dialog is None:
                guide_dialog = HelpGuideDialog(self, parent=None, modal_mode=False)
                guide_dialog.setWindowModality(Qt.NonModal)
                self._track_qt_attr("_guide_dialog", guide_dialog)
            dialog = guide_dialog

        dialog.retranslate()
        if target_kind == "scenario" and target_id:
            dialog.show_scenario(target_id)
        elif target_id:
            dialog.show_entry(target_id)
        else:
            dialog.show_quickstart(0)

        dialog.show()
        dialog.raise_()
        dialog.activateWindow()
        return dialog

    def start_inspect_mode(self, origin_widget: QWidget | None = None) -> None:
        """Enter Shift+F1 Inspect Mode over the active non-help window."""
        self.dismiss_popover()
        if self._inspect_active:
            return

        active_modal = QApplication.activeModalWidget()
        if isinstance(active_modal, HelpGuideDialog):
            if active_modal.isVisible():
                active_modal.hide()
            active_modal = self._non_help_window(active_modal.parentWidget())

        origin_win: QWidget | None = None
        if is_valid_qt(origin_widget):
            cand = origin_widget.window()
            if isinstance(cand, HelpGuideDialog):
                if cand._modal_mode:
                    if cand.isVisible():
                        cand.hide()
                    origin_win = self._non_help_window(cand.parentWidget())
            else:
                origin_win = cand

        anchor = self._non_help_window(self._get_anchor_window())
        active_win = self._non_help_window(QApplication.activeWindow())

        host_window = active_modal or origin_win or anchor or active_win
        if not is_valid_qt(host_window):
            for top in QApplication.topLevelWidgets():
                if (
                    is_valid_qt(top)
                    and top.isVisible()
                    and not isinstance(top, HelpGuideDialog)
                ):
                    host_window = top
                    break

        if not is_valid_qt(host_window):
            return

        self._set_anchor_window(host_window)

        hover_overlay = self._get_live_attr("_hover_overlay")
        if hover_overlay is not None:
            hover_overlay.cleanup()
            self._hover_overlay = None

        hover_overlay = InspectHoverOverlay(host_window)
        self._track_qt_attr("_hover_overlay", hover_overlay)
        hover_overlay.setGeometry(host_window.rect())
        hover_overlay.show()
        hover_overlay.raise_()

        self._inspect_active = True
        if not self._cursor_overridden:
            QApplication.setOverrideCursor(Qt.WhatsThisCursor)
            self._cursor_overridden = True

        guide_dialog = self._get_live_attr("_guide_dialog")
        if (
            guide_dialog is not None
            and guide_dialog.isVisible()
            and not guide_dialog._modal_mode
        ):
            host_window.raise_()
            host_window.activateWindow()

    def stop_inspect_mode(self) -> None:
        """Exit Inspect Mode, remove hover overlay, and restore cursor."""
        self._inspect_active = False
        hover_overlay = self._get_live_attr("_hover_overlay")
        if hover_overlay is not None:
            hover_overlay.cleanup()
        self._hover_overlay = None
        if self._cursor_overridden:
            QApplication.restoreOverrideCursor()
            self._cursor_overridden = False

    def dismiss_popover(self) -> None:
        """Hide and schedule deletion of the current InspectPopoverCard."""
        popover = self._get_live_attr("_popover")
        if popover is not None:
            popover.hide()
            popover.deleteLater()
        self._popover = None

    def _show_popover(self, entry: HelpEntry, target_widget: QWidget | None) -> None:
        self.dismiss_popover()
        host = (
            target_widget.window()
            if is_valid_qt(target_widget)
            else self._non_help_window(self._get_anchor_window())
        )
        if not is_valid_qt(host):
            return

        pop = InspectPopoverCard(host)
        pop.open_full_requested.connect(
            lambda hid, h=host: (self.dismiss_popover(), self.open_guide(hid, context_widget=h))
        )
        pop.closed.connect(self.dismiss_popover)
        self._track_qt_attr("_popover", pop)
        pop.show_for_entry(entry, target_widget, current_language())

    def eventFilter(self, obj, event):
        if not is_valid_qt(obj):
            return False

        etype = event.type()

        if etype == QEvent.WindowActivate:
            non_help = self._non_help_window(obj if isinstance(obj, QWidget) else None)
            if is_valid_qt(non_help):
                self._set_anchor_window(non_help)

        if etype == QEvent.KeyPress:
            key = event.key()
            mods = event.modifiers()
            if key == Qt.Key_F1 and bool(mods & Qt.ShiftModifier):
                if self._inspect_active:
                    self.stop_inspect_mode()
                else:
                    self.start_inspect_mode(obj if isinstance(obj, QWidget) else None)
                return True
            if key == Qt.Key_F1 and mods == Qt.NoModifier:
                self.open_guide(context_widget=obj if isinstance(obj, QWidget) else None)
                return True
            if key == Qt.Key_Escape:
                if self._inspect_active:
                    self.stop_inspect_mode()
                    return True
                popover = self._get_live_attr("_popover")
                if popover is not None and popover.isVisible():
                    self.dismiss_popover()
                    return True

        if self._inspect_active:
            if etype in (QEvent.MouseMove, QEvent.HoverMove):
                w = QApplication.widgetAt(QCursor.pos())
                if not is_valid_qt(w) and isinstance(obj, QWidget):
                    w = obj
                if self._is_help_ui(w):
                    return False
                hid, hw = self.resolve_help_id(w)
                hover_overlay = self._get_live_attr("_hover_overlay")
                if hover_overlay is not None:
                    if hid and hid in HELP_CATALOG:
                        title = localized_copy(HELP_CATALOG[hid], current_language()).title
                        hover_overlay.set_hover(hw, title)
                    else:
                        hover_overlay.set_hover(None, "")
                return False

            if etype == QEvent.MouseButtonPress:
                w = QApplication.widgetAt(QCursor.pos())
                if not is_valid_qt(w) and isinstance(obj, QWidget):
                    w = obj
                if self._is_help_ui(w):
                    return False
                button = event.button()
                if button == Qt.LeftButton:
                    self.stop_inspect_mode()
                    hid, hw = self.resolve_help_id(w)
                    if hid and hid in HELP_CATALOG:
                        self._show_popover(HELP_CATALOG[hid], hw)
                    return True
                if button == Qt.RightButton:
                    self.stop_inspect_mode()
                    return True

        if etype == QEvent.MouseButtonPress:
            popover = self._get_live_attr("_popover")
            if popover is not None and popover.isVisible():
                w = QApplication.widgetAt(QCursor.pos())
                if not is_valid_qt(w) and isinstance(obj, QWidget):
                    w = obj
                if is_valid_qt(w) and not (w is popover or popover.isAncestorOf(w)):
                    self.dismiss_popover()

        return False

    def refresh_language(self) -> None:
        """Retranslate any open guide dialog, popover, or inspect overlay."""
        lang = current_language()
        guide_dialog = self._get_live_attr("_guide_dialog")
        if guide_dialog is not None:
            guide_dialog.retranslate()
        modal_guide_dialog = self._get_live_attr("_modal_guide_dialog")
        if modal_guide_dialog is not None:
            modal_guide_dialog.retranslate()
        popover = self._get_live_attr("_popover")
        if popover is not None:
            popover.retranslate(lang)
        hover_overlay = self._get_live_attr("_hover_overlay")
        if hover_overlay is not None:
            hover_overlay.retranslate(lang)
