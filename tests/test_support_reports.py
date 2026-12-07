import copy
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
import uuid
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'ui'),str(ROOT/'app'),str(ROOT)]
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
from services.supporter_client import SupporterClient,SupporterError
from services.support_logs import collect_support_log,redact_log,MAX_LOG_BYTES


class Store:
    def __init__(self, data=None):self.data=data or {}
    def load(self):return copy.deepcopy(self.data)


def activated_store():
    return Store({'endpoint':'https://capcap-3al.pages.dev','device_id':str(uuid.uuid4()),
        'credential':'CCDV.'+str(uuid.uuid4())+'.'+'A'*43,'status':{'active':True}})


def report():
    return {'id':str(uuid.uuid4()),'subject':'Export error','description':'Subtitle burn failed',
            'contact':'Local test contact','log_text':'[Export] Invalid argument'}


class SupportReportTests(unittest.TestCase):
    def test_contact_request_does_not_require_a_log(self):
        calls=[]
        def transport(path,payload,token):calls.append(payload);return {'id':payload['id']}
        client=SupporterClient(store=activated_store(),transport=transport)
        data=report();data.pop('log_text')
        self.assertEqual(client.send_support_report(data)['id'],data['id'])
        self.assertEqual(calls[0]['log_text'],'')

    def test_missing_activation_never_sends_a_report_and_server_revocation_is_not_bypassed_by_cache(self):
        calls=[]
        client=SupporterClient(store=Store(),transport=lambda *args:calls.append(args))
        with self.assertRaises(SupporterError) as error:client.send_support_report(report())
        self.assertEqual(error.exception.code,'SUPPORTER_REQUIRED');self.assertFalse(calls)
        store=activated_store()
        def revoked(path,payload,token):
            self.assertEqual(token,store.data['credential'])
            self.assertEqual(payload['device_id'],store.data['device_id'])
            self.assertNotIn('active',payload)
            raise SupporterError('SUPPORTER_REQUIRED')
        with self.assertRaises(SupporterError):SupporterClient(store=store,transport=revoked).send_support_report(report())

    def test_payload_is_scrubbed_bounded_and_has_no_raw_activation_key(self):
        store=activated_store();calls=[]
        def transport(path,payload,token):
            calls.append((path,payload,token));return {'id':payload['id']}
        client=SupporterClient(store=store,transport=transport)
        data=report();data['log_text']+='\n'+store.data['credential']+'\nCCSP-'+'F'*48+'\napi_key=private-api-value\nCookie: cookie-private-value\n'+ 'env-private-value'
        with patch.dict(os.environ,{'EXAMPLE_API_KEY':'env-private-value'}):client.send_support_report(data)
        output=calls[0][1]['log_text']
        for secret in (store.data['credential'],'F'*48,'private-api-value','cookie-private-value','env-private-value'):
            self.assertNotIn(secret,output)
        self.assertEqual(calls[0][0],'support')
        invalid=report()|{'log_text':'中'*50000}
        with self.assertRaises(SupporterError) as error:client.send_support_report(invalid)
        self.assertEqual(error.exception.code,'REPORT_TOO_LARGE');self.assertEqual(len(calls),1)

    def test_log_collection_reads_only_recent_bytes_and_preserves_valid_unicode(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'temp';path.mkdir()
            content=('中'*100000+'\napi_key=secret-value\n[Export] Most recent failure').encode('utf-8')
            (path/'capcap_runtime.log').write_bytes(content)
            value=collect_support_log(SimpleNamespace(workspace_root=folder))
            self.assertLessEqual(len(value.encode('utf-8')),MAX_LOG_BYTES)
            self.assertIn('[Export] Most recent failure',value)
            self.assertNotIn('secret-value',value)
            self.assertNotIn('\ufffd',value)


class SupportReportUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app=QApplication.instance() or QApplication([])

    def test_submit_is_background_retry_reuses_id_and_success_disables_duplicate_clicks(self):
        from PySide6.QtTest import QTest
        from ui.controllers.supporter_controller import SupporterController
        from ui.views.support_report_dialog import SupportReportDialog
        calls=[];threads=[];main=threading.get_ident()
        def transport(path,payload,token):
            calls.append(copy.deepcopy(payload));threads.append(threading.get_ident());time.sleep(.05)
            if len(calls)==1:raise SupporterError('NETWORK')
            return {'id':payload['id']}
        controller=SupporterController(client=SupporterClient(store=activated_store(),transport=transport))
        controller.status={'active':True,'verified':True,'configured':True,'entitlements':['priority_support']}
        with patch('ui.views.support_report_dialog.collect_support_log',return_value='Local test failure'):
            dialog=SupportReportDialog(controller)
        dialog.subject.setText('Test failure');dialog.description.setPlainText('Export fails.')
        def submit():
            dialog.send.click();self.assertTrue(dialog.busy);self.assertFalse(dialog.send.isEnabled())
            deadline=time.monotonic()+3
            while dialog.busy and time.monotonic()<deadline:self.app.processEvents();QTest.qWait(5)
            self.assertFalse(dialog.busy)
        submit();self.assertFalse(dialog.sent);self.assertTrue(dialog.send.isEnabled())
        submit();self.assertTrue(dialog.sent);self.assertFalse(dialog.send.isEnabled())
        self.assertEqual(calls[0]['id'],calls[1]['id']);self.assertNotEqual(threads[0],main)
        self.assertIn(calls[1]['id'],dialog.message.text())
        dialog.close();dialog.deleteLater();controller.deleteLater()

    def test_no_key_or_unverified_cache_cannot_enable_send(self):
        from ui.controllers.supporter_controller import SupporterController
        from ui.views.support_report_dialog import SupportReportDialog
        controller=SupporterController(client=SupporterClient(store=Store(),transport=lambda *args:self.fail('Must not send')))
        with patch('ui.views.support_report_dialog.collect_support_log',return_value='Local test failure'):
            dialog=SupportReportDialog(controller)
        dialog.subject.setText('Failure');dialog.description.setPlainText('Details')
        for state in ({}, {'active':True,'verified':False,'entitlements':['priority_support']}, {'active':True,'verified':True,'entitlements':[]}):
            controller.status=state;controller.changed.emit(state)
            self.assertFalse(dialog.send.isEnabled());dialog.send.click()
        dialog.close();dialog.deleteLater();controller.deleteLater()

    def test_log_is_opt_in_and_unchecking_never_sends_hidden_log_text(self):
        from PySide6.QtTest import QTest
        from ui.controllers.supporter_controller import SupporterController
        from ui.views.support_report_dialog import SupportReportDialog
        calls=[]
        def transport(path,payload,token):calls.append(payload);return {'id':payload['id']}
        controller=SupporterController(client=SupporterClient(store=activated_store(),transport=transport))
        controller.status={'active':True,'verified':True,'configured':True,'entitlements':['priority_support']}
        with patch('ui.views.support_report_dialog.collect_support_log',return_value='Private local log') as collect:
            dialog=SupportReportDialog(controller)
            collect.assert_not_called();self.assertFalse(dialog.attach_log.isChecked());self.assertTrue(dialog.log.isHidden())
            dialog.subject.setText('Question');dialog.description.setPlainText('General contact message')
            self.assertTrue(dialog.send.isEnabled())
            dialog.attach_log.setChecked(True);collect.assert_called_once();self.assertEqual(dialog.log.toPlainText(),'Private local log')
            dialog.attach_log.setChecked(False);self.assertTrue(dialog.log.isHidden())
            dialog.send.click();deadline=time.monotonic()+3
            while dialog.busy and time.monotonic()<deadline:self.app.processEvents();QTest.qWait(5)
            self.assertTrue(dialog.sent);self.assertEqual(calls[0]['log_text'],'')
            dialog.close();dialog.deleteLater()
        controller.deleteLater()


if __name__=='__main__':unittest.main()
