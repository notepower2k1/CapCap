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


def _stored_events(usage_dir):
    with sqlite3.connect(next(Path(usage_dir).glob("*.sqlite"))) as db:
        return [json.loads(row[0]) for row in db.execute("SELECT payload FROM events ORDER BY created")]


def test_export_event_includes_sanitized_efficiency_metrics(tmp_path, monkeypatch):
    monkeypatch.setenv("CAPCAP_USAGE_DIR", str(tmp_path))
    usage.configure(True, "http://127.0.0.1:4175")
    client = usage.UsageClient()
    monkeypatch.setattr(client, "kick", lambda: None)
    client.record(
        "export",
        "D:/secret/project.mp4",
        video_duration_seconds=125.4,
        export_elapsed_seconds=42.2,
        export_mode="BOTH",
        export_encoder="h264_nvenc",
        export_features=["transform", "blur", "time_warp", "blur", "unknown"],
    )
    client.record(
        "export",
        "D:/secret/project.mp4",
        export_encoder="h264_qsv",
        export_features=["bad"],
    )
    events = _stored_events(tmp_path)
    full = next(event for event in events if event.get("export_encoder") == "nvenc")
    assert full["video_duration_seconds"] == 125
    assert full["export_elapsed_seconds"] == 42
    assert full["export_mode"] == "both"
    assert full["export_features"] == ["blur", "time_warp", "transform"]
    stripped = next(event for event in events if event["id"] != full["id"])
    assert stripped["export_encoder"] == "qsv"
    assert "export_features" not in stripped
    assert "export_mode" not in stripped


def test_export_failure_and_cancel_metrics_are_limited(tmp_path, monkeypatch):
    monkeypatch.setenv("CAPCAP_USAGE_DIR", str(tmp_path))
    usage.configure(True, "http://127.0.0.1:4175")
    client = usage.UsageClient()
    monkeypatch.setattr(client, "kick", lambda: None)
    client.record(
        "export_failed",
        "video.mp4",
        video_duration_seconds=90,
        export_elapsed_seconds=7,
        export_mode="voice",
        export_encoder="h264_amf",
        export_error="DISK",
        export_features=["blur"],
    )
    client.record(
        "export_canceled",
        "video.mp4",
        video_duration_seconds=90,
        export_elapsed_seconds=3,
        export_mode="subtitle",
        export_encoder="libx264",
        export_error="disk",
        export_features=["blur"],
    )
    events = _stored_events(tmp_path)
    failed = next(event for event in events if event["kind"] == "export_failed")
    canceled = next(event for event in events if event["kind"] == "export_canceled")
    assert failed["export_error"] == "disk"
    assert failed["export_encoder"] == "amf"
    assert failed["export_mode"] == "voice"
    assert failed["video_duration_seconds"] == 90
    assert failed["export_elapsed_seconds"] == 7
    assert "export_features" not in failed
    assert canceled["export_encoder"] == "libx264"
    assert canceled["export_mode"] == "subtitle"
    assert "export_error" not in canceled
    assert "export_features" not in canceled
    assert canceled["video_duration_seconds"] == 90
    assert canceled["export_elapsed_seconds"] == 3


def test_engine_events_validate_fields_and_dedup_same_day(tmp_path, monkeypatch):
    monkeypatch.setenv("CAPCAP_USAGE_DIR", str(tmp_path))
    usage.configure(True, "http://127.0.0.1:4175")
    client = usage.UsageClient()
    monkeypatch.setattr(client, "kick", lambda: None)
    project = "D:/秘密/private_video.mp4"
    client.record("engine", project, engine_stage="bad", engine_name="whisper")
    client.record("engine", project, engine_stage="asr", engine_name="   ")
    client.record("engine", project, engine_stage="asr", engine_name="Faster Whisper")
    client.record("engine", project, engine_stage="asr", engine_name="faster_whisper")
    client.record("engine", project, engine_stage="asr", engine_name="sensevoice")
    events = _stored_events(tmp_path)
    assert [event["kind"] for event in events] == ["engine", "engine"]
    assert {event["engine_name"] for event in events} == {"faster_whisper", "sensevoice"}
    assert {event["engine_stage"] for event in events} == {"asr"}
    encoded = json.dumps(events, ensure_ascii=False)
    assert "秘密" not in encoded and "private_video" not in encoded and ".mp4" not in encoded


def test_h264_encoder_tag_helpers_track_last_used_encoding():
    import h264_encoding as enc
    assert enc.normalize_encoder_tag("h264_nvenc") == "nvenc"
    assert enc.normalize_encoder_tag(" NVENC ") == "nvenc"
    assert enc.normalize_encoder_tag("h264_qsv") == "qsv"
    assert enc.normalize_encoder_tag("qsv") == "qsv"
    assert enc.normalize_encoder_tag("h264_amf") == "amf"
    assert enc.normalize_encoder_tag("amf") == "amf"
    assert enc.normalize_encoder_tag("libx264") == "libx264"
    assert enc.normalize_encoder_tag("unknown") == ""
    enc.reset_last_used_encoder()
    assert enc.get_last_used_encoder() == ""
    enc.record_last_used_encoder("h264_qsv")
    assert enc.get_last_used_encoder() == "qsv"
    enc.record_last_used_encoder("bad")
    assert enc.get_last_used_encoder() == ""


