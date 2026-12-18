from __future__ import annotations

import os
from collections.abc import Callable
from typing import Any

from google.genai import types
from nexus.ai.providers.gemini_provider import GeminiProvider


class GeminiWebAdapter:
    """Web adapter for GeminiProvider with tool calling disabled (tools=None)."""

    def __init__(
        self,
        api_key: str | None = None,
        model_name: str = "gemini-2.5-flash",
        timeout_seconds: float = 60.0,
    ) -> None:
        resolved_key = api_key or os.getenv("GEMINI_API_KEY", "")
        if not resolved_key:
            raise ValueError("GEMINI_API_KEY is required for GeminiWebAdapter.")
        self.tools: list[dict[str, Any]] | None = None
        self.provider = GeminiProvider(
            api_key=resolved_key,
            model_name=model_name,
            timeout_seconds=timeout_seconds,
        )

    @staticmethod
    def _build_contents(prompt: str, history: list[dict[str, str]] | None = None) -> list[types.Content]:
        contents: list[types.Content] = []
        for item in history or []:
            role = item.get("role", "user")
            text = item.get("content", "")
            if text:
                contents.append(types.Content(role=role, parts=[types.Part.from_text(text=text)]))
        contents.append(types.Content(role="user", parts=[types.Part.from_text(text=prompt)]))
        return contents

    async def generate_reply(
        self,
        prompt: str,
        history: list[dict[str, str]] | None = None,
        system_instruction: str | None = None,
    ) -> str:
        contents = self._build_contents(prompt=prompt, history=history)
        response = await self.provider.generate_turn(
            contents=contents,
            tool_declarations=self.tools or [],
            system_instruction=system_instruction,
        )
        return response.text or ""

    async def stream_reply(
        self,
        prompt: str,
        history: list[dict[str, str]] | None = None,
        system_instruction: str | None = None,
        on_text: Callable[[str], None] | None = None,
    ) -> str:
        contents = self._build_contents(prompt=prompt, history=history)
        response = await self.provider.generate_turn_stream(
            contents=contents,
            tool_declarations=self.tools or [],
            system_instruction=system_instruction,
            on_text=on_text,
        )
        return response.text or ""

    async def test_connection(self) -> bool:
        return await self.provider.test_connection()

    async def close(self) -> None:
        await self.provider.close()
