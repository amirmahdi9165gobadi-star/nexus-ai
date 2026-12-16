"""On-demand local speech recognition with streamed, VAD-ended microphone capture."""

from __future__ import annotations

import asyncio
import logging
import queue
import threading
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, Iterable

if TYPE_CHECKING:
    import numpy as np
    from faster_whisper import WhisperModel

logger = logging.getLogger("nexus.integrations.stt")
MAX_RECORDING_SECONDS = 25.0
DEFAULT_TRAILING_SILENCE_SECONDS = 1.2


@dataclass
class VoiceActivityDetector:
    """Small stateful energy VAD over numpy frames; no native audio is needed to test it."""

    sample_rate: int = 16_000
    trailing_silence_seconds: float = DEFAULT_TRAILING_SILENCE_SECONDS
    max_duration_seconds: float = MAX_RECORDING_SECONDS
    energy_threshold: float = 0.008
    speech_started: bool = False
    elapsed_seconds: float = 0.0
    silence_seconds: float = 0.0

    def __post_init__(self) -> None:
        self.trailing_silence_seconds = max(0.1, min(self.trailing_silence_seconds, 5.0))
        self.max_duration_seconds = max(0.1, min(self.max_duration_seconds, MAX_RECORDING_SECONDS))
        self.energy_threshold = max(0.0001, min(self.energy_threshold, 1.0))

    def process_frame(self, frame: "np.ndarray") -> bool:
        """Consume one mono frame and return True when speech end or hard cap is reached."""
        import numpy as np

        samples = np.asarray(frame, dtype=np.float32).reshape(-1)
        if not samples.size:
            return self.elapsed_seconds >= self.max_duration_seconds
        duration = samples.size / self.sample_rate
        self.elapsed_seconds += duration
        rms = float(np.sqrt(np.mean(np.square(samples, dtype=np.float64))))
        if rms >= self.energy_threshold:
            self.speech_started = True
            self.silence_seconds = 0.0
        elif self.speech_started:
            self.silence_seconds += duration
        return self.elapsed_seconds >= self.max_duration_seconds or (
            self.speech_started and self.silence_seconds >= self.trailing_silence_seconds
        )


def detect_speech_end(
    frames: Iterable["np.ndarray"],
    *,
    sample_rate: int = 16_000,
    trailing_silence_seconds: float = DEFAULT_TRAILING_SILENCE_SECONDS,
    max_duration_seconds: float = MAX_RECORDING_SECONDS,
    energy_threshold: float = 0.008,
) -> int:
    """Return the number of samples to keep through detected speech endpoint."""
    import numpy as np

    detector = VoiceActivityDetector(
        sample_rate=sample_rate,
        trailing_silence_seconds=trailing_silence_seconds,
        max_duration_seconds=max_duration_seconds,
        energy_threshold=energy_threshold,
    )
    total_samples = 0
    for frame in frames:
        data = np.asarray(frame).reshape(-1)
        total_samples += data.size
        if detector.process_frame(data):
            return min(total_samples, int(detector.max_duration_seconds * sample_rate))
    return min(total_samples, int(detector.max_duration_seconds * sample_rate))


