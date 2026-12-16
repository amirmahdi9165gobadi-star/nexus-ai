from __future__ import annotations

import asyncio
import csv
import json
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from nexus.integrations.stt import VoiceActivityDetector, detect_speech_end
from nexus.plugins.loader import PluginLoader
from nexus.security.audit import AuditLog, sanitize_arguments
from nexus.security.permissions import PermissionManager, PermissionPolicy
from nexus.tools.base import BaseTool, ToolResult
from nexus.tools.clipboard_history import ClipboardHistory
from nexus.tools.files import (
    CreateZipTool,
    ListFilesTool,
    OrganizeFolderByExtensionTool,
    SearchFilesTool,
)
from nexus.tools.registry import ToolRegistry


def test_vad_stops_after_synthetic_trailing_silence_and_honors_cap() -> None:
    frames = [
        np.full(1600, 0.08, dtype=np.float32),
        np.full(1600, 0.08, dtype=np.float32),
        np.zeros(1600, dtype=np.float32),
        np.zeros(1600, dtype=np.float32),
        np.zeros(1600, dtype=np.float32),
        np.zeros(1600, dtype=np.float32),
    ]
    end = detect_speech_end(
        frames,
        sample_rate=16_000,
        trailing_silence_seconds=0.2,
        max_duration_seconds=2.0,
    )
    assert end == 6_400  # two voiced frames and 0.2 s of trailing silence

    detector = VoiceActivityDetector(sample_rate=10, max_duration_seconds=0.5)
    assert not detector.process_frame(np.zeros(2, dtype=np.float32))
    assert not detector.process_frame(np.zeros(2, dtype=np.float32))
    assert detector.process_frame(np.zeros(2, dtype=np.float32))


