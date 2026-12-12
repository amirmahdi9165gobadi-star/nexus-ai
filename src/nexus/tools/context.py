"""Text-first foreground-window context through Windows UI Automation."""

from __future__ import annotations

import asyncio
import ctypes
import logging
import os
from dataclasses import dataclass
from typing import Any, Callable

from nexus.tools.base import BaseTool, ToolResult

logger = logging.getLogger("nexus.tools.context")
MAX_OUTPUT_CHARS = 4_000
UIA_TIMEOUT_SECONDS = 5.0


@dataclass(frozen=True, slots=True)
class ActiveWindowSnapshot:
    title: str
    process_name: str
    text: str
    readable: bool
    fallback_reason: str | None = None


def _truncate_cleanly(text: str, max_chars: int = MAX_OUTPUT_CHARS) -> tuple[str, bool]:
    cleaned = "\n".join(line.rstrip() for line in text.splitlines()).strip()
    if len(cleaned) <= max_chars:
        return cleaned, False
    limit = max(1, max_chars - 1)
    boundary = max(cleaned.rfind("\n", 0, limit), cleaned.rfind(" ", 0, limit))
    end = boundary if boundary >= limit * 3 // 4 else limit
    return cleaned[:end].rstrip() + "…", True


def _read_foreground_window() -> ActiveWindowSnapshot:
    """Collect title, process and visible UIA text without importing UIA at startup."""
    if os.name != "nt":
        return ActiveWindowSnapshot("", "", "", False, "Windows UI Automation is unavailable")

    from ctypes import wintypes

    user32 = ctypes.windll.user32  # type: ignore[attr-defined]
    user32.GetForegroundWindow.restype = wintypes.HWND
    user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
    user32.GetWindowTextLengthW.restype = ctypes.c_int
    user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetWindowTextW.restype = ctypes.c_int
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        return ActiveWindowSnapshot("", "", "", False, "No foreground window")
    hwnd_value = ctypes.cast(hwnd, ctypes.c_void_p).value
    if hwnd_value is None:
        return ActiveWindowSnapshot("", "", "", False, "No foreground window")

    length = max(0, int(user32.GetWindowTextLengthW(hwnd)))
    title_buffer = ctypes.create_unicode_buffer(min(length + 1, 2048))
    user32.GetWindowTextW(hwnd, title_buffer, len(title_buffer))
    title = title_buffer.value.strip()

    process_id = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(process_id))
    process_name = "unknown"
    try:
        import psutil

        process_name = psutil.Process(process_id.value).name()
    except Exception as exc:
        logger.debug("Foreground process name unavailable (%s)", type(exc).__name__)

    try:
        from pywinauto import Desktop

        window = Desktop(backend="uia", allow_magic_lookup=False).window(handle=hwnd_value)
        texts: list[str] = []
        seen: set[str] = set()
        for control in window.descendants():
            try:
                if not control.is_visible():
                    continue
                element_info = getattr(control, "element_info", None)
                is_password = getattr(element_info, "is_password", False)
                if callable(is_password):
                    is_password = is_password()
                if bool(is_password):
                    continue
                value = control.window_text().strip()
                if value and value != title and value not in seen:
                    seen.add(value)
                    texts.append(value)
            except Exception:
                continue
        return ActiveWindowSnapshot(title, process_name, "\n".join(texts), bool(texts))
    except Exception as exc:
        # Elevated windows and apps without a UIA provider still expose title/process.
        logger.info("UI Automation could not read foreground controls (%s)", type(exc).__name__)
        return ActiveWindowSnapshot(title, process_name, "", False, type(exc).__name__)


class GetActiveWindowTextTool(BaseTool):
    name = "get_active_window_text"
    description = (
        "Read the foreground window title, process name, and accessible visible UI text. "
        "Prefer this before a screenshot when answering questions about the screen."
    )
    requires_confirmation = False
    parameters_schema: dict[str, Any] = {"type": "object", "properties": {}}

    def __init__(self, reader: Callable[[], ActiveWindowSnapshot] | None = None) -> None:
        self._reader = reader or _read_foreground_window

    async def execute(self, **kwargs: Any) -> ToolResult:
        try:
            snapshot = await asyncio.wait_for(
                asyncio.to_thread(self._reader), timeout=UIA_TIMEOUT_SECONDS
            )
        except TimeoutError:
            return ToolResult(
                success=False,
                output="Reading the foreground window timed out. Accessible text is unavailable; use a screenshot only if visual context is necessary.",
                data={"text_available": False, "reason": "timeout"},
            )
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.info("Foreground window read failed (%s)", type(exc).__name__)
            return ToolResult(
                success=False,
                output="The foreground window could not be read. Accessible text is unavailable; use a screenshot only if visual context is necessary.",
                data={"text_available": False, "reason": type(exc).__name__},
            )

        prefix = f"Active window: {snapshot.title or 'unknown'}\nProcess: {snapshot.process_name or 'unknown'}\n"
        if snapshot.text.strip():
            output, truncated = _truncate_cleanly(prefix + "Accessible text:\n" + snapshot.text)
            return ToolResult(
                success=True,
                output=output,
                data={
                    "text_available": True,
                    "truncated": truncated,
                    "title": snapshot.title,
                    "process_name": snapshot.process_name,
                },
            )
        reason = snapshot.fallback_reason or "No readable text controls were exposed"
        output, truncated = _truncate_cleanly(
            prefix
            + f"Accessible UI text is insufficient ({reason}); visual context may be required."
        )
        return ToolResult(
            success=True,
            output=output,
            data={
                "text_available": False,
                "truncated": truncated,
                "title": snapshot.title,
                "process_name": snapshot.process_name,
                "reason": reason,
            },
        )
