from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal
from pydantic import BaseModel, Field

logger = logging.getLogger("nexus.memory.store")


class ChatMessage(BaseModel):
    role: Literal["user", "assistant", "system", "tool"]
    content: str
    timestamp: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    tool_name: str | None = None


class MemoryStore:
    def __init__(self, file_path: Path, max_history: int = 50) -> None:
        self.file_path = file_path
        self.max_history = max_history
        self._messages: list[ChatMessage] = []
        self._facts: dict[str, str] = {}
        self._load()

    def _load(self) -> None:
        if not self.file_path.exists():
            return
        try:
            data = json.loads(self.file_path.read_text(encoding="utf-8"))
            self._messages = [ChatMessage(**m) for m in data.get("messages", [])]
            self._facts = dict(data.get("facts", {}))
        except Exception as exc:
            logger.error("خطا در خواندن حافظه محلی (ایجاد نسخه پشتیبان): %s", exc)
            backup = self.file_path.with_suffix(".corrupted.bak")
            self.file_path.replace(backup)

    def _save(self) -> None:
        try:
            self.file_path.parent.mkdir(parents=True, exist_ok=True)
            payload = {
                "messages": [m.model_dump() for m in self._messages[-self.max_history :]],
                "facts": self._facts,
            }
            temp_path = self.file_path.with_suffix(".tmp")
            temp_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
            temp_path.replace(self.file_path)
        except Exception as exc:
            logger.error("خطا در ذخیره‌سازی حافظه: %s", exc)

    def add_message(self, role: Literal["user", "assistant", "system", "tool"], content: str, tool_name: str | None = None) -> ChatMessage:
        msg = ChatMessage(role=role, content=content, tool_name=tool_name)
        self._messages.append(msg)
        if len(self._messages) > self.max_history:
            self._messages = self._messages[-self.max_history :]
        self._save()
        return msg

    def get_recent_messages(self, limit: int = 20) -> list[ChatMessage]:
        return self._messages[-limit:]

    def set_fact(self, key: str, value: str) -> None:
        self._facts[key.strip()] = value.strip()
        self._save()

    def get_all_facts(self) -> dict[str, str]:
        return dict(self._facts)

    def clear_history(self) -> None:
        self._messages.clear()
        self._save()
