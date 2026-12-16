"""Cyber-dark PySide6 chat interface using a single shared asyncio runtime."""

from __future__ import annotations

import asyncio
import concurrent.futures
import html
import logging
import threading
from pathlib import Path
from typing import Any, Callable, Coroutine

from PySide6.QtCore import QObject, QUrl, Qt, Signal
from PySide6.QtGui import QAction, QDesktopServices, QKeySequence, QShortcut
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMenu,
    QPushButton,
    QStyle,
    QSystemTrayIcon,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)
from nexus.ai.orchestrator import AIOrchestrator
from nexus.ai.runtime import AsyncRuntime
from nexus.config import AppSettings
from nexus.integrations.stt import SpeechToTextEngine
from nexus.integrations.tts import TextToSpeechEngine
from nexus.memory.store import MemoryStore
from nexus.plugins.loader import PluginLoader
from nexus.security.audit import AuditLog
from nexus.security.permissions import (
    PermissionManager,
    PermissionPolicy,
    PermissionRequest,
)
from nexus.tools.clipboard_history import ClipboardHistory
from nexus.security.vault import SecretVault
from nexus.tools.desktop import OpenUrlTool
from nexus.ui.dialogs import ApiKeyDialog, PermissionConfirmDialog, SettingsDialog
from nexus.ui.rendering import render_safe_markdown

logger = logging.getLogger("nexus.ui.app")

STYLE = """
QWidget { background:#0b1018; color:#e5edf7; font-family:'Segoe UI'; font-size:13px; }
QMainWindow { background:#0b1018; }
QLineEdit, QTextBrowser, QListWidget, QTextEdit, QComboBox, QSpinBox { background:#101a27; border:1px solid #263448; border-radius:10px; padding:9px; selection-background-color:#1f9d82; }
QPushButton { background:#172536; border:1px solid #2a3c52; border-radius:9px; padding:9px 14px; }
QPushButton:hover { background:#20354b; border-color:#258d7d; }
QPushButton:disabled { color:#6b7787; }
QTabWidget::pane { border:1px solid #263448; border-radius:8px; }
QTabBar::tab { background:#101a27; padding:9px 16px; margin-right:3px; border-radius:7px; }
QTabBar::tab:selected { background:#174d49; }
"""


