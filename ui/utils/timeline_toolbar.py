"""Icon styling for the CapCap timeline toolbar.

`apply_timeline_toolbar_icons(gui, t)` is meant to be called *after* the
timeline toolbar has been created (in ``ui/views/preview_panel.py``).  It
turns the ten plain text buttons into compact 32x32 icon buttons with crisp,
HiDPI-friendly stroke icons, keeps their menus / separators / zoom label
untouched, and does not change any behavior (no signal rewiring, no new undo
history, no layout edits beyond the per-button size).

The icons are Lucide-style stroke SVGs embedded in this module (no external
files), rendered through a small ``QIconEngine`` that rasterizes each SVG at
the device-pixel resolution Qt asks for, so they stay sharp on HiDPI
displays.  Tooltips and accessible names are set through the passed-in ``t``
translation function and therefore follow the i18n language flow.
"""

from __future__ import annotations

from PySide6.QtCore import QByteArray, QRectF, QSize, Qt
from PySide6.QtGui import QIcon, QIconEngine, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QPushButton

# ---------------------------------------------------------------------------
# Colors (dark timeline palette, matching ui/views/preview_panel.py)
# ---------------------------------------------------------------------------

STROKE_NORMAL = "#dce8f6"
STROKE_ACTIVE = "#ffffff"
STROKE_SELECTED = "#dce8f6"
STROKE_DISABLED = "#5b6f88"

# Accent used by the app for active/checked/selected states.
ACCENT = "#6ee7d6"
# Danger red used for the delete button hover/focus/pressed states.
DANGER = "#ff6b6b"

# ---------------------------------------------------------------------------
# Icon geometry
# ---------------------------------------------------------------------------

BUTTON_SIZE = 32
ICON_SIZE = 18

# ---------------------------------------------------------------------------
# Lucide-style stroke SVGs (24x24 viewBox, stroke width 2, round caps/joins).
# `{color}` is the stroke color injected at render time.
# ---------------------------------------------------------------------------


def _svg(body: str) -> str:
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" '
        'fill="none" stroke="{color}" stroke-width="2" '
        'stroke-linecap="round" stroke-linejoin="round">'
        + body
        + "</svg>"
    )


