from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any
from pydantic import BaseModel, Field


class ToolResult(BaseModel):
    success: bool
    output: str
    data: dict[str, Any] = Field(default_factory=dict)
    image_base64: str | None = None
    image_mime_type: str | None = None


class BaseTool(ABC):
    name: str = ""
    description: str = ""
    requires_confirmation: bool = True
    parameters_schema: dict[str, Any] = {
        "type": "object",
        "properties": {},
    }

    @abstractmethod
    async def execute(self, **kwargs: Any) -> ToolResult:
        pass

    def to_gemini_declaration(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "parameters": self.parameters_schema,
        }
