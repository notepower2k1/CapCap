"""Optional, non-blocking usage reporting. Never includes media paths or content."""
from __future__ import annotations

import hashlib
import json
import logging
import os
import random
from pathlib import Path
import sqlite3
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import datetime, timezone, timedelta
from contextlib import closing

APP_VERSION = "10.0.0"
DEFAULT_ENDPOINT = "https://capcap-3al.pages.dev"
SEND_INTERVAL_SECONDS = 300  # Retry guard for explicitly requested flushes.
_log = logging.getLogger(__name__)

_EXPORT_MODES = ("subtitle", "voice", "both")
_EXPORT_ENCODERS = ("nvenc", "qsv", "amf", "libx264")
_EXPORT_ERRORS = ("ffmpeg", "disk", "audio", "other")
_EXPORT_FEATURES = ("blur", "delogo", "transform", "layout", "time_warp", "lufs")
_ENGINE_STAGES = ("asr", "translate", "tts")
_ENGINE_NAME_CHARS = frozenset("abcdefghijklmnopqrstuvwxyz0123456789._-")


def _clamp_seconds(value) -> int:
    try:
        return min(86400, max(0, int(round(float(value or 0)))))
    except (TypeError, ValueError, OverflowError):
        return 0


def _normalize_engine_name(value) -> str:
    text = str(value or "").strip().lower().replace(" ", "_").replace("/", "_")
    text = "".join(ch for ch in text if ch in _ENGINE_NAME_CHARS)[:32]
    return text if text and all(ch in _ENGINE_NAME_CHARS for ch in text) else ""


def _folder():
    return Path(os.environ.get("CAPCAP_USAGE_DIR") or (Path(os.environ.get("LOCALAPPDATA", Path.home())) / "CapCap" / "usage"))


def settings():
    try:
        result = json.loads((_folder() / "settings.json").read_text(encoding="utf-8"))
        if not isinstance(result, dict):
            raise ValueError("Invalid usage settings")
        return {"enabled": result.get("enabled") is True, "endpoint": str(result.get("endpoint", ""))}
    except FileNotFoundError:
        return {"enabled": True, "endpoint": DEFAULT_ENDPOINT}
    except (OSError, ValueError, TypeError):
        return {"enabled": False, "endpoint": DEFAULT_ENDPOINT}


def configure(enabled, endpoint):
    endpoint = endpoint.strip().rstrip("/")
    parsed = urllib.parse.urlsplit(endpoint)
    if parsed.username or parsed.password or parsed.query or parsed.fragment or parsed.path not in ("", "/") or not parsed.hostname:
        raise ValueError("Use an API site origin, without a path or credentials.")
    if parsed.scheme != "https" and not (parsed.scheme == "http" and parsed.hostname in ("127.0.0.1", "localhost", "::1")):
        raise ValueError("HTTPS is required, except for a local test server.")
    _folder().mkdir(parents=True, exist_ok=True)
    target = _folder() / "settings.json"
    temporary = target.with_suffix(".tmp")
    temporary.write_text(json.dumps({"enabled": bool(enabled), "endpoint": endpoint}), encoding="utf-8")
    temporary.replace(target)


