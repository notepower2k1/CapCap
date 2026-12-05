"""Balanced action choices for the series-memory prerequisite popup."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QDialog, QFrame, QGridLayout, QHBoxLayout, QLabel,
                               QPushButton, QSizePolicy, QVBoxLayout)


class SeriesActionDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._buttons, self._clicked, self._escape = [], None, None
        self._roles = {}
        self.setSizeGripEnabled(True)
        self.setStyleSheet("QDialog { background: #101826; color: #e6eef9; }")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(24, 22, 24, 20)
        outer.setSpacing(20)
        self.description = QLabel()
        self.description.setTextFormat(Qt.PlainText)
        self.description.setWordWrap(True)
        outer.addWidget(self.description)
        self.action_grid = QGridLayout()
        self.action_grid.setSpacing(12)
        self.action_grid.setColumnStretch(0, 1)
        self.action_grid.setColumnStretch(1, 1)
        outer.addLayout(self.action_grid)
        divider = QFrame()
        divider.setFrameShape(QFrame.HLine)
        divider.setStyleSheet("color: #30465f;")
        outer.addWidget(divider)
        self.footer = QHBoxLayout()
        self.footer.addStretch()
        outer.addLayout(self.footer)

    def setText(self, text):
        self.description.setText(text)

    def addButton(self, text, role):
        button = QPushButton(text, self)
        button.setAutoDefault(False)
        button.setMinimumHeight(42)
        button.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        button.clicked.connect(lambda: self.choose(button))
        self._buttons.append(button)
        self._roles[button] = role
        return button

    def buttons(self):
        return list(self._buttons)

    def setDefaultButton(self, button):
        button.setDefault(True)

    def setEscapeButton(self, button):
        self._escape = button

    def escapeButton(self):
        return self._escape

    def clickedButton(self):
        return self._clicked

    def choose(self, button):
        self._clicked = button
        self.done(QDialog.Rejected if button is self._escape else QDialog.Accepted)

    def exec(self):
        actions = [button for button in self._buttons if button is not self._escape]
        for index, button in enumerate(actions):
            button.ensurePolished()
            # An odd final choice spans both columns instead of leaving a hole.
            span = 2 if index == len(actions) - 1 and len(actions) % 2 else 1
            self.action_grid.addWidget(button, index // 2, index % 2, 1, span)
        if self._escape:
            self._escape.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Preferred)
            self.footer.addWidget(self._escape)
        longest = max((button.fontMetrics().horizontalAdvance(button.text()) + 48 for button in actions), default=240)
        width = min(max(620, 2 * longest + 60), self.screen().availableGeometry().width() - 60)
        self.setMinimumWidth(width)
        self.resize(width, self.sizeHint().height())
        return super().exec()
