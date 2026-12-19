"""
Browser AI Bridge Provider for CapCap.

Bridges CapCap desktop translation orchestrator with browser-based AI chats
(Google Gemini Web and ChatGPT Web) via a local HTTP bridge server and
a companion browser extension.
"""

from collections import deque
import http.server
import json
import os
import socket
import threading
import time
import urllib.parse
import urllib.request
import uuid
import webbrowser

from ..errors import (
    BrowserBridgeConnectionError, BrowserExtensionDisconnectedError,
    TranslationConfigError, TranslationProviderError, TranslationValidationError,
)
from ..prompt_builder import build_translation_messages
from ..srt_utils import parse_numbered_line_items, validate_texts


class BrowserAITimeoutError(TranslationProviderError):
    """Raised when a browser AI prompt execution times out waiting for response."""


class BrowserBridgeRequestHandler(http.server.BaseHTTPRequestHandler):
    """HTTP request handler for BrowserBridgeServer."""

    protocol_version = "HTTP/1.1"

    def log_message(self, format, *args):
        if os.getenv("CAPCAP_BROWSER_BRIDGE_DEBUG", "0").strip().lower() in ("1", "true", "yes"):
            super().log_message(format, *args)

    def _send_cors_headers(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, Authorization")

    def do_OPTIONS(self):
        self.send_response(204)
        self._send_cors_headers()
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _send_json(self, status_code: int, data: dict):
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        try:
            self.send_response(status_code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self._send_cors_headers()
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        except ConnectionError as exc:
            # An extension poll/heartbeat may be aborted while its reply is
            # being written. The connection cannot carry a second 500 response.
            self.close_connection = True
            self.log_message("Client disconnected during %s %s (%s)", self.command, self.path, type(exc).__name__)

    def _read_json_body(self) -> dict:
        try:
            content_length = int(self.headers.get("Content-Length", 0))
            if content_length <= 0:
                return {}
            raw_body = self.rfile.read(content_length)
            if not raw_body:
                return {}
            return json.loads(raw_body.decode("utf-8"))
        except Exception:
            return {}

    def _extract_platforms(self, body: dict) -> list[str]:
        platforms = []
        if isinstance(body.get("platforms"), list):
            platforms.extend(body["platforms"])
        elif isinstance(body.get("platforms"), str):
            platforms.extend([p.strip() for p in body["platforms"].split(",") if p.strip()])
        if not platforms:
            parsed = urllib.parse.urlparse(self.path)
            query = urllib.parse.parse_qs(parsed.query)
            for p_val in query.get("platforms", []):
                platforms.extend([p.strip() for p in p_val.split(",") if p.strip()])
        return platforms

    def do_GET(self):
        try:
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path.rstrip("/")
            if path == "/status":
                self._send_json(200, self.server.get_status())
            elif path == "/heartbeat":
                platforms = self._extract_platforms({})
                self.server.update_heartbeat(platforms)
                resp = {
                    "ok": True,
                    "sync_state": self.server.get_sync_state(),
                    "canceled_task_ids": self.server.get_canceled_task_ids(),
                }
                self._send_json(200, resp)
            elif path == "/poll":
                platforms = self._extract_platforms({})
                self.server.update_heartbeat(platforms)
                task = self.server.pop_pending_task()
                resp = {
                    "ok": True,
                    "has_task": task is not None,
                    "sync_state": self.server.get_sync_state(),
                    "canceled_task_ids": self.server.get_canceled_task_ids(),
                }
                if task is not None:
                    resp["task"] = task
                self._send_json(200, resp)
            elif path == "/ipc/task_result":
                query = urllib.parse.parse_qs(parsed.query)
                task_id = query.get("task_id", [""])[0]
                with self.server._lock:
                    record = self.server._tasks.get(task_id)
                    done = record["event"].is_set() if record else False
                    result = record.get("result") if record else None
                    task_status = str(record.get("status", "unknown")) if record else "unknown"
                    progress = record.get("progress") if record else None
                self._send_json(200, {
                    "ok": True,
                    "done": done,
                    "result": result,
                    "status": task_status,
                    "progress": progress,
                })
            elif path == "":
                self._send_json(200, {"ok": True, "service": "CapCap Browser AI Bridge Server"})
            else:
                self._send_json(404, {"ok": False, "error": "Not Found"})
        except Exception as exc:
            self._send_json(500, {"ok": False, "error": str(exc)})

    def do_POST(self):
        try:
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path.rstrip("/")
            if path == "/heartbeat":
                body = self._read_json_body()
                platforms = self._extract_platforms(body)
                self.server.update_heartbeat(platforms)
                resp = {
                    "ok": True,
                    "sync_state": self.server.get_sync_state(),
                    "canceled_task_ids": self.server.get_canceled_task_ids(),
                }
                self._send_json(200, resp)
            elif path == "/poll":
                body = self._read_json_body()
                platforms = self._extract_platforms(body)
                self.server.update_heartbeat(platforms)
                task = self.server.pop_pending_task()
                resp = {
                    "ok": True,
                    "has_task": task is not None,
                    "sync_state": self.server.get_sync_state(),
                    "canceled_task_ids": self.server.get_canceled_task_ids(),
                }
                if task is not None:
                    resp["task"] = task
                self._send_json(200, resp)
            elif path == "/result":
                body = self._read_json_body()
                task_id = body.get("task_id", "")
                success = bool(body.get("success", False))
                text = body.get("text", "")
                error = body.get("error", "")
                self.server.record_task_result(task_id, success, text=text, error=error)
                self._send_json(200, {"ok": True})
            elif path == "/progress":
                body = self._read_json_body()
                self.server.record_task_progress(body.get("task_id", ""), body)
                self._send_json(200, {"ok": True})
            elif path == "/ipc/update_sync_state":
                body = self._read_json_body()
                self.server.update_sync_state(**body)
                self._send_json(200, {"ok": True})
            elif path == "/ipc/enqueue_task":
                body = self._read_json_body()
                if body.get("fire_and_forget"):
                    task_dict = body.get("task_dict") or body.get("payload") or {}
                    task_id = self.server.enqueue_fire_and_forget_task(task_dict)
                else:
                    task_type = body.get("task_type", "translate")
                    payload = body.get("payload", {})
                    timeout = float(body.get("timeout", 240.0))
                    task_id, _ = self.server.enqueue_task(task_type, payload, timeout)
                self._send_json(200, {"ok": True, "task_id": task_id})
            elif path == "/ipc/cancel_task":
                body = self._read_json_body()
                task_id = body.get("task_id", "")
                self.server.cancel_task(task_id)
                self._send_json(200, {"ok": True})
            else:
                self._send_json(404, {"ok": False, "error": "Not Found"})
        except Exception as exc:
            self._send_json(500, {"ok": False, "error": str(exc)})


class BrowserBridgeServer(http.server.ThreadingHTTPServer):
    """Thread-safe local HTTP bridge server for browser AI extension."""

    daemon_threads = True
    # On Windows SO_REUSEADDR permits a second listening server on the same
    # port. Its private heartbeat/task state then diverges from the GUI's.
    allow_reuse_address = os.name != "nt"

    def server_bind(self):
        if os.name == "nt":
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()

    def __init__(self, host: str = "127.0.0.1", port: int | None = None):
        if port is None:
            try:
                port = int(os.getenv("CAPCAP_BROWSER_BRIDGE_PORT", "18765"))
            except (ValueError, TypeError):
                port = 18765
        self.host = host
        self.requested_port = port
        self._lock = threading.RLock()
        self._last_heartbeat_time: float | None = None
        self._active_platforms: list[str] = []
        self._pending_tasks: deque[dict] = deque()
        self._tasks: dict[str, dict] = {}
        self._canceled_dispatched: deque[str] = deque(maxlen=50)
        self._is_running = False
        self._server_thread: threading.Thread | None = None

        self._sync_state = {
            "selected_provider": "browser_ai",
            "platform": "gemini",
            "platform_label": "Google Gemini Web",
            "temporary_chat": True,
            "is_translating": False,
            "operation": "idle",
            "current_batch": 0,
            "total_batches": 0,
            "completed_cues": 0,
            "total_cues": 0,
            "progress_percent": 0,
            "status_message": "Sẵn sàng đồng bộ với CapCap",
        }

        super().__init__((host, port), BrowserBridgeRequestHandler)
        self.actual_port = self.server_address[1]

    @property
    def is_running(self) -> bool:
        return self._is_running

    @property
    def extension_connected(self) -> bool:
        with self._lock:
            if self._last_heartbeat_time is None:
                return False
            return (time.monotonic() - self._last_heartbeat_time) <= 10.0

    def update_heartbeat(self, platforms: list[str] | None = None):
        with self._lock:
            self._last_heartbeat_time = time.monotonic()
            if platforms:
                normalized = []
                for p in platforms:
                    if isinstance(p, str):
                        clean = p.strip().lower()
                        if clean and clean not in normalized:
                            normalized.append(clean)
                if normalized:
                    self._active_platforms = normalized

    def get_sync_state(self) -> dict:
        with self._lock:
            state = dict(self._sync_state)
            if not state.get("is_translating"):
                current_plat = os.getenv("CAPCAP_BROWSER_AI_PLATFORM", "gemini").strip().lower()
                if "chatgpt" in current_plat or "gpt" in current_plat:
                    default_plat = "chatgpt"
                    default_label = "ChatGPT Web"
                else:
                    default_plat = "gemini"
                    default_label = "Google Gemini Web"
                temp_chat = str(os.getenv("CAPCAP_BROWSER_AI_TEMP_CHAT", "1")).strip().lower() not in ("0", "false", "no")
                state["platform"] = default_plat
                state["platform_label"] = default_label
                state["temporary_chat"] = temp_chat
                state["gemini_account_index"] = normalize_gemini_account_index(
                    os.getenv("CAPCAP_BROWSER_AI_GEMINI_ACCOUNT", "0")
                )
                if default_plat == "chatgpt":
                    state["browser_model"] = str(os.getenv("CAPCAP_BROWSER_AI_CHATGPT_MODEL", "")).strip()
                else:
                    state["browser_model"] = str(os.getenv("CAPCAP_BROWSER_AI_GEMINI_MODEL", "")).strip()

            state["status_text"] = state.get("status_message", "")
            state["translated_subs"] = state.get("completed_cues", 0)
            state["total_subs"] = state.get("total_cues", 0)
            return state

    def update_sync_state(self, **kwargs):
        with self._lock:
            self._sync_state.update(kwargs)

    def get_status(self) -> dict:
        with self._lock:
            now = time.monotonic()
            connected = (self._last_heartbeat_time is not None) and ((now - self._last_heartbeat_time) <= 10.0)
            last_seen = round(now - self._last_heartbeat_time, 2) if self._last_heartbeat_time else None
            return {
                "ok": True,
                "service": "CapCap Browser AI Bridge Server",
                "pid": os.getpid(),
                "port": self.actual_port,
                "extension_connected": connected,
                "last_seen_seconds": last_seen,
                "active_platforms": list(self._active_platforms),
                "pending_tasks": len(self._pending_tasks),
                "sync_state": self.get_sync_state(),
            }

    def enqueue_task(self, task_type: str, payload: dict, timeout: float = 240.0) -> tuple[str, threading.Event]:
        with self._lock:
            task_id = f"task-{int(time.time() * 1000)}-{uuid.uuid4().hex[:8]}"
            task = {
                "id": task_id,
                "type": task_type,
                **payload,
                "created_at": time.time(),
                "timeout": timeout,
            }
            event = threading.Event()
            self._tasks[task_id] = {
                "task": task,
                "event": event,
                "result": None,
                "status": "pending",
            }
            self._pending_tasks.append(task)
            return task_id, event

    def enqueue_fire_and_forget_task(self, task_dict: dict) -> str:
        with self._lock:
            task = dict(task_dict)
            if "id" not in task:
                task["id"] = f"task-{int(time.time() * 1000)}-{uuid.uuid4().hex[:8]}"
            task["created_at"] = time.time()
            self._pending_tasks.append(task)
            return task["id"]

    def pop_pending_task(self) -> dict | None:
        with self._lock:
            if not self._pending_tasks:
                return None
            task = self._pending_tasks.popleft()
            task_id = task.get("id")
            if task_id in self._tasks:
                self._tasks[task_id]["status"] = "dispatched"
            return task

    def record_task_result(self, task_id: str, success: bool, text: str = "", error: str = "") -> bool:
        with self._lock:
            task_record = self._tasks.get(task_id)
            if not task_record:
                return False
            task_record["result"] = {
                "task_id": task_id,
                "success": bool(success),
                "text": text or "",
                "error": error or "",
            }
            task_record["status"] = "completed" if success else "error"
            task_record["event"].set()
            return True

    def cancel_task(self, task_id: str):
        with self._lock:
            self._pending_tasks = deque(t for t in self._pending_tasks if t.get("id") != task_id)
            if task_id in self._tasks:
                if self._tasks[task_id].get("status") == "dispatched":
                    if task_id not in self._canceled_dispatched:
                        self._canceled_dispatched.append(task_id)
                self._tasks[task_id]["status"] = "canceled"
                self._tasks[task_id]["event"].set()

    def get_canceled_task_ids(self) -> list[str]:
        with self._lock:
            return sorted(list(self._canceled_dispatched))

    def get_task_result(self, task_id: str) -> dict | None:
        with self._lock:
            record = self._tasks.get(task_id)
            return record.get("result") if record else None

    def get_task_status(self, task_id: str) -> str:
        with self._lock:
            record = self._tasks.get(task_id)
            return str(record.get("status", "unknown")) if record else "unknown"

    def record_task_progress(self, task_id: str, progress: dict) -> bool:
        clean = dict(progress or {}) if isinstance(progress, dict) else {}
        clean["received_at"] = time.time()
        should_log = False
        with self._lock:
            record = self._tasks.get(task_id)
            if record is None:
                return False
            prev = record.get("progress")
            prev_phase = prev.get("phase") if isinstance(prev, dict) else None
            prev_chars = int(prev.get("chars") or 0) if isinstance(prev, dict) else 0
            cur_phase = clean.get("phase")
            cur_chars = int(clean.get("chars") or 0)
            if cur_phase != prev_phase or (prev_chars == 0 and cur_chars > 0):
                should_log = True
            record["progress"] = clean
        if should_log:
            print(
                f"[Browser AI] Progress task={task_id} phase={clean.get('phase')} "
                f"chars={clean.get('chars')} generating={clean.get('generating')} "
                f"complete={clean.get('complete')} streaming={clean.get('streaming')} "
                f"visibility={clean.get('visibility')}",
                flush=True,
            )
        return True

    def get_task_progress(self, task_id: str) -> dict | None:
        with self._lock:
            record = self._tasks.get(task_id)
            prog = record.get("progress") if record else None
            return dict(prog) if isinstance(prog, dict) else None

    def start(self):
        if self._is_running:
            return
        self._is_running = True
        self._server_thread = threading.Thread(
            target=self.serve_forever,
            daemon=True,
            name="BrowserBridgeServerThread",
        )
        self._server_thread.start()

    def stop(self):
        if not self._is_running:
            return
        self._is_running = False
        try:
            self.shutdown()
        except Exception:
            pass
        try:
            self.server_close()
        except Exception:
            pass
        if self._server_thread and self._server_thread.is_alive():
            self._server_thread.join(timeout=2.0)


class RemoteBridgeClient:
    """Client proxying bridge operations to an existing BrowserBridgeServer on 127.0.0.1:18765."""

    def __init__(self, host: str = "127.0.0.1", port: int = 18765):
        self.host = host
        self.port = port
        self.actual_port = port
        self.base_url = f"http://{host}:{port}"
        self._cached_results: dict[str, dict | None] = {}
        self._lock = threading.RLock()
        self._last_transport_error = ""
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    @property
    def is_running(self) -> bool:
        status = self.get_status()
        return (
            status.get("ok") is True
            and status.get("port") == self.port
            and status.get("service", "CapCap Browser AI Bridge Server") == "CapCap Browser AI Bridge Server"
        )

    def stop(self):
        pass

    def _post(self, path: str, data: dict) -> dict:
        return self._request(path, data)

    def _get(self, path: str) -> dict:
        return self._request(path)

    def _request(self, path: str, data: dict | None = None) -> dict:
        try:
            req = urllib.request.Request(
                f"{self.base_url}{path}",
                data=json.dumps(data).encode("utf-8") if data is not None else None,
                headers={"Content-Type": "application/json"},
                method="POST" if data is not None else "GET",
            )
            with self._opener.open(req, timeout=5.0) as resp:
                raw = resp.read().decode("utf-8")
                result = json.loads(raw) if raw else {}
                if not isinstance(result, dict):
                    raise ValueError("Bridge returned a non-object response")
                if self._last_transport_error:
                    print(f"[Browser Bridge] IPC recovered pid={os.getpid()} endpoint={self.base_url}", flush=True)
                self._last_transport_error = ""
                return result
        except Exception as exc:
            detail = f"{type(exc).__name__}: {exc}"
            if detail != self._last_transport_error:
                print(f"[Browser Bridge] IPC failed pid={os.getpid()} endpoint={self.base_url} "
                      f"path={path.split('?')[0]} error={detail}", flush=True)
            self._last_transport_error = detail
            return {"ok": False, "error": detail}

    @property
    def extension_connected(self) -> bool:
        status = self.get_status()
        return bool(status.get("extension_connected", False))

    def get_status(self) -> dict:
        return self._get("/status")

    def get_sync_state(self) -> dict:
        status = self.get_status()
        return status.get("sync_state", {})

    def update_sync_state(self, **kwargs):
        self._post("/ipc/update_sync_state", kwargs)

    def enqueue_fire_and_forget_task(self, task_dict: dict) -> str:
        res = self._post("/ipc/enqueue_task", {"fire_and_forget": True, "task_dict": task_dict})
        return res.get("task_id", "")

    def enqueue_task(self, task_type: str, payload: dict, timeout: float = 240.0) -> tuple[str, threading.Event]:
        res = self._post("/ipc/enqueue_task", {
            "fire_and_forget": False,
            "task_type": task_type,
            "payload": payload,
            "timeout": timeout,
        })
        task_id = res.get("task_id", "")
        if not res.get("ok") or not task_id:
            raise BrowserBridgeConnectionError(
                f"Browser Bridge enqueue failed at {self.base_url}: {res.get('error') or 'Missing task ID'}"
            )
        event = threading.Event()

        def _poll_result():
            start_poll = time.monotonic()
            while not event.is_set():
                if time.monotonic() - start_poll >= timeout + 5.0:
                    break
                check = self._get(f"/ipc/task_result?task_id={urllib.parse.quote(task_id)}")
                if check.get("done"):
                    with self._lock:
                        self._cached_results[task_id] = check.get("result")
                    event.set()
                    break
                time.sleep(0.2)

        poll_thread = threading.Thread(target=_poll_result, daemon=True, name=f"RemoteBridgePoll-{task_id}")
        poll_thread.start()
        return task_id, event

    def wait_for_task(self, task_id: str, timeout: float = 240.0, is_canceled=None) -> dict:
        start_wait = time.monotonic()
        while time.monotonic() - start_wait < timeout:
            if is_canceled and is_canceled():
                self.cancel_task(task_id)
                raise InterruptedError("Translation canceled by user.")
            check = self._get(f"/ipc/task_result?task_id={urllib.parse.quote(task_id)}")
            if check.get("done"):
                res = check.get("result")
                with self._lock:
                    self._cached_results[task_id] = res
                return res or {}
            time.sleep(0.2)
        self.cancel_task(task_id)
        raise TimeoutError(f"Task {task_id} timed out after {timeout}s.")

    def get_task_result(self, task_id: str) -> dict | None:
        with self._lock:
            if task_id in self._cached_results:
                return self._cached_results[task_id]
        check = self._get(f"/ipc/task_result?task_id={urllib.parse.quote(task_id)}")
        res = check.get("result")
        with self._lock:
            self._cached_results[task_id] = res
        return res

    def get_task_status(self, task_id: str) -> str:
        check = self._get(f"/ipc/task_result?task_id={urllib.parse.quote(task_id)}")
        return str(check.get("status", "unknown"))

    def get_task_progress(self, task_id: str) -> dict | None:
        check = self._get(f"/ipc/task_result?task_id={urllib.parse.quote(task_id)}")
        prog = check.get("progress")
        return dict(prog) if isinstance(prog, dict) else None

    def cancel_task(self, task_id: str):
        self._post("/ipc/cancel_task", {"task_id": task_id})


_global_bridge_server: BrowserBridgeServer | RemoteBridgeClient | None = None
_global_server_lock = threading.Lock()


def ensure_bridge_server_running(port: int | None = None):
    """Ensure singleton BrowserBridgeServer or RemoteBridgeClient is running and return it."""
    global _global_bridge_server
    with _global_server_lock:
        if _global_bridge_server is not None and getattr(_global_bridge_server, "is_running", False):
            return _global_bridge_server

        target_port = port
        if target_port is None:
            try:
                target_port = int(os.getenv("CAPCAP_BROWSER_BRIDGE_PORT", "18765"))
            except (ValueError, TypeError):
                target_port = 18765

        if target_port == 0:
            server = BrowserBridgeServer(port=0)
            server.start()
            _global_bridge_server = server
            print(f"[Browser Bridge] Server started pid={os.getpid()} port={server.actual_port}", flush=True)
            return server

        try:
            server = BrowserBridgeServer(port=target_port)
            server.start()
            _global_bridge_server = server
            print(f"[Browser Bridge] Server started pid={os.getpid()} port={server.actual_port}", flush=True)
            return server
        except OSError as exc:
            # A worker must share the owner's heartbeat and task queue.
            # Verify this is a CapCap bridge before accepting an occupied port.
            client = RemoteBridgeClient(host="127.0.0.1", port=target_port)
            status = client.get_status()
            if not (status.get("ok") is True and status.get("port") == target_port
                    and isinstance(status.get("sync_state"), dict)
                    and "extension_connected" in status
                    and status.get("service", "CapCap Browser AI Bridge Server") == "CapCap Browser AI Bridge Server"):
                detail = status.get("error") or "Port is not serving a compatible CapCap Browser Bridge"
                print(f"[Browser Bridge] Attach failed pid={os.getpid()} port={target_port} "
                      f"bind_error={exc} error={detail}", flush=True)
                raise BrowserBridgeConnectionError(
                    f"Browser Bridge connection failed at {client.base_url}: {detail} (bind error: {exc})"
                ) from exc
            print(f"[Browser Bridge] Client attached pid={os.getpid()} owner_pid={status.get('pid', 'unknown')} "
                  f"port={target_port} extension_connected={status['extension_connected']}", flush=True)
            _global_bridge_server = client
            return client


def stop_bridge_server():
    """Stop global singleton bridge server if running."""
    global _global_bridge_server
    with _global_server_lock:
        if _global_bridge_server is not None:
            if hasattr(_global_bridge_server, "stop"):
                _global_bridge_server.stop()
            _global_bridge_server = None


def get_bridge_status() -> dict:
    """Return status of global bridge server."""
    server = ensure_bridge_server_running()
    return server.get_status()


def _allow_browser_foreground_focus() -> None:
    """Allow Chrome/Edge to bring a newly created translation window above CapCap on Windows."""
    if os.name != "nt":
        return
    try:
        import ctypes
        ctypes.windll.user32.AllowSetForegroundWindow(-1)  # ASFW_ANY
    except Exception:
        pass


def normalize_gemini_account_index(value) -> str:
    """Normalize a Gemini Google account index into the range "0".."9"."""
    if value is None:
        return "0"
    try:
        text = str(value).strip()
        if not text:
            return "0"
        index = int(text)
    except (TypeError, ValueError):
        return "0"
    if index < 0:
        return "0"
    return str(min(9, max(0, index)))


def build_browser_ai_url(
    platform: str = "gemini",
    *,
    temporary_chat: bool = True,
    account_index: str | int | None = None,
    model: str | None = None,
) -> str:
    """Build the target web AI URL for the platform, account and model selection."""
    plat_str = (platform or "gemini").strip().lower()
    platform_norm = "chatgpt" if ("chatgpt" in plat_str or "gpt" in plat_str) else "gemini"

    if platform_norm == "chatgpt":
        clean_model = str(model or "").strip()
        params = []
        if temporary_chat:
            params.append("temporary-chat=true")
        if clean_model:
            params.append("model=" + urllib.parse.quote(clean_model, safe=""))
        if not params:
            return "https://chatgpt.com/"
        return "https://chatgpt.com/?" + "&".join(params)

    acct = normalize_gemini_account_index(account_index)
    if acct == "0":
        return "https://gemini.google.com/app"
    return f"https://gemini.google.com/u/{acct}/app"


def request_open_web_tab(
    platform: str = "gemini",
    temporary_chat: bool = True,
    account_index: str | int | None = None,
    model: str | None = None,
) -> dict:
    """Request the browser to open the target AI web chat tab."""
    server = ensure_bridge_server_running()
    plat_str = (platform or "gemini").strip().lower()
    platform_norm = "chatgpt" if ("chatgpt" in plat_str or "gpt" in plat_str) else "gemini"

    if platform_norm == "chatgpt":
        if model is None:
            model = os.getenv("CAPCAP_BROWSER_AI_CHATGPT_MODEL", "")
        account_norm = "0"
    else:
        if account_index is None:
            account_index = os.getenv("CAPCAP_BROWSER_AI_GEMINI_ACCOUNT", "0")
        if model is None:
            model = os.getenv("CAPCAP_BROWSER_AI_GEMINI_MODEL", "")
        account_norm = normalize_gemini_account_index(account_index)

    clean_model = str(model or "").strip()
    url = build_browser_ai_url(
        platform_norm,
        temporary_chat=bool(temporary_chat),
        account_index=account_norm,
        model=clean_model,
    )

    if server.extension_connected:
        _allow_browser_foreground_focus()
        server.enqueue_fire_and_forget_task({
            "type": "open_tab",
            "platform": platform_norm,
            "temporary_chat": bool(temporary_chat),
            "account_index": account_norm,
            "model": clean_model,
            "url": url,
        })
        return {"ok": True, "via": "extension", "url": url}
    else:
        webbrowser.open(url)
        return {"ok": True, "via": "webbrowser", "url": url}


def request_detect_web_models(
    platform: str = "gemini",
    *,
    temporary_chat: bool = True,
    account_index: str | int | None = None,
    timeout: float = 25.0,
) -> dict:
    """Ask the connected browser extension to scan available models for a platform."""
    server = ensure_bridge_server_running()
    if not server.extension_connected:
        return {"ok": False, "models": [], "error": "Browser AI Extension is not connected."}

    plat_str = (platform or "gemini").strip().lower()
    platform_norm = "chatgpt" if ("chatgpt" in plat_str or "gpt" in plat_str) else "gemini"
    if platform_norm == "chatgpt":
        account_norm = "0"
    else:
        if account_index is None:
            account_index = os.getenv("CAPCAP_BROWSER_AI_GEMINI_ACCOUNT", "0")
        account_norm = normalize_gemini_account_index(account_index)

    url = build_browser_ai_url(
        platform_norm,
        temporary_chat=bool(temporary_chat),
        account_index=account_norm,
        model="",
    )
    _allow_browser_foreground_focus()
    try:
        task_id, event = server.enqueue_task(
            task_type="list_models",
            payload={
                "platform": platform_norm,
                "temporary_chat": bool(temporary_chat),
                "account_index": account_norm,
                "url": url,
            },
            timeout=float(timeout),
        )
    except Exception as exc:
        return {"ok": False, "models": [], "error": str(exc)}

    if not event.wait(timeout=timeout):
        try:
            server.cancel_task(task_id)
        except Exception:
            pass
        return {"ok": False, "models": [], "error": "Timed out waiting for browser models."}

    result = server.get_task_result(task_id) or {}
    if not result.get("success", False):
        return {"ok": False, "models": [], "error": result.get("error") or "Unknown error"}

    raw_text = result.get("text") or ""
    if isinstance(raw_text, (dict, list)):
        parsed = raw_text
    else:
        try:
            parsed = json.loads(str(raw_text).strip())
        except (TypeError, ValueError):
            return {"ok": False, "models": [], "error": "Invalid model list response from browser."}

    if isinstance(parsed, list):
        raw_models = parsed
        active_model = ""
        account_email = ""
    elif isinstance(parsed, dict):
        raw_models = parsed.get("models") if isinstance(parsed.get("models"), list) else []
        active_model = parsed.get("active_model") or ""
        account_email = parsed.get("account_email") or ""
    else:
        return {"ok": False, "models": [], "error": "Invalid model list response from browser."}

    models = []
    seen = set()
    for item in raw_models:
        if isinstance(item, dict):
            model_id = str(item.get("id") or "").strip()
            label = str(item.get("label") or "").strip()
        elif isinstance(item, str):
            model_id = item.strip()
            label = ""
        else:
            continue
        if not model_id or model_id in seen:
            continue
        seen.add(model_id)
        models.append({"id": model_id, "label": label or model_id})

    return {
        "ok": True,
        "models": models,
        "active_model": str(active_model or "").strip(),
        "account_email": str(account_email or "").strip(),
    }


def request_detect_gemini_accounts(*, max_accounts: int = 8, timeout: float = 20.0) -> dict:
    """Ask the connected browser extension to scan signed-in Gemini Google accounts."""
    server = ensure_bridge_server_running()
    if not server.extension_connected:
        return {"ok": False, "accounts": [], "error": "Browser AI Extension is not connected."}

    try:
        max_accounts_norm = max(1, min(10, int(max_accounts)))
    except (TypeError, ValueError):
        max_accounts_norm = 8

    try:
        task_id, event = server.enqueue_task(
            task_type="list_accounts",
            payload={"platform": "gemini", "max_accounts": max_accounts_norm},
            timeout=timeout,
        )
    except Exception as exc:
        return {"ok": False, "accounts": [], "error": str(exc)}

    if not event.wait(timeout=timeout):
        try:
            server.cancel_task(task_id)
        except Exception:
            pass
        return {"ok": False, "accounts": [], "error": "Timed out waiting for Google accounts."}

    result = server.get_task_result(task_id) or {}
    if not result.get("success", False):
        return {"ok": False, "accounts": [], "error": result.get("error") or "Unknown error"}

    raw_text = result.get("text") or ""
    if isinstance(raw_text, (dict, list)):
        parsed = raw_text
    else:
        try:
            parsed = json.loads(str(raw_text).strip())
        except (TypeError, ValueError):
            return {"ok": False, "accounts": [], "error": "Invalid account list response from browser."}

    if isinstance(parsed, list):
        raw_accounts = parsed
    elif isinstance(parsed, dict):
        raw_accounts = parsed.get("accounts") if isinstance(parsed.get("accounts"), list) else []
    else:
        return {"ok": False, "accounts": [], "error": "Invalid account list response from browser."}

    by_index = {}
    for item in raw_accounts:
        if not isinstance(item, dict):
            continue
        index = normalize_gemini_account_index(item.get("index"))
        if index in by_index:
            continue
        email = str(item.get("email") or "").strip()
        by_index[index] = {"index": index, "email": email}

    accounts = sorted(by_index.values(), key=lambda entry: int(entry["index"]))
    return {"ok": True, "accounts": accounts}


class BrowserBridgePolisherProvider:
    """AI translation provider routing prompts to browser web chats via extension bridge."""

    CONNECT_WAIT_SECONDS: float = 20.0
    supports_context_updates = True
    MIN_GENERATE_TIMEOUT_SECONDS: float = 240.0

    def __init__(
        self,
        *,
        provider_id: str = "browser_ai",
        platform: str | None = None,
        temporary_chat: bool | None = None,
        account_index: str | int | None = None,
        model: str | None = None,
        bridge_server: BrowserBridgeServer | RemoteBridgeClient | None = None,
    ):
        if platform is None:
            platform = os.getenv("CAPCAP_BROWSER_AI_PLATFORM", "gemini").strip().lower()
        platform_norm = "chatgpt" if ("chatgpt" in (platform or "").lower() or "gpt" in (platform or "").lower()) else "gemini"

        if temporary_chat is None:
            temporary_chat = str(os.getenv("CAPCAP_BROWSER_AI_TEMP_CHAT", "1")).strip().lower() not in ("0", "false", "no")
        else:
            temporary_chat = bool(temporary_chat)

        if platform_norm == "chatgpt":
            if model is None:
                model = os.getenv("CAPCAP_BROWSER_AI_CHATGPT_MODEL", "")
            account_norm = "0"
        else:
            if account_index is None:
                account_index = os.getenv("CAPCAP_BROWSER_AI_GEMINI_ACCOUNT", "0")
            if model is None:
                model = os.getenv("CAPCAP_BROWSER_AI_GEMINI_MODEL", "")
            account_norm = normalize_gemini_account_index(account_index)

        self.provider_id = provider_id
        self.platform = platform_norm
        self.temporary_chat = temporary_chat
        self.account_index = account_norm
        self.browser_model = str(model or "").strip()
        self.display_name = "ChatGPT Web" if self.platform == "chatgpt" else "Gemini Web"
        if self.browser_model:
            self.model_name = (
                f"{self.display_name} [{self.browser_model}] "
                f"({'Temp Chat' if self.temporary_chat else 'Standard'})"
            )
        else:
            self.model_name = f"{self.display_name} ({'Temp Chat' if self.temporary_chat else 'Standard'})"
        self._session_id = f"sess-{uuid.uuid4().hex}"
        self.parallel_batches = False
        self._pending_lock = threading.RLock()
        self._pending_task_ids = set()
        self._parallel_completed_cues = 0
        self._parallel_stopping = False
        self._worker_sessions = {}
        self._prompt_scope = uuid.uuid4().hex
        self._bridge_server = bridge_server

    def _get_server(self) -> BrowserBridgeServer | RemoteBridgeClient:
        if self._bridge_server is None:
            self._bridge_server = ensure_bridge_server_running()
        return self._bridge_server

    def _browser_worker_count(self) -> int:
        value = os.getenv("CAPCAP_BROWSER_AI_WORKERS", "1").strip()
        if value.isdigit():
            return max(1, min(4, int(value)))
        return 1

    def is_configured(self) -> bool:
        self._get_server()
        return True

    def finish_session(self):
        self.cancel_pending()
        server = self._get_server()
        with self._pending_lock:
            worker_sessions = list(self._worker_sessions.values())
            self._worker_sessions.clear()
        for session_id in worker_sessions:
            server.enqueue_fire_and_forget_task({
                "type": "cleanup_session", "platform": self.platform,
                "session_id": session_id, "close_owned": True,
                "account_index": self.account_index, "model": self.browser_model,
            })
        if self.temporary_chat:
            server.enqueue_fire_and_forget_task({
                "type": "cleanup_session",
                "platform": self.platform,
                "session_id": self._session_id,
                "account_index": self.account_index, "model": self.browser_model,
            })
            self._session_id = f"sess-{int(time.time() * 1000)}-{os.getpid()}"
        server.update_sync_state(
            is_translating=False,
            operation="completed",
            status_message="Hoàn tất phiên dịch.",
        )

    def cancel_pending(self):
        with self._pending_lock:
            self._parallel_stopping = True
            for task_id in list(self._pending_task_ids):
                self._get_server().cancel_task(task_id)

    def begin_batch_requests(self):
        with self._pending_lock:
            self._parallel_stopping = False
            self._parallel_completed_cues = 0
            self._prompt_scope = uuid.uuid4().hex
            if self.parallel_batches:
                self._get_server().update_sync_state(completed_cues=0, progress_percent=0)

    def record_cached_batch(self, *, batch_number, total_batches, start_offset, count, total_cues):
        """Include resumed batches in the existing bridge progress counter."""
        with self._pending_lock:
            if self._parallel_stopping:
                return
            if self.parallel_batches:
                self._parallel_completed_cues += count
                completed = self._parallel_completed_cues
            else:
                completed = start_offset + count
            self._get_server().update_sync_state(
                selected_provider="browser_ai", platform=self.platform,
                current_batch=batch_number, total_batches=total_batches,
                completed_cues=completed, total_cues=total_cues,
                progress_percent=int(completed / max(1, total_cues) * 100),
                status_message=f"Đã dùng lại batch {batch_number}/{total_batches} từ cache.",
            )

    def _capture_timeout_diagnostics(
        self,
        server,
        *,
        task_id: str,
        session_id: str,
        operation: str,
        timeout: float,
        elapsed: float,
    ) -> str:
        try:
            task_status = server.get_task_status(task_id)
        except Exception:
            task_status = "unknown"
        try:
            ext_connected = bool(server.extension_connected)
        except Exception:
            ext_connected = False
        try:
            last_progress = server.get_task_progress(task_id) if hasattr(server, "get_task_progress") else None
        except Exception:
            last_progress = None

        diag_payload = {
            "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
            "task_id": task_id,
            "session_id": session_id,
            "platform": self.platform,
            "operation": operation,
            "elapsed_s": round(elapsed, 2),
            "task_status": task_status,
            "extension_connected": ext_connected,
            "last_progress": last_progress,
            "dom_snapshots": None,
        }

        if timeout >= 10.0 and ext_connected and task_status == "dispatched":
            try:
                diag_id, diag_event = server.enqueue_task(
                    task_type="diagnose_tasks",
                    payload={"platform": self.platform},
                    timeout=3.0,
                )
                if diag_event.wait(timeout=2.5):
                    diag_res = server.get_task_result(diag_id) or {}
                    if diag_res.get("success") and diag_res.get("text"):
                        try:
                            diag_payload["dom_snapshots"] = json.loads(diag_res["text"])
                        except Exception:
                            diag_payload["dom_snapshots"] = diag_res["text"]
                else:
                    server.cancel_task(diag_id)
            except Exception as diag_exc:
                diag_payload["diagnose_error"] = str(diag_exc)

        try:
            from app.runtime_paths import temp_path
            diag_path = temp_path("browser_ai_timeout_diag.json")
        except Exception:
            try:
                from runtime_paths import temp_path
                diag_path = temp_path("browser_ai_timeout_diag.json")
            except Exception:
                import tempfile
                diag_path = os.path.join(tempfile.gettempdir(), "browser_ai_timeout_diag.json")

        try:
            diag_dir = os.path.dirname(diag_path)
            if diag_dir:
                os.makedirs(diag_dir, exist_ok=True)
            with open(diag_path, "w", encoding="utf-8") as f:
                json.dump(diag_payload, f, ensure_ascii=False, indent=2)
        except OSError:
            pass

        print(
            f"[Browser AI] Timeout task={task_id} session={session_id} elapsed={elapsed:.2f}s "
            f"status={task_status} ext_connected={ext_connected} "
            f"last_progress={json.dumps(last_progress, ensure_ascii=False)} diag_file={diag_path}",
            flush=True,
        )
        return diag_path

    def _execute_prompt_on_browser(
        self,
        *,
        system_msg: str,
        user_msg: str,
        operation: str = "batch",
        timeout: float = 240.0,
        is_canceled=None,
        fresh_chat=False,
        expected_cues=0,
        json_reply_key="",
        context_updates=None,
        reuse_conversation=False,
        pooled_worker: bool = False,
    ) -> str:
        server = self._get_server()
        pooled = (self.parallel_batches and operation == "batch") or bool(pooled_worker)
        reuse_prompt = operation == "batch" or reuse_conversation
        s_clean = (system_msg or "").strip()
        u_clean = (user_msg or "").strip()
        if s_clean and u_clean:
            prompt = f"{s_clean}\n\n{u_clean}"
        elif u_clean:
            prompt = u_clean
        else:
            prompt = s_clean
        if context_updates:
            additions = '\n'.join(item['text'] for item in context_updates)
            prompt = f'{s_clean}\n\n### Approved context additions\n{additions}\n\n{u_clean}'

        # Check if extension is connected; wait up to CONNECT_WAIT_SECONDS
        wait_start = time.monotonic()
        while not server.extension_connected:
            if (self.parallel_batches or pooled_worker) and self._parallel_stopping:
                if is_canceled and is_canceled():
                    raise InterruptedError("Translation canceled by user.")
                raise TranslationProviderError("Parallel browser task was stopped.")
            if is_canceled and is_canceled():
                raise InterruptedError("Translation canceled by user.")
            if time.monotonic() - wait_start >= self.CONNECT_WAIT_SECONDS:
                status = server.get_status()
                print(f"[Browser Bridge] Connection check failed pid={os.getpid()} "
                      f"bridge={type(server).__name__} port={server.actual_port} "
                      f"owner_pid={status.get('pid', 'unknown')} bridge_ok={status.get('ok')} "
                      f"extension_connected={status.get('extension_connected')} "
                      f"last_seen_seconds={status.get('last_seen_seconds')} error={status.get('error', '')}", flush=True)
                if not status.get("ok"):
                    raise BrowserBridgeConnectionError(
                        f"Browser Bridge connection failed on port {server.actual_port}: {status.get('error', 'Invalid status response')}"
                    )
                raise BrowserExtensionDisconnectedError(
                    "Browser AI Extension is not connected. Make sure Chrome/Edge is open with the CapCap extension enabled (try reloading the extension at chrome://extensions)."
                )
            time.sleep(0.2)

        with self._pending_lock:
            if (self.parallel_batches or pooled_worker) and self._parallel_stopping:
                if is_canceled and is_canceled():
                    raise InterruptedError("Translation canceled by user.")
                raise TranslationProviderError("Parallel browser task was stopped.")
            isolated = pooled or operation == "summary"
            session_id = self._session_id
            if pooled:
                worker_id = threading.get_ident()
                session_id = self._worker_sessions.setdefault(worker_id, f"worker-{uuid.uuid4().hex}")
            _allow_browser_foreground_focus()
            task_id, event = server.enqueue_task(
                task_type="translate",
                payload={
                    "platform": self.platform,
                    "temporary_chat": self.temporary_chat,
                    "account_index": self.account_index,
                    "model": self.browser_model,
                    "session_id": session_id,
                    "isolated": isolated,
                    "keep_open": isolated,
                    "new_chat": bool(fresh_chat),
                    "prompt": prompt,
                    # Keep the complete prompt for older extensions. Updated
                    # content scripts omit shared rules only after verifying
                    # that the same conversation has already received them.
                    **({"reuse_chat": True, "shared_prompt": s_clean, "batch_prompt": u_clean,
                        "prompt_scope": self._prompt_scope}
                       if reuse_prompt else {}),
                    "operation": operation,
                    **({'context_updates': context_updates} if context_updates is not None else {}),
                    "expected_cues": expected_cues,
                    **({"json_reply_key": json_reply_key} if json_reply_key else {}),
                },
                timeout=timeout,
            )
            self._pending_task_ids.add(task_id)
        print(f"[Browser AI] Dispatch task={task_id} session={session_id} platform={self.platform} "
              f"operation={operation} fresh_chat={bool(fresh_chat)} reuse_chat={reuse_prompt} "
              f"expected_cues={expected_cues} timeout={timeout}s", flush=True)
        try:
            task_wait_start = time.monotonic()
            pending_disconnected_since: float | None = None
            last_disconnect_check = 0.0
            check_interval = min(0.4, max(0.05, self.CONNECT_WAIT_SECONDS / 4.0)) if self.CONNECT_WAIT_SECONDS > 0 else 0.0
            while not event.wait(timeout=0.2):
                if is_canceled and is_canceled():
                    server.cancel_task(task_id)
                    raise InterruptedError("Translation canceled by user.")
                now = time.monotonic()
                if now - task_wait_start >= timeout:
                    try:
                        self._capture_timeout_diagnostics(
                            server,
                            task_id=task_id,
                            session_id=session_id,
                            operation=operation,
                            timeout=timeout,
                            elapsed=now - task_wait_start,
                        )
                    except Exception:
                        pass
                    server.cancel_task(task_id)
                    raise BrowserAITimeoutError(
                        f"{self.display_name} timed out after {timeout}s waiting for browser response."
                    )
                if self.CONNECT_WAIT_SECONDS > 0 and now - last_disconnect_check >= check_interval:
                    last_disconnect_check = now
                    if server.get_task_status(task_id) == "pending" and not server.extension_connected:
                        if pending_disconnected_since is None:
                            pending_disconnected_since = now
                        elif now - pending_disconnected_since >= self.CONNECT_WAIT_SECONDS:
                            server.cancel_task(task_id)
                            print(f"[Browser AI] Extension disconnected before picking up task={task_id} session={session_id}", flush=True)
                            raise BrowserExtensionDisconnectedError(
                                "Browser AI Extension disconnected before picking up the translation task. "
                                "Please open Chrome/Edge and click Reconnect in the CapCap Bridge extension."
                            )
                    else:
                        pending_disconnected_since = None
        finally:
            with self._pending_lock:
                self._pending_task_ids.discard(task_id)

        result = server.get_task_result(task_id)
        if not result:
            print(f"[Browser AI] No result task={task_id} session={session_id}", flush=True)
            raise TranslationProviderError(f"{self.display_name} returned no response.")
        if not result.get("success", False):
            error_msg = result.get("error") or "Unknown error"
            print(f"[Browser AI] Failed task={task_id} session={session_id} error={error_msg}", flush=True)
            raise TranslationProviderError(f"{self.display_name} error: {error_msg}")

        text = result.get("text") or ""
        print(f"[Browser AI] Reply task={task_id} session={session_id} chars={len(text)} "
              f"elapsed={time.monotonic() - task_wait_start:.2f}s diagnostics={result.get('error', '')}", flush=True)
        return text

    def run_video_analysis(self, generate, source, *, progress, is_canceled, json_reply_key, reuse_conversation=False):
        server = self._get_server()
        worker_count = self._browser_worker_count()
        use_pool = worker_count > 1
        with self._pending_lock:
            self._parallel_stopping = False
        requests_sent = 0
        thread_requests = {}

        def request(*, system_msg, user_msg, timeout, **_):
            nonlocal requests_sent
            with self._pending_lock:
                if use_pool:
                    tid = threading.get_ident()
                    sent = thread_requests.get(tid, 0)
                    fresh_chat = (not reuse_conversation) or (sent == 0)
                else:
                    tid = None
                    fresh_chat = (not reuse_conversation) or (requests_sent == 0)
            text = self._execute_prompt_on_browser(
                system_msg=system_msg, user_msg=user_msg, operation="summary",
                timeout=max(timeout, self.MIN_GENERATE_TIMEOUT_SECONDS),
                is_canceled=is_canceled, fresh_chat=fresh_chat,
                json_reply_key=json_reply_key, reuse_conversation=reuse_conversation,
                pooled_worker=use_pool,
            )
            with self._pending_lock:
                if use_pool:
                    thread_requests[tid] = thread_requests.get(tid, 0) + 1
                else:
                    requests_sent += 1
            return text

        request.max_workers = worker_count
        request.cancel_pending = self.cancel_pending

        try:
            return generate(source, request, progress=progress, is_canceled=is_canceled)
        finally:
            self.cancel_pending()
            with self._pending_lock:
                worker_sessions = list(self._worker_sessions.values())
                self._worker_sessions.clear()
            for session_id in worker_sessions:
                server.enqueue_fire_and_forget_task({
                    "type": "cleanup_session", "platform": self.platform,
                    "session_id": session_id, "close_owned": True,
                    "account_index": self.account_index, "model": self.browser_model,
                })
            if not use_pool or self._session_id in worker_sessions:
                server.enqueue_fire_and_forget_task({
                    "type": "cleanup_session", "platform": self.platform,
                    "session_id": self._session_id, "close_owned": True,
                    "account_index": self.account_index, "model": self.browser_model,
                })

    def generate_text(
        self,
        *,
        system_msg: str,
        user_msg: str,
        max_tokens: int = 1024,
        timeout: int = 120,
        max_retries: int = 2,
    ) -> str:
        server = self._get_server()
        effective_timeout = max(timeout, self.MIN_GENERATE_TIMEOUT_SECONDS)
        server.update_sync_state(
            is_translating=True,
            operation="context",
            platform=self.platform,
            platform_label=self.display_name,
            temporary_chat=self.temporary_chat,
            status_message=f"Đang phân tích ngữ cảnh với {self.display_name}... (có thể mất tới vài chục giây)",
        )
        last_error = ""
        last_exc = None
        for attempt in range(1, max_retries + 1):
            try:
                text = self._execute_prompt_on_browser(
                    system_msg=system_msg,
                    user_msg=user_msg,
                    operation="context",
                    timeout=effective_timeout,
                )
                server.update_sync_state(
                    is_translating=False,
                    operation="idle",
                    status_message="Hoàn tất phân tích ngữ cảnh.",
                )
                return text
            except InterruptedError:
                server.update_sync_state(is_translating=False, operation="idle", status_message="Đã hủy.")
                raise
            except BrowserAITimeoutError as exc:
                server.update_sync_state(is_translating=False, operation="error", status_message=f"Lỗi: {exc}")
                raise TranslationProviderError(f"{self.display_name} generate_text failed: {exc}") from exc
            except Exception as exc:
                last_exc = exc
                last_error = str(exc)
                server.update_sync_state(is_translating=False, operation="error", status_message=f"Lỗi: {last_error}")
                raise TranslationProviderError(f"{self.display_name} generate_text failed: {last_error}") from last_exc

    def polish_batch(
        self,
        *,
        source_texts: list[str],
        translated_texts: list[str] = None,
        source_speakers: list[str] = None,
        src_lang: str,
        target_lang: str,
        style_instruction: str = "",
        custom_system_prompt: str = "",
        context_guidance: str = "",
        timeout: int = 240,
        max_retries: int = 2,
        max_tokens: int = 4096,
        is_canceled=None,
        batch_number: int = 1,
        total_batches: int = 1,
        start_offset: int = 0,
        total_cues: int = 0,
        **kwargs,
    ) -> tuple[list[str], list[str], str]:
        server = self._get_server()
        effective_timeout = max(timeout, self.MIN_GENERATE_TIMEOUT_SECONDS)
        total_cues_val = total_cues if total_cues > 0 else (start_offset + len(source_texts))
        progress_pct = int(((batch_number - 1) / max(1, total_batches)) * 100)

        initial_state = dict(
            selected_provider="browser_ai",
            platform=self.platform,
            platform_label=self.display_name,
            temporary_chat=self.temporary_chat,
            is_translating=True,
            operation="batch",
            current_batch=batch_number,
            total_batches=total_batches,
            completed_cues=start_offset,
            total_cues=total_cues_val,
            progress_percent=progress_pct,
            status_message=f"Đang dịch batch {batch_number}/{total_batches} ({len(source_texts)} câu) bằng {self.display_name}...",
        )
        if self.parallel_batches:
            initial_state.pop("completed_cues")
            initial_state.pop("progress_percent")
        with self._pending_lock:
            if self.parallel_batches and self._parallel_stopping:
                raise TranslationProviderError("Parallel browser translation was stopped.")
            if not kwargs.get("_defer_progress"):
                server.update_sync_state(**initial_state)

        tracker = getattr(self, 'context_revisions', None) if not kwargs.get('_disable_context_updates') else None
        context_history = None
        if tracker is not None:
            _record, context_history = tracker.snapshot(batch_number, start_offset, source_texts, source_speakers)
        system_msg, user_msg = self._build_messages(
            source_texts=source_texts,
            translated_texts=translated_texts,
            source_speakers=source_speakers,
            src_lang=src_lang,
            target_lang=target_lang,
            style_instruction=style_instruction,
            custom_system_prompt=custom_system_prompt,
            context_guidance=kwargs.get("_base_context_guidance", context_guidance),
        )
        batch_context = str(kwargs.get("_batch_context_guidance") or "").strip()
        if batch_context:
            user_msg = batch_context + "\n\n" + user_msg
        if tracker is not None:
            from ..context_updates import INSTRUCTIONS
            system_msg += '\n\n' + INSTRUCTIONS

        last_error = ""
        last_exc = None
        for attempt in range(1, max_retries + 1):
            if is_canceled and is_canceled():
                server.update_sync_state(is_translating=False, operation="idle", status_message="Đã hủy.")
                raise InterruptedError("Translation canceled by user.")
            try:
                text = self._execute_prompt_on_browser(
                    system_msg=system_msg,
                    user_msg=user_msg,
                    operation="batch",
                    timeout=effective_timeout,
                    is_canceled=is_canceled,
                    fresh_chat=attempt > 1 or kwargs.get("_fresh_chat", False),
                    expected_cues=len(source_texts),
                    **({'context_updates': context_history} if tracker is not None else {}),
                )
                if not text:
                    raise Exception("Empty response text")

                parsed = None
                if tracker is not None:
                    from ..context_updates import parse_batch_reply
                    parsed = parse_batch_reply(text, len(source_texts), tracking=True, allow_plain=True)
                    text = '\n'.join(f'{i}. {line}' for i, line in enumerate(parsed, 1))
                numbered_items = parse_numbered_line_items(text)
                if not numbered_items:
                    plain_lines = [ln.strip() for ln in text.replace("\r\n", "\n").splitlines() if ln.strip()]
                    if len(plain_lines) == len(source_texts):
                        numbered_items = list(enumerate(plain_lines, 1))
                        print(f"[Browser AI] Reply had no list numbers; mapped {len(plain_lines)} lines positionally.")
                expected = len(source_texts)
                expected_ids = list(range(1, expected + 1))
                actual_ids = [number for number, _line in numbered_items]
                if actual_ids != expected_ids:
                    missing_ids = sorted(set(expected_ids) - set(actual_ids))
                    unexpected_ids = sorted(set(actual_ids) - set(expected_ids))
                    print(
                        f"[Browser AI] Invalid reply: platform={self.platform} batch={batch_number}/{total_batches} "
                        f"expected={expected} parsed={len(actual_ids)} chars={len(text)} "
                        f"missing_ids={missing_ids} unexpected_ids={unexpected_ids} "
                        f"id_tail={actual_ids[-8:]}", flush=True,
                    )
                    raise TranslationValidationError(
                        f"Malformed or incomplete numbered output: expected IDs 1..{expected}, "
                        f"parsed={len(actual_ids)}, missing_ids={missing_ids}, unexpected_ids={unexpected_ids}, "
                        f"id_tail={actual_ids[-8:]}"
                    )
                lines = parsed if parsed is not None else [line for _number, line in numbered_items]
                if not validate_texts(lines, expected):
                    raise TranslationValidationError(
                        f"Expected {expected} lines, got {len(lines)}"
                    )

                if kwargs.get("_defer_progress"):
                    return lines, [], self.provider_id
                completed_cues_val = start_offset + expected
                done_percent = int((batch_number / max(1, total_batches)) * 100)
                with self._pending_lock:
                    if self.parallel_batches and self._parallel_stopping:
                        raise TranslationProviderError("Parallel browser translation was stopped.")
                    if self.parallel_batches:
                        self._parallel_completed_cues += expected
                        completed_cues_val = self._parallel_completed_cues
                        done_percent = int(completed_cues_val / max(1, total_cues_val) * 100)
                    server.update_sync_state(
                        completed_cues=completed_cues_val, progress_percent=done_percent,
                        status_message=f"Hoàn thành batch {batch_number}/{total_batches}.",
                    )
                return lines, [], self.provider_id
            except TranslationValidationError as exc:
                if is_canceled and is_canceled():
                    raise InterruptedError("Translation canceled by user.") from exc
                if self.parallel_batches and self._parallel_stopping:
                    raise TranslationProviderError("Parallel browser translation was stopped.") from exc
                if attempt >= max_retries:
                    if max_retries > 1 and len(source_texts) > 1 and not kwargs.get("_no_split"):
                        print(f"[Browser AI] Split recovery batch={batch_number}/{total_batches} cues={len(source_texts)} parts=2", flush=True)
                        recovered = []
                        midpoint = len(source_texts) // 2
                        for lo, hi in ((0, midpoint), (midpoint, len(source_texts))):
                            result, _, _ = self.polish_batch(
                                source_texts=source_texts[lo:hi],
                                translated_texts=translated_texts[lo:hi] if translated_texts is not None else None,
                                source_speakers=source_speakers[lo:hi] if source_speakers is not None else None,
                                src_lang=src_lang, target_lang=target_lang, style_instruction=style_instruction,
                                custom_system_prompt=custom_system_prompt, context_guidance=context_guidance,
                                timeout=timeout, max_retries=1, max_tokens=max_tokens, is_canceled=is_canceled,
                                batch_number=batch_number, total_batches=total_batches,
                                start_offset=start_offset + lo, total_cues=total_cues,
                                _no_split=True, _fresh_chat=True, _defer_progress=True,
                                _disable_context_updates=True,
                                **{key: kwargs[key] for key in ("_base_context_guidance", "_batch_context_guidance") if key in kwargs},
                            )
                            recovered.extend(result)
                        with self._pending_lock:
                            if self.parallel_batches:
                                self._parallel_completed_cues += len(recovered)
                                completed = self._parallel_completed_cues
                            else:
                                completed = start_offset + len(recovered)
                            server.update_sync_state(completed_cues=completed,
                                progress_percent=int(completed / max(1, total_cues_val) * 100))
                        return recovered, [], self.provider_id
                    raise
                print(f"[Browser AI] Retrying malformed reply: batch={batch_number}/{total_batches} "
                      f"attempt={attempt + 1}/{max_retries} fresh_chat=true reason={exc}", flush=True)
                server.update_sync_state(status_message=f"Retrying batch {batch_number}/{total_batches}: invalid response format.")
                # Keep the exact same source and approved character rules.
                continue
            except InterruptedError:
                server.update_sync_state(is_translating=False, operation="idle", status_message="Đã hủy.")
                raise
            except BrowserAITimeoutError as exc:
                server.update_sync_state(is_translating=False, operation="error", status_message=f"Lỗi: {exc}")
                raise TranslationProviderError(f"{self.display_name} failed: {exc}") from exc
            except Exception as exc:
                if self.parallel_batches and self._parallel_stopping:
                    raise TranslationProviderError("Parallel browser translation was stopped.") from exc
                if is_canceled and is_canceled():
                    server.update_sync_state(is_translating=False, operation="idle", status_message="Đã hủy.")
                    raise InterruptedError("Translation canceled by user.")
                last_exc = exc
                last_error = str(exc)
                server.update_sync_state(is_translating=False, operation="error", status_message=f"Lỗi: {last_error}")
                raise TranslationProviderError(f"{self.display_name} failed: {last_error}") from last_exc

    def _build_messages(
        self,
        source_texts,
        translated_texts,
        src_lang,
        target_lang,
        style_instruction,
        custom_system_prompt: str = "",
        context_guidance: str = "",
        source_speakers: list[str] = None,
    ) -> tuple[str, str]:
        return build_translation_messages(
            source_texts=source_texts,
            translated_texts=translated_texts,
            source_speakers=source_speakers,
            src_lang=src_lang,
            target_lang=target_lang,
            style_instruction=style_instruction,
            custom_system_prompt=custom_system_prompt,
            context_guidance=context_guidance,
            contract_in_user=True,
        )
