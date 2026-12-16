# NEXUS AI tool plugins

Place a Python file ending in `.py` in:

```text
%LOCALAPPDATA%\NexusAI\plugins\
```

NEXUS discovers plugin modules during startup. A broken module or tool constructor is logged and skipped without preventing the rest of the app from starting. Each plugin tool is registered through the normal `ToolRegistry` and its permission policy starts at **Ask**.

## Minimal example

```python
from typing import Any

from nexus.tools.base import BaseTool, ToolResult


class HelloTool(BaseTool):
    name = "hello_plugin"
    description = "Return a short greeting."
    requires_confirmation = True
    parameters_schema = {
        "type": "object",
        "properties": {"name": {"type": "string", "maxLength": 80}},
        "required": ["name"],
    }

    async def execute(self, name: str, **kwargs: Any) -> ToolResult:
        return ToolResult(success=True, output=f"Hello, {name}!")
```

Plugins are ordinary Python code and run in-process; the loader isolates plugin import and initialization exceptions but does **not** sandbox malicious code. Install only plugins from sources you trust. Plugin tools remain subject to argument validation and the user's permission policy; do not perform shell execution, destructive actions, or access paths outside user-approved scopes.
