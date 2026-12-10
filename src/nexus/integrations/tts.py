from __future__ import annotations

import logging
import re
import tempfile
from pathlib import Path
import edge_tts

logger = logging.getLogger("nexus.integrations.tts")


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
            tmp = tempfile.NamedTemporaryFile(delete=False, suffix=".mp3")
            output_path = Path(tmp.name)
            tmp.close()

            communicate = edge_tts.Communicate(cleaned, voice)
            await communicate.save(str(output_path))
            return output_path
        except Exception as exc:
            logger.error("خطا در تولید صدای TTS: %s", exc)
            return None
