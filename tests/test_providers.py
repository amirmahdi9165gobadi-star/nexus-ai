from __future__ import annotations

import asyncio
import json
from typing import Any

import httpx
import pytest
from google.genai import types

from nexus.ai.base import (
    BaseAIProvider,
    ProviderAuthError,
    ProviderInvalidRequestError,
    ProviderRateLimitError,
    ProviderTimeoutError,
    ProviderUnavailableError,
)
from nexus.ai.providers.ollama_provider import OllamaProvider
from nexus.ai.providers.openai_compat_provider import OpenAICompatProvider
from nexus.ai.router import ProviderRouter


def text_response(text: str) -> types.GenerateContentResponse:
    return types.GenerateContentResponse(
        candidates=[
            types.Candidate(
                content=types.Content(role="model", parts=[types.Part.from_text(text=text)])
            )
        ]
    )


class StubProvider(BaseAIProvider):
    def __init__(self, name: str, result: Any = None, error: Exception | None = None) -> None:
        self.name = name
        self.result = result or text_response(name)
        self.error = error
        self.calls = 0
        self.closed = False

    async def generate_turn(self, contents, tool_declarations, system_instruction=None):
        self.calls += 1
        if self.error:
            raise self.error
        return self.result

    async def close(self) -> None:
        self.closed = True


@pytest.mark.asyncio
async def test_openai_compat_normalizes_tool_calls_and_arguments() -> None:
    requested: dict[str, Any] = {}

    async def handler(request: httpx.Request) -> httpx.Response:
        requested.update(json.loads(request.content))
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "role": "assistant",
                            "content": "",
                            "tool_calls": [
                                {
                                    "id": "call-1",
                                    "type": "function",
                                    "function": {
                                        "name": "lookup",
                                        "arguments": '{"query":"weather"}',
                                    },
                                }
                            ],
                        }
                    }
                ]
            },
        )

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    provider = OpenAICompatProvider(
        "https://api.example.test/v1", "test-model", "mock-key", client=client
    )
    try:
        declaration = {
            "name": "lookup",
            "description": "Lookup text",
            "parameters": {
                "type": "object",
                "properties": {"query": {"type": "string"}},
                "required": ["query"],
            },
        }
        response = await provider.generate_turn([], [declaration], "system")
        function_call = response.candidates[0].content.parts[0].function_call
        assert function_call.name == "lookup"
        assert dict(function_call.args) == {"query": "weather"}
        assert requested["messages"][0] == {"role": "system", "content": "system"}
        assert requested["tools"][0]["function"]["name"] == "lookup"
    finally:
        await client.aclose()


@pytest.mark.asyncio
async def test_openai_compat_maps_http_statuses_to_typed_errors() -> None:
    cases = [
        (429, ProviderRateLimitError),
        (401, ProviderAuthError),
        (400, ProviderInvalidRequestError),
        (503, ProviderUnavailableError),
    ]
    for status, expected_error in cases:
        client = httpx.AsyncClient(
            transport=httpx.MockTransport(lambda _request, status=status: httpx.Response(status))
        )
        provider = OpenAICompatProvider(
            "https://api.example.test/v1", "test-model", "mock-key", client=client
        )
        with pytest.raises(expected_error):
            await provider.generate_turn([], [])
        await client.aclose()


def test_openai_compat_rejects_credential_bearing_or_invalid_endpoint_urls() -> None:
    for endpoint in (
        "file:///etc/passwd",
        "https://user:pass@example.test/v1",
        "javascript:alert(1)",
    ):
        with pytest.raises(ValueError):
            OpenAICompatProvider(endpoint, "model", "key")


def test_ollama_defaults_to_loopback_without_api_key() -> None:
    provider = OllamaProvider()
    try:
        assert provider.base_url == "http://127.0.0.1:11434/v1"
        assert provider._api_key is None
        assert "Authorization" not in provider._client.headers
        with pytest.raises(ValueError):
            OllamaProvider(base_url="https://remote.example/v1")
    finally:
        asyncio.run(provider.close())


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "transient_error",
    [
        ProviderRateLimitError("rate limited"),
        ProviderTimeoutError("timed out"),
        ProviderUnavailableError("service unavailable"),
    ],
)
async def test_router_fails_over_in_order_for_rate_limits_and_timeouts(
    transient_error: Exception,
) -> None:
    primary = StubProvider("primary", error=transient_error)
    secondary = StubProvider("secondary")
    router = ProviderRouter(
        {"primary": primary, "secondary": secondary},
        "primary",
        ["secondary"],
        request_timeout_seconds=1,
    )
    result = await router.generate_turn([], [])
    assert result.text == "secondary"
    assert primary.calls == secondary.calls == 1
    await router.close()


@pytest.mark.asyncio
async def test_router_does_not_fail_over_on_auth_or_invalid_request() -> None:
    for error in (ProviderAuthError("bad credentials"), ProviderInvalidRequestError("bad prompt")):
        primary = StubProvider("primary", error=error)
        secondary = StubProvider("secondary")
        router = ProviderRouter(
            {"primary": primary, "secondary": secondary}, "primary", ["secondary"]
        )
        with pytest.raises(type(error)):
            await router.generate_turn([], [])
        assert primary.calls == 1 and secondary.calls == 0
        await router.close()


@pytest.mark.asyncio
async def test_router_times_out_a_provider_then_uses_fallback() -> None:
    class SlowProvider(StubProvider):
        async def generate_turn(self, contents, tool_declarations, system_instruction=None):
            self.calls += 1
            await asyncio.sleep(1)
            return text_response("too late")

    primary = SlowProvider("slow")
    secondary = StubProvider("fallback")
    router = ProviderRouter(
        {"slow": primary, "fallback": secondary},
        "slow",
        ["fallback"],
        request_timeout_seconds=0.1,
    )
    assert (await router.generate_turn([], [])).text == "fallback"
    assert primary.calls == secondary.calls == 1
    await router.close()


@pytest.mark.asyncio
async def test_router_live_reload_replaces_chain_and_retires_old_provider() -> None:
    old = StubProvider("old")
    router = ProviderRouter({"active": old}, "active")
    new = StubProvider("new")
    await router.reload({"active": new}, "active", request_timeout_seconds=2)
    assert old.closed
    assert (await router.generate_turn([], [])).text == "new"
    await router.close()
    assert new.closed


@pytest.mark.asyncio
async def test_router_fast_mode_prefers_selected_lightweight_provider() -> None:
    primary = StubProvider("primary")
    fast = StubProvider("fast")
    router = ProviderRouter(
        {"primary": primary, "fast": fast},
        "primary",
        fast_provider="fast",
    )
    assert (await router.generate_turn_fast([], [])).text == "fast"
    assert fast.calls == 1 and primary.calls == 0
    await router.close()
