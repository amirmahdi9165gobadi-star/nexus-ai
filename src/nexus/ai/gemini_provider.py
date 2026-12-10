from __future__ import annotations

import base64
import logging
from typing import Any
from google import genai
from google.genai import types
from google.genai.errors import APIError

logger = logging.getLogger("nexus.ai.gemini")

SYSTEM_INSTRUCTION = """You are NEXUS AI, a reliable, helpful Windows Desktop AI Assistant.
You support Persian (فارسی), Turkish (Türkçe), and English seamlessly. Always respond in the exact language the user uses unless asked otherwise.
You have access to Windows desktop tools (launching apps, managing windows, capturing the screen).
- Use tools proactively when the user asks to perform an action on their PC or inspect what is on their screen.
- Be concise, accurate, and polite.
- Never fabricate tool results; if a tool fails or permission is denied, explain clearly to the user."""


class GeminiProvider:
    def __init__(self, api_key: str, model_name: str = "gemini-2.5-flash") -> None:
        if not api_key:
            raise ValueError("کلید Gemini API تنظیم نشده است.")
        self.client = genai.Client(api_key=api_key)
        self.model_name = model_name

    async def generate_turn(
        self,
        contents: list[types.Content],
        tool_declarations: list[dict[str, Any]],
    ) -> types.GenerateContentResponse:
        config = types.GenerateContentConfig(
            system_instruction=SYSTEM_INSTRUCTION,
            temperature=0.4,
            tools=[types.Tool(function_declarations=tool_declarations)] if tool_declarations else None,
        )
        try:
            return await self.client.aio.models.generate_content(
                model=self.model_name,
                contents=contents,
                config=config,
            )
        except APIError as exc:
            logger.error("خطای Gemini API (کد %s): %s", exc.code, exc.message)
            raise RuntimeError(f"خطا در ارتباط با Gemini API: {exc.message}") from exc
        except Exception as exc:
            logger.error("خطای غیرمنتظره در فراخوانی مدل: %s", exc)
            raise RuntimeError(f"خطای ارتباط با سرور هوش مصنوعی: {exc}") from exc

    @staticmethod
    def build_image_part(image_base64: str, mime_type: str = "image/jpeg") -> types.Part:
        raw_bytes = base64.b64decode(image_base64)
        return types.Part.from_bytes(data=raw_bytes, mime_type=mime_type)
