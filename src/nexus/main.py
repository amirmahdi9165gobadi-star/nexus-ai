from __future__ import annotations

import sys
import threading
import uvicorn
from PySide6.QtWidgets import QApplication, QMessageBox
from nexus.ai.gemini_provider import GeminiProvider
from nexus.ai.orchestrator import AIOrchestrator
from nexus.backend.server import create_app
from nexus.config import config, logger
from nexus.integrations.stt import SpeechToTextEngine
from nexus.integrations.tts import TextToSpeechEngine
from nexus.memory.store import MemoryStore
from nexus.security.permissions import PermissionManager
from nexus.security.vault import SecretVault
from nexus.tools.registry import ToolRegistry
from nexus.ui.app import NexusMainWindow, PermissionBridge
from nexus.ui.dialogs import ApiKeyDialog


def main() -> int:
    qt_app = QApplication(sys.argv)
    qt_app.setApplicationName(config.app_name)

    vault = SecretVault()
    if not vault.has_gemini_api_key():
        dlg = ApiKeyDialog(vault)
        if dlg.exec() != ApiKeyDialog.DialogCode.Accepted:
            QMessageBox.critical(None, "خروج", "بدون کلید Gemini API امکان اجرای دستیار وجود ندارد.")
            return 1

    api_key = vault.get_gemini_api_key()
    assert api_key is not None

    memory = MemoryStore(config.memory_file)
    perm_manager = PermissionManager(config.permissions_file)
    tool_registry = ToolRegistry(perm_manager)
    provider = GeminiProvider(api_key=api_key, model_name=config.default_model)
    orchestrator = AIOrchestrator(
        provider=provider,
        tool_registry=tool_registry,
        memory=memory,
        max_iterations=config.max_tool_iterations,
    )

    stt = SpeechToTextEngine(
        model_size=config.whisper_model_size,
        device=config.whisper_device,
        compute_type=config.whisper_compute_type,
    )
    tts = TextToSpeechEngine(voices=config.tts_voices)

    window = NexusMainWindow(orchestrator=orchestrator, stt=stt, tts=tts, vault=vault)
    bridge = PermissionBridge(window)
    perm_manager.confirmation_callback = bridge.ask_user

    fastapi_app = create_app(orchestrator)
    server_thread = threading.Thread(
        target=uvicorn.run,
        kwargs={"app": fastapi_app, "host": config.host, "port": config.port, "log_level": "warning"},
        daemon=True,
    )
    server_thread.start()
    logger.info("NEXUS AI با موفقیت راه‌اندازی شد.")

    window.show()
    return qt_app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