class UsageClient:
    def __init__(self):
        self.last_status = "Not connected"
        self.installation_id = ""
        self.queued_events = 0
        self.last_success = ""
        self._next_attempt = 0.0
        self._session_id = ""
        self._sender_lock = threading.Lock()

    def _db(self, endpoint):
        _folder().mkdir(parents=True, exist_ok=True)
        name = hashlib.sha256(endpoint.encode()).hexdigest()[:20]
        db = sqlite3.connect(_folder() / (name + ".sqlite"), timeout=2)
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("CREATE TABLE IF NOT EXISTS identity (key TEXT PRIMARY KEY,value TEXT NOT NULL)")
        db.execute("CREATE TABLE IF NOT EXISTS events (id TEXT PRIMARY KEY,payload TEXT NOT NULL,created REAL NOT NULL)")
        db.execute("INSERT OR IGNORE INTO identity VALUES('id',?)", (str(uuid.uuid4()),))
        db.commit()
        return db

    def record(
        self,
        kind,
        project="",
        *,
        active_seconds=0,
        processing_seconds=0,
        video_duration_seconds=0,
        export_elapsed_seconds=0,
        export_mode="",
        export_encoder="",
        export_error="",
        export_features=None,
        engine_stage="",
        engine_name="",
    ):
        config = settings()
        if not config["enabled"]:
            return
        try:
            if kind not in ("heartbeat", "project", "export", "export_failed", "export_canceled", "engine", "open", "close"):
                return
            stage = ""
            name = ""
            if kind == "engine":
                stage = str(engine_stage or "").strip().lower()
                name = _normalize_engine_name(engine_name)
                if stage not in _ENGINE_STAGES or not name:
                    return
            with closing(self._db(config["endpoint"])) as db, db:
                identity = db.execute("SELECT value FROM identity WHERE key='id'").fetchone()[0]
                key = hashlib.sha256((identity + ":" + str(project)).encode("utf-8")).hexdigest() if kind != "heartbeat" else ""
                stamp = datetime.now(timezone.utc)
                vn_day = (stamp + timedelta(hours=7)).strftime("%Y-%m-%d")
                # One processed project/engine per installation/day; repeated exports are distinct.
                if kind == "project":
                    event_id = str(uuid.uuid5(uuid.UUID(identity), key + vn_day))
                elif kind == "engine":
                    event_id = str(uuid.uuid5(uuid.UUID(identity), f"engine:{stage}:{name}:{key}:{vn_day}"))
                elif kind in ("open", "close"):
                    event_id = str(uuid.uuid5(uuid.UUID(identity), kind + ":" + key))
                else:
                    event_id = str(uuid.uuid4())
                event = {"id": event_id, "kind": kind, "project_key": key, "created_at": stamp.isoformat(), "active_seconds": min(60, max(0, int(active_seconds))) if kind == "heartbeat" else 0, "processing_seconds": min(60, max(0, int(processing_seconds))) if kind == "heartbeat" else 0}
                if kind == "heartbeat":
                    event["_mergeable"] = True
                if kind == "engine":
                    event["engine_stage"] = stage
                    event["engine_name"] = name
                if kind in ("export", "export_failed", "export_canceled"):
                    vid_dur = _clamp_seconds(video_duration_seconds)
                    if vid_dur > 0:
                        event["video_duration_seconds"] = vid_dur
                    elapsed = _clamp_seconds(export_elapsed_seconds)
                    if elapsed > 0:
                        event["export_elapsed_seconds"] = elapsed
                    mode = str(export_mode or "").strip().lower()
                    if mode in _EXPORT_MODES:
                        event["export_mode"] = mode
                    enc = str(export_encoder or "").strip().lower()
                    if enc == "h264_nvenc":
                        enc = "nvenc"
                    elif enc == "h264_qsv":
                        enc = "qsv"
                    elif enc == "h264_amf":
                        enc = "amf"
                    if enc in _EXPORT_ENCODERS:
                        event["export_encoder"] = enc
                    if kind == "export_failed":
                        err = str(export_error or "").strip().lower()
                        if err in _EXPORT_ERRORS:
                            event["export_error"] = err
                    if kind == "export" and export_features:
                        feats = sorted({
                            str(item).strip().lower() for item in export_features
                            if str(item).strip().lower() in _EXPORT_FEATURES
                        })
                        if feats:
                            event["export_features"] = feats
                db.execute("INSERT OR IGNORE INTO events VALUES(?,?,?)", (event_id, json.dumps(event), time.time()))
                db.execute("DELETE FROM events WHERE created<?", (time.time() - 6 * 86400,))
                # Bounded queue even if offline for a long period.
                db.execute("DELETE FROM events WHERE id IN (SELECT id FROM events ORDER BY created DESC LIMIT -1 OFFSET 4000)")
                self.queued_events = db.execute("SELECT COUNT(*) FROM events").fetchone()[0]
        except Exception:
            _log.warning("[Usage] Could not queue usage event", exc_info=True)

    def kick(self, *, force=False):
        if not settings()["enabled"] or (not force and time.time() < self._next_attempt) or not self._sender_lock.acquire(blocking=False):
            return
        threading.Thread(target=lambda: self._send(force=force), name="CapCapUsage", daemon=True).start()

    def start_session(self):
        if self._session_id or not settings()["enabled"]:
            return
        try:
            with closing(self._db(settings()["endpoint"])) as db, db:
                previous = db.execute("SELECT value FROM identity WHERE key='current_session'").fetchone()
                self._session_id = str(uuid.uuid4())
                db.execute("INSERT OR REPLACE INTO identity VALUES('current_session',?)", (self._session_id,))
            if previous:
                self.record("close", previous[0])
            self.record("open", self._session_id)
            self.kick(force=True)
        except Exception:
            _log.warning("[Usage] Could not start usage session", exc_info=True)

    def flush_on_exit(self):
        if self._session_id:
            self.record("close", self._session_id)
            self._session_id = ""
        self.kick(force=True)
        # Best effort only: never wait for a network response on the GUI thread.
        # Unacknowledged events stay on disk for the next launch.

    @staticmethod
    def _compact_heartbeats(db):
        # Seal a batch before sending. A lost acknowledgement must resend the
        # exact same ID and durations, even if new samples arrive meanwhile.
        db.execute("BEGIN IMMEDIATE")
        try:
            groups = {}
            totals = {}
            for identity, raw, created in db.execute("SELECT id,payload,created FROM events WHERE json_extract(payload,'$._mergeable')=1 ORDER BY created LIMIT 4000").fetchall():
                event = json.loads(raw)
                timestamp = datetime.fromisoformat(event["created_at"]).timestamp()
                bucket = (datetime.fromtimestamp(timestamp, timezone.utc) + timedelta(hours=7)).date().isoformat()
                group = groups.setdefault(bucket, [])
                count = totals.setdefault(bucket, [0, 0])
                if group and (count[0] + event["active_seconds"] > 86400 or count[1] + event["processing_seconds"] > 86400):
                    bucket = (bucket, identity)
                    group = groups.setdefault(bucket, [])
                    count = totals.setdefault(bucket, [0, 0])
                group.append((identity, event, created))
                count[0] += event["active_seconds"]
                count[1] += event["processing_seconds"]
            for group in groups.values():
                event = dict(group[0][1])
                event.pop("_mergeable", None)
                event["active_seconds"] = sum(r[1]["active_seconds"] for r in group)
                event["processing_seconds"] = sum(r[1]["processing_seconds"] for r in group)
                event["created_at"] = group[-1][1]["created_at"]
                db.executemany("DELETE FROM events WHERE id=?", [(r[0],) for r in group])
                db.execute("INSERT INTO events VALUES(?,?,?)", (event["id"], json.dumps(event), group[-1][2]))
            db.commit()
        except Exception:
            db.rollback()
            raise

    @staticmethod
    def _post(endpoint, action, payload, token=""):
        headers = {"Content-Type": "application/json", "Accept": "application/json", "User-Agent": f"CapCap/{APP_VERSION}"}
        if token:
            headers["Authorization"] = "Bearer " + token
        request = urllib.request.Request(endpoint + "/api/telemetry/" + action, data=json.dumps(payload).encode("utf-8"), headers=headers)
        # Do not follow redirects with installation credentials.
        class NoRedirect(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, req, fp, code, msg, headers, newurl):
                return None
        with urllib.request.build_opener(NoRedirect).open(request, timeout=4) as response:
            return json.loads(response.read(65536))

    def _send(self, *, force=True):
        try:
            config = settings()
            if not config["enabled"]:
                return
            with closing(self._db(config["endpoint"])) as db, db:
                db.execute("BEGIN IMMEDIATE")
                scheduled = db.execute("SELECT value FROM identity WHERE key='next_attempt'").fetchone()
                if not force and scheduled and float(scheduled[0]) > time.time():
                    self._next_attempt = float(scheduled[0])
                    return
                self._next_attempt = time.time() + SEND_INTERVAL_SECONDS + random.uniform(0, 15)
                db.execute("INSERT OR REPLACE INTO identity VALUES('next_attempt',?)", (str(self._next_attempt),))
                db.commit()
                db.execute("DELETE FROM events WHERE created<?", (time.time() - 6 * 86400,))
                db.commit()  # Never hold a SQLite write lock during a network request.
                self._compact_heartbeats(db)
                values = dict(db.execute("SELECT key,value FROM identity"))
                self.installation_id = values["id"]
                payload = {"installation_id": values["id"], "version": APP_VERSION}
                token = values.get("token", "")
                if not token:
                    # Prepare/Export can run in separate processes. They must all
                    # use the same credential, including simultaneous first sends.
                    db.execute("INSERT OR IGNORE INTO identity VALUES('token',?)", (str(uuid.uuid4()) + str(uuid.uuid4()),))
                    db.commit()
                    token = db.execute("SELECT value FROM identity WHERE key='token'").fetchone()[0]
                if values.get("registered") != "yes":
                    self._post(config["endpoint"], "register", {**payload, "token": token})
                    db.execute("INSERT OR REPLACE INTO identity VALUES('registered','yes')")
                    db.commit()
                sent = False
                for _ in range(5):
                    if settings() != config:
                        break
                    pending = db.execute("SELECT id,payload FROM events ORDER BY created LIMIT 40").fetchall()
                    self.queued_events = db.execute("SELECT COUNT(*) FROM events").fetchone()[0]
                    if not pending:
                        break
                    result = self._post(config["endpoint"], "events", {**payload, "events": [json.loads(row[1]) for row in pending]}, token)
                    if result.get("ok") is not True or result.get("accepted") != len(pending):
                        raise ValueError("Usage server did not acknowledge the batch")
                    db.executemany("DELETE FROM events WHERE id=?", [(row[0],) for row in pending])
                    db.commit()
                    sent = True
                self.queued_events = db.execute("SELECT COUNT(*) FROM events").fetchone()[0]
                if sent or values.get("registered") != "yes":
                    self.last_success = datetime.now().strftime("%H:%M:%S")
                    self.last_status = "Connected · " + self.last_success
        except Exception as error:
            detail = f"HTTP {error.code}" if isinstance(error, urllib.error.HTTPError) else type(error).__name__
            self.last_status = "Offline · " + detail
            retry_after = SEND_INTERVAL_SECONDS
            if isinstance(error, urllib.error.HTTPError) and error.code in (429, 503):
                try:
                    retry_after = min(86400, max(900, int(error.headers.get("Retry-After", "900"))))
                except (ValueError, TypeError):
                    retry_after = 900
            self._next_attempt = time.time() + retry_after + random.uniform(0, 15)
            try:
                with closing(self._db(config["endpoint"])) as db, db:
                    db.execute("INSERT OR REPLACE INTO identity VALUES('next_attempt',?)", (str(self._next_attempt),))
            except Exception:
                pass
            _log.info("[Usage] Reporting unavailable (%s); queued for retry", type(error).__name__)
        finally:
            self._sender_lock.release()


client = UsageClient()


def record_usage(kind, project="", **kwargs):
    # Telemetry must never change a workflow's result.
    try:
        client.record(kind, project, **kwargs)
    except Exception:
        _log.warning("[Usage] Optional reporting failed", exc_info=True)
