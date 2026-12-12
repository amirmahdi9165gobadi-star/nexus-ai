"""Launch a small, explicit set of Windows applications without a command shell."""

from __future__ import annotations

import asyncio
import logging
import os
import subprocess
from pathlib import Path
from typing import Any

from nexus.tools.base import BaseTool, ToolResult

logger = logging.getLogger("nexus.tools.apps")

APP_ALIASES: dict[str, str] = {
    "notepad": "notepad.exe",
    "calculator": "calc.exe",
    "calc": "calc.exe",
    "paint": "mspaint.exe",
    "explorer": "explorer.exe",
    "taskmgr": "Taskmgr.exe",
    "settings": "ms-settings:",
    "chrome": "chrome.exe",
    "edge": "msedge.exe",
    "vscode": "Code.exe",
}


class LaunchAppTool(BaseTool):
    name = "launch_app"
    description = (
        "Launch an approved installed Windows app by its name; shell commands, arguments, "
        "and arbitrary executable paths are not accepted."
    )
    requires_confirmation = True
    parameters_schema = {
        "type": "object",
        "properties": {
            "app_name": {
                "type": "string",
                "minLength": 1,
                "maxLength": 32,
                "enum": sorted(APP_ALIASES),
                "description": "An approved application name, not a command line or path.",
            }
        },
        "required": ["app_name"],
    }

    @staticmethod
    def _candidate_paths(executable: str) -> list[Path]:
        windows = Path(os.environ.get("WINDIR", r"C:\Windows"))
        local = Path(os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData/Local")))
        program_files = Path(os.environ.get("PROGRAMFILES", r"C:\Program Files"))
        program_files_x86 = Path(os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)"))
        paths: dict[str, list[Path]] = {
            "notepad.exe": [windows / "System32/notepad.exe"],
            "calc.exe": [windows / "System32/calc.exe"],
            "mspaint.exe": [windows / "System32/mspaint.exe"],
            "explorer.exe": [windows / "explorer.exe"],
            "Taskmgr.exe": [windows / "System32/Taskmgr.exe"],
            "chrome.exe": [
                program_files / "Google/Chrome/Application/chrome.exe",
                program_files_x86 / "Google/Chrome/Application/chrome.exe",
                local / "Google/Chrome/Application/chrome.exe",
            ],
            "msedge.exe": [
                program_files / "Microsoft/Edge/Application/msedge.exe",
                program_files_x86 / "Microsoft/Edge/Application/msedge.exe",
            ],
            "Code.exe": [
                program_files / "Microsoft VS Code/Code.exe",
                local / "Programs/Microsoft VS Code/Code.exe",
            ],
        }
        return paths.get(executable, [])

    @classmethod
    def _resolve_executable(cls, executable: str) -> Path | None:
        for candidate in cls._candidate_paths(executable):
            if candidate.is_file():
                return candidate
        return None

    async def execute(self, app_name: str, **kwargs: Any) -> ToolResult:
        cleaned = app_name.strip().casefold()
        target = APP_ALIASES.get(cleaned)
        if target is None:
            return ToolResult(
                success=False,
                output="Application is not on the approved launch list.",
            )
        try:
            if target == "ms-settings:":
                startfile = getattr(os, "startfile", None)
                if startfile is None:
                    return ToolResult(
                        success=False,
                        output="Windows Settings can only be opened on Windows.",
                    )
                await asyncio.wait_for(asyncio.to_thread(startfile, target), timeout=8.0)
                return ToolResult(success=True, output="Windows Settings opened.")

            executable = self._resolve_executable(target)
            if executable is None:
                return ToolResult(
                    success=False,
                    output=f"Approved application '{cleaned}' is not installed in a trusted location.",
                )
            subprocess.Popen(
                [str(executable)],
                shell=False,
                cwd=str(executable.parent),
                close_fds=True,
            )
            return ToolResult(success=True, output=f"Application '{cleaned}' launched.")
        except (OSError, PermissionError, subprocess.SubprocessError, TimeoutError) as exc:
            logger.warning("Application launch failed for %s (%s)", cleaned, type(exc).__name__)
            return ToolResult(success=False, output=f"Could not launch '{cleaned}'.")
