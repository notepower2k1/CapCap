"""User-initiated Supporter reports; the API rechecks rights on every submission."""
import threading
import uuid
from PySide6.QtCore import Signal, Slot, Qt
from PySide6.QtWidgets import QDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit, QPlainTextEdit, QPushButton, QVBoxLayout, QCheckBox
from services.supporter_client import SupporterError
from services.support_logs import collect_support_log, redact_log, MAX_LOG_BYTES
from ui.i18n import get_language


def text(en,vi):
    return vi if get_language() == 'vi' else en


def can_send_support(status):
    return bool(status.get('verified') and status.get('active') and not status.get('busy')
                and 'priority_support' in status.get('entitlements', []))


class SupportReportButton(QPushButton):
    def __init__(self, parent=None, *, controller=None, log_source=None, compact=False):
        super().__init__(parent)
        self.setEnabled(False)
        if controller is None:
            from ui.controllers.supporter_controller import application_supporter_controller
            controller = application_supporter_controller()
        self.controller = controller
        self.compact = compact
        self.clicked.connect(lambda: show_support_report(self.window(), log_source=log_source, controller=controller))
        controller.changed.connect(self.render)
        self.render(controller.status)

    @Slot(dict)
    def render(self, status):
        self.setText(text('Contact / Support (Supporter)', 'Liên hệ / Hỗ trợ (Supporter)') if self.compact else
                     text('Contact / Priority Support (Supporter)', 'Liên hệ / Hỗ trợ ưu tiên (Supporter)'))
        allowed = can_send_support(status)
        self.setEnabled(allowed)
        self.setToolTip(text('Send a message or support request. Log attachment is optional.', 'Gửi liên hệ hoặc yêu cầu hỗ trợ. Log đính kèm là tùy chọn.') if allowed else
                        text('Requires a verified, active Supporter key with Priority Support permission.',
                             'Cần key Supporter đã xác minh, còn hiệu lực và có quyền hỗ trợ ưu tiên.'))


