"""Shared transition controls for sequence boundaries, trailer and Recap."""
from PySide6.QtCore import Signal, QSignalBlocker
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDoubleSpinBox, QFormLayout, QHBoxLayout, QPushButton, QWidget,
)
from app.video_sequence import transition
from i18n import t


class TransitionEditor(QWidget):
    changed = Signal(dict)
    apply_all = Signal(dict)
    preview = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        form = QFormLayout(self)
        form.setContentsMargins(0, 0, 0, 0)
        form.setRowWrapPolicy(QFormLayout.WrapLongRows)
        self.effect = QComboBox()
        for key, label in (("none", "Straight cut"), ("fade", "Fade"), ("fadeblack", "Fade through black"),
                           ("fadewhite", "Fade through white"), ("dissolve", "Dissolve")):
            self.effect.addItem(t(label), key)
        self.duration = QDoubleSpinBox()
        self.duration.setRange(.05, 2.5)
        self.duration.setSingleStep(.1)
        self.duration.setSuffix(" s")
        self.duration.setKeyboardTracking(False)
        self.crossfade = QCheckBox(t("Audio crossfade"))
        form.addRow(t("Transition"), self.effect)
        form.addRow(t("Duration"), self.duration)
        form.addRow(self.crossfade)
        actions = QHBoxLayout()
        self.preview_button = QPushButton(t("Preview transition"))
        self.apply_button = QPushButton(t("Apply to all"))
        actions.addWidget(self.preview_button)
        actions.addWidget(self.apply_button)
        form.addRow(actions)
        self.preview_button.clicked.connect(self.preview.emit)
        self.apply_button.clicked.connect(lambda: self.apply_all.emit(self.value()))
        self.effect.currentIndexChanged.connect(self._edited)
        self.duration.valueChanged.connect(self._edited)
        self.crossfade.toggled.connect(self._edited)
        self.set_value({})

    def set_value(self, spec):
        data = transition(spec)
        with QSignalBlocker(self.effect), QSignalBlocker(self.duration), QSignalBlocker(self.crossfade):
            self.effect.setCurrentIndex(self.effect.findData(data["effect"]))
            self.duration.setValue(data["duration"])
            self.crossfade.setChecked(data["crossfade"])
        self._sync()

    def value(self):
        return dict(effect=self.effect.currentData(), duration=self.duration.value(),
                    crossfade=self.crossfade.isChecked())

    def _sync(self):
        enabled = self.effect.currentData() != "none"
        self.duration.setEnabled(enabled)
        self.crossfade.setEnabled(enabled)

    def _edited(self):
        self._sync()
        self.changed.emit(self.value())
