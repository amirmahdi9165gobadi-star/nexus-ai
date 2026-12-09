"""Modal dialogs for API key entry and tool execution confirmation."""

from __future__ import annotations

import json
from typing import Any

from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QLabel,
    QLineEdit,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)


class ApiKeyDialog(QDialog):
    """Dialog prompting the user to enter or update their Gemini API key."""

    def __init__(self, current_key: str = "", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("NEXUS AI — Gemini API Key")
        self.setMinimumWidth(400)

        layout = QVBoxLayout(self)
        form = QFormLayout()

        self._input = QLineEdit(self)
        self._input.setEchoMode(QLineEdit.EchoMode.Password)
        self._input.setPlaceholderText("AIza...")
        if current_key:
            self._input.setText(current_key)

        form.addRow("Gemini API Key:", self._input)
        layout.addLayout(form)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel,
            parent=self,
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def get_api_key(self) -> str:
        """Return the trimmed API key entered by the user."""
        return self._input.text().strip()


class ToolConfirmDialog(QDialog):
    """Dialog asking the user to approve or deny a tool invocation."""

    def __init__(
        self,
        tool_name: str,
        arguments: dict[str, Any],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("NEXUS AI — Confirm Tool Action")
        self.setMinimumWidth(420)

        layout = QVBoxLayout(self)
        header = QLabel(f"Allow NEXUS AI to execute tool <b>{tool_name}</b>?", self)
        header.setWordWrap(True)
        layout.addWidget(header)

        args_view = QTextEdit(self)
        args_view.setReadOnly(True)
        args_view.setPlainText(json.dumps(arguments, indent=2, ensure_ascii=False))
        args_view.setMaximumHeight(160)
        layout.addWidget(args_view)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Yes | QDialogButtonBox.StandardButton.No,
            parent=self,
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
