"""Passive update notices; launcher, editor and key dialog share one result."""
from PySide6.QtCore import Qt, QUrl, Slot
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QDialog, QFrame, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton, QVBoxLayout
from ui.i18n import get_language
from services.supporter_client import APP_VERSION


def text(en, vi):
    return vi if get_language() == "vi" else en


def available_update(status):
    if status.get("verified") and status.get("active") and "updates" in status.get("entitlements", []):
        return status.get("update")
    return None


class UpdateDialog(QDialog):
    def __init__(self, update, parent=None):
        super().__init__(parent)
        self.setWindowTitle(text("CapCap update", "Cập nhật CapCap"))
        self.resize(600, 470)
        root = QVBoxLayout(self)
        heading = QLabel(text("New version: ", "Phiên bản mới: ") + update["version"])
        heading.setTextFormat(Qt.PlainText)
        heading.setStyleSheet("font-size:18px; font-weight:700; color:#4ecdc4;")
        root.addWidget(heading)
        channel = text("Early Access", "Bản trải nghiệm sớm") if update["channel"] == "early" else text("Public release", "Bản chính thức")
        root.addWidget(QLabel(text("Installed: ", "Đang dùng: ") + APP_VERSION + " · " + channel))
        notes = QPlainTextEdit()
        notes.setReadOnly(True)
        notes.setPlainText(update.get("notes") or text("No release notes provided.", "Chưa có nội dung thay đổi."))
        root.addWidget(notes, 1)
        row = QHBoxLayout()
        url = update.get("url", "")
        if url.startswith("https://github.com/notepower2k1/CapCap/releases/download/"):
            download = QPushButton(text("Download release", "Tải bản cập nhật"))
            download.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(url)))
            row.addWidget(download)
            root.addWidget(QLabel(text("Save your project before closing CapCap to install the update.",
                                      "Lưu dự án trước khi đóng CapCap để cài bản mới.")))
        else:
            note = QLabel(text("Contact the administrator for this Early Access installer.", "Liên hệ admin để nhận bản cài đặt trải nghiệm sớm này."))
            note.setWordWrap(True)
            root.addWidget(note)
        row.addStretch()
        close = QPushButton(text("Close", "Đóng"))
        close.clicked.connect(self.accept)
        row.addWidget(close)
        root.addLayout(row)


def show_update(controller, parent):
    update = available_update(controller.status)
    if update:
        dialog = UpdateDialog(update, parent)
        dialog.exec()
        dialog.deleteLater()


class SupporterUpdateNotice(QFrame):
    def __init__(self, controller, parent=None):
        super().__init__(parent)
        self.controller = controller
        self.dismissed = set()
        self.setObjectName("supporterUpdateNotice")
        self.setStyleSheet("QFrame#supporterUpdateNotice {background:#142638; border:1px solid #34506f; border-radius:8px;} QLabel {color:#6ee7d6;}")
        row = QHBoxLayout(self)
        self.label = QLabel()
        self.label.setTextFormat(Qt.PlainText)
        self.label.setWordWrap(True)
        self.details = QPushButton()
        self.details.clicked.connect(lambda: show_update(controller, self.window()))
        self.dismiss = QPushButton("×")
        self.dismiss.setFixedWidth(30)
        self.dismiss.setStyleSheet("padding:0;")
        self.dismiss.clicked.connect(self._dismiss)
        row.addWidget(self.label, 1)
        row.addWidget(self.details)
        row.addWidget(self.dismiss)
        controller.changed.connect(self.render)
        self.render(controller.status)

    def _dismiss(self):
        update = available_update(self.controller.status)
        if update:
            self.dismissed.add((update["version"], update["channel"]))
        self.hide()

    @Slot(dict)
    def render(self, status):
        update = available_update(status)
        self.setVisible(bool(update and (update["version"], update["channel"]) not in self.dismissed))
        if update:
            self.label.setText(text("A new CapCap version is available: ", "Có phiên bản CapCap mới: ") + update["version"])
        self.details.setText(text("View update", "Xem cập nhật"))
        self.dismiss.setToolTip(text("Hide this notice", "Ẩn thông báo này"))


class SupporterUpdateButton(QPushButton):
    def __init__(self, controller, parent=None):
        super().__init__(parent)
        self.controller = controller
        self.setObjectName("secondaryActionBtn")
        self.setMinimumHeight(32)
        self.clicked.connect(lambda: show_update(controller, self.window()))
        controller.changed.connect(self.render)
        self.render(controller.status)

    @Slot(dict)
    def render(self, status):
        update = available_update(status)
        self.setVisible(bool(update))
        self.setText(text("Update", "Cập nhật"))
        self.setToolTip(text("New version: ", "Phiên bản mới: ") + (update["version"] if update else ""))