def _make_stubbed_export_workflow(tmp_path, monkeypatch):
    import app.workflows.export_workflow as export_module
    from app.workflows.export_workflow import ExportWorkflow
    monkeypatch.setattr(export_module, "_release_gpu_models_for_export", lambda: None)
    workflow = ExportWorkflow(str(tmp_path))
    monkeypatch.setattr(workflow, "_load_state", lambda *args, **kwargs: None)
    monkeypatch.setattr(workflow, "_extract_overlay_layers", lambda state: ([], [], [], []))
    monkeypatch.setattr(workflow, "_ensure_subtitle_ass", lambda *args, **kwargs: "")
    monkeypatch.setattr(workflow, "_resolve_target_dimensions", lambda *args, **kwargs: (640, 360))
    monkeypatch.setattr(workflow, "_resolve_target_fps", lambda *args, **kwargs: None)
    monkeypatch.setattr(workflow, "_get_video_duration", lambda path: 12.6)
    monkeypatch.setattr(workflow.engine_runtime, "get_video_dimensions", lambda path: (640, 360))
    return workflow


def test_export_workflow_records_sanitized_export_event(tmp_path, monkeypatch):
    import h264_encoding
    usage_dir = tmp_path / "usage"
    monkeypatch.setenv("CAPCAP_USAGE_DIR", str(usage_dir))
    usage.configure(True, "http://127.0.0.1:4175")
    workflow = _make_stubbed_export_workflow(tmp_path, monkeypatch)
    video = tmp_path / "secret_input_clip.mp4"
    output = tmp_path / "secret_output_export.mp4"
    video.write_bytes(b"source")

    def fake_export(**kwargs):
        h264_encoding.record_last_used_encoder("h264_nvenc")
        Path(kwargs["output_path"]).write_bytes(b"exported")

    monkeypatch.setattr(workflow, "_export_subtitle_video", fake_export)
    result = workflow.run(video_path=str(video), output_path=str(output), mode="subtitle", preview_only=False)
    assert result == str(output)
    events = _stored_events(usage_dir)
    export_event = next(event for event in events if event["kind"] == "export")
    assert export_event["export_mode"] == "subtitle"
    assert export_event["export_encoder"] == "nvenc"
    assert export_event["video_duration_seconds"] == 13
    assert export_event["export_elapsed_seconds"] >= 1
    assert "export_error" not in export_event
    encoded = json.dumps(events, ensure_ascii=False)
    assert "secret_input_clip" not in encoded
    assert "secret_output_export" not in encoded
    assert str(tmp_path) not in encoded


def test_export_workflow_records_error_class_without_leaking_details(tmp_path, monkeypatch):
    import pytest
    usage_dir = tmp_path / "usage"
    monkeypatch.setenv("CAPCAP_USAGE_DIR", str(usage_dir))
    usage.configure(True, "http://127.0.0.1:4175")
    workflow = _make_stubbed_export_workflow(tmp_path, monkeypatch)
    video = tmp_path / "secret_fail_input.mp4"
    output = tmp_path / "secret_fail_output.mp4"
    video.write_bytes(b"source")

    def fail_export(**kwargs):
        raise OSError(28, "No space left on device for " + str(output))

    monkeypatch.setattr(workflow, "_export_subtitle_video", fail_export)
    with pytest.raises(OSError):
        workflow.run(video_path=str(video), output_path=str(output), mode="subtitle", preview_only=False)
    events = _stored_events(usage_dir)
    failed = next(event for event in events if event["kind"] == "export_failed")
    assert failed["export_error"] == "disk"
    assert failed["export_mode"] == "subtitle"
    assert failed["video_duration_seconds"] == 13
    assert "export_features" not in failed
    encoded = json.dumps(events, ensure_ascii=False)
    assert "secret_fail" not in encoded
    assert "No space" not in encoded
    assert str(tmp_path) not in encoded


def test_export_workflow_records_cancel_event_without_leaking_details(tmp_path, monkeypatch):
    import pytest
    usage_dir = tmp_path / "usage"
    monkeypatch.setenv("CAPCAP_USAGE_DIR", str(usage_dir))
    usage.configure(True, "http://127.0.0.1:4175")
    workflow = _make_stubbed_export_workflow(tmp_path, monkeypatch)
    video = tmp_path / "secret_cancel_input.mp4"
    output = tmp_path / "secret_cancel_output.mp4"
    video.write_bytes(b"source")

    def cancel_export(**kwargs):
        raise InterruptedError("Export canceled for " + str(output))

    monkeypatch.setattr(workflow, "_export_subtitle_video", cancel_export)
    with pytest.raises(InterruptedError):
        workflow.run(video_path=str(video), output_path=str(output), mode="subtitle", preview_only=False)
    events = _stored_events(usage_dir)
    canceled = next(event for event in events if event["kind"] == "export_canceled")
    assert canceled["export_mode"] == "subtitle"
    assert "export_error" not in canceled
    assert "export_features" not in canceled
    assert canceled["video_duration_seconds"] == 13
    encoded = json.dumps(events, ensure_ascii=False)
    assert "secret_cancel" not in encoded
    assert "Export canceled for" not in encoded
    assert str(tmp_path) not in encoded
