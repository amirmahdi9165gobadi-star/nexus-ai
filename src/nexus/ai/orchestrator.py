"""Core AI orchestration loop connecting LLM, tools, permissions, and memory."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from nexus.ai.base import AIProvider, ToolCall
from nexus.memory.store import MemoryStore
from nexus.security.permissions import PermissionLevel, PermissionManager
from nexus.tools.registry import ToolRegistry

ConfirmCallback = Callable[[str, dict[str, Any]], Awaitable[bool]]

DEFAULT_SYSTEM_INSTRUCTION = (
    "You are NEXUS AI, a helpful local desktop assistant for Windows. "
    "Use the available tools accurately when the user asks to inspect the screen, "
    "manage windows, or launch applications. Be concise and clear."
)


@dataclass(slots=True)
class OrchestratorResult:
    """Result returned after completing an orchestrator turn."""

    reply: str
    tool_events: list[dict[str, Any]] = field(default_factory=list)


class Orchestrator:
    """Executes multi-step reasoning and tool-calling turns."""

    def __init__(
        self,
        provider: AIProvider,
        registry: ToolRegistry,
        permissions: PermissionManager,
        memory: MemoryStore,
        system_instruction: str = DEFAULT_SYSTEM_INSTRUCTION,
        max_iterations: int = 8,
    ) -> None:
        self.provider = provider
        self.registry = registry
        self.permissions = permissions
        self.memory = memory
        self.system_instruction = system_instruction
        self.max_iterations = max_iterations

    async def handle_message(
        self,
        user_message: str,
        session_id: str = "default",
        confirm_callback: ConfirmCallback | None = None,
    ) -> OrchestratorResult:
        """Process a user message, run any required tool calls, and store history."""
        self.memory.add_message(session_id=session_id, role="user", content=user_message)

        history = self.memory.get_recent_messages(session_id=session_id, limit=20)
        messages: list[dict[str, Any]] = [
            {"role": item["role"], "content": item["content"]} for item in history
        ]

        tool_schemas = self.registry.get_schemas()
        tool_events: list[dict[str, Any]] = []

        for _ in range(self.max_iterations):
            response = await self.provider.generate(
                messages=messages,
                tools=tool_schemas or None,
                system_instruction=self.system_instruction,
            )

            if not response.tool_calls:
                reply = response.text or "Done."
                self.memory.add_message(session_id=session_id, role="assistant", content=reply)
                return OrchestratorResult(reply=reply, tool_events=tool_events)

            model_parts: list[dict[str, Any]] = []
            if response.text:
                model_parts.append({"text": response.text})
            for tc in response.tool_calls:
                model_parts.append(
                    {"function_call": {"name": tc.name, "args": tc.arguments}}
                )
            messages.append({"role": "model", "parts": model_parts})

            response_parts: list[dict[str, Any]] = []
            for tc in response.tool_calls:
                event = await self._execute_tool_call(tc, confirm_callback)
                tool_events.append(event)
                response_parts.append(
                    {
                        "function_response": {
                            "name": tc.name,
                            "response": event["result"],
                        }
                    }
                )
            messages.append({"role": "user", "parts": response_parts})

        fallback = "Reached maximum tool-calling iterations without a final response."
        self.memory.add_message(session_id=session_id, role="assistant", content=fallback)
        return OrchestratorResult(reply=fallback, tool_events=tool_events)

    async def _execute_tool_call(
        self,
        tool_call: ToolCall,
        confirm_callback: ConfirmCallback | None,
    ) -> dict[str, Any]:
        """Validate permissions and execute a single tool call."""
        tool = self.registry.get(tool_call.name)
        if tool is None:
            return {
                "tool": tool_call.name,
                "arguments": tool_call.arguments,
                "status": "error",
                "result": {"success": False, "error": f"Unknown tool: {tool_call.name}"},
            }

        level = self.permissions.check(tool_call.name)
        if level == PermissionLevel.DENY:
            return {
                "tool": tool_call.name,
                "arguments": tool_call.arguments,
                "status": "denied",
                "result": {"success": False, "error": f"Permission denied for {tool_call.name}"},
            }

        if level == PermissionLevel.ASK:
            approved = True
            if confirm_callback is not None:
                approved = await confirm_callback(tool_call.name, tool_call.arguments)
            if not approved:
                return {
                    "tool": tool_call.name,
                    "arguments": tool_call.arguments,
                    "status": "cancelled",
                    "result": {"success": False, "error": "User declined tool execution."},
                }

        result = await self.registry.execute(tool_call.name, **tool_call.arguments)
        return {
            "tool": tool_call.name,
            "arguments": tool_call.arguments,
            "status": "ok" if result.success else "error",
            "result": {
                "success": result.success,
                "data": result.data,
                "error": result.error,
            },
        }
