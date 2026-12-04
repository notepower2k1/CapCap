import json
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from services import usage_telemetry as usage


def test_disabled_does_not_store_or_send(tmp_path, monkeypatch):
    monkeypatch.setenv("CAPCAP_USAGE_DIR", str(tmp_path))
    usage.configure(False, usage.DEFAULT_ENDPOINT)
    usage.UsageClient().record("export", "秘密.mp4")
    assert not list(tmp_path.glob("*.sqlite"))


def test_saved_off_and_invalid_settings_do_not_enable_reporting(tmp_path, monkeypatch):
    monkeypatch.setenv("CAPCAP_USAGE_DIR", str(tmp_path))
    assert usage.settings()["enabled"] is True
    usage.configure(False, usage.DEFAULT_ENDPOINT)
    assert usage.settings()["enabled"] is False
    (tmp_path / "settings.json").write_text("broken json", encoding="utf-8")
    assert usage.settings()["enabled"] is False


def test_offline_queue_retry_deduplication_and_private_payload(tmp_path, monkeypatch):
    monkeypatch.setenv("CAPCAP_USAGE_DIR", str(tmp_path))
    usage.configure(True, "http://127.0.0.1:4175")
    client = usage.UsageClient()
    monkeypatch.setattr(client, "kick", lambda: None)
    for _ in range(2):
        client.record("project", "D:/秘密/video.mp4")
    client.record("export", "D:/秘密/video.mp4")
    def offline(*args):
        raise OSError("offline")
    monkeypatch.setattr(client, "_post", offline)
    client._sender_lock.acquire()
    client._send()
    db = sqlite3.connect(next(tmp_path.glob("*.sqlite")))
    assert db.execute("SELECT COUNT(*) FROM events").fetchone()[0] == 2
    sent = []
    def post(endpoint, action, payload, token=""):
        sent.append((action, payload))
        return {"ok": True, "accepted": len(payload.get("events", []))}
    monkeypatch.setattr(client, "_post", post)
    client._sender_lock.acquire()
    client._send()
    assert db.execute("SELECT COUNT(*) FROM events").fetchone()[0] == 0
    assert [row[0] for row in sent] == ["register", "events"]
    encoded = json.dumps(sent, ensure_ascii=False)
    assert "秘密" not in encoded and "video.mp4" not in encoded
    assert client.last_status.startswith("Connected")
    db.close()


def test_remote_http_and_credential_urls_rejected(tmp_path, monkeypatch):
    import pytest
    monkeypatch.setenv("CAPCAP_USAGE_DIR", str(tmp_path))
    for endpoint in ("http://example.com", "https://user:pass@example.com", "https://example.com/path"):
        with pytest.raises(ValueError):
            usage.configure(True, endpoint)


def test_production_default_and_failed_ack_keeps_queue(tmp_path, monkeypatch):
    monkeypatch.setenv("CAPCAP_USAGE_DIR", str(tmp_path))
    assert usage.settings() == {"enabled": True, "endpoint": usage.DEFAULT_ENDPOINT}
    usage.configure(True, "http://127.0.0.1:4175")
    client = usage.UsageClient()
    monkeypatch.setattr(client, "kick", lambda: None)
    client.record("export", "video.mp4")
    monkeypatch.setattr(client, "_post", lambda *args, **kwargs: {})
    client._sender_lock.acquire()
    client._send()
    with sqlite3.connect(next(tmp_path.glob("*.sqlite"))) as db:
        assert db.execute("SELECT COUNT(*) FROM events").fetchone()[0] == 1
    assert client.last_status.startswith("Offline")


def test_backlog_drains_multiple_batches(tmp_path, monkeypatch):
    monkeypatch.setenv("CAPCAP_USAGE_DIR", str(tmp_path))
    usage.configure(True, "http://127.0.0.1:4175")
    client = usage.UsageClient()
    monkeypatch.setattr(client, "kick", lambda: None)
    for _ in range(90):
        client.record("export", "video.mp4")
    batches = []
    def post(endpoint, action, payload, token=""):
        if action == "events":
            batches.append(len(payload["events"]))
        return {"ok": True, "accepted": len(payload.get("events", []))}
    monkeypatch.setattr(client, "_post", post)
    client._sender_lock.acquire()
    client._send()
    assert batches == [40, 40, 10]
    assert client.queued_events == 0
    assert client.installation_id and client.last_success