class SpeechToTextEngine:
    """Audio service that keeps NumPy, PortAudio, and Whisper lazy until voice use."""

    def __init__(
        self,
        model_size: str = "base",
        device: str = "cpu",
        compute_type: str = "int8",
        input_device: int | None = None,
        trailing_silence_seconds: float = DEFAULT_TRAILING_SILENCE_SECONDS,
    ) -> None:
        self.model_size = model_size
        self.device = device
        self.compute_type = compute_type
        self.input_device = input_device
        self.trailing_silence_seconds = max(0.1, min(trailing_silence_seconds, 5.0))
        self._model: WhisperModel | None = None
        self._model_lock = threading.Lock()
        self._recording_lock = threading.Lock()
        self._active_stop_event: threading.Event | None = None
        self.sample_rate = 16_000

    def configure(
        self,
        model_size: str,
        input_device: int | None,
        trailing_silence_seconds: float | None = None,
    ) -> None:
        """Apply voice settings without invalidating a model used by an in-flight call."""
        with self._model_lock:
            if self.model_size != model_size:
                self.model_size = model_size
                self._model = None
            self.input_device = input_device
            if trailing_silence_seconds is not None:
                self.trailing_silence_seconds = max(0.1, min(trailing_silence_seconds, 5.0))

    def stop_recording(self) -> None:
        """Request a thread-safe early stop for the active microphone capture."""
        with self._recording_lock:
            event = self._active_stop_event
        if event is not None:
            event.set()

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

    def _record_audio_sync(
        self,
        duration_seconds: float = MAX_RECORDING_SECONDS,
        stop_event: threading.Event | None = None,
        trailing_silence_seconds: float | None = None,
    ) -> "np.ndarray":
        """Stream frames until speech endpoint, explicit stop, or 25-second safety cap."""
        import numpy as np
        import sounddevice as sd

        max_seconds = max(1.0, min(float(duration_seconds), MAX_RECORDING_SECONDS))
        silence_seconds = (
            self.trailing_silence_seconds
            if trailing_silence_seconds is None
            else max(0.1, min(float(trailing_silence_seconds), 5.0))
        )
        requested_stop = stop_event or threading.Event()
        frames: queue.Queue[np.ndarray] = queue.Queue()
        recorded: list[np.ndarray] = []
        detector = VoiceActivityDetector(
            sample_rate=self.sample_rate,
            trailing_silence_seconds=silence_seconds,
            max_duration_seconds=max_seconds,
        )
        started = time.monotonic()

        def receive(
            indata: np.ndarray, _frame_count: int, _time_info: object, status: object
        ) -> None:
            if status:
                logger.debug("Microphone stream reported status (%s)", type(status).__name__)
            if not requested_stop.is_set():
                frames.put(indata[:, 0].copy())
            else:
                raise sd.CallbackStop

        try:
            with sd.InputStream(
                samplerate=self.sample_rate,
                channels=1,
                dtype="float32",
                device=self.input_device,
                callback=receive,
                blocksize=1024,
            ):
                while not requested_stop.is_set() and time.monotonic() - started < max_seconds:
                    try:
                        frame = frames.get(timeout=0.1)
                    except queue.Empty:
                        continue
                    recorded.append(frame)
                    if detector.process_frame(frame):
                        break
        finally:
            # InputStream's context manager always closes PortAudio, including on cancellation.
            requested_stop.set()

        if not recorded:
            return np.empty(0, dtype=np.float32)
        audio = np.concatenate(recorded).astype(np.float32, copy=False)
        return audio[: int(max_seconds * self.sample_rate)]

    def _transcribe_sync(self, audio: "np.ndarray", language: str | None = None) -> tuple[str, str]:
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
        duration_seconds: float = MAX_RECORDING_SECONDS,
        language: str | None = None,
        *,
        trailing_silence_seconds: float | None = None,
    ) -> tuple[str, str]:
        stop_event = threading.Event()
        with self._recording_lock:
            if self._active_stop_event is not None:
                raise RuntimeError("A microphone recording is already in progress.")
            self._active_stop_event = stop_event
        try:
            audio = await asyncio.to_thread(
                self._record_audio_sync,
                duration_seconds,
                stop_event,
                trailing_silence_seconds,
            )
            import numpy as np

            if audio.size == 0 or float(np.max(np.abs(audio))) < 0.005:
                return "", "en"
            return await asyncio.to_thread(self._transcribe_sync, audio, language)
        except asyncio.CancelledError:
            stop_event.set()
            raise
        except Exception as exc:
            logger.error("Speech capture or transcription failed (%s)", type(exc).__name__)
            raise RuntimeError(f"Microphone or speech recognition failed: {exc}") from exc
        finally:
            stop_event.set()
            with self._recording_lock:
                if self._active_stop_event is stop_event:
                    self._active_stop_event = None
