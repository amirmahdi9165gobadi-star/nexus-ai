"""On-demand local speech recognition; heavy audio/model modules load on first use."""

from __future__ import annotations

import asyncio
import logging
import threading
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import numpy as np
    from faster_whisper import WhisperModel

logger = logging.getLogger("nexus.integrations.stt")


class SpeechToTextEngine:
    """Audio service that has no NumPy, PortAudio, or Whisper import cost at startup."""

    def __init__(
        self,
        model_size: str = "base",
        device: str = "cpu",
        compute_type: str = "int8",
        input_device: int | None = None,
    ) -> None:
        self.model_size = model_size
        self.device = device
        self.compute_type = compute_type
        self.input_device = input_device
        self._model: WhisperModel | None = None
        self._model_lock = threading.Lock()
        self.sample_rate = 16000

    def configure(self, model_size: str, input_device: int | None) -> None:
        """Apply voice settings without invalidating a model used by an in-flight call."""
        with self._model_lock:
            if self.model_size != model_size:
                self.model_size = model_size
                self._model = None
            self.input_device = input_device

    @staticmethod
    def list_input_devices() -> list[tuple[int, str]]:
        """Query audio hardware only when the user opens microphone settings."""
        import sounddevice as sd

        devices = sd.query_devices()
        return [
            (index, str(device["name"]))
            for index, device in enumerate(devices)
            if int(device.get("max_input_channels", 0)) > 0
        ]

    def _get_model(self) -> WhisperModel:
        if self._model is None:
            with self._model_lock:
                if self._model is None:
                    from faster_whisper import WhisperModel

                    logger.info(
                        "Loading Whisper model (%s) on first voice request", self.model_size
                    )
                    self._model = WhisperModel(
                        self.model_size,
                        device=self.device,
                        compute_type=self.compute_type,
                    )
        return self._model

    def _record_audio_sync(self, duration_seconds: float) -> np.ndarray:
        import sounddevice as sd

        frames = max(1, int(duration_seconds * self.sample_rate))
        recording = sd.rec(
            frames,
            samplerate=self.sample_rate,
            channels=1,
            dtype="float32",
            device=self.input_device,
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
        return text, info.language or "en"

    async def listen_and_transcribe(
        self,
        duration_seconds: float = 5.0,
        language: str | None = None,
    ) -> tuple[str, str]:
        try:
            audio = await asyncio.to_thread(self._record_audio_sync, duration_seconds)
            import numpy as np

            if np.max(np.abs(audio)) < 0.005:
                return "", "en"
            return await asyncio.to_thread(self._transcribe_sync, audio, language)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.error("Speech capture or transcription failed (%s)", type(exc).__name__)
            raise RuntimeError(f"Microphone or speech recognition failed: {exc}") from exc
