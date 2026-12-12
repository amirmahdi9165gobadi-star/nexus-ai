from __future__ import annotations
from pathlib import Path
from types import SimpleNamespace
import pytest
from nexus.security.permissions import PermissionManager, PermissionPolicy
from nexus.tools.apps import LaunchAppTool
from nexus.tools.base import BaseTool, ToolResult
from nexus.tools.desktop import (
    GetClipboardTool,
    GetSystemInfoTool,
    OpenUrlTool,
    SetClipboardTool,
)
from nexus.tools.registry import ToolRegistry
from nexus.tools.interaction import InteractWithWindowTool
from nexus.ai.gemini_provider import GeminiProvider


def test_registry_declarations_convert_to_gemini_schema(tmp_path: Path) -> None:
    registry = ToolRegistry(PermissionManager(tmp_path / "permissions.json"))
    declarations = registry.get_gemini_declarations()
    assert declarations
    assert all(
        "additionalProperties" not in declaration["parameters"] for declaration in declarations
    )
    config = GeminiProvider._content_config(declarations, None)
    assert len(config.tools[0].function_declarations) == len(declarations)


@pytest.mark.asyncio
async def test_launch_app_blocks_command_injection() -> None:
    tool = LaunchAppTool()
    for payload in (
        "notepad.exe && calc.exe",
        "cmd /c whoami",
        "../../bad.exe",
        "calc; powershell",
        "powershell",
    ):
        result = await tool.execute(app_name=payload)
        assert result.success is False


