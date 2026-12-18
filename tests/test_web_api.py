from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path

from fastapi.testclient import TestClient

from web_backend.config import Settings
from web_backend.main import create_app
from web_backend.storage import ConversationStorage


class FakeAdapter:
    async def stream_reply(
        self,
        prompt: str,
        history: list[dict[str, str]] | None = None,
        system_instruction: str | None = None,
        on_text: Callable[[str], None] | None = None,
    ) -> str:
        chunks = ["Hello, ", f"echo: {prompt}"]
        for chunk in chunks:
            if on_text is not None:
                on_text(chunk)
        return "".join(chunks)

    async def close(self) -> None:
        return None


def _build_client(
    tmp_path: Path,
    rate_limit_requests: int = 30,
) -> TestClient:
    db_file = tmp_path / "test_web.db"
    settings = Settings(
        GEMINI_API_KEY="fake-key",
        WEB_ADMIN_TOKEN="secret-token",
        ALLOWED_ORIGINS="http://localhost:3000",
        DATABASE_URL=f"sqlite:///{db_file}",
        RATE_LIMIT_REQUESTS=rate_limit_requests,
        RATE_LIMIT_WINDOW_SECONDS=60,
    )
    storage = ConversationStorage(db_path=str(db_file))
    app = create_app(settings=settings, adapter=FakeAdapter(), storage=storage)
    return TestClient(app)


def test_health_endpoint(tmp_path: Path) -> None:
    with _build_client(tmp_path) as client:
        res = client.get("/api/health")
        assert res.status_code == 200
        data = res.json()
        assert data["status"] == "ok"


def test_bearer_auth_required(tmp_path: Path) -> None:
    with _build_client(tmp_path) as client:
        res_missing = client.get("/api/conversations/conv-1/messages")
        assert res_missing.status_code == 401

        res_wrong = client.get(
            "/api/conversations/conv-1/messages",
            headers={"Authorization": "Bearer wrong-token"},
        )
        assert res_wrong.status_code == 401

        res_ok = client.get(
            "/api/conversations/conv-1/messages",
            headers={"Authorization": "Bearer secret-token"},
        )
        assert res_ok.status_code == 200
        assert res_ok.json() == {"conversation_id": "conv-1", "messages": []}


def test_chat_stream_and_history_persistence(tmp_path: Path) -> None:
    headers = {"Authorization": "Bearer secret-token"}
    with _build_client(tmp_path) as client:
        with client.stream(
            "POST",
            "/api/chat/stream",
            headers=headers,
            json={"conversation_id": "demo-1", "message": "Hi Nexus"},
        ) as res:
            assert res.status_code == 200
            body = "".join(res.iter_text())

        events = [
            json.loads(line[6:])
            for line in body.splitlines()
            if line.startswith("data: ")
        ]
        chunk_text = "".join(e["text"] for e in events if e["type"] == "chunk")
        assert chunk_text == "Hello, echo: Hi Nexus"
        assert any(e["type"] == "done" for e in events)

        hist_res = client.get("/api/conversations/demo-1/messages", headers=headers)
        assert hist_res.status_code == 200
        msgs = hist_res.json()["messages"]
        assert [m["role"] for m in msgs] == ["user", "assistant"]
        assert msgs[0]["content"] == "Hi Nexus"
        assert msgs[1]["content"] == "Hello, echo: Hi Nexus"


def test_cors_and_rate_limiting(tmp_path: Path) -> None:
    headers = {
        "Authorization": "Bearer secret-token",
        "Origin": "http://localhost:3000",
    }
    with _build_client(tmp_path, rate_limit_requests=2) as client:
        r1 = client.get("/api/conversations/c1/messages", headers=headers)
        assert r1.status_code == 200
        assert r1.headers.get("access-control-allow-origin") == "http://localhost:3000"

        r2 = client.get("/api/conversations/c1/messages", headers=headers)
        assert r2.status_code == 200

        r3 = client.get("/api/conversations/c1/messages", headers=headers)
        assert r3.status_code == 429


def test_frontend_static_served(tmp_path: Path) -> None:
    with _build_client(tmp_path) as client:
        res = client.get("/")
        assert res.status_code == 200
        assert "Nexus AI" in res.text