class SupportReportDialog(QDialog):
    completed = Signal(object)

    def __init__(self, controller, parent=None, log_source=None):
        super().__init__(parent)
        self.controller = controller
        self.busy = self.sent = False
        self._attempt = None
        self._log_source=log_source or parent
        self._log_loaded=False
        self.setWindowTitle(text('Contact / Support','Liên hệ / Hỗ trợ'))
        self.resize(740, 460)
        self.setMinimumSize(560, 400)
        root = QVBoxLayout(self)
        info = QLabel(text('Send a question, feedback or support request, and provide a way to contact you. Log attachment is optional. Supporter requests are prioritized; support is not available 24/7.',
                           'Gửi câu hỏi, góp ý hoặc yêu cầu hỗ trợ và để lại thông tin liên hệ. Log đính kèm là tùy chọn. Yêu cầu Supporter được ưu tiên xem xét; không cam kết hỗ trợ 24/7.'))
        info.setWordWrap(True);root.addWidget(info)
        form = QFormLayout()
        self.subject = QLineEdit();self.subject.setMaxLength(160)
        self.contact = QLineEdit();self.contact.setMaxLength(160)
        self.contact.setPlaceholderText(text('Email / Zalo / Telegram (optional)','Email / Zalo / Telegram (tùy chọn)'))
        self.description = QPlainTextEdit();self.description.setMinimumHeight(80);self.description.setMaximumHeight(120)
        form.addRow(text('Subject','Tiêu đề'),self.subject)
        form.addRow(text('Contact','Liên hệ'),self.contact)
        form.addRow(text('Message','Nội dung'),self.description)
        root.addLayout(form)
        self.attach_log=QCheckBox(text('Attach recent log (optional)','Đính kèm log gần nhất (tùy chọn)'))
        root.addWidget(self.attach_log)
        self.log_note = QLabel(text('Review the recent log before sending. Recognized credentials are removed automatically. You can edit it to remove other private details. Maximum: 128 KiB.',
                           'Xem log gần nhất trước khi gửi. Mã xác thực nhận biết được sẽ tự che; bạn có thể sửa để bỏ thông tin riêng khác. Tối đa: 128 KiB.'))
        self.log_note.setWordWrap(True);root.addWidget(self.log_note)
        self.log = QPlainTextEdit()
        self.log.setPlaceholderText(text('No log found. Reproduce the problem or paste the relevant log here.', 'Chưa có log. Hãy tái hiện lỗi hoặc dán log liên quan vào đây.'))
        root.addWidget(self.log,1)
        self.log.hide();self.log_note.hide()
        self.attach_log.toggled.connect(self.toggle_log)
        self.permission = QLabel();self.permission.setWordWrap(True);root.addWidget(self.permission)
        self.message = QLabel();self.message.setTextFormat(Qt.PlainText);self.message.setWordWrap(True);root.addWidget(self.message)
        row = QHBoxLayout()
        self.check = QPushButton(text('Check permission','Kiểm tra quyền'))
        self.check.clicked.connect(lambda: controller.run('refresh'))
        self.send = QPushButton(text('Send','Gửi'))
        self.send.clicked.connect(self.submit)
        close = QPushButton(text('Close','Đóng'));close.clicked.connect(self.close)
        row.addWidget(self.check);row.addStretch();row.addWidget(self.send);row.addWidget(close);root.addLayout(row)
        for widget in (self.subject,self.contact,self.description,self.log):
            widget.textChanged.connect(self.validate)
        self.completed.connect(self.finish)
        controller.changed.connect(self.validate)
        self.validate()

    @Slot()
    def validate(self,*_):
        state = self.controller.status
        allowed = can_send_support(state)
        self.permission.setText(text('Supporter verified. Permission is checked again by the server when sending.', 'Đã xác minh Supporter. Server kiểm tra lại quyền khi gửi.') if allowed else
                                text('Activate a valid Supporter key, then check permission to send a request.', 'Cần kích hoạt key Supporter còn hạn, sau đó kiểm tra quyền để gửi yêu cầu.'))
        filled = self.subject.text().strip() and self.description.toPlainText().strip()
        self.send.setEnabled(bool(allowed and filled and not self.busy and not self.sent))
        self.check.setEnabled(bool(state.get('configured') and not state.get('busy') and not self.busy and not self.sent))

    @Slot()
    def submit(self):
        if self.busy or self.sent or not self.send.isEnabled():return
        report = {'subject':self.subject.text().strip(),'description':self.description.toPlainText().strip(),
                  'contact':self.contact.text().strip(),'log_text':redact_log(self.log.toPlainText().strip()) if self.attach_log.isChecked() else ''}
        if len(report['description'])>6000 or len(report['log_text'].encode('utf-8'))>MAX_LOG_BYTES:
            self.message.setText(text('Message must be within 6,000 characters and the log within 128 KiB.', 'Nội dung tối đa 6.000 ký tự và log tối đa 128 KiB.'));return
        # Reuse this ID after a lost response as long as the user has not edited the report.
        if self._attempt is None or self._attempt[0] != report:self._attempt=(dict(report),str(uuid.uuid4()))
        report['id']=self._attempt[1]
        self.busy=True;self.message.setText(text('Sending…','Đang gửi…'))
        for widget in (self.subject,self.contact,self.description,self.log,self.attach_log):widget.setEnabled(False)
        self.validate()
        client=self.controller.client
        def work():
            try:result=(client.send_support_report(report),None)
            except SupporterError as error:result=(None,error.code)
            except Exception:result=(None,'SERVICE_UNAVAILABLE')
            try:self.completed.emit(result)
            except RuntimeError:pass
        threading.Thread(target=work,name='CapCap-SupportReport',daemon=True).start()

    @Slot(object)
    def finish(self,result):
        reply,error=result;self.busy=False
        if error:
            messages={
                'SUPPORTER_REQUIRED':text('A valid Supporter key is required.','Cần key Supporter còn hiệu lực.'),
                'INVALID_DEVICE_SESSION':text('Activation is invalid. Verify your key.','Kích hoạt không hợp lệ. Hãy kiểm tra lại key.'),
                'DEVICE_MISMATCH':text('Activation belongs to another installation.','Kích hoạt thuộc bản cài đặt khác.'),
                'SUPPORT_LIMIT':text('Up to five requests per key in 24 hours.','Tối đa 5 yêu cầu cho mỗi key trong 24 giờ.'),
                'REPORT_TOO_LARGE':text('The report is too large. Shorten the log.','Báo cáo quá lớn. Hãy rút ngắn log.'),
                'INVALID_REPORT':text('Check the title and message.','Hãy kiểm tra tiêu đề và nội dung.'),
            }
            self.message.setText(messages.get(error,text('Could not confirm delivery. Retry without editing to avoid a duplicate report.', 'Chưa xác nhận gửi thành công. Thử lại mà không sửa nội dung để tránh gửi trùng.')))
            if error in ('SUPPORTER_REQUIRED','INVALID_DEVICE_SESSION','DEVICE_MISMATCH'):self.controller.run('refresh')
        else:
            self.sent=True
            self.message.setText(text('Request received. ID: ','Admin đã nhận yêu cầu. Mã: ')+reply['id'])
        for widget in (self.subject,self.contact,self.description,self.log,self.attach_log):widget.setEnabled(not self.sent)
        self.validate()

    def toggle_log(self,checked):
        if checked and not self._log_loaded:
            self.log.setPlainText(collect_support_log(self._log_source))
            self._log_loaded=True
        self.log.setVisible(checked);self.log_note.setVisible(checked)
        available=self.screen().availableGeometry().height()-64
        self.resize(self.width(),min(680 if checked else 460,available))
        self.validate()


def show_support_report(parent=None,log_source=None,controller=None):
    if controller is None:
        from ui.controllers.supporter_controller import application_supporter_controller
        controller=application_supporter_controller()
    dialog=SupportReportDialog(controller,parent,log_source)
    dialog.exec();dialog.deleteLater()
