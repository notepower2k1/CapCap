import copy
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
import uuid
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "ui"), str(ROOT / "app"), str(ROOT)]
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from services.supporter_client import SupporterClient, SupporterError, ProtectedStore

KEY = "CCSP-" + "A" * 48
KEY_TWO = "CCSP-" + "B" * 48


class MemoryStore:
    def __init__(self):
        self.data = {}

    def load(self):
        return copy.deepcopy(self.data)

    def save(self, value):
        self.data = copy.deepcopy(value)


def reply(payload, **overrides):
    return {"id": str(uuid.uuid4()), "device_id": payload["device_id"], "active": True,
            "status": "active", "key_hint": "CCSP-AAAA…AAAA", "label": "Giveaway",
            "source": "giveaway", "activated_at": datetime.now(timezone.utc).isoformat(),
            "expires_at": (datetime.now(timezone.utc) + timedelta(days=30)).isoformat(),
            "entitlements": ["early_access", "updates"], **overrides}


class SupporterClientTests(unittest.TestCase):
    def test_lost_response_reuses_the_original_saved_activation_proof(self):
        store = MemoryStore()
        calls = []
        activated = {}

        def transport(path, payload, token=""):
            calls.append(copy.deepcopy(payload))
            self.assertEqual(store.data["pending"]["secret"], payload["device_secret"])
            if len(calls) == 1:
                activated.update(reply(payload))
                raise SupporterError("NETWORK")
            return activated

        client = SupporterClient(store=store, transport=transport)
        with self.assertRaisesRegex(SupporterError, "NETWORK"):
            client.activate(KEY)
        restarted = SupporterClient(store=store, transport=transport)
        result = restarted.activate(KEY)
        self.assertTrue(result["verified"])
        self.assertEqual(calls[0]["device_secret"], calls[1]["device_secret"])
        self.assertEqual(calls[0]["device_id"], calls[1]["device_id"])
        self.assertNotIn("pending", store.data)
        self.assertNotIn(KEY, json.dumps(store.data))

    def test_refresh_uses_device_credential_and_failed_key_change_preserves_existing_activation(self):
        store = MemoryStore()
        active = {}
        calls = []

        def transport(path, payload, token=""):
            calls.append((path, copy.deepcopy(payload), token))
            if path == "activate":
                if payload["key"] == KEY_TWO:
                    raise SupporterError("KEY_ALREADY_ACTIVATED")
                active.update(reply(payload))
            return dict(active)

        client = SupporterClient(store=store, transport=transport)
        client.activate(KEY)
        credential = store.data["credential"]
        with self.assertRaises(SupporterError):
            client.activate(KEY_TWO)
        self.assertEqual(store.data["credential"], credential)
        restarted = SupporterClient(store=store, transport=transport)
        self.assertTrue(restarted.refresh()["active"])
        self.assertEqual(calls[-1][2], credential)
        self.assertNotIn("key", calls[-1][1])
        self.assertFalse(restarted.cached_status()["verified"])
        self.assertEqual(restarted.cached_status()["entitlements"], [])
        active.update(active=False, status="revoked", entitlements=[])
        self.assertFalse(restarted.refresh()["active"])
        restarted.forget()
        self.assertNotIn("credential", store.data)
        self.assertEqual(restarted.cached_status()["configured"], False)

    def test_invalid_input_and_storage_failure_cannot_consume_a_key(self):
        calls = []
        client = SupporterClient(store=MemoryStore(), transport=lambda *args: calls.append(args))
        with self.assertRaises(SupporterError):
            client.activate("wrong")
        store = MemoryStore()
        store.save = lambda state: (_ for _ in ()).throw(SupporterError("SECURE_STORAGE"))
        with self.assertRaises(SupporterError):
            SupporterClient(store=store, transport=lambda *args: calls.append(args)).activate(KEY)
        self.assertEqual(calls, [])
        with self.assertRaises(SupporterError):
            SupporterClient(endpoint="http://remote.example")
        with self.assertRaises(SupporterError):
            SupporterClient(endpoint="https://user:password@example.com")

    @unittest.skipUnless(os.name == "nt", "Windows DPAPI")
    def test_windows_storage_roundtrip_and_corruption_never_fall_back_to_plaintext(self):
        with tempfile.TemporaryDirectory() as folder:
            store = ProtectedStore(folder)
            expected = {"pending": {"key": KEY, "secret": "device-secret-for-test"}}
            store.save(expected)
            raw = store.path.read_bytes()
            self.assertNotIn(KEY.encode(), raw)
            self.assertNotIn(b"device-secret-for-test", raw)
            self.assertEqual(store.load(), expected)
            store.path.write_bytes(raw[:10] + b"corrupted" + raw[20:])
            with self.assertRaises(SupporterError):
                store.load()
            self.assertEqual(SupporterClient(store=store).cached_status()["status"], "storage_error")

    def test_http_redirect_never_forwards_activation_credentials(self):
        paths = []

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                paths.append(self.path)
                self.rfile.read(int(self.headers.get("Content-Length", "0")))
                self.send_response(302)
                self.send_header("Location", "/stolen")
                self.end_headers()

            def log_message(self, *args):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            client = SupporterClient(endpoint=f"http://127.0.0.1:{server.server_port}", store=MemoryStore())
            with self.assertRaises(SupporterError):
                client.activate(KEY)
            self.assertEqual(paths, ["/api/licenses/activate"])
        finally:
            server.shutdown()
            server.server_close()

    def test_update_metadata_requires_verified_grants_and_cannot_open_arbitrary_urls(self):
        store = MemoryStore()
        def transport(path, payload, token=''):
            self.assertTrue(payload['check_updates'])
            return reply(payload, updates_checked=True, update={'version':'9.3.1','channel':'public',
                'notes':'Release notes', 'url':'https://evil.invalid/setup.exe'})
        client = SupporterClient(store=store, transport=transport)
        status = client.activate(KEY)
        self.assertTrue(status['updates_checked'])
        self.assertEqual(status['update']['url'], '')
        self.assertEqual(status['update']['version'], '9.3.1')
        self.assertIsNone(client.cached_status()['update'])
        self.assertFalse(client.cached_status()['updates_checked'])
        device_id = store.data['device_id']
        data = reply({'device_id':device_id}, updates_checked=True, update=status['update'])
        for override in ({'active':False}, {'entitlements':[]}, {'updates_checked':False}):
            self.assertIsNone(client._clean_reply(data | override, device_id)['update'])
        private = data | {'update': status['update'] | {'channel':'early','url':'https://github.com/notepower2k1/CapCap/releases/download/test/file.exe'}}
        self.assertEqual(client._clean_reply(private, device_id)['update']['url'], '')


class SupporterUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def test_activation_stays_off_the_gui_thread_and_errors_are_localized(self):
        from PySide6.QtTest import QTest
        from ui.controllers.supporter_controller import SupporterController
        from ui.views.supporter_dialog import SupporterDialog
        threads = []
        main_thread = threading.get_ident()

        def transport(*args):
            threads.append(threading.get_ident())
            time.sleep(0.1)
            raise SupporterError("KEY_ALREADY_ACTIVATED")

        client = SupporterClient(store=MemoryStore(), transport=transport)
        controller = SupporterController(client=client)
        with patch("ui.views.supporter_dialog.get_language", return_value="vi"):
            dialog = SupporterDialog(controller)
            dialog.key_input.setText(KEY)
            dialog.activate_button.click()
            self.assertTrue(controller.busy)
            self.assertFalse(dialog.activate_button.isEnabled())
            deadline = time.monotonic() + 3
            ticks = 0
            while controller.busy and time.monotonic() < deadline:
                self.app.processEvents()
                QTest.qWait(5)
                ticks += 1
            self.assertFalse(controller.busy)
            self.assertGreater(ticks, 1)
            self.assertNotEqual(threads[0], main_thread)
            self.assertIn("Key này đã được kích hoạt", dialog.message.text())
            self.assertTrue(dialog.activate_button.isEnabled())
            self.assertEqual(dialog.key_input.text(), KEY)
            dialog.close()
            dialog.deleteLater()
        controller.deleteLater()

    def test_both_update_views_share_the_verified_result_and_clear_on_revocation_or_offline(self):
        from ui.controllers.supporter_controller import SupporterController
        from ui.views.supporter_updates import SupporterUpdateNotice, SupporterUpdateButton, UpdateDialog
        from PySide6.QtWidgets import QPlainTextEdit
        client = SupporterClient(store=MemoryStore(), transport=lambda *args: self.fail('Rendering must not call the API'))
        controller = SupporterController(client=client)
        banner = SupporterUpdateNotice(controller)
        editor_button = SupporterUpdateButton(controller)
        self.assertTrue(banner.isHidden())
        self.assertTrue(editor_button.isHidden())
        update = {'version':'9.3.1','channel':'public','notes':'<script>plain release notes</script>',
                  'url':'https://github.com/notepower2k1/CapCap/releases/download/v9.3.1/setup.exe'}
        active = {'active':True,'verified':True,'entitlements':['updates'],'update':update}
        controller.status = active
        controller.changed.emit(active)
        self.assertFalse(banner.isHidden())
        self.assertFalse(editor_button.isHidden())
        self.assertIn('9.3.1', banner.label.text())
        dialog = UpdateDialog(update)
        self.assertEqual(dialog.findChild(QPlainTextEdit).toPlainText(), update['notes'])
        banner.dismiss.click()
        controller.changed.emit(active)
        self.assertTrue(banner.isHidden())
        self.assertFalse(editor_button.isHidden(), 'Hiding the banner does not remove the editor update action')
        for status in (active | {'verified':False}, active | {'active':False}, active | {'entitlements':[]}):
            controller.changed.emit(status)
            self.assertTrue(banner.isHidden())
            self.assertTrue(editor_button.isHidden())
        for widget in (banner, editor_button, dialog):
            widget.close()
            widget.deleteLater()
        controller.deleteLater()

    def test_launcher_and_editor_reuse_one_application_controller(self):
        from ui.controllers.supporter_controller import application_supporter_controller, SupporterController
        prior = getattr(self.app, '_capcap_supporter_controller', None)
        if hasattr(self.app, '_capcap_supporter_controller'):
            del self.app._capcap_supporter_controller
        try:
            with patch('ui.controllers.supporter_controller.supporter_client', return_value=SupporterClient(store=MemoryStore())) as factory:
                first = application_supporter_controller()
                second = application_supporter_controller()
                self.assertIs(first, second)
                self.assertIs(first.parent(), self.app)
                factory.assert_called_once()
                self.assertIsInstance(first, SupporterController)
        finally:
            controller = self.app._capcap_supporter_controller
            del self.app._capcap_supporter_controller
            controller.deleteLater()
            if prior is not None:
                self.app._capcap_supporter_controller = prior


if __name__ == "__main__":
    unittest.main()
