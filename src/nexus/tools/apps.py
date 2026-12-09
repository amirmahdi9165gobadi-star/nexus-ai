"""Application launcher tool for Windows."""

import shutil
import subprocess
from typing import Any

from nexus.tools.base import BaseTool, ToolResult

ALLOWED_APPS: dict[str, str] = {
    "notepad": "notepad.exe",
    "calculator": "calc.exe",
    "paint": "mspaint.exe",
    "explorer": "explorer.exe",
    "cmd": "cmd.exe",
    "powershell": "powershell.exe",
}


class LaunchAppTool(BaseTool):
    """Launches an allowlisted Windows desktop application."""

    name = "launch_app"
    description = "Launch a Windows desktop application by name (e.g., notepad, calculator, explorer)."
    requires_confirmation = True
    parameters_schema = {
        "type": "object",
        "properties": {
            "app_name": {
                "type": "string",
                "description": "Name of the application to launch.",
            }
        },
        "required": ["app_name"],
    }

    async def execute(self, app_name: str = "", **kwargs: Any) -> ToolResult:
        normalized = app_name.strip().lower()
        executable = ALLOWED_APPS.get(normalized)
        if not executable:
            return ToolResult(
                success=False,
                error=f"Application '{app_name}' is not in the allowed list: {list(ALLOWED_APPS)}",
            )

        resolved = shutil.which(executable) or executable
        try:
            proc = subprocess.Popen([resolved])
            return ToolResult(
                success=True,
                output=f"Launched {normalized} (PID {proc.pid}).",
                data={"app": normalized, "pid": proc.pid},
            )
        except OSError as exc:
            return ToolResult(success=False, error=f"Failed to launch {normalized}: {exc}")
