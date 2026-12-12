from __future__ import annotations

import asyncio
import logging
from typing import Any
from nexus.security.permissions import PermissionManager
from nexus.tools.apps import LaunchAppTool
from nexus.tools.base import BaseTool, ToolResult
from nexus.tools.context import GetActiveWindowTextTool
from nexus.tools.interaction import InteractWithWindowTool
from nexus.tools.screen import CaptureScreenTool
from nexus.tools.windows import CloseWindowTool, FocusWindowTool, ListWindowsTool
from nexus.tools.desktop import (
    GetClipboardTool,
    GetSystemInfoTool,
    OpenUrlTool,
    SetClipboardTool,
)
from nexus.tools.facts import ForgetFactTool, RecallFactsTool, RememberFactTool
from nexus.memory.store import MemoryStore

logger = logging.getLogger("nexus.tools.registry")


class ToolRegistry:
    def __init__(
        self,
        permission_manager: PermissionManager,
        memory: MemoryStore | None = None,
        clipboard: Any | None = None,
    ) -> None:
        self.permission_manager = permission_manager
        self.memory = memory
        self.clipboard = clipboard
        self._tools: dict[str, BaseTool] = {}
        self._register_defaults()

    def _register_defaults(self) -> None:
        default_tools: list[BaseTool] = [
            LaunchAppTool(),
            ListWindowsTool(),
            FocusWindowTool(),
            CloseWindowTool(),
            GetActiveWindowTextTool(),
            InteractWithWindowTool(),
            CaptureScreenTool(),
            GetClipboardTool(self.clipboard),
            SetClipboardTool(self.clipboard),
            GetSystemInfoTool(),
            OpenUrlTool(),
        ]
        if self.memory is not None:
            default_tools.extend(
                [
                    RememberFactTool(self.memory),
                    ForgetFactTool(self.memory),
                    RecallFactsTool(self.memory),
                ]
            )
        for tool in default_tools:
            self.register(tool)

    def register(self, tool: BaseTool) -> None:
        from jsonschema import Draft202012Validator

        if not isinstance(tool, BaseTool) or not tool.name:
            raise ValueError("A registered tool must be a BaseTool with a valid name.")
        if tool.name in self._tools:
            raise ValueError(f"Tool name '{tool.name}' is already registered.")
        schema = dict(tool.parameters_schema)
        schema.setdefault("additionalProperties", False)
        Draft202012Validator.check_schema(schema)
        self._tools[tool.name] = tool

    def get(self, name: str) -> BaseTool | None:
        return self._tools.get(name)

    def list_tools(self) -> list[BaseTool]:
        return list(self._tools.values())

    def get_gemini_declarations(self) -> list[dict[str, Any]]:
        declarations: list[dict[str, Any]] = []
        for tool in self._tools.values():
            declaration = tool.to_gemini_declaration()
            declarations.append(self._gemini_compatible_declaration(declaration))
        return declarations

    @classmethod
    def _gemini_compatible_declaration(cls, declaration: dict[str, Any]) -> dict[str, Any]:
        """Translate JSON Schema object strictness to Gemini's schema field."""
        converted = dict(declaration)
        schema = converted.get("parameters")
        if isinstance(schema, dict):
            converted["parameters"] = cls._convert_schema(schema)
        return converted

    @classmethod
    def _convert_schema(cls, schema: dict[str, Any]) -> dict[str, Any]:
        converted: dict[str, Any] = {}
        for key, value in schema.items():
            if key == "additionalProperties":
                if value is not False:
                    converted[key] = value
            elif key in {"properties", "$defs", "definitions"} and isinstance(value, dict):
                converted["properties" if key == "properties" else key] = {
                    name: cls._convert_schema(nested) if isinstance(nested, dict) else nested
                    for name, nested in value.items()
                }
            elif key == "items" and isinstance(value, dict):
                converted[key] = cls._convert_schema(value)
            elif key == "type" and isinstance(value, list):
                non_null = [item for item in value if item != "null"]
                converted[key] = non_null[0] if len(non_null) == 1 else value
                if len(non_null) != len(value):
                    converted["nullable"] = True
            else:
                converted[key] = value
        return converted

    async def execute_tool(
        self,
        name: str,
        arguments: dict[str, Any] | None = None,
        *,
        session_id: str | None = None,
    ) -> ToolResult:
        tool = self.get(name)
        if tool is None:
            return ToolResult(success=False, output=f"ابزاری با نام '{name}' یافت نشد.")

        if arguments is not None and not isinstance(arguments, dict):
            return ToolResult(success=False, output=f"Invalid arguments for tool '{name}'.")
        args = dict(arguments or {})
        try:
            validation_error = tool.validate_arguments(args)
        except Exception as exc:
            logger.error("Tool schema validation failed for '%s' (%s)", name, type(exc).__name__)
            return ToolResult(success=False, output=f"Tool '{name}' has an invalid input schema.")
        if validation_error:
            return ToolResult(success=False, output=validation_error)

        allowed = await self.permission_manager.authorize(
            tool_name=tool.name,
            description=tool.description,
            arguments=args,
        )
        if not allowed:
            return ToolResult(
                success=False,
                output=f"اجرای ابزار '{tool.name}' توسط کاربر یا سیاست امنیتی رد شد.",
            )

        if name == "capture_screen":
            args["_session_id"] = session_id or "default"
        logger.info("Executing tool '%s'", name)
        try:
            return await asyncio.wait_for(tool.execute(**args), timeout=30.0)
        except asyncio.TimeoutError:
            logger.warning("Tool '%s' exceeded its execution timeout", name)
            return ToolResult(
                success=False, output=f"Tool '{name}' exceeded the 30-second timeout."
            )
        except (TypeError, ValueError) as exc:
            logger.warning("Invalid arguments for tool '%s' (%s)", name, type(exc).__name__)
            return ToolResult(success=False, output=f"Invalid arguments for tool '{name}'.")
        except Exception as exc:
            logger.warning("Tool '%s' failed (%s)", name, type(exc).__name__)
            return ToolResult(
                success=False,
                output=f"Tool '{name}' failed safely: {type(exc).__name__}.",
            )


def create_default_registry(
    permission_manager: PermissionManager,
    memory: MemoryStore | None = None,
    clipboard: Any | None = None,
) -> ToolRegistry:
    return ToolRegistry(permission_manager, memory, clipboard)
