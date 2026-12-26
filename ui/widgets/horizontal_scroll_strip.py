from PySide6.QtCore import QEvent, QSize, Qt
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

_SCROLLBAR_STYLE = """
QScrollArea#horizontalScrollStrip,
QWidget#horizontalScrollStripViewport,
QWidget#horizontalScrollStripContent {
    background: transparent;
    border: none;
}
QScrollArea#horizontalScrollStrip QScrollBar:horizontal {
    background: transparent;
    height: 6px;
    margin: 2px 0 0 0;
}
QScrollArea#horizontalScrollStrip QScrollBar::handle:horizontal {
    background: #2f4d6d;
    border-radius: 3px;
    min-width: 24px;
}
QScrollArea#horizontalScrollStrip QScrollBar::handle:horizontal:hover {
    background: #4ecdc4;
}
QScrollArea#horizontalScrollStrip QScrollBar::add-line:horizontal,
QScrollArea#horizontalScrollStrip QScrollBar::sub-line:horizontal,
QScrollArea#horizontalScrollStrip QScrollBar::add-page:horizontal,
QScrollArea#horizontalScrollStrip QScrollBar::sub-page:horizontal {
    background: transparent;
    border: none;
    width: 0px;
}
"""


class HorizontalScrollStrip(QScrollArea):
    """Frameless horizontal scroll container for compact toolbar/button strips."""

    def __init__(
        self,
        parent=None,
        *,
        orientation: str = "horizontal",
        align_right: bool = False,
        spacing: int = 6,
        margins=(0, 0, 0, 0),
        min_viewport_width: int = 80,
    ):
        self._content = None
        self._syncing_height = False
        self._target_height = 0
        self._orientation = orientation
        self._min_viewport_width = max(1, int(min_viewport_width))
        super().__init__(parent)

        self.setObjectName("horizontalScrollStrip")
        self.setFrameShape(QFrame.NoFrame)
        self.setWidgetResizable(True)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        self.setStyleSheet(_SCROLLBAR_STYLE)
        self.viewport().setObjectName("horizontalScrollStripViewport")
        self.viewport().setAutoFillBackground(False)

        self._content = QWidget()
        self._content.setObjectName("horizontalScrollStripContent")
        if orientation == "vertical":
            layout = QVBoxLayout(self._content)
        else:
            layout = QHBoxLayout(self._content)
        layout.setContentsMargins(*margins)
        layout.setSpacing(spacing)
        if align_right and orientation == "horizontal":
            layout.addStretch(1)

        self.content_layout = layout
        self.setWidget(self._content)
        self._content.installEventFilter(self)
        self.horizontalScrollBar().rangeChanged.connect(self._on_scrollbar_range_changed)
        self.sync_height()

    @property
    def content_widget(self) -> QWidget:
        return self._content

    def addWidget(self, widget, stretch: int = 0, alignment=Qt.Alignment()):
        return self.content_layout.addWidget(widget, stretch, alignment)

    def addLayout(self, layout, stretch: int = 0):
        return self.content_layout.addLayout(layout, stretch)

    def addStretch(self, stretch: int = 0):
        return self.content_layout.addStretch(stretch)

    def _on_scrollbar_range_changed(self, _minimum: int, _maximum: int):
        self.sync_height()

    def sync_height(self):
        if self._syncing_height:
            return
        self._syncing_height = True
        try:
            self.content_layout.activate()
            content_h = max(
                1,
                self._content.sizeHint().height(),
                self.content_layout.minimumSize().height(),
            )
            sb = self.horizontalScrollBar()
            vp_w = self.viewport().width()
            min_content_w = max(
                self._content.minimumSizeHint().width(),
                self.content_layout.minimumSize().width(),
            )
            needs_scrollbar = sb.maximum() > 0 or (vp_w > 0 and min_content_w > vp_w)
            target_h = content_h + (8 if needs_scrollbar else 0)
            if target_h != self._target_height:
                self._target_height = target_h
                self.setFixedHeight(target_h)
                self.updateGeometry()
        finally:
            self._syncing_height = False

    def eventFilter(self, obj, event):
        content = getattr(self, "_content", None)
        if content is not None and obj is content and event.type() in (
            QEvent.LayoutRequest,
            QEvent.Resize,
        ):
            self.sync_height()
        return super().eventFilter(obj, event)

    def showEvent(self, event):
        super().showEvent(event)
        self.sync_height()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.sync_height()

    def sizeHint(self) -> QSize:
        h = self._target_height or max(1, self._content.sizeHint().height())
        return QSize(max(1, self._content.sizeHint().width()), h)

    def minimumSizeHint(self) -> QSize:
        h = self._target_height or max(1, self._content.minimumSizeHint().height())
        min_w = max(1, self._content.minimumSizeHint().width())
        return QSize(min(self._min_viewport_width, min_w), h)

    def wheelEvent(self, event):
        sb = self.horizontalScrollBar()
        if sb.maximum() > 0:
            delta = event.angleDelta().x() or event.angleDelta().y()
            if delta != 0:
                sb.setValue(sb.value() - delta)
                event.accept()
                return
        super().wheelEvent(event)
