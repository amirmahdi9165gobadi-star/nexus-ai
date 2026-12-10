from __future__ import annotations

import logging
from typing import Any
import pygetwindow as gw
from nexus.tools.base import BaseTool, ToolResult

logger = logging.getLogger("nexus.tools.windows")


class ListWindowsTool(BaseTool):
    name = "list_windows"
    description = "دریافت لیست عناوین پنجره‌های باز فعلی در دسکتاپ ویندوز."
    requires_confirmation = False
    parameters_schema = {"type": "object", "properties": {}}

    async def execute(self, **kwargs: Any) -> ToolResult:
        try:
            titles = [w.title.strip() for w in gw.getAllWindows() if w.title and w.title.strip()]
            unique_titles = list(dict.fromkeys(titles))
            if not unique_titles:
                return ToolResult(success=True, output="هیچ پنجره فعالی یافت نشد.", data={"windows": []})
            formatted = "\n".join(f"- {t}" for t in unique_titles)
            return ToolResult(
                success=True,
                output=f"پنجره‌های باز فعلی:\n{formatted}",
                data={"windows": unique_titles},
            )
        except Exception as exc:
            logger.error("خطا در دریافت لیست پنجره‌ها: %s", exc)
            return ToolResult(success=False, output=f"خطا در خواندن پنجره‌ها: {exc}")


class FocusWindowTool(BaseTool):
    name = "focus_window"
    description = "آوردن یک پنجره باز به جلو (Active/Focus) با جستجوی بخشی از عنوان آن."
    requires_confirmation = False
    parameters_schema = {
        "type": "object",
        "properties": {
            "title_query": {
                "type": "string",
                "description": "بخشی از عنوان پنجره مورد نظر.",
            }
        },
        "required": ["title_query"],
    }

    async def execute(self, title_query: str, **kwargs: Any) -> ToolResult:
        query = title_query.strip().lower()
        if not query:
            return ToolResult(success=False, output="عنوان پنجره نمی‌تواند خالی باشد.")
        try:
            matches = [w for w in gw.getAllWindows() if w.title and query in w.title.lower()]
            if not matches:
                return ToolResult(success=False, output=f"پنجره‌ای با عنوان '{title_query}' پیدا نشد.")
            win = matches[0]
            if win.isMinimized:
                win.restore()
            win.activate()
            return ToolResult(success=True, output=f"پنجره '{win.title}' فعال شد.")
        except Exception as exc:
            logger.error("خطا در فعال‌سازی پنجره '%s': %s", title_query, exc)
            return ToolResult(success=False, output=f"عدم توانایی در فعال کردن پنجره: {exc}")


class CloseWindowTool(BaseTool):
    name = "close_window"
    description = "بستن یک پنجره باز با جستجوی عنوان آن."
    requires_confirmation = True
    parameters_schema = {
        "type": "object",
        "properties": {
            "title_query": {
                "type": "string",
                "description": "بخشی از عنوان پنجره‌ای که باید بسته شود.",
            }
        },
        "required": ["title_query"],
    }

    async def execute(self, title_query: str, **kwargs: Any) -> ToolResult:
        query = title_query.strip().lower()
        try:
            matches = [w for w in gw.getAllWindows() if w.title and query in w.title.lower()]
            if not matches:
                return ToolResult(success=False, output=f"پنجره‌ای با عنوان '{title_query}' پیدا نشد.")
            win = matches[0]
            title = win.title
            win.close()
            return ToolResult(success=True, output=f"دستور بستن پنجره '{title}' ارسال شد.")
        except Exception as exc:
            logger.error("خطا در بستن پنجره '%s': %s", title_query, exc)
            return ToolResult(success=False, output=f"خطا هنگام بستن پنجره: {exc}")
