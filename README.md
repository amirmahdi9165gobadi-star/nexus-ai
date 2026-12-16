# NEXUS AI

NEXUS AI is a Windows-focused desktop assistant built with Python 3.12+, PySide6, SQLite, and pluggable AI-provider adapters. This repository is under active development; it is **not represented as production-ready**. Review the privacy, trust, and platform limitations below before enabling integrations or plugins.

## Implementation status

### Implemented (covered by code and automated tests)

- PySide6 chat interface, session persistence/search, cancellation, tray controls, settings, sanitized Markdown rendering, and a local authenticated FastAPI adapter.
- Provider adapters for Google Gemini, OpenAI-compatible APIs, and Ollama; provider selection, optional fast provider, ordered fallback, timeouts, and typed provider errors. Provider availability/configuration depends on credentials and reachable endpoints.
- Tool registry with JSON Schema argument validation, deny-on-missing-confirmation for `ASK`, central permission policies, and audit records for calls routed through the registry (including unknown-tool attempts).
- File tools restricted to user-configured roots, with path containment checks and symlink protections; screen capture, Windows window/UIA, clipboard, system, media, URL, and memory tools.
- User-installed Python plugin inventory and enablement. Plugins are **disabled by default**, and enabling one is explicit. Plugin tools start at `ASK`; disabling unregisters their tools so later registry calls are denied. Plugin controls show source path, statically read version metadata, and load state.
- Optional clipboard history, **off by default**. When enabled from Settings, plain-text clipboard changes may be retained in a bounded in-memory buffer. The Settings panel shows its state and provides a one-click clear action. Disabling it clears the buffer and stops future collection. It is not written to disk.
- SQLite conversation/fact storage, credential-pattern redaction, bounded audit argument sanitization, and CSV-formula guarding.
- Voice activity detection utilities, local faster-whisper speech recognition, and Edge TTS integration. Voice behavior depends on device, model, and online service availability.

“Implemented” describes repository behavior and automated test coverage; it does not mean every Windows device, provider, or adversarial input has been independently validated.

### Partial / requires environment-specific validation

- Windows UI Automation, native clipboard behavior, global hotkeys, audio devices, OS credential storage, COM integrations, and the packaged executable require testing on supported Windows hardware. CI compilation/package success is not hardware validation.
- Provider tests use mocks for request/error cases. Real credentials, billing/quota behavior, provider-specific response variations, and local Ollama configuration must be checked by the operator.
- Secret detection is heuristic. It reduces accidental persistence of common credential formats but cannot recognize every secret.
- File containment tests cover selected traversal/symlink cases; they do not prove race-free behavior against concurrent filesystem mutation or every reparse-point/archive edge case.
- The audit trail covers registry dispatch attempts. It is not a complete tamper-proof system audit, and operations performed directly outside the registry are not covered. SQLite/database permissions and the local user account remain part of the trust boundary.

### Roadmap / not implemented

- Process-isolated plugin execution with an enforceable capability model. Python plugins currently run in the application process and cannot be safely sandboxed or forcibly stopped.
- Hardware certification, exhaustive filesystem race/reparse-point testing, formal security review, and a guarantee of complete secret detection or complete audit coverage.
- Signed plugin distribution, dependency lockfile/SBOM policy, and release signing.

## Providers and network behavior

The provider factory currently includes:

| Adapter | Configuration | Credential/network behavior |
|---|---|---|
| Gemini | Model and provider settings in Settings | API key held in the OS credential vault; requests go to Google. |
| OpenAI-compatible | Base URL, model, provider settings in Settings | API key held in the OS credential vault; requests go to the configured endpoint. Compatibility and endpoint trust vary. |
| Ollama | Base URL and model in Settings | Uses the configured local/server endpoint; it is not guaranteed to be on the same machine unless configured that way. |

Fallback is attempted for transient provider failures; authentication and invalid-request failures are not silently treated as recoverable. Settings JSON is intended for non-secret configuration, not API keys. Do not put credentials in endpoint URLs, plugin source, issue reports, or logs. Speech recognition runs locally after the selected Whisper model is installed/downloaded; Edge TTS sends speech text to Microsoft's online service. Model download and provider network traffic can occur during normal use.

## Privacy and security boundaries