ICON_PATHS = {
    # Undo: rounded arrow returning to the start (lucide "undo-2").
    "undo": _svg('<path d="M9 14 4 9l5-5"/><path d="M4 9h10.5a5.5 5.5 0 0 1 5.5 5.5v0a5.5 5.5 0 0 1-5.5 5.5H11"/>'),
    # Redo: rounded arrow rejoining the end (lucide "redo-2").
    "redo": _svg('<path d="m15 14 5-5-5-5"/><path d="M20 9H9.5A5.5 5.5 0 0 0 4 14.5v0A5.5 5.5 0 0 0 9.5 20H13"/>'),
    # History: clock with counter-clockwise arrow (lucide "history").
    "history": _svg(
        '<path d="M3 12a9 9 0 1 0 9-9 9.75 9.75 0 0 0-6.74 2.74L3 8"/>'
        '<path d="M3 3v5h5"/><path d="M12 7v5l4 2"/>'
    ),
    # Split: scissors (lucide "scissors").
    "split": _svg(
        '<circle cx="6" cy="6" r="3"/><path d="M8.12 8.12 12 12"/>'
        '<path d="M20 4 8.12 15.88"/><circle cx="6" cy="18" r="3"/>'
        '<path d="M14.8 14.8 20 20"/>'
    ),
    # Merge: two sources converging into a single stem (lucide "merge").
    "merge": _svg(
        '<path d="m8 6 4-4 4 4"/><path d="M12 2v10.3a4 4 0 0 1-1.172 2.872L4 22"/>'
        '<path d="m20 22-5-5"/>'
    ),
    # Ripple move: vertical split bar pushing a clip right.
    "ripple": _svg(
        '<path d="M4 5v14"/><path d="M8 12h8"/><path d="m12 8 4 4-4 4"/>'
        '<path d="M20 5v14"/>'
    ),
    # Delete: trash can with two inner lines (lucide "trash-2").
    "delete": _svg(
        '<path d="M3 6h18"/><path d="M19 6v14c0 1-1 2-2 2H7c-1 0-2-1-2-2V6"/>'
        '<path d="M8 6V4c0-1 1-2 2-2h4c1 0 2 1 2 2v2"/>'
        '<path d="M10 11v6"/><path d="M14 11v6"/>'
    ),
    # Layers: stacked panes (lucide "layers").
    "layers": _svg(
        '<path d="m12.83 2.18a2 2 0 0 0-1.66 0L2.6 6.08a1 1 0 0 0 0 1.83l8.58 3.91a2 2 0 0 0 1.66 0l8.58-3.9a1 1 0 0 0 0-1.83Z"/>'
        '<path d="m22 17.65-9.17 4.16a2 2 0 0 1-1.66 0L2 17.65"/>'
        '<path d="m22 12.65-9.17 4.16a2 2 0 0 1-1.66 0L2 12.65"/>'
    ),
    # Add layer: layers with a small plus in the front pane.
    "add_layer": _svg(
        '<path d="m12.83 2.18a2 2 0 0 0-1.66 0L2.6 6.08a1 1 0 0 0 0 1.83l8.58 3.91a2 2 0 0 0 1.66 0l8.58-3.9a1 1 0 0 0 0-1.83Z"/>'
        '<path d="m22 12.65-9.17 4.16a2 2 0 0 1-1.66 0L2 12.65"/>'
        '<path d="M12 9.5v4"/><path d="M10 11.5h4"/>'
    ),
    # Zoom out: magnifier with a minus (lucide "zoom-out").
    "zoom_out": _svg(
        '<circle cx="11" cy="11" r="8"/><path d="m21 21-4.35-4.35"/>'
        '<path d="M8 11h6"/>'
    ),
    # Zoom in: magnifier with a plus (lucide "zoom-in").
    "zoom_in": _svg(
        '<circle cx="11" cy="11" r="8"/><path d="m21 21-4.35-4.35"/>'
        '<path d="M11 8v6"/><path d="M8 11h6"/>'
    ),
    # Fit / reset zoom: four outward corner brackets (lucide "maximize").
    "zoom_reset": _svg(
        '<path d="M8 3H5a2 2 0 0 0-2 2v3"/><path d="M21 8V5a2 2 0 0 0-2-2h-3"/>'
        '<path d="M3 16v3a2 2 0 0 0 2 2h3"/><path d="M16 21h3a2 2 0 0 0 2-2v-3"/>'
    ),
}

# ---------------------------------------------------------------------------
# Per-button configuration
# ---------------------------------------------------------------------------

_BUTTON_TOOLTIPS = {
    "timeline_undo_btn": "Undo last timeline edit (Ctrl+Z)",
    "timeline_redo_btn": "Redo last timeline edit (Ctrl+Y)",
    "timeline_history_btn": "Edit history",
    "timeline_split_btn": "Split the selected segment",
    "timeline_merge_btn": "Merge selected subtitle with the next cue",
    "timeline_delete_btn": "Delete the selected timeline segment",
    "timeline_ripple_btn": "Ripple Move: automatically push later V1/A1 clips right when moving into them",
    "timeline_layers_btn": "Show or hide layers on the timeline only",
    "add_layer_btn": "Add a new layer",
    "timeline_zoom_out_btn": "Zoom Out Timeline",
    "timeline_zoom_in_btn": "Zoom In Timeline",
    "timeline_zoom_reset_btn": "Fit Timeline to Window / Toggle 100%",
}

