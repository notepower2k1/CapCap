"""Production smoke test using isolated app state and a real one-second export.

Requires Wrangler login in the adjacent CapCapLandingPage checkout. Creates one
random test installation, verifies it through D1, and deletes ONLY its own rows.
Never reads admin cookies/passwords or changes the user's reporting preferences.
"""
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import time
import uuid

root = Path(__file__).resolve().parents[1]
web = root.parent / "CapCapLandingPage"
node = shutil.which("node")
if not node or not (web / "node_modules/wrangler/bin/wrangler.js").is_file():
    raise SystemExit("Node/Wrangler is required in the adjacent web checkout.")
work = root / "temp" / "usage_production" / str(uuid.uuid4())
work.mkdir(parents=True)
os.environ["CAPCAP_USAGE_DIR"] = str(work / "usage")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path[:0] = [str(root), str(root / "app"), str(root / "ui")]
from PySide6.QtWidgets import QApplication, QWidget
from controllers.usage_controller import install_usage_reporting
from services.usage_telemetry import DEFAULT_ENDPOINT, client, configure
from workflows.export_workflow import ExportWorkflow

def d1(sql):
    result = subprocess.run(
        [node, str(web / "node_modules/wrangler/bin/wrangler.js"), "d1", "execute", "DB", "--remote", "--json", "--command", sql],
        cwd=web, capture_output=True, encoding="utf-8", timeout=45,
        env={**os.environ, "WRANGLER_SEND_METRICS": "false"},
    )
    if result.returncode:
        raise RuntimeError(result.stderr or "D1 query failed")
    return json.loads(result.stdout)

def wait_sent():
    if not client._sender_lock.acquire(timeout=20):
        raise AssertionError("Sender timed out")
    client._sender_lock.release()
    if not client.last_status.startswith("Connected") or client.queued_events:
        raise AssertionError(client.last_status + f"; queued={client.queued_events}")

configure(True, DEFAULT_ENDPOINT)
requests = []
post = client._post
def tracked_post(endpoint, action, payload, token=""):
    requests.append((action, len(payload.get("events", []))))
    return post(endpoint, action, payload, token)
client._post = tracked_post
app = QApplication.instance() or QApplication([])
window = QWidget()
installation = ""
summary = {}
try:
    install_usage_reporting(app)
    wait_sent()
    installation = str(uuid.UUID(client.installation_id))
    (work / "test-installation.json").write_text(json.dumps({"installation_id": installation, "endpoint": DEFAULT_ENDPOINT}), encoding="utf-8")
    def snapshot():
        return d1(f"SELECT i.country,i.session_tracking,i.export_count,i.project_count,i.active_seconds,(SELECT COUNT(*) FROM desktop_events e WHERE e.installation_id=i.id AND e.kind='open') AS opens,(SELECT COUNT(*) FROM desktop_events e WHERE e.installation_id=i.id AND e.kind='close') AS closes FROM installations i WHERE id='{installation}';")[0]["results"][0]
    opened = snapshot()
    assert opened["opens"] == 1 and opened["closes"] == 0 and opened["session_tracking"] == 1
    window.show(); window.activateWindow(); app.processEvents()
    app._usage_controller.last_tick -= 30
    app._usage_controller.tick(); app._usage_controller.timer.stop()
    initial_requests = len(requests)
    source, output = work / "source.mp4", work / "exported.mp4"
    subprocess.run([str(root / "bin/ffmpeg/ffmpeg.exe"), "-y", "-f", "lavfi", "-i", "color=c=0x182936:s=320x180:d=1", "-f", "lavfi", "-i", "sine=frequency=440:duration=1", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(source)], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    ExportWorkflow(str(root)).run(video_path=str(source), output_path=str(output), mode="subtitle", subtitle_style={"subtitle_presentation": {"mode": "none"}}, project_temp_dir=str(work))
    assert output.is_file() and output.stat().st_size > 1000
    buffered = snapshot()
    assert len(requests) == initial_requests and buffered["export_count"] == 0, "Metrics should remain local until exit"
    started = time.monotonic(); client.flush_on_exit()
    exit_ms = round((time.monotonic() - started) * 1000, 2)
    wait_sent()
    closed = snapshot()
    assert closed["closes"] == 1 and closed["export_count"] == 1 and closed["project_count"] == 1
    assert closed["active_seconds"] >= 30
    assert requests == [("register", 0), ("events", 1), ("events", 4)], requests
    summary = {"endpoint": DEFAULT_ENDPOINT, "country": closed["country"], "requests": requests, "exit_enqueue_ms": exit_ms, "exports": closed["export_count"], "projects": closed["project_count"], "active_seconds": closed["active_seconds"]}
    print("PASS: HTTPS app open -> D1, no traffic while rendering, real export buffered -> exit -> D1.")
    print(json.dumps(summary, ensure_ascii=True))
finally:
    if hasattr(app, "_usage_controller"):
        app._usage_controller.timer.stop()
    if client._sender_lock.acquire(timeout=20):
        client._sender_lock.release()
        if not installation:
            files = list((work / "usage").glob("*.sqlite"))
            if files:
                with sqlite3.connect(files[0]) as db:
                    row = db.execute("SELECT value FROM identity WHERE key='id'").fetchone()
                    if row: installation = str(uuid.UUID(row[0]))
        if installation:
            # Only the random profile generated by this test is removed.
            sql = " ".join(f"DELETE FROM {table} WHERE installation_id='{installation}';" for table in ("desktop_events", "desktop_daily", "desktop_projects"))
            sql += f" DELETE FROM installations WHERE id='{installation}'; SELECT COUNT(*) AS remaining FROM installations WHERE id='{installation}';"
            result = d1(sql)
            assert result[-1]["results"][0]["remaining"] == 0
            summary["cleanup_confirmed"] = True
            (work / "result.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
            print("CLEANUP: removed the test installation and its events/rollups/project keys from production.")
    else:
        raise RuntimeError("Sender still busy; manual cleanup of the test profile is required")
    window.close()
