"""In-memory bounded clipboard history, excluding obviously sensitive/non-text values."""

from __future__ import annotations

import re
import threading
from collections import deque
from datetime import datetime, timezone
from typing import Any

from nexus.tools.base import BaseTool, ToolResult

SENSITIVE_RE = re.compile(
    r"(?i)(?:\b(?:password|passwd|secret|api[_-]?key|access[_-]?token|authorization)\b\s*[:=]"
    r"|\bBearer\s+[A-Za-z0-9._~+/=-]{12,}|\bAIza[0-9A-Za-z_-]{20,}\b"
    r"|\b(?:sk-|gsk_|sk-or-v1-)[A-Za-z0-9_-]{16,})"
)
TOKEN_ONLY_RE = re.compile(r"^[A-Za-z0-9._~+/=-]{32,}$")


class ClipboardHistory:
    """Thread-safe ring buffer; intentionally not persisted to disk."""

    def __init__(self, max_items: int = 20, max_chars: int = 10_000) -> None:
        self.max_items = max(1, min(max_items, 20))
        self.max_chars = max(1, min(max_chars, 10_000))
        self._items: deque[dict[str, str]] = deque(maxlen=self.max_items)
        self._lock = threading.RLock()

    def add_text(self, text: str) -> bool:
        if not isinstance(text, str):
            return False
        value = text.strip()
        if (
            not value
            or len(value) > self.max_chars
            or "\x00" in value
            or SENSITIVE_RE.search(value)
            or TOKEN_ONLY_RE.fullmatch(value)
            or sum(ord(char) < 9 or 13 < ord(char) < 32 for char in value) > len(value) * 0.02
        ):
            return False
        with self._lock:
            if self._items and self._items[-1]["text"] == value:
                return False
            self._items.append({"text": value, "timestamp": datetime.now(timezone.utc).isoformat()})
        return True

    def list_items(self) -> list[dict[str, str]]:
        with self._lock:
            return list(reversed(self._items))

    def clear(self) -> None:
        with self._lock:
            self._items.clear()


class GetClipboardHistoryTool(BaseTool):
    name = "get_clipboard_history"
    description = "Retrieve recent non-sensitive copied text from this temporary in-memory history."
    requires_confirmation = True
    parameters_schema = {
        "type": "object",
        "properties": {"limit": {"type": "integer", "minimum": 1, "maximum": 20}},
    }

    def __init__(self, history: ClipboardHistory | None = None) -> None:
        self.history = history or ClipboardHistory()

    async def execute(self, limit: int = 10, **kwargs: Any) -> ToolResult:
        items = self.history.list_items()[: max(1, min(int(limit), 20))]
        return ToolResult(
            success=True,
            output="\n\n".join(f"[{item['timestamp']}] {item['text']}" for item in items)
            or "Clipboard history is empty.",
            data={"items": items},
        )