_BUTTON_ACCESSIBLE = {
    "timeline_undo_btn": "Undo last timeline edit",
    "timeline_redo_btn": "Redo last timeline edit",
    "timeline_history_btn": "Open edit history",
    "timeline_split_btn": "Split the selected segment",
    "timeline_merge_btn": "Merge selected subtitle with the next cue",
    "timeline_delete_btn": "Delete the selected timeline segment",
    "timeline_ripple_btn": "Toggle ripple move for V1/A1 clips",
    "timeline_layers_btn": "Show or hide layers on the timeline only",
    "add_layer_btn": "Add a new layer",
    "timeline_zoom_out_btn": "Zoom out the timeline",
    "timeline_zoom_in_btn": "Zoom in the timeline",
    "timeline_zoom_reset_btn": "Fit the timeline to the window or reset to 100%",
}

_BUTTON_ICONS = {
    "timeline_undo_btn": "undo",
    "timeline_redo_btn": "redo",
    "timeline_history_btn": "history",
    "timeline_split_btn": "split",
    "timeline_merge_btn": "merge",
    "timeline_delete_btn": "delete",
    "timeline_ripple_btn": "ripple",
    "timeline_layers_btn": "layers",
    "add_layer_btn": "add_layer",
    "timeline_zoom_out_btn": "zoom_out",
    "timeline_zoom_in_btn": "zoom_in",
    "timeline_zoom_reset_btn": "zoom_reset",
}

# Buttons that must keep their QMenu (setMenu) intact.
_MENU_BUTTONS = {"timeline_layers_btn", "add_layer_btn"}

# Buttons whose hover/pressed state should use the danger red treatment.
_DANGER_BUTTONS = {"timeline_delete_btn"}

# ---------------------------------------------------------------------------
# Stylesheets
# ---------------------------------------------------------------------------

# Shared icon-button style. Not anchored by object name on purpose: it is
# applied per-button, so it never leaks to unrelated widgets.
_BASE_QSS = """
QPushButton {
    background: #213248;
    color: %(normal)s;
    border: 1px solid #304b69;
    border-radius: 6px;
    padding: 0;
}
QPushButton:hover {
    background: #2d4665;
    border-color: #4575a8;
}
QPushButton:pressed {
    background: #182a3d;
    border-color: %(accent)s;
}
QPushButton:checked {
    background: #134e4a;
    color: #99f6e4;
    border-color: %(accent)s;
}
QPushButton:checked:hover {
    background: #115e59;
    border-color: %(accent)s;
}
QPushButton:focus {
    border-color: %(accent)s;
}
QPushButton:disabled {
    background: #182636;
    color: %(disabled)s;
    border-color: #29405d;
}
""" % {
    "normal": STROKE_NORMAL,
    "accent": ACCENT,
    "disabled": STROKE_DISABLED,
}

_DANGER_QSS = """
QPushButton {
    background: #213248;
    color: %(normal)s;
    border: 1px solid #304b69;
    border-radius: 6px;
    padding: 0;
}
QPushButton:hover {
    background: #5d2231;
    border-color: %(danger)s;
    color: #ffb3b3;
}
QPushButton:pressed {
    background: #431827;
    border-color: #ff8a8a;
    color: #ffd0d0;
}
QPushButton:focus {
    border-color: %(danger)s;
}
QPushButton:disabled {
    background: #182636;
    color: %(disabled)s;
    border-color: #29405d;
}
""" % {
    "normal": STROKE_NORMAL,
    "danger": DANGER,
    "disabled": STROKE_DISABLED,
}


# ---------------------------------------------------------------------------
# QIcon engine
# ---------------------------------------------------------------------------


