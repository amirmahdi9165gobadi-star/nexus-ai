"""Local Ollama adapter using its documented OpenAI-compatible `/v1` endpoint."""

from __future__ import annotations

import asyncio
import logging
from urllib.parse import urlsplit, urlunsplit

import httpx
from nexus.ai.providers.openai_compat_provider import OpenAICompatProvider

logger = logging.getLogger("nexus.ai.ollama")
DEFAULT_OLLAMA_URL = "http://127.0.0.1:11434/v1"


class OllamaProvider(OpenAICompatProvider):
    """No-key local provider; a short health probe avoids long waits on absent Ollama."""

    def __init__(
        self,
        model_name: str = "llama3.2:3b",
        base_url: str = DEFAULT_OLLAMA_URL,
        timeout_seconds: float = 30.0,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        if urlsplit(base_url).hostname not in {"127.0.0.1", "localhost", "::1"}:
            raise ValueError("Ollama endpoint must remain loopback-only")
        super().__init__(
            base_url=base_url,
            model_name=model_name,
            api_key=None,
            timeout_seconds=timeout_seconds,
            client=client,
        )

    def _tags_endpoint(self) -> str:
        parsed = urlsplit(self.base_url)
        path = parsed.path.removesuffix("/v1").rstrip("/")
        return urlunsplit((parsed.scheme, parsed.netloc, f"{path}/api/tags", "", ""))

    async def health_check(self, timeout_seconds: float = 0.8) -> bool:
        """Fast, non-blocking detection intended for Settings and startup diagnostics."""
        timeout = max(0.1, min(timeout_seconds, 2.0))
        try:
            async with httpx.AsyncClient(
                timeout=httpx.Timeout(timeout), follow_redirects=False
            ) as client:
                async with asyncio.timeout(timeout):
                    response = await client.get(self._tags_endpoint())
            return response.status_code == 200
        except (TimeoutError, httpx.TimeoutException, httpx.TransportError):
            return False

    async def test_connection(self) -> bool:
        return await self.health_check()
