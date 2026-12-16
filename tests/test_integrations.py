from __future__ import annotations

from pathlib import Path
import threading
import time

import pytest

from nexus.integrations.stt import SpeechToTextEngine
from nexus.integrations.tts import TextToSpeechEngine


def test_stt_streams_from_configured_microphone_without_audio_hardware(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import sys
    from types import ModuleType

    import numpy as np

    call_args: dict[str, object] = {}
    audio = ModuleType("sounddevice")
    audio.CallbackStop = type("CallbackStop", (Exception,), {})

    class FakeInputStream:
        def __init__(self, **kwargs):
            call_args.update(kwargs)
            self.callback = kwargs["callback"]

        def __enter__(self):
            self.callback(np.full((512, 1), 0.1, dtype=np.float32), 512, None, None)
            for _ in range(4):
                self.callback(np.zeros((512, 1), dtype=np.float32), 512, None, None)
            return self

        def __exit__(self, *_args):
            return None

    audio.InputStream = FakeInputStream
    monkeypatch.setitem(sys.modules, "sounddevice", audio)
    engine = SpeechToTextEngine(input_device=4, trailing_silence_seconds=0.1)
    recording = engine._record_audio_sync(1.0)
    assert recording.shape == (512 * 5,)
    assert call_args["device"] == 4 and call_args["channels"] == 1
    engine.configure("small", 2, trailing_silence_seconds=1.0)
    assert engine.model_size == "small" and engine.input_device == 2
    assert engine.trailing_silence_seconds == 1.0


def test_stt_manual_stop_closes_stream_before_safety_cap(monkeypatch: pytest.MonkeyPatch) -> None:
    import sys
    from types import ModuleType

    import numpy as np

    audio = ModuleType("sounddevice")
    audio.CallbackStop = type("CallbackStop", (Exception,), {})
    stopped = threading.Event()

    class FakeInputStream:
        def __init__(self, **kwargs):
            self.callback = kwargs["callback"]
            self.running = True
            self.callback_thread: threading.Thread | None = None

        def __enter__(self):
            def produce() -> None:
                while self.running:
                    try:
                        self.callback(np.ones((512, 1), dtype=np.float32), 512, None, None)
                    except audio.CallbackStop:
                        break
                    time.sleep(0.005)

            self.callback_thread = threading.Thread(target=produce)
            self.callback_thread.start()
            return self

        def __exit__(self, *_args):
            self.running = False
            if self.callback_thread:
                self.callback_thread.join(timeout=1)
            stopped.set()
            return None

    audio.InputStream = FakeInputStream
    monkeypatch.setitem(sys.modules, "sounddevice", audio)
    engine = SpeechToTextEngine()
    stop_event = threading.Event()
    timer = threading.Timer(0.05, stop_event.set)
    timer.start()
    recording = engine._record_audio_sync(3.0, stop_event)
    timer.join()
    assert recording.size > 0
    assert stopped.is_set()


@pytest.mark.asyncio
async def test_tts_failure_removes_partial_audio_file(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import nexus.integrations.tts as tts_module

    created: list[Path] = []
    import tempfile

    real_mkstemp = tempfile.mkstemp

    def make_temp(*, suffix: str):
        descriptor, filename = real_mkstemp(suffix=suffix, dir=tmp_path)
        created.append(Path(filename))
        return descriptor, filename

    class BrokenCommunicate:
        def __init__(self, text: str, voice: str) -> None:
            pass

        async def save(self, path: str) -> None:
            Path(path).write_bytes(b"partial")
            raise OSError("simulated network failure")

    monkeypatch.setattr(tts_module.tempfile, "mkstemp", make_temp)
    monkeypatch.setattr(
        tts_module,
        "_load_edge_tts",
        lambda: type("EdgeTTSStub", (), {"Communicate": BrokenCommunicate}),
    )
    path = await TextToSpeechEngine().synthesize_to_file("hello")
    assert path is None
    assert created and all(not item.exists() for item in created)
