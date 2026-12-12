"""Secure API-key, permission and preference dialogs."""

from __future__ import annotations

import json
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QTabWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)
from nexus.config import AppSettings
from nexus.memory.store import MemoryFact, MemoryStore
from nexus.security.permissions import PermissionManager, PermissionPolicy, PermissionRequest
from nexus.security.vault import SecretVault


class ApiKeyDialog(QDialog):
    key_saved = Signal(str)

    def __init__(self, vault: SecretVault, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.vault = vault
        self.setWindowTitle("Gemini API key")
        self.setMinimumWidth(440)
        layout = QVBoxLayout(self)
        title = QLabel(
            "Enter your Google Gemini API key. It is stored in the OS credential vault, never in app settings."
        )
        title.setWordWrap(True)
        layout.addWidget(title)
        self.key_input = QLineEdit()
        self.key_input.setEchoMode(QLineEdit.EchoMode.Password)
        self.key_input.setPlaceholderText("AIza…")
        layout.addWidget(self.key_input)
        note = QLabel(
            "On Windows this uses Windows Credential Locker. GEMINI_API_KEY is supported as a fallback."
        )
        note.setWordWrap(True)
        note.setStyleSheet("color: #91a0b5")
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
            self.key_saved.emit(raw_key)
            self.accept()
        except ValueError as exc:
            QMessageBox.warning(self, "Invalid API key", str(exc))
        except Exception:
            QMessageBox.warning(
                self,
                "Credential storage failed",
                "Could not save the key to the operating-system credential vault.",
            )


class PermissionConfirmDialog(QDialog):
    def __init__(self, request: PermissionRequest, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Permission request — NEXUS AI")
        self.setMinimumWidth(440)
        self.setWindowFlags(self.windowFlags() | Qt.WindowType.WindowStaysOnTopHint)
        self.policy: PermissionPolicy | None = None
        layout = QVBoxLayout(self)
        header = QLabel(f"NEXUS wants to run: {request.tool_name}")
        header.setStyleSheet("font-weight: 700; font-size: 15px")
        layout.addWidget(header)
        desc = QLabel(request.description)
        desc.setWordWrap(True)
        layout.addWidget(desc)
        if request.arguments:
            args = QTextEdit()
            args.setReadOnly(True)
            args.setMaximumHeight(130)
            args.setPlainText(json.dumps(request.arguments, indent=2, ensure_ascii=False))
            layout.addWidget(args)
        row = QHBoxLayout()
        for label, policy in (
            ("Deny Once", PermissionPolicy.ASK),
            ("Always Deny", PermissionPolicy.DENY),
            ("Allow Once", None),
            ("Always Allow", PermissionPolicy.ALLOW),
        ):
            button = QPushButton(label)
            if label.startswith("Allow"):
                button.setStyleSheet("background:#16a37a;color:white;font-weight:700")
            button.clicked.connect(
                lambda _checked=False, p=policy, yes=label.startswith("Allow"): self._choose(p, yes)
            )
            row.addWidget(button)
        layout.addLayout(row)

    def _choose(self, policy: PermissionPolicy | None, allow: bool) -> None:
        self.policy = policy or PermissionPolicy.ASK
        self.setResult(self.DialogCode.Accepted if allow else self.DialogCode.Rejected)
        self.accept() if allow else self.reject()


class SettingsDialog(QDialog):
    """Tabbed settings for model, permissions, long-term memory, voice and hotkeys."""

    key_saved = Signal(str)
    hotkeys_changed = Signal()

    def __init__(
        self,
        vault: SecretVault,
        permissions: PermissionManager,
        memory: MemoryStore,
        settings: AppSettings,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.vault, self.permissions, self.memory, self.settings = (
            vault,
            permissions,
            memory,
            settings,
        )
        self.setWindowTitle("NEXUS AI Settings")
        self.resize(620, 500)
        root = QVBoxLayout(self)
        tabs = QTabWidget()
        root.addWidget(tabs)

        api = QWidget()
        form = QFormLayout(api)
        self.model = QComboBox()
        self.model.setEditable(True)
        self.model.addItems(["gemini-2.5-flash", "gemini-2.5-pro", "gemini-2.0-flash"])
        self.model.setCurrentText(settings.model_name)
        form.addRow("Gemini model", self.model)
        self.api_key_button = QPushButton("Update API key…")
        self.api_key_button.clicked.connect(self._edit_key)
        form.addRow("Credential", self.api_key_button)
        local_api_note = QLabel(
            "The optional loopback API requires a bearer token and is not used by the desktop chat UI."
        )
        local_api_note.setWordWrap(True)
        form.addRow(local_api_note)
        self.local_api_token_button = QPushButton("Copy local API bearer token")
        self.local_api_token_button.clicked.connect(self._copy_local_api_token)
        form.addRow("Local API", self.local_api_token_button)
        self.local_api_warning = QLabel("")
        self.local_api_warning.setWordWrap(True)
        self.local_api_warning.setStyleSheet("color:#ffb45b")
        form.addRow(self.local_api_warning)
        tabs.addTab(api, "API & Model")

        perm = QWidget()
        pform = QFormLayout(perm)
        self.policy_boxes: dict[str, QComboBox] = {}
        for name in sorted(permissions.policies):
            box = QComboBox()
            for policy in PermissionPolicy:
                box.addItem(policy.value.title(), policy)
            box.setCurrentIndex(max(0, box.findData(permissions.get_policy(name))))
            self.policy_boxes[name] = box
            pform.addRow(name, box)
        tabs.addTab(perm, "Permissions")

        mem = QWidget()
        mlayout = QVBoxLayout(mem)
        self.facts = QTextEdit()
        self.facts.setPlaceholderText("One fact per line: key | value | category")
        self._load_facts()
        mlayout.addWidget(QLabel("Saved facts (one per line: key | value | category)"))
        mlayout.addWidget(self.facts)
        clear = QPushButton("Clear all chat history")
        clear.clicked.connect(self._clear_history)
        mlayout.addWidget(clear)
        tabs.addTab(mem, "Memory")

        voice = QWidget()
        vform = QFormLayout(voice)
        self.auto_speak = QComboBox()
        self.auto_speak.addItems(["Off", "On"])
        self.auto_speak.setCurrentIndex(int(settings.auto_speak))
        self.whisper = QComboBox()
        self.whisper.addItems(["tiny", "base", "small", "medium", "large-v3"])
        self.whisper.setCurrentText(settings.whisper_model_size)
        self.record_time = QSpinBox()
        self.record_time.setRange(2, 30)
        self.record_time.setValue(round(settings.voice_record_seconds))
        self.voice_language = QComboBox()
        for label, language in (
            ("Auto detect", "auto"),
            ("Persian", "fa"),
            ("Turkish", "tr"),
            ("English", "en"),
        ):
            self.voice_language.addItem(label, language)
        self.voice_language.setCurrentIndex(
            max(0, self.voice_language.findData(settings.voice_language))
        )
        self.microphone = QComboBox()
        self.microphone.addItem("System default microphone", None)
        try:
            from nexus.integrations.stt import SpeechToTextEngine

            for index, device_name in SpeechToTextEngine.list_input_devices():
                self.microphone.addItem(f"{device_name} (device {index})", index)
        except Exception:
            self.microphone.setToolTip(
                "Audio device enumeration is unavailable; the system default will be used."
            )
        selected_device = self.microphone.findData(settings.microphone_device)
        self.microphone.setCurrentIndex(max(0, selected_device))
        self.voices: dict[str, QComboBox] = {}
        voice_options = {
            "fa": ["fa-IR-DilaraNeural", "fa-IR-FaridNeural"],
            "tr": ["tr-TR-EmelNeural", "tr-TR-AhmetNeural"],
            "en": ["en-US-AriaNeural", "en-US-GuyNeural", "en-GB-SoniaNeural"],
        }
        for lang, label in (
            ("fa", "Persian voice"),
            ("tr", "Turkish voice"),
            ("en", "English voice"),
        ):
            voice = QComboBox()
            voice.setEditable(True)
            voice.addItems(voice_options[lang])
            voice.setCurrentText(settings.tts_voices.get(lang, ""))
            self.voices[lang] = voice
            vform.addRow(label, voice)
        vform.addRow("Auto-speak replies", self.auto_speak)
        vform.addRow("Whisper model", self.whisper)
        vform.addRow("Recording duration (seconds)", self.record_time)
        vform.addRow("Speech recognition language", self.voice_language)
        vform.addRow("Microphone input", self.microphone)
        tabs.addTab(voice, "Voice")

        hotkeys = QWidget()
        hform = QFormLayout(hotkeys)
        self.palette_hotkey_enabled = QCheckBox("Enable command palette")
        self.palette_hotkey_enabled.setChecked(settings.command_palette_enabled)
        self.palette_hotkey = QLineEdit(settings.command_palette_hotkey)
        self.palette_hotkey.setPlaceholderText("Alt+Space")
        hform.addRow(self.palette_hotkey_enabled, self.palette_hotkey)
        self.quick_actions_enabled = QCheckBox("Enable selected-text quick actions")
        self.quick_actions_enabled.setChecked(settings.quick_actions_enabled)
        self.quick_actions_hotkey = QLineEdit(settings.quick_actions_hotkey)
        self.quick_actions_hotkey.setPlaceholderText("Ctrl+Shift+N")
        hform.addRow(self.quick_actions_enabled, self.quick_actions_hotkey)
        hotkey_note = QLabel(
            "Use modifier+key combinations (for example Alt+Space or Ctrl+Shift+N). "
            "Unavailable or conflicting Windows hotkeys are logged and will not crash NEXUS."
        )
        hotkey_note.setWordWrap(True)
        hform.addRow(hotkey_note)
        tabs.addTab(hotkeys, "Quick Access")

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self._save)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)

    def _edit_key(self) -> None:
        dialog = ApiKeyDialog(self.vault, self)
        dialog.key_saved.connect(self.key_saved.emit)
        dialog.exec()

    def _copy_local_api_token(self) -> None:
        try:
            from PySide6.QtWidgets import QApplication

            if QApplication.instance() is None:
                raise RuntimeError("Desktop clipboard is unavailable")
            QApplication.clipboard().setText(self.vault.get_or_create_local_api_token())
            self.local_api_warning.setText(
                "Bearer token copied to the clipboard. Treat it like a password."
            )
        except Exception:
            self.local_api_warning.setText(
                "Could not retrieve the API token from the OS credential vault; the local API remains disabled."
            )

    def _load_facts(self) -> None:
        self.facts.setPlainText(
            "\n".join(f"{f.key} | {f.value} | {f.category}" for f in self.memory.get_fact_records())
        )

    def _clear_history(self) -> None:
        answer = QMessageBox.question(
            self, "Clear history", "Delete all chat messages from every session?"
        )
        if answer == QMessageBox.StandardButton.Yes:
            self.memory.clear_history()

    def _save(self) -> None:
        try:
            model = self.model.currentText().strip()
            if not model:
                raise ValueError("Model name cannot be blank")
            voices = {lang: field.currentText().strip() for lang, field in self.voices.items()}
            if not all(voices.values()):
                raise ValueError("All three TTS voice names are required")
            facts: list[MemoryFact] = []
            seen_keys: set[str] = set()
            for line in self.facts.toPlainText().splitlines():
                if not line.strip():
                    continue
                chunks = [part.strip() for part in line.split("|", 2)]
                if len(chunks) < 2 or not chunks[0] or not chunks[1]:
                    raise ValueError("Each fact must use: key | value | category")
                if chunks[0] in seen_keys:
                    raise ValueError(f"Duplicate fact key: {chunks[0]}")
                seen_keys.add(chunks[0])
                facts.append(
                    MemoryFact(
                        key=chunks[0],
                        value=chunks[1],
                        category=chunks[2] if len(chunks) > 2 else "general",
                    )
                )
            self.memory.replace_facts(facts)
            self.settings.model_name = model
            self.settings.auto_speak = self.auto_speak.currentIndex() == 1
            self.settings.whisper_model_size = self.whisper.currentText()
            self.settings.voice_record_seconds = float(self.record_time.value())
            self.settings.voice_language = str(self.voice_language.currentData())
            self.settings.microphone_device = self.microphone.currentData()
            self.settings.tts_voices = voices
            self.settings.command_palette_enabled = self.palette_hotkey_enabled.isChecked()
            self.settings.command_palette_hotkey = self.palette_hotkey.text().strip()
            self.settings.quick_actions_enabled = self.quick_actions_enabled.isChecked()
            self.settings.quick_actions_hotkey = self.quick_actions_hotkey.text().strip()
            for name, box in self.policy_boxes.items():
                self.permissions.set_policy(name, box.currentData())
            self.hotkeys_changed.emit()
            self.accept()
        except (ValueError, OSError) as exc:
            QMessageBox.warning(self, "Settings not saved", str(exc))
