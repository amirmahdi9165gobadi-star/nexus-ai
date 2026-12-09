"""Window management tools using pygetwindow."""

from typing import Any

import pygetwindow as gw

from nexus.tools.base import BaseTool, ToolResult


class ListWindowsTool(BaseTool):
    """Lists titles of currently open desktop windows."""

    name = "list_windows"
    description = "List titles of visible desktop windows."
    requires_confirmation = False
    parameters_schema = {"type": "object", "properties": {}}

    async def execute(self, **kwargs: Any) -> ToolResult:
        titles = [w.title for w in gw.getAllWindows() if w.title.strip()]
        return ToolResult(
            success=True,
            output="\n".join(titles) if titles else "No open windows found.",
            data={"windows": titles},
        )


class FocusWindowTool(BaseTool):
    """Brings a window matching the given title to the foreground."""

    name = "focus_window"
    description = "Focus an open window by matching its title."
    requires_confirmation = False
    parameters_schema = {
        "type": "object",
        "properties": {
            "title": {
                "type": "string",
                "description": "Partial or full title of the window to focus.",
            }
        },
        "required": ["title"],
    }

    async def execute(self, title: str = "", **kwargs: Any) -> ToolResult:
        matches = gw.getWindowsWithTitle(title)
        if not matches:
            return ToolResult(success=False, error=f"No window found matching '{title}'.")
        win = matches[0]
        try:
            if win.isMinimized:
                win.restore()
            win.activate()
            return ToolResult(success=True, output=f"Focused window: {win.title}")
        except Exception as exc:
            return ToolResult(success=False, error=f"Could not focus window: {exc}")
