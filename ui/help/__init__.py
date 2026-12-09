"""CapCap interactive help system public API."""

from __future__ import annotations

import weakref

from PySide6.QtWidgets import QApplication, QPushButton, QWidget

from .controller import HELP_ID_PROPERTY, HelpController, get_help_controller
from .spotlight import _tr, is_valid_qt

__all__ = [
    "HELP_ID_PROPERTY",
    "bind_help",
    "create_help_button",
    "get_help_controller",
    "install_help_system",
    "locate_help_target",
    "open_help",
    "refresh_help_language",
    "start_inspect_mode",
    "stop_inspect_mode",
]


def install_help_system(app: QApplication | None = None) -> HelpController:
    """Install the singleton HelpController event filter on *app*."""
    return get_help_controller(app)


def bind_help(widget: QWidget, help_id: str) -> None:
    """Bind *widget* to *help_id* for F1, Inspect Mode, and Locate."""
    if not is_valid_qt(widget):
        return
    app = QApplication.instance()
    if app is not None:
        get_help_controller(app).bind(widget, help_id)
    else:
        hid = str(help_id or "").strip()
        if hid:
            widget.setProperty(HELP_ID_PROPERTY, hid)


def create_help_button(
    parent: QWidget | None,
    help_id: str,
    *,
    compact: bool = True,
) -> QPushButton:
    """Create a themed '?' help button opening the CapCap Guide at *help_id*."""
    btn = QPushButton("?", parent)
    btn.setObjectName("helpActionBtn")
    btn.setProperty("capcap_help_button", True)
    if compact:
        btn.setFixedSize(30, 30)
    else:
        btn.setFixedSize(42, 42)
    btn.setStyleSheet(
        "QPushButton#helpActionBtn { "
        "background-color: #1c314a; color: #8ad7ff; border: 1px solid #34506f; "
        "border-radius: 8px; font-weight: 800; font-size: 14px; padding: 0px; "
        "} "
        "QPushButton#helpActionBtn:hover { "
        "background-color: #274466; border-color: #4ecdc4; color: #ffffff; "
        "}"
    )
    btn.setToolTip(
        _tr(
            "Guide (F1) · Shift+F1 to inspect controls",
            "Hướng dẫn (F1) · Shift+F1 để soi nút điều khiển",
        )
    )
    parent_ref = weakref.ref(parent) if is_valid_qt(parent) else None
    btn_ref = weakref.ref(btn)

    def _on_clicked(checked: bool = False, hid: str = help_id) -> None:
        ctx = parent_ref() if parent_ref is not None else None
        if not is_valid_qt(ctx):
            b = btn_ref()
            ctx = b.window() if is_valid_qt(b) else None
        open_help(hid, context_widget=ctx)

    btn.clicked.connect(_on_clicked)
    return btn


def open_help(
    help_id: str | None = None,
    *,
    context_widget: QWidget | None = None,
):
    """Open the CapCap Guide dialog for *help_id* or *context_widget*."""
    return get_help_controller().open_guide(help_id, context_widget=context_widget)


def start_inspect_mode(origin_widget: QWidget | None = None) -> None:
    """Enter Shift+F1 Inspect Mode."""
    get_help_controller().start_inspect_mode(origin_widget=origin_widget)


def stop_inspect_mode() -> None:
    """Exit Shift+F1 Inspect Mode."""
    get_help_controller().stop_inspect_mode()


def locate_help_target(
    help_id: str,
    *,
    anchor_window: QWidget | None = None,
    duration_ms: int = 2500,
) -> bool:
    """Reveal and spotlight the widget bound to *help_id*."""
    return get_help_controller().locate(
        help_id, anchor_window=anchor_window, duration_ms=duration_ms
    )


def refresh_help_language() -> None:
    """Refresh all visible help UI widgets after a language change."""
    app = QApplication.instance()
    if app is not None:
        ctrl = getattr(app, "_capcap_help_controller", None)
        if isinstance(ctrl, HelpController) and is_valid_qt(ctrl):
            ctrl.refresh_language()