@pytest.mark.asyncio
async def test_launch_app_starts_only_resolved_allowlisted_executable(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import nexus.tools.apps as apps

    executable = tmp_path / "notepad.exe"
    calls: list[list[str]] = []
    monkeypatch.setattr(
        LaunchAppTool,
        "_resolve_executable",
        classmethod(lambda _cls, _name: executable),
    )
    monkeypatch.setattr(apps.subprocess, "Popen", lambda command, **_kwargs: calls.append(command))
    result = await LaunchAppTool().execute(app_name="notepad")
    assert result.success
    assert calls == [[str(executable)]]


def test_url_scheme_validation() -> None:
    assert OpenUrlTool.validate_url("https://example.com/path")
    assert OpenUrlTool.validate_url("http://localhost:8080")
    for url in (
        "javascript:alert(1)",
        "file:///etc/passwd",
        "ftp://example.com",
        "https:///missing-host",
        "https://example.com\nX: bad",
        "https://user:password@example.com",
        "https://example.com:99999",
        "https://example.com bad/path",
        "https://example.com\\\\evil",
    ):
        assert not OpenUrlTool.validate_url(url)


@pytest.mark.asyncio
async def test_open_url_only_calls_browser_for_http(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import nexus.tools.desktop as desktop

    calls: list[str] = []
    monkeypatch.setattr(desktop.webbrowser, "open", lambda url, new=0: calls.append(url) or True)
    result = await OpenUrlTool().execute(url="https://example.com")
    assert result.success and calls == ["https://example.com"]
    rejected = await OpenUrlTool().execute(url="javascript:alert(1)")
    assert not rejected.success and calls == ["https://example.com"]


@pytest.mark.asyncio
async def test_clipboard_tools_use_gui_thread_bridge() -> None:
    clipboard = SimpleNamespace(value="existing")

    async def get_text() -> str:
        return clipboard.value

    async def set_text(value: str) -> None:
        clipboard.value = value

    bridge = SimpleNamespace(get_text=get_text, set_text=set_text)
    get = await GetClipboardTool(bridge).execute()
    assert get.success and get.data["text"] == "existing"
    set_result = await SetClipboardTool(bridge).execute(text="updated")
    assert set_result.success and clipboard.value == "updated"
    assert not (await GetClipboardTool().execute()).success
    too_large = await SetClipboardTool(bridge).execute(text="x" * 100001)
    assert not too_large.success


@pytest.mark.asyncio
async def test_system_info_uses_psutil(monkeypatch: pytest.MonkeyPatch) -> None:
    import nexus.tools.desktop as desktop

    monkeypatch.setattr(
        desktop.psutil,
        "virtual_memory",
        lambda: SimpleNamespace(percent=50, used=4 * 1024**3, total=8 * 1024**3),
    )
    monkeypatch.setattr(
        desktop.psutil,
        "disk_usage",
        lambda _: SimpleNamespace(free=10 * 1024**3, total=20 * 1024**3),
    )
    monkeypatch.setattr(desktop.psutil, "sensors_battery", lambda: None)
    monkeypatch.setattr(desktop.psutil, "cpu_percent", lambda interval=0: 12.5)
    result = await GetSystemInfoTool().execute()
    assert result.success
    assert result.data["cpu_percent"] == 12.5
    assert result.data["memory_total_gb"] == 8
    assert result.data["battery"] == "not available"


@pytest.mark.asyncio
async def test_registry_enforces_permissions_and_handles_unknown(
    tmp_path: Path,
) -> None:
    manager = PermissionManager(tmp_path / "permissions.json")
    manager.set_policy("launch_app", PermissionPolicy.DENY)
    registry = ToolRegistry(manager)
    names = {declaration["name"] for declaration in registry.get_gemini_declarations()}
    assert {
        "launch_app",
        "list_windows",
        "focus_window",
        "close_window",
        "capture_screen",
        "open_url",
        "get_clipboard",
        "set_clipboard",
        "get_system_info",
    } <= names
    denied = await registry.execute_tool("launch_app", {"app_name": "notepad"})
    assert not denied.success and "رد شد" in denied.output
    unknown = await registry.execute_tool("unregistered", {})
    assert not unknown.success


class BrokenTool(BaseTool):
    name = "broken_test"
    description = "test"
    parameters_schema = {"type": "object", "properties": {}}

    async def execute(self, **kwargs) -> ToolResult:
        raise RuntimeError("unexpected")


@pytest.mark.asyncio
async def test_registry_validates_arguments_and_rejects_duplicate_names(
    tmp_path: Path,
) -> None:
    manager = PermissionManager(tmp_path / "permissions.json")
    registry = ToolRegistry(manager)
    tool = BrokenTool()
    registry.register(tool)
    invalid = await registry.execute_tool("broken_test", {"unexpected": True})
    assert not invalid.success
    assert "unexpected" not in invalid.output
    with pytest.raises(ValueError, match="already registered"):
        registry.register(BrokenTool())


@pytest.mark.asyncio
async def test_ui_automation_requires_approval_and_uses_named_control(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[tuple[str, str, str, str, str]] = []
    monkeypatch.setattr(
        InteractWithWindowTool,
        "_perform",
        staticmethod(lambda *args: calls.append(args)),
    )
    manager = PermissionManager(tmp_path / "permissions.json")
    registry = ToolRegistry(manager)
    arguments = {
        "action": "type_text",
        "window_query": "Editor",
        "control_name": "Document",
        "text": "safe input",
    }
    denied = await registry.execute_tool("interact_with_window", arguments)
    assert not denied.success and not calls

    async def approve(_request) -> bool:
        return True

    manager.confirmation_callback = approve
    approved = await registry.execute_tool("interact_with_window", arguments)
    assert approved.success
    assert calls == [("type_text", "editor", "document", "safe input", "")]


@pytest.mark.asyncio
async def test_registry_turns_tool_errors_into_results(tmp_path: Path) -> None:
    manager = PermissionManager(tmp_path / "permissions.json")
    manager.set_policy("broken_test", PermissionPolicy.ALLOW)
    registry = ToolRegistry(manager)
    registry.register(BrokenTool())
    result = await registry.execute_tool("broken_test")
    assert not result.success and "RuntimeError" in result.output
