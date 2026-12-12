"""Thread-safe, persistent multi-session conversation and fact memory."""

from __future__ import annotations

import json
import logging
import re
import sqlite3
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

logger = logging.getLogger("nexus.memory.store")
Role = Literal["user", "assistant", "system", "tool"]
SENSITIVE_VALUE_RE = re.compile(
    r"(?i)\b(api[_-]?key|access[_-]?token|authorization|bearer|token|password|secret)\s*(?:[:=]\s*|\s+)(?:Bearer\s+)?([^\s,;]+)"
)
GEMINI_KEY_RE = re.compile(r"\bAIza[0-9A-Za-z_-]{20,}\b")
SCHEMA_VERSION = 1


def _redact_sensitive_text(text: str) -> str:
    text = GEMINI_KEY_RE.sub("[REDACTED_API_KEY]", text)
    return SENSITIVE_VALUE_RE.sub(r"\1=[REDACTED]", text)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class ChatMessage(BaseModel):
    role: Role
    content: str
    timestamp: str = Field(default_factory=_now)
    tool_name: str | None = None
    session_id: str = ""


class ChatSession(BaseModel):
    id: str
    title: str
    created_at: str
    updated_at: str


class MemoryFact(BaseModel):
    key: str
    value: str
    category: str = "general"
    updated_at: str = Field(default_factory=_now)


