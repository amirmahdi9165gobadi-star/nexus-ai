from __future__ import annotations

import pytest

from nexus.tools.apps import LaunchAppTool


def test_launch_app_blocks_non_allowlisted_app() -> None:
    tool = LaunchAppTool(allowlisted_apps=["notepad", "calculator"])

    with pytest.raises(PermissionError):
        tool.run(app_name="powershell")


def test_launch_app_allows_allowlisted_app(monkeypatch: pytest.MonkeyPatch) -> None:
    launched: list[str] = []
    monkeypatch.setattr("subprocess.Popen", lambda cmd, *a, **kw: launched.append(str(cmd)))

    tool = LaunchAppTool(allowlisted_apps=["notepad", "calculator"])
    result = tool.run(app_name="notepad")

    assert result is not None
    assert len(launched) == 1
