"""Timeout-aware, typed-error-aware provider routing and live fallback-chain reload."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable, Mapping
from typing import Any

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

logger = logging.getLogger("nexus.ai.router")
TRANSIENT_ERRORS = (ProviderRateLimitError, ProviderTimeoutError, ProviderUnavailableError)


class ProviderRouter(BaseAIProvider):
    """Route each generation over an ordered chain; never hide auth or input errors."""

    def __init__(
        self,
        providers: Mapping[str, BaseAIProvider],
        primary_provider: str,
        fallback_order: list[str] | None = None,
        fast_provider: str | None = None,
        request_timeout_seconds: float = 45.0,
    ) -> None:
        self.providers: dict[str, BaseAIProvider] = {}
        self.primary_provider = ""
        self.fallback_order: list[str] = []
        self.fast_provider: str | None = None
        self.request_timeout_seconds = 45.0
        self._active_requests = 0
        self._retired: list[BaseAIProvider] = []
        self._configure(
            providers,
            primary_provider,
            fallback_order or [],
            fast_provider,
            request_timeout_seconds,
        )

    def _configure(
        self,
        providers: Mapping[str, BaseAIProvider],
        primary_provider: str,
        fallback_order: list[str],
        fast_provider: str | None,
        request_timeout_seconds: float,
    ) -> None:
        normalized = {name.strip().casefold(): provider for name, provider in providers.items()}
        primary = primary_provider.strip().casefold()
        if not primary or primary not in normalized:
            raise ValueError("The configured primary provider is not available")
        if not 0.1 <= request_timeout_seconds <= 600:
            raise ValueError("Provider request timeout must be between 0.1 and 600 seconds")
        self.providers = normalized
        self.primary_provider = primary
        self.fallback_order = [name.strip().casefold() for name in fallback_order]
        self.fast_provider = fast_provider.strip().casefold() if fast_provider else None
        self.request_timeout_seconds = request_timeout_seconds

    async def reload(
        self,
        providers: Mapping[str, BaseAIProvider],
        primary_provider: str,
        fallback_order: list[str] | None = None,
        fast_provider: str | None = None,
        request_timeout_seconds: float | None = None,
    ) -> None:
        """Atomically swap active routing; retire old adapters after in-flight work ends."""
        previous = self.providers
        self._configure(
            providers,
            primary_provider,
            fallback_order or [],
            fast_provider,
            request_timeout_seconds or self.request_timeout_seconds,
        )
        active_ids = {id(provider) for provider in self.providers.values()}
        self._retired.extend(
            provider for provider in previous.values() if id(provider) not in active_ids
        )
        await self._release_retired()

    def _chain(self, fast_mode: bool) -> list[str]:
        first = (
            self.fast_provider
            if fast_mode and self.fast_provider in self.providers
            else self.primary_provider
        )
        names = [first, self.primary_provider, *self.fallback_order]
        ordered: list[str] = []
        for name in names:
            if name in self.providers and name not in ordered:
                ordered.append(name)
        return ordered

    async def _generate(
        self,
        contents: list[types.Content],
        tool_declarations: list[dict[str, Any]],
        system_instruction: str | None,
        *,
        stream: bool,
        fast_mode: bool,
        on_text: Callable[[str], None] | None = None,
        timeout_seconds: float | None = None,
    ) -> types.GenerateContentResponse:
        chain = self._chain(fast_mode)
        providers = self.providers.copy()
        if not chain:
            raise ProviderUnavailableError("No AI provider is currently available.")
        timeout = timeout_seconds or self.request_timeout_seconds
        if not 0.1 <= timeout <= 600:
            raise ValueError("Per-request timeout must be between 0.1 and 600 seconds")
        self._active_requests += 1
        last_error: ProviderError | None = None
        try:
            for index, name in enumerate(chain):
                provider = providers.get(name)
                if provider is None:
                    continue
                emitted_text = False

                def relay(text: str) -> None:
                    nonlocal emitted_text
                    if text:
                        emitted_text = True
                        if on_text:
                            on_text(text)

                method_name = "generate_turn_stream" if stream else "generate_turn"
                if fast_mode:
                    method_name += "_fast"
                method = getattr(provider, method_name)
                try:
                    async with asyncio.timeout(timeout):
                        if stream:
                            response = await method(
                                contents,
                                tool_declarations,
                                system_instruction,
                                relay if on_text else None,
                            )
                        else:
                            response = await method(contents, tool_declarations, system_instruction)
                    return response
                except (ProviderAuthError, ProviderInvalidRequestError):
                    raise
                except TRANSIENT_ERRORS as exc:
                    last_error = exc
                except ProviderError:
                    raise
                except (TimeoutError, asyncio.TimeoutError) as exc:
                    last_error = ProviderTimeoutError(f"Provider '{name}' timed out.")
                    last_error.__cause__ = exc
                except httpx.TransportError as exc:
                    last_error = ProviderUnavailableError(
                        f"Provider '{name}' could not be reached."
                    )
                    last_error.__cause__ = exc
                if last_error is None:
                    continue
                if emitted_text:
                    logger.warning(
                        "Provider '%s' failed after emitting partial output; stopping fallback",
                        name,
                    )
                    raise last_error
                if index + 1 < len(chain):
                    logger.warning(
                        "Provider '%s' failed with %s; trying the next configured provider",
                        name,
                        type(last_error).__name__,
                    )
            if last_error is not None:
                raise last_error
            raise ProviderUnavailableError("No configured provider could complete the request.")
        finally:
            self._active_requests -= 1
            await self._release_retired()

    async def generate_turn(
        self,
        contents: list[types.Content],
        tool_declarations: list[dict[str, Any]],
        system_instruction: str | None = None,
        *,
        timeout_seconds: float | None = None,
    ) -> types.GenerateContentResponse:
        return await self._generate(
            contents,
            tool_declarations,
            system_instruction,
            stream=False,
            fast_mode=False,
            timeout_seconds=timeout_seconds,
        )

    async def generate_turn_stream(
        self,
        contents: list[types.Content],
        tool_declarations: list[dict[str, Any]],
        system_instruction: str | None = None,
        on_text: Callable[[str], None] | None = None,
        *,
        timeout_seconds: float | None = None,
    ) -> types.GenerateContentResponse:
        return await self._generate(
            contents,
            tool_declarations,
            system_instruction,
            stream=True,
            fast_mode=False,
            on_text=on_text,
            timeout_seconds=timeout_seconds,
        )

    async def generate_turn_fast(
        self,
        contents: list[types.Content],
        tool_declarations: list[dict[str, Any]],
        system_instruction: str | None = None,
        *,
        timeout_seconds: float | None = None,
    ) -> types.GenerateContentResponse:
        return await self._generate(
            contents,
            tool_declarations,
            system_instruction,
            stream=False,
            fast_mode=True,
            timeout_seconds=timeout_seconds,
        )

    async def generate_turn_stream_fast(
        self,
        contents: list[types.Content],
        tool_declarations: list[dict[str, Any]],
        system_instruction: str | None = None,
        on_text: Callable[[str], None] | None = None,
        *,
        timeout_seconds: float | None = None,
    ) -> types.GenerateContentResponse:
        return await self._generate(
            contents,
            tool_declarations,
            system_instruction,
            stream=True,
            fast_mode=True,
            on_text=on_text,
            timeout_seconds=timeout_seconds,
        )

    async def test_connection(self, provider_name: str | None = None) -> bool:
        name = provider_name.strip().casefold() if provider_name else self.primary_provider
        provider = self.providers.get(name)
        if provider is None:
            raise ProviderInvalidRequestError(f"Provider '{name}' is not configured.")
        return await provider.test_connection()

    async def _release_retired(self) -> None:
        if self._active_requests or not self._retired:
            return
        retired, self._retired = self._retired, []
        current_ids = {id(provider) for provider in self.providers.values()}
        seen: set[int] = set()
        for provider in retired:
            if id(provider) not in current_ids and id(provider) not in seen:
                seen.add(id(provider))
                try:
                    await provider.close()
                except Exception as exc:
                    logger.debug("Retired provider cleanup failed (%s)", type(exc).__name__)

    async def close(self) -> None:
        providers = [*self.providers.values(), *self._retired]
        self.providers = {}
        self._retired = []
        seen: set[int] = set()
        for provider in providers:
            if id(provider) in seen:
                continue
            seen.add(id(provider))
            try:
                await provider.close()
            except Exception as exc:
                logger.warning("Provider shutdown failed (%s)", type(exc).__name__)
