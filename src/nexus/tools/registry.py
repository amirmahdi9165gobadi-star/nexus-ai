from __future__ import annotations

import asyncio
import logging
from typing import Any
from nexus.security.permissions import PermissionManager
from nexus.tools.apps import LaunchAppTool
from nexus.tools.base import BaseTool, ToolResult
from nexus.tools.context import GetActiveWindowTextTool
from nexus.tools.screen import CaptureScreenTool
from nexus.tools.windows import CloseWindowTool, FocusWindowTool, ListWindowsTool
from nexus.tools.desktop import (
    GetClipboardTool,
    GetSystemInfoTool,
    OpenUrlTool,
    SetClipboardTool,
)
from nexus.tools.facts import ForgetFactTool, RecallFactsTool, RememberFactTool
from nexus.memory.store import MemoryStore

logger = logging.getLogger("nexus.tools.registry")


class ToolRegistry:
    def __init__(
        self,
        permission_manager: PermissionManager,
        memory: MemoryStore | None = None,
        clipboard: Any | None = None,
    ) -> None:
        self.permission_manager = permission_manager
        self.memory = memory
        self.clipboard = clipboard
        self._tools: dict[str, BaseTool] = {}
        self._register_defaults()

    def _register_defaults(self) -> None:
        default_tools: list[BaseTool] = [
            LaunchAppTool(),
            ListWindowsTool(),
            FocusWindowTool(),
            CloseWindowTool(),
            GetActiveWindowTextTool(),
            CaptureScreenTool(),
            GetClipboardTool(self.clipboard),
            SetClipboardTool(self.clipboard),
            GetSystemInfoTool(),
            OpenUrlTool(),
        ]
        if self.memory is not None:
            default_tools.extend(
                [
                    RememberFactTool(self.memory),
                    ForgetFactTool(self.memory),
                    RecallFactsTool(self.memory),
                ]
            )
        for tool in default_tools:
            self.register(tool)

    def register(self, tool: BaseTool) -> None:
        if not tool.name:
            raise ValueError("ابزار باید دارای نام معتبر باشد.")
        self._tools[tool.name] = tool

    def get(self, name: str) -> BaseTool | None:
        return self._tools.get(name)

    def list_tools(self) -> list[BaseTool]:
        return list(self._tools.values())

    def get_gemini_declarations(self) -> list[dict[str, Any]]:
        return [tool.to_gemini_declaration() for tool in self._tools.values()]

    async def execute_tool(
        self,
        name: str,
        arguments: dict[str, Any] | None = None,
        *,
        session_id: str | None = None,
    ) -> ToolResult:
        tool = self.get(name)
        if tool is None:
            return ToolResult(success=False, output=f"ابزاری با نام '{name}' یافت نشد.")

        args = dict(arguments or {})
        allowed = await self.permission_manager.authorize(
            tool_name=tool.name,
            description=tool.description,
            arguments=args,
        )
        if not allowed:
            return ToolResult(
                success=False,
                output=f"اجرای ابزار '{tool.name}' توسط کاربر یا سیاست امنیتی رد شد.",
            )

        if name == "capture_screen":
            args["_session_id"] = session_id or "default"
        logger.info("Executing tool '%s'", name)
        try:
            return await asyncio.wait_for(tool.execute(**args), timeout=30.0)
        except asyncio.TimeoutError:
            logger.warning("Tool '%s' exceeded its execution timeout", name)
            return ToolResult(
                success=False, output=f"Tool '{name}' exceeded the 30-second timeout."
            )
        except (TypeError, ValueError) as exc:
            logger.warning("Invalid arguments for tool '%s' (%s)", name, type(exc).__name__)
            return ToolResult(success=False, output=f"Invalid arguments for tool '{name}'.")
        except Exception as exc:
            logger.warning("Tool '%s' failed (%s)", name, type(exc).__name__)
            return ToolResult(
                success=False,
                output=f"Tool '{name}' failed safely: {type(exc).__name__}.",
            )


def create_default_registry(
    permission_manager: PermissionManager,
    memory: MemoryStore | None = None,
    clipboard: Any | None = None,
) -> ToolRegistry:
    return ToolRegistry(permission_manager, memory, clipboard)
