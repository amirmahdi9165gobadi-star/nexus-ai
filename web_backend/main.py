from __future__ import annotations

import asyncio
import json
import secrets
import threading
import time
from collections import defaultdict, deque
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from web_backend.adapter import GeminiWebAdapter
from web_backend.config import Settings, get_settings
from web_backend.storage import ConversationStorage, validate_conversation_id

FRONTEND_DIR = Path(__file__).resolve().parent.parent / "web_frontend"
_bearer_scheme = HTTPBearer(auto_error=False)


class InMemoryRateLimiter:
    def __init__(self, max_requests: int = 30, window_seconds: int = 60) -> None:
        self.max_requests = max(1, max_requests)
        self.window_seconds = max(1, window_seconds)
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def allow(self, key: str) -> bool:
        now = time.monotonic()
        cutoff = now - self.window_seconds
        with self._lock:
            bucket = self._hits[key]
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()
            if len(bucket) >= self.max_requests:
                return False
            bucket.append(now)
            return True


class ChatStreamRequest(BaseModel):
    conversation_id: str = Field(default="default", min_length=1, max_length=128)
    message: str = Field(..., min_length=1, max_length=8000)
    system_instruction: str | None = Field(default=None, max_length=2000)


def _format_sse(payload: dict[str, Any]) -> str:
    return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"


def create_app(
    settings: Settings | None = None,
    adapter: Any | None = None,
    storage: ConversationStorage | None = None,
) -> FastAPI:
    cfg = settings or get_settings()
    owns_storage = storage is None
    owns_adapter = adapter is None
    conv_storage = storage or ConversationStorage(db_path=cfg.get_sqlite_path())
    llm_adapter = adapter or GeminiWebAdapter(
        api_key=cfg.gemini_api_key or None,
        model_name=cfg.gemini_model,
    )
    rate_limiter = InMemoryRateLimiter(
        max_requests=cfg.rate_limit_requests,
        window_seconds=cfg.rate_limit_window_seconds,
    )

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        yield
        if owns_adapter and hasattr(llm_adapter, "close"):
            await llm_adapter.close()
        if owns_storage:
            conv_storage.close()

    app = FastAPI(title="Nexus AI Web API", version="0.1.0", lifespan=lifespan)
    app.state.settings = cfg
    app.state.storage = conv_storage
    app.state.adapter = llm_adapter
    app.state.rate_limiter = rate_limiter

    app.add_middleware(
        CORSMiddleware,
        allow_origins=cfg.get_allowed_origins(),
        allow_credentials=True,
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type"],
    )

    def require_auth(
        credentials: HTTPAuthorizationCredentials | None = Depends(_bearer_scheme),
    ) -> None:
        expected = cfg.web_admin_token.strip()
        if not expected:
            return
        if credentials is None or credentials.scheme.lower() != "bearer":
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Missing Bearer token",
            )
        if not secrets.compare_digest(credentials.credentials, expected):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid Bearer token",
            )

    def check_rate_limit(request: Request) -> None:
        client_ip = request.client.host if request.client else "unknown"
        if not rate_limiter.allow(client_ip):
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Rate limit exceeded",
            )

    @app.get("/api/health")
    async def health() -> dict[str, str]:
        return {"status": "ok", "model": cfg.gemini_model}

    @app.get(
        "/api/conversations/{conversation_id}/messages",
        dependencies=[Depends(require_auth), Depends(check_rate_limit)],
    )
    async def get_conversation_messages(conversation_id: str) -> dict[str, Any]:
        try:
            conv_id = validate_conversation_id(conversation_id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        messages = await asyncio.to_thread(conv_storage.get_messages, conv_id)
        return {"conversation_id": conv_id, "messages": messages}

    @app.post(
        "/api/chat/stream",
        dependencies=[Depends(require_auth), Depends(check_rate_limit)],
    )
    async def chat_stream(payload: ChatStreamRequest) -> StreamingResponse:
        try:
            conv_id = validate_conversation_id(payload.conversation_id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        history = await asyncio.to_thread(conv_storage.get_history_for_adapter, conv_id)
        await asyncio.to_thread(conv_storage.add_message, conv_id, "user", payload.message)

        queue: asyncio.Queue[str | None] = asyncio.Queue()

        def on_text(chunk: str) -> None:
            queue.put_nowait(_format_sse({"type": "chunk", "text": chunk}))

        async def produce() -> None:
            try:
                full_text = await llm_adapter.stream_reply(
                    prompt=payload.message,
                    history=history,
                    system_instruction=payload.system_instruction,
                    on_text=on_text,
                )
                await asyncio.to_thread(
                    conv_storage.add_message,
                    conv_id,
                    "assistant",
                    full_text,
                )
                await queue.put(
                    _format_sse(
                        {
                            "type": "done",
                            "conversation_id": conv_id,
                            "text": full_text,
                        }
                    )
                )
            except Exception as exc:  # noqa: BLE001
                await queue.put(_format_sse({"type": "error", "detail": str(exc)}))
            finally:
                await queue.put(None)

        task = asyncio.create_task(produce())

        async def event_generator():
            try:
                while True:
                    item = await queue.get()
                    if item is None:
                        break
                    yield item
            finally:
                if not task.done():
                    task.cancel()

        return StreamingResponse(
            event_generator(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )

    if FRONTEND_DIR.is_dir():
        app.mount("/", StaticFiles(directory=str(FRONTEND_DIR), html=True), name="frontend")

    return app


app = create_app()
