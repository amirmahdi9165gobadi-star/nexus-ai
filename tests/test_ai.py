from __future__ import annotations

import asyncio
import base64
from pathlib import Path
from types import SimpleNamespace

import pytest
from google.genai import types

from nexus.ai.gemini_provider import GeminiProvider
from nexus.ai.orchestrator import AIOrchestrator
from nexus.memory.store import MemoryStore
from nexus.security.permissions import PermissionManager, PermissionPolicy
from nexus.tools.base import BaseTool, ToolResult
from nexus.tools.facts import ForgetFactTool, RecallFactsTool, RememberFactTool
from nexus.tools.registry import ToolRegistry


class ImageTool(BaseTool):
    name = "image_test"
    description = "Return an image for model analysis."
    requires_confirmation = False
    parameters_schema = {"type": "object", "properties": {}}

    async def execute(self, **kwargs) -> ToolResult:
        return ToolResult(
            success=True,
            output="image ready",
            image_base64=base64.b64encode(b"tiny image").decode(),
            image_mime_type="image/jpeg",
        )


class MockProvider:
    def __init__(self, responses) -> None:
        self.responses = list(responses)
        self.contents_seen = []
        self.instructions = []

    async def generate_turn(self, contents, tool_declarations, system_instruction=None):
        self.contents_seen.append(contents)
        self.instructions.append(system_instruction)
        return self.responses.pop(0)

    def build_image_part(self, image_base64, mime_type):
        return GeminiProvider.build_image_part(image_base64, mime_type)


def function_response(name: str, args: dict | None = None):
    part = types.Part(function_call=types.FunctionCall(name=name, args=args or {}))
    content = types.Content(role="model", parts=[part])
    return SimpleNamespace(candidates=[SimpleNamespace(content=content)], text="")


def text_response(text: str):
    content = types.Content(role="model", parts=[types.Part.from_text(text=text)])
    return SimpleNamespace(candidates=[SimpleNamespace(content=content)], text=text)


@pytest.mark.asyncio
async def test_orchestrator_tool_loop_image_context_and_facts(tmp_path: Path) -> None:
    memory = MemoryStore(tmp_path / "nexus.db")
    memory.set_fact("city", "Dallas", "location")
    permissions = PermissionManager(tmp_path / "permissions.json")
    permissions.set_policy("image_test", PermissionPolicy.ALLOW)
    registry = ToolRegistry(permissions, memory)
    registry.register(ImageTool())
    provider = MockProvider([function_response("image_test"), text_response("The image is ready.")])
    orchestrator = AIOrchestrator(provider, registry, memory, max_iterations=3)
    result = await orchestrator.process_message("What is in this picture in Dallas?")
    assert result == {"reply": "The image is ready.", "tools_used": ["image_test"]}
    assert "Dallas" in provider.instructions[0]
    assert any(
        part.inline_data is not None
        for content in provider.contents_seen[1]
        for part in (content.parts or [])
    )
    assert [m.role for m in memory.get_recent_messages()] == ["user", "assistant"]
    memory.close()


@pytest.mark.asyncio
async def test_orchestrator_emits_text_callback_for_non_streaming_provider(
    tmp_path: Path,
) -> None:
    memory = MemoryStore(tmp_path / "nexus.db")
    permissions = PermissionManager(tmp_path / "permissions.json")
    provider = MockProvider([text_response("Incremental output")])
    orchestrator = AIOrchestrator(provider, ToolRegistry(permissions), memory)
    deltas: list[str] = []
    result = await orchestrator.process_message("Say something", on_text=deltas.append)
    assert result["reply"] == "Incremental output"
    assert deltas == ["Incremental output"]
    memory.close()


@pytest.mark.asyncio
async def test_orchestrator_propagates_request_cancellation(tmp_path: Path) -> None:
    class BlockingProvider:
        def __init__(self) -> None:
            self.started = asyncio.Event()

        async def generate_turn(self, contents, tool_declarations, system_instruction=None):
            self.started.set()
            await asyncio.Event().wait()

    memory = MemoryStore(tmp_path / "nexus.db")
    provider = BlockingProvider()
    orchestrator = AIOrchestrator(
        provider, ToolRegistry(PermissionManager(tmp_path / "p.json")), memory
    )
    request = asyncio.create_task(orchestrator.process_message("Cancel me"))
    await asyncio.wait_for(provider.started.wait(), timeout=1.0)
    request.cancel()
    with pytest.raises(asyncio.CancelledError):
        await request
    memory.close()


@pytest.mark.asyncio
async def test_orchestrator_max_iteration_guard(tmp_path: Path) -> None:
    memory = MemoryStore(tmp_path / "nexus.db")
    permissions = PermissionManager(tmp_path / "permissions.json")
    permissions.set_policy("image_test", PermissionPolicy.ALLOW)
    registry = ToolRegistry(permissions)
    registry.register(ImageTool())
    provider = MockProvider([function_response("image_test")])
    orchestrator = AIOrchestrator(provider, registry, memory, max_iterations=1)
    result = await orchestrator.process_message("run")
    assert "maximum" in result["reply"].lower() or "حداکثر" in result["reply"]
    assert len(provider.contents_seen) == 1
    memory.close()


@pytest.mark.asyncio
async def test_memory_tools_round_trip_facts(tmp_path: Path) -> None:
    memory = MemoryStore(tmp_path / "nexus.db")
    remembered = await RememberFactTool(memory).execute(
        key="preferred_language", value="Persian", category="preference"
    )
    assert remembered.success
    recalled = await RecallFactsTool(memory).execute(query="language")
    assert recalled.success and recalled.data["facts"]["preferred_language"]["value"] == "Persian"
    forgotten = await ForgetFactTool(memory).execute(key="preferred_language")
    assert forgotten.success and memory.get_all_facts() == {}
    memory.close()


@pytest.mark.asyncio
async def test_gemini_provider_streams_deltas_and_returns_complete_response() -> None:
    chunks = [
        types.GenerateContentResponse(
            candidates=[
                types.Candidate(
                    content=types.Content(role="model", parts=[types.Part.from_text(text="Hello ")])
                )
            ]
        ),
        types.GenerateContentResponse(
            candidates=[
                types.Candidate(
                    content=types.Content(role="model", parts=[types.Part.from_text(text="world")])
                )
            ]
        ),
    ]

    class Models:
        async def generate_content_stream(self, **kwargs):
            for chunk in chunks:
                yield chunk

    provider = object.__new__(GeminiProvider)
    provider.client = SimpleNamespace(aio=SimpleNamespace(models=Models()))
    provider.model_name = "gemini-test"
    provider.timeout_seconds = 5.0
    provider._active_requests = 0
    provider._retired_clients = []
    deltas: list[str] = []
    response = await provider.generate_turn_stream([], [], on_text=deltas.append)
    assert deltas == ["Hello ", "world"]
    assert response.text == "Hello world"


@pytest.mark.asyncio
async def test_gemini_provider_live_key_reload_is_loop_safe() -> None:
    first_key = "AIzaSyUnitTestKey123456789012345"
    second_key = "AIzaSyReplacementKey12345678901234"
    provider = GeminiProvider(first_key, model_name="gemini-test")
    previous_client = provider.client
    await provider.reload_api_key(second_key, model_name="gemini-replacement")
    assert provider.client is not previous_client
    assert provider.model_name == "gemini-replacement"
    await provider.close()
