"""SQLite persistence for folders, conversations, turns, messages and attachments."""

from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional


SCHEMA = """
CREATE TABLE IF NOT EXISTS folders (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    instructions TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS conversations (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    folder_id TEXT REFERENCES folders(id) ON DELETE SET NULL,
    continued_from TEXT REFERENCES conversations(id) ON DELETE SET NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS turns (
    id TEXT PRIMARY KEY,
    conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    mode TEXT NOT NULL,
    targets TEXT NOT NULL,
    web INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL,
    brief_id TEXT,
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
    intermediate INTEGER NOT NULL DEFAULT 0,
    activity TEXT NOT NULL DEFAULT '[]',
    data TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS attachments (
    id TEXT PRIMARY KEY,
    message_id TEXT REFERENCES messages(id) ON DELETE CASCADE,
    folder_id TEXT REFERENCES folders(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    mime TEXT NOT NULL,
    size INTEGER NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('text', 'image')),
    filename TEXT NOT NULL,
    text TEXT,
    truncated INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_messages_conversation ON messages (conversation_id, seq);
CREATE INDEX IF NOT EXISTS idx_attachments_message ON attachments (message_id);
CREATE INDEX IF NOT EXISTS idx_conversations_updated ON conversations (updated_at);
"""

DEFAULT_TITLE = "New chat"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def new_id() -> str:
    return uuid.uuid4().hex


