"""Shared bell and notification inbox. Opening it never starts a network request."""
from datetime import datetime
import re
from PySide6.QtCore import Qt,Slot,QSize,QPoint
from PySide6.QtGui import QColor,QPainter,QPainterPath,QPen
from PySide6.QtWidgets import QApplication,QDialog,QFrame,QHBoxLayout,QLabel,QListWidget,QListWidgetItem,QPlainTextEdit,QPushButton,QToolButton,QVBoxLayout,QStyle
from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices
from services.app_notifications import notification_items
from ui.i18n import get_language


def text(en,vi):return vi if get_language()=='vi' else en


def title(item):
    if item['kind']=='release':return text('CapCap ','CapCap ')+item['version']+text(' is available',' đã phát hành')
    if item['kind']=='support':return text('Request: ','Yêu cầu: ')+item['title']
    return item['title']


def category(item):
    if item.get('private'):return text('Private message','Tin nhắn riêng')
    return {'release':text('Release','Phiên bản mới'),'announcement':text('From CapCap','Từ CapCap'),'support':text('Priority Support','Hỗ trợ ưu tiên')}[item['kind']]


def content(item):
    if item['kind']=='support':
        state=text('The administrator is reviewing your request.','Admin đang xem xét yêu cầu của bạn.') if item['status']=='reviewing' else text('The administrator marked your request as resolved.','Admin đã đánh dấu yêu cầu của bạn là đã xử lý.')
        return state+'\n\n'+text('Request: ','Yêu cầu: ')+item['title']
    return item.get('content','')


def date(value):
    try:return datetime.fromisoformat(value.replace('Z','+00:00')).astimezone().strftime('%d/%m · %H:%M')
    except (ValueError,TypeError,AttributeError):return ''


STYLE='''
QFrame#notificationPopup,QDialog#notificationDetail {background:#101b2b; border:1px solid #30465f; border-radius:12px; color:#e1ebf5;}
QLabel {color:#dce7f3; background:transparent; border:0;}
QListWidget {background:transparent; border:0; outline:0;}
QListWidget::item {border-bottom:1px solid #223247; border-radius:6px; padding:0;}
QListWidget::item:selected,QListWidget::item:hover {background:#1d3047;}
QPushButton,QToolButton {background:#1b2d43; color:#cde2f6; border:1px solid #344d69; border-radius:6px; padding:6px 10px;}
QPushButton:disabled,QToolButton:disabled {color:#65788e;}
QPlainTextEdit {background:#0c1522; color:#dce7f3; border:1px solid #263a53; border-radius:8px; padding:12px;}
'''


class NotificationDetailDialog(QDialog):
    def __init__(self,item,parent=None):
        super().__init__(parent)
        self.setObjectName('notificationDetail');self.setStyleSheet(STYLE)
        self.setWindowTitle(text('CapCap notification','Thông báo CapCap'));self.resize(620,480)
        root=QVBoxLayout(self);root.setContentsMargins(22,20,22,20);root.setSpacing(14)
        meta=QLabel(category(item)+(' · '+date(item.get('created_at','')) if item.get('created_at') else ''))
        meta.setStyleSheet('color:#78cfc5; font-size:12px;');root.addWidget(meta)
        heading=QLabel(title(item));heading.setTextFormat(Qt.PlainText);heading.setWordWrap(True)
        heading.setStyleSheet('font-size:19px; font-weight:700;');root.addWidget(heading)
        body=QPlainTextEdit();body.setReadOnly(True);body.setPlainText(content(item));root.addWidget(body,1)
        row=QHBoxLayout()
        key = re.search(r'CCSP-[A-F0-9]{48}',content(item),re.IGNORECASE) if item.get('private') else None
        if key:
            copy_key=QPushButton(text('Copy Supporter key','Sao chép key Supporter'))
            copy_key.clicked.connect(lambda: QApplication.clipboard().setText(key.group(0)))
            row.addWidget(copy_key)
        url=item.get('url','')
        if item['kind']=='release':
            if url.startswith('https://github.com/notepower2k1/CapCap/releases/download/'):
                download=QPushButton(text('Download update','Tải bản cập nhật'));download.clicked.connect(lambda:QDesktopServices.openUrl(QUrl(url)));row.addWidget(download)
            else:
                note=QLabel(text('Contact the administrator for the Early Access installer.','Liên hệ admin để nhận bản cài đặt trải nghiệm sớm.'));note.setWordWrap(True);root.addWidget(note)
        row.addStretch();close=QPushButton(text('Close','Đóng'));close.clicked.connect(self.accept);row.addWidget(close);root.addLayout(row)


