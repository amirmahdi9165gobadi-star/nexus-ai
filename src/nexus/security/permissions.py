"""Permission policies and confirmation checks for tool execution."""

from enum import Enum
from typing import Awaitable, Callable


class PermissionLevel(str, Enum):
    """Risk level associated with a tool action."""

    SAFE = "safe"
    CONFIRM = "confirm"
    BLOCKED = "blocked"


ConfirmationCallback = Callable[[str, dict], Awaitable[bool]]


class PermissionManager:
    """Evaluates whether a tool call is allowed, needs confirmation, or is blocked."""

    def __init__(
        self,
        default_require_confirmation: bool = True,
        confirm_callback: ConfirmationCallback | None = None,
    ) -> None:
        self.default_require_confirmation = default_require_confirmation
        self.confirm_callback = confirm_callback
        self._policies: dict[str, PermissionLevel] = {}

    def set_policy(self, tool_name: str, level: PermissionLevel) -> None:
        self._policies[tool_name] = level

    def get_policy(self, tool_name: str, requires_confirmation: bool = False) -> PermissionLevel:
        if tool_name in self._policies:
            return self._policies[tool_name]
        if requires_confirmation and self.default_require_confirmation:
            return PermissionLevel.CONFIRM
        return PermissionLevel.SAFE

    async def authorize(
        self,
        tool_name: str,
        args: dict,
        requires_confirmation: bool = False,
    ) -> bool:
        """Return True if the tool call is authorized to execute."""
        level = self.get_policy(tool_name, requires_confirmation)
        if level == PermissionLevel.BLOCKED:
            return False
        if level == PermissionLevel.SAFE:
            return True
        if self.confirm_callback is None:
            return False
        return await self.confirm_callback(tool_name, args)
