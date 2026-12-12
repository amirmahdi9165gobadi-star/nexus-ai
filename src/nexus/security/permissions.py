from __future__ import annotations

import json
import logging
import threading
from enum import Enum
from pathlib import Path
from typing import Awaitable, Callable
from pydantic import BaseModel, Field

logger = logging.getLogger("nexus.security.permissions")


class PermissionPolicy(str, Enum):
    ALLOW = "allow"
    ASK = "ask"
    DENY = "deny"


class PermissionRequest(BaseModel):
    tool_name: str
    description: str
    arguments: dict = Field(default_factory=dict)


ConfirmationCallback = Callable[[PermissionRequest], Awaitable[bool]]


class PermissionManager:
    DEFAULT_POLICIES: dict[str, PermissionPolicy] = {
        "capture_screen": PermissionPolicy.ASK,
        "get_active_window_text": PermissionPolicy.ALLOW,
        "launch_app": PermissionPolicy.ASK,
        "close_window": PermissionPolicy.ASK,
        "focus_window": PermissionPolicy.ALLOW,
        "list_windows": PermissionPolicy.ALLOW,
        "get_clipboard": PermissionPolicy.ASK,
        "set_clipboard": PermissionPolicy.ASK,
        "get_system_info": PermissionPolicy.ALLOW,
        "open_url": PermissionPolicy.ASK,
        "remember_fact": PermissionPolicy.ALLOW,
        "forget_fact": PermissionPolicy.ALLOW,
        "recall_facts": PermissionPolicy.ALLOW,
    }

    def __init__(
        self,
        storage_path: Path,
        confirmation_callback: ConfirmationCallback | None = None,
    ) -> None:
        self.storage_path = storage_path
        self.confirmation_callback = confirmation_callback
        self._lock = threading.RLock()
        self._policies: dict[str, PermissionPolicy] = dict(self.DEFAULT_POLICIES)
        self._load()

    def _load(self) -> None:
        if not self.storage_path.exists():
            self._save()
            return
        try:
            raw = json.loads(self.storage_path.read_text(encoding="utf-8"))
            for tool, policy_str in raw.items():
                self._policies[tool] = PermissionPolicy(policy_str)
        except Exception as exc:
            logger.error("خطا در بارگذاری فایل مجوزها، بازگشت به پیش‌فرض: %s", exc)

    def _save(self) -> None:
        try:
            self.storage_path.parent.mkdir(parents=True, exist_ok=True)
            data = {k: v.value for k, v in self._policies.items()}
            temp_file = self.storage_path.with_suffix(".tmp")
            temp_file.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
            temp_file.replace(self.storage_path)
        except Exception as exc:
            logger.error("خطا در ذخیره فایل مجوزها: %s", exc)

    @property
    def policies(self) -> dict[str, PermissionPolicy]:
        with self._lock:
            return dict(self._policies)

    def get_policy(self, tool_name: str) -> PermissionPolicy:
        with self._lock:
            return self._policies.get(tool_name, PermissionPolicy.ASK)

    def set_policy(self, tool_name: str, policy: PermissionPolicy) -> None:
        with self._lock:
            self._policies[tool_name] = PermissionPolicy(policy)
            self._save()
        logger.info("Policy updated for tool '%s' to '%s'.", tool_name, policy.value)

    async def authorize(
        self,
        tool_name: str,
        description: str,
        arguments: dict | None = None,
    ) -> bool:
        policy = self.get_policy(tool_name)

        if policy == PermissionPolicy.ALLOW:
            return True

        if policy == PermissionPolicy.DENY:
            logger.warning("اجرای ابزار '%s' طبق سیاست امنیتی مسدود شد.", tool_name)
            return False

        if self.confirmation_callback is None:
            logger.warning(
                "ابزار '%s' نیاز به تایید دارد اما callback رابط کاربری متصل نیست.",
                tool_name,
            )
            return False

        req = PermissionRequest(
            tool_name=tool_name,
            description=description,
            arguments=arguments or {},
        )
        try:
            approved = await self.confirmation_callback(req)
        except Exception as exc:
            logger.warning(
                "Permission confirmation failed for '%s' (%s)",
                tool_name,
                type(exc).__name__,
            )
            return False
        logger.info("Permission decision for tool '%s': %s", tool_name, approved)
        return bool(approved)
