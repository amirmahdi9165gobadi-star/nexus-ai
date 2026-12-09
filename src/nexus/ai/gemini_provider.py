"""Google Gemini AIProvider implementation using the google-genai SDK."""

from __future__ import annotations

import asyncio
import os
from typing import Any

from google import genai
from google.genai import types

from nexus.ai.base import AIProvider, AIResponse, ToolCall


class GeminiProvider(AIProvider):
    """AIProvider backed by Google Gemini models via google-genai."""

    def __init__(
        self,
        api_key: str | None = None,
        model: str = "gemini-2.5-flash",
    ) -> None:
        self.model = model
        self._api_key = api_key or os.environ.get("GEMINI_API_KEY", "")
        self._client = genai.Client(api_key=self._api_key) if self._api_key else None

    def set_api_key(self, api_key: str) -> None:
        """Update the Gemini API key and reinitialize the client."""
        self._api_key = api_key.strip()
        self._client = genai.Client(api_key=self._api_key) if self._api_key else None

    async def health_check(self) -> bool:
        """Return True when an API key and client are configured."""
        return self._client is not None and bool(self._api_key)

    async def generate(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        system_instruction: str | None = None,
    ) -> AIResponse:
        """Send conversation history and tool declarations to Gemini."""
        if self._client is None:
            raise RuntimeError("Gemini API key is not configured.")

        contents: list[types.Content] = []
        for msg in messages:
            role = msg.get("role", "user")
            if role == "assistant":
                role = "model"
            parts: list[types.Part] = []
            if "parts" in msg and isinstance(msg["parts"], list):
                for part in msg["parts"]:
                    if isinstance(part, dict) and "function_response" in part:
                        fr = part["function_response"]
                        parts.append(
                            types.Part.from_function_response(
                                name=fr["name"],
                                response=fr["response"],
                            )
                        )
                    elif isinstance(part, dict) and "function_call" in part:
                        fc = part["function_call"]
                        parts.append(
                            types.Part.from_function_call(
                                name=fc["name"],
                                args=fc.get("args", {}),
                            )
                        )
                    elif isinstance(part, str):
                        parts.append(types.Part.from_text(text=part))
            else:
                text = str(msg.get("content", ""))
                if text:
                    parts.append(types.Part.from_text(text=text))
            if parts:
                contents.append(types.Content(role=role, parts=parts))

        gemini_tools: list[types.Tool] | None = None
        if tools:
            declarations = [
                types.FunctionDeclaration(
                    name=tool["name"],
                    description=tool.get("description", ""),
                    parameters=tool.get("parameters"),
                )
                for tool in tools
            ]
            gemini_tools = [types.Tool(function_declarations=declarations)]

        config = types.GenerateContentConfig(
            system_instruction=system_instruction,
            tools=gemini_tools,
        )

        response = await asyncio.to_thread(
            self._client.models.generate_content,
            model=self.model,
            contents=contents,
            config=config,
        )

        text_parts: list[str] = []
        tool_calls: list[ToolCall] = []

        if response.candidates:
            candidate = response.candidates[0]
            if candidate.content and candidate.content.parts:
                for idx, part in enumerate(candidate.content.parts):
                    if getattr(part, "text", None):
                        text_parts.append(part.text)
                    fc = getattr(part, "function_call", None)
                    if fc is not None:
                        args = dict(fc.args) if fc.args else {}
                        tool_calls.append(
                            ToolCall(
                                id=f"call_{idx}_{fc.name}",
                                name=fc.name,
                                arguments=args,
                            )
                        )

        return AIResponse(
            text="\n".join(text_parts).strip(),
            tool_calls=tool_calls,
            raw=response,
        )