class NotificationPopup(QFrame):
    def __init__(self,bell):
        super().__init__(bell,Qt.Popup|Qt.FramelessWindowHint)
        self.controller=bell.controller;self.bell=bell
        self.setObjectName('notificationPopup');self.setStyleSheet(STYLE)
        root=QVBoxLayout(self);root.setContentsMargins(16,14,16,12);root.setSpacing(10)
        row=QHBoxLayout();self.heading=QLabel();self.heading.setStyleSheet('font-size:16px; font-weight:700;');row.addWidget(self.heading,1)
        self.refresh=QToolButton();self.refresh.setIcon(self.style().standardIcon(QStyle.SP_BrowserReload));self.refresh.setFixedSize(32,32);self.refresh.clicked.connect(lambda:self.controller.run('refresh'));row.addWidget(self.refresh);root.addLayout(row)
        self.empty=QLabel();self.empty.setWordWrap(True);self.empty.setContentsMargins(6,24,6,24);root.addWidget(self.empty)
        self.list=QListWidget();self.list.setSpacing(2);self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.list.itemClicked.connect(self.open_item);self.list.itemActivated.connect(self.open_item);root.addWidget(self.list,1)
        self.read_all=QPushButton();self.read_all.clicked.connect(self.mark_all);root.addWidget(self.read_all)
        self.items=[];self._signature=None
        self.controller.changed.connect(self.render);self.render(self.controller.status)

    def mark_all(self):self.controller.mark_read([item['id'] for item in self.items if item['unread']])

    @Slot(dict)
    def render(self,status):
        self.items=notification_items(status)
        count=sum(item['unread'] for item in self.items)
        self.heading.setText(text('Notifications','Thông báo')+(f' · {count}' if count else ''))
        self.refresh.setToolTip(text('Refresh notifications','Làm mới thông báo'))
        self.refresh.setAccessibleName(self.refresh.toolTip())
        self.refresh.setEnabled(bool((status.get('configured') or status.get('device_inbox_available')) and not status.get('busy')))
        self.read_all.setText(text('Mark all as read','Đánh dấu tất cả đã đọc'))
        self.read_all.setEnabled(bool(count and not status.get('busy')))
        self.list.setEnabled(not status.get('busy'))
        self.empty.setVisible(not self.items);self.list.setVisible(bool(self.items))
        if status.get('busy'):
            message=text('Refreshing notifications…','Đang làm mới thông báo…')
        elif status.get('device_inbox_error') and not status.get('verified'):
            message=text('Private messages could not be loaded. Refresh to try again.','Chưa tải được tin nhắn riêng. Nhấn làm mới để thử lại.')
        elif status.get('error_code'):
            message=text('Could not verify notifications. Refresh to try again.','Chưa xác minh được thông báo. Nhấn làm mới để thử lại.')
        elif not status.get('verified') or not status.get('active'):
            message=text('No private messages yet. Activate a valid Supporter key to receive general announcements and releases.','Chưa có tin nhắn riêng. Kích hoạt key Supporter còn hạn để nhận thông báo chung và bản phát hành.')
        elif not status.get('updates_checked') or not status.get('notifications_checked'):
            message=text('Notifications could not be loaded completely. Refresh to retry.','Chưa tải được đầy đủ thông báo. Nhấn làm mới để thử lại.')
        else:message=text('You are all caught up. No notifications yet.','Chưa có thông báo mới.')
        self.empty.setText(message)
        signature=(get_language(),[(item['id'],item['fingerprint'],item['unread']) for item in self.items])
        if signature==self._signature:return
        self._signature=signature;self.list.clear()
        for item in self.items:
            entry=QListWidgetItem();entry.setData(Qt.AccessibleTextRole,title(item));entry.setData(Qt.UserRole,item);entry.setSizeHint(QSize(0,100));self.list.addItem(entry)
            card=QFrame();layout=QVBoxLayout(card);layout.setContentsMargins(10,8,10,8);layout.setSpacing(4)
            label=QLabel(('●  ' if item['unread'] else '')+title(item));label.setTextFormat(Qt.PlainText);label.setWordWrap(True);label.setMaximumHeight(38)
            label.setStyleSheet('font-size:13px; font-weight:600; color:'+('#e4f3ff' if item['unread'] else '#9caec2')+';');layout.addWidget(label)
            preview_text=re.sub(r'CCSP-[A-F0-9]{48}','CCSP-…',' '.join(content(item).split()),flags=re.IGNORECASE)[:100]
            preview=QLabel(preview_text);preview.setTextFormat(Qt.PlainText);preview.setWordWrap(True);preview.setMaximumHeight(36);preview.setStyleSheet('font-size:12px; color:#91a7bf;');layout.addWidget(preview)
            stamp=QLabel(' · '.join(filter(None,[category(item),date(item.get('created_at',''))])));stamp.setStyleSheet('font-size:10px; color:#70bdb9;');layout.addWidget(stamp)
            card.setAttribute(Qt.WA_TransparentForMouseEvents);self.list.setItemWidget(entry,card)

    def preferred_height(self,max_height=440):
        if self.layout() is not None:
            self.layout().activate()
        margins=self.layout().contentsMargins() if self.layout() is not None else None
        vertical_margins=(margins.top()+margins.bottom()) if margins is not None else 26
        spacing=self.layout().spacing() if self.layout() is not None else 10
        heading_height=max(self.heading.sizeHint().height(),self.refresh.sizeHint().height(),32)
        chrome=vertical_margins+heading_height+spacing+self.read_all.sizeHint().height()+spacing
        if not self.items:
            content_height=self.empty.sizeHint().height()
        else:
            content_height=4
            for index in range(self.list.count()):
                entry=self.list.item(index)
                widget=self.list.itemWidget(entry)
                row_height=widget.sizeHint().height() if widget is not None else entry.sizeHint().height()
                content_height+=max(64,row_height)+(self.list.spacing() if index else 0)
        total=chrome+content_height+4
        return max(160,min(440,int(max_height),int(total)))

    def open_item(self,entry):
        if self.controller.busy or not self.isVisible():return
        item=entry.data(Qt.UserRole);self.hide();self.controller.mark_read([item['id']])
        dialog=NotificationDetailDialog(item,self.bell.window());dialog.exec();dialog.deleteLater()

    def keyPressEvent(self,event):
        if event.key()==Qt.Key_Escape:self.hide();event.accept()
        else:super().keyPressEvent(event)


