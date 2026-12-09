"""Local Speech-to-Text integration using faster-whisper and sounddevice."""

from __future__ import annotations

import asyncio
import tempfile
import wave
from pathlib import Path
from typing import Any


class SpeechToText:
    """Transcribes microphone audio or WAV files using faster-whisper."""

    def __init__(
        self,
        model_size: str = "base",
        device: str = "auto",
        compute_type: str = "int8",
    ) -> None:
        self.model_size = model_size
        self.device = device
        self.compute_type = compute_type
        self._model: Any = None

    def _load_model(self) -> Any:
        if self._model is None:
            from faster_whisper import WhisperModel

            self._model = WhisperModel(
                self.model_size,
                device=self.device,
                compute_type=self.compute_type,
            )
        return self._model

    async def transcribe_file(self, audio_path: str | Path, language: str | None = None) -> str:
        """Transcribe an audio file asynchronously and return the recognized text."""
        path = Path(audio_path)
        if not path.exists():
            raise FileNotFoundError(f"Audio file not found: {path}")

        def _run() -> str:
            model = self._load_model()
            segments, _ = model.transcribe(str(path), language=language, beam_size=5)
            return " ".join(seg.text.strip() for seg in segments).strip()

        return await asyncio.to_thread(_run)

    async def record_and_transcribe(
        self,
        duration_seconds: float = 5.0,
        sample_rate: int = 16000,
        language: str | None = None,
    ) -> str:
        """Record audio from the default microphone and transcribe it."""
        import numpy as np
        import sounddevice as sd

        def _record() -> bytes:
            frames = int(duration_seconds * sample_rate)
            audio = sd.rec(frames, samplerate=sample_rate, channels=1, dtype="int16")
            sd.wait()
            return np.asarray(audio, dtype=np.int16).tobytes()

        pcm_bytes = await asyncio.to_thread(_record)

        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
            tmp_path = Path(tmp.name)

        try:
            with wave.open(str(tmp_path), "wb") as wf:
                wf.setnchannels(1)
                wf.setsampwidth(2)
                wf.setframerate(sample_rate)
                wf.writeframes(pcm_bytes)
            return await self.transcribe_file(tmp_path, language=language)
        finally:
            tmp_path.unlink(missing_ok=True)
