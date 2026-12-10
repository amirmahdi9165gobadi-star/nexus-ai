from __future__ import annotations

import asyncio
import base64
import io
import logging
from typing import Any
import mss
from PIL import Image
from nexus.tools.base import BaseTool, ToolResult

logger = logging.getLogger("nexus.tools.screen")


class CaptureScreenTool(BaseTool):
    name = "capture_screen"
    description = "گرفتن اسکرین‌شات از صفحه نمایش فعلی کاربر برای تحلیل محتوای روی صفحه."
    requires_confirmation = True
    parameters_schema = {
        "type": "object",
        "properties": {
            "monitor_index": {
                "type": "integer",
                "description": "شماره مانیتور (1 برای مانیتور اصلی، 0 برای همه مانیتورها).",
                "default": 1,
            }
        },
    }

    @staticmethod
    def _grab_and_encode(monitor_index: int) -> tuple[str, int, int]:
        with mss.mss() as sct:
            idx = monitor_index if 0 <= monitor_index < len(sct.monitors) else 1
            raw = sct.grab(sct.monitors[idx])
            img = Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")

            max_width = 1600
            if img.width > max_width:
                ratio = max_width / img.width
                new_size = (max_width, int(img.height * ratio))
                img = img.resize(new_size, Image.Resampling.LANCZOS)

            buffer = io.BytesIO()
            img.save(buffer, format="JPEG", quality=82, optimize=True)
            encoded = base64.b64encode(buffer.getvalue()).decode("ascii")
            return encoded, img.width, img.height

    async def execute(self, monitor_index: int = 1, **kwargs: Any) -> ToolResult:
        try:
            b64_img, width, height = await asyncio.to_thread(self._grab_and_encode, monitor_index)
            return ToolResult(
                success=True,
                output=f"اسکرین‌شات صفحه با ابعاد {width}x{height} گرفته شد.",
                image_base64=b64_img,
                image_mime_type="image/jpeg",
            )
        except Exception as exc:
            logger.error("خطا در گرفتن اسکرین‌شات: %s", exc)
            return ToolResult(success=False, output=f"گرفتن اسکرین‌شات ناموفق بود: {exc}")