def test_samples_stay_local_and_compacted_retries_are_immutable(tmp_path, monkeypatch):
    monkeypatch.setenv("CAPCAP_USAGE_DIR", str(tmp_path))
    usage.configure(True, usage.DEFAULT_ENDPOINT)
    client = usage.UsageClient()
    sent = []
    def fail(endpoint, action, payload, token=""):
        if action == "events":
            sent.extend(payload["events"])
            raise OSError("acknowledgement lost")
        return {"ok": True}
    monkeypatch.setattr(client, "_post", fail)
    for _ in range(60):
        client.record("heartbeat", active_seconds=30)
    assert sent == [], "Sampling must never trigger a network flush"
    client._sender_lock.acquire()
    client._send()
    frozen = {event["id"]: event for event in sent}
    assert len(frozen) < 60
    assert sum(event["active_seconds"] for event in sent) == 1800
    client.record("heartbeat", active_seconds=30)
    acknowledged = []
    def ok(endpoint, action, payload, token=""):
        acknowledged.extend(payload.get("events", []))
        return {"ok": True, "accepted": len(payload.get("events", []))}
    monkeypatch.setattr(client, "_post", ok)
    client._sender_lock.acquire()
    client._send()
    assert sum(event["active_seconds"] for event in acknowledged) == 1830
    assert all(event == frozen[event["id"]] for event in acknowledged if event["id"] in frozen)
    assert client.queued_events == 0


def test_exit_never_waits_for_sender(tmp_path, monkeypatch):
    monkeypatch.setenv("CAPCAP_USAGE_DIR", str(tmp_path))
    usage.configure(True, usage.DEFAULT_ENDPOINT)
    client = usage.UsageClient()
    original_kick = client.kick
    monkeypatch.setattr(client, "kick", lambda **kwargs: None)
    client.start_session()
    class BusyLock:
        def acquire(self, *, blocking):
            assert blocking is False
            return False
    client._sender_lock = BusyLock()
    monkeypatch.setattr(client, "kick", original_kick)
    client.flush_on_exit()
    with sqlite3.connect(next(tmp_path.glob("*.sqlite"))) as db:
        kinds = [json.loads(row[0])["kind"] for row in db.execute("SELECT payload FROM events")]
    assert "open" in kinds and "close" in kinds


def test_real_local_http_outage_then_recovery(tmp_path, monkeypatch):
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    import threading
    monkeypatch.setenv("CAPCAP_USAGE_DIR", str(tmp_path))
    available = threading.Event()
    received = []
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass
        def do_POST(self):
            assert self.headers["User-Agent"] == f"CapCap/{usage.APP_VERSION}"
            payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            received.append((self.path, payload))
            self.send_response(200 if available.is_set() else 503)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps({"ok": True, "accepted": len(payload.get("events", []))}).encode())
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        usage.configure(True, f"http://127.0.0.1:{server.server_port}")
        client = usage.UsageClient()
        client.record("heartbeat", active_seconds=30)
        client.kick(force=True)
        assert client._sender_lock.acquire(timeout=5)
        client._sender_lock.release()
        assert client.last_status == "Offline · HTTP 503"
        with sqlite3.connect(next(tmp_path.glob("*.sqlite"))) as db:
            assert db.execute("SELECT COUNT(*) FROM events").fetchone()[0] == 1
        available.set()
        client.kick(force=True)
        assert client._sender_lock.acquire(timeout=5)
        client._sender_lock.release()
        assert client.last_status.startswith("Connected")
        assert client.queued_events == 0
        assert received[-1][0] == "/api/telemetry/events"
        assert received[-1][1]["events"][0]["active_seconds"] == 30
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_startup_reports_without_a_popup(tmp_path, monkeypatch):
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ui"))
    monkeypatch.setenv("CAPCAP_USAGE_DIR", str(tmp_path))
    events = []
    monkeypatch.setattr(usage.client, "record", lambda *args, **kwargs: events.append(args))
    monkeypatch.setattr(usage.client, "kick", lambda **kwargs: None)
    from PySide6.QtWidgets import QApplication, QMessageBox
    from controllers.usage_controller import UsageController
    app = QApplication.instance() or QApplication([])
    def unexpected(*args):
        raise AssertionError("Background reporting must not show a startup popup")
    monkeypatch.setattr(QMessageBox, "question", unexpected)
    existing_widgets = set(app.topLevelWidgets())
    controller = UsageController(app)
    app.processEvents()
    assert set(app.topLevelWidgets()) == existing_widgets
    assert len(events) == 1 and events[0][0] == "open"
    assert usage.settings()["enabled"] is True
    controller.timer.stop()
    app.removeEventFilter(controller)
    usage.client._session_id = ""