class _LucideIconEngine(QIconEngine):
    """QIconEngine that rasterizes an embedded stroke SVG on demand."""

    def __init__(self, svg_template: str, colors: dict):
        super().__init__()
        self._template = svg_template
        self._colors = dict(colors)

    def clone(self) -> "_LucideIconEngine":
        return _LucideIconEngine(self._template, self._colors)

    def _color_for(self, mode: QIcon.Mode) -> str:
        return self._colors.get(mode, self._colors.get(QIcon.Mode.Normal, STROKE_NORMAL))

    def _render(self, width: int, height: int, mode: QIcon.Mode) -> QPixmap:
        width = max(1, width)
        height = max(1, height)
        svg = self._template.format(color=self._color_for(mode))
        renderer = QSvgRenderer(QByteArray(svg.encode("utf-8")))
        pixmap = QPixmap(width, height)
        pixmap.fill(Qt.transparent)
        painter = QPainter(pixmap)
        try:
            renderer.render(painter, QRectF(0, 0, width, height))
        finally:
            painter.end()
        return pixmap

    def pixmap(self, size: QSize, mode: QIcon.Mode, state: QIcon.State) -> QPixmap:
        return self._render(size.width(), size.height(), mode)

    def paint(self, painter: QPainter, rect: QRectF, mode: QIcon.Mode, state: QIcon.State) -> None:
        # Render at the device pixel ratio so icons stay crisp on HiDPI.
        try:
            dpr = painter.device().devicePixelRatio() if painter.device() else 1.0
        except Exception:
            dpr = 1.0
        if dpr <= 0:
            dpr = 1.0
        width = max(1, round(rect.width() * dpr))
        height = max(1, round(rect.height() * dpr))
        pixmap = self._render(width, height, mode)
        pixmap.setDevicePixelRatio(dpr)
        painter.drawPixmap(rect, pixmap)


_ICON_COLORS = {
    QIcon.Mode.Normal: STROKE_NORMAL,
    QIcon.Mode.Active: STROKE_ACTIVE,
    QIcon.Mode.Selected: STROKE_SELECTED,
    QIcon.Mode.Disabled: STROKE_DISABLED,
}


def make_icon(icon_key: str, colors: dict | None = None) -> QIcon:
    """Build a QIcon for ``icon_key`` with the given per-mode stroke colors."""
    template = ICON_PATHS[icon_key]
    effective = dict(_ICON_COLORS)
    if colors:
        effective.update(colors)
    return QIcon(_LucideIconEngine(template, effective))


# ---------------------------------------------------------------------------
# Public helper
# ---------------------------------------------------------------------------


def apply_timeline_toolbar_icons(gui, t) -> None:
    """Apply icons, size, hover/focus/disabled styling, and bilingual
    tooltips/accessible names to the ten timeline toolbar buttons.

    Call this after the toolbar has been created (buttons already connected
    to their actions).  Only the ten buttons listed in ``_BUTTON_ICONS`` are
    touched: menus (``timeline_layers_btn``, ``add_layer_btn``), the inline
    separators, and the zoom "%" label are left exactly as they are.
    No behavior is changed and no undo history is pushed.

    Args:
        gui: The main window / GUI container holding the buttons.
        t: The i18n ``t`` translation function (``i18n.t``), used so tooltips
            and accessible names follow the current UI language.
    """
    for button_name, icon_key in _BUTTON_ICONS.items():
        button = getattr(gui, button_name, None)
        if not isinstance(button, QPushButton):
            continue

        # Icon: 18px logical, rasterized per device pixel ratio by the engine.
        button.setText("")
        button.setFixedSize(BUTTON_SIZE, BUTTON_SIZE)
        button.setIconSize(QSize(ICON_SIZE, ICON_SIZE))
        button.setIcon(make_icon(icon_key))

        # Tooltips and accessible names follow the i18n language flow.  Only
        # shortcuts that actually exist are shown (undo Ctrl+Z, redo Ctrl+Y).
        tooltip_source = _BUTTON_TOOLTIPS[button_name]
        accessible_source = _BUTTON_ACCESSIBLE[button_name]
        button.setToolTip(t(tooltip_source))
        button.setAccessibleName(t(accessible_source))

        qss = _DANGER_QSS if button_name in _DANGER_BUTTONS else _BASE_QSS
        if button_name in _MENU_BUTTONS:
            qss += "\nQPushButton::menu-indicator { image: none; width: 0px; height: 0px; }"
        button.setStyleSheet(qss)