class MemoryStore:
    """SQLite WAL store; a supplied legacy memory.json is migrated once."""

    def __init__(self, file_path: Path, max_history: int = 50) -> None:
        self.legacy_path = (
            file_path if file_path.suffix.lower() == ".json" else file_path.with_name("memory.json")
        )
        if file_path.suffix.lower() == ".json":
            database_name = (
                "nexus.db"
                if file_path.name.lower() == "memory.json"
                else file_path.with_suffix(".db").name
            )
            self.file_path = file_path.with_name(database_name)
        else:
            self.file_path = file_path
        self.max_history = max(1, max_history)
        self._lock = threading.RLock()
        self.file_path.parent.mkdir(parents=True, exist_ok=True)
        self.recovery_backup: Path | None = None
        self._conn = self._connect()
        try:
            self._initialize_database()
        except sqlite3.DatabaseError as exc:
            self._conn.close()
            if not self._looks_corrupt(exc):
                raise
            self.recovery_backup = self._preserve_corrupt_database()
            logger.error("Corrupt conversation database preserved at %s", self.recovery_backup)
            self._conn = self._connect()
            self._initialize_database()
        self._migrate_legacy_json()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.file_path, check_same_thread=False, timeout=10)
        connection.row_factory = sqlite3.Row
        return connection

    @staticmethod
    def _looks_corrupt(error: sqlite3.DatabaseError) -> bool:
        detail = str(error).casefold()
        return any(
            marker in detail
            for marker in (
                "not a database",
                "malformed",
                "disk image is malformed",
                "file is encrypted",
                "unsupported file format",
            )
        )

    def _preserve_corrupt_database(self) -> Path:
        backup = self.file_path.with_name(
            f"{self.file_path.name}.corrupt-{datetime.now(timezone.utc):%Y%m%dT%H%M%S}-{uuid.uuid4().hex[:8]}"
        )
        self.file_path.replace(backup)
        for suffix in ("-wal", "-shm"):
            sidecar = Path(f"{self.file_path}{suffix}")
            if sidecar.exists():
                sidecar.replace(Path(f"{backup}{suffix}"))
        return backup

    def _initialize_database(self) -> None:
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA foreign_keys=ON")
            current_version = int(self._conn.execute("PRAGMA user_version").fetchone()[0])
            if current_version > SCHEMA_VERSION:
                raise sqlite3.DatabaseError(
                    f"Database schema {current_version} is newer than supported {SCHEMA_VERSION}"
                )
            self._conn.executescript("""
                CREATE TABLE IF NOT EXISTS sessions (
                    id TEXT PRIMARY KEY, title TEXT NOT NULL,
                    created_at TEXT NOT NULL, updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
                    role TEXT NOT NULL, content TEXT NOT NULL, timestamp TEXT NOT NULL,
                    tool_name TEXT
                );
                CREATE INDEX IF NOT EXISTS idx_messages_session_time ON messages(session_id, id);
                CREATE TABLE IF NOT EXISTS facts (
                    key TEXT PRIMARY KEY, value TEXT NOT NULL,
                    category TEXT NOT NULL DEFAULT 'general', updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS app_state (key TEXT PRIMARY KEY, value TEXT NOT NULL);
            """)
            self._conn.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
            self._ensure_session()
            active = self._conn.execute(
                "SELECT value FROM app_state WHERE key='active_session_id'"
            ).fetchone()
            self._active_session_id = str(active["value"]) if active else self._ensure_session()
            if not self._conn.execute(
                "SELECT 1 FROM sessions WHERE id=?", (self._active_session_id,)
            ).fetchone():
                self._active_session_id = self._ensure_session()

    def _ensure_session(self) -> str:
        row = self._conn.execute("SELECT id FROM sessions ORDER BY created_at LIMIT 1").fetchone()
        if row:
            return str(row["id"])
        sid, now = str(uuid.uuid4()), _now()
        self._conn.execute("INSERT INTO sessions VALUES (?, ?, ?, ?)", (sid, "New Chat", now, now))
        self._conn.commit()
        return sid

    @property
    def active_session_id(self) -> str:
        with self._lock:
            if not self._conn.execute(
                "SELECT 1 FROM sessions WHERE id=?", (self._active_session_id,)
            ).fetchone():
                self._active_session_id = self._ensure_session()
            return self._active_session_id

    def create_session(self, title: str = "New Chat") -> ChatSession:
        sid, now = str(uuid.uuid4()), _now()
        with self._lock:
            self._conn.execute(
                "INSERT INTO sessions VALUES (?, ?, ?, ?)",
                (sid, title.strip() or "New Chat", now, now),
            )
            self._conn.execute(
                "INSERT OR REPLACE INTO app_state(key,value) VALUES('active_session_id',?)",
                (sid,),
            )
            self._active_session_id = sid
            self._conn.commit()
            return ChatSession(
                id=sid,
                title=title.strip() or "New Chat",
                created_at=now,
                updated_at=now,
            )

    def list_sessions(self, query: str | None = None) -> list[ChatSession]:
        with self._lock:
            if query and query.strip():
                pattern = f"%{query.strip()}%"
                rows = self._conn.execute(
                    "SELECT DISTINCT s.* FROM sessions s LEFT JOIN messages m ON m.session_id=s.id WHERE s.title LIKE ? OR m.content LIKE ? ORDER BY s.updated_at DESC",
                    (pattern, pattern),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT * FROM sessions ORDER BY updated_at DESC"
                ).fetchall()
            return [ChatSession(**dict(row)) for row in rows]

    def rename_session(self, session_id: str, title: str) -> bool:
        with self._lock:
            cur = self._conn.execute(
                "UPDATE sessions SET title=?, updated_at=? WHERE id=?",
                (title.strip() or "New Chat", _now(), session_id),
            )
            self._conn.commit()
            return bool(cur.rowcount)

    def delete_session(self, session_id: str) -> bool:
        with self._lock:
            cur = self._conn.execute("DELETE FROM sessions WHERE id=?", (session_id,))
            self._conn.commit()
            if session_id == self._active_session_id:
                self._active_session_id = self._ensure_session()
                self._conn.execute(
                    "INSERT OR REPLACE INTO app_state(key,value) VALUES('active_session_id',?)",
                    (self._active_session_id,),
                )
                self._conn.commit()
            return bool(cur.rowcount)

    def search_sessions(self, query: str) -> list[ChatSession]:
        return self.list_sessions(query)

    def get_messages(
        self, session_id: str | None = None, limit: int | None = None
    ) -> list[ChatMessage]:
        sid = session_id or self.active_session_id
        sql = "SELECT * FROM messages WHERE session_id=? ORDER BY id"
        params: tuple[object, ...] = (sid,)
        if limit is not None:
            sql = "SELECT * FROM (SELECT * FROM messages WHERE session_id=? ORDER BY id DESC LIMIT ?) ORDER BY id"
            params = (sid, max(0, limit))
        with self._lock:
            rows = self._conn.execute(sql, params).fetchall()
            return [
                ChatMessage(
                    role=row["role"],
                    content=row["content"],
                    timestamp=row["timestamp"],
                    tool_name=row["tool_name"],
                    session_id=row["session_id"],
                )
                for row in rows
            ]

    def switch_session(self, session_id: str) -> list[ChatMessage]:
        with self._lock:
            if not self._conn.execute(
                "SELECT 1 FROM sessions WHERE id=?", (session_id,)
            ).fetchone():
                raise KeyError(f"Unknown session: {session_id}")
            self._active_session_id = session_id
            self._conn.execute(
                "INSERT OR REPLACE INTO app_state(key,value) VALUES('active_session_id',?)",
                (session_id,),
            )
            self._conn.commit()
        return self.get_messages(session_id)

    def add_message(
        self,
        role: Role,
        content: str,
        tool_name: str | None = None,
        session_id: str | None = None,
    ) -> ChatMessage:
        content = _redact_sensitive_text(content)
        sid = session_id or self.active_session_id
        now = _now()
        with self._lock:
            try:
                exists = self._conn.execute("SELECT 1 FROM sessions WHERE id=?", (sid,)).fetchone()
                if not exists:
                    raise KeyError(f"Unknown session: {sid}")
                self._conn.execute(
                    "INSERT INTO messages(session_id, role, content, timestamp, tool_name) VALUES (?, ?, ?, ?, ?)",
                    (sid, role, content, now, tool_name),
                )
                row = self._conn.execute("SELECT title FROM sessions WHERE id=?", (sid,)).fetchone()
                title = row["title"]
                if title == "New Chat" and role == "user":
                    title = " ".join(content.split())[:48] or "New Chat"
                self._conn.execute(
                    "UPDATE sessions SET title=?, updated_at=? WHERE id=?",
                    (title, now, sid),
                )
                excess = self._conn.execute(
                    "SELECT id FROM messages WHERE session_id=? ORDER BY id DESC LIMIT -1 OFFSET ?",
                    (sid, self.max_history),
                ).fetchall()
                if excess:
                    self._conn.executemany(
                        "DELETE FROM messages WHERE id=?", [(row["id"],) for row in excess]
                    )
                self._conn.commit()
            except Exception:
                self._conn.rollback()
                raise
            return ChatMessage(
                role=role,
                content=content,
                timestamp=now,
                tool_name=tool_name,
                session_id=sid,
            )

    def get_recent_messages(
        self, limit: int = 20, session_id: str | None = None
    ) -> list[ChatMessage]:
        return self.get_messages(session_id, max(0, min(limit, self.max_history)))

    def set_fact(self, key: str, value: str, category: str = "general") -> None:
        key = _redact_sensitive_text(key.strip())
        value = _redact_sensitive_text(value.strip())
        category = _redact_sensitive_text(category.strip()) or "general"
        if not key or not value:
            raise ValueError("Fact key and value must not be empty")
        if len(key) > 128 or len(value) > 2_000 or len(category) > 64:
            raise ValueError("Fact key, value, or category exceeds the safe length limit")
        with self._lock:
            self._conn.execute(
                "INSERT INTO facts(key,value,category,updated_at) VALUES(?,?,?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value, category=excluded.category, updated_at=excluded.updated_at",
                (key, value, category, _now()),
            )
            self._conn.commit()

    def delete_fact(self, key: str) -> bool:
        with self._lock:
            cur = self._conn.execute("DELETE FROM facts WHERE key=?", (key.strip(),))
            self._conn.commit()
            return bool(cur.rowcount)

    def get_fact_records(self, query: str | None = None) -> list[MemoryFact]:
        with self._lock:
            if query:
                rows = self._conn.execute(
                    "SELECT * FROM facts WHERE key LIKE ? OR value LIKE ? OR category LIKE ? ORDER BY key",
                    tuple(f"%{query}%" for _ in range(3)),
                ).fetchall()
            else:
                rows = self._conn.execute("SELECT * FROM facts ORDER BY key").fetchall()
            return [MemoryFact(**dict(row)) for row in rows]

    def get_all_facts(self) -> dict[str, str]:
        return {fact.key: fact.value for fact in self.get_fact_records()}

    def clear_facts(self) -> None:
        self.replace_facts([])

    def replace_facts(self, facts: list[MemoryFact]) -> None:
        for fact in facts:
            if not fact.key.strip() or not fact.value.strip():
                raise ValueError("Fact key and value must not be empty")
            if len(fact.key) > 128 or len(fact.value) > 2_000 or len(fact.category) > 64:
                raise ValueError("Fact key, value, or category exceeds the safe length limit")
        now = _now()
        with self._lock:
            try:
                self._conn.execute("BEGIN IMMEDIATE")
                self._conn.execute("DELETE FROM facts")
                self._conn.executemany(
                    "INSERT INTO facts(key,value,category,updated_at) VALUES(?,?,?,?)",
                    [
                        (
                            _redact_sensitive_text(fact.key.strip()),
                            _redact_sensitive_text(fact.value.strip()),
                            _redact_sensitive_text(fact.category.strip()) or "general",
                            now,
                        )
                        for fact in facts
                    ],
                )
                self._conn.commit()
            except Exception:
                self._conn.rollback()
                raise

    def get_relevant_facts(self, query: str, limit: int = 12) -> list[MemoryFact]:
        facts = self.get_fact_records()
        terms = {
            word for word in re.findall(r"\w+", query.casefold(), flags=re.UNICODE) if len(word) > 2
        }
        scored = [
            (
                sum(
                    term in f"{fact.key} {fact.value} {fact.category}".casefold() for term in terms
                ),
                fact,
            )
            for fact in facts
        ]
        relevant = [fact for score, fact in scored if score > 0]
        if not terms:
            relevant = sorted(facts, key=lambda fact: fact.updated_at, reverse=True)[:3]
        return relevant[:limit]

    def clear_history(self, session_id: str | None = None) -> None:
        with self._lock:
            if session_id:
                self._conn.execute("DELETE FROM messages WHERE session_id=?", (session_id,))
            else:
                self._conn.execute("DELETE FROM messages")
                self._conn.execute("UPDATE sessions SET title='New Chat'")
            self._conn.commit()

    def _migrate_legacy_json(self) -> None:
        path = self.legacy_path
        if path == self.file_path or not path.exists():
            return
        with self._lock:
            marker = self._conn.execute("SELECT 1 FROM messages LIMIT 1").fetchone()
            if marker or self._conn.execute("SELECT 1 FROM facts LIMIT 1").fetchone():
                return
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                if not isinstance(data, dict):
                    raise ValueError("Legacy memory root must be an object")
                messages = data.get("messages", [])
                if not isinstance(messages, list):
                    raise ValueError("Legacy messages must be a list")
                sid = self.active_session_id
                self._conn.execute("BEGIN IMMEDIATE")
                for item in messages:
                    if not isinstance(item, dict):
                        continue
                    role, content = item.get("role"), item.get("content")
                    if role in ("user", "assistant", "system", "tool") and isinstance(content, str):
                        timestamp = item.get("timestamp", _now())
                        if not isinstance(timestamp, str):
                            raise ValueError("Legacy message timestamp must be text")
                        self._conn.execute(
                            "INSERT INTO messages(session_id,role,content,timestamp,tool_name) VALUES(?,?,?,?,?)",
                            (
                                sid,
                                role,
                                _redact_sensitive_text(content),
                                timestamp,
                                item.get("tool_name")
                                if isinstance(item.get("tool_name"), str)
                                else None,
                            ),
                        )
                facts = data.get("facts", {})
                if isinstance(facts, dict):
                    for key, value in facts.items():
                        if isinstance(value, str):
                            self._conn.execute(
                                "INSERT OR REPLACE INTO facts(key,value,category,updated_at) VALUES(?,?,?,?)",
                                (
                                    str(key)[:128],
                                    _redact_sensitive_text(value)[:2_000],
                                    "general",
                                    _now(),
                                ),
                            )
                first_user = next(
                    (
                        item.get("content", "")
                        for item in messages
                        if isinstance(item, dict) and item.get("role") == "user"
                    ),
                    "",
                )
                if isinstance(first_user, str) and first_user.strip():
                    title = " ".join(_redact_sensitive_text(first_user).split())[:48]
                    self._conn.execute(
                        "UPDATE sessions SET title=? WHERE id=? AND title='New Chat'", (title, sid)
                    )
                self._conn.commit()
                path.rename(path.with_suffix(".json.migrated"))
                logger.info("Migrated legacy JSON memory")
            except Exception as exc:
                self._conn.rollback()
                logger.error("Legacy memory migration failed (%s)", type(exc).__name__)

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def __enter__(self) -> "MemoryStore":
        return self

    def __exit__(self, *_: object) -> None:
        self.close()
