"""NEXUS AI application entry point and graceful lifecycle management."""

from __future__ import annotations

import sys
import concurrent.futures
import uvicorn
from PySide6.QtWidgets import QApplication, QMessageBox
from nexus.ai.gemini_provider import GeminiProvider
from nexus.ai.orchestrator import AIOrchestrator
from nexus.ai.runtime import AsyncRuntime
from nexus.backend.server import create_app
from nexus.config import AppSettings, config, logger
from nexus.integrations.stt import SpeechToTextEngine
from nexus.integrations.tts import TextToSpeechEngine
from nexus.memory.store import MemoryStore
from nexus.security.permissions import PermissionManager
from nexus.security.vault import SecretVault
from nexus.tools.registry import ToolRegistry
from nexus.ui.app import ClipboardBridge, NexusMainWindow, PermissionBridge
from nexus.ui.dialogs import ApiKeyDialog


def main() -> int:
    qt_app = QApplication(sys.argv)
    qt_app.setApplicationName(config.app_name)
    qt_app.setQuitOnLastWindowClosed(False)

    settings = AppSettings(config.settings_file)
    vault = SecretVault()
    if not vault.has_gemini_api_key():
        dialog = ApiKeyDialog(vault)
        if dialog.exec() != ApiKeyDialog.DialogCode.Accepted:
            QMessageBox.critical(None, "Exit", "A Gemini API key is required to start NEXUS AI.")
            return 1

    api_key = vault.get_gemini_api_key()
    if not api_key:
        QMessageBox.critical(None, "Credential error", "No valid Gemini API key is available.")
        return 1

    memory = MemoryStore(config.database_file)
    permissions = PermissionManager(config.permissions_file)
    clipboard_bridge = ClipboardBridge(qt_app)
    registry = ToolRegistry(permissions, memory, clipboard_bridge)
    provider = GeminiProvider(
        api_key=api_key,
        model_name=settings.model_name,
        timeout_seconds=config.request_timeout_seconds,
    )
    orchestrator = AIOrchestrator(provider, registry, memory, config.max_tool_iterations)
    stt = SpeechToTextEngine(
        model_size=settings.whisper_model_size,
        device=config.whisper_device,
        compute_type=config.whisper_compute_type,
    )
    tts = TextToSpeechEngine(voices=settings.tts_voices)
    runtime = AsyncRuntime()
    runtime.start()

    window = NexusMainWindow(orchestrator, stt, tts, vault, runtime, memory, permissions, settings)
    bridge = PermissionBridge(window, permissions)
    permissions.confirmation_callback = bridge.ask_user

    server = uvicorn.Server(
        uvicorn.Config(
            create_app(orchestrator),
            host=config.host,
            port=config.port,
            log_level="warning",
            lifespan="on",
        )
    )

    async def serve() -> None:
        await server.serve()

    server_future = runtime.submit(serve())
    logger.info("NEXUS AI started")
    window.show()
    exit_code = qt_app.exec()

    window.cancel_background_work()
    server.should_exit = True
    try:
        server_future.result(timeout=10)
    except concurrent.futures.TimeoutError:
        server.force_exit = True
        server_future.cancel()
    except Exception as exc:
        logger.warning("API server shutdown ended with %s", type(exc).__name__)
    try:
        runtime.submit(provider.close()).result(timeout=5)
    except Exception as exc:
        logger.warning("Provider did not shut down cleanly (%s)", type(exc).__name__)
    try:
        runtime.stop(timeout=40)
    except TimeoutError as exc:
        logger.error("Async runtime shutdown failed: %s", exc)
    window.cleanup_audio()
    memory.close()
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
