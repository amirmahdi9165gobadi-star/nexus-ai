"""Explicit, on-demand screenshot capture with WebP compression and session deduplication."""

from __future__ import annotations

import asyncio
import base64
import io
import logging
import threading
from collections.abc import Callable
from typing import Any, Literal

from nexus.tools.base import BaseTool, ToolResult

logger = logging.getLogger("nexus.tools.screen")
CaptureMode = Literal["active_window", "primary_monitor", "all_monitors"]


class CaptureScreenTool(BaseTool):
    name = "capture_screen"
    description = (
        "Capture a still image only when visual context is needed; supports the active window, "
        "primary monitor, or all monitors. Never polls or captures continuously."
    )
    requires_confirmation = True
    parameters_schema = {
        "type": "object",
        "properties": {
            "mode": {
                "type": "string",
                "enum": ["active_window", "primary_monitor", "all_monitors"],
                "default": "active_window",
                "description": "Image region to capture; active_window is preferred for lower bandwidth.",
            },
            "force": {
                "type": "boolean",
                "default": False,
                "description": "Force upload even when this session's screen is visually unchanged.",
            },
        },
    }

    def __init__(self, capture_func: Callable[[CaptureMode], Any] | None = None) -> None:
        self._capture_func = capture_func
        self._last_hash_by_session: dict[str, int] = {}
        self._cache_lock = threading.Lock()

    @staticmethod
    def _dhash(image: Any) -> int:
        """Return a 64-bit horizontal difference hash using a 9x8 grayscale thumbnail."""
        from PIL import Image

        thumb = image.convert("L").resize((9, 8), Image.Resampling.LANCZOS)
        pixels = thumb.tobytes()
        result = 0
        for y in range(8):
            row = y * 9
            for x in range(8):
                result = (result << 1) | int(pixels[row + x] > pixels[row + x + 1])
        return result

    @staticmethod
    def _encode_webp(image: Any) -> bytes:
        output = io.BytesIO()
        image.save(output, format="WEBP", quality=70, method=4)
        return output.getvalue()

    @staticmethod
    def _fit_image(image: Any) -> Any:
        from PIL import Image

        fitted = image.convert("RGB")
        if fitted.width > 1280:
            height = max(1, round(fitted.height * 1280 / fitted.width))
            fitted = fitted.resize((1280, height), Image.Resampling.LANCZOS)
        return fitted

    @staticmethod
    def _grab_screen(mode: CaptureMode) -> Any:
        """Import Windows/screen capture helpers only after an explicit tool call."""
        import mss
        from PIL import Image

        with mss.mss() as capture:
            if mode == "all_monitors":
                region = capture.monitors[0]
            elif mode == "primary_monitor":
                region = capture.monitors[1]
            else:
                try:
                    import pygetwindow

                    active = pygetwindow.getActiveWindow()
                    if active is None:
                        raise RuntimeError("No foreground window is available")
                    left, top = int(active.left), int(active.top)
                    width, height = int(active.width), int(active.height)
                    if width <= 0 or height <= 0:
                        raise RuntimeError("The foreground window has no visible area")
                    region = {"left": left, "top": top, "width": width, "height": height}
                except (ImportError, OSError, RuntimeError) as exc:
                    raise RuntimeError(f"Could not locate the foreground window: {exc}") from exc
            frame = capture.grab(region)
            return Image.frombytes("RGB", frame.size, frame.rgb)

    def _capture_and_encode(
        self, mode: CaptureMode, session_id: str, force: bool
    ) -> tuple[bytes | None, int, int, int | None]:
        with self._cache_lock:
            image = (self._capture_func or self._grab_screen)(mode)
            image = self._fit_image(image)
            image_hash = self._dhash(image)
            previous_hash = self._last_hash_by_session.get(session_id)
            distance = (
                (image_hash ^ previous_hash).bit_count() if previous_hash is not None else None
            )
            if not force and distance is not None and distance <= 2:
                return None, image.width, image.height, distance
            payload = self._encode_webp(image)
            self._last_hash_by_session[session_id] = image_hash
            return payload, image.width, image.height, distance

    async def execute(
        self,
        mode: CaptureMode = "active_window",
        force: bool = False,
        _session_id: str = "default",
        **kwargs: Any,
    ) -> ToolResult:
        if mode not in ("active_window", "primary_monitor", "all_monitors"):
            return ToolResult(success=False, output="Unsupported screen capture mode.")
        try:
            payload, width, height, distance = await asyncio.wait_for(
                asyncio.to_thread(self._capture_and_encode, mode, _session_id, force),
                timeout=10.0,
            )
            if payload is None:
                return ToolResult(
                    success=True,
                    output="The screen has not changed since the last capture in this session.",
                    data={"unchanged": True, "hash_distance": distance},
                )
            encoded = base64.b64encode(payload).decode("ascii")
            base64_size_bytes = len(encoded.encode("ascii"))
            payload_size_kb = round(base64_size_bytes / 1024, 2)
            return ToolResult(
                success=True,
                output=f"Captured {mode} ({width}x{height}) as WebP (~{payload_size_kb:.2f} KB base64 payload).",
                data={
                    "mode": mode,
                    "width": width,
                    "height": height,
                    "image_bytes": len(payload),
                    "base64_payload_bytes": base64_size_bytes,
                    "payload_size_kb": payload_size_kb,
                    "hash_distance": distance,
                    "unchanged": False,
                },
                image_base64=encoded,
                image_mime_type="image/webp",
            )
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("On-demand screen capture failed (%s)", type(exc).__name__)
            return ToolResult(success=False, output=f"Screen capture was unavailable: {exc}")
