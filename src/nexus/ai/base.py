"""Provider contract shared by model integrations."""

from __future__ import annotations

import base64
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

    @staticmethod
    def build_image_part(image_base64: str, mime_type: str = "image/jpeg") -> types.Part:
        """Convert validated base64 image data into the SDK's image part."""
        return types.Part.from_bytes(
            data=base64.b64decode(image_base64, validate=True),
            mime_type=mime_type,
        )

    @abstractmethod
    async def close(self) -> None:
        """Release provider resources."""
