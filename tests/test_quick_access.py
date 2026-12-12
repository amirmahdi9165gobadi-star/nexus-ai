from __future__ import annotations

from pathlib import Path

import pytest
from PySide6.QtCore import QCoreApplication, QObject, QMimeData, Signal

from nexus.config import AppSettings
from nexus.ui.hotkey_config import parse_hotkey
from nexus.ui.hotkeys import GlobalHotkeyManager
from nexus.ui.quick_action_utils import (
    build_quick_action_prompt,
    build_translate_prompt,
    capture_selected_text_preserving_clipboard,
    send_copy_shortcut,
    text_direction,
)
from PySide6.QtCore import Qt


def test_parse_default_and_custom_hotkeys() -> None:
    assert parse_hotkey("Alt+Space") == (0x20, 0x0001)
    assert parse_hotkey("Ctrl+Shift+N") == (0x4E, 0x0002 | 0x0004)
    assert parse_hotkey("win+f12") == (0x7B, 0x0008)


def test_parse_hotkey_rejects_invalid_or_ambiguous_values() -> None:
    for invalid in ("", "Space", "Ctrl+", "Ctrl+Alt+N+M", "Ctrl+Ctrl+N", "Ctrl+F25"):
        try:
            parse_hotkey(invalid)
        except ValueError:
            continue
        raise AssertionError(f"Invalid hotkey was accepted: {invalid!r}")


def test_hotkey_registration_conflict_fails_without_raising() -> None:
    application = QCoreApplication.instance() or QCoreApplication([])
    manager = GlobalHotkeyManager(application)

    class ConflictingUser32:
        @staticmethod
        def RegisterHotKey(*args: object) -> bool:
            return False

    manager._user32 = ConflictingUser32()
    assert not manager.bind("palette", "Alt+Space", lambda: None)
    manager.shutdown()


def test_quick_access_settings_round_trip_and_validation(tmp_path: Path) -> None:
    path = tmp_path / "settings.json"
    settings = AppSettings(path)
    assert settings.command_palette_enabled
    assert settings.quick_actions_enabled
    assert settings.command_palette_hotkey == "Alt+Space"
    assert settings.quick_actions_hotkey == "Ctrl+Shift+N"
    settings.command_palette_hotkey = "Ctrl+Alt+P"
    settings.command_palette_enabled = False
    settings.quick_actions_hotkey = "Alt+F8"
    settings.quick_actions_enabled = True
    loaded = AppSettings(path)
    assert loaded.command_palette_hotkey == "Ctrl+Alt+P"
    assert not loaded.command_palette_enabled
    assert loaded.quick_actions_hotkey == "Alt+F8"
    assert loaded.quick_actions_enabled
    try:
        loaded.quick_actions_hotkey = "Ctrl+NoSuchKey"
    except ValueError:
        pass
    else:
        raise AssertionError("Invalid hotkey should not be persisted")


def test_quick_action_prompt_builders() -> None:
    translated = build_translate_prompt("Merhaba dünya", "fa")
    assert "Detect its source language automatically" in translated
    assert "فارسی" in translated and "Merhaba dünya" in translated
    assert "Fix grammar" in build_quick_action_prompt("polish", "  text  ")
    assert "exactly three" in build_quick_action_prompt("summarize", "text")
    assert "simply" in build_quick_action_prompt("explain", "text")
    for builder in (
        lambda: build_translate_prompt("hello", "xx"),
        lambda: build_quick_action_prompt("unknown", "hello"),
        lambda: build_quick_action_prompt("polish", "  "),
    ):
        try:
            builder()
        except ValueError:
            continue
        raise AssertionError("Invalid prompt arguments should be rejected")


def test_result_direction_detects_rtl_and_ltr() -> None:
    assert text_direction("سلام دنیا") is Qt.LayoutDirection.RightToLeft
    assert text_direction("Hello world") is Qt.LayoutDirection.LeftToRight
    assert text_direction("123") is Qt.LayoutDirection.LeftToRight


class _FakeClipboard(QObject):
    dataChanged = Signal()

    def __init__(self) -> None:
        super().__init__()
        self._mime = QMimeData()
        self._mime.setText("previous clipboard")
        self._mime.setData("application/x-nexus-test", b"preserve-me")

    def mimeData(self) -> QMimeData:
        return self._mime

    def text(self) -> str:
        return self._mime.text()

    def setText(self, text: str) -> None:
        mime = QMimeData()
        mime.setText(text)
        self._mime = mime
        self.dataChanged.emit()

    def setMimeData(self, mime: QMimeData) -> None:
        self._mime = mime
        self.dataChanged.emit()


def test_clipboard_selection_capture_restores_all_mime_formats() -> None:
    clipboard = _FakeClipboard()
    sent: list[str] = []

    def mock_ctrl_c() -> None:
        sent.append("ctrl+c")
        clipboard.setText("selected text")

    result = capture_selected_text_preserving_clipboard(clipboard, mock_ctrl_c)
    assert result == "selected text"
    assert sent == ["ctrl+c"]
    assert clipboard.text() == "previous clipboard"
    assert bytes(clipboard.mimeData().data("application/x-nexus-test")) == b"preserve-me"


def test_clipboard_is_restored_when_copy_action_fails() -> None:
    clipboard = _FakeClipboard()

    def fail_copy() -> None:
        raise OSError("mock keyboard failure")

    with pytest.raises(OSError):
        capture_selected_text_preserving_clipboard(clipboard, fail_copy)
    assert clipboard.text() == "previous clipboard"
    assert bytes(clipboard.mimeData().data("application/x-nexus-test")) == b"preserve-me"


def test_send_copy_shortcut_uses_injected_keyboard_api() -> None:
    calls: list[tuple[int, int, int, int]] = []

    class MockUser32:
        @staticmethod
        def keybd_event(vk: int, scan: int, flags: int, extra: int) -> None:
            calls.append((vk, scan, flags, extra))

    send_copy_shortcut(MockUser32())
    assert calls == [
        (0x11, 0, 0, 0),
        (0x43, 0, 0, 0),
        (0x43, 0, 2, 0),
        (0x11, 0, 2, 0),
    ]
