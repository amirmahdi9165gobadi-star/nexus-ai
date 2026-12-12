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

    def validate_arguments(self, arguments: dict[str, Any]) -> str | None:
        """Validate untrusted model arguments against this tool's JSON Schema."""
        from jsonschema import Draft202012Validator

        schema = dict(self.parameters_schema)
        schema.setdefault("additionalProperties", False)
        Draft202012Validator.check_schema(schema)
        error = next(Draft202012Validator(schema).iter_errors(arguments), None)
        if error is None:
            return None
        path = ".".join(str(part) for part in error.absolute_path) or "arguments"
        return f"Invalid tool arguments at {path} ({error.validator})."

    def to_gemini_declaration(self) -> dict[str, Any]:
        parameters = dict(self.parameters_schema)
        parameters.setdefault("additionalProperties", False)
        return {
            "name": self.name,
            "description": self.description,
            "parameters": parameters,
        }
