"""Pure prompt helpers and mockable clipboard/keyboard operations for quick actions."""

from __future__ import annotations

import ctypes
import os
import uuid
from collections.abc import Callable
from typing import Any
import unicodedata

from PySide6.QtCore import QEventLoop, QMimeData, QTimer, Qt

MAX_SELECTED_CHARS = 12_000
TRANSLATION_TARGETS = {"fa": "فارسی", "tr": "Türkçe", "en": "English"}


def build_translate_prompt(text: str, target_language: str) -> str:
    language = TRANSLATION_TARGETS.get(target_language)
    if language is None:
        raise ValueError("Unsupported translation language")
    return (
        f"Translate the following text into {language}. Detect its source language automatically. "
        "Return only the translation, preserving tone and meaning.\n\n"
        + text.strip()[:MAX_SELECTED_CHARS]
    )


def build_quick_action_prompt(action: str, text: str) -> str:
    cleaned = text.strip()[:MAX_SELECTED_CHARS]
    if not cleaned:
        raise ValueError("No selected text to process")
    prompts = {
        "polish": "Fix grammar and polish the following text while preserving its meaning and language. Return only the improved text:\n\n",
        "summarize": "Summarize the following text in exactly three concise bullet points. Use the same language as the text:\n\n",
        "explain": "Explain the following text simply, in the same language. Keep the explanation clear and concise:\n\n",
    }
    try:
        instruction = prompts[action]
    except KeyError as exc:
        raise ValueError("Unsupported quick action") from exc
    return instruction + cleaned


def text_direction(text: str) -> Qt.LayoutDirection:
    """Choose direction from the first strong Unicode character."""
    for character in text:
        direction = unicodedata.bidirectional(character)
        if direction in {"R", "AL", "AN"}:
            return Qt.LayoutDirection.RightToLeft
        if direction == "L":
            return Qt.LayoutDirection.LeftToRight
    return Qt.LayoutDirection.LeftToRight


def snapshot_clipboard(clipboard: Any) -> dict[str, bytes]:
    """Snapshot all Qt-exposed clipboard MIME formats for later restoration."""
    mime = clipboard.mimeData()
    if mime is None:
        return {}
    return {str(fmt): bytes(mime.data(fmt)) for fmt in mime.formats()}


def restore_clipboard(clipboard: Any, snapshot: dict[str, bytes]) -> None:
    """Restore MIME data rather than only plain text (HTML, images, URLs, etc.)."""
    mime = QMimeData()
    for mime_type, data in snapshot.items():
        mime.setData(mime_type, data)
    if not snapshot:
        mime.setText("")
    clipboard.setMimeData(mime)


def capture_selected_text_preserving_clipboard(
    clipboard: Any,
    send_copy: Callable[[], None],
    timeout_ms: int = 850,
) -> str:
    """Issue Ctrl+C, await clipboard change without polling, and always restore it."""
    previous = snapshot_clipboard(clipboard)
    sentinel = f"NEXUS_SELECTION_CAPTURE_{uuid.uuid4().hex}"
    loop = QEventLoop()
    timer = QTimer()
    timer.setSingleShot(True)
    selected: list[str] = []

    def on_clipboard_changed() -> None:
        current = str(clipboard.text() or "")
        if current != sentinel:
            selected.append(current)
            loop.quit()

    clipboard.dataChanged.connect(on_clipboard_changed)
    try:
        clipboard.setText(sentinel)
        send_copy()
        timer.timeout.connect(loop.quit)
        timer.start(max(50, min(timeout_ms, 2_000)))
        if str(clipboard.text() or "") == sentinel:
            loop.exec()
        return selected[0].strip()[:MAX_SELECTED_CHARS] if selected else ""
    finally:
        timer.stop()
        try:
            clipboard.dataChanged.disconnect(on_clipboard_changed)
        except (RuntimeError, TypeError):
            pass
        restore_clipboard(clipboard, previous)


def send_copy_shortcut(user32: Any | None = None) -> None:
    """Send Ctrl+C through Win32; injectable user32 keeps tests hardware-free."""
    if user32 is None:
        if os.name != "nt":
            raise OSError("Selected-text capture is available only on Windows")
        user32 = ctypes.windll.user32  # type: ignore[attr-defined]
    keyup = 0x0002
    vk_control, vk_c = 0x11, 0x43
    user32.keybd_event(vk_control, 0, 0, 0)
    try:
        user32.keybd_event(vk_c, 0, 0, 0)
        user32.keybd_event(vk_c, 0, keyup, 0)
    finally:
        user32.keybd_event(vk_control, 0, keyup, 0)
