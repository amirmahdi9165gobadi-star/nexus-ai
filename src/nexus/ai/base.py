"""Provider contract shared by model integrations."""

from __future__ import annotations
from abc import ABC, abstractmethod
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

    @abstractmethod
    async def close(self) -> None:
        """Release provider resources."""
