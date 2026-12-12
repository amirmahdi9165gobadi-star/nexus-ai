"""Loopback-only HTTP and WebSocket adapter for the desktop orchestrator."""

from __future__ import annotations

import asyncio
import ipaddress
import json
import logging
import secrets
from urllib.parse import urlsplit

from fastapi import FastAPI, Header, HTTPException, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError
from typing import Annotated

from nexus.ai.orchestrator import AIOrchestrator
from nexus.config import config

logger = logging.getLogger("nexus.backend.server")
ChatText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=20_000)]
SessionId = Annotated[str | None, Field(max_length=128)]
MAX_CONCURRENT_CHAT_REQUESTS = 4


class ChatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    message: ChatText
    session_id: SessionId = None


class ChatResponse(BaseModel):
    reply: str
    tools_used: list[str] = Field(default_factory=list)


def _is_loopback_origin(origin: str) -> bool:
    try:
        parsed = urlsplit(origin)
        host = parsed.hostname
        if parsed.scheme not in {"http", "https"} or not host:
            return False
        return host.casefold() == "localhost" or ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _request_timeout_seconds() -> float:
    return max(30.0, config.request_timeout_seconds * (config.max_tool_iterations + 1))


def _has_valid_bearer(authorization: str | None, api_token: str | None) -> bool:
    if not api_token or not authorization:
        return False
    scheme, separator, supplied = authorization.partition(" ")
    return bool(
        separator and scheme.casefold() == "bearer" and secrets.compare_digest(supplied, api_token)
    )


def create_app(orchestrator: AIOrchestrator, api_token: str | None = None) -> FastAPI:
    app = FastAPI(title=config.app_name, version=config.version)
    app.state.chat_semaphore = asyncio.Semaphore(MAX_CONCURRENT_CHAT_REQUESTS)

    @app.get("/health")
    async def health_check() -> dict[str, str]:
        return {"status": "ok", "app": config.app_name, "version": config.version}

    @app.post("/chat", response_model=ChatResponse)
    async def chat_endpoint(
        req: ChatRequest,
        authorization: Annotated[str | None, Header()] = None,
    ) -> ChatResponse:
        if not api_token:
            raise HTTPException(status_code=503, detail="The local API is disabled.")
        if not _has_valid_bearer(authorization, api_token):
            raise HTTPException(
                status_code=401,
                detail="A valid local API bearer token is required.",
                headers={"WWW-Authenticate": "Bearer"},
            )
        try:
            async with app.state.chat_semaphore:
                async with asyncio.timeout(_request_timeout_seconds()):
                    result = await orchestrator.process_message(req.message, req.session_id)
            return ChatResponse(
                reply=result["reply"],
                tools_used=result.get("tools_used", []),
            )
        except TimeoutError as exc:
            raise HTTPException(status_code=504, detail="The chat request timed out.") from exc
        except Exception as exc:
            logger.error("Chat request failed (%s)", type(exc).__name__)
            raise HTTPException(
                status_code=500, detail="The chat request could not be completed."
            ) from exc

    @app.websocket("/ws")
    async def websocket_endpoint(websocket: WebSocket) -> None:
        if not api_token:
            await websocket.close(code=1008, reason="The local API is disabled")
            return
        if not _has_valid_bearer(websocket.headers.get("authorization"), api_token):
            await websocket.close(code=1008, reason="A valid bearer token is required")
            return
        origin = websocket.headers.get("origin")
        if origin and not _is_loopback_origin(origin):
            await websocket.close(code=1008, reason="Only loopback browser origins are allowed")
            return
        await websocket.accept()
        try:
            while True:
                raw = await websocket.receive_text()
                if len(raw) > 24_000:
                    await websocket.send_json({"type": "error", "detail": "Message is too large."})
                    continue
                try:
                    payload = json.loads(raw)
                    request = ChatRequest.model_validate(payload)
                except (json.JSONDecodeError, ValidationError, TypeError):
                    await websocket.send_json({"type": "error", "detail": "Invalid chat request."})
                    continue
                try:
                    async with app.state.chat_semaphore:
                        async with asyncio.timeout(_request_timeout_seconds()):
                            result = await orchestrator.process_message(
                                request.message, request.session_id
                            )
                except TimeoutError:
                    await websocket.send_json(
                        {"type": "error", "detail": "The chat request timed out."}
                    )
                    continue
                await websocket.send_json(
                    {
                        "type": "assistant_reply",
                        "reply": result["reply"],
                        "tools_used": result.get("tools_used", []),
                    }
                )
        except WebSocketDisconnect:
            logger.info("Local WebSocket client disconnected")
        except Exception as exc:
            logger.error("WebSocket request failed (%s)", type(exc).__name__)
            try:
                await websocket.close(code=1011, reason="Internal chat error")
            except RuntimeError:
                pass

    return app
