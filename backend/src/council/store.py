"""SQLite persistence for conversations, turns and messages."""

from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional


SCHEMA = """
CREATE TABLE IF NOT EXISTS conversations (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS turns (
    id TEXT PRIMARY KEY,
    conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    mode TEXT NOT NULL,
    targets TEXT NOT NULL,
    status TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS messages (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    id TEXT NOT NULL UNIQUE,
    conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    turn_id TEXT NOT NULL REFERENCES turns(id) ON DELETE CASCADE,
    role TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
    author TEXT NOT NULL,
    model TEXT,
    label TEXT,
    content TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL,
    error TEXT,
    duration_ms INTEGER,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_messages_conversation ON messages (conversation_id, seq);
CREATE INDEX IF NOT EXISTS idx_conversations_updated ON conversations (updated_at);
"""

DEFAULT_TITLE = "New chat"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def new_id() -> str:
    return uuid.uuid4().hex


class Store:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._db = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self._db.row_factory = sqlite3.Row
        self._db.execute("PRAGMA foreign_keys = ON")
        self._db.execute("PRAGMA journal_mode = WAL")
        self._db.executescript(SCHEMA)

    def close(self) -> None:
        self._db.close()

    def _exec(self, sql: str, params: tuple = ()) -> sqlite3.Cursor:
        with self._lock:
            return self._db.execute(sql, params)

    def _one(self, sql: str, params: tuple = ()) -> Optional[Dict[str, Any]]:
        row = self._exec(sql, params).fetchone()
        return dict(row) if row else None

    def _all(self, sql: str, params: tuple = ()) -> List[Dict[str, Any]]:
        return [dict(r) for r in self._exec(sql, params).fetchall()]

    # conversations

    def create_conversation(self, title: Optional[str] = None) -> Dict[str, Any]:
        cid, now = new_id(), _now()
        self._exec(
            "INSERT INTO conversations (id, title, created_at, updated_at) VALUES (?, ?, ?, ?)",
            (cid, title or DEFAULT_TITLE, now, now),
        )
        return self.get_conversation(cid)  # type: ignore[return-value]

    def get_conversation(self, cid: str) -> Optional[Dict[str, Any]]:
        return self._one("SELECT * FROM conversations WHERE id = ?", (cid,))

    def list_conversations(self) -> List[Dict[str, Any]]:
        return self._all("SELECT * FROM conversations ORDER BY updated_at DESC")

    def rename_conversation(self, cid: str, title: str) -> Optional[Dict[str, Any]]:
        self._exec("UPDATE conversations SET title = ? WHERE id = ?", (title, cid))
        return self.get_conversation(cid)

    def delete_conversation(self, cid: str) -> bool:
        return self._exec("DELETE FROM conversations WHERE id = ?", (cid,)).rowcount > 0

    def touch_conversation(self, cid: str) -> None:
        self._exec("UPDATE conversations SET updated_at = ? WHERE id = ?", (_now(), cid))

    # turns

    def create_turn(self, cid: str, mode: str, targets: List[str]) -> Dict[str, Any]:
        tid = new_id()
        self._exec(
            "INSERT INTO turns (id, conversation_id, mode, targets, status, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (tid, cid, mode, json.dumps(targets), "running", _now()),
        )
        return {"id": tid, "conversation_id": cid, "mode": mode, "targets": targets, "status": "running"}

    def finish_turn(self, tid: str, status: str) -> None:
        self._exec("UPDATE turns SET status = ? WHERE id = ?", (status, tid))

    # messages

    def add_message(
        self,
        cid: str,
        turn_id: str,
        *,
        role: str,
        author: str,
        content: str = "",
        status: str = "complete",
        label: Optional[str] = None,
        model: Optional[str] = None,
    ) -> Dict[str, Any]:
        mid = new_id()
        self._exec(
            "INSERT INTO messages (id, conversation_id, turn_id, role, author, model, label, content, status, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (mid, cid, turn_id, role, author, model, label, content, status, _now()),
        )
        self.touch_conversation(cid)
        return self.get_message(mid)  # type: ignore[return-value]

    def get_message(self, mid: str) -> Optional[Dict[str, Any]]:
        return self._one("SELECT * FROM messages WHERE id = ?", (mid,))

    def update_message(self, mid: str, **fields: Any) -> None:
        allowed = {"content", "status", "error", "model", "duration_ms", "label"}
        cols = [k for k in fields if k in allowed]
        if not cols:
            return
        sql = f"UPDATE messages SET {', '.join(f'{c} = ?' for c in cols)} WHERE id = ?"
        self._exec(sql, tuple(fields[c] for c in cols) + (mid,))

    def list_messages(self, cid: str) -> List[Dict[str, Any]]:
        return self._all("SELECT * FROM messages WHERE conversation_id = ? ORDER BY seq", (cid,))

    def recover_interrupted(self) -> int:
        """Anything still marked running after a restart was cut off; mark it stopped."""
        self._exec("UPDATE turns SET status = 'stopped' WHERE status = 'running'")
        return self._exec("UPDATE messages SET status = 'stopped' WHERE status = 'streaming'").rowcount
