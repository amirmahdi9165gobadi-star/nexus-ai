"""Lazy imports for optional voice integrations and their model dependencies."""

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from nexus.integrations.stt import SpeechToTextEngine
    from nexus.integrations.tts import TextToSpeechEngine

__all__ = ["SpeechToTextEngine", "TextToSpeechEngine"]


def __getattr__(name: str) -> Any:
    modules = {
        "SpeechToTextEngine": "nexus.integrations.stt",
        "TextToSpeechEngine": "nexus.integrations.tts",
    }
    module_name = modules.get(name)
    if module_name is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    return getattr(import_module(module_name), name)
