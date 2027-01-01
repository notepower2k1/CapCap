"""Private per-owner assistant chat history stored in local SQLite."""
from __future__ import annotations

from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import threading
import time
import uuid

MAX_TURNS = 30
MAX_TITLE_CHARS = 80
DB_FILENAME = "history.sqlite3"


def _folder():
    override = os.environ.get("CAPCAP_ASSISTANT_DIR") or os.environ.get("CAPCAP_ASSISTANT_HISTORY_DIR")
    if override:
        return Path(override)
    return Path(os.environ.get("LOCALAPPDATA", Path.home())) / "CapCap" / "assistant"


class ChatHistory:
    def __init__(self, owner_id, path=None, *, folder=None):
        if not isinstance(owner_id, str) or not owner_id.strip():
            raise ValueError("A supporter owner id is required.")
        self._owner_key = hashlib.sha256(owner_id.strip().encode("utf-8")).hexdigest()
        if path is not None:
            target = Path(path)
            if target.exists() and target.is_dir():
                target = target / DB_FILENAME
        elif folder is not None:
            target = Path(folder) / DB_FILENAME
        else:
            target = _folder() / DB_FILENAME
        self._path = target
        self._lock = threading.RLock()
        with closing(self._connect()) as db:
            self._init_schema(db)

    def _connect(self):
        parent = self._path.parent
        existed = parent.exists()
        parent.mkdir(parents=True, exist_ok=True)
        if not existed:
            try:
                os.chmod(parent, 0o700)
            except OSError:
                pass
        db = sqlite3.connect(str(self._path), timeout=1.0)
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA busy_timeout=1000")
        return db

    def _init_schema(self, db):
        db.executescript(
            """
            CREATE TABLE IF NOT EXISTS conversations (
                owner_key TEXT NOT NULL,
                id TEXT NOT NULL,
                title TEXT NOT NULL,
                created_ns INTEGER NOT NULL,
                updated_ns INTEGER NOT NULL,
                PRIMARY KEY (owner_key, id)
            );
            CREATE TABLE IF NOT EXISTS turns (
                seq INTEGER PRIMARY KEY AUTOINCREMENT,
                owner_key TEXT NOT NULL,
                chat_id TEXT NOT NULL,
                question TEXT NOT NULL,
                answer TEXT NOT NULL,
                help_ids TEXT NOT NULL,
                created_ns INTEGER NOT NULL,
                FOREIGN KEY (owner_key, chat_id) REFERENCES conversations(owner_key, id) ON DELETE CASCADE
            );
            CREATE INDEX IF NOT EXISTS idx_turns_owner_chat_seq
                ON turns(owner_key, chat_id, seq);
            """
        )
        db.commit()

    def conversations(self):
        with self._lock, closing(self._connect()) as db:
            rows = db.execute(
                "SELECT id, title FROM conversations WHERE owner_key=? "
                "ORDER BY updated_ns DESC, created_ns DESC, id DESC",
                (self._owner_key,),
            ).fetchall()
            return [{"id": row[0], "title": row[1]} for row in rows]

    def turns(self, chat_id):
        if not isinstance(chat_id, str) or not chat_id:
            return []
        with self._lock, closing(self._connect()) as db:
            rows = db.execute(
                "SELECT question, answer, help_ids FROM turns "
                "WHERE owner_key=? AND chat_id=? ORDER BY seq ASC",
                (self._owner_key, chat_id),
            ).fetchall()
            result = []
            for question, answer, help_ids in rows:
                try:
                    ids = json.loads(help_ids)
                except (TypeError, ValueError):
                    ids = []
                if not isinstance(ids, list):
                    ids = []
                result.append({"question": question, "answer": answer, "help_ids": ids})
            return result

    def append(self, chat_id_or_none, question, answer, help_ids):
        if not isinstance(question, str) or not isinstance(answer, str):
            raise TypeError("Question and answer must be text.")
        if not question.strip():
            raise ValueError("Question is required.")
        if not answer.strip():
            raise ValueError("Answer is required.")
        if help_ids is None:
            ids = []
        elif isinstance(help_ids, (list, tuple)):
            ids = list(help_ids)
        else:
            raise TypeError("help_ids must be a list.")
        encoded_ids = json.dumps(ids, ensure_ascii=False)
        if chat_id_or_none is None:
            chat_id = str(uuid.uuid4())
        else:
            if not isinstance(chat_id_or_none, str) or not chat_id_or_none.strip():
                raise ValueError("Invalid conversation id.")
            chat_id = chat_id_or_none.strip()
            if len(chat_id) > 200:
                raise ValueError("Invalid conversation id.")
        text = " ".join(question.split())
        title = (text or "Untitled")[:MAX_TITLE_CHARS]
        with self._lock, closing(self._connect()) as db:
            with db:
                latest = db.execute(
                    "SELECT COALESCE(MAX(updated_ns), 0) FROM conversations WHERE owner_key=?",
                    (self._owner_key,),
                ).fetchone()[0]
                now = max(time.time_ns(), int(latest) + 1)
                existing = db.execute(
                    "SELECT title FROM conversations WHERE owner_key=? AND id=?",
                    (self._owner_key, chat_id),
                ).fetchone()
                if existing is None:
                    db.execute(
                        "INSERT INTO conversations(owner_key, id, title, created_ns, updated_ns) "
                        "VALUES(?, ?, ?, ?, ?)",
                        (self._owner_key, chat_id, title, now, now),
                    )
                else:
                    db.execute(
                        "UPDATE conversations SET updated_ns=? WHERE owner_key=? AND id=?",
                        (now, self._owner_key, chat_id),
                    )
                db.execute(
                    "INSERT INTO turns(owner_key, chat_id, question, answer, help_ids, created_ns) "
                    "VALUES(?, ?, ?, ?, ?, ?)",
                    (self._owner_key, chat_id, question, answer, encoded_ids, now),
                )
                db.execute(
                    "DELETE FROM turns WHERE owner_key=? AND chat_id=? AND seq NOT IN ("
                    "SELECT seq FROM turns WHERE owner_key=? AND chat_id=? "
                    "ORDER BY seq DESC LIMIT ?)",
                    (self._owner_key, chat_id, self._owner_key, chat_id, MAX_TURNS),
                )
        return chat_id

    def delete(self, chat_id):
        if not isinstance(chat_id, str) or not chat_id:
            return
        with self._lock, closing(self._connect()) as db:
            with db:
                db.execute(
                    "DELETE FROM turns WHERE owner_key=? AND chat_id=?",
                    (self._owner_key, chat_id),
                )
                db.execute(
                    "DELETE FROM conversations WHERE owner_key=? AND id=?",
                    (self._owner_key, chat_id),
                )

    def clear(self):
        with self._lock, closing(self._connect()) as db:
            with db:
                db.execute("DELETE FROM turns WHERE owner_key=?", (self._owner_key,))
                db.execute("DELETE FROM conversations WHERE owner_key=?", (self._owner_key,))
