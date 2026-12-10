from __future__ import annotations

import httpx
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from nexus.ui.dialogs import ConsentDialog, SettingsDialog

API_BASE_URL = "http://127.0.0.1:8765"

TRANSLATIONS = {
    "en": {
        "title": "NEXUS AI",
        "placeholder": "Type a command or message...",
        "send": "Send",
        "settings": "Settings",
        "language": "Language:",
        "error": "Connection Error",
    },
    "fa": {
        "title": "نکسوس هوش مصنوعی",
        "placeholder": "دستور یا پیام خود را بنویسید...",
        "send": "ارسال",
        "settings": "تنظیمات",
        "language": "زبان:",
        "error": "خطای اتصال",
    },
    "tr": {
        "title": "NEXUS AI",
        "placeholder": "Bir komut veya mesaj yazın...",
        "send": "Gönder",
        "settings": "Ayarlar",
        "language": "Dil:",
        "error": "Bağlantı Hatası",
    },
}


class NexusMainWindow(QMainWindow):
    def __init__(self, api_base_url: str = API_BASE_URL) -> None:
        super().__init__()
        self.api_base_url = api_base_url.rstrip("/")
        self.current_lang = "en"
        self.client = httpx.Client(base_url=self.api_base_url, timeout=30.0)

        self.setMinimumSize(720, 520)
        central = QWidget(self)
        self.setCentralWidget(central)
        root_layout = QVBoxLayout(central)

        top_bar = QHBoxLayout()
        self.lang_label = QLabel()
        self.lang_combo = QComboBox()
        self.lang_combo.addItem("English", "en")
        self.lang_combo.addItem("فارسی", "fa")
        self.lang_combo.addItem("Türkçe", "tr")
        self.lang_combo.currentIndexChanged.connect(self._on_language_changed)

        self.settings_btn = QPushButton()
        self.settings_btn.clicked.connect(self._open_settings)

        top_bar.addWidget(self.lang_label)
        top_bar.addWidget(self.lang_combo)
        top_bar.addStretch()
        top_bar.addWidget(self.settings_btn)
        root_layout.addLayout(top_bar)

        self.chat_view = QTextEdit()
        self.chat_view.setReadOnly(True)
        root_layout.addWidget(self.chat_view)

        input_bar = QHBoxLayout()
        self.input_field = QLineEdit()
        self.input_field.returnPressed.connect(self._send_message)
        self.send_btn = QPushButton()
        self.send_btn.clicked.connect(self._send_message)
        input_bar.addWidget(self.input_field)
        input_bar.addWidget(self.send_btn)
        root_layout.addLayout(input_bar)

        self._apply_language("en")

    def _on_language_changed(self) -> None:
        lang = self.lang_combo.currentData()
        if lang:
            self._apply_language(lang)

    def _apply_language(self, lang: str) -> None:
        self.current_lang = lang if lang in TRANSLATIONS else "en"
        strings = TRANSLATIONS[self.current_lang]
        direction = (
            Qt.LayoutDirection.RightToLeft
            if self.current_lang == "fa"
            else Qt.LayoutDirection.LeftToRight
        )
        self.setLayoutDirection(direction)
        self.setWindowTitle(strings["title"])
        self.lang_label.setText(strings["language"])
        self.input_field.setPlaceholderText(strings["placeholder"])
        self.send_btn.setText(strings["send"])
        self.settings_btn.setText(strings["settings"])

    def _send_message(self) -> None:
        text = self.input_field.text().strip()
        if not text:
            return
        self.input_field.clear()
        self.chat_view.append(f"You: {text}")
        try:
            resp = self.client.post("/chat", json={"message": text, "language": self.current_lang})
            resp.raise_for_status()
            data = resp.json()
            if data.get("requires_consent"):
                dialog = ConsentDialog(
                    action=data.get("action", "Sensitive Operation"),
                    details=data.get("details", ""),
                    parent=self,
                )
                if dialog.exec():
                    confirm_resp = self.client.post(
                        "/confirm",
                        json={"token": data.get("consent_token"), "approved": True},
                    )
                    confirm_resp.raise_for_status()
                    data = confirm_resp.json()
                else:
                    self.chat_view.append("NEXUS: Action cancelled by user.")
                    return
            reply = data.get("reply", "")
            if reply:
                self.chat_view.append(f"NEXUS: {reply}")
        except Exception as exc:
            QMessageBox.warning(self, TRANSLATIONS[self.current_lang]["error"], str(exc))

    def _open_settings(self) -> None:
        dialog = SettingsDialog(api_base_url=self.api_base_url, parent=self)
        dialog.exec()

    def closeEvent(self, event) -> None:
        self.client.close()
        super().closeEvent(event)
