import copy
from datetime import datetime,timedelta,timezone
import os
from pathlib import Path
import sys
import tempfile
import unittest
import uuid
import time

ROOT=Path(__file__).resolve().parents[1];sys.path[:0]=[str(ROOT/'ui'),str(ROOT/'app'),str(ROOT)]
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
from services.supporter_client import SupporterClient,ProtectedStore
from services.app_notifications import notification_items

class Store:
    def __init__(self):self.data={}
    def load(self):return copy.deepcopy(self.data)
    def save(self,data):self.data=copy.deepcopy(data)

def fixture(store=None,large=False):
    key_id=str(uuid.uuid4());notice_id='notice:'+str(uuid.uuid4());calls=[];revision=[1]
    notice_ids=[notice_id]+['notice:'+str(uuid.uuid4()) for _ in range(9)]
    def transport(path,payload,token=''):
        calls.append(path)
        return {'id':key_id,'active':True,'status':'active','device_id':payload['device_id'],
            'expires_at':(datetime.now(timezone.utc)+timedelta(days=30)).isoformat(),'entitlements':['updates','priority_support'],
            'notifications_checked':True,'notifications':[{'id':notice_ids[i],'kind':'announcement','title':'Admin notice','content':'中'*5000 if large else 'Notice content','created_at':'2026-12-07T10:00:00Z','revision':revision[0]} for i in range(10 if large else 1)],
            'updates_checked':True,'update':{'version':'9.3.1','channel':'public','notes':'Release notes','url':'https://github.com/notepower2k1/CapCap/releases/download/v9.3.1/setup.exe','created_at':'2026-12-06T10:00:00Z'}}
    client=SupporterClient(store=store or Store(),transport=transport)
    status=client.activate('CCSP-'+'A'*48)
    return client,status,calls,revision

class NotificationTests(unittest.TestCase):
    def test_read_state_survives_restart_edits_become_unread_and_offline_feed_is_hidden(self):
        client,status,calls,revision=fixture();items=notification_items(status)
        self.assertEqual(len(items),2);self.assertTrue(all(i['unread'] for i in items))
        marked=client.mark_notifications_read(status,[i['id'] for i in items]);self.assertEqual(calls,['activate'])
        self.assertFalse(any(i['unread'] for i in notification_items(marked)))
        restarted=SupporterClient(store=client.store,transport=client.transport)
        self.assertFalse(notification_items(restarted.cached_status()))
        self.assertFalse(any(i['unread'] for i in notification_items(restarted.refresh())))
        revision[0]=2
        edited=notification_items(restarted.refresh())
        self.assertTrue(edited[0]['unread']);self.assertFalse(edited[1]['unread'])
        client.forget();self.assertFalse(notification_items(client.cached_status()))

    @unittest.skipUnless(os.name=='nt','Windows DPAPI')
    def test_large_feed_is_not_persisted_into_the_bounded_activation_file(self):
        with tempfile.TemporaryDirectory() as folder:
            store=ProtectedStore(folder);client,status,_,_=fixture(store,large=True)
            self.assertEqual(len(notification_items(status)),11)
            self.assertNotIn('notifications',store.load()['status'])
            self.assertLess(store.path.stat().st_size,65536)
            client.mark_notifications_read(status,[i['id'] for i in notification_items(status)])
            self.assertFalse(any(i['unread'] for i in notification_items(client.refresh())))
            self.assertLess(store.path.stat().st_size,65536)

class NotificationUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app=QApplication.instance() or QApplication([])

    def test_bells_share_unread_state_without_network_when_opened_or_marked_read(self):
        from PySide6.QtTest import QTest
        from PySide6.QtCore import Qt
        from ui.controllers.supporter_controller import SupporterController
        from ui.views.notification_center import NotificationBell
        client,status,calls,_=fixture();controller=SupporterController(client=client);controller.status=status
        first,second=NotificationBell(controller),NotificationBell(controller)
        first.show();second.show();first.toggle_popup();self.app.processEvents()
        self.assertEqual(first.popup.list.count(),2);self.assertEqual(first.badge.text(),'2')
        first.popup.mark_all()
        deadline=time.monotonic()+3
        while controller.busy and time.monotonic()<deadline:self.app.processEvents();QTest.qWait(5)
        self.assertFalse(controller.busy);self.assertTrue(first.badge.isHidden());self.assertTrue(second.badge.isHidden())
        self.assertEqual(calls,['activate'],'Read state and opening the bell use no HTTP request')
        QTest.keyClick(first.popup,Qt.Key_Escape)
        self.assertFalse(first.popup.isVisible())
        for bell in (first,second):bell.close();bell.deleteLater()
        controller.deleteLater()

if __name__=='__main__':unittest.main()
