from __future__ import annotations

import asyncio
import logging
import numpy as np
import sounddevice as sd
from faster_whisper import WhisperModel

logger = logging.getLogger("nexus.integrations.stt")


class SpeechToTextEngine:
    def __init__(
        self,
        model_size: str = "base",
        device: str = "cpu",
        compute_type: str = "int8",
    ) -> None:
        self.model_size = model_size
        self.device = device
        self.compute_type = compute_type
        self._model: WhisperModel | None = None
        self.sample_rate = 16000

    def _get_model(self) -> WhisperModel:
        if self._model is None:
            logger.info("در حال بارگذاری مدل Whisper (%s)...", self.model_size)
            self._model = WhisperModel(
                self.model_size,
                device=self.device,
                compute_type=self.compute_type,
            )
        return self._model

    def _record_audio_sync(self, duration_seconds: float) -> np.ndarray:
        frames = int(duration_seconds * self.sample_rate)
        recording = sd.rec(
            frames,
            samplerate=self.sample_rate,
            channels=1,
            dtype="float32",
        )
        sd.wait()
        return recording.flatten()

    def _transcribe_sync(self, audio: np.ndarray, language: str | None = None) -> tuple[str, str]:
        model = self._get_model()
        segments, info = model.transcribe(
            audio,
            language=language,
            beam_size=5,
            vad_filter=True,
        )
        text = " ".join(seg.text.strip() for seg in segments if seg.text.strip()).strip()
        detected_lang = info.language or "en"
        return text, detected_lang

    async def listen_and_transcribe(
        self,
        duration_seconds: float = 5.0,
        language: str | None = None,
    ) -> tuple[str, str]:
        try:
            audio = await asyncio.to_thread(self._record_audio_sync, duration_seconds)
            if np.max(np.abs(audio)) < 0.005:
                return "", "en"
            return await asyncio.to_thread(self._transcribe_sync, audio, language)
        except Exception as exc:
            logger.error("خطا در ضبط یا تبدیل گفتار به متن: %s", exc)
            raise RuntimeError(f"خطای میکروفون یا تبدیل صدا: {exc}") from exc
