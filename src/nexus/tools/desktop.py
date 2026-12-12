"""Clipboard, system information and validated URL tools."""

from __future__ import annotations

import asyncio
import logging
import os
from typing import Any
from urllib.parse import urlsplit
import webbrowser

import psutil
from nexus.tools.base import BaseTool, ToolResult


def _qt_app():
    try:
        from PySide6.QtGui import QGuiApplication

        return QGuiApplication.instance()
    except (ImportError, OSError, RuntimeError):
        return None


logger = logging.getLogger("nexus.tools.desktop")


class GetClipboardTool(BaseTool):
    name = "get_clipboard"
    description = "Read text currently stored in the user's system clipboard."
    requires_confirmation = True
    parameters_schema = {"type": "object", "properties": {}}

    def __init__(self, clipboard: Any | None = None) -> None:
        self.clipboard = clipboard

    async def execute(self, **kwargs: Any) -> ToolResult:
        try:
            if self.clipboard is not None:
                text = await self.clipboard.get_text()
            else:
                app = _qt_app()
                if app is None:
                    return ToolResult(
                        success=False,
                        output="Clipboard is unavailable without the desktop application.",
                    )
                text = await asyncio.to_thread(app.clipboard().text)
            if len(text) > 8_000:
                text = text[:8_000] + "… [clipboard truncated at 8,000 characters]"
            return ToolResult(success=True, output=text, data={"text": text})
        except (RuntimeError, OSError) as exc:
            logger.warning("Clipboard read failed: %s", exc)
            return ToolResult(success=False, output=f"Clipboard read failed: {exc}")


class SetClipboardTool(BaseTool):
    name = "set_clipboard"
    description = "Replace the user's system clipboard text with the supplied text."
    requires_confirmation = True
    parameters_schema = {
        "type": "object",
        "properties": {"text": {"type": "string", "maxLength": 100000}},
        "required": ["text"],
    }

    def __init__(self, clipboard: Any | None = None) -> None:
        self.clipboard = clipboard

    async def execute(self, text: str, **kwargs: Any) -> ToolResult:
        if len(text) > 100000:
            return ToolResult(
                success=False,
                output="Clipboard text exceeds the 100,000 character limit.",
            )
        try:
            if self.clipboard is not None:
                await self.clipboard.set_text(text)
            else:
                app = _qt_app()
                if app is None:
                    return ToolResult(
                        success=False,
                        output="Clipboard is unavailable without the desktop application.",
                    )
                await asyncio.to_thread(app.clipboard().setText, text)
            return ToolResult(success=True, output="Clipboard text updated.")
        except (RuntimeError, OSError) as exc:
            logger.warning("Clipboard write failed: %s", exc)
            return ToolResult(success=False, output=f"Clipboard write failed: {exc}")


class GetSystemInfoTool(BaseTool):
    name = "get_system_info"
    description = "Get CPU, memory, disk-space and battery status for this computer."
    requires_confirmation = False
    parameters_schema = {"type": "object", "properties": {}}

    async def execute(self, **kwargs: Any) -> ToolResult:
        try:
            info = await asyncio.to_thread(self._collect)
            return ToolResult(
                success=True,
                output=f"CPU {info['cpu_percent']}%; RAM {info['memory_percent']}% ({info['memory_used_gb']} / {info['memory_total_gb']} GB); disk {info['disk_free_gb']} GB free of {info['disk_total_gb']} GB; battery {info['battery']}",
                data=info,
            )
        except (OSError, PermissionError, psutil.Error) as exc:
            logger.warning("System information unavailable: %s", exc)
            return ToolResult(success=False, output=f"System information unavailable: {exc}")

    @staticmethod
    def _collect() -> dict[str, Any]:
        memory = psutil.virtual_memory()
        disk = psutil.disk_usage(os.path.abspath(os.sep))
        battery = psutil.sensors_battery()
        return {
            "cpu_percent": psutil.cpu_percent(interval=0.2),
            "memory_percent": memory.percent,
            "memory_used_gb": round(memory.used / 1024**3, 2),
            "memory_total_gb": round(memory.total / 1024**3, 2),
            "disk_free_gb": round(disk.free / 1024**3, 2),
            "disk_total_gb": round(disk.total / 1024**3, 2),
            "battery": "not available"
            if battery is None
            else f"{battery.percent:.0f}%" + (" (charging)" if battery.power_plugged else ""),
        }


class OpenUrlTool(BaseTool):
    name = "open_url"
    description = "Open an HTTP or HTTPS URL in the default browser."
    requires_confirmation = True
    parameters_schema = {
        "type": "object",
        "properties": {"url": {"type": "string", "maxLength": 2048}},
        "required": ["url"],
    }

    @staticmethod
    def validate_url(url: str) -> bool:
        try:
            cleaned = url.strip()
            parts = urlsplit(cleaned)
            hostname = parts.hostname
            port = parts.port
            return (
                len(cleaned) <= 2048
                and not any(char.isspace() or ord(char) < 32 for char in cleaned)
                and parts.scheme.lower() in {"http", "https"}
                and bool(hostname)
                and parts.username is None
                and parts.password is None
                and (port is None or 1 <= port <= 65535)
                and not any(char in cleaned for char in "\\\x00")
            )
        except (ValueError, UnicodeError):
            return False

    async def execute(self, url: str, **kwargs: Any) -> ToolResult:
        cleaned = url.strip()
        if len(cleaned) > 2048 or not self.validate_url(cleaned):
            return ToolResult(
                success=False,
                output="Only valid http:// and https:// URLs can be opened.",
            )
        try:
            opened = await asyncio.wait_for(
                asyncio.to_thread(webbrowser.open, cleaned, 2), timeout=5
            )
            return ToolResult(
                success=bool(opened),
                output="URL opened in the default browser."
                if opened
                else "The default browser did not accept the URL.",
            )
        except (asyncio.TimeoutError, OSError, RuntimeError) as exc:
            return ToolResult(success=False, output=f"Could not open URL: {exc}")
