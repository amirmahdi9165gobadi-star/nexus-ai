"""Carefully constrained application launcher (never invokes a shell)."""

from __future__ import annotations
import asyncio
import logging
import os
import re
import shutil
import subprocess
from typing import Any
from nexus.tools.base import BaseTool, ToolResult

logger = logging.getLogger("nexus.tools.apps")

COMMON_WINDOWS_APPS: dict[str, str] = {
    "notepad": "notepad.exe",
    "calculator": "calc.exe",
    "calc": "calc.exe",
    "paint": "mspaint.exe",
    "explorer": "explorer.exe",
    "cmd": "cmd.exe",
    "terminal": "wt.exe",
    "powershell": "powershell.exe",
    "taskmgr": "taskmgr.exe",
    "settings": "ms-settings:",
    "chrome": "chrome.exe",
    "edge": "msedge.exe",
    "vscode": "code.exe",
}


class LaunchAppTool(BaseTool):
    name = "launch_app"
    description = "Launch an installed Windows application by its known name (e.g. notepad, calculator, Chrome)."
    requires_confirmation = True
    parameters_schema = {
        "type": "object",
        "properties": {
            "app_name": {
                "type": "string",
                "description": "An application name, not a command line or arguments.",
            }
        },
        "required": ["app_name"],
    }

    async def execute(self, app_name: str, **kwargs: Any) -> ToolResult:
        cleaned = app_name.strip().lower()
        if (
            not cleaned
            or len(cleaned) > 100
            or not re.fullmatch(r"[a-z0-9 _.-]+", cleaned)
            or any(token in cleaned for token in ("..", "--", " -", ".bat", ".cmd"))
        ):
            return ToolResult(
                success=False,
                output="Application name is invalid; command-line arguments and script files are not accepted.",
            )
        target = COMMON_WINDOWS_APPS.get(cleaned)
        if not target:
            # Permit a single executable basename found by PATH lookup, never a supplied path or arguments.
            if "/" in cleaned or "\\" in cleaned:
                return ToolResult(
                    success=False,
                    output="Only installed executable names are accepted, not filesystem paths.",
                )
            candidate = cleaned if "." in cleaned.rsplit(" ", 1)[-1] else f"{cleaned}.exe"
            target = shutil.which(candidate)
            if not target:
                return ToolResult(
                    success=False,
                    output=f"Application '{cleaned}' is not in the supported app list or PATH.",
                )
        try:
            if target.startswith("ms-"):
                if not hasattr(os, "startfile"):
                    return ToolResult(
                        success=False,
                        output="Windows system settings are available only on Windows.",
                    )
                await asyncio.wait_for(asyncio.to_thread(os.startfile, target), timeout=8)
            else:
                resolved = shutil.which(target)
                if not resolved:
                    return ToolResult(
                        success=False,
                        output=f"Application '{target}' could not be found on PATH.",
                    )
                subprocess.Popen([resolved], shell=False, close_fds=True, start_new_session=False)
            return ToolResult(success=True, output=f"Application '{cleaned}' launched.")
        except (
            OSError,
            PermissionError,
            subprocess.SubprocessError,
            asyncio.TimeoutError,
        ) as exc:
            logger.warning("Application launch failed for %r (%s)", cleaned, type(exc).__name__)
            return ToolResult(success=False, output=f"Could not launch '{cleaned}': {exc}")
