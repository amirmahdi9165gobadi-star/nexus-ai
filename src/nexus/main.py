"""NEXUS AI desktop entry point with staged resource cleanup."""

from __future__ import annotations

import concurrent.futures
import sys

import uvicorn
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QMessageBox

from nexus.ai.orchestrator import AIOrchestrator
from nexus.ai.provider_factory import build_enabled_providers
from nexus.ai.router import ProviderRouter
from nexus.ai.runtime import AsyncRuntime
from nexus.backend.server import create_app
from nexus.config import AppSettings, config, logger
from nexus.integrations.stt import SpeechToTextEngine
from nexus.integrations.tts import TextToSpeechEngine
from nexus.memory.store import MemoryStore
from nexus.security.audit import AuditLog
from nexus.security.permissions import PermissionManager
from nexus.security.vault import SecretVault, SecretVaultError
from nexus.tools.clipboard_history import ClipboardHistory
from nexus.tools.registry import ToolRegistry
from nexus.plugins.loader import PluginLoader
from nexus.ui.app import AsyncWorker, ClipboardBridge, NexusMainWindow, PermissionBridge
from nexus.ui.command_palette import CommandPalette
from nexus.ui.dialogs import ApiKeyDialog
from nexus.ui.hotkeys import GlobalHotkeyManager
from nexus.ui.quick_actions import QuickActionsPopup


