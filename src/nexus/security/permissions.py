from __future__ import annotations

import json
import logging
import os
import threading
from enum import Enum
from pathlib import Path
from typing import Awaitable, Callable
from pydantic import BaseModel, Field

logger = logging.getLogger("nexus.security.permissions")
POWER_ACTION_TOOLS = {"lock_screen", "sleep", "restart", "shutdown"}
ALWAYS_CONFIRM_TOOLS = POWER_ACTION_TOOLS | {
    "capture_screen",
    "get_active_window_text",
    "interact_with_window",
    "launch_app",
    "close_window",
    "get_clipboard",
    "set_clipboard",
    "get_clipboard_history",
    "open_url",
    "remember_fact",
    "forget_fact",
    "recall_facts",
    "list_files",
    "search_files",
    "organize_folder_by_extension",
    "create_zip",
}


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
        "get_active_window_text": PermissionPolicy.ASK,
        "interact_with_window": PermissionPolicy.ASK,
        "launch_app": PermissionPolicy.ASK,
        "close_window": PermissionPolicy.ASK,
        "focus_window": PermissionPolicy.ALLOW,
        "list_windows": PermissionPolicy.ALLOW,
        "get_clipboard": PermissionPolicy.ASK,
        "set_clipboard": PermissionPolicy.ASK,
        "get_system_info": PermissionPolicy.ALLOW,
        "open_url": PermissionPolicy.ASK,
        "remember_fact": PermissionPolicy.ASK,
        "forget_fact": PermissionPolicy.ASK,
        "recall_facts": PermissionPolicy.ASK,
        "list_files": PermissionPolicy.ASK,
        "search_files": PermissionPolicy.ASK,
        "organize_folder_by_extension": PermissionPolicy.ASK,
        "create_zip": PermissionPolicy.ASK,
        "get_volume": PermissionPolicy.ASK,
        "set_volume": PermissionPolicy.ASK,
        "toggle_mute": PermissionPolicy.ASK,
        "play_pause": PermissionPolicy.ASK,
        "next_track": PermissionPolicy.ASK,
        "prev_track": PermissionPolicy.ASK,
        "lock_screen": PermissionPolicy.ASK,
        "sleep": PermissionPolicy.ASK,
        "restart": PermissionPolicy.ASK,
        "shutdown": PermissionPolicy.ASK,
        "get_clipboard_history": PermissionPolicy.ASK,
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
            try:
                self._save()
            except OSError:
                logger.warning("Permission defaults are active but could not be persisted")
            return
        try:
            raw = json.loads(self.storage_path.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                raise ValueError("Permission policy root must be an object")
            loaded = dict(self.DEFAULT_POLICIES)
            for tool, policy_str in raw.items():
                if not isinstance(tool, str):
                    raise ValueError("Permission tool names must be text")
                policy = PermissionPolicy(policy_str)
                loaded[tool] = (
                    PermissionPolicy.ASK
                    if tool in ALWAYS_CONFIRM_TOOLS and policy == PermissionPolicy.ALLOW
                    else policy
                )
            self._policies = loaded
        except Exception as exc:
            self._policies = dict(self.DEFAULT_POLICIES)
            logger.error(
                "Permission policy load failed (%s); using safe defaults", type(exc).__name__
            )

    def _save(self) -> None:
        temp_file = self.storage_path.with_suffix(".tmp")
        try:
            self.storage_path.parent.mkdir(parents=True, exist_ok=True)
            data = {key: policy.value for key, policy in self._policies.items()}
            with temp_file.open("w", encoding="utf-8") as stream:
                json.dump(data, stream, indent=2, ensure_ascii=False)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temp_file, self.storage_path)
        except Exception as exc:
            try:
                temp_file.unlink(missing_ok=True)
            except OSError:
                pass
            logger.error("Permission policy persistence failed (%s)", type(exc).__name__)
            raise OSError("Permission policy could not be saved.") from exc

    @property
    def policies(self) -> dict[str, PermissionPolicy]:
        with self._lock:
            return dict(self._policies)

    def get_policy(self, tool_name: str) -> PermissionPolicy:
        with self._lock:
            return self._policies.get(tool_name, PermissionPolicy.ASK)

    def set_policy(self, tool_name: str, policy: PermissionPolicy) -> None:
        normalized = PermissionPolicy(policy)
        if tool_name in ALWAYS_CONFIRM_TOOLS and normalized == PermissionPolicy.ALLOW:
            raise ValueError("This tool must require explicit confirmation each time")
        with self._lock:
            previous = self._policies.get(tool_name)
            self._policies[tool_name] = normalized
            try:
                self._save()
            except OSError:
                if previous is None:
                    self._policies.pop(tool_name, None)
                else:
                    self._policies[tool_name] = previous
                raise
        logger.info("Policy updated for tool '%s' to '%s'.", tool_name, normalized.value)

    async def authorize(
        self,
        tool_name: str,
        description: str,
        arguments: dict | None = None,
    ) -> bool:
        policy = self.get_policy(tool_name)
        if tool_name in ALWAYS_CONFIRM_TOOLS and policy != PermissionPolicy.DENY:
            policy = PermissionPolicy.ASK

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
