"""SQLite audit trail for all tool attempts, with bounded argument redaction."""

from __future__ import annotations

import csv
import json
import logging
import re
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

logger = logging.getLogger("nexus.security.audit")
_SECRET_KEY_RE = re.compile(r"(?i)(?:api.?key|token|password|secret|credential|authorization)")
_SECRET_VALUE_RE = re.compile(
    r"(?i)\b(?:password|passwd|secret|api[_-]?key|access[_-]?token|authorization)\b"
    r"\s*[:=]\s*\S+|\bBearer\s+\S+|\bAIza[0-9A-Za-z_-]{20,}\b|"
    r"\b(?:sk-|gsk_|sk-or-v1-)[A-Za-z0-9_-]{16,}\b"
)
_TOKEN_ONLY_RE = re.compile(r"^[A-Za-z0-9._~+/=-]{32,}$")
MAX_ARGUMENT_TEXT = 12_000


def sanitize_arguments(value: Any, *, depth: int = 0) -> Any:
    """Create a JSON-safe, bounded copy that masks secret-like values."""
    if depth > 6:
        return "[nested value omitted]"
    if isinstance(value, dict):
        result: dict[str, Any] = {}
        for key, item in list(value.items())[:100]:
            safe_key = str(key)[:100]
            result[safe_key] = (
                "[REDACTED]"
                if _SECRET_KEY_RE.search(safe_key)
                else sanitize_arguments(item, depth=depth + 1)
            )
        return result
    if isinstance(value, (list, tuple, set)):
        return [sanitize_arguments(item, depth=depth + 1) for item in list(value)[:100]]
    if isinstance(value, bytes):
        return f"[binary data omitted: {len(value)} bytes]"
    if isinstance(value, str):
        if _TOKEN_ONLY_RE.fullmatch(value):
            return "[REDACTED_POSSIBLE_SECRET]"
        text = _SECRET_VALUE_RE.sub("[REDACTED]", value[:MAX_ARGUMENT_TEXT])
        return text + "…[truncated]" if len(value) > MAX_ARGUMENT_TEXT else text
    if value is None or isinstance(value, (bool, int, float)):
        return value
    return f"[{type(value).__name__} omitted]"


class AuditLog:
    """Append-only-by-API tool audit table; UI readers never mutate audit records."""

    def __init__(self, database_path: Path) -> None:
        self.database_path = Path(database_path)
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._connection = sqlite3.connect(self.database_path, check_same_thread=False, timeout=10)
        self._connection.row_factory = sqlite3.Row
        self._connection.execute("PRAGMA journal_mode=WAL")
        self._connection.execute("""
            CREATE TABLE IF NOT EXISTS tool_audit (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp TEXT NOT NULL,
                session_id TEXT NOT NULL,
                tool_name TEXT NOT NULL,
                sanitized_arguments TEXT NOT NULL,
                decision TEXT NOT NULL CHECK (decision IN ('allowed', 'denied')),
                outcome TEXT NOT NULL CHECK (outcome IN ('success', 'failure')),
                duration_ms INTEGER NOT NULL
            )
        """)
        self._connection.execute(
            "CREATE INDEX IF NOT EXISTS idx_tool_audit_timestamp ON tool_audit(timestamp DESC)"
        )
        self._connection.commit()

    def record(
        self,
        *,
        session_id: str | None,
        tool_name: str,
        arguments: Any,
        decision: str,
        success: bool,
        duration_ms: int,
    ) -> None:
        if decision not in {"allowed", "denied"}:
            decision = "denied"
        try:
            safe_args = json.dumps(
                sanitize_arguments(arguments), ensure_ascii=False, separators=(",", ":")
            )
            if len(safe_args) > MAX_ARGUMENT_TEXT:
                safe_args = json.dumps(
                    {"_truncated": True, "preview": safe_args[: MAX_ARGUMENT_TEXT - 64]},
                    ensure_ascii=False,
                    separators=(",", ":"),
                )
            with self._lock:
                self._connection.execute(
                    "INSERT INTO tool_audit(timestamp,session_id,tool_name,sanitized_arguments,decision,outcome,duration_ms) VALUES (?,?,?,?,?,?,?)",
                    (
                        datetime.now(timezone.utc).isoformat(),
                        (session_id or "")[:256],
                        str(tool_name)[:128],
                        safe_args,
                        decision,
                        "success" if success else "failure",
                        max(0, int(duration_ms)),
                    ),
                )
                self._connection.commit()
        except Exception as exc:
            # Auditing must never prevent a permission decision or tool from completing.
            logger.error("Could not persist tool audit event (%s)", type(exc).__name__)

    def search(
        self,
        query: str = "",
        *,
        decision: str = "all",
        tool_name: str = "",
        limit: int = 500,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        values: list[Any] = []
        normalized_decision = decision.casefold()
        if normalized_decision in {"allowed", "denied"}:
            clauses.append("decision = ?")
            values.append(normalized_decision)
        if tool_name.strip():
            clauses.append("tool_name = ?")
            values.append(tool_name.strip()[:128])
        if query.strip():
            pattern = f"%{query.strip()[:200]}%"
            clauses.append(
                "(session_id LIKE ? OR tool_name LIKE ? OR sanitized_arguments LIKE ? OR decision LIKE ? OR outcome LIKE ?)"
            )
            values.extend([pattern] * 5)
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        with self._lock:
            rows = self._connection.execute(
                f"SELECT * FROM tool_audit{where} ORDER BY id DESC LIMIT ?",
                (*values, max(1, min(int(limit), 5000))),
            ).fetchall()
        result: list[dict[str, Any]] = []
        for row in rows:
            item = dict(row)
            try:
                item["sanitized_arguments"] = json.loads(item["sanitized_arguments"])
            except (TypeError, json.JSONDecodeError):
                item["sanitized_arguments"] = "[unavailable]"
            result.append(item)
        return result

    @staticmethod
    def _csv_safe(value: Any) -> str:
        text = str(value)
        if text.lstrip().startswith(("=", "+", "-", "@")):
            return "'" + text
        return text

    def export_csv(self, destination: Path, records: list[dict[str, Any]] | None = None) -> None:
        rows = records if records is not None else self.search(limit=5000)
        columns = (
            "timestamp",
            "session_id",
            "tool_name",
            "sanitized_arguments",
            "decision",
            "outcome",
            "duration_ms",
        )
        with Path(destination).open("w", newline="", encoding="utf-8-sig") as stream:
            writer = csv.DictWriter(stream, fieldnames=columns)
            writer.writeheader()
            for row in rows:
                writer.writerow(
                    {
                        column: self._csv_safe(
                            json.dumps(row[column], ensure_ascii=False)
                            if column == "sanitized_arguments" and not isinstance(row[column], str)
                            else row.get(column, "")
                        )
                        for column in columns
                    }
                )

    def close(self) -> None:
        with self._lock:
            self._connection.close()
