import copy
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
import uuid
from contextlib import closing
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'ui'),str(ROOT/'app'),str(ROOT)]
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
from services.device_inbox import DeviceInboxClient
from services.supporter_client import SupporterClient,SupporterError
from services.app_notifications import notification_items
from services.usage_telemetry import UsageClient


class Store:
    def __init__(self):self.data={}
    def load(self):return copy.deepcopy(self.data)
    def save(self,data):self.data=copy.deepcopy(data)


class InboxTests(unittest.TestCase):
    def setUp(self):
        self.directory=tempfile.TemporaryDirectory()
        self.env=patch.dict(os.environ,{'CAPCAP_USAGE_DIR':self.directory.name})
        self.env.start()
        self.calls=[];self.online=True;self.revision=1
        self.notice='notice:'+str(uuid.uuid4());self.key='CCSP-'+'A'*48
        self.store=Store()
        self.client=DeviceInboxClient(endpoint='http://127.0.0.1:8788',store=self.store,transport=self.transport)

    def tearDown(self):self.env.stop();self.directory.cleanup()

    def transport(self,action,payload,token=''):
        self.calls.append((action,copy.deepcopy(payload),token))
        if not self.online:raise SupporterError('NETWORK')
        if action=='register':return {'token':payload['token']}
        return {'installation_id':payload['installation_id'],'notifications':[
            {'id':self.notice,'kind':'announcement','title':'Your key','content':self.key,'private':True,
             'created_at':'2026-12-10T10:00:00Z','revision':self.revision},
            {'id':'notice:'+str(uuid.uuid4()),'kind':'announcement','title':'Invalid public message','content':'Not private','private':False},
        ]}

    def test_no_key_receives_only_private_messages_and_identity_matches_analytics(self):
        cached=self.client.cached_status();self.assertFalse(notification_items(cached))
        status=self.client.refresh();items=notification_items(status)
        self.assertEqual(len(items),1);self.assertEqual(items[0]['content'],self.key)
        self.assertFalse(status.get('active'));self.assertFalse(status.get('entitlements'))
        with closing(self.client.identity_client._db(self.client.endpoint)) as db:
            identity=dict(db.execute('SELECT key,value FROM identity'))
        self.assertEqual(status['installation_id'],identity['id'])
        self.assertEqual(self.calls[1][2],identity['token'])
        self.assertEqual([c[0] for c in self.calls],['register','inbox'])
        self.client.refresh();self.assertEqual([c[0] for c in self.calls],['register','inbox','inbox'])

    def test_read_state_survives_restart_but_key_message_content_is_never_persisted(self):
        status=self.client.refresh();marked=self.client.mark_notifications_read(status,[self.notice])
        self.assertFalse(notification_items(marked)[0]['unread']);self.assertEqual(len(self.calls),2)
        self.assertNotIn(self.key,str(self.store.data));self.assertNotIn('notifications',self.store.data)
        restarted=DeviceInboxClient(endpoint=self.client.endpoint,store=self.store,transport=self.transport)
        self.assertFalse(notification_items(restarted.cached_status()))
        self.assertFalse(notification_items(restarted.refresh())[0]['unread'])
        self.revision=2
        self.assertTrue(notification_items(restarted.refresh())[0]['unread'])

    def test_response_identity_mismatch_and_offline_cache_never_expose_messages(self):
        status=self.client.refresh();self.online=False
        with self.assertRaises(SupporterError):self.client.refresh()
        self.assertFalse(notification_items(self.client.cached_status()))
        self.assertTrue(notification_items(status))
        self.client.transport=lambda *args:{'installation_id':str(uuid.uuid4()),'notifications':[]}
        with self.assertRaises(SupporterError):self.client.refresh()

    def test_gui_controller_reads_private_inbox_without_activating_supporter_and_handles_offline(self):
        from PySide6.QtWidgets import QApplication,QPushButton
        from PySide6.QtTest import QTest
        from ui.controllers.supporter_controller import SupporterController
        from ui.views.notification_center import NotificationBell,NotificationDetailDialog
        app=QApplication.instance() or QApplication([])
        supporter=SupporterClient(endpoint=self.client.endpoint,store=Store(),transport=lambda *args:self.fail('No key request expected'))
        controller=SupporterController(client=supporter,inbox_client=self.client)
        def finish():
            deadline=time.monotonic()+3
            while controller.busy and time.monotonic()<deadline:app.processEvents();QTest.qWait(5)
            self.assertFalse(controller.busy)
        controller.run('refresh');finish()
        bell=NotificationBell(controller);bell.show();bell.toggle_popup();app.processEvents()
        self.assertTrue(bell.popup.refresh.isEnabled());self.assertEqual(bell.popup.list.count(),1)
        item=notification_items(controller.status)[0]
        detail=NotificationDetailDialog(item)
        self.assertTrue(any('Copy Supporter key' in b.text() or 'Sao chép key' in b.text() for b in detail.findChildren(QPushButton)))
        bell.popup.mark_all();finish();self.assertTrue(bell.badge.isHidden())
        self.assertEqual(len(self.calls),2,'Reading messages must not contact the API')
        self.assertFalse(controller.status.get('active'));self.assertFalse(controller.status.get('entitlements'))
        self.online=False;controller.run('refresh');finish()
        self.assertFalse(notification_items(controller.status));self.assertTrue(controller.status.get('device_inbox_error'))
        detail.close();detail.deleteLater();bell.popup.close();bell.close();bell.deleteLater();controller.deleteLater()


if __name__=='__main__':unittest.main()
