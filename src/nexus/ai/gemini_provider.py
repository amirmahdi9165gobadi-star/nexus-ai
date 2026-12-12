"""Backward-compatible import path for the Gemini provider adapter."""

from nexus.ai.providers.gemini_provider import (
    GeminiProvider,
    MAX_RETRIES,
    RETRY_BASE_DELAY_SECONDS,
    RETRY_MAX_DELAY_SECONDS,
    RETRYABLE_STATUS_CODES,
    SYSTEM_INSTRUCTION,
)

__all__ = [
    "GeminiProvider",
    "MAX_RETRIES",
    "RETRY_BASE_DELAY_SECONDS",
    "RETRY_MAX_DELAY_SECONDS",
    "RETRYABLE_STATUS_CODES",
    "SYSTEM_INSTRUCTION",
]
