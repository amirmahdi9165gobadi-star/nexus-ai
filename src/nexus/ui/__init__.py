"""PySide6 desktop UI package for NEXUS AI."""

from nexus.ui.app import NexusMainWindow
from nexus.ui.dialogs import ApiKeyDialog, ToolConfirmDialog

__all__ = [
    "ApiKeyDialog",
    "NexusMainWindow",
    "ToolConfirmDialog",
]
