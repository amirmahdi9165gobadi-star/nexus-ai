from __future__ import annotations

import asyncio
import logging
import os
import re
import tempfile
from pathlib import Path
from types import ModuleType

logger = logging.getLogger("nexus.integrations.tts")


def _load_edge_tts() -> ModuleType:
    import edge_tts

    return edge_tts


class TextToSpeechEngine:
    def __init__(self, voices: dict[str, str] | None = None) -> None:
        self.voices = voices or {
            "fa": "fa-IR-DilaraNeural",
            "tr": "tr-TR-EmelNeural",
            "en": "en-US-AriaNeural",
        }

    @staticmethod
    def detect_language(text: str) -> str:
        if re.search(r"[\u0600-\u06FF]", text):
            return "fa"
        if re.search(r"[ğüşöçıİĞÜŞÖÇ]", text):
            return "tr"
        return "en"

    async def synthesize_to_file(self, text: str, language: str | None = None) -> Path | None:
        cleaned = text.strip()
        if not cleaned:
            return None

        lang = language or self.detect_language(cleaned)
        voice = self.voices.get(lang, self.voices["en"])

        try:
            descriptor, filename = tempfile.mkstemp(suffix=".mp3")
            output_path = Path(filename)
            os.close(descriptor)
            communicate = _load_edge_tts().Communicate(cleaned, voice)
            await asyncio.wait_for(communicate.save(str(output_path)), timeout=45.0)
            return output_path
        except asyncio.CancelledError:
            if "output_path" in locals():
                try:
                    output_path.unlink(missing_ok=True)
                except OSError:
                    logger.warning("Could not remove cancelled TTS output file")
            raise
        except Exception as exc:
            if "output_path" in locals():
                try:
                    output_path.unlink(missing_ok=True)
                except OSError:
                    logger.warning("Could not remove failed TTS output file")
            logger.error("TTS synthesis failed (%s)", type(exc).__name__)
            return None
