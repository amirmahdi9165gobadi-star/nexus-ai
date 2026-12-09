"""Abstract base interfaces for AI providers in NEXUS AI."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any


@dataclass(slots=True)
class ToolCall:
    """Represents a single tool invocation requested by an AI model."""

    name: str
    arguments: dict[str, Any] = field(default_factory=dict)
    id: str = ""


@dataclass(slots=True)
class AIResponse:
    """Normalized response returned by an AIProvider implementation."""

    text: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)
    raw: Any = None


class AIProvider(ABC):
    """Abstract base class for LLM providers."""

    @abstractmethod
    async def generate(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        system_instruction: str | None = None,
    ) -> AIResponse:
        """Generate a response given conversation messages and optional tool schemas."""

    @abstractmethod
    async def health_check(self) -> bool:
        """Return True if the provider is configured and reachable."""
