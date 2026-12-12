from __future__ import annotations

from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from nexus.backend.server import create_app


class MockOrchestrator:
    async def process_message(self, message: str, session_id: str | None = None):
        return {"reply": f"mock: {message}", "tools_used": []}


def test_health_and_chat_endpoints() -> None:
    client = TestClient(create_app(MockOrchestrator(), api_token="unit-test-local-token"))
    health = client.get("/health")
    assert health.status_code == 200
    assert health.json()["status"] == "ok"
    response = client.post(
        "/chat",
        json={"message": "hello"},
        headers={"Authorization": "Bearer unit-test-local-token"},
    )
    assert response.status_code == 200
    assert response.json() == {"reply": "mock: hello", "tools_used": []}
    assert client.post("/chat", json={"message": "   "}).status_code == 422
    assert client.post("/chat", json={"message": "hello", "unexpected": True}).status_code == 422


def test_chat_requires_local_bearer_token_and_can_be_disabled() -> None:
    protected = TestClient(create_app(MockOrchestrator(), api_token="expected-token"))
    assert protected.post("/chat", json={"message": "hello"}).status_code == 401
    assert (
        protected.post(
            "/chat",
            json={"message": "hello"},
            headers={"Authorization": "Bearer wrong-token"},
        ).status_code
        == 401
    )
    disabled = TestClient(create_app(MockOrchestrator()))
    assert (
        disabled.post(
            "/chat",
            json={"message": "hello"},
            headers={"Authorization": "Bearer whatever"},
        ).status_code
        == 503
    )


def test_websocket_chat_validates_messages_and_returns_results() -> None:
    client = TestClient(create_app(MockOrchestrator(), api_token="unit-test-local-token"))
    with client.websocket_connect(
        "/ws",
        headers={
            "origin": "http://localhost:8765",
            "authorization": "Bearer unit-test-local-token",
        },
    ) as socket:
        socket.send_json({"message": "hello", "session_id": "test-session"})
        assert socket.receive_json() == {
            "type": "assistant_reply",
            "reply": "mock: hello",
            "tools_used": [],
        }
        socket.send_json({"message": "   "})
        assert socket.receive_json() == {"type": "error", "detail": "Invalid chat request."}


def test_websocket_rejects_non_loopback_origin() -> None:
    client = TestClient(create_app(MockOrchestrator(), api_token="unit-test-local-token"))
    try:
        with client.websocket_connect(
            "/ws",
            headers={
                "origin": "https://attacker.example",
                "authorization": "Bearer unit-test-local-token",
            },
        ):
            raise AssertionError("Non-loopback origin should be rejected before accept")
    except WebSocketDisconnect as exc:
        assert exc.code == 1008
