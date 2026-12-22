"""Crisp Lucide-style SVG icons and functional color groups for workflow tabs."""
from __future__ import annotations

from PySide6.QtCore import QByteArray, QRectF, QSize, Qt
from PySide6.QtGui import QIcon, QIconEngine, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer


def _svg(body: str) -> str:
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" '
        'fill="none" stroke="{color}" stroke-width="2" '
        'stroke-linecap="round" stroke-linejoin="round">'
        + body
        + "</svg>"
    )


TAB_META: dict[str, tuple[str, str, str]] = {
    # page_key: (group, active_color, svg_template)
    "media": ("media", "#60a5fa", _svg('<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M7 4v16M17 4v16M3 12h18"/>')),
    "audio": ("media", "#60a5fa", _svg('<path d="M11 5 6 9H2v6h4l5 4V5z"/><path d="M15.5 8.5a5 5 0 0 1 0 7"/>')),
    "layout": ("media", "#60a5fa", _svg('<rect x="3" y="3" width="7" height="7" rx="1"/><rect x="14" y="3" width="7" height="7" rx="1"/><rect x="3" y="14" width="7" height="7" rx="1"/><rect x="14" y="14" width="7" height="7" rx="1"/>')),
    "sequence": ("media", "#60a5fa", _svg('<rect x="3" y="7" width="18" height="14" rx="2"/><path d="M3 11h18M7 7l3-4M14 7l3-4"/>')),
    "language": ("localize", "#4ed0b3", _svg('<circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3a14 14 0 0 1 0 18M12 3a14 14 0 0 0 0 18"/>')),
    "characters": ("localize", "#4ed0b3", _svg('<circle cx="9" cy="8" r="3"/><path d="M3 19a6 6 0 0 1 12 0"/><path d="M16 11a3 3 0 1 0-1-5.8M18 19a5 5 0 0 0-2-4"/>')),
    "voice": ("localize", "#4ed0b3", _svg('<rect x="9" y="3" width="6" height="11" rx="3"/><path d="M5 10a7 7 0 0 0 14 0M12 17v4M9 21h6"/>')),
    "style": ("style", "#a78bfa", _svg('<path d="M4 7V4h16v3M9 20h6M12 4v16"/>')),
    "summary": ("review", "#fbbf24", _svg('<path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><path d="M14 2v6h6M8 13h8M8 17h6"/>')),
    "review": ("review", "#fbbf24", _svg('<circle cx="12" cy="12" r="9"/><path d="m9 12 2 2 4-4"/>')),
    "advanced": ("system", "#94a3b8", _svg('<path d="M4 21v-7M4 10V3M12 21v-9M12 8V3M20 21v-5M20 12V3M1 14h6M9 8h6M17 16h6"/>')),
    "help": ("system", "#94a3b8", _svg('<circle cx="12" cy="12" r="9"/><path d="M9.1 9a3 3 0 0 1 5.8 1c0 2-3 2-3 4M12 17h.01"/>')),
}

_NORMAL_STROKE = "#8fa3bd"
_DISABLED_STROKE = "#4b5c73"


class _SvgIconEngine(QIconEngine):
    def __init__(self, svg_template: str, active_color: str):
        super().__init__()
        self._template = svg_template
        self._active_color = active_color

    def _color(self, mode: QIcon.Mode, state: QIcon.State) -> str:
        if mode == QIcon.Disabled:
            return _DISABLED_STROKE
        if state == QIcon.On:
            return self._active_color
        return _NORMAL_STROKE

    def paint(self, painter: QPainter, rect, mode: QIcon.Mode, state: QIcon.State) -> None:
        svg = self._template.format(color=self._color(mode, state)).encode("utf-8")
        renderer = QSvgRenderer(QByteArray(svg))
        renderer.render(painter, QRectF(rect))

    def pixmap(self, size: QSize, mode: QIcon.Mode, state: QIcon.State) -> QPixmap:
        pm = QPixmap(size)
        pm.fill(Qt.transparent)
        painter = QPainter(pm)
        self.paint(painter, pm.rect(), mode, state)
        painter.end()
        return pm

    def clone(self) -> QIconEngine:
        return _SvgIconEngine(self._template, self._active_color)


