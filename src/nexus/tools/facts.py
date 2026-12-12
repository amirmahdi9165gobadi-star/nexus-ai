"""AI-facing long-term memory tools."""

from __future__ import annotations
from typing import Any
from nexus.memory.store import MemoryStore
from nexus.tools.base import BaseTool, ToolResult


class RememberFactTool(BaseTool):
    name = "remember_fact"
    description = "Remember a useful user preference or fact across future chats."
    requires_confirmation = False
    parameters_schema = {
        "type": "object",
        "properties": {
            "key": {"type": "string"},
            "value": {"type": "string"},
            "category": {"type": "string"},
        },
        "required": ["key", "value"],
    }

    def __init__(self, memory: MemoryStore) -> None:
        self.memory = memory

    async def execute(
        self, key: str, value: str, category: str = "general", **kwargs: Any
    ) -> ToolResult:
        try:
            self.memory.set_fact(key, value, category)
            return ToolResult(success=True, output=f"Remembered: {key}.")
        except ValueError as exc:
            return ToolResult(success=False, output=str(exc))


class ForgetFactTool(BaseTool):
    name = "forget_fact"
    description = "Forget a previously saved user fact by its exact key."
    requires_confirmation = False
    parameters_schema = {
        "type": "object",
        "properties": {"key": {"type": "string"}},
        "required": ["key"],
    }

    def __init__(self, memory: MemoryStore) -> None:
        self.memory = memory

    async def execute(self, key: str, **kwargs: Any) -> ToolResult:
        deleted = self.memory.delete_fact(key)
        return ToolResult(
            success=deleted,
            output="Fact forgotten." if deleted else "No saved fact matched that key.",
        )


class RecallFactsTool(BaseTool):
    name = "recall_facts"
    description = "Recall saved facts and preferences, optionally filtering by a query."
    requires_confirmation = False
    parameters_schema = {"type": "object", "properties": {"query": {"type": "string"}}}

    def __init__(self, memory: MemoryStore) -> None:
        self.memory = memory

    async def execute(self, query: str = "", **kwargs: Any) -> ToolResult:
        facts = self.memory.get_fact_records(query or None)
        data = {
            fact.key: {
                "value": fact.value,
                "category": fact.category,
                "updated_at": fact.updated_at,
            }
            for fact in facts
        }
        return ToolResult(
            success=True,
            output="No saved facts."
            if not facts
            else "\n".join(f"{fact.key}: {fact.value} ({fact.category})" for fact in facts),
            data={"facts": data},
        )
