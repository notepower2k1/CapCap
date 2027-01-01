"""Compact Supporter key UI. All remote operations run outside the GUI thread."""
from datetime import datetime
from PySide6.QtCore import Qt, Slot, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton,
    QMessageBox, QGroupBox, QFormLayout, QScrollArea, QWidget, QFrame,
)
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


def benefits_text():
    if get_language() == "vi":
        return (
            "Quyền lợi Supporter\n"
            "• Trợ lý CapCap — hỏi cách dùng và tìm nhanh tính năng trong ứng dụng khi dịch vụ được bật.\n"
            "• Dịch phụ đề CapCap AI — mặc định 50.000 ký tự/tuần khi dịch vụ được bật; giới hạn hiện tại hiển thị trong Cài đặt dịch.\n"
            "• Quyền truy cập sớm (Early Access) — dùng thử bản mới trước khi phát hành công khai.\n"
            "• Hỗ trợ ưu tiên — yêu cầu hỗ trợ được ưu tiên xem xét.\n"
            "• Bình chọn tính năng — bình chọn tính năng CapCap làm tiếp theo.\n"
            "• Thông báo — thông báo phát hành và thông báo chung."
        )
    return (
        "Supporter benefits\n"
        "• CapCap Assistant — ask how to use and quickly find features in the app when the service is enabled.\n"
        "• CapCap AI subtitle translation — default 50,000 characters/week when the service is enabled; the current limit is shown in Translation Settings.\n"
        "• Early Access — try new builds before public release.\n"
        "• Priority support — support requests are prioritized.\n"
        "• Feature voting — vote on upcoming CapCap features.\n"
        "• Notifications — release updates and announcements."
    )


_ACTIVE_SUPPORTER_DIALOG = None


def _live_active_dialog():
    global _ACTIVE_SUPPORTER_DIALOG
    dialog = _ACTIVE_SUPPORTER_DIALOG
    if dialog is None:
        return None
    try:
        dialog.objectName()
    except RuntimeError:
        _ACTIVE_SUPPORTER_DIALOG = None
        return None
    return dialog


def show_supporter_dialog(controller, parent=None, *, assistant=False):
    """Show one shared, non-modal Supporter dialog (including the Assistant gate)."""
    global _ACTIVE_SUPPORTER_DIALOG
    existing = _live_active_dialog()
    if existing is not None and getattr(existing, "controller", None) is controller:
        was_visible = existing.isVisible()
        existing.set_assistant_mode(assistant)
        if not was_visible:
            existing.prepare_for_reopen()
        existing.show()
        existing.raise_()
        existing.activateWindow()
        return existing
    if existing is not None:
        try:
            existing.close()
        except RuntimeError:
            pass
    dialog = SupporterDialog(controller, parent, assistant=assistant)
    dialog.setModal(False)
    dialog.setWindowModality(Qt.NonModal)
    dialog.setAttribute(Qt.WA_DeleteOnClose, False)
    _ACTIVE_SUPPORTER_DIALOG = dialog
    dialog.show()
    dialog.raise_()
    dialog.activateWindow()
    return dialog


