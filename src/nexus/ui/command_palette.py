"""Frameless Spotlight-style prompt palette with inline streamed answers."""

from __future__ import annotations

import ctypes
import logging
import os
from typing import Any, Callable

from PySide6.QtCore import QEvent, QObject, QPropertyAnimation, Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from nexus.ai.orchestrator import AIOrchestrator
from nexus.ai.runtime import AsyncRuntime
from nexus.ui.stream_runner import AsyncStreamRunner

logger = logging.getLogger("nexus.ui.command_palette")


class CommandPalette(QWidget):
    """Desktop-wide prompt bar; hidden state has no timer or polling work."""

    def __init__(
        self,
        orchestrator: AIOrchestrator,
        runtime: AsyncRuntime,
        session_id: Callable[[], str],
        open_full_chat: Callable[[], None],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent, Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint)
        self.orchestrator = orchestrator
        self.session_id = session_id
        self.open_full_chat = open_full_chat
        self.previous_foreground: int | None = None
        self._is_busy = False
        self.setWindowTitle("NEXUS Command Palette")
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setStyleSheet(
            "QWidget#paletteRoot {background:rgba(13,19,29,248);color:#edf3fb;"
            "border:1px solid #38566e;border-radius:18px;font-family:'Segoe UI';}"
            "QLineEdit {background:transparent;color:#f4f8ff;border:0;padding:13px 16px;"
            "font-size:19px;} QPushButton {background:#1b2c3d;color:#dff9f1;border:1px solid #35516a;"
            "border-radius:9px;padding:7px 11px;} QPushButton:hover {background:#24504c;}"
        )
        root_widget = QWidget(self)
        root_widget.setObjectName("paletteRoot")
        root = QVBoxLayout(root_widget)
        root.setContentsMargins(8, 7, 8, 9)
        root.setSpacing(4)
        row = QHBoxLayout()
        brand = QLabel("◈")
        brand.setStyleSheet("color:#51d6b3;font-size:22px;padding-left:8px")
        row.addWidget(brand)
        self.input = QLineEdit()
        self.input.setPlaceholderText("Ask NEXUS anything…")
        self.input.returnPressed.connect(self.submit_prompt)
        row.addWidget(self.input, 1)
        self.close_button = QPushButton("×")
        self.close_button.setFixedWidth(36)
        self.close_button.clicked.connect(lambda: self.dismiss(restore_focus=True))
        row.addWidget(self.close_button)
        root.addLayout(row)
        self.answer = QTextBrowser()
        self.answer.setOpenExternalLinks(False)
        self.answer.setMinimumHeight(74)
        self.answer.setMaximumHeight(180)
        self.answer.hide()
        root.addWidget(self.answer)
        footer = QHBoxLayout()
        self.status = QLabel("Enter to ask · Esc to dismiss")
        self.status.setStyleSheet("color:#9aabba;padding-left:8px")
        footer.addWidget(self.status, 1)
        self.open_chat_button = QPushButton("Open in Full Chat")
        self.open_chat_button.clicked.connect(self._open_chat)
        self.open_chat_button.hide()
        footer.addWidget(self.open_chat_button)
        root.addLayout(footer)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(root_widget)
        self.runner = AsyncStreamRunner(runtime, self)
        self.runner.delta.connect(self._on_delta)
        self.runner.succeeded.connect(self._on_result)
        self.runner.failed.connect(self._on_error)
        self.runner.finished.connect(self._on_finished)
        self._outside_filter = _PaletteOutsideFilter(self)
        self._fade: QPropertyAnimation | None = None

    def toggle(self) -> None:
        if self.isVisible():
            self.dismiss(restore_focus=True)
        else:
            self.show_palette()

    def show_palette(self) -> None:
        if os.name == "nt":
            try:
                self.previous_foreground = (
                    int(ctypes.windll.user32.GetForegroundWindow() or 0) or None  # type: ignore[attr-defined]
                )
            except OSError:
                self.previous_foreground = None
        screen = QApplication.primaryScreen()
        if screen is not None:
            area = screen.availableGeometry()
            self.adjustSize()
            self.move(
                area.center().x() - self.width() // 2, area.top() + max(24, area.height() // 10)
            )
        app = QApplication.instance()
        if app is not None:
            app.installEventFilter(self._outside_filter)
        self.setWindowOpacity(0.0)
        self.show()
        self.raise_()
        self.activateWindow()
        self.input.setFocus(Qt.FocusReason.ShortcutFocusReason)
        self._fade = QPropertyAnimation(self, b"windowOpacity", self)
        self._fade.setDuration(110)
        self._fade.setStartValue(0.0)
        self._fade.setEndValue(1.0)
        self._fade.start()

    def submit_prompt(self) -> None:
        prompt = self.input.text().strip()
        if not prompt or self._is_busy:
            return
        self.answer.clear()
        self.answer.show()
        self.open_chat_button.hide()
        self.status.setText("Thinking…")
        self._is_busy = True
        self.input.setEnabled(False)
        self.runner.start(
            self.orchestrator.process_message,
            prompt,
            session_id=self.session_id(),
        )

    def _on_delta(self, text: str) -> None:
        self.answer.setPlainText(self.answer.toPlainText() + text)

    def _on_result(self, result: Any) -> None:
        reply = str(result.get("reply", "")) if isinstance(result, dict) else str(result)
        if reply and not self.answer.toPlainText():
            self.answer.setPlainText(reply)
        self.status.setText("Ready")
        self.open_chat_button.setVisible(bool(reply))

    def _on_error(self, message: str) -> None:
        self.status.setText(message[:500])

    def _on_finished(self) -> None:
        self._is_busy = False
        self.input.setEnabled(True)
        self.input.setFocus()

    def _open_chat(self) -> None:
        self.dismiss(restore_focus=False)
        self.open_full_chat()

    def event(self, event: QEvent) -> bool:
        if event.type() == QEvent.Type.WindowDeactivate and self.isVisible():
            self.dismiss(restore_focus=False)
        return super().event(event)

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802 - Qt API name
        if event.key() == Qt.Key.Key_Escape:
            self.dismiss(restore_focus=True)
            return
        super().keyPressEvent(event)

    def dismiss(self, restore_focus: bool = False) -> None:
        app = QApplication.instance()
        if app is not None:
            app.removeEventFilter(self._outside_filter)
        self.hide()
        if restore_focus and self.previous_foreground and os.name == "nt":
            try:
                ctypes.windll.user32.SetForegroundWindow(self.previous_foreground)  # type: ignore[attr-defined]
            except OSError:
                logger.debug("Could not restore previous foreground window")


class _PaletteOutsideFilter(QObject):
    def __init__(self, palette: CommandPalette) -> None:
        super().__init__(palette)
        self.palette = palette

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:  # noqa: N802 - Qt API name
        if event.type() == QEvent.Type.MouseButtonPress and self.palette.isVisible():
            position = (
                event.globalPosition().toPoint() if hasattr(event, "globalPosition") else None
            )
            if position is not None and not self.palette.frameGeometry().contains(position):
                self.palette.dismiss(restore_focus=False)
        return False
