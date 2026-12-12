from __future__ import annotations

from pathlib import Path

import pytest

from nexus.integrations.stt import SpeechToTextEngine
from nexus.integrations.tts import TextToSpeechEngine


def test_stt_uses_configured_microphone_without_audio_hardware(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import sys
    from types import ModuleType

    call_args: dict[str, object] = {}

    class Recording:
        @staticmethod
        def flatten() -> list[float]:
            return [0.1, 0.2]

    audio = ModuleType("sounddevice")

    def record(*args, **kwargs):
        call_args.update(kwargs)
        return Recording()

    audio.rec = record
    audio.wait = lambda: None
    monkeypatch.setitem(sys.modules, "sounddevice", audio)
    engine = SpeechToTextEngine(input_device=4)
    recording = engine._record_audio_sync(0.01)
    assert recording == [0.1, 0.2]
    assert call_args["device"] == 4
    engine.configure("small", 2)
    assert engine.model_size == "small" and engine.input_device == 2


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