def apply_workflow_tab_icons(buttons: dict) -> None:
    """Attach crisp Lucide SVG icons and functional group tags to workflow tab buttons."""
    for page_key, btn in (buttons or {}).items():
        meta = TAB_META.get(page_key)
        if meta is None or btn is None:
            continue
        group, active_color, svg_template = meta
        btn.setProperty("tab_group", group)
        btn.setIcon(QIcon(_SvgIconEngine(svg_template, active_color)))
        btn.setIconSize(QSize(14, 14))


_ACTION_ICONS: dict[str, tuple[str, str]] = {
    "shortcuts": ("#60a5fa", _svg('<rect x="2" y="5" width="20" height="14" rx="2"/><path d="M6 9h.01M10 9h.01M14 9h.01M18 9h.01M7 13h10"/>')),
    "dictionary": ("#4ed0b3", _svg('<path d="M4 19.5A2.5 2.5 0 0 1 6.5 17H20"/><path d="M6.5 2H20v20H6.5A2.5 2.5 0 0 1 4 19.5v-15A2.5 2.5 0 0 1 6.5 2z"/>')),
    "doctor": ("#5eead4", _svg('<path d="M22 12h-4l-3 9L9 3l-3 9H2"/>')),
    "cache": ("#fbbf24", _svg('<path d="M3 6h18M8 6V4h8v2M19 6l-1 14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2L5 6"/>')),
}


def make_action_icon(name: str, size: int = 14) -> QIcon:
    """Build a small crisp Lucide SVG icon for utility buttons."""
    meta = _ACTION_ICONS.get(name)
    if meta is None:
        return QIcon()
    color, svg_template = meta
    return QIcon(_SvgIconEngine(svg_template, color))


class _DualSvgIconEngine(QIconEngine):
    def __init__(self, off_svg: str, on_svg: str, off_color: str, on_color: str):
        super().__init__()
        self._off_svg = off_svg
        self._on_svg = on_svg
        self._off_color = off_color
        self._on_color = on_color

    def paint(self, painter: QPainter, rect, mode: QIcon.Mode, state: QIcon.State) -> None:
        if state == QIcon.On:
            tpl, color = self._on_svg, (self._on_color if mode != QIcon.Disabled else _DISABLED_STROKE)
        else:
            tpl, color = self._off_svg, (self._off_color if mode != QIcon.Disabled else _DISABLED_STROKE)
        renderer = QSvgRenderer(QByteArray(tpl.format(color=color).encode("utf-8")))
        renderer.render(painter, QRectF(rect))

    def pixmap(self, size: QSize, mode: QIcon.Mode, state: QIcon.State) -> QPixmap:
        pm = QPixmap(size)
        pm.fill(Qt.transparent)
        painter = QPainter(pm)
        self.paint(painter, pm.rect(), mode, state)
        painter.end()
        return pm

    def clone(self) -> QIconEngine:
        return _DualSvgIconEngine(self._off_svg, self._on_svg, self._off_color, self._on_color)


def make_lock_toggle_icon() -> QIcon:
    """Return a QIcon that switches automatically between unlocked and locked padlock."""
    unlocked = _svg('<rect x="5" y="11" width="14" height="10" rx="2"/><path d="M8 11V7a4 4 0 0 1 7.5-1.9"/>')
    locked = _svg('<rect x="5" y="11" width="14" height="10" rx="2"/><path d="M8 11V7a4 4 0 0 1 8 0v4"/>')
    return QIcon(_DualSvgIconEngine(unlocked, locked, "#9fb3ca", "#fbbf24"))
