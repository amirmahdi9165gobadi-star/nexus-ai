"""Construct configured provider adapters from non-secret settings and the OS vault."""

from __future__ import annotations

import logging
from typing import Any

from nexus.ai.base import BaseAIProvider
from nexus.ai.providers.gemini_provider import GeminiProvider
from nexus.ai.providers.ollama_provider import OllamaProvider
from nexus.ai.providers.openai_compat_provider import OpenAICompatProvider
from nexus.config import AppSettings
from nexus.security.vault import SecretVault

logger = logging.getLogger("nexus.ai.provider_factory")


def create_provider(
    name: str,
    settings: AppSettings,
    vault: SecretVault,
    *,
    api_key_override: str | None = None,
    config_override: dict[str, Any] | None = None,
) -> BaseAIProvider:
    provider_name = name.strip().casefold()
    config: dict[str, Any] = settings.get_provider_config(provider_name)
    if config_override:
        config.update(config_override)
    timeout = settings.provider_timeout_seconds
    if provider_name == "gemini":
        api_key = api_key_override or vault.get_provider_api_key(provider_name)
        if not api_key:
            raise ValueError("A Gemini API key must be stored in the OS credential vault")
        return GeminiProvider(
            api_key=api_key,
            model_name=str(config["model"] or settings.model_name),
            timeout_seconds=timeout,
        )
    if provider_name == "openai_compat":
        api_key = api_key_override or vault.get_provider_api_key(provider_name)
        if not api_key:
            raise ValueError("An OpenAI-compatible provider API key is required")
        return OpenAICompatProvider(
            base_url=str(config["base_url"]),
            model_name=str(config["model"]),
            api_key=api_key,
            timeout_seconds=timeout,
        )
    if provider_name == "ollama":
        return OllamaProvider(
            base_url=str(config["base_url"]),
            model_name=str(config["model"]),
            timeout_seconds=timeout,
        )
    raise ValueError("Unsupported AI provider")


def build_enabled_providers(
    settings: AppSettings,
    vault: SecretVault,
) -> tuple[dict[str, BaseAIProvider], list[str], str | None]:
    """Build only configured/credentialed fallbacks; never read keys from JSON settings."""
    primary = settings.primary_provider
    requested = [primary, *settings.fallback_order]
    if settings.fast_mode_enabled:
        requested.append(settings.fast_provider)
    names = list(dict.fromkeys(requested))
    providers: dict[str, BaseAIProvider] = {}
    for name in names:
        config = settings.get_provider_config(name)
        if name != primary and not bool(config["enabled"]):
            continue
        if name in {"gemini", "openai_compat"} and not vault.get_provider_api_key(name):
            if name == primary:
                raise ValueError(f"The primary provider '{name}' has no saved API key")
            logger.warning(
                "Fallback provider '%s' skipped because no OS-vault key is configured", name
            )
            continue
        try:
            providers[name] = create_provider(name, settings, vault)
        except ValueError:
            if name == primary:
                raise
            logger.warning("Fallback provider '%s' configuration is invalid; skipping it", name)
    if primary not in providers:
        raise ValueError("The primary AI provider could not be initialized")
    fallback_order = [name for name in settings.fallback_order if name in providers]
    fast_provider = (
        settings.fast_provider
        if settings.fast_mode_enabled and settings.fast_provider in providers
        else None
    )
    return providers, fallback_order, fast_provider