def main() -> int:
    qt_app = QApplication(sys.argv)
    qt_app.setApplicationName(config.app_name)
    qt_app.setQuitOnLastWindowClosed(False)

    settings = AppSettings(config.settings_file)
    vault = SecretVault()
    primary_provider_name = settings.primary_provider
    if primary_provider_name != "ollama" and not vault.get_provider_api_key(primary_provider_name):
        dialog = ApiKeyDialog(vault, provider=primary_provider_name)
        if dialog.exec() != ApiKeyDialog.DialogCode.Accepted:
            QMessageBox.critical(
                None,
                "Exit",
                f"A secure API key for {primary_provider_name} is required to start NEXUS AI.",
            )
            return 1
        if not vault.get_provider_api_key(primary_provider_name):
            QMessageBox.critical(None, "Credential error", "No valid provider key is available.")
            return 1

    memory: MemoryStore | None = None
    audit_log: AuditLog | None = None
    provider: ProviderRouter | None = None
    runtime: AsyncRuntime | None = None
    window: NexusMainWindow | None = None
    server: uvicorn.Server | None = None
    server_future: concurrent.futures.Future[None] | None = None
    hotkeys: GlobalHotkeyManager | None = None
    command_palette: CommandPalette | None = None
    quick_actions: QuickActionsPopup | None = None
    exit_code = 1
    try:
        memory = MemoryStore(config.database_file)
        try:
            local_api_token = vault.get_or_create_local_api_token()
        except SecretVaultError:
            local_api_token = None
            logger.warning("Local API disabled because secure token storage is unavailable")
        permissions = PermissionManager(config.permissions_file)
        audit_log = AuditLog(config.data_dir / "audit.db")
        clipboard_history = ClipboardHistory(enabled=settings.clipboard_history_enabled)
        clipboard_bridge = ClipboardBridge(qt_app, clipboard_history)
        registry = ToolRegistry(
            permissions,
            memory,
            clipboard_bridge,
            allowed_file_directories=settings.allowed_file_directories,
            clipboard_history=clipboard_history,
            audit_log=audit_log,
        )
        plugin_loader = PluginLoader()
        plugin_loader.load_into(registry)
        configured_providers, fallback_order, fast_provider = build_enabled_providers(
            settings, vault
        )
        provider = ProviderRouter(
            configured_providers,
            settings.primary_provider,
            fallback_order,
            fast_provider,
            settings.provider_timeout_seconds,
        )
        orchestrator = AIOrchestrator(provider, registry, memory, config.max_tool_iterations)
        stt = SpeechToTextEngine(
            model_size=settings.whisper_model_size,
            device=config.whisper_device,
            compute_type=config.whisper_compute_type,
            input_device=settings.microphone_device,
            trailing_silence_seconds=settings.voice_trailing_silence_seconds,
        )
        tts = TextToSpeechEngine(voices=settings.tts_voices)
        runtime = AsyncRuntime()
        runtime.start()

        window = NexusMainWindow(
            orchestrator,
            stt,
            tts,
            vault,
            runtime,
            memory,
            permissions,
            settings,
            audit_log,
            clipboard_history,
            plugin_loader,
        )
        bridge = PermissionBridge(window, permissions)
        permissions.confirmation_callback = bridge.ask_user

        def show_full_chat() -> None:
            if window is not None:
                window.showNormal()
                window.raise_()
                window.activateWindow()

        command_palette = CommandPalette(
            orchestrator,
            runtime,
            lambda: memory.active_session_id if memory is not None else "",
            show_full_chat,
            window,
        )
        quick_actions = QuickActionsPopup(
            orchestrator,
            runtime,
            lambda: memory.active_session_id if memory is not None else "",
            window,
        )
        hotkeys = GlobalHotkeyManager(qt_app)

        def register_hotkeys() -> None:
            palette_ok = hotkeys.bind(
                "command_palette",
                settings.command_palette_hotkey,
                command_palette.toggle,
                settings.command_palette_enabled,
            )
            quick_ok = hotkeys.bind(
                "quick_actions",
                settings.quick_actions_hotkey,
                quick_actions.capture_and_show,
                settings.quick_actions_enabled,
            )
            if not palette_ok or not quick_ok:
                unavailable = []
                if not palette_ok:
                    unavailable.append("command palette")
                if not quick_ok:
                    unavailable.append("quick actions")
                window.status_label.setText("Hotkey unavailable: " + ", ".join(unavailable))
            else:
                window.status_label.setText("●  Ready")

        register_hotkeys()
        window.quick_access_hotkeys_changed = register_hotkeys

        async def reload_provider_router() -> None:
            new_providers, new_fallbacks, new_fast_provider = build_enabled_providers(
                settings, vault
            )
            await provider.reload(
                new_providers,
                settings.primary_provider,
                new_fallbacks,
                new_fast_provider,
                settings.provider_timeout_seconds,
            )

        def reconfigure_providers() -> None:
            registry.update_allowed_file_directories(settings.allowed_file_directories)
            worker = AsyncWorker(runtime, reload_provider_router)
            worker.failed_with_error.connect(window._on_worker_error)
            worker.finished_with_result.connect(
                lambda _result: window._append_chat(
                    "Settings", "Provider routing updated.", "tool"
                ),
                Qt.ConnectionType.QueuedConnection,
            )
            window._track(worker)

        window.provider_settings_changed = reconfigure_providers

        if local_api_token:
            server = uvicorn.Server(
                uvicorn.Config(
                    create_app(orchestrator, local_api_token),
                    host=config.host,
                    port=config.port,
                    log_level="warning",
                    lifespan="on",
                    access_log=False,
                )
            )

            async def serve() -> None:
                if server is not None:
                    await server.serve()

            server_future = runtime.submit(serve())
        logger.info("NEXUS AI started")
        window.show()
        exit_code = qt_app.exec()
    except Exception as exc:
        logger.error("NEXUS AI failed during startup or runtime (%s)", type(exc).__name__)
        QMessageBox.critical(
            None,
            "NEXUS AI startup error",
            f"The application could not start or continue: {type(exc).__name__}.",
        )
    finally:
        if hotkeys is not None:
            hotkeys.shutdown()
        if command_palette is not None:
            command_palette.dismiss()
        if quick_actions is not None:
            quick_actions.dismiss()
        if window is not None:
            window.cancel_background_work()
            window.cleanup_audio()
        if server is not None:
            server.should_exit = True
        if server_future is not None:
            try:
                server_future.result(timeout=10)
            except concurrent.futures.TimeoutError:
                if server is not None:
                    server.force_exit = True
                server_future.cancel()
            except concurrent.futures.CancelledError:
                pass
            except Exception as exc:
                logger.warning("API server shutdown failed (%s)", type(exc).__name__)
        if provider is not None and runtime is not None and runtime.is_running:
            try:
                runtime.submit(provider.close()).result(timeout=5)
            except Exception as exc:
                logger.warning("Provider cleanup failed (%s)", type(exc).__name__)
        if runtime is not None:
            try:
                runtime.stop(timeout=40)
            except TimeoutError as exc:
                logger.error("Async runtime shutdown failed: %s", exc)
        if memory is not None:
            try:
                memory.close()
            except Exception as exc:
                logger.error("Memory store cleanup failed (%s)", type(exc).__name__)
        if audit_log is not None:
            try:
                audit_log.close()
            except Exception as exc:
                logger.error("Audit log cleanup failed (%s)", type(exc).__name__)
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
