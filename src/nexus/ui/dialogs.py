"""Secure API-key, permission and preference dialogs."""

from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path
from typing import Any

from PySide6.QtCore import QThread, Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QTabWidget,
    QTableWidget,
    QTableWidgetItem,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)
from nexus.ai.base import ProviderError
from nexus.ai.provider_factory import create_provider
from nexus.config import AppSettings
from nexus.security.audit import AuditLog
from nexus.memory.store import MemoryFact, MemoryStore
from nexus.security.permissions import (
    ALWAYS_CONFIRM_TOOLS,
    PermissionManager,
    PermissionPolicy,
    PermissionRequest,
)
from nexus.security.vault import SecretVault
from nexus.tools.clipboard_history import ClipboardHistory
from nexus.plugins.loader import PluginLoader

logger = logging.getLogger("nexus.ui.dialogs")
PROVIDER_LABELS = {
    "gemini": "Google Gemini",
    "openai_compat": "OpenAI-compatible (DeepSeek / OpenRouter / Groq / custom)",
    "ollama": "Ollama (local)",
}


class ProviderTestWorker(QThread):
    finished_test = Signal(str, bool, str)

    def __init__(self, provider_name: str, provider: Any, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.provider_name = provider_name
        self.provider = provider

    async def _test_and_close(self) -> tuple[bool, str]:
        try:
            connected = await self.provider.test_connection()
            message = "Connection successful." if connected else "Provider did not respond."
            return bool(connected), message
        except ProviderError as exc:
            return False, str(exc)
        except Exception as exc:
            logger.warning("Provider connection test failed (%s)", type(exc).__name__)
            return False, f"Connection test failed ({type(exc).__name__})."
        finally:
            try:
                await self.provider.close()
            except Exception as exc:
                logger.debug("Test adapter cleanup failed (%s)", type(exc).__name__)

    def run(self) -> None:
        success, message = asyncio.run(self._test_and_close())
        self.finished_test.emit(self.provider_name, success, message)


class ApiKeyDialog(QDialog):
    key_saved = Signal(str)

    def __init__(
        self,
        vault: SecretVault,
        parent: QWidget | None = None,
        provider: str = "gemini",
    ) -> None:
        super().__init__(parent)
        self.vault = vault
        self.provider = provider
        self.provider_label = PROVIDER_LABELS.get(provider, provider)
        self.setWindowTitle(f"{self.provider_label} API key")
        self.setMinimumWidth(440)
        layout = QVBoxLayout(self)
        title = QLabel(
            f"Enter your {self.provider_label} API key. It is stored in the OS credential vault, never in app settings."
        )
        title.setWordWrap(True)
        layout.addWidget(title)
        self.key_input = QLineEdit()
        self.key_input.setEchoMode(QLineEdit.EchoMode.Password)
        self.key_input.setPlaceholderText("API key (stored securely)")
        layout.addWidget(self.key_input)
        fallback_note = (
            " GEMINI_API_KEY is supported as a retrieval fallback." if provider == "gemini" else ""
        )
        note = QLabel(
            "On Windows this uses Windows Credential Locker; keys are never written to settings."
            + fallback_note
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
            self.vault.set_provider_api_key(self.provider, raw_key)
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
        actions = [
            ("Deny Once", PermissionPolicy.ASK),
            ("Always Deny", PermissionPolicy.DENY),
            ("Allow Once", None),
        ]
        if request.tool_name not in ALWAYS_CONFIRM_TOOLS:
            actions.append(("Always Allow", PermissionPolicy.ALLOW))
        for label, policy in actions:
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
    provider_settings_changed = Signal()

    def __init__(
        self,
        vault: SecretVault,
        permissions: PermissionManager,
        memory: MemoryStore,
        settings: AppSettings,
        parent: QWidget | None = None,
        audit_log: AuditLog | None = None,
        clipboard_history: ClipboardHistory | None = None,
        plugin_loader: PluginLoader | None = None,
    ) -> None:
        super().__init__(parent)
        self.vault, self.permissions, self.memory, self.settings = (
            vault,
            permissions,
            memory,
            settings,
        )
        self.audit_log = audit_log
        self.clipboard_history = clipboard_history
        self.plugin_loader = plugin_loader
        self._audit_records: list[dict[str, Any]] = []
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

        provider_page = QWidget()
        provider_root = QVBoxLayout(provider_page)
        provider_scroll = QScrollArea()
        provider_scroll.setWidgetResizable(True)
        provider_content = QWidget()
        provider_layout = QVBoxLayout(provider_content)
        route_form = QFormLayout()
        self.primary_provider = QComboBox()
        self.fallback_provider = QLineEdit(", ".join(settings.fallback_order))
        self.fast_mode = QCheckBox("Use selected lightweight model for Fast Mode requests")
        self.fast_mode.setChecked(settings.fast_mode_enabled)
        self.fast_provider = QComboBox()
        self.provider_timeout = QSpinBox()
        self.provider_timeout.setRange(1, 300)
        self.provider_timeout.setValue(round(settings.provider_timeout_seconds))
        for name, label in PROVIDER_LABELS.items():
            self.primary_provider.addItem(label, name)
            self.fast_provider.addItem(label, name)
        self.primary_provider.setCurrentIndex(
            max(0, self.primary_provider.findData(settings.primary_provider))
        )
        self.fast_provider.setCurrentIndex(
            max(0, self.fast_provider.findData(settings.fast_provider))
        )
        route_form.addRow("Primary provider", self.primary_provider)
        route_form.addRow("Ordered fallback IDs", self.fallback_provider)
        route_form.addRow(self.fast_mode, self.fast_provider)
        route_form.addRow("Per-provider timeout (seconds)", self.provider_timeout)
        provider_layout.addLayout(route_form)
        self.provider_controls: dict[str, dict[str, QWidget]] = {}
        self._provider_test_workers: dict[str, ProviderTestWorker] = {}
        for name, label in PROVIDER_LABELS.items():
            values = settings.get_provider_config(name)
            group = QGroupBox(label)
            form = QFormLayout(group)
            enabled = QCheckBox("Enable in provider chain")
            enabled.setChecked(bool(values["enabled"]))
            model = QLineEdit(str(values["model"]))
            endpoint = QLineEdit(str(values["base_url"]))
            endpoint.setPlaceholderText(
                "Default endpoint" if name == "gemini" else "https://… or http://127.0.0.1:11434/v1"
            )
            api_key = QLineEdit()
            api_key.setEchoMode(QLineEdit.EchoMode.Password)
            api_key.setPlaceholderText("Leave empty to keep the key in the OS vault")
            test_button = QPushButton("Test Connection")
            result_label = QLabel("")
            result_row = QHBoxLayout()
            result_row.addWidget(test_button)
            result_row.addWidget(result_label, 1)
            form.addRow("Enabled", enabled)
            form.addRow("Model", model)
            form.addRow("Base URL", endpoint)
            if name != "ollama":
                form.addRow("API key (optional update)", api_key)
            else:
                api_key.setEnabled(False)
            form.addRow("Connection", result_row)
            provider_layout.addWidget(group)
            self.provider_controls[name] = {
                "enabled": enabled,
                "model": model,
                "endpoint": endpoint,
                "api_key": api_key,
                "test": test_button,
                "status": result_label,
            }
            test_button.clicked.connect(
                lambda _checked=False, provider_name=name: self._test_provider(provider_name)
            )
        provider_layout.addStretch(1)
        provider_scroll.setWidget(provider_content)
        provider_root.addWidget(provider_scroll)
        tabs.addTab(provider_page, "Providers & Fallback")

        perm = QWidget()
        pform = QFormLayout(perm)
        self.policy_boxes: dict[str, QComboBox] = {}
        for name in sorted(permissions.policies):
            box = QComboBox()
            for policy in PermissionPolicy:
                if name in ALWAYS_CONFIRM_TOOLS and policy == PermissionPolicy.ALLOW:
                    continue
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

        file_access = QWidget()
        file_form = QFormLayout(file_access)
        self.allowed_directories = QTextEdit()
        self.allowed_directories.setPlaceholderText(
            "One allowed directory per line (initial defaults: Downloads and Desktop)"
        )
        self.allowed_directories.setPlainText("\n".join(settings.allowed_file_directories))
        self.allowed_directories.setMaximumHeight(140)
        file_note = QLabel(
            "File tools are restricted to these roots. Plugins run in-process and are not a security sandbox; "
            "enabled plugin code can access your account and is not constrained by tool permissions. Only enable trusted code."
        )
        file_note.setWordWrap(True)
        file_form.addRow("Allowed file directories", self.allowed_directories)
        file_form.addRow(file_note)
        plugin_inventory = QVBoxLayout()
        plugin_inventory.addWidget(
            QLabel("Plugin inventory — source path, version, and load status")
        )
        self.plugin_status_labels: dict[str, QLabel] = {}
        if self.plugin_loader is not None:
            inventory = self.plugin_loader.inventory()
            if not inventory:
                plugin_inventory.addWidget(QLabel("No .py plugins found."))
            for item in inventory:
                name = str(item["name"])
                plugin_enabled = bool(item["enabled"])
                checkbox = QCheckBox(f"{name} — {'enabled' if plugin_enabled else 'disabled'}")
                checkbox.setChecked(plugin_enabled)
                details = QLabel(
                    f"Version: {item['version']} · Status: {item['status']}\nSource: {item['source_path']}"
                )
                details.setWordWrap(True)
                self.plugin_status_labels[name] = details
                checkbox.toggled.connect(
                    lambda value, plugin_name=name, control=checkbox, status=details: (
                        self._set_plugin_enabled(plugin_name, value, control, status)
                    )
                )
                plugin_inventory.addWidget(checkbox)
                plugin_inventory.addWidget(details)
        file_form.addRow(plugin_inventory)
        tabs.addTab(file_access, "Files & Plugins")

        clipboard_page = QWidget()
        clipboard_layout = QVBoxLayout(clipboard_page)
        self.clipboard_history_enabled = QCheckBox("Collect copied text in temporary history")
        self.clipboard_history_enabled.setChecked(settings.clipboard_history_enabled)
        self.clipboard_history_status = QLabel()
        self.clipboard_history_status.setWordWrap(True)
        self.clipboard_history_enabled.toggled.connect(self._on_clipboard_history_toggled)
        clipboard_layout.addWidget(self.clipboard_history_enabled)
        clipboard_layout.addWidget(self.clipboard_history_status)
        clear_clipboard_history = QPushButton("Clear clipboard history now")
        clear_clipboard_history.clicked.connect(self._clear_clipboard_history)
        clipboard_layout.addWidget(clear_clipboard_history)
        clipboard_layout.addStretch(1)
        self._update_clipboard_history_status(self.clipboard_history_enabled.isChecked())
        tabs.addTab(clipboard_page, "Clipboard Privacy")

        audit_page = QWidget()
        audit_layout = QVBoxLayout(audit_page)
        audit_filters = QHBoxLayout()
        self.audit_search = QLineEdit()
        self.audit_search.setPlaceholderText("Search tool, session, arguments, decision…")
        self.audit_decision = QComboBox()
        self.audit_decision.addItem("All decisions", "all")
        self.audit_decision.addItem("Allowed", "allowed")
        self.audit_decision.addItem("Denied", "denied")
        self.audit_refresh = QPushButton("Refresh")
        self.audit_refresh.clicked.connect(self._refresh_audit)
        self.audit_export = QPushButton("Export CSV…")
        self.audit_export.clicked.connect(self._export_audit)
        audit_filters.addWidget(self.audit_search, 1)
        audit_filters.addWidget(self.audit_decision)
        audit_filters.addWidget(self.audit_refresh)
        audit_filters.addWidget(self.audit_export)
        audit_layout.addLayout(audit_filters)
        self.audit_table = QTableWidget(0, 7)
        self.audit_table.setHorizontalHeaderLabels(
            ["Timestamp (UTC)", "Session", "Tool", "Arguments", "Decision", "Result", "ms"]
        )
        self.audit_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.audit_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.audit_table.setWordWrap(False)
        audit_layout.addWidget(self.audit_table)
        self.audit_search.returnPressed.connect(self._refresh_audit)
        self.audit_decision.currentIndexChanged.connect(self._refresh_audit)
        tabs.addTab(audit_page, "Audit Log")
        self._refresh_audit()

        voice = QWidget()
        vform = QFormLayout(voice)
        self.auto_speak = QComboBox()
        self.auto_speak.addItems(["Off", "On"])
        self.auto_speak.setCurrentIndex(int(settings.auto_speak))
        self.whisper = QComboBox()
        self.whisper.addItems(["tiny", "base", "small", "medium", "large-v3"])
        self.whisper.setCurrentText(settings.whisper_model_size)
        self.record_time = QSpinBox()
        self.record_time.setRange(2, 25)
        self.record_time.setValue(round(settings.voice_record_seconds))
        self.trailing_silence = QDoubleSpinBox()
        self.trailing_silence.setRange(0.3, 5.0)
        self.trailing_silence.setSingleStep(0.1)
        self.trailing_silence.setSuffix(" s")
        self.trailing_silence.setValue(settings.voice_trailing_silence_seconds)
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
        vform.addRow("Maximum recording time (seconds)", self.record_time)
        vform.addRow("Stop after trailing silence", self.trailing_silence)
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

    def _set_plugin_enabled(
        self, plugin_name: str, enabled: bool, checkbox: QCheckBox, status: QLabel
    ) -> None:
        if self.plugin_loader is None:
            return
        try:
            self.plugin_loader.set_enabled(plugin_name, enabled)
        except (OSError, ValueError) as exc:
            checkbox.blockSignals(True)
            checkbox.setChecked(not enabled)
            checkbox.setText(f"{plugin_name} — {'enabled' if not enabled else 'disabled'}")
            checkbox.blockSignals(False)
            QMessageBox.warning(self, "Plugin setting not saved", str(exc))
            return
        checkbox.setText(f"{plugin_name} — {'enabled' if enabled else 'disabled'}")
        state = (
            "enabled; restart NEXUS AI to load"
            if enabled
            else ("disabled; tool calls are blocked now, restart to fully unload plugin code")
        )
        status.setText(
            f"Plugin {state}. In-process code cannot be forcibly sandboxed or stopped safely."
        )

    def _on_clipboard_history_toggled(self, enabled: bool) -> None:
        self._update_clipboard_history_status(enabled)
        try:
            self.settings.clipboard_history_enabled = enabled
        except OSError:
            self.clipboard_history_enabled.blockSignals(True)
            self.clipboard_history_enabled.setChecked(not enabled)
            self.clipboard_history_enabled.blockSignals(False)
            self._update_clipboard_history_status(not enabled)
            QMessageBox.warning(
                self, "Setting not saved", "Clipboard preference could not be saved."
            )
            return
        if self.clipboard_history is not None:
            self.clipboard_history.set_enabled(enabled)

    def _update_clipboard_history_status(self, enabled: bool) -> None:
        state = "ON" if enabled else "OFF"
        detail = (
            "Copied plain text may be kept temporarily in memory; it is filtered for common secret patterns."
            if enabled
            else "Clipboard monitoring is disabled. No copied text is collected."
        )
        self.clipboard_history_status.setText(f"Clipboard history: {state}. {detail}")

    def _clear_clipboard_history(self) -> None:
        if self.clipboard_history is not None:
            self.clipboard_history.clear()
        self.clipboard_history_status.setText(
            "Clipboard history cleared from memory. Collection remains "
            + ("enabled." if self.clipboard_history_enabled.isChecked() else "disabled.")
        )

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

    def _test_provider(self, provider_name: str) -> None:
        if (
            provider_name in self._provider_test_workers
            and self._provider_test_workers[provider_name].isRunning()
        ):
            return
        controls = self.provider_controls[provider_name]
        status = controls["status"]
        assert isinstance(status, QLabel)
        status.setText("Testing…")
        try:
            model = controls["model"]
            endpoint = controls["endpoint"]
            key_field = controls["api_key"]
            assert isinstance(model, QLineEdit)
            assert isinstance(endpoint, QLineEdit)
            assert isinstance(key_field, QLineEdit)
            config_override = {
                "model": model.text().strip(),
                "base_url": endpoint.text().strip(),
            }
            key = key_field.text().strip() or None
            adapter = create_provider(
                provider_name,
                self.settings,
                self.vault,
                api_key_override=key,
                config_override=config_override,
            )
        except Exception as exc:
            status.setText(f"Not ready: {exc}")
            return
        worker = ProviderTestWorker(provider_name, adapter, self)
        worker.finished_test.connect(
            self._provider_test_finished, Qt.ConnectionType.QueuedConnection
        )
        worker.finished.connect(
            lambda name=provider_name: self._provider_test_complete(name),
            Qt.ConnectionType.QueuedConnection,
        )
        self._provider_test_workers[provider_name] = worker
        worker.start()

    def _provider_test_finished(self, provider_name: str, success: bool, message: str) -> None:
        controls = self.provider_controls.get(provider_name)
        if controls:
            status = controls["status"]
            if isinstance(status, QLabel):
                status.setText(message)
                status.setStyleSheet("color:#55d6a5" if success else "color:#ffb45b")

    def _provider_test_complete(self, provider_name: str) -> None:
        worker = self._provider_test_workers.pop(provider_name, None)
        if worker is not None:
            worker.deleteLater()

    def wait_for_provider_tests(self) -> None:
        for worker in tuple(self._provider_test_workers.values()):
            if worker.isRunning():
                worker.wait()

    def _refresh_audit(self, *_: object) -> None:
        if self.audit_log is None:
            records: list[dict[str, Any]] = []
            self.audit_export.setEnabled(False)
        else:
            self.audit_export.setEnabled(True)
            records = self.audit_log.search(
                self.audit_search.text(),
                decision=str(self.audit_decision.currentData()),
                limit=1000,
            )
        self._audit_records = records
        self.audit_table.setRowCount(len(records))
        for row_index, record in enumerate(records):
            values = (
                record.get("timestamp", ""),
                record.get("session_id", ""),
                record.get("tool_name", ""),
                json.dumps(record.get("sanitized_arguments", {}), ensure_ascii=False),
                record.get("decision", ""),
                record.get("outcome", ""),
                str(record.get("duration_ms", 0)),
            )
            for column, value in enumerate(values):
                item = QTableWidgetItem(str(value))
                item.setToolTip(str(value))
                self.audit_table.setItem(row_index, column, item)
        self.audit_table.resizeColumnsToContents()

    def _export_audit(self) -> None:
        if self.audit_log is None:
            return
        path, _selected_filter = QFileDialog.getSaveFileName(
            self, "Export audit log", "nexus-audit.csv", "CSV files (*.csv)"
        )
        if not path:
            return
        try:
            self.audit_log.export_csv(Path(path), self._audit_records)
        except OSError as exc:
            QMessageBox.warning(self, "Export failed", f"Could not export the audit log: {exc}")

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
            self.settings.clipboard_history_enabled = self.clipboard_history_enabled.isChecked()
            if self.clipboard_history is not None:
                self.clipboard_history.set_enabled(self.settings.clipboard_history_enabled)
            self.settings.auto_speak = self.auto_speak.currentIndex() == 1
            self.settings.whisper_model_size = self.whisper.currentText()
            self.settings.voice_record_seconds = float(self.record_time.value())
            self.settings.voice_trailing_silence_seconds = float(self.trailing_silence.value())
            self.settings.voice_language = str(self.voice_language.currentData())
            self.settings.microphone_device = self.microphone.currentData()
            self.settings.tts_voices = voices
            directories = [
                line.strip()
                for line in self.allowed_directories.toPlainText().splitlines()
                if line.strip()
            ]
            self.settings.allowed_file_directories = directories
            self.settings.primary_provider = str(self.primary_provider.currentData())
            self.settings.fallback_order = [
                item.strip() for item in self.fallback_provider.text().split(",") if item.strip()
            ]
            self.settings.fast_mode_enabled = self.fast_mode.isChecked()
            self.settings.fast_provider = str(self.fast_provider.currentData())
            self.settings.provider_timeout_seconds = float(self.provider_timeout.value())
            for provider_name, controls in self.provider_controls.items():
                enabled = controls["enabled"]
                provider_model = controls["model"]
                endpoint = controls["endpoint"]
                api_key = controls["api_key"]
                assert isinstance(enabled, QCheckBox)
                assert isinstance(provider_model, QLineEdit)
                assert isinstance(endpoint, QLineEdit)
                assert isinstance(api_key, QLineEdit)
                provider_model_name = provider_model.text().strip()
                if not provider_model_name:
                    raise ValueError(f"{PROVIDER_LABELS[provider_name]} model cannot be blank")
                self.settings.set_provider_config(
                    provider_name,
                    {
                        "enabled": enabled.isChecked(),
                        "model": provider_model_name,
                        "base_url": endpoint.text().strip(),
                    },
                )
                if provider_name == "gemini":
                    self.settings.model_name = provider_model_name
                entered_key = api_key.text().strip()
                if entered_key:
                    self.vault.set_provider_api_key(provider_name, entered_key)
                    api_key.clear()
            self.settings.command_palette_enabled = self.palette_hotkey_enabled.isChecked()
            self.settings.command_palette_hotkey = self.palette_hotkey.text().strip()
            self.settings.quick_actions_enabled = self.quick_actions_enabled.isChecked()
            self.settings.quick_actions_hotkey = self.quick_actions_hotkey.text().strip()
            for name, box in self.policy_boxes.items():
                self.permissions.set_policy(name, box.currentData())
            self.hotkeys_changed.emit()
            self.provider_settings_changed.emit()
            self.accept()
        except (ValueError, OSError) as exc:
            QMessageBox.warning(self, "Settings not saved", str(exc))