class AsyncWorker(QObject):
    finished_with_result = Signal(object)
    failed_with_error = Signal(str)
    finished = Signal(object)

    def __init__(
        self,
        runtime: AsyncRuntime,
        coro_fn: Callable[..., Coroutine[Any, Any, Any]],
        *args: Any,
        **kwargs: Any,
    ) -> None:
        super().__init__()
        self.runtime, self.coro_fn, self.args, self.kwargs = (
            runtime,
            coro_fn,
            args,
            kwargs,
        )
        self.future: concurrent.futures.Future[Any] | None = None
        self._cancel_requested = threading.Event()
        self._thread = threading.Thread(target=self._run, name="NexusAsyncWorker", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def _run(self) -> None:
        try:
            self.future = self.runtime.submit(self.coro_fn(*self.args, **self.kwargs))
            if self._cancel_requested.is_set():
                self.future.cancel()
            self.finished_with_result.emit(self.future.result())
        except concurrent.futures.CancelledError:
            self.failed_with_error.emit("Request cancelled.")
        except Exception as exc:
            logger.exception("Background operation failed")
            self.failed_with_error.emit(str(exc))
        finally:
            self.finished.emit(self)

    def cancel(self) -> None:
        self._cancel_requested.set()
        if self.future:
            self.future.cancel()


class ClipboardBridge(QObject):
    """Marshal native clipboard calls onto Qt's GUI thread."""

    request = Signal(str, object)

    def __init__(self, parent: QObject, history: ClipboardHistory | None = None) -> None:
        super().__init__(parent)
        self.history = history
        self.request.connect(self._dispatch)
        from PySide6.QtWidgets import QApplication

        if self.history is not None and QApplication.instance() is not None:
            QApplication.clipboard().dataChanged.connect(self._clipboard_changed)

    def _clipboard_changed(self) -> None:
        if self.history is None or not self.history.enabled:
            return
        try:
            from PySide6.QtWidgets import QApplication

            clipboard = QApplication.clipboard()
            if clipboard.mimeData().hasText():
                self.history.add_text(clipboard.text())
        except Exception as exc:
            logger.debug("Clipboard history capture skipped (%s)", type(exc).__name__)

    @staticmethod
    def _resolve(future: asyncio.Future[Any], result: Any, error: str | None) -> None:
        if future.done():
            return
        if error:
            future.set_exception(RuntimeError(error))
        else:
            future.set_result(result)

    def _dispatch(self, action: str, holder: dict[str, Any]) -> None:
        result: Any = None
        error: str | None = None
        try:
            from PySide6.QtWidgets import QApplication

            if QApplication.instance() is None:
                raise RuntimeError("Desktop clipboard is unavailable")
            clipboard = QApplication.clipboard()
            if action == "get":
                result = clipboard.text()
            else:
                clipboard.setText(holder["text"])
        except Exception as exc:
            error = type(exc).__name__
        try:
            holder["loop"].call_soon_threadsafe(self._resolve, holder["future"], result, error)
        except RuntimeError:
            logger.debug("Clipboard result arrived after async shutdown")

    async def _request(self, action: str, text: str = "") -> Any:
        loop = asyncio.get_running_loop()
        future: asyncio.Future[Any] = loop.create_future()
        self.request.emit(action, {"loop": loop, "future": future, "text": text})
        return await asyncio.wait_for(future, timeout=8.0)

    async def get_text(self) -> str:
        return str(await self._request("get") or "")

    async def set_text(self, text: str) -> None:
        await self._request("set", text)


class PermissionBridge(QObject):
    request_approval = Signal(object, object)

    def __init__(self, parent_widget: QWidget, manager: PermissionManager) -> None:
        super().__init__(parent_widget)
        self.parent_widget, self.manager = parent_widget, manager
        self.request_approval.connect(self._show_dialog)

    def _show_dialog(self, request: PermissionRequest, holder: dict[str, Any]) -> None:
        try:
            dialog = PermissionConfirmDialog(request, self.parent_widget)
            result = dialog.exec() == PermissionConfirmDialog.DialogCode.Accepted
            if dialog.policy in (PermissionPolicy.ALLOW, PermissionPolicy.DENY):
                self.manager.set_policy(request.tool_name, dialog.policy)
        except Exception:
            logger.exception("Permission dialog failed")
            result = False
        try:
            holder["loop"].call_soon_threadsafe(self._resolve, holder["future"], result)
        except RuntimeError:
            logger.debug("Permission result arrived after async shutdown")

    @staticmethod
    def _resolve(future: asyncio.Future[bool], approved: bool) -> None:
        if not future.done():
            future.set_result(approved)

    async def ask_user(self, request: PermissionRequest) -> bool:
        loop = asyncio.get_running_loop()
        future: asyncio.Future[bool] = loop.create_future()
        self.request_approval.emit(request, {"loop": loop, "future": future})
        return await asyncio.wait_for(future, timeout=120.0)


class NexusMainWindow(QMainWindow):
    tool_status = Signal(str, str)
    assistant_delta = Signal(str)

    def __init__(
        self,
        orchestrator: AIOrchestrator,
        stt: SpeechToTextEngine,
        tts: TextToSpeechEngine,
        vault: SecretVault,
        runtime: AsyncRuntime,
        memory: MemoryStore,
        permissions: PermissionManager,
        settings: AppSettings,
        audit_log: AuditLog | None = None,
        clipboard_history: ClipboardHistory | None = None,
        plugin_loader: PluginLoader | None = None,
    ) -> None:
        super().__init__()
        self.orchestrator, self.stt, self.tts, self.vault = (
            orchestrator,
            stt,
            tts,
            vault,
        )
        self.runtime, self.memory, self.permissions, self.settings, self.audit_log = (
            runtime,
            memory,
            permissions,
            settings,
            audit_log,
        )
        self.clipboard_history = clipboard_history
        self.plugin_loader = plugin_loader
        self._voice_capture_active = False
        self._workers: set[AsyncWorker] = set()
        self._active_chat_worker: AsyncWorker | None = None
        self.quick_access_hotkeys_changed: Callable[[], None] | None = None
        self.provider_settings_changed: Callable[[], None] | None = None
        self._stream_lock = threading.Lock()
        self._stream_buffer = ""
        self._stream_finished = True
        self._stream_card_open = False
        self._quitting = False
        self._audio_path: Path | None = None
        self.setWindowTitle("NEXUS AI · Desktop Intelligence")
        self.resize(1120, 760)
        self.setMinimumSize(800, 560)
        self.setStyleSheet(STYLE)
        self._setup_audio()
        self._setup_ui()
        self.tool_status.connect(self._set_tool_status)
        self.assistant_delta.connect(self._on_assistant_delta, Qt.ConnectionType.QueuedConnection)
        self.orchestrator.progress_callback = self.tool_status.emit
        self._setup_tray()
        self._refresh_sessions()

    def _setup_ui(self) -> None:
        center = QWidget(self)
        self.setCentralWidget(center)
        outer = QHBoxLayout(center)
        outer.setContentsMargins(12, 12, 12, 12)
        outer.setSpacing(12)
        self.sidebar = QWidget()
        self.sidebar.setMinimumWidth(235)
        self.sidebar.setMaximumWidth(285)
        side = QVBoxLayout(self.sidebar)
        side.setContentsMargins(5, 5, 5, 5)
        brand = QLabel("◈  NEXUS AI")
        brand.setStyleSheet("font-size:20px;font-weight:800;color:#51d6b3;padding:8px")
        side.addWidget(brand)
        self.new_chat_button = QPushButton("＋   New chat")
        self.new_chat_button.clicked.connect(self._new_chat)
        side.addWidget(self.new_chat_button)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search conversations…")
        self.search.textChanged.connect(self._refresh_sessions)
        side.addWidget(self.search)
        self.session_list = QListWidget()
        self.session_list.itemClicked.connect(self._switch_session)
        self.session_list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.session_list.customContextMenuRequested.connect(self._session_menu)
        side.addWidget(self.session_list, 1)
        self.settings_button = QPushButton("⚙   Settings")
        self.settings_button.clicked.connect(self._open_settings)
        side.addWidget(self.settings_button)
        outer.addWidget(self.sidebar)

        chat = QWidget()
        content = QVBoxLayout(chat)
        content.setContentsMargins(4, 4, 4, 4)
        content.setSpacing(12)
        outer.addWidget(chat, 1)
        top = QHBoxLayout()
        collapse = QPushButton("☰")
        collapse.setFixedWidth(44)
        collapse.clicked.connect(lambda: self.sidebar.setVisible(not self.sidebar.isVisible()))
        top.addWidget(collapse)
        title = QLabel("Personal AI workspace")
        title.setStyleSheet("font-weight:700;font-size:16px")
        top.addWidget(title)
        top.addStretch()
        self.status_label = QLabel("●  Ready")
        self.status_label.setStyleSheet("color:#4fd1a5;font-weight:700")
        top.addWidget(self.status_label)
        self.settings_top = QPushButton("Settings")
        self.settings_top.clicked.connect(self._open_settings)
        top.addWidget(self.settings_top)
        content.addLayout(top)
        self.chat_view = QTextBrowser()
        self.chat_view.setOpenExternalLinks(False)
        self.chat_view.setOpenLinks(False)
        self.chat_view.anchorClicked.connect(self._open_chat_link)
        self.chat_view.setStyleSheet(
            "QTextBrowser{padding:16px;background:#0e1722;border-radius:14px;font-size:14px;}"
        )
        content.addWidget(self.chat_view, 1)
        self.activity = QLabel("Your conversations stay on this device.")
        self.activity.setStyleSheet("color:#8292a7;padding:2px 6px")
        content.addWidget(self.activity)
        input_row = QHBoxLayout()
        self.input_box = QLineEdit()
        self.input_box.setMaxLength(20_000)
        self.input_box.setPlaceholderText("Message NEXUS…  (فارسی · Türkçe · English)")
        self.input_box.returnPressed.connect(self._on_send_clicked)
        self.input_box.textChanged.connect(
            lambda text: self.input_box.setLayoutDirection(
                Qt.LayoutDirection.RightToLeft
                if self._direction(text) == "rtl"
                else Qt.LayoutDirection.LeftToRight
            )
        )
        input_row.addWidget(self.input_box, 1)
        self.mic_btn = QPushButton("🎙  Talk")
        self.mic_btn.clicked.connect(self._on_voice_clicked)
        input_row.addWidget(self.mic_btn)
        self.cancel_btn = QPushButton("■  Stop")
        self.cancel_btn.setEnabled(False)
        self.cancel_btn.clicked.connect(self._cancel_current)
        input_row.addWidget(self.cancel_btn)
        self.send_btn = QPushButton("Send  ↗")
        self.send_btn.setStyleSheet("background:#137e70;font-weight:700")
        self.send_btn.clicked.connect(self._on_send_clicked)
        input_row.addWidget(self.send_btn)
        content.addLayout(input_row)
        self._shortcut = QShortcut(QKeySequence("Ctrl+Shift+Space"), self)
        self._shortcut.activated.connect(self._toggle_window)

    def _setup_audio(self) -> None:
        self.audio_output = QAudioOutput(self)
        self.player = QMediaPlayer(self)
        self.player.setAudioOutput(self.audio_output)
        self.player.mediaStatusChanged.connect(self._audio_status_changed)

    def _setup_tray(self) -> None:
        self.tray_icon = QSystemTrayIcon(
            self.style().standardIcon(QStyle.StandardPixmap.SP_ComputerIcon), self
        )
        menu = QMenu(self)
        show = QAction("Show / hide NEXUS", self)
        show.triggered.connect(self._toggle_window)
        quit_action = QAction("Quit completely", self)
        quit_action.triggered.connect(self._quit)
        menu.addAction(show)
        menu.addSeparator()
        menu.addAction(quit_action)
        self.tray_icon.setContextMenu(menu)
        self.tray_icon.activated.connect(self._tray_activated)
        self.tray_icon.show()

    def _tray_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason == QSystemTrayIcon.ActivationReason.DoubleClick:
            self._toggle_window()

    def _toggle_window(self) -> None:
        if self.isVisible():
            self.hide()
        else:
            self.showNormal()
            self.raise_()
            self.activateWindow()

    def _quit(self) -> None:
        self._quitting = True
        self.tray_icon.hide()
        from PySide6.QtWidgets import QApplication

        QApplication.quit()

    @staticmethod
    def _direction(text: str) -> str:
        return "rtl" if any("\u0600" <= char <= "\u06ff" for char in text) else "ltr"

    def _open_chat_link(self, url: QUrl) -> None:
        if OpenUrlTool.validate_url(url.toString()):
            QDesktopServices.openUrl(url)

    def _append_chat(self, sender: str, text: str, kind: str = "assistant") -> None:
        safe_sender = html.escape(sender)
        rendered = render_safe_markdown(text)
        css = {
            "user": "#14352f",
            "assistant": "#142033",
            "tool": "#252239",
            "error": "#421d25",
        }.get(kind, "#142033")
        direction = self._direction(text)
        card = f'<div style="background:{css};border:1px solid #2a3a4e;border-radius:14px;padding:12px 15px;margin:10px 3px;direction:{direction};"><div style="color:#51d6b3;font-weight:700;margin-bottom:5px">{safe_sender}</div><div>{rendered}</div></div>'
        self.chat_view.append(card)

    def _set_tool_status(self, name: str, status: str) -> None:
        label = {"running": "Running", "completed": "Completed", "failed": "Failed"}.get(
            status, status
        )
        self.activity.setText(f"{label}: {name}")
        self._append_chat(f"Tool · {name}", label, "tool")
        self._set_busy(True, f"{label}: {name}" if status == "running" else "Thinking…")

    def _set_busy(self, busy: bool, label: str = "Ready") -> None:
        self.send_btn.setEnabled(not busy)
        self.mic_btn.setEnabled(not busy)
        self.input_box.setEnabled(not busy)
        self.new_chat_button.setEnabled(not busy)
        self.settings_button.setEnabled(not busy)
        self.settings_top.setEnabled(not busy)
        self.session_list.setEnabled(not busy)
        self.search.setEnabled(not busy)
        self.cancel_btn.setEnabled(busy)
        self.status_label.setText(f"●  {label}")
        self.status_label.setStyleSheet(
            "color:#f4bd50;font-weight:700" if busy else "color:#4fd1a5;font-weight:700"
        )

    def _track(self, worker: AsyncWorker) -> None:
        self._workers.add(worker)
        worker.finished.connect(self._worker_finished, Qt.ConnectionType.QueuedConnection)
        worker.start()

    def _worker_finished(self, worker: AsyncWorker) -> None:
        self._workers.discard(worker)
        if self._active_chat_worker is worker:
            self._active_chat_worker = None
        worker.deleteLater()

    def _on_send_clicked(self) -> None:
        prompt = self.input_box.text().strip()
        if not prompt:
            return
        self.input_box.clear()
        self._append_chat("You", prompt, "user")
        self._run_ai_prompt(prompt, speak_reply=self.settings.auto_speak)

    def _on_voice_clicked(self) -> None:
        self._voice_capture_active = True
        self._set_busy(True, "Listening…")
        worker = AsyncWorker(
            self.runtime,
            self.stt.listen_and_transcribe,
            duration_seconds=self.settings.voice_record_seconds,
            language=None
            if self.settings.voice_language == "auto"
            else self.settings.voice_language,
            trailing_silence_seconds=self.settings.voice_trailing_silence_seconds,
        )
        worker.finished_with_result.connect(
            self._on_voice_transcribed, Qt.ConnectionType.QueuedConnection
        )
        worker.failed_with_error.connect(self._on_worker_error, Qt.ConnectionType.QueuedConnection)
        self._track(worker)

    def _on_voice_transcribed(self, result: tuple[str, str]) -> None:
        self._voice_capture_active = False
        text, language = result
        if not text:
            self._set_busy(False, "No speech detected")
            return
        self._append_chat("You · voice", text, "user")
        self._run_ai_prompt(text, speak_reply=self.settings.auto_speak)

    def _run_ai_prompt(self, prompt: str, speak_reply: bool) -> None:
        if self._active_chat_worker is not None and self._active_chat_worker._thread.is_alive():
            logger.warning("Ignored duplicate chat worker request")
            return
        self._set_busy(True, "Thinking…")
        with self._stream_lock:
            self._stream_buffer = ""
        self._stream_finished = False

        def emit_delta(text: str) -> None:
            with self._stream_lock:
                self._stream_buffer += text
            self.assistant_delta.emit(text)

        worker = AsyncWorker(
            self.runtime,
            self.orchestrator.process_message,
            prompt,
            self.memory.active_session_id,
            emit_delta,
        )
        self._active_chat_worker = worker
        worker.finished_with_result.connect(
            lambda result: self._on_ai_replied(result, speak_reply),
            Qt.ConnectionType.QueuedConnection,
        )
        worker.failed_with_error.connect(self._on_worker_error, Qt.ConnectionType.QueuedConnection)
        self._track(worker)

    def _on_assistant_delta(self, text: str) -> None:
        if self._stream_finished or not text:
            return
        if not self._stream_card_open:
            self.chat_view.append(
                '<div style="background:#142033;border:1px solid #2a3a4e;border-radius:14px;padding:12px 15px;margin:10px 3px;">'
                '<div style="color:#51d6b3;font-weight:700;margin-bottom:5px">NEXUS</div><div>'
            )
            self._stream_card_open = True
        self.chat_view.insertHtml(html.escape(text).replace("\\n", "<br>"))
        self.chat_view.ensureCursorVisible()

    def _cancel_current(self) -> None:
        if self._voice_capture_active:
            self.stt.stop_recording()
            self._set_busy(True, "Stopping microphone…")
            self.cancel_btn.setEnabled(False)
            return
        for worker in tuple(self._workers):
            worker.cancel()
        self._set_busy(True, "Cancelling…")
        self.cancel_btn.setEnabled(False)

    def _on_ai_replied(self, result: dict[str, Any], speak_reply: bool) -> None:
        reply = str(result.get("reply", ""))
        with self._stream_lock:
            streamed = self._stream_buffer
        self._stream_finished = True
        tools = result.get("tools_used", [])
        if tools:
            self._append_chat("Tool activity", " · ".join(map(str, tools)), "tool")
        if self._stream_card_open and streamed == reply:
            self.chat_view.insertHtml("</div></div>")
            self._stream_card_open = False
        else:
            if self._stream_card_open:
                self.chat_view.insertHtml("</div></div>")
                self._stream_card_open = False
            if reply:
                self._append_chat("NEXUS", reply)
        if speak_reply and reply and not self._quitting:
            self._set_busy(True, "Speaking…")
            worker = AsyncWorker(self.runtime, self.tts.synthesize_to_file, reply)
            worker.finished_with_result.connect(
                self._on_tts_synthesized, Qt.ConnectionType.QueuedConnection
            )
            worker.failed_with_error.connect(
                self._on_worker_error, Qt.ConnectionType.QueuedConnection
            )
            worker.finished.connect(
                lambda _worker: self._set_busy(False, "Ready") if not self._quitting else None,
                Qt.ConnectionType.QueuedConnection,
            )
            self._track(worker)
        else:
            self._set_busy(False, "Ready")
        self._refresh_sessions()

    def _on_tts_synthesized(self, path: Path | None) -> None:
        if self._quitting:
            if path is not None:
                try:
                    path.unlink(missing_ok=True)
                except OSError:
                    logger.warning("Could not remove late TTS output during shutdown")
            return
        if path is None or not path.is_file():
            self._append_chat("Notice", "Speech synthesis failed or returned no audio.", "error")
            return
        self._play_audio_file(path)

    def _play_audio_file(self, path: Path | None) -> None:
        if path and path.exists():
            self.player.stop()
            self._cleanup_audio_file()
            self.player.setSource(QUrl.fromLocalFile(str(path)))
            self._audio_path = path
            self.player.play()

    def _cleanup_audio_file(self) -> None:
        if self._audio_path:
            try:
                self._audio_path.unlink(missing_ok=True)
            except OSError as exc:
                logger.warning("Could not remove temporary audio file (%s)", type(exc).__name__)
            self._audio_path = None

    def cleanup_audio(self) -> None:
        self.player.stop()
        self._cleanup_audio_file()

    def cancel_background_work(self) -> None:
        self._quitting = True
        for worker in tuple(self._workers):
            worker.cancel()
        for worker in tuple(self._workers):
            worker._thread.join(timeout=1.0)

    def _audio_status_changed(self, status: QMediaPlayer.MediaStatus) -> None:
        if status in (
            QMediaPlayer.MediaStatus.EndOfMedia,
            QMediaPlayer.MediaStatus.InvalidMedia,
        ):
            self.player.stop()
            self._cleanup_audio_file()

    def _on_worker_error(self, error: str) -> None:
        self._voice_capture_active = False
        self._stream_finished = True
        if self._stream_card_open:
            self.chat_view.insertHtml("</div></div>")
            self._stream_card_open = False
        self._append_chat("Notice", error, "error")
        self._set_busy(False, "Ready")

    def _open_api_key_dialog(self) -> None:
        dialog = ApiKeyDialog(self.vault, self)
        dialog.key_saved.connect(self._reload_api_key)
        dialog.exec()

    def _reload_api_key(self, _api_key: str) -> None:
        """Rebuild adapters from vault references; never forward or log key material."""
        if self.provider_settings_changed is not None:
            self.provider_settings_changed()
        else:
            self._on_worker_error("Provider reconfiguration is unavailable.")

    def _open_settings(self) -> None:
        dialog = SettingsDialog(
            self.vault,
            self.permissions,
            self.memory,
            self.settings,
            self,
            audit_log=self.audit_log,
            clipboard_history=self.clipboard_history,
            plugin_loader=self.plugin_loader,
        )
        dialog.key_saved.connect(self._reload_api_key)
        if self.quick_access_hotkeys_changed is not None:
            dialog.hotkeys_changed.connect(self.quick_access_hotkeys_changed)
        if self.provider_settings_changed is not None:
            dialog.provider_settings_changed.connect(self.provider_settings_changed)
        result = dialog.exec()
        dialog.wait_for_provider_tests()
        if result == dialog.DialogCode.Accepted:
            self.tts.voices = self.settings.tts_voices
            self.stt.configure(
                model_size=self.settings.whisper_model_size,
                input_device=self.settings.microphone_device,
                trailing_silence_seconds=self.settings.voice_trailing_silence_seconds,
            )
            self._refresh_sessions()

    def _refresh_sessions(self, *_: object) -> None:
        current = self.memory.active_session_id
        query = self.search.text() if hasattr(self, "search") else ""
        self.session_list.clear()
        for session in self.memory.list_sessions(query):
            item = QListWidgetItem(session.title)
            item.setData(Qt.ItemDataRole.UserRole, session.id)
            self.session_list.addItem(item)
            if session.id == current:
                self.session_list.setCurrentItem(item)

    def _new_chat(self) -> None:
        self.memory.create_session()
        sessions = self.memory.list_sessions()
        if sessions:
            self.memory.switch_session(sessions[0].id)
        self.chat_view.clear()
        self._refresh_sessions()

    def _switch_session(self, item: QListWidgetItem) -> None:
        session_id = str(item.data(Qt.ItemDataRole.UserRole))
        if not session_id:
            return
        self.memory.switch_session(session_id)
        self.chat_view.clear()
        for msg in self.memory.get_messages(session_id):
            if msg.role in ("user", "assistant"):
                self._append_chat("You" if msg.role == "user" else "NEXUS", msg.content, msg.role)

    def _session_menu(self, point) -> None:
        item = self.session_list.itemAt(point)
        if not item:
            return
        session_id = str(item.data(Qt.ItemDataRole.UserRole))
        menu = QMenu(self)
        rename = menu.addAction("Rename")
        delete = menu.addAction("Delete")
        chosen = menu.exec(self.session_list.mapToGlobal(point))
        if chosen == rename:
            from PySide6.QtWidgets import QInputDialog

            name, ok = QInputDialog.getText(self, "Rename chat", "Title", text=item.text())
            if ok:
                self.memory.rename_session(session_id, name)
                self._refresh_sessions()
        elif chosen == delete:
            self.memory.delete_session(session_id)
            self.chat_view.clear()
            self._refresh_sessions()

    def closeEvent(self, event) -> None:
        if self._quitting:
            for worker in tuple(self._workers):
                worker.cancel()
            self.tray_icon.hide()
            event.accept()
        else:
            event.ignore()
            self.hide()
            self.tray_icon.showMessage(
                "NEXUS AI",
                "Still running in the system tray.",
                QSystemTrayIcon.MessageIcon.Information,
                1800,
            )