def _bool_fields(row: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """Decode the columns SQLite stores as integers or JSON text."""
    if row is not None:
        if "intermediate" in row:
            row["intermediate"] = bool(row["intermediate"])
        if isinstance(row.get("activity"), str):
            row["activity"] = json.loads(row["activity"] or "[]")
        if isinstance(row.get("data"), str):
            row["data"] = json.loads(row["data"])
    return row


def _attachment_view(row: Dict[str, Any], include_text: bool, keep_internal: bool = False) -> Dict[str, Any]:
    view = {k: row[k] for k in ("id", "message_id", "name", "mime", "size", "kind")}
    view["folder_id"] = row.get("folder_id")
    view["truncated"] = bool(row["truncated"])
    if include_text:
        view["text"] = row["text"]
    if keep_internal or include_text:
        view["filename"] = row["filename"]
    return view


class Store:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._db = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self._db.row_factory = sqlite3.Row
        self._db.execute("PRAGMA foreign_keys = ON")
        self._db.execute("PRAGMA journal_mode = WAL")
        self._db.executescript(SCHEMA)
        self._migrate()

    def _migrate(self) -> None:
        """Add columns introduced after the first schema, for databases created earlier."""
        added = {
            "messages": {
                "intermediate": "INTEGER NOT NULL DEFAULT 0",
                "activity": "TEXT NOT NULL DEFAULT '[]'",
                "data": "TEXT",
            },
            "turns": {"web": "INTEGER NOT NULL DEFAULT 0", "brief_id": "TEXT"},
            "conversations": {
                "folder_id": "TEXT REFERENCES folders(id) ON DELETE SET NULL",
                "continued_from": "TEXT REFERENCES conversations(id) ON DELETE SET NULL",
            },
            "attachments": {"folder_id": "TEXT REFERENCES folders(id) ON DELETE CASCADE"},
        }
        for table, columns in added.items():
            existing = {row["name"] for row in self._db.execute(f"PRAGMA table_info({table})")}
            for name, decl in columns.items():
                if name not in existing:
                    self._db.execute(f"ALTER TABLE {table} ADD COLUMN {name} {decl}")
        self._db.execute("CREATE INDEX IF NOT EXISTS idx_conversations_folder ON conversations (folder_id)")
        self._db.execute("CREATE INDEX IF NOT EXISTS idx_attachments_folder ON attachments (folder_id)")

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

    def create_conversation(self, title: Optional[str] = None, folder_id: Optional[str] = None,
                            continued_from: Optional[str] = None) -> Dict[str, Any]:
        cid, now = new_id(), _now()
        self._exec(
            "INSERT INTO conversations (id, title, folder_id, continued_from, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (cid, title or DEFAULT_TITLE, folder_id, continued_from, now, now),
        )
        return self.get_conversation(cid)  # type: ignore[return-value]

    def get_conversation(self, cid: str) -> Optional[Dict[str, Any]]:
        return self._one("SELECT * FROM conversations WHERE id = ?", (cid,))

    def list_conversations(self) -> List[Dict[str, Any]]:
        return self._all("SELECT * FROM conversations ORDER BY updated_at DESC")

    def rename_conversation(self, cid: str, title: str) -> Optional[Dict[str, Any]]:
        self._exec("UPDATE conversations SET title = ? WHERE id = ?", (title, cid))
        return self.get_conversation(cid)

    def move_conversation(self, cid: str, folder_id: Optional[str]) -> Optional[Dict[str, Any]]:
        self._exec("UPDATE conversations SET folder_id = ? WHERE id = ?", (folder_id, cid))
        return self.get_conversation(cid)

    def delete_conversation(self, cid: str) -> bool:
        return self._exec("DELETE FROM conversations WHERE id = ?", (cid,)).rowcount > 0

    def touch_conversation(self, cid: str) -> None:
        self._exec("UPDATE conversations SET updated_at = ? WHERE id = ?", (_now(), cid))

    # folders

    def create_folder(self, name: str) -> Dict[str, Any]:
        fid, now = new_id(), _now()
        self._exec("INSERT INTO folders (id, name, created_at, updated_at) VALUES (?, ?, ?, ?)", (fid, name, now, now))
        return self.get_folder(fid)  # type: ignore[return-value]

    def get_folder(self, fid: str, include_text: bool = False) -> Optional[Dict[str, Any]]:
        folder = self._one("SELECT * FROM folders WHERE id = ?", (fid,))
        if folder:
            rows = self._all("SELECT * FROM attachments WHERE folder_id = ? ORDER BY created_at", (fid,))
            folder["attachments"] = [_attachment_view(r, include_text) for r in rows]
            folder["text_chars"] = sum(len(r["text"] or "") for r in rows)
        return folder

    def list_folders(self) -> List[Dict[str, Any]]:
        ids = [r["id"] for r in self._all("SELECT id FROM folders ORDER BY name COLLATE NOCASE")]
        return [self.get_folder(fid) for fid in ids]  # type: ignore[misc]

    def update_folder(self, fid: str, *, name: Optional[str] = None,
                      instructions: Optional[str] = None) -> Optional[Dict[str, Any]]:
        if name is not None:
            self._exec("UPDATE folders SET name = ?, updated_at = ? WHERE id = ?", (name, _now(), fid))
        if instructions is not None:
            self._exec("UPDATE folders SET instructions = ?, updated_at = ? WHERE id = ?", (instructions, _now(), fid))
        return self.get_folder(fid)

    def delete_folder(self, fid: str) -> List[str]:
        """Delete a folder and its files; its conversations are kept and become unfiled.

        Returns the stored file names of the folder's files so the caller can delete them.
        """
        files = [r["filename"] for r in self._all("SELECT filename FROM attachments WHERE folder_id = ?", (fid,))]
        self._exec("DELETE FROM folders WHERE id = ?", (fid,))
        return files

    def add_folder_attachment(self, fid: str, aid: str) -> bool:
        """Attach an uploaded, unused file to a folder."""
        return self._exec(
            "UPDATE attachments SET folder_id = ? WHERE id = ? AND message_id IS NULL AND folder_id IS NULL",
            (fid, aid)).rowcount > 0

    def remove_folder_attachment(self, fid: str, aid: str) -> Optional[str]:
        row = self._one("SELECT filename FROM attachments WHERE id = ? AND folder_id = ?", (aid, fid))
        if not row:
            return None
        self._exec("DELETE FROM attachments WHERE id = ?", (aid,))
        return row["filename"]

    def unused_attachment_chars(self, aid: str) -> Optional[int]:
        row = self._one("SELECT text FROM attachments WHERE id = ? AND message_id IS NULL AND folder_id IS NULL", (aid,))
        return None if row is None else len(row["text"] or "")

    # turns

    def create_turn(self, cid: str, mode: str, targets: List[str], web: bool = False,
                    brief_id: Optional[str] = None) -> Dict[str, Any]:
        """brief_id: for a research run, the brief message it carries out."""
        tid = new_id()
        self._exec(
            "INSERT INTO turns (id, conversation_id, mode, targets, web, status, brief_id, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (tid, cid, mode, json.dumps(targets), int(web), "running", brief_id, _now()),
        )
        return {"id": tid, "conversation_id": cid, "mode": mode, "targets": targets, "web": web, "status": "running",
                "brief_id": brief_id}

    def finish_turn(self, tid: str, status: str) -> None:
        self._exec("UPDATE turns SET status = ? WHERE id = ?", (status, tid))

    def get_turn(self, tid: str) -> Optional[Dict[str, Any]]:
        row = self._one("SELECT * FROM turns WHERE id = ?", (tid,))
        if row:
            row["targets"] = json.loads(row["targets"])
            row["web"] = bool(row["web"])
        return row

    def turn_before(self, cid: str, tid: str) -> Optional[Dict[str, Any]]:
        """The turn whose messages come just before the given turn's first message."""
        row = self._one(
            "SELECT turn_id FROM messages WHERE conversation_id = ? AND seq <"
            " (SELECT MIN(seq) FROM messages WHERE turn_id = ?) ORDER BY seq DESC LIMIT 1", (cid, tid))
        return self.get_turn(row["turn_id"]) if row else None

    def turn_messages(self, tid: str) -> List[Dict[str, Any]]:
        return [_bool_fields(r) for r in self._all(  # type: ignore[misc]
            f"{self._MESSAGE_SELECT} WHERE m.turn_id = ? ORDER BY m.seq", (tid,))]

    def last_turn(self, cid: str) -> Optional[Dict[str, Any]]:
        row = self._one(
            "SELECT turn_id FROM messages WHERE conversation_id = ? ORDER BY seq DESC LIMIT 1", (cid,)
        )
        return self.get_turn(row["turn_id"]) if row else None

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
        intermediate: bool = False,
    ) -> Dict[str, Any]:
        mid = new_id()
        self._exec(
            "INSERT INTO messages (id, conversation_id, turn_id, role, author, model, label, content, status,"
            " intermediate, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (mid, cid, turn_id, role, author, model, label, content, status, int(intermediate), _now()),
        )
        self.touch_conversation(cid)
        return self.get_message(mid)  # type: ignore[return-value]

    # Each message carries its turn's mode and status, which the page needs for research briefs.
    _MESSAGE_SELECT = ("SELECT m.*, t.mode AS turn_mode, t.status AS turn_status"
                       " FROM messages m JOIN turns t ON t.id = m.turn_id")

    def get_message(self, mid: str) -> Optional[Dict[str, Any]]:
        return _bool_fields(self._one(f"{self._MESSAGE_SELECT} WHERE m.id = ?", (mid,)))

    def update_message(self, mid: str, **fields: Any) -> None:
        allowed = {"content", "status", "error", "model", "duration_ms", "label", "activity", "data"}
        cols = [k for k in fields if k in allowed]
        if not cols:
            return
        if "activity" in fields:
            fields = {**fields, "activity": json.dumps(fields["activity"])}
        if "data" in fields:
            fields = {**fields, "data": None if fields["data"] is None else json.dumps(fields["data"])}
        sql = f"UPDATE messages SET {', '.join(f'{c} = ?' for c in cols)} WHERE id = ?"
        self._exec(sql, tuple(fields[c] for c in cols) + (mid,))

    def list_messages(self, cid: str, include_text: bool = False) -> List[Dict[str, Any]]:
        """Messages in order, each with its attachments (their extracted text only if asked for)."""
        rows = [_bool_fields(r) for r in self._all(
            f"{self._MESSAGE_SELECT} WHERE m.conversation_id = ? ORDER BY m.seq", (cid,))]
        by_message: Dict[str, List[Dict[str, Any]]] = {}
        for att in self._all(
            "SELECT a.* FROM attachments a JOIN messages m ON m.id = a.message_id"
            " WHERE m.conversation_id = ? ORDER BY a.created_at", (cid,)
        ):
            by_message.setdefault(att["message_id"], []).append(_attachment_view(att, include_text))
        for row in rows:
            row["attachments"] = by_message.get(row["id"], [])  # type: ignore[index]
        return rows  # type: ignore[return-value]

    # attachments

    def add_attachment(self, *, name: str, mime: str, size: int, kind: str, filename: str,
                       text: Optional[str], truncated: bool, attachment_id: Optional[str] = None) -> Dict[str, Any]:
        aid = attachment_id or new_id()
        self._exec(
            "INSERT INTO attachments (id, name, mime, size, kind, filename, text, truncated, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (aid, name, mime, size, kind, filename, text, int(truncated), _now()),
        )
        return self.get_attachment(aid)  # type: ignore[return-value]

    def get_attachment(self, aid: str, include_text: bool = False) -> Optional[Dict[str, Any]]:
        row = self._one("SELECT * FROM attachments WHERE id = ?", (aid,))
        return _attachment_view(row, include_text, keep_internal=True) if row else None

    def link_attachments(self, message_id: str, ids: List[str]) -> List[Dict[str, Any]]:
        """Attach uploaded, not-yet-sent files to a message. Unknown or already-used ids are ignored."""
        for aid in ids:
            self._exec("UPDATE attachments SET message_id = ? WHERE id = ? AND message_id IS NULL AND folder_id IS NULL",
                       (message_id, aid))
        rows = self._all("SELECT * FROM attachments WHERE message_id = ? ORDER BY created_at", (message_id,))
        return [_attachment_view(r, False) for r in rows]

    def conversation_attachment_files(self, cid: str) -> List[str]:
        rows = self._all(
            "SELECT a.filename FROM attachments a JOIN messages m ON m.id = a.message_id WHERE m.conversation_id = ?",
            (cid,))
        return [r["filename"] for r in rows]

    def delete_turn_replies(self, turn_id: str) -> List[str]:
        """Remove a turn's assistant messages (for regenerating it); returns the deleted ids."""
        ids = [r["id"] for r in self._all(
            "SELECT id FROM messages WHERE turn_id = ? AND role = 'assistant'", (turn_id,))]
        self._exec("DELETE FROM messages WHERE turn_id = ? AND role = 'assistant'", (turn_id,))
        return ids

    def recover_interrupted(self) -> int:
        """Anything still marked running after a restart was cut off; mark it stopped."""
        self._exec("UPDATE turns SET status = 'stopped' WHERE status = 'running'")
        return self._exec("UPDATE messages SET status = 'stopped' WHERE status = 'streaming'").rowcount
