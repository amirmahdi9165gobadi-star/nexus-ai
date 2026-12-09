"""Central registry for discovering and executing tools."""

from typing import Any

from nexus.security.permissions import PermissionManager
from nexus.tools.apps import LaunchAppTool
from nexus.tools.base import BaseTool, ToolResult
from nexus.tools.screen import CaptureScreenTool
from nexus.tools.windows import FocusWindowTool, ListWindowsTool


class ToolRegistry:
    """Stores registered tools and enforces permission checks on execution."""

    def __init__(self, permissions: PermissionManager | None = None) -> None:
        self._tools: dict[str, BaseTool] = {}
        self.permissions = permissions or PermissionManager(default_require_confirmation=False)

    def register(self, tool: BaseTool) -> None:
        if not tool.name:
            raise ValueError("Tool must define a non-empty name.")
        self._tools[tool.name] = tool

    def get(self, name: str) -> BaseTool | None:
        return self._tools.get(name)

    def list_tools(self) -> list[BaseTool]:
        return list(self._tools.values())

    def get_schemas(self) -> list[dict[str, Any]]:
        return [tool.to_schema() for tool in self._tools.values()]

    async def execute(self, name: str, **kwargs: Any) -> ToolResult:
        tool = self.get(name)
        if tool is None:
            return ToolResult(success=False, error=f"Unknown tool: {name}")

        allowed = await self.permissions.authorize(
            tool.name,
            kwargs,
            requires_confirmation=tool.requires_confirmation,
        )
        if not allowed:
            return ToolResult(
                success=False,
                error=f"Execution of '{name}' was denied by permission policy.",
            )

        return await tool.execute(**kwargs)


def create_default_registry(permissions: PermissionManager | None = None) -> ToolRegistry:
    """Create a ToolRegistry pre-populated with built-in Windows tools."""
    registry = ToolRegistry(permissions=permissions)
    registry.register(LaunchAppTool())
    registry.register(ListWindowsTool())
    registry.register(FocusWindowTool())
    registry.register(CaptureScreenTool())
    return registry
