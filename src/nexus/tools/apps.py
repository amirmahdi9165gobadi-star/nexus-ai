from __future__ import annotations

import asyncio
import logging
import os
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
    "vscode": "code",
}


class LaunchAppTool(BaseTool):
    name = "launch_app"
    description = "باز کردن یک برنامه در ویندوز با استفاده از نام برنامه (مثلاً notepad, calculator, chrome, settings)."
    requires_confirmation = True
    parameters_schema = {
        "type": "object",
        "properties": {
            "app_name": {
                "type": "string",
                "description": "نام برنامه یا فایل اجرایی (مثلاً notepad, chrome, calc, settings).",
            }
        },
        "required": ["app_name"],
    }

    async def execute(self, app_name: str, **kwargs: Any) -> ToolResult:
        cleaned = app_name.strip().lower()
        if not cleaned or any(char in cleaned for char in ["&", "|", ";", ">", "<", "`"]):
            return ToolResult(success=False, output="نام برنامه شامل کاراکترهای غیرمجاز است.")

        target = COMMON_WINDOWS_APPS.get(cleaned, cleaned)

        try:
            if target.startswith("ms-"):
                await asyncio.to_thread(os.startfile, target)
                return ToolResult(success=True, output=f"بخش سیستمی '{target}' باز شد.")

            resolved = shutil.which(target)
            if resolved:
                subprocess.Popen([resolved], shell=False)
                return ToolResult(success=True, output=f"برنامه '{target}' با موفقیت اجرا شد.")

            await asyncio.to_thread(os.startfile, target)
            return ToolResult(success=True, output=f"برنامه '{target}' اجرا شد.")
        except Exception as exc:
            logger.error("خطا در اجرای برنامه '%s': %s", app_name, exc)
            return ToolResult(success=False, output=f"امکان اجرای '{app_name}' وجود نداشت: {exc}")
