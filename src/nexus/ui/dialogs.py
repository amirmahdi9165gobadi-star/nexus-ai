from __future__ import annotations

import json
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QTextEdit,
    QVBoxLayout,
)
from nexus.security.permissions import PermissionRequest
from nexus.security.vault import SecretVault


class ApiKeyDialog(QDialog):
    def __init__(self, vault: SecretVault, parent=None) -> None:
        super().__init__(parent)
        self.vault = vault
        self.setWindowTitle("تنظیم کلید Gemini API - NEXUS AI")
        self.setMinimumWidth(440)

        layout = QVBoxLayout(self)

        title = QLabel("برای فعال‌سازی دستیار NEXUS AI، کلید Google Gemini API خود را وارد کنید:")
        title.setWordWrap(True)
        layout.addWidget(title)

        self.key_input = QLineEdit()
        self.key_input.setEchoMode(QLineEdit.EchoMode.Password)
        self.key_input.setPlaceholderText("AIzaSy...")
        layout.addWidget(self.key_input)

        note = QLabel("کلید شما به صورت رمزنگاری‌شده در Windows Credential Locker ذخیره می‌شود.")
        note.setStyleSheet("color: #888; font-size: 11px;")
        layout.addWidget(note)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self._on_save)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _on_save(self) -> None:
        raw_key = self.key_input.text().strip()
        try:
            self.vault.set_gemini_api_key(raw_key)
            self.accept()
        except Exception as exc:
            QMessageBox.warning(self, "کلید نامعتبر", str(exc))


class PermissionConfirmDialog(QDialog):
    def __init__(self, request: PermissionRequest, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("تایید دسترسی امنیتی - NEXUS AI")
        self.setMinimumWidth(420)
        self.setWindowFlags(self.windowFlags() | Qt.WindowType.WindowStaysOnTopHint)

        layout = QVBoxLayout(self)

        header = QLabel(f"دستیار درخواست اجرای ابزار «{request.tool_name}» را دارد:")
        header.setStyleSheet("font-weight: bold; font-size: 13px;")
        layout.addWidget(header)

        desc = QLabel(request.description)
        desc.setWordWrap(True)
        layout.addWidget(desc)

        if request.arguments:
            args_box = QTextEdit()
            args_box.setReadOnly(True)
            args_box.setMaximumHeight(90)
            args_box.setPlainText(json.dumps(request.arguments, indent=2, ensure_ascii=False))
            layout.addWidget(args_box)

        btn_layout = QHBoxLayout()
        deny_btn = QPushButton("رد کردن (Deny)")
        allow_btn = QPushButton("اجازه اجرا (Allow)")
        allow_btn.setStyleSheet("background-color: #2563eb; color: white; font-weight: bold; padding: 6px 14px;")

        deny_btn.clicked.connect(self.reject)
        allow_btn.clicked.connect(self.accept)

        btn_layout.addWidget(deny_btn)
        btn_layout.addWidget(allow_btn)
        layout.addLayout(btn_layout)
