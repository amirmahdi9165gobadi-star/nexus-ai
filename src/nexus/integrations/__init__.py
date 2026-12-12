"""Lazy imports for optional voice integrations and their model dependencies."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from nexus.integrations.stt import SpeechToTextEngine
    from nexus.integrations.tts import TextToSpeechEngine

__all__ = ["SpeechToTextEngine", "TextToSpeechEngine"]


def __getattr__(name: str) -> Any:
    if name == "SpeechToTextEngine":
        from nexus.integrations.stt import SpeechToTextEngine

        return SpeechToTextEngine
    if name == "TextToSpeechEngine":
        from nexus.integrations.tts import TextToSpeechEngine

        return TextToSpeechEngine
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
