"""Window-management tools with bounded blocking Windows API work."""

from __future__ import annotations
import asyncio
import logging
from typing import Any

try:
    import pygetwindow as gw
except (ImportError, NotImplementedError):  # PyGetWindow has no non-Windows backend.
    gw = None  # type: ignore[assignment]
from nexus.tools.base import BaseTool, ToolResult

logger = logging.getLogger("nexus.tools.windows")


async def _windows() -> list[Any]:
    if gw is None:
        raise OSError("Window management is supported only on Windows")
    return await asyncio.wait_for(asyncio.to_thread(gw.getAllWindows), timeout=8.0)


class ListWindowsTool(BaseTool):
    name = "list_windows"
    description = (
        "List visible desktop window titles. Elevated windows may be hidden by Windows security."
    )
    requires_confirmation = False
    parameters_schema = {"type": "object", "properties": {}}

    async def execute(self, **kwargs: Any) -> ToolResult:
        try:
            titles = list(
                dict.fromkeys(
                    w.title.strip() for w in await _windows() if w.title and w.title.strip()
                )
            )
            return ToolResult(
                success=True,
                output="No visible windows found."
                if not titles
                else "Open windows:\n" + "\n".join(f"- {title}" for title in titles),
                data={"windows": titles},
            )
        except (OSError, PermissionError, asyncio.TimeoutError, RuntimeError) as exc:
            logger.warning("Could not enumerate windows (%s)", type(exc).__name__)
            return ToolResult(success=False, output=f"Unable to read window list: {exc}")


class FocusWindowTool(BaseTool):
    name = "focus_window"
    description = "Bring a visible desktop window to the foreground by part of its title."
    requires_confirmation = False
    parameters_schema = {
        "type": "object",
        "properties": {"title_query": {"type": "string"}},
        "required": ["title_query"],
    }

    async def execute(self, title_query: str, **kwargs: Any) -> ToolResult:
        query = title_query.strip().casefold()
        if not query:
            return ToolResult(success=False, output="Window title query cannot be empty.")
        try:
            matches = [w for w in await _windows() if w.title and query in w.title.casefold()]
            if not matches:
                return ToolResult(
                    success=False, output=f"No visible window matches '{title_query}'."
                )
            win = matches[0]
            await asyncio.wait_for(asyncio.to_thread(self._activate, win), timeout=8.0)
            return ToolResult(success=True, output=f"Window '{win.title}' activated.")
        except (OSError, PermissionError, asyncio.TimeoutError, RuntimeError) as exc:
            logger.warning("Window activation failed (%s)", type(exc).__name__)
            return ToolResult(
                success=False,
                output=f"Could not activate the window; it may be elevated or unavailable: {exc}",
            )

    @staticmethod
    def _activate(win: Any) -> None:
        if win.isMinimized:
            win.restore()
        win.activate()


class CloseWindowTool(BaseTool):
    name = "close_window"
    description = "Request closure of a visible desktop window by part of its title."
    requires_confirmation = True
    parameters_schema = {
        "type": "object",
        "properties": {"title_query": {"type": "string"}},
        "required": ["title_query"],
    }

    async def execute(self, title_query: str, **kwargs: Any) -> ToolResult:
        query = title_query.strip().casefold()
        if not query:
            return ToolResult(success=False, output="Window title query cannot be empty.")
        try:
            matches = [w for w in await _windows() if w.title and query in w.title.casefold()]
            if not matches:
                return ToolResult(
                    success=False, output=f"No visible window matches '{title_query}'."
                )
            win = matches[0]
            await asyncio.wait_for(asyncio.to_thread(win.close), timeout=8.0)
            return ToolResult(success=True, output=f"Close request sent to '{win.title}'.")
        except (OSError, PermissionError, asyncio.TimeoutError, RuntimeError) as exc:
            logger.warning("Window close failed (%s)", type(exc).__name__)
            return ToolResult(
                success=False,
                output=f"Could not close the window; it may be elevated or unavailable: {exc}",
            )
