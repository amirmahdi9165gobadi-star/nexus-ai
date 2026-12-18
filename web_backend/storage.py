from __future__ import annotations

import re
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

_CONV_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,128}$")
_VALID_ROLES = {"user", "assistant", "system"}


def validate_conversation_id(conversation_id: str) -> str:
    cleaned = conversation_id.strip()
    if not _CONV_ID_RE.match(cleaned):
        raise ValueError("Invalid conversation_id: use 1-128 alphanumeric, '-', or '_' chars.")
    return cleaned


class ConversationStorage:
    def __init__(self, db_path: str = "nexus_web.db") -> None:
        self.db_path = db_path
        if db_path != ":memory:":
            Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_db()

    def _init_db(self) -> None:
        with self._lock:
            self._conn.execute("PRAGMA foreign_keys = ON;")
            if self.db_path != ":memory:":
                self._conn.execute("PRAGMA journal_mode = WAL;")
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS conversations (
                    id TEXT PRIMARY KEY,
                    created_at TEXT NOT NULL
                );
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    conversation_id TEXT NOT NULL,
                    role TEXT NOT NULL CHECK (role IN ('user', 'assistant', 'system')),
                    content TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY (conversation_id) REFERENCES conversations(id) ON DELETE CASCADE
                );
                """
            )
            self._conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_messages_conv_id
                ON messages (conversation_id, id);
                """
            )
            self._conn.commit()

    def add_message(self, conversation_id: str, role: str, content: str) -> dict[str, Any]:
        conv_id = validate_conversation_id(conversation_id)
        if role not in _VALID_ROLES:
            raise ValueError(f"Invalid role: {role}")
        now = datetime.now(timezone.utc).isoformat()
        with self._lock:
            self._conn.execute(
                "INSERT OR IGNORE INTO conversations (id, created_at) VALUES (?, ?);",
                (conv_id, now),
            )
            cursor = self._conn.execute(
                """
                INSERT INTO messages (conversation_id, role, content, created_at)
                VALUES (?, ?, ?, ?);
                """,
                (conv_id, role, content, now),
            )
            self._conn.commit()
            msg_id = cursor.lastrowid
        return {
            "id": msg_id,
            "conversation_id": conv_id,
            "role": role,
            "content": content,
            "created_at": now,
        }

    def get_messages(self, conversation_id: str, limit: int = 100) -> list[dict[str, Any]]:
        conv_id = validate_conversation_id(conversation_id)
        safe_limit = max(1, min(limit, 500))
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT id, conversation_id, role, content, created_at
                FROM messages
                WHERE conversation_id = ?
                ORDER BY id DESC
                LIMIT ?;
                """,
                (conv_id, safe_limit),
            ).fetchall()
        return [dict(row) for row in reversed(rows)]

    def get_history_for_adapter(
        self,
        conversation_id: str,
        limit: int = 20,
    ) -> list[dict[str, str]]:
        messages = self.get_messages(conversation_id, limit=limit)
        return [{"role": m["role"], "content": m["content"]} for m in messages]

    def delete_conversation(self, conversation_id: str) -> None:
        conv_id = validate_conversation_id(conversation_id)
        with self._lock:
            self._conn.execute("DELETE FROM conversations WHERE id = ?;", (conv_id,))
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()
