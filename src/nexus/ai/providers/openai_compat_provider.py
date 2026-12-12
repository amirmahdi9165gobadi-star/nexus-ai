"""Async adapter for OpenAI-style Chat Completions APIs (DeepSeek, Groq, OpenRouter, etc.)."""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import uuid
from collections import defaultdict, deque
from collections.abc import Callable
from typing import Any
from urllib.parse import urlsplit

import httpx
from google.genai import types

from nexus.ai.base import (
    BaseAIProvider,
    ProviderAuthError,
    ProviderError,
    ProviderInvalidRequestError,
    ProviderRateLimitError,
    ProviderTimeoutError,
    ProviderUnavailableError,
)

logger = logging.getLogger("nexus.ai.openai_compat")


class OpenAICompatProvider(BaseAIProvider):
    """Translate the internal GenAI content contract to OpenAI Chat Completions."""

    def __init__(
        self,
        base_url: str,
        model_name: str,
        api_key: str | None,
        timeout_seconds: float = 30.0,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self.base_url = self._validate_base_url(base_url)
        if not model_name.strip():
            raise ValueError("Model name cannot be blank")
        if api_key is not None and (not api_key.strip() or len(api_key) > 4096):
            raise ValueError("API key is empty or too long")
        self.model_name = model_name.strip()
        self._api_key = api_key.strip() if api_key else None
        self.timeout_seconds = max(0.5, min(timeout_seconds, 300.0))
        headers = {"Accept": "application/json"}
        if self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"
        self._client = client or httpx.AsyncClient(
            headers=headers,
            timeout=httpx.Timeout(self.timeout_seconds),
            follow_redirects=False,
        )
        self._owns_client = client is None
        self._endpoint = self._chat_endpoint(self.base_url)

    @staticmethod
    def _validate_base_url(value: str) -> str:
        cleaned = value.strip().rstrip("/")
        parsed = urlsplit(cleaned)
        if (
            parsed.scheme not in {"http", "https"}
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
            or any(ord(char) < 32 for char in cleaned)
        ):
            raise ValueError("Provider endpoint must be a valid HTTP(S) URL without credentials")
        if parsed.port is not None and not 1 <= parsed.port <= 65535:
            raise ValueError("Provider endpoint port is invalid")
        return cleaned

    @staticmethod
    def _chat_endpoint(base_url: str) -> str:
        if base_url.endswith("/chat/completions"):
            return base_url
        if base_url.endswith("/v1"):
            return f"{base_url}/chat/completions"
        return f"{base_url}/v1/chat/completions"

    @staticmethod
    def _status_error(status: int) -> ProviderError:
        if status in (401, 403):
            return ProviderAuthError("Provider rejected the configured API key.")
        if status == 429:
            return ProviderRateLimitError("Provider rate limit reached.")
        if status in (408, 504):
            return ProviderTimeoutError("Provider request timed out.")
        if status >= 500:
            return ProviderUnavailableError(f"Provider service returned HTTP {status}.")
        return ProviderInvalidRequestError(f"Provider rejected the request (HTTP {status}).")

    @staticmethod
    def _tool_schemas(declarations: list[dict[str, Any]]) -> list[dict[str, Any]]:
        tools: list[dict[str, Any]] = []
        for item in declarations:
            parameters = item.get("parameters", {"type": "object", "properties": {}})
            tools.append(
                {
                    "type": "function",
                    "function": {
                        "name": item["name"],
                        "description": item.get("description", ""),
                        "parameters": parameters,
                    },
                }
            )
        return tools

    @classmethod
    def _messages(
        cls,
        contents: list[types.Content],
        system_instruction: str | None,
    ) -> list[dict[str, Any]]:
        messages: list[dict[str, Any]] = []
        if system_instruction:
            messages.append({"role": "system", "content": system_instruction})
        pending_ids: dict[str, deque[str]] = defaultdict(deque)
        for content in contents:
            role = "assistant" if content.role == "model" else content.role or "user"
            text_chunks: list[str] = []
            multimodal: list[dict[str, Any]] = []
            tool_calls: list[dict[str, Any]] = []
            tool_responses: list[dict[str, Any]] = []
            for part in content.parts or []:
                if part.text:
                    text_chunks.append(part.text)
                    multimodal.append({"type": "text", "text": part.text})
                if part.inline_data and role == "user":
                    raw = part.inline_data.data
                    encoded = (
                        base64.b64encode(raw).decode("ascii")
                        if isinstance(raw, bytes)
                        else str(raw)
                    )
                    mime = part.inline_data.mime_type or "image/jpeg"
                    multimodal.append(
                        {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{encoded}"}}
                    )
                if part.function_call:
                    call = part.function_call
                    name = call.name or ""
                    call_id = f"call_{uuid.uuid4().hex}"
                    pending_ids[name].append(call_id)
                    tool_calls.append(
                        {
                            "id": call_id,
                            "type": "function",
                            "function": {
                                "name": name,
                                "arguments": json.dumps(dict(call.args or {}), ensure_ascii=False),
                            },
                        }
                    )
                if part.function_response:
                    call_name = part.function_response.name or ""
                    call_id = (
                        pending_ids[call_name].popleft()
                        if pending_ids[call_name]
                        else f"call_{uuid.uuid4().hex}"
                    )
                    tool_responses.append(
                        {
                            "role": "tool",
                            "tool_call_id": call_id,
                            "content": json.dumps(
                                part.function_response.response or {}, ensure_ascii=False
                            ),
                        }
                    )
            if tool_calls:
                messages.append(
                    {
                        "role": "assistant",
                        "content": "\n".join(text_chunks) or None,
                        "tool_calls": tool_calls,
                    }
                )
            elif tool_responses:
                messages.extend(tool_responses)
                if text_chunks:
                    messages.append({"role": "user", "content": "\n".join(text_chunks)})
            elif multimodal:
                messages.append(
                    {
                        "role": role if role in {"user", "assistant", "system"} else "user",
                        "content": multimodal
                        if any(item["type"] == "image_url" for item in multimodal)
                        else "\n".join(text_chunks),
                    }
                )
        return messages

    def _payload(
        self,
        contents: list[types.Content],
        declarations: list[dict[str, Any]],
        system_instruction: str | None,
        stream: bool,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "model": self.model_name,
            "messages": self._messages(contents, system_instruction),
            "stream": stream,
            "temperature": 0.4,
        }
        if declarations:
            payload["tools"] = self._tool_schemas(declarations)
            payload["tool_choice"] = "auto"
        return payload

    async def _send(self, payload: dict[str, Any]) -> httpx.Response:
        try:
            async with asyncio.timeout(self.timeout_seconds):
                response = await self._client.post(self._endpoint, json=payload)
            if response.status_code >= 400:
                raise self._status_error(response.status_code)
            return response
        except ProviderError:
            raise
        except (TimeoutError, httpx.TimeoutException) as exc:
            raise ProviderTimeoutError("Provider request timed out.") from exc
        except httpx.TransportError as exc:
            logger.warning("OpenAI-compatible provider transport failed (%s)", type(exc).__name__)
            raise ProviderUnavailableError(
                "Could not reach the configured provider endpoint."
            ) from exc

    @staticmethod
    def _normalized_response(message: dict[str, Any]) -> types.GenerateContentResponse:
        parts: list[types.Part] = []
        content = message.get("content")
        if isinstance(content, str) and content:
            parts.append(types.Part.from_text(text=content))
        elif isinstance(content, list):
            for item in content:
                if isinstance(item, dict) and isinstance(item.get("text"), str):
                    parts.append(types.Part.from_text(text=item["text"]))
        calls = message.get("tool_calls") or []
        if isinstance(calls, list):
            for item in calls:
                if not isinstance(item, dict):
                    continue
                function = item.get("function") or {}
                name = function.get("name") if isinstance(function, dict) else None
                raw_args = function.get("arguments", "{}") if isinstance(function, dict) else "{}"
                try:
                    arguments = json.loads(raw_args) if isinstance(raw_args, str) else raw_args
                except json.JSONDecodeError as exc:
                    raise ProviderError("Provider returned malformed function arguments.") from exc
                if not isinstance(arguments, dict):
                    raise ProviderError("Provider returned non-object function arguments.")
                parts.append(
                    types.Part(function_call=types.FunctionCall(name=name, args=arguments))
                )
        if not parts:
            raise ProviderUnavailableError("Provider returned an empty completion.")
        candidate = types.Candidate(content=types.Content(role="model", parts=parts))
        return types.GenerateContentResponse(candidates=[candidate])

    async def generate_turn(
        self,
        contents: list[types.Content],
        tool_declarations: list[dict[str, Any]],
        system_instruction: str | None = None,
    ) -> types.GenerateContentResponse:
        response = await self._send(
            self._payload(contents, tool_declarations, system_instruction, stream=False)
        )
        try:
            data = response.json()
            message = data["choices"][0]["message"]
            return self._normalized_response(message)
        except ProviderError:
            raise
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise ProviderUnavailableError(
                "Provider returned an invalid completion response."
            ) from exc

    async def generate_turn_stream(
        self,
        contents: list[types.Content],
        tool_declarations: list[dict[str, Any]],
        system_instruction: str | None = None,
        on_text: Callable[[str], None] | None = None,
    ) -> types.GenerateContentResponse:
        payload = self._payload(contents, tool_declarations, system_instruction, stream=True)
        text: list[str] = []
        call_parts: dict[int, dict[str, Any]] = {}
        try:
            async with asyncio.timeout(self.timeout_seconds):
                async with self._client.stream("POST", self._endpoint, json=payload) as response:
                    if response.status_code >= 400:
                        raise self._status_error(response.status_code)
                    async for line in response.aiter_lines():
                        if not line.startswith("data:"):
                            continue
                        data_line = line[5:].strip()
                        if data_line == "[DONE]":
                            break
                        try:
                            chunk = json.loads(data_line)
                        except json.JSONDecodeError:
                            continue
                        choices = chunk.get("choices") or []
                        if not choices:
                            continue
                        delta = choices[0].get("delta") or {}
                        delta_text = delta.get("content")
                        if isinstance(delta_text, str) and delta_text:
                            text.append(delta_text)
                            if on_text:
                                on_text(delta_text)
                        for call in delta.get("tool_calls") or []:
                            index = int(call.get("index", 0))
                            current = call_parts.setdefault(
                                index, {"id": "", "name": "", "arguments": ""}
                            )
                            if call.get("id"):
                                current["id"] = call["id"]
                            function = call.get("function") or {}
                            current["name"] += function.get("name") or ""
                            current["arguments"] += function.get("arguments") or ""
        except ProviderError:
            raise
        except (TimeoutError, httpx.TimeoutException) as exc:
            raise ProviderTimeoutError("Provider stream timed out.") from exc
        except httpx.TransportError as exc:
            raise ProviderUnavailableError("Provider stream connection failed.") from exc
        message: dict[str, Any] = {"content": "".join(text), "tool_calls": []}
        for call in call_parts.values():
            message["tool_calls"].append(
                {
                    "id": call["id"],
                    "function": {"name": call["name"], "arguments": call["arguments"] or "{}"},
                }
            )
        return self._normalized_response(message)

    async def test_connection(self) -> bool:
        try:
            async with asyncio.timeout(min(self.timeout_seconds, 5.0)):
                response = await self._client.get(f"{self.base_url}/models")
            if response.status_code >= 400:
                raise self._status_error(response.status_code)
            return True
        except ProviderError:
            raise
        except (TimeoutError, httpx.TimeoutException) as exc:
            raise ProviderTimeoutError("Provider connection test timed out.") from exc
        except httpx.TransportError as exc:
            raise ProviderUnavailableError(
                "Could not reach the configured provider endpoint."
            ) from exc

    async def close(self) -> None:
        if self._owns_client:
            await self._client.aclose()
