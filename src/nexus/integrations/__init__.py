"""Voice and external integrations package for NEXUS AI."""

from nexus.integrations.stt import SpeechToText
from nexus.integrations.tts import TextToSpeech

__all__ = [
    "SpeechToText",
    "TextToSpeech",
]
