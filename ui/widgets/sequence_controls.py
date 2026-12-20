"""Sequence strip and source controls, independent from timeline tracks."""
from pathlib import Path

from PySide6.QtCore import Qt, Signal, QMimeData
from PySide6.QtGui import QDrag, QImageReader, QPixmap
from PySide6.QtWidgets import (
    QApplication, QComboBox, QDoubleSpinBox, QFormLayout, QHBoxLayout, QLabel,
    QPushButton, QSizePolicy, QVBoxLayout, QWidget,
)
from app.video_sequence import OPENING
from i18n import t

NAMES = dict(cover="Cover image", trailer="Trailer", intro="Intro", main="Main video", outro="Outro")
MIME = "application/x-capcap-opening-part"


class _PartButton(QPushButton):
    moved = Signal(str, str)

    def __init__(self, role):
        super().__init__(t(NAMES[role]))
        self.role = role
        self.setCheckable(True)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.setMinimumHeight(30)
        self.setAcceptDrops(role in OPENING)
        self.setToolTip(t("Drag to reorder opening clips") if role in OPENING else self.text())
        self.origin = None

    def mousePressEvent(self, event):
        self.origin = event.position().toPoint()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if (self.role in OPENING and self.origin is not None and event.buttons() & Qt.LeftButton
                and (event.position().toPoint() - self.origin).manhattanLength() >= QApplication.startDragDistance()):
            self.origin = None
            self.setDown(False)
            drag = QDrag(self)
            mime = QMimeData()
            mime.setData(MIME, self.role.encode())
            drag.setMimeData(mime)
            drag.setPixmap(self.grab())
            drag.exec(Qt.MoveAction)
            return
        super().mouseMoveEvent(event)

    def dragEnterEvent(self, event):
        if isinstance(event.source(), _PartButton) and event.mimeData().hasFormat(MIME):
            event.acceptProposedAction()

    def dropEvent(self, event):
        source = event.source()
        if isinstance(source, _PartButton) and source.role in OPENING and source.role != self.role:
            event.acceptProposedAction()
            self.moved.emit(source.role, self.role)


class SequenceStrip(QWidget):
    selected = Signal(str, bool)
    moved = Signal(str, str)

    def __init__(self):
        super().__init__()
        self.row = QHBoxLayout(self)
        self.row.setContentsMargins(0, 0, 0, 0)
        self.row.setSpacing(3)
        self.setStyleSheet("""
            QPushButton { padding: 3px 1px; font-size: 12px; border-radius: 5px; }
            QPushButton:checked { background: #164857; color: #87f8e3; border: 1px solid #38b8ad; }
        """)
        self.buttons = {}
        self.joins = {}
        for name in NAMES:
            button = _PartButton(name)
            button.clicked.connect(lambda _, k=name: self.selected.emit(k, False))
            button.moved.connect(self.moved)
            self.buttons[name] = button
            join = QPushButton("◇")
            join.setFixedSize(26, 30)
            join.setCheckable(True)
            join.clicked.connect(lambda _, k=name: self.selected.emit(k, True))
            self.joins[name] = join
            for control in (button, join):
                self.row.addWidget(control)
                control.hide()
        self.hide()

    def sync(self, parts, selected, boundary):
        for control in (*self.buttons.values(), *self.joins.values()):
            self.row.removeWidget(control)
            control.hide()
        for i, part in enumerate(parts):
            role = part["role"]
            button = self.buttons[role]
            button.setChecked(role == selected and not boundary)
            self.row.addWidget(button, 1)
            button.show()
            if i + 1 < len(parts):
                join = self.joins[role]
                join.setChecked(role == selected and boundary)
                join.setText("◆" if part.get("transition", {}).get("effect", "none") != "none" else "◇")
                join.setToolTip(t("Transition") + " · " + button.text() + " → " + t(NAMES[parts[i+1]["role"]]))
                self.row.addWidget(join)
                join.show()
        self.setVisible(len(parts) > 1)


