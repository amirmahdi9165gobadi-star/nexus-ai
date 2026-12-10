from __future__ import annotations

import asyncio
import logging
import threading
from pathlib import Path
from PySide6.QtCore import QObject, QThread, QUrl, Signal
from PySide6.QtGui import QAction
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QLineEdit,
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
from nexus.integrations.stt import SpeechToTextEngine
from nexus.integrations.tts import TextToSpeechEngine
from nexus.security.permissions import PermissionRequest
from nexus.security.vault import SecretVault
from nexus.ui.dialogs import ApiKeyDialog, PermissionConfirmDialog

logger = logging.getLogger("nexus.ui.app")


class AsyncWorker(QThread):
    finished_with_result = Signal(object)
    failed_with_error = Signal(str)

    def __init__(self, coro_fn, *args, **kwargs) -> None:
        super().__init__()
        self.coro_fn = coro_fn
        self.args = args
        self.kwargs = kwargs

    def run(self) -> None:
        try:
            result = asyncio.run(self.coro_fn(*self.args, **self.kwargs))
            self.finished_with_result.emit(result)
        except Exception as exc:
            self.failed_with_error.emit(str(exc))


class PermissionBridge(QObject):
    request_approval = Signal(object, object)

    def __init__(self, parent_widget: QWidget) -> None:
        super().__init__(parent_widget)
        self.parent_widget = parent_widget
        self.request_approval.connect(self._show_dialog)

    def _show_dialog(self, request: PermissionRequest, result_holder: dict) -> None:
        dialog = PermissionConfirmDialog(request, self.parent_widget)
        result_holder["approved"] = dialog.exec() == PermissionConfirmDialog.DialogCode.Accepted
        result_holder["event"].set()

    async def ask_user(self, request: PermissionRequest) -> bool:
        done_event = threading.Event()
        holder = {"approved": False, "event": done_event}
        self.request_approval.emit(request, holder)
        await asyncio.to_thread(done_event.wait)
        return bool(holder["approved"])


