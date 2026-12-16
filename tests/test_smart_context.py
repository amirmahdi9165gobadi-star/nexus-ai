from __future__ import annotations

import base64
import os
import subprocess
import sys
from pathlib import Path

import pytest
from PIL import Image

from nexus.security.permissions import PermissionManager, PermissionPolicy
from nexus.tools.context import (
    ActiveWindowSnapshot,
    GetActiveWindowTextTool,
    MAX_OUTPUT_CHARS,
)
from nexus.tools.registry import ToolRegistry
from nexus.tools.screen import CaptureScreenTool


@pytest.mark.asyncio
async def test_active_window_text_output_is_bounded_and_reports_text() -> None:
    tool = GetActiveWindowTextTool(
        lambda: ActiveWindowSnapshot("Editor", "editor.exe", "Readable text " * 500, True)
    )
    result = await tool.execute()
    assert result.success
    assert len(result.output) <= MAX_OUTPUT_CHARS
    assert result.data["text_available"] is True
    assert result.data["truncated"] is True
    assert result.data["title"] == "Editor"


@pytest.mark.asyncio
async def test_active_window_text_timeout_has_visual_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import nexus.tools.context as context

    monkeypatch.setattr(context, "UIA_TIMEOUT_SECONDS", 0.01)

    def slow_reader() -> ActiveWindowSnapshot:
        import time

        time.sleep(0.1)
        return ActiveWindowSnapshot("Editor", "editor.exe", "", False)

    result = await GetActiveWindowTextTool(slow_reader).execute()
    assert not result.success
    assert result.data["reason"] == "timeout"
    assert "screenshot" in result.output


@pytest.mark.asyncio
async def test_active_window_text_permission_asks_by_default(tmp_path: Path) -> None:
    permissions = PermissionManager(tmp_path / "permissions.json")
    assert permissions.get_policy("get_active_window_text") is PermissionPolicy.ASK
    assert GetActiveWindowTextTool.name in {
        item["name"] for item in ToolRegistry(permissions).get_gemini_declarations()
    }


@pytest.mark.asyncio
async def test_screen_capture_resizes_compresses_and_deduplicates_per_session() -> None:
    images = [Image.new("RGB", (1600, 900), color) for color in ("black", "black", "white")]
    calls: list[str] = []

    def capture(mode: str) -> Image.Image:
        calls.append(mode)
        return images.pop(0)

    tool = CaptureScreenTool(capture)
    first = await tool.execute(mode="primary_monitor", _session_id="session-a")
    second = await tool.execute(mode="primary_monitor", _session_id="session-a")
    third = await tool.execute(mode="primary_monitor", _session_id="session-b")

    assert first.success and first.image_mime_type == "image/webp"
    assert first.data["width"] == 1280 and first.data["height"] == 720
    payload = base64.b64decode(first.image_base64 or "")
    encoded_length = len(first.image_base64 or "")
    assert first.data["image_bytes"] == len(payload)
    assert first.data["base64_payload_bytes"] == encoded_length
    assert first.data["payload_size_kb"] == round(encoded_length / 1024, 2)
    assert second.success and second.data["unchanged"] is True
    assert third.success and third.data["unchanged"] is False
    assert calls == ["primary_monitor"] * 3


@pytest.mark.asyncio
async def test_registry_passes_session_for_screen_deduplication(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    permissions = PermissionManager(tmp_path / "permissions.json")

    async def approve(_request) -> bool:
        return True

    permissions.confirmation_callback = approve
    registry = ToolRegistry(permissions)
    monkeypatch.setattr(
        CaptureScreenTool,
        "_grab_screen",
        staticmethod(lambda _mode: Image.new("RGB", (32, 32), "black")),
    )
    first = await registry.execute_tool("capture_screen", session_id="chat-a")
    duplicate = await registry.execute_tool("capture_screen", session_id="chat-a")
    other_session = await registry.execute_tool("capture_screen", session_id="chat-b")
    assert not first.data["unchanged"]
    assert duplicate.data["unchanged"]
    assert not other_session.data["unchanged"]


@pytest.mark.asyncio
async def test_screen_capture_force_bypasses_hash_deduplication() -> None:
    tool = CaptureScreenTool(lambda _mode: Image.new("RGB", (64, 64), "black"))
    first = await tool.execute(_session_id="forced")
    second = await tool.execute(_session_id="forced", force=True)
    assert first.image_base64 and second.image_base64
    assert second.data["unchanged"] is False
    assert second.data["hash_distance"] == 0


def test_startup_imports_do_not_load_speech_or_image_native_stacks() -> None:
    script = (
        "import sys; from nexus.integrations.stt import SpeechToTextEngine; "
        "from nexus.integrations.tts import TextToSpeechEngine; "
        "from nexus.tools.context import GetActiveWindowTextTool; "
        "from nexus.tools.screen import CaptureScreenTool; "
        "assert not {'numpy', 'sounddevice', 'faster_whisper', 'mss', 'PIL', 'edge_tts'} & sys.modules.keys(); "
        "engine=SpeechToTextEngine(); assert engine._model is None"
    )
    completed = subprocess.run(
        [sys.executable, "-c", script],
        check=False,
        capture_output=True,
        text=True,
        cwd=Path(__file__).resolve().parents[1],
        env={**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src")},
    )
    assert completed.returncode == 0, completed.stderr