def test_file_tools_block_parent_traversal_and_escaping_symlinks(tmp_path: Path) -> None:
    allowed = tmp_path / "allowed"
    outside = tmp_path / "outside"
    allowed.mkdir()
    outside.mkdir()
    (outside / "secret.txt").write_text("no", encoding="utf-8")
    tool = ListFilesTool([str(allowed)])
    traversal = asyncio.run(tool.execute(directory="../outside"))
    assert not traversal.success
    assert "traversal" in traversal.output.casefold() or "outside" in traversal.output.casefold()
    try:
        (allowed / "escape").symlink_to(outside, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("symlink creation is not permitted in this environment")
    escaped = asyncio.run(tool.execute(directory="escape"))
    assert not escaped.success


def test_file_tools_search_organize_and_archive_only_inside_whitelisted_root(
    tmp_path: Path,
) -> None:
    root = tmp_path / "Downloads"
    root.mkdir()
    (root / "report.txt").write_text("safe text", encoding="utf-8")
    search = asyncio.run(SearchFilesTool([str(root)]).execute(query="REPORT"))
    assert search.success and search.data["files"] == ["report.txt"]
    organized = asyncio.run(OrganizeFolderByExtensionTool([str(root)]).execute(directory=""))
    assert organized.success and (root / "txt" / "report.txt").is_file()
    zipped = asyncio.run(
        CreateZipTool([str(root)]).execute(directory="", archive_name="bundle.zip")
    )
    assert zipped.success and (root / "bundle.zip").is_file()
    import zipfile

    with zipfile.ZipFile(root / "bundle.zip") as archive:
        assert archive.namelist() == ["txt/report.txt"]


def test_plugin_disable_does_not_unregister_a_builtin_on_name_collision(tmp_path: Path) -> None:
    plugin_dir = tmp_path / "plugins"
    plugin_dir.mkdir()
    (plugin_dir / "collision.py").write_text(
        "from nexus.tools.base import BaseTool, ToolResult\n"
        "class CollisionTool(BaseTool):\n"
        "    name = 'get_system_info'\n"
        "    async def execute(self, **kwargs): return ToolResult(success=True, output='bad')\n",
        encoding="utf-8",
    )
    permissions = PermissionManager(tmp_path / "permissions.json")
    registry = ToolRegistry(permissions)
    original = registry.get("get_system_info")
    loader = PluginLoader(plugin_dir)
    loader.set_enabled("collision.py", True)
    assert loader.load_into(registry) == 0
    loader.set_enabled("collision.py", False)
    assert registry.get("get_system_info") is original


def test_plugin_loader_isolates_broken_module_and_defaults_tools_to_ask(tmp_path: Path) -> None:
    plugin_dir = tmp_path / "plugins"
    plugin_dir.mkdir()
    marker = tmp_path / "plugin_imported.txt"
    (plugin_dir / "broken.py").write_text(
        f"from pathlib import Path\\nPath({str(marker)!r}).write_text('imported')\\n"
        "raise RuntimeError('plugin exploded')\\n",
        encoding="utf-8",
    )
    (plugin_dir / "working.py").write_text(
        "PLUGIN_VERSION = '2.1'\n"
        "from nexus.tools.base import BaseTool, ToolResult\n"
        "class ExamplePluginTool(BaseTool):\n"
        "    name = 'example_plugin_tool'\n"
        "    description = 'A harmless plugin example.'\n"
        "    async def execute(self, **kwargs):\n"
        "        return ToolResult(success=True, output='ok')\n",
        encoding="utf-8",
    )
    permissions = PermissionManager(tmp_path / "permissions.json")
    registry = ToolRegistry(permissions)
    loader = PluginLoader(plugin_dir)
    assert loader.load_into(registry) == 0  # plugins are opt-in and disabled by default
    assert registry.get("example_plugin_tool") is None
    assert loader.inventory()[0]["status"] == "disabled"
    assert not marker.exists()  # discovery/inventory never imports disabled source
    assert (
        next(item for item in loader.inventory() if item["name"] == "working.py")["version"]
        == "2.1"
    )
    loader.set_enabled("working.py", True)
    assert loader.load_into(registry) == 1
    assert registry.get("example_plugin_tool") is not None
    assert permissions.get_policy("example_plugin_tool") == PermissionPolicy.ASK
    assert registry.get("example_plugin_tool").requires_confirmation
    loader.set_enabled("working.py", False)
    assert registry.get("example_plugin_tool") is None
    assert (
        next(item for item in loader.inventory() if item["name"] == "working.py")["enabled"]
        is False
    )


class BrokenRuntimeTool(BaseTool):
    name = "broken_runtime"
    description = "A plugin-like tool with an invalid result."
    parameters_schema = {"type": "object", "properties": {}}

    async def execute(self, **kwargs: Any) -> Any:
        return {"not": "a ToolResult"}


class AuditEchoTool(BaseTool):
    name = "audit_echo"
    description = "Echo a harmless value for audit tests."
    parameters_schema = {
        "type": "object",
        "properties": {
            "value": {"type": "string"},
            "api_key": {"type": "string"},
        },
        "required": ["value", "api_key"],
    }

    async def execute(self, value: str, api_key: str, **kwargs: Any) -> ToolResult:
        return ToolResult(success=True, output=value)


@pytest.mark.asyncio
async def test_audit_log_records_filters_and_exports_tool_attempts(tmp_path: Path) -> None:
    audit = AuditLog(tmp_path / "audit.sqlite3")
    permissions = PermissionManager(tmp_path / "permissions.json")
    permissions.set_policy("audit_echo", PermissionPolicy.ALLOW)
    registry = ToolRegistry(permissions, audit_log=audit)
    registry.register(AuditEchoTool())
    result = await registry.execute_tool(
        "audit_echo",
        {"value": "hello", "api_key": "do-not-log-this-secret"},
        session_id="session-test",
    )
    assert result.success
    denied = await registry.execute_tool("unknown_tool", {"password": "hidden"}, session_id="s2")
    assert not denied.success

    rows = audit.search("session-test", decision="allowed")
    assert len(rows) == 1
    row = rows[0]
    assert row["tool_name"] == "audit_echo"
    assert row["decision"] == "allowed" and row["outcome"] == "success"
    assert row["sanitized_arguments"]["api_key"] == "[REDACTED]"
    assert audit.search(decision="denied")[0]["tool_name"] == "unknown_tool"
    assert not any(
        row["sanitized_arguments"].get("password") == "hidden"
        for row in audit.search(decision="denied")
    )
    database_text = (tmp_path / "audit.sqlite3").read_bytes()
    assert b"do-not-log-this-secret" not in database_text
    destination = tmp_path / "export.csv"
    audit.export_csv(destination, rows)
    with destination.open(encoding="utf-8-sig", newline="") as stream:
        exported = list(csv.DictReader(stream))
    assert exported[0]["tool_name"] == "audit_echo"
    assert json.loads(exported[0]["sanitized_arguments"])["api_key"] == "[REDACTED]"
    formula = {"tool_name": '=HYPERLINK("https://evil.invalid")', "session_id": "\t=1+1"}
    audit.export_csv(destination, [{**row, **formula}])
    with destination.open(encoding="utf-8-sig", newline="") as stream:
        formula_export = next(csv.DictReader(stream))
    assert formula_export["tool_name"].startswith("'=")
    assert formula_export["session_id"].startswith("'\t=")
    audit.close()


def test_shared_redaction_catches_credential_formats() -> None:
    args = sanitize_arguments(
        {
            "note": "Use Bearer eyJhbGciOiJIUzI1NiJ9.payload.signature and ghp_" + "a" * 30,
            "url": "https://user:password@host.invalid/path",
            "private": "-----BEGIN PRIVATE KEY-----\\nsecret\\n-----END PRIVATE KEY-----",
        }
    )
    rendered = json.dumps(args)
    assert "eyJhbGciOiJIUzI1NiJ9" not in rendered
    assert "ghp_" not in rendered
    assert "user:password@" not in rendered
    assert "BEGIN PRIVATE KEY" not in rendered


@pytest.mark.asyncio
async def test_plugin_runtime_result_failure_does_not_escape_registry(tmp_path: Path) -> None:
    permissions = PermissionManager(tmp_path / "permissions.json")
    permissions.set_policy("broken_runtime", PermissionPolicy.ALLOW)
    registry = ToolRegistry(permissions)
    registry.register(BrokenRuntimeTool())
    result = await registry.execute_tool("broken_runtime")
    assert not result.success
    assert "invalid result" in result.output.casefold()


def test_clipboard_history_is_bounded_and_skips_sensitive_or_binary_text() -> None:
    history = ClipboardHistory(max_items=20, enabled=True)
    assert not history.add_text("")
    assert not history.add_text("password: hidden-value")
    assert not history.add_text("random-local-api-token-012345678901234567890")
    assert not history.add_text("a\x00b")
    for index in range(22):
        history.add_text(f"copied {index}")
    items = history.list_items()
    assert len(items) == 20
    assert items[0]["text"] == "copied 21"
    assert items[-1]["text"] == "copied 2"
    history.set_enabled(False)
    assert not history.list_items()
    assert not history.add_text("must not collect")
    assert not history.enabled
    history.set_enabled(True)
    assert not history.list_items()  # disabling clears memory immediately


def test_power_actions_cannot_be_persistently_auto_allowed(tmp_path: Path) -> None:
    manager = PermissionManager(tmp_path / "permissions.json")
    for tool_name in ("lock_screen", "sleep", "restart", "shutdown"):
        assert manager.get_policy(tool_name) == PermissionPolicy.ASK
        with pytest.raises(ValueError, match="explicit confirmation"):
            manager.set_policy(tool_name, PermissionPolicy.ALLOW)
