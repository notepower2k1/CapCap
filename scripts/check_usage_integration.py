"""Exercise real Qt activity sampling + real FFmpeg export against the local API.

Start CapCapLandingPage's `npm run test:desktop` first. Isolated reporting state
under temp/usage_integration; never changes the user's reporting preferences.
"""
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import urllib.request

root = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(root), str(root / "app"), str(root / "ui")]
work = root / "temp" / "usage_integration"
work.mkdir(parents=True, exist_ok=True)
os.environ["CAPCAP_USAGE_DIR"] = str(work / "usage")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtWidgets import QApplication, QWidget
from controllers.usage_controller import install_usage_reporting
from services.usage_telemetry import configure, client
from workflows.export_workflow import ExportWorkflow

endpoint = "http://127.0.0.1:4175"
def report():
    with urllib.request.urlopen(endpoint + "/api/admin/analytics?fresh=1", timeout=5) as r:
        return json.load(r)

before = report()["metrics"]["export_count"]
configure(True, endpoint)
app = QApplication.instance() or QApplication([])
install_usage_reporting(app)
window = QWidget()
window.show()
window.activateWindow()
app.processEvents()
app._usage_controller.last_tick -= 30
app._usage_controller.tick()
source = work / "source.mp4"
output = work / "exported.mp4"
subprocess.run([str(root / "bin/ffmpeg/ffmpeg.exe"), "-y", "-f", "lavfi", "-i", "color=c=0x182936:s=320x180:d=1", "-f", "lavfi", "-i", "sine=frequency=440:duration=1", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(source)], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
workflow = ExportWorkflow(str(root))
workflow.run(video_path=str(source), output_path=str(output), mode="subtitle", subtitle_style={"subtitle_presentation": {"mode": "none"}}, project_temp_dir=str(work))
assert output.is_file() and output.stat().st_size > 1000
deadline = time.monotonic() + 15
while time.monotonic() < deadline:
    client.kick(force=True)
    app.processEvents()
    result = report()
    if result["metrics"]["export_count"] == before + 1:
        break
    time.sleep(0.1)
else:
    raise AssertionError("Real export was not reported: " + client.last_status)
assert result["metrics"]["daily_active"] >= 1
assert result["metrics"]["projects_today"] >= 1
assert result["metrics"]["online_now"] >= 1
try:
    workflow.run(video_path=str(source), output_path=str(work / "failed.mp4"), mode="invalid-test-mode", project_temp_dir=str(work))
except ValueError:
    pass
else:
    raise AssertionError("Invalid export mode unexpectedly succeeded")
client.kick()
assert report()["metrics"]["export_count"] == before + 1, "Failed export must not count"
client.flush_on_exit()
deadline = time.monotonic() + 10
while time.monotonic() < deadline:
    with urllib.request.urlopen(endpoint + "/api/admin/installation/" + client.installation_id, timeout=5) as response:
        details = json.load(response)
    if details["installation"]["online"] == 0:
        break
    client.kick(force=True)
    time.sleep(0.1)
else:
    raise AssertionError("The close signal did not mark the installation offline")
print("PASS: Qt heartbeat -> API -> SQLite; real FFmpeg export increments Export Count exactly once.")
print("PASS: best-effort exit flush marks the installation offline; GUI shutdown does not wait.")
print(json.dumps(result["metrics"], ensure_ascii=True))
window.close()