class NexusMainWindow(QMainWindow):
    def __init__(
        self,
        orchestrator: AIOrchestrator,
        stt: SpeechToTextEngine,
        tts: TextToSpeechEngine,
        vault: SecretVault,
    ) -> None:
        super().__init__()
        self.orchestrator = orchestrator
        self.stt = stt
        self.tts = tts
        self.vault = vault
        self._workers: list[AsyncWorker] = []

        self.setWindowTitle("NEXUS AI — دستیار هوشمند دسکتاپ")
        self.resize(520, 640)
        self._setup_ui()
        self._setup_audio()
        self._setup_tray()

    def _setup_ui(self) -> None:
        central = QWidget(self)
        self.setCentralWidget(central)
        layout = QVBoxLayout(central)

        top_bar = QHBoxLayout()
        self.status_label = QLabel("آماده")
        self.status_label.setStyleSheet("color: #16a34a; font-weight: bold;")
        key_btn = QPushButton("تنظیم کلید API")
        key_btn.clicked.connect(self._open_api_key_dialog)
        top_bar.addWidget(self.status_label)
        top_bar.addStretch()
        top_bar.addWidget(key_btn)
        layout.addLayout(top_bar)

        self.chat_view = QTextBrowser()
        self.chat_view.setOpenExternalLinks(True)
        self.chat_view.setStyleSheet("font-size: 13px; padding: 8px; background: #18181b; color: #f4f4f5;")
        layout.addWidget(self.chat_view)

        input_row = QHBoxLayout()
        self.input_box = QLineEdit()
        self.input_box.setPlaceholderText("دستور یا سوال خود را بنویسید (فارسی / Türkçe / English)...")
        self.input_box.returnPressed.connect(self._on_send_clicked)

        self.mic_btn = QPushButton("🎤 صدا")
        self.mic_btn.clicked.connect(self._on_voice_clicked)

        self.send_btn = QPushButton("ارسال")
        self.send_btn.setStyleSheet("background-color: #2563eb; color: white; font-weight: bold; padding: 6px 14px;")
        self.send_btn.clicked.connect(self._on_send_clicked)

        input_row.addWidget(self.input_box)
        input_row.addWidget(self.mic_btn)
        input_row.addWidget(self.send_btn)
        layout.addLayout(input_row)

    def _setup_audio(self) -> None:
        self.audio_output = QAudioOutput(self)
        self.player = QMediaPlayer(self)
        self.player.setAudioOutput(self.audio_output)

    def _setup_tray(self) -> None:
        self.tray_icon = QSystemTrayIcon(
            self.style().standardIcon(QStyle.StandardPixmap.SP_ComputerIcon),
            self,
        )
        menu = QMenu()
        show_action = QAction("نمایش پنجره NEXUS", self)
        show_action.triggered.connect(self.showNormal)
        quit_action = QAction("خروج کامل", self)
        quit_action.triggered.connect(self.close)
        menu.addAction(show_action)
        menu.addAction(quit_action)
        self.tray_icon.setContextMenu(menu)
        self.tray_icon.show()

    def _append_chat(self, sender: str, text: str) -> None:
        self.chat_view.append(f"<b>{sender}:</b> {text}<br>")

    def _set_busy(self, busy: bool, status_text: str = "آماده") -> None:
        self.send_btn.setEnabled(not busy)
        self.mic_btn.setEnabled(not busy)
        self.input_box.setEnabled(not busy)
        self.status_label.setText(status_text)
        self.status_label.setStyleSheet(
            "color: #eab308; font-weight: bold;" if busy else "color: #16a34a; font-weight: bold;"
        )

    def _open_api_key_dialog(self) -> None:
        dlg = ApiKeyDialog(self.vault, self)
        dlg.exec()

    def _on_send_clicked(self) -> None:
        prompt = self.input_box.text().strip()
        if not prompt:
            return
        self.input_box.clear()
        self._append_chat("شما", prompt)
        self._run_ai_prompt(prompt, speak_reply=False)

    def _on_voice_clicked(self) -> None:
        self._set_busy(True, "در حال گوش دادن (۵ ثانیه)...")
        worker = AsyncWorker(self.stt.listen_and_transcribe, duration_seconds=5.0)
        worker.finished_with_result.connect(self._on_voice_transcribed)
        worker.failed_with_error.connect(self._on_worker_error)
        self._workers.append(worker)
        worker.start()

    def _on_voice_transcribed(self, result: tuple[str, str]) -> None:
        text, _lang = result
        if not text:
            self._set_busy(False, "صدایی شنیده نشد")
            return
        self._append_chat("شما (صوتی)", text)
        self._run_ai_prompt(text, speak_reply=True)

    def _run_ai_prompt(self, prompt: str, speak_reply: bool) -> None:
        self._set_busy(True, "در حال پردازش...")
        worker = AsyncWorker(self.orchestrator.process_message, prompt)
        worker.finished_with_result.connect(lambda res: self._on_ai_replied(res, speak_reply))
        worker.failed_with_error.connect(self._on_worker_error)
        self._workers.append(worker)
        worker.start()

    def _on_ai_replied(self, result: dict, speak_reply: bool) -> None:
        reply = result.get("reply", "")
        tools = result.get("tools_used", [])
        if tools:
            self._append_chat("ابزارهای اجراشده", ", ".join(tools))
        self._append_chat("NEXUS", reply)
        self._set_busy(False, "آماده")

        if speak_reply and reply:
            tts_worker = AsyncWorker(self.tts.synthesize_to_file, reply)
            tts_worker.finished_with_result.connect(self._play_audio_file)
            self._workers.append(tts_worker)
            tts_worker.start()

    def _play_audio_file(self, audio_path: Path | None) -> None:
        if audio_path and audio_path.exists():
            self.player.setSource(QUrl.fromLocalFile(str(audio_path)))
            self.player.play()

    def _on_worker_error(self, error_msg: str) -> None:
        self._append_chat("خطا", error_msg)
        self._set_busy(False, "خطا رخ داد")
