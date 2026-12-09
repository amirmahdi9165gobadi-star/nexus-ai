"""Neural Text-to-Speech integration using edge-tts."""

from __future__ import annotations

import tempfile
from pathlib import Path


class TextToSpeech:
    """Synthesizes speech audio from text using Microsoft Edge TTS."""

    def __init__(self, voice: str = "en-US-AriaNeural", rate: str = "+0%") -> None:
        self.voice = voice
        self.rate = rate

    async def synthesize_to_file(
        self,
        text: str,
        output_path: str | Path | None = None,
    ) -> Path:
        """Generate an MP3 audio file from the given text and return its Path."""
        if not text.strip():
            raise ValueError("Cannot synthesize empty text.")

        import edge_tts

        if output_path is None:
            tmp = tempfile.NamedTemporaryFile(suffix=".mp3", delete=False)
            tmp.close()
            target = Path(tmp.name)
        else:
            target = Path(output_path)
            target.parent.mkdir(parents=True, exist_ok=True)

        communicate = edge_tts.Communicate(text=text, voice=self.voice, rate=self.rate)
        await communicate.save(str(target))
        return target
