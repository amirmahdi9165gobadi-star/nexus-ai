"""Base classes and schemas for NEXUS AI tools."""

from abc import ABC, abstractmethod
from typing import Any
from pydantic import BaseModel, Field


class ToolResult(BaseModel):
    """Standardized output returned by any tool execution."""

    success: bool
    output: str = ""
    data: dict[str, Any] = Field(default_factory=dict)
    error: str | None = None


class BaseTool(ABC):
    """Abstract base class that all NEXUS AI tools/plugins must implement."""

    name: str = ""
    description: str = ""
    requires_confirmation: bool = False
    parameters_schema: dict[str, Any] = {
        "type": "object",
        "properties": {},
    }

    @abstractmethod
    async def execute(self, **kwargs: Any) -> ToolResult:
        """Execute the tool with the provided keyword arguments."""

    def to_schema(self) -> dict[str, Any]:
        """Return tool metadata formatted for LLM function declarations."""
        return {
            "name": self.name,
            "description": self.description,
            "parameters": self.parameters_schema,
        }