class SupporterDialog(QDialog):
    def __init__(self, controller, parent=None, *, assistant=False):
        super().__init__(parent)
        self.controller = controller
        self.assistant = bool(assistant)
        self.setWindowTitle(text("CapCap Supporter", "CapCap Supporter"))
        self.setMinimumSize(500, 420)
        self.resize(600, 640)
        self.setStyleSheet("""
            QDialog {background:#0a101e; color:#cfe6ff;}
            QScrollArea#supporterScroll {background:#0a101e; border:0;}
            QWidget#supporterContent, QWidget#supporterFooter {background:#0a101e;}
            QLabel {color:#cfe6ff;}
            QGroupBox {border:1px solid #29405d; border-radius:8px; margin-top:12px; padding:16px;}
            QGroupBox::title {subcontrol-origin:margin; left:12px; padding:0 5px; color:#8ad7ff;}
            QLineEdit {background:#101b2c; color:#e2f2ff; border:1px solid #34506f; border-radius:6px; padding:10px;}
            QPushButton {background:#22344d; color:#cfe6ff; border:1px solid #34506f; border-radius:6px; padding:8px 14px; min-height:22px;}
            QPushButton:hover {background:#29405d;}
            QPushButton:disabled {color:#65778c; background:#152034;}
            QPushButton#activateSupporter {background:#4ecdc4; color:#08131e; font-weight:600;}
        """)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        self.scroll_area = QScrollArea(self)
        self.scroll_area.setObjectName("supporterScroll")
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setFrameShape(QFrame.NoFrame)
        self.scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        outer.addWidget(self.scroll_area, 1)
        content = QWidget()
        content.setObjectName("supporterContent")
        self.scroll_area.setWidget(content)
        root = QVBoxLayout(content)
        root.setContentsMargins(22, 18, 22, 18)
        root.setSpacing(10)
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
        self.assistant_gate_title = QLabel()
        self.assistant_gate_title.setObjectName("supporterAssistantGateTitle")
        self.assistant_gate_title.setTextFormat(Qt.PlainText)
        self.assistant_gate_title.setWordWrap(True)
        self.assistant_gate_title.setStyleSheet("color:#6ee7d6; font-size:14px; font-weight:700;")
        root.addWidget(self.assistant_gate_title)
        self.assistant_gate_help = QLabel()
        self.assistant_gate_help.setObjectName("supporterAssistantGateHelp")
        self.assistant_gate_help.setTextFormat(Qt.PlainText)
        self.assistant_gate_help.setWordWrap(True)
        self.assistant_gate_help.setStyleSheet("color:#cfe6ff; font-size:12px;")
        root.addWidget(self.assistant_gate_help)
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
        self.benefits_label = QLabel(benefits_text())
        self.benefits_label.setObjectName("supporterBenefits")
        self.benefits_label.setTextFormat(Qt.PlainText)
        self.benefits_label.setWordWrap(True)
        self.benefits_label.setStyleSheet("color:#b7d8ef; font-size:12px; background:#101b2c; border:1px solid #29405d; border-radius:8px; padding:8px;")
        root.addWidget(self.benefits_label)
        note = QLabel(text("Each key activates one installation only. For a new computer or lost activation data, ask the administrator for a replacement. Removing a key does not restore its activation attempt.",
                           "Mỗi key chỉ kích hoạt một bản cài đặt. Khi đổi máy hoặc mất dữ liệu kích hoạt, liên hệ admin để cấp lại. Gỡ key không khôi phục lượt kích hoạt."))
        note.setWordWrap(True)
        note.setStyleSheet("color:#91a6bf; font-size:12px;")
        root.addWidget(note)
        # Keep the account CTA, support access, and Close button pinned below
        # the scroll area so they stay visible on short screens.
        self.footer_widget = QWidget(self)
        self.footer_widget.setObjectName("supporterFooter")
        footer = QHBoxLayout(self.footer_widget)
        footer.setContentsMargins(22, 10, 22, 14)
        footer.setSpacing(8)
        self.website_button = QPushButton(text("Become a Supporter", "Trở thành Supporter"))
        self.website_button.setObjectName("supporterWebsite")
        self.website_button.clicked.connect(self._open_account_website)
        close = QPushButton(text("Close", "Đóng"))
        close.clicked.connect(self.close)
        footer.addWidget(self.website_button)
        from ui.views.support_report_dialog import SupportReportButton
        self.support_button = SupportReportButton(self.footer_widget, controller=controller, compact=True)
        footer.addWidget(self.support_button)
        footer.addStretch()
        footer.addWidget(close)
        outer.addWidget(self.footer_widget, 0)
        controller.changed.connect(self.render)
        self.render(controller.status)

    def _open_account_website(self):
        endpoint = getattr(getattr(self.controller, "client", None), "endpoint", "") or ""
        path = "/vi/account/" if get_language() == "vi" else "/account/"
        QDesktopServices.openUrl(QUrl(endpoint.rstrip("/") + path))

    def showEvent(self, event):
        # Keep the dialog usable on 1366x768 and smaller screens.
        screen = self.screen()
        if screen is not None:
            available = screen.availableGeometry()
            width = min(max(self.width(), self.minimumWidth()), max(self.minimumWidth(), available.width() - 32))
            height = min(max(self.height(), self.minimumHeight()), max(self.minimumHeight(), available.height() - 48))
            if (width, height) != (self.width(), self.height()):
                self.resize(width, height)
        super().showEvent(event)

    def prepare_for_reopen(self):
        self.key_input.clear()
        self.scroll_area.verticalScrollBar().setValue(0)

    def closeEvent(self, event):
        self.key_input.clear()
        super().closeEvent(event)

    def set_assistant_mode(self, assistant):
        self.assistant = bool(assistant)
        self.render(self.controller.status)

    def _assistant_gate_copy(self, status, eligible, configured):
        if eligible:
            return (
                text("CapCap Assistant is ready", "Trợ lý CapCap đã sẵn sàng"),
                text("Your Supporter key is verified. Close this window and open CapCap Assistant from the editor.",
                     "Key Supporter đã được xác minh. Đóng cửa sổ này và mở Trợ lý CapCap từ cửa sổ biên tập."),
            )
        if configured:
            if status.get("busy"):
                return (
                    text("Checking your Supporter key…", "Đang kiểm tra key Supporter…"),
                    text("Please wait for verification to finish before using CapCap Assistant.",
                         "Vui lòng đợi xác minh hoàn tất trước khi dùng Trợ lý CapCap."),
                )
            state = status.get("status")
            if state in ("expired", "suspended", "revoked", "invalid", "storage_error"):
                return (
                    text("Your saved Supporter key is not active", "Key Supporter đã lưu không còn hiệu lực"),
                    text("Press Refresh to check the key again or open your Supporter account for details. CapCap Assistant becomes available after the key is verified and active.",
                         "Nhấn Làm mới để kiểm tra lại key hoặc mở tài khoản Supporter để xem chi tiết. Trợ lý CapCap sẽ dùng được sau khi key được xác minh và còn hiệu lực."),
                )
            return (
                text("Your saved Supporter key is not verified online",
                     "Key Supporter đã lưu nhưng chưa được xác minh trực tuyến"),
                text("Check your internet connection, then press Refresh to verify the saved key again. Do not enter a new key unless you have a replacement.",
                     "Kiểm tra kết nối mạng, sau đó nhấn Làm mới để xác minh lại key đã lưu. Không nhập key mới trừ khi bạn có key thay thế."),
            )
        return (
            text("CapCap Assistant is a Supporter benefit.",
                 "Trợ lý CapCap là quyền lợi dành cho Supporter."),
            text("Review the Supporter benefits below, then enter your key or choose Become a Supporter to activate it.",
                 "Xem các quyền lợi Supporter bên dưới, sau đó nhập key hoặc chọn Trở thành Supporter để kích hoạt."),
        )

    @Slot(dict)
    def render(self, status):
        status = status if isinstance(status, dict) else {}
        configured = bool(status.get("configured"))
        eligible = False
        if self.assistant:
            from ui.views.assistant_dialog import can_use_assistant

            eligible = can_use_assistant(status)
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
        self.assistant_gate_title.setVisible(self.assistant)
        self.assistant_gate_help.setVisible(self.assistant)
        if self.assistant:
            title, help_text = self._assistant_gate_copy(status, eligible, configured)
            self.assistant_gate_title.setText(title)
            self.assistant_gate_help.setText(help_text)
        # In the Assistant gate, do not pitch Supporter benefits again to a
        # saved key that is merely offline, busy, or needs verification.
        self.benefits_label.setText(benefits_text())
        self.benefits_label.setVisible((not self.assistant) or not configured)
        if configured:
            self.website_button.setText(text("Supporter account", "Tài khoản Supporter"))
        else:
            self.website_button.setText(text("Become a Supporter", "Trở thành Supporter"))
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
