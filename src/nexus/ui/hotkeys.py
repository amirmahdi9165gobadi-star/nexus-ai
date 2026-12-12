"""Low-idle Windows RegisterHotKey integration with Qt native event dispatch."""

from __future__ import annotations

import ctypes
import logging
import os
from ctypes import wintypes
from typing import Callable

from PySide6.QtCore import QAbstractNativeEventFilter, QCoreApplication, QObject

from nexus.ui.hotkey_config import parse_hotkey

logger = logging.getLogger("nexus.ui.hotkeys")
WM_HOTKEY = 0x0312
MOD_NOREPEAT = 0x4000


class _NativeHotkeyFilter(QAbstractNativeEventFilter):
    def __init__(self, dispatch: Callable[[int], None]) -> None:
        super().__init__()
        self.dispatch = dispatch

    def nativeEventFilter(self, event_type, message):  # noqa: N802 - Qt API name
        if os.name != "nt":
            return False, 0
        try:
            pointer = int(message)
            msg = ctypes.cast(pointer, ctypes.POINTER(wintypes.MSG)).contents
            if msg.message == WM_HOTKEY:
                self.dispatch(int(msg.wParam))
                return True, 0
        except (TypeError, ValueError, OSError):
            logger.debug("Could not decode native hotkey message")
        return False, 0


class GlobalHotkeyManager(QObject):
    """Registers system hotkeys; no polling thread or idle timer is used."""

    def __init__(self, application: QCoreApplication) -> None:
        super().__init__(application)
        self.application = application
        self._bindings: dict[str, tuple[int, Callable[[], None], str]] = {}
        self._filter = _NativeHotkeyFilter(self._dispatch)
        self._ids: dict[int, str] = {}
        self._user32 = ctypes.windll.user32 if os.name == "nt" else None  # type: ignore[attr-defined]
        if os.name == "nt":
            application.installNativeEventFilter(self._filter)
        else:
            logger.warning("Global hotkeys are supported only on Windows")

    def bind(
        self, name: str, specification: str, callback: Callable[[], None], enabled: bool = True
    ) -> bool:
        self.unbind(name)
        if not enabled:
            logger.info("Global hotkey '%s' is disabled in settings", name)
            return True
        try:
            virtual_key, modifiers = parse_hotkey(specification)
        except ValueError as exc:
            logger.warning("Invalid global hotkey for '%s': %s", name, exc)
            return False
        if self._user32 is None:
            logger.warning("Global hotkey '%s' is not registered on this platform", name)
            return False
        hotkey_id = 0x4E00 + len(self._ids) + 1
        while hotkey_id in self._ids:
            hotkey_id += 1
        if not self._user32.RegisterHotKey(None, hotkey_id, modifiers | MOD_NOREPEAT, virtual_key):
            logger.warning(
                "Global hotkey '%s' (%s) is unavailable or already registered", name, specification
            )
            return False
        self._ids[hotkey_id] = name
        self._bindings[name] = (hotkey_id, callback, specification)
        logger.info("Registered global hotkey '%s' (%s)", name, specification)
        return True

    def unbind(self, name: str) -> None:
        binding = self._bindings.pop(name, None)
        if binding is None:
            return
        hotkey_id = binding[0]
        self._ids.pop(hotkey_id, None)
        if self._user32 is not None and not self._user32.UnregisterHotKey(None, hotkey_id):
            logger.warning("Could not unregister global hotkey '%s'", name)

    def _dispatch(self, hotkey_id: int) -> None:
        name = self._ids.get(hotkey_id)
        binding = self._bindings.get(name) if name else None
        if binding:
            try:
                binding[1]()
            except Exception:
                logger.exception("Global hotkey callback failed for '%s'", name)

    def shutdown(self) -> None:
        for name in tuple(self._bindings):
            self.unbind(name)
        if os.name == "nt":
            self.application.removeNativeEventFilter(self._filter)
