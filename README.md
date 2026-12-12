# NEXUS AI

NEXUS AI is a local-first Windows 11 desktop assistant built with Python 3.12+, PySide6, FastAPI, SQLite, and the official Google Gen AI Python SDK. The desktop client currently supports **Gemini only**. Its local FastAPI adapter is separate from the UI; chat messages from the desktop window do not pass through that adapter.

## Implemented capabilities

- **Desktop chat:** PySide6 chat window, persistent session list/search/rename/delete, message input, loading/error state, streamed Gemini text, Stop/Cancel, tray controls, and settings.
- **Quick access:** Windows `RegisterHotKey` toggles a frameless, top-centered command palette (default `Alt+Space`) with inline streamed replies and an Open in Full Chat action. A second global hotkey (default `Ctrl+Shift+N`) captures selected text into a cursor-positioned action popup with Translate (Persian/Turkish/English), Fix & Polish, three-bullet Summary, and Explain Simply. Quick-action model calls are text-only: they receive no conversation history or saved facts, and the orchestrator disables tool declarations and refuses any function-call response, so they cannot trigger desktop tools or screenshots. The popup snapshots Qt-exposed clipboard formats, temporarily places a marker before sending Ctrl+C, then restores the previous formats; selection capture is bounded by an event-driven timeout. Copy explicitly replaces clipboard contents with the result.
- **Safe message rendering:** Markdown is sanitized using an HTML allowlist; untrusted HTML and remote images are removed, and links are restricted before opening.
- **Text-first screen context:** the assistant can read the active window title, process and accessible UI Automation text before asking to capture an image. UIA text is capped at 4,000 characters and has a timeout/fallback.
- **On-demand screenshots:** active window, primary monitor, or all monitors; image width capped at 1,280 pixels; WebP quality 70; per-chat perceptual deduplication. Capture is permission-gated and does not poll continuously.
- **Windows tools:** list visible windows, focus/close a title-matched window, launch a fixed allowlist of installed applications, and perform named-control UIA click/type/limited-key actions. UI interaction, screen capture, launch, close, clipboard access, and URL opening use the central permission manager. Unknown tools and invalid JSON-schema arguments are rejected.
- **Gemini requests:** structured function calling, context limits, streamed responses, per-request timeouts, bounded retries for transient transport/server/rate-limit failures, and safe user-facing errors.
- **Local memory:** SQLite WAL chat sessions and saved facts, retention limits, legacy JSON import, corruption preservation/reinitialization, and basic lexical fact matching. It is **not semantic/vector memory**. Secret-like values matching common API-key/password patterns are redacted before local message/fact persistence; this is a safeguard, not a guarantee that all secrets can be detected.
- **Optional voice features:** local faster-whisper speech recognition using the selected/default microphone and Auto/Persian/Turkish/English language settings; Edge TTS speech output. STT/model/audio imports are deferred until use. Edge TTS sends text to its online service; it is not offline synthesis.
- **Credentials:** Gemini keys are stored in the operating-system credential vault, with `GEMINI_API_KEY` as a retrieval fallback. The local API bearer token is stored in the credential vault separately.

## Architecture

```text
PySide6 UI ── Qt signals/slots ── background worker ── shared asyncio runtime
                                                       ├─ Gemini provider
                                                       ├─ AI orchestrator ── validated tool registry
                                                       ├─ SQLite memory
                                                       └─ authenticated loopback FastAPI adapter
```

The desktop application does not use an HTTP client to talk to its own backend. The API is for explicitly authorized local integrations and is protected by a bearer token; `/health` is public. The backend starts only when a local API token can be securely loaded/stored. It binds to `127.0.0.1` by default. WebSocket requests require the token and non-loopback browser origins are rejected.

### Repository map

```text
src/nexus/
  ai/            Provider contract, Gemini SDK implementation, orchestrator, async runtime
  backend/       Authenticated local FastAPI HTTP/WebSocket adapter
  integrations/  Lazy STT and TTS integrations
  memory/        SQLite sessions, messages, saved facts, migration/recovery
  security/      Central tool permission manager and OS credential vault
  tools/         Validated Windows, UIA, screen, clipboard, system, URL, and fact tools
  ui/            PySide6 application, dialogs, and sanitized Markdown renderer
  config.py      Runtime paths, settings, and rotating application logs
nexus.spec       PyInstaller Windows application specification
tests/           Unit/integration tests with mocked external APIs and desktop operations
```

## Requirements and installation

- Windows 11 (Windows 10 may work but is not the primary target)
- Python 3.12 or newer
- Gemini API key from Google AI Studio
- Microphone and Windows microphone privacy permission for speech input

In PowerShell:

```powershell
py -3.12 -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -e ".[dev]"
python -m nexus.main
```

The first launch asks for a Gemini key and stores it in Windows Credential Locker through `keyring`. Alternatively, set `GEMINI_API_KEY` in the process environment before launch. Never put credentials in source files or committed settings.

