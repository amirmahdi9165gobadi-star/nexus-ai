"""FastAPI backend server exposing NEXUS AI orchestration and health endpoints."""

from __future__ import annotations

from typing import Any

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

from nexus.ai.gemini_provider import GeminiProvider
from nexus.ai.orchestrator import Orchestrator
from nexus.memory.store import MemoryStore
from nexus.security.vault import SecretVault
from nexus.tools.registry import ToolRegistry


class ChatRequest(BaseModel):
    """Payload for sending a user message to the orchestrator."""

    message: str = Field(..., min_length=1)
    session_id: str = Field(default="default")


class ChatResponse(BaseModel):
    """Response returned from the /chat endpoint."""

    reply: str
    tool_events: list[dict[str, Any]] = Field(default_factory=list)


class ApiKeyRequest(BaseModel):
    """Payload for storing the Gemini API key in the OS vault."""

    api_key: str = Field(..., min_length=1)


def create_app(
    orchestrator: Orchestrator,
    provider: GeminiProvider,
    registry: ToolRegistry,
    memory: MemoryStore,
    vault: SecretVault,
) -> FastAPI:
    """Create and configure the FastAPI application instance."""
    app = FastAPI(title="NEXUS AI Backend", version="0.1.0")

    @app.get("/health")
    async def health() -> dict[str, Any]:
        provider_ready = await provider.health_check()
        return {
            "status": "ok",
            "provider_ready": provider_ready,
            "tools_count": len(registry.list_tools()),
        }

    @app.get("/tools")
    async def list_tools() -> dict[str, Any]:
        return {"tools": registry.get_schemas()}

    @app.get("/memory/{session_id}")
    async def get_history(session_id: str, limit: int = 20) -> dict[str, Any]:
        messages = memory.get_recent_messages(session_id=session_id, limit=limit)
        return {"session_id": session_id, "messages": messages}

    @app.post("/settings/api-key")
    async def set_api_key(payload: ApiKeyRequest) -> dict[str, str]:
        vault.set_secret("gemini_api_key", payload.api_key)
        provider.set_api_key(payload.api_key)
        return {"status": "saved"}

    @app.post("/chat", response_model=ChatResponse)
    async def chat(payload: ChatRequest) -> ChatResponse:
        if not await provider.health_check():
            raise HTTPException(
                status_code=400,
                detail="Gemini API key is not configured.",
            )
        result = await orchestrator.handle_message(
            user_message=payload.message,
            session_id=payload.session_id,
        )
        return ChatResponse(reply=result.reply, tool_events=result.tool_events)

    return app