class NotificationBell(QToolButton):
    def __init__(self,controller,parent=None):
        super().__init__(parent);self.controller=controller;self.popup=None;self.items=[]
        self.setObjectName('notificationBell');self.setFixedSize(40,40);self.setAutoRaise(True)
        self.setStyleSheet('QToolButton#notificationBell {background:#16283b; border:1px solid #30475f; border-radius:10px; padding:0;} QToolButton#notificationBell:hover {background:#233e57;}')
        self.badge=QLabel(self);self.badge.setAlignment(Qt.AlignCenter);self.badge.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.badge.setStyleSheet('background:#ed6c72; color:white; border:1px solid #101b2b; border-radius:8px; font-size:9px; font-weight:700; padding:0;')
        self.badge.setGeometry(22,0,18,18)
        self.clicked.connect(self.toggle_popup);controller.changed.connect(self.render);self.render(controller.status)

    @Slot(dict)
    def render(self,status):
        self.items=notification_items(status);count=sum(item['unread'] for item in self.items)
        self.badge.setText(str(min(count,99)));self.badge.setVisible(bool(count))
        label=text('Notifications','Thông báo')+(text(f' · {count} unread',f' · {count} chưa đọc') if count else '')
        self.setToolTip(label);self.setAccessibleName(label);self.update()

    def toggle_popup(self):
        if self.popup is None:self.popup=NotificationPopup(self)
        if self.popup.isVisible():self.popup.hide();return
        self.popup.render(self.controller.status)
        screen=self.screen().availableGeometry();width=min(440,screen.width()-24)
        height=self.popup.preferred_height(min(440,screen.height()-64))
        self.popup.resize(width,height)
        point=self.mapToGlobal(QPoint(self.width()-width,self.height()+8))
        x=max(screen.left()+8,min(point.x(),screen.right()-width-8));y=max(screen.top()+8,min(point.y(),screen.bottom()-height-8))
        self.popup.move(x,y);self.popup.show();self.popup.list.setFocus()

    def paintEvent(self,event):
        super().paintEvent(event)
        p=QPainter(self);p.setRenderHint(QPainter.Antialiasing);p.translate(8,8)
        p.setPen(QPen(QColor('#b8d4e9'),1.7,Qt.SolidLine,Qt.RoundCap,Qt.RoundJoin));p.setBrush(Qt.NoBrush)
        path=QPainterPath();path.moveTo(6,9);path.cubicTo(6,1,18,1,18,9);path.lineTo(18,14);path.lineTo(21,17);path.lineTo(3,17);path.lineTo(6,14);path.closeSubpath();p.drawPath(path)
        p.drawArc(9,17,6,5,180*16,180*16);p.end()
