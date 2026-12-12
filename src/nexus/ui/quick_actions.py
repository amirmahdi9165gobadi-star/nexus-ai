"""Selected-text quick actions with clipboard preservation and no screen capture."""

from __future__ import annotations

import ctypes
import logging
import os
from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtGui import QCursor, QKeyEvent
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from nexus.ai.orchestrator import AIOrchestrator
from nexus.ai.runtime import AsyncRuntime
from nexus.ui.stream_runner import AsyncStreamRunner

from nexus.ui.quick_action_utils import (
    TRANSLATION_TARGETS,
    build_quick_action_prompt,
    build_translate_prompt,
    capture_selected_text_preserving_clipboard,
    send_copy_shortcut,
    text_direction,
)

logger = logging.getLogger("nexus.ui.quick_actions")


class QuickActionsPopup(QWidget):
    """Cursor-anchored quick actions; the popup never takes a screenshot."""

    def __init__(
        self,
        orchestrator: AIOrchestrator,
        runtime: AsyncRuntime,
        session_id: Callable[[], str],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent, Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint)
        self.orchestrator, self.session_id = orchestrator, session_id
        self.selected_text = ""
        self.previous_foreground: int | None = None
        self.setWindowTitle("NEXUS Quick Actions")
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setStyleSheet(
            "QWidget#quickRoot {background:rgba(16,23,34,245);color:#eaf0f8;"
            "border:1px solid #38536b;border-radius:16px;font-family:'Segoe UI';}"
            "QPushButton,QComboBox {background:#1b2a3b;color:#eaf0f8;border:1px solid #38536b;"
            "border-radius:8px;padding:7px 10px;} QPushButton:hover {background:#24504c;}"
        )
        root_widget = QWidget(self)
        root_widget.setObjectName("quickRoot")
        root = QVBoxLayout(root_widget)
        root.setContentsMargins(12, 10, 12, 12)
        root.setSpacing(8)
        self.title = QLabel("Selected text")
        self.title.setStyleSheet("color:#70d7ba;font-weight:700")
        root.addWidget(self.title)
        self.action_row = QHBoxLayout()
        self.target = QComboBox()
        for language, label in TRANSLATION_TARGETS.items():
            self.target.addItem(label, language)
        self.translate_button = QPushButton("Translate")
        self.translate_button.clicked.connect(self._translate)
        self.action_row.addWidget(self.target)
        self.action_row.addWidget(self.translate_button)
        for label, action in (
            ("Fix & polish", "polish"),
            ("3 bullets", "summarize"),
            ("Explain simply", "explain"),
        ):
            button = QPushButton(label)
            button.clicked.connect(
                lambda _checked=False, selected=action: self._run_action(selected)
            )
            self.action_row.addWidget(button)
        root.addLayout(self.action_row)
        self.result = QTextBrowser()
        self.result.setOpenExternalLinks(False)
        self.result.setMinimumSize(480, 120)
        self.result.setMaximumHeight(260)
        self.result.hide()
        root.addWidget(self.result)
        self.controls = QHBoxLayout()
        self.status = QLabel("")
        self.controls.addWidget(self.status, 1)
        self.copy_button = QPushButton("Copy")
        self.copy_button.clicked.connect(self._copy_result)
        self.copy_button.hide()
        self.controls.addWidget(self.copy_button)
        self.close_button = QPushButton("Close")
        self.close_button.clicked.connect(lambda: self.dismiss(restore_focus=True))
        self.controls.addWidget(self.close_button)
        root.addLayout(self.controls)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(root_widget)
        self.runner = AsyncStreamRunner(runtime, self)
        self.runner.delta.connect(self._on_delta)
        self.runner.succeeded.connect(self._on_result)
        self.runner.failed.connect(self._on_error)
        self._outside_filter = _OutsideClickFilter(self)

    def capture_and_show(self) -> None:
        if os.name != "nt":
            self.status.setText("Quick selection is supported on Windows.")
            return
        try:
            self.previous_foreground = (
                int(ctypes.windll.user32.GetForegroundWindow() or 0) or None  # type: ignore[attr-defined]
            )
            clipboard = QApplication.clipboard()
            self.selected_text = capture_selected_text_preserving_clipboard(
                clipboard, send_copy_shortcut
            )
        except Exception as exc:
            logger.warning("Selected text capture failed (%s)", type(exc).__name__)
            self.status.setText("Could not read selected text. Try copying it again.")
            self.selected_text = ""
        if not self.selected_text:
            self.status.setText("Select text in another app, then press the quick-action hotkey.")
        else:
            self.status.setText("")
            self.result.clear()
            self.result.hide()
            self.copy_button.hide()
            self._set_actions_enabled(True)
        self._show_near_cursor()

    def _show_near_cursor(self) -> None:
        screen = QApplication.screenAt(QCursor.pos()) or QApplication.primaryScreen()
        if screen is not None:
            area = screen.availableGeometry()
            self.adjustSize()
            position = QCursor.pos()
            x = min(max(area.left(), position.x()), area.right() - self.width())
            y = min(max(area.top(), position.y()), area.bottom() - self.height())
            self.move(x, y)
        app = QApplication.instance()
        if app is not None:
            app.installEventFilter(self._outside_filter)
        self.show()
        self.raise_()
        self.activateWindow()

    def _translate(self) -> None:
        self._run_prompt(build_translate_prompt(self.selected_text, str(self.target.currentData())))

    def _run_action(self, action: str) -> None:
        try:
            prompt = build_quick_action_prompt(action, self.selected_text)
        except ValueError as exc:
            self.status.setText(str(exc))
            return
        self._run_prompt(prompt)

    def _run_prompt(self, prompt: str) -> None:
        if not self.selected_text:
            self.status.setText("No selected text was captured.")
            return
        self.result.clear()
        self.result.show()
        self.copy_button.hide()
        self.status.setText("Working…")
        self._set_actions_enabled(False)
        self.runner.start(
            self.orchestrator.process_message,
            prompt,
            session_id=self.session_id(),
            allow_tools=False,
            include_context=False,
            fast_mode=True,
        )

    def _on_delta(self, text: str) -> None:
        current = self.result.toPlainText()
        self.result.setPlainText(current + text)
        self.result.setLayoutDirection(text_direction(current + text))

    def _on_result(self, response: Any) -> None:
        reply = str(response.get("reply", "")) if isinstance(response, dict) else str(response)
        if reply and not self.result.toPlainText():
            self.result.setPlainText(reply)
        self.result.setLayoutDirection(text_direction(reply))
        self.status.setText("Done")
        self.copy_button.setVisible(bool(reply))
        self._set_actions_enabled(True)

    def _on_error(self, message: str) -> None:
        self.status.setText(message[:500])
        self._set_actions_enabled(True)

    def _set_actions_enabled(self, enabled: bool) -> None:
        self.target.setEnabled(enabled)
        self.translate_button.setEnabled(enabled)
        for button in self.findChildren(QPushButton):
            if button not in (self.copy_button, self.close_button):
                button.setEnabled(enabled)

    def _copy_result(self) -> None:
        text = self.result.toPlainText()
        if text:
            QApplication.clipboard().setText(text)
            self.status.setText("Copied")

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
                logger.debug("Could not restore prior foreground window")


class _OutsideClickFilter(QObject):
    def __init__(self, popup: QuickActionsPopup) -> None:
        super().__init__(popup)
        self.popup = popup

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:  # noqa: N802 - Qt API name
        if event.type() == QEvent.Type.MouseButtonPress and self.popup.isVisible():
            position = (
                event.globalPosition().toPoint() if hasattr(event, "globalPosition") else None
            )
            if position is not None and not self.popup.frameGeometry().contains(position):
                self.popup.dismiss(restore_focus=False)
        return False
