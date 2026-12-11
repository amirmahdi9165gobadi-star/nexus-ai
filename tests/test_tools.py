from pathlib import Path
import pytest
from nexus.security.permissions import PermissionManager, PermissionPolicy
from nexus.tools.apps import LaunchAppTool
from nexus.tools.registry import ToolRegistry


@pytest.mark.asyncio
async def test_launch_app_blocks_command_injection() -> None:
    tool = LaunchAppTool()
    res = await tool.execute(app_name="notepad.exe && calc.exe")
    assert res.success is False
    assert "غیرمجاز" in res.output


@pytest.mark.asyncio
async def test_tool_registry_enforces_permissions(tmp_path: Path) -> None:
    perm_manager = PermissionManager(tmp_path / "perm.json")
    perm_manager.set_policy("launch_app", PermissionPolicy.DENY)

    registry = ToolRegistry(perm_manager)
    declarations = registry.get_gemini_declarations()
    tool_names = {d["name"] for d in declarations}

    assert {"launch_app", "list_windows", "focus_window", "close_window", "capture_screen"}.issubset(tool_names)

    result = await registry.execute_tool("launch_app", {"app_name": "notepad"})
    assert result.success is False
    assert "رد شد" in result.output
