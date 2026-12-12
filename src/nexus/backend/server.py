from __future__ import annotations

import logging
from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, Field, StringConstraints
from typing import Annotated
from nexus.ai.orchestrator import AIOrchestrator
from nexus.config import config

logger = logging.getLogger("nexus.backend.server")


class ChatRequest(BaseModel):
    message: Annotated[str, StringConstraints(min_length=1, max_length=20_000)]
    session_id: str | None = None


class ChatResponse(BaseModel):
    reply: str
    tools_used: list[str] = Field(default_factory=list)


def create_app(orchestrator: AIOrchestrator) -> FastAPI:
    app = FastAPI(title=config.app_name, version=config.version)

    @app.get("/health")
    async def health_check() -> dict[str, str]:
        return {"status": "ok", "app": config.app_name, "version": config.version}

    @app.post("/chat", response_model=ChatResponse)
    async def chat_endpoint(req: ChatRequest) -> ChatResponse:
        try:
            result = await orchestrator.process_message(req.message, req.session_id)
            return ChatResponse(
                reply=result["reply"],
                tools_used=result.get("tools_used", []),
            )
        except Exception as exc:
            logger.error("Chat request failed (%s)", type(exc).__name__)
            raise HTTPException(
                status_code=500, detail="The chat request could not be completed."
            ) from exc

    @app.websocket("/ws")
    async def websocket_endpoint(websocket: WebSocket) -> None:
        await websocket.accept()
        try:
            while True:
                data = await websocket.receive_json()
                prompt = str(data.get("message", "")).strip()
                if not prompt:
                    continue
                result = await orchestrator.process_message(prompt)
                await websocket.send_json(
                    {
                        "type": "assistant_reply",
                        "reply": result["reply"],
                        "tools_used": result.get("tools_used", []),
                    }
                )
        except WebSocketDisconnect:
            logger.info("اتصال WebSocket کلاینت بسته شد.")
        except Exception as exc:
            logger.error("خطای WebSocket: %s", exc)
            await websocket.close(code=1011)

    return app
