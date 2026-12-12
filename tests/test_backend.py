from __future__ import annotations
from fastapi.testclient import TestClient
from nexus.backend.server import create_app


class MockOrchestrator:
    async def process_message(self, message: str, session_id: str | None = None):
        return {"reply": f"mock: {message}", "tools_used": []}


def test_health_and_chat_endpoints() -> None:
    client = TestClient(create_app(MockOrchestrator()))
    health = client.get("/health")
    assert health.status_code == 200
    assert health.json()["status"] == "ok"
    response = client.post("/chat", json={"message": "hello"})
    assert response.status_code == 200
    assert response.json() == {"reply": "mock: hello", "tools_used": []}
