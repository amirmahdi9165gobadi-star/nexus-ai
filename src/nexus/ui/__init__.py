"""Lazy exports for the PySide6 desktop UI."""

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from nexus.ui.app import NexusMainWindow, PermissionBridge
    from nexus.ui.dialogs import ApiKeyDialog, PermissionConfirmDialog

__all__ = [
    "NexusMainWindow",
    "PermissionBridge",
    "ApiKeyDialog",
    "PermissionConfirmDialog",
]


def __getattr__(name: str) -> Any:
    modules = {
        "NexusMainWindow": "nexus.ui.app",
        "PermissionBridge": "nexus.ui.app",
        "ApiKeyDialog": "nexus.ui.dialogs",
        "PermissionConfirmDialog": "nexus.ui.dialogs",
    }
    module_name = modules.get(name)
    if module_name is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    return getattr(import_module(module_name), name)
