"""Provider adapters for Gemini, OpenAI-compatible APIs and local Ollama."""

from nexus.ai.providers.gemini_provider import GeminiProvider
from nexus.ai.providers.ollama_provider import OllamaProvider
from nexus.ai.providers.openai_compat_provider import OpenAICompatProvider

__all__ = ["GeminiProvider", "OpenAICompatProvider", "OllamaProvider"]
