# NEXUS AI

A production-ready Windows Desktop AI Assistant built with **Python 3.12+**, **PySide6**, **FastAPI**, and the **Google Gemini API**.

## Features

- **Modern Desktop UI (PySide6):** Floating/dockable assistant interface with system tray integration, voice controls, and permission confirmation dialogs.
- **FastAPI Backend Server:** Local asynchronous REST/WebSocket API server powering the AI orchestrator and tool execution.
- **Gemini AI Integration:** Powered by `google-genai` with structured tool calling, streaming responses, and extensible AI provider abstraction.
- **Voice Input & Output:** Local speech-to-text via `faster-whisper` (`sounddevice` + `numpy`) and natural text-to-speech via `edge-tts`.
- **Windows Automation & Vision:**
  - Launch and manage applications (`src/nexus/tools/apps.py`)
  - Window management with `pygetwindow` (`src/nexus/tools/windows.py`)
  - Screen capture with `mss` and `Pillow` (`src/nexus/tools/screen.py`)
- **Security & Permissions:**
  - Encrypted credential storage using Windows Credential Locker via `keyring` (`src/nexus/security/vault.py`)
  - Granular tool permission policies & user confirmation (`src/nexus/security/permissions.py`)
- **Persistent Memory:** Local conversation and context store (`src/nexus/memory/store.py`).
- **Extensible Plugin System:** Easily add custom tools via `BaseTool` and `ToolRegistry`.

## Architecture

```
+---------------------------------------------------------------+
|                     PySide6 Desktop UI                        |
|            (app.py, dialogs.py, Voice I/O Triggers)           |
+-------------------------------+-------------------------------+
                                | HTTP / WebSocket (httpx)
                                v
+---------------------------------------------------------------+
|                    FastAPI Backend Server                     |
|                        (server.py)                            |
+-------------------------------+-------------------------------+
                                |
                                v
+---------------------------------------------------------------+
|                       AI Orchestrator                         |
|         (orchestrator.py, gemini_provider.py, memory)         |
+---------------+-------------------------------+---------------+
                |                               |
                v                               v
+-------------------------------+-------------------------------+
|    Security & Permissions     |         Tool Registry         |
|  (vault.py, permissions.py)   | (apps, windows, screen, etc.) |
+-------------------------------+-------------------------------+
```

## Project Structure

```text
nexus-ai/
├── README.md
├── pyproject.toml
├── nexus.spec
├── src/
│   └── nexus/
│       ├── __init__.py
│       ├── config.py
│       ├── main.py
│       ├── ai/
│       │   ├── __init__.py
│       │   ├── base.py
│       │   ├── gemini_provider.py
│       │   └── orchestrator.py
│       ├── backend/
│       │   ├── __init__.py
│       │   └── server.py
│       ├── integrations/
│       │   ├── __init__.py
│       │   ├── stt.py
│       │   └── tts.py
│       ├── memory/
│       │   ├── __init__.py
│       │   └── store.py
│       ├── security/
│       │   ├── __init__.py
│       │   ├── permissions.py
│       │   └── vault.py
│       ├── tools/
│       │   ├── __init__.py
│       │   ├── apps.py
│       │   ├── base.py
│       │   ├── registry.py
│       │   ├── screen.py
│       │   └── windows.py
│       └── ui/
│           ├── __init__.py
│           ├── app.py
│           └── dialogs.py
└── tests/
    ├── __init__.py
    ├── test_memory.py
    ├── test_security.py
    └── test_tools.py
```

## Installation & Running

### Prerequisites

- Windows 10/11
- Python 3.12 or higher
- A Google Gemini API key

### Setup

```bash
git clone https://github.com/amirmahdi9165gobadi-star/nexus-ai.git
cd nexus-ai
python -m venv .venv
.venv\Scripts\activate
pip install -e ".[dev]"
```

### Run the Application

```bash
python -m nexus.main
```

### Run Tests

```bash
pytest
```

## Creating a Plugin (Custom Tool)

1. Subclass `BaseTool` in `src/nexus/tools/`:

```python
from nexus.tools.base import BaseTool, ToolResult

class MyCustomTool(BaseTool):
    name = "my_custom_tool"
    description = "Performs a custom desktop action."
    requires_confirmation = False

    async def execute(self, **kwargs) -> ToolResult:
        return ToolResult(success=True, output="Action completed")
```

2. Register your tool in `ToolRegistry` (`src/nexus/tools/registry.py`).

## Windows Packaging (PyInstaller)

Build a standalone Windows executable (`NexusAI.exe`) using the included `nexus.spec`:

```bash
pyinstaller nexus.spec
```

The compiled executable will be available at `dist/NexusAI.exe`.
