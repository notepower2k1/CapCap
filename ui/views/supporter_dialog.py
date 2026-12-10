"""Compact Supporter key UI. All remote operations run outside the GUI thread."""
from datetime import datetime
from PySide6.QtCore import Qt, Slot, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QDialog, QVBoxLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton, QMessageBox, QGroupBox, QFormLayout
from ui.help import bind_help, create_help_button
from ui.i18n import get_language


def text(en, vi):
    return vi if get_language() == "vi" else en


ERRORS = {
    "INVALID_KEY": ("Invalid Supporter key.", "Key Supporter không hợp lệ."),
    "KEY_ALREADY_ACTIVATED": ("This key has already been activated.", "Key này đã được kích hoạt."),
    "KEY_UNAVAILABLE": ("This key is suspended, revoked or expired.", "Key đã bị khóa, thu hồi hoặc hết hạn."),
    "INVALID_DEVICE_SESSION": ("Activation data is no longer valid. Contact the administrator for a replacement key.", "Dữ liệu kích hoạt không còn hợp lệ. Liên hệ admin để cấp key thay thế."),
    "DEVICE_MISMATCH": ("Activation belongs to another installation.", "Dữ liệu kích hoạt thuộc bản cài đặt khác."),
    "SECURE_STORAGE": ("Cannot access Windows-protected activation data.", "Không đọc hoặc lưu được dữ liệu kích hoạt được Windows bảo vệ."),
    "NETWORK": ("Cannot connect. Your saved activation has been kept; try again later.", "Không kết nối được. Kích hoạt đã lưu được giữ nguyên; hãy thử lại sau."),
    "INVALID_ENDPOINT": ("Activation belongs to another API origin.", "Dữ liệu kích hoạt thuộc địa chỉ API khác."),
}