The default dependency set includes the voice and image packages used by the application; those packages are imported lazily so their native/model startup work is avoided until the relevant feature is used. The first Whisper use may download the selected model and can take substantially longer than application startup.

## Settings and permissions

Open **Settings** in the desktop application to configure the Gemini model, replace the key, set tool policies, edit saved facts, clear chat history, configure voice model/language/microphone/voices, and enable or customize the global quick-access hotkeys. Hotkey syntax uses a modifier plus one key (for example `Alt+Space` or `Ctrl+Shift+N`). Windows conflicts and unavailable registrations are logged and shown in the main window status; they do not block startup. The local API token can be copied from Settings; treat it like a password and send it only in an `Authorization: Bearer <token>` header. It is not written to the settings JSON file.

Permission policies are `ALLOW`, `ASK`, and `DENY`. Sensitive tools default to `ASK`; if approval is required but no UI approval callback exists, execution is denied. The model cannot change its own permission policy. `get_active_window_text` and read-only low-risk tools have explicit defaults; review or change policies in Settings.

## Local data and privacy

Application data and rotating logs are stored under `%LOCALAPPDATA%\NexusAI` (or `~/.nexus_ai` when `LOCALAPPDATA` is unavailable). The SQLite database uses WAL mode. If SQLite reports a corrupt database, the original database and sidecars are preserved with a `.corrupt-*` name and a fresh database is initialized; automatic salvage of corrupt bytes is not claimed. Legacy `memory.json` is migrated only after a successful import and then renamed.

Conversation contents and images used for a request are sent to Google's Gemini API. Speech recognition runs locally after the Whisper model is available. Text-to-speech uses Microsoft's Edge TTS service and sends the spoken text over the network. Local chat history is not encrypted by NEXUS; rely on the Windows account/device protections and use the clear/delete controls when appropriate. Secret-pattern redaction is heuristic and does not replace user care.

## Local API

The API is hosted on loopback at `127.0.0.1:8765` by default:

- `GET /health` — public health/version response.
- `POST /chat` — requires `Authorization: Bearer <local-token>` and a validated JSON body (`message`, optional `session_id`).
- `WS /ws` — requires the bearer token, validates message size/shape, and restricts browser origins to loopback.

No permissive CORS policy is configured. The desktop chat UI does not call these endpoints. Use a local API client only if you deliberately copy and supply the token. Do not expose this service on a non-loopback interface without adding an appropriate deployment security layer.

Example (PowerShell; paste the token copied from Settings):

```powershell
$headers = @{ Authorization = "Bearer <local-token>" }
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8765/chat `
  -Headers $headers -ContentType "application/json" `
  -Body '{"message":"Hello"}'
```

## Tests, lint, and build

```powershell
python -m compileall -q src tests
ruff check src tests
ruff format --check src tests
mypy
pytest -v
pyinstaller --clean --noconfirm nexus.spec
```

The GitHub Actions workflow runs tests and packaging on Windows/Python 3.12 and uploads `dist/NexusAI.exe` as a build artifact. Reproducible local build command: `python -m pip install -e ".[dev]"` followed by `pyinstaller --clean --noconfirm nexus.spec` in a Windows 11 Python 3.12 environment. A Windows executable must be built and tested on Windows; the Linux sandbox cannot validate native Windows UI Automation or the Windows bootloader.

## Known limitations

- Gemini is the only implemented AI provider; provider selection across vendors is not implemented.
- Full live Gemini requests, live microphone capture, actual Windows UI Automation, and a Windows executable were not exercised in the Linux unit-test environment. Tests use mocks for remote/network and desktop actions.
- UIA cannot reliably inspect elevated applications or controls that do not expose accessible names. UIA interaction requires a uniquely named visible window and control; it is not arbitrary-coordinate automation.
- Window visibility, launch paths, packaged app aliases and microphone-device behavior vary by Windows installation. The app does not run arbitrary shell commands.
- Global hotkeys and selected-text capture use Windows `RegisterHotKey` and `Ctrl+C`; they are unavailable off Windows and may conflict with OS-reserved or other application hotkeys. The popup reports conflicts without blocking startup. Clipboard restoration covers MIME formats exposed by Qt; applications using private/nonstandard clipboard ownership may not restore identically. Some apps (especially elevated or protected windows) block copy automation.
- STT language/model accuracy and TTS voice availability depend on the selected model/service and were not acoustically validated for every language/device.
- Memory relevance is keyword overlap over saved facts; there are no embeddings, semantic retrieval, or automatic long-term summarization.
- In this sandbox the test suite ran under Python 3.11.2 (below the declared Python 3.12 minimum), and four Qt UI import tests were skipped because the host lacks `libGL.so.1`. Validate the complete app on the supported Windows runtime before release.

## Roadmap

- Add additional provider implementations behind `BaseAIProvider`.
- Add stronger permission audit history, backup/restore controls, and configurable local API lifecycle.
- Evaluate optional semantic memory and improve Windows end-to-end UI/audio test coverage.