- **Plugins:** A plugin is arbitrary Python code running in-process with the permissions of the NEXUS AI user. This is **not a security sandbox**. Once enabled, module import code can access files, credentials available to that account, the network, and other process resources without going through NEXUS tools. Tool permission prompts do not constrain arbitrary plugin code. Disabling blocks future registered-tool dispatches, but may not stop code or background work already started; restart the application to fully unload the process. Enable only source code you personally trust. Process isolation is future architecture, not a current protection.
- **Permissions:** Unknown tools are rejected by the registry; malformed tool arguments fail schema validation. `ASK` fails closed if no UI confirmation callback exists. Power actions (lock, sleep, restart, shutdown) cannot be persistently set to `ALLOW`; confirm them deliberately. A compromised plugin is outside these guarantees.
- **Clipboard:** Collection is opt-in, off by default, bounded, memory-only, and can be cleared from Settings. Common credential-shaped text and opaque long tokens are filtered, but filtering is not infallible. Avoid enabling this feature on shared or sensitive workstations unless appropriate.
- **Files:** File tools operate within configured roots and apply canonical path/symlink checks. This is not a complete defense against every filesystem race or platform-specific reparse point. Configure only directories you intend the assistant to access. Archive creation and file organization can alter files and require tool permission.
- **Audit and memory:** Chat, saved facts, and audit events are stored locally and are not encrypted by NEXUS AI. The audit log is an application record, not a tamper-resistant forensic log. Redaction is best-effort. CSV exports are guarded against common spreadsheet formula injection but should still be handled as untrusted data.
- **Network/API:** Chat context and any submitted images are sent to the selected model provider. Edge TTS sends text to an online service. The optional local API binds to loopback by default and uses a bearer token; do not expose it on a network interface without separately designing and reviewing authentication, origin, and deployment controls. Treat the copied bearer token as a password.
- **Credentials:** Provider keys are stored through the operating-system credential vault where available. The vault backend's security depends on the operating system and keyring configuration. Never commit credentials or paste them into logs/reports.

## Requirements and installation

- Windows 11 is the primary target; Python 3.12 or newer is required.
- Provider credentials/endpoints as applicable. Ollama must be installed and serving the configured model if selected.
- Microphone access is required for voice input; Edge TTS requires network access for speech output.

In PowerShell:

```powershell
py -3.12 -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -e ".[dev]"
python -m nexus.main
```

The desktop application can configure providers and credentials in Settings. Gemini/OpenAI-compatible credentials are stored through the OS credential-vault integration, not in ordinary settings JSON. Protect the Windows account and machine accordingly.

## Settings

Settings include provider selection/fallbacks, voice options, tool policies, allowed file roots, plugin inventory and opt-in controls, clipboard-history opt-in/clear, memory controls, and hotkeys. Clipboard history remains off unless explicitly enabled. Plugin source files are discovered under the application's user-data `plugins` directory; they are not enabled simply because they are present. Enabling a plugin takes effect after restart. Disabling it unregisters its tools immediately and recommends restarting to unload its in-process code.

Permission policies are `ALLOW`, `ASK`, and `DENY`. Review them before use. Read-only or low-risk policies may be configured for convenience, but a persistent `ALLOW` is not appropriate for destructive or privacy-sensitive operations. UI confirmation is required for `ASK`; absent or failed confirmation denies execution.

## Local API

The optional FastAPI adapter listens on `127.0.0.1:8765` by default. `/health` is public; chat and WebSocket routes require a bearer token. It is intended for local integrations, not direct public exposure. Confirm the current implementation and token handling in `src/nexus/backend/server.py` before integrating another client. Do not forward this port or bind it to a non-loopback interface without a separate security review.

## Development and validation

The Windows CI workflow runs the following on Windows/Python 3.12 and packages `dist/NexusAI.exe`:

```powershell
python -m compileall -q src tests
ruff check src tests
ruff format --check src tests
mypy
pytest -v
pyinstaller --clean --noconfirm nexus.spec
```

Local Linux test results do not validate native Windows UI Automation, COM lifecycle, clipboard ownership, power actions, microphone hardware, or the Windows PyInstaller bootloader. Mocks are not evidence of real hardware behavior. Review CI artifacts and test the packaged executable on a clean Windows machine before release.

## Release checklist

- [ ] Review every diff and dependency change; inspect dependency licenses and security advisories.
- [ ] Resolve project licensing: this repository currently has no top-level `LICENSE` file; do not redistribute until the intended license is documented.
- [ ] Run compileall, Ruff lint/format, mypy, and the full `pytest -v` suite on the supported Python version.
- [ ] Build with PyInstaller on Windows and run startup/shutdown smoke tests on a clean supported Windows machine.
- [ ] Exercise provider switching, failure/fallback behavior, and credential non-disclosure using independent test configurations; verify live endpoint behavior only with authorized credentials.
- [ ] Review tool permission policy and file-root configuration; test power-action confirmation and missing-confirmation fail-closed behavior.
- [ ] Review clipboard opt-in, indicator, immediate disable/clear behavior, and sensitive-text filtering.
- [ ] Review plugin source and dependencies before enabling; confirm the in-process/no-sandbox warning is visible.
- [ ] Check logs, settings, audit database, exports, and crash reports for secrets or personal data.
- [ ] Confirm privacy/network disclosures, version, license, provenance, and release artifacts; do not claim hardware tests that were not performed.

## License and dependencies

No top-level `LICENSE` file is present in the repository at the time of this review. The project license and redistribution terms are therefore unresolved. Dependency version constraints are ranges rather than a fully pinned lockfile; review transitive dependency licenses and advisories for each release.