class SourceEditor(QWidget):
    edited = Signal(dict)
    choose = Signal()
    capture = Signal()
    save_image = Signal()
    preview = Signal()

    def __init__(self):
        super().__init__()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.thumbnail = QLabel()
        self.thumbnail.setAlignment(Qt.AlignCenter)
        self.filename = QLabel()
        self.filename.setTextFormat(Qt.PlainText)
        self.filename.setWordWrap(True)
        layout.addWidget(self.thumbnail)
        layout.addWidget(self.filename)
        self.pick = QPushButton(t("Choose file"))
        self.pick.clicked.connect(self.choose.emit)
        layout.addWidget(self.pick)
        self.capture_button = QPushButton(t("Capture frame at playhead"))
        self.capture_button.clicked.connect(self.capture.emit)
        self.save_button = QPushButton(t("Save image as JPG / PNG"))
        self.save_button.clicked.connect(self.save_image.emit)
        layout.addWidget(self.capture_button)
        layout.addWidget(self.save_button)
        self.form = QFormLayout()
        layout.addLayout(self.form)
        self.fields = {}
        self.loading = False
        for name, label in (("start", "Start time"), ("end", "End time"),
                            ("duration", "Duration"), ("volume", "Volume")):
            box = QDoubleSpinBox()
            volume = name == "volume"
            box.setDecimals(0 if volume else 3)
            box.setRange(.05 if name == "duration" else 0, 300 if volume else 999999)
            box.setSuffix(" %" if volume else " s")
            box.setSingleStep(5 if volume else .1)
            box.setKeyboardTracking(False)
            if name == "end":
                box.setSpecialValueText(t("End of clip"))
            self.fields[name] = box
            self.form.addRow(t(label), box)
            box.valueChanged.connect(self._emit)
        self.scale = QComboBox()
        self.scale.addItem(t("Fit"), "fit")
        self.scale.addItem(t("Fill"), "fill")
        self.form.addRow(t("Canvas"), self.scale)
        self.scale.currentIndexChanged.connect(self._emit)
        self.warning = QLabel(t("End time must be after start time."))
        self.warning.setWordWrap(True)
        layout.addWidget(self.warning)
        self.play = QPushButton(t("Preview source-only clip"))
        self.play.clicked.connect(self.preview.emit)
        layout.addWidget(self.play)

    def set_value(self, role, value):
        self.loading = True
        path = Path(value.get("path", ""))
        valid = path.is_file()
        cover = role == "cover"
        self.image = cover or value.get("kind") == "image"
        self.filename.setText(path.name if valid else (t("Missing file") + " · " + path.name
                                                      if path.name else t("Choose file")))
        self.filename.setToolTip(str(path))
        self.thumbnail.clear()
        self.thumbnail.setVisible(self.image and valid)
        if self.image and valid:
            reader = QImageReader(str(path))
            reader.setAutoTransform(True)
            if reader.size().isValid():
                reader.setScaledSize(reader.size().scaled(280, 140, Qt.KeepAspectRatio))
            self.thumbnail.setPixmap(QPixmap.fromImage(reader.read()))
        self.save_button.setVisible(cover)
        self.save_button.setEnabled(valid)
        self.capture_button.setVisible(cover)
        self.play.setEnabled(valid)
        for name, box in self.fields.items():
            self.form.setRowVisible(box, (name == "duration") == self.image)
            box.setValue(float(value.get("volume", 1)) * 100 if name == "volume"
                         else float(value.get(name) or (3 if name == "duration" else 0)))
        self.scale.setCurrentIndex(int(value.get("scale") == "fill"))
        self.warning.hide()
        self.loading = False

    def _emit(self):
        if self.loading:
            return
        values = {name: box.value() for name, box in self.fields.items()}
        invalid = not self.image and 0 < values["end"] <= values["start"]
        self.warning.setVisible(invalid)
        if invalid:
            return
        if self.image:
            data = dict(duration=values["duration"])
        else:
            data = dict(start=values["start"], end=values["end"], volume=values["volume"] / 100)
        self.edited.emit(dict(data, scale=self.scale.currentData()))
