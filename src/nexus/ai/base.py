"""Provider contract shared by model integrations."""

from __future__ import annotations

import base64
from abc import ABC, abstractmethod
from collections.abc import Callable
from typing import Any

from google.genai import types


class ProviderError(RuntimeError):
    """Sanitized provider failure; subclasses express whether fallback is safe."""

    retryable = False


class ProviderAuthError(ProviderError):
    """Credentials were rejected; trying another provider could hide misconfiguration."""


class ProviderInvalidRequestError(ProviderError):
    """The request or model configuration is invalid and should not be retried elsewhere."""


class ProviderRateLimitError(ProviderError):
    retryable = True


class ProviderTimeoutError(ProviderError):
    retryable = True


class ProviderUnavailableError(ProviderError):
    retryable = True


class BaseAIProvider(ABC):
    """Adapter contract; all backends normalize turns to Google GenAI content types.

    ``google.genai.types`` is the shared in-process content/tool schema only; each
    adapter serializes it to its documented wire format and normalizes its response.
    """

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

    async def test_connection(self) -> bool:
        """Return False when an adapter does not expose a lightweight health probe."""
        return False

    async def generate_turn_fast(
        self,
        contents: list[types.Content],
        tool_declarations: list[dict[str, Any]],
        system_instruction: str | None = None,
    ) -> types.GenerateContentResponse:
        return await self.generate_turn(contents, tool_declarations, system_instruction)

    async def generate_turn_stream_fast(
        self,
        contents: list[types.Content],
        tool_declarations: list[dict[str, Any]],
        system_instruction: str | None = None,
        on_text: Callable[[str], None] | None = None,
    ) -> types.GenerateContentResponse:
        return await self.generate_turn_stream(
            contents, tool_declarations, system_instruction, on_text
        )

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
