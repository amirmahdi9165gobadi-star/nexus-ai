# NEXUS AI

A local-first Windows desktop AI assistant built with Python 3.12+, PySide6, FastAPI, and Google's Gemini API.

## Capabilities

- **Cyber-dark desktop workspace:** collapsible session sidebar, search, rename/delete, Markdown/code rendering, Persian RTL and English/Turkish LTR, cancelable requests, status indicator, tray toggle, and settings.
- **One asyncio runtime:** desktop work and the local FastAPI server share a persistent background loop; provider and shared memory state are not recreated across per-request event loops.
- **Persistent memory:** SQLite in WAL mode, multi-session chat history, auto-titles, search, history trimming, long-term facts, and safe one-time migration from the previous `memory.json` format.
- **Gemini tools:** permission-gated app launch, window management, screen capture, clipboard read/write, system status, validated HTTP(S) links, and long-term memory facts.
- **Voice:** local faster-whisper transcription and edge-tts speech output, with configurable recording length, models, voices, and automatic reply speech.
- **Credentials and permissions:** Gemini credentials use the OS keyring (Windows Credential Locker on Windows) with `GEMINI_API_KEY` as a validated fallback. Policies support allow, ask, and deny; confirmations offer allow/deny once and always.
- **Local API:** FastAPI `/health`, `/chat`, and `/ws`, bound to loopback by default.

The current Gemini request path returns completed turns rather than token-by-token UI streaming. Request cancellation, network timeouts, and the full tool-calling loop are supported.

## Requirements and installation

- Windows 10/11 and Python 3.12+
- A Gemini API key from Google AI Studio

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -e ".[dev]"
python -m nexus.main
```

The first launch asks for a key and stores it in the operating-system credential vault. You may instead define `GEMINI_API_KEY` before launch. Keys are not stored in JSON settings or application logs.

## Local data

The application stores its database, settings, permissions, and rotating logs below `%LOCALAPPDATA%\NexusAI`. SQLite uses WAL mode. Existing `memory.json` files are preserved as `.json.migrated` after a successful import. Chat and memory data remain on the local computer; Gemini requests are sent to Google's API.

## Tests, lint, and packaging

```powershell
python -m compileall -q src tests
ruff check src tests
ruff format --check src tests
pytest -v
pyinstaller --clean --noconfirm nexus.spec
```

The Windows CI workflow runs these checks on Python 3.12 and publishes `dist/NexusAI.exe` as a workflow artifact.

## Project layout

```text
src/nexus/
  ai/            Provider abstraction, Gemini integration, orchestrator, async runtime
  backend/       Local FastAPI endpoints
  integrations/  Whisper STT and edge-tts
  memory/        SQLite sessions, messages, search, and user facts
  security/      Tool policies and OS credential vault
  tools/         Windows, screen, clipboard, system, URL, and memory tools
  ui/            PySide6 application and dialogs
```
