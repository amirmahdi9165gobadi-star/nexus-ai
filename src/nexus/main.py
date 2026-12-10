from __future__ import annotations

import sys
import threading

import uvicorn
from PySide6.QtWidgets import QApplication

from nexus.ui.app import NexusMainWindow


def _start_backend(host: str = "127.0.0.1", port: int = 8765) -> None:
    uvicorn.run(
        "nexus.backend.server:app",
        host=host,
        port=port,
        log_level="warning",
    )


def run() -> None:
    backend_thread = threading.Thread(target=_start_backend, daemon=True)
    backend_thread.start()

    qt_app = QApplication(sys.argv)
    window = NexusMainWindow()
    window.show()
    sys.exit(qt_app.exec())


if __name__ == "__main__":
    run()
