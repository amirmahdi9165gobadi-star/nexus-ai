"""Provider contract shared by model integrations."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Callable
from typing import Any

from google.genai import types


class BaseAIProvider(ABC):
    @abstractmethod
    async def generate_turn(
        self,
        contents: list[types.Content],
        tool_declarations: list[dict[str, Any]],
        system_instruction: str | None = None,
    ) -> types.GenerateContentResponse:
        """Generate one model turn using normalized Gemini content structures."""

    async def generate_turn_stream(
        self,
        contents: list[types.Content],
        tool_declarations: list[dict[str, Any]],
        system_instruction: str | None = None,
        on_text: Callable[[str], None] | None = None,
    ) -> types.GenerateContentResponse:
        """Generate a turn, exposing text as soon as possible where supported."""
        response = await self.generate_turn(contents, tool_declarations, system_instruction)
        if on_text and response.text:
            on_text(response.text)
        return response

    @abstractmethod
    async def close(self) -> None:
        """Release provider resources."""
