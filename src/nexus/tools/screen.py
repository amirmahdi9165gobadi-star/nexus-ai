"""Screen capture tool using mss and Pillow."""

import base64
import io
from typing import Any

import mss
from PIL import Image

from nexus.tools.base import BaseTool, ToolResult


class CaptureScreenTool(BaseTool):
    """Captures the primary monitor screenshot and returns base64-encoded PNG."""

    name = "capture_screen"
    description = "Capture a screenshot of the current desktop screen."
    requires_confirmation = False
    parameters_schema = {
        "type": "object",
        "properties": {
            "monitor": {
                "type": "integer",
                "description": "Monitor index (1 for primary).",
            }
        },
    }

    async def execute(self, monitor: int = 1, **kwargs: Any) -> ToolResult:
        try:
            with mss.mss() as sct:
                monitors = sct.monitors
                if monitor < 1 or monitor >= len(monitors):
                    monitor = 1
                raw = sct.grab(monitors[monitor])
                img = Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")
                buf = io.BytesIO()
                img.save(buf, format="PNG")
                encoded = base64.b64encode(buf.getvalue()).decode("ascii")
            return ToolResult(
                success=True,
                output=f"Captured screen ({raw.width}x{raw.height}).",
                data={"width": raw.width, "height": raw.height, "image_base64": encoded},
            )
        except Exception as exc:
            return ToolResult(success=False, error=f"Screen capture failed: {exc}")