class SupporterDialog(QDialog):
    def __init__(self, controller, parent=None):
        super().__init__(parent)
        self.controller = controller
        self.setWindowTitle("CapCap Supporter")
        self.setMinimumWidth(500)
        self.resize(580, 460)
        self.setStyleSheet("""
            QDialog {background:#0a101e; color:#cfe6ff;}
            QLabel {color:#cfe6ff;}
            QGroupBox {border:1px solid #29405d; border-radius:8px; margin-top:12px; padding:16px;}
            QGroupBox::title {subcontrol-origin:margin; left:12px; padding:0 5px; color:#8ad7ff;}
            QLineEdit {background:#101b2c; color:#e2f2ff; border:1px solid #34506f; border-radius:6px; padding:10px;}
            QPushButton {background:#22344d; color:#cfe6ff; border:1px solid #34506f; border-radius:6px; padding:8px 14px; min-height:22px;}
            QPushButton:hover {background:#29405d;}
            QPushButton:disabled {color:#65778c; background:#152034;}
            QPushButton#activateSupporter {background:#4ecdc4; color:#08131e; font-weight:600;}
        """)
        root = QVBoxLayout(self)
        root.setSpacing(14)
        bind_help(self, "supporter.dialog")
        heading_row = QHBoxLayout()
        heading = QLabel("CapCap Supporter")
        heading.setStyleSheet("font-size:20px; font-weight:700; color:#6ee7d6;")
        heading_row.addWidget(heading, 1)
        heading_row.addWidget(create_help_button(self, "supporter.dialog"))
        root.addLayout(heading_row)
        description = QLabel(text("Activate the key supplied by the administrator. Its duration starts on the first successful activation.",
                                  "Nhập key do admin cấp. Thời hạn bắt đầu từ lần kích hoạt thành công đầu tiên."))
        description.setWordWrap(True)
        root.addWidget(description)
        status_box = QGroupBox(text("Activation", "Kích hoạt"))
        form = QFormLayout(status_box)
        self.status_label = QLabel()
        self.expiry_label = QLabel()
        self.device_label = QLabel()
        self.device_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.key_hint = QLabel()
        for label in (self.status_label, self.expiry_label, self.device_label, self.key_hint):
            label.setTextFormat(Qt.PlainText)
            label.setWordWrap(True)
        form.addRow(text("Status", "Trạng thái"), self.status_label)
        form.addRow(text("Expires", "Hết hạn"), self.expiry_label)
        form.addRow(text("Message device ID", "Mã thiết bị nhận tin"), self.device_label)
        form.addRow("Key", self.key_hint)
        root.addWidget(status_box)
        from ui.views.notification_center import NotificationBell
        self.update_status = QLabel()
        self.update_status.setWordWrap(True)
        info_row=QHBoxLayout();info_row.addWidget(self.update_status,1);info_row.addWidget(NotificationBell(controller,self));root.addLayout(info_row)
        self.key_input = QLineEdit()
        self.key_input.setObjectName("supporterKeyInput")
        self.key_input.setPlaceholderText("CCSP-…")
        self.key_input.setEchoMode(QLineEdit.Password)
        self.key_input.setMaxLength(80)
        self.key_input.setAccessibleName(text("Supporter key", "Key Supporter"))
        root.addWidget(self.key_input)
        self.message = QLabel()
        self.message.setTextFormat(Qt.PlainText)
        self.message.setWordWrap(True)
        self.message.setStyleSheet("color:#ffb3bd;")
        root.addWidget(self.message)
        row = QHBoxLayout()
        self.activate_button = QPushButton(text("Activate key", "Kích hoạt key"))
        self.activate_button.setObjectName("activateSupporter")
        self.activate_button.clicked.connect(lambda: controller.run("activate", self.key_input.text()))
        self.key_input.returnPressed.connect(self.activate_button.click)
        self.refresh_button = QPushButton(text("Refresh", "Làm mới"))
        self.refresh_button.clicked.connect(lambda: controller.run("refresh"))
        self.forget_button = QPushButton(text("Remove key", "Gỡ key"))
        self.forget_button.clicked.connect(self._forget)
        for button in (self.activate_button, self.refresh_button, self.forget_button):
            row.addWidget(button)
        root.addLayout(row)
        note = QLabel(text("Each key activates one installation only. For a new computer or lost activation data, ask the administrator for a replacement. Removing a key does not restore its activation attempt.",
                           "Mỗi key chỉ kích hoạt một bản cài đặt. Khi đổi máy hoặc mất dữ liệu kích hoạt, liên hệ admin để cấp lại. Gỡ key không khôi phục lượt kích hoạt."))
        note.setWordWrap(True)
        note.setStyleSheet("color:#91a6bf; font-size:12px;")
        root.addWidget(note)
        footer = QHBoxLayout()
        website = QPushButton(text("Supporter website", "Trang Supporter"))
        website.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(controller.client.endpoint + ("/vi/account/" if get_language() == "vi" else "/account/"))))
        close = QPushButton(text("Close", "Đóng"))
        close.clicked.connect(self.close)
        footer.addWidget(website)
        from ui.views.support_report_dialog import SupportReportButton
        self.support_button = SupportReportButton(self, controller=controller, compact=True)
        footer.addWidget(self.support_button)
        footer.addStretch()
        footer.addWidget(close)
        root.addLayout(footer)
        controller.changed.connect(self.render)
        self.render(controller.status)

    @Slot(dict)
    def render(self, status):
        names = {
            "active": text("Active", "Đang hiệu lực"), "expired": text("Expired", "Đã hết hạn"),
            "suspended": text("Suspended", "Đã tạm khóa"), "revoked": text("Revoked", "Đã thu hồi"),
            "invalid": text("Invalid activation", "Kích hoạt không hợp lệ"),
            "storage_error": text("Cannot read activation", "Không đọc được kích hoạt"),
        }
        label = names.get(status.get("status"), text("Not activated", "Chưa kích hoạt"))
        if status.get("busy"):
            label = text("Connecting…", "Đang kết nối…")
        elif status.get("configured") and not status.get("verified"):
            label += text(" · Not verified online", " · Chưa xác minh online")
        self.status_label.setText(label)
        try:
            expiry = datetime.fromisoformat(status["expires_at"].replace("Z", "+00:00")).astimezone().strftime("%d/%m/%Y %H:%M")
        except (KeyError, ValueError, TypeError, AttributeError):
            expiry = "—"
        self.expiry_label.setText(expiry)
        self.device_label.setText(status.get("installation_id") or status.get("device_id") or "—")
        self.key_hint.setText(status.get("key_hint") or "—")
        error = status.get("error_code")
        from services.supporter_client import APP_VERSION
        info = text("Installed version: ", "Phiên bản đang dùng: ") + APP_VERSION
        if status.get("verified") and status.get("active") and "updates" in status.get("entitlements", []):
            info += text(" · No newer release.", " · Chưa có bản mới hơn.") if status.get("updates_checked") and not status.get("update") else ""
            if not status.get("updates_checked"):
                info += text(" · Update check unavailable. Refresh to retry.", " · Chưa kiểm tra được cập nhật. Nhấn Làm mới để thử lại.")
        self.update_status.setText(info)
        self.message.setText(text(*ERRORS.get(error, ("Service unavailable. Please try again.", "Dịch vụ chưa sẵn sàng. Vui lòng thử lại."))) if error else "")
        self.message.setVisible(bool(error))
        busy = status.get("busy", False)
        self.activate_button.setEnabled(not busy)
        self.refresh_button.setEnabled(not busy and bool(status.get("configured") or status.get("device_inbox_available")))
        self.forget_button.setEnabled(not busy and status.get("configured", False))
        self.key_input.setEnabled(not busy)
        if status.get("verified") and not error:
            self.key_input.clear()

    def _forget(self):
        answer = QMessageBox.question(self, text("Remove activation", "Gỡ kích hoạt"),
            text("Remove the saved activation from this installation? The used key cannot be activated again. A replacement must be issued by the administrator.",
                 "Gỡ kích hoạt đã lưu trên bản cài đặt này? Key đã dùng không thể kích hoạt lại. Bạn sẽ cần admin cấp key thay thế."),
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if answer == QMessageBox.Yes:
            self.controller.run("forget")
