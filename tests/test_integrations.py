from __future__ import annotations

from pathlib import Path

import pytest

from nexus.integrations.tts import TextToSpeechEngine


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
    monkeypatch.setattr(tts_module.edge_tts, "Communicate", BrokenCommunicate)
    path = await TextToSpeechEngine().synthesize_to_file("hello")
    assert path is None
    assert created and all(not item.exists() for item in created)
