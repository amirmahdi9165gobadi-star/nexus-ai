"""Bridge an asyncio coroutine running on the shared runtime back to Qt signals."""

from __future__ import annotations

import concurrent.futures
import logging
from typing import Any, Callable, Coroutine

from PySide6.QtCore import QObject, Signal

from nexus.ai.runtime import AsyncRuntime

logger = logging.getLogger("nexus.ui.stream_runner")


class AsyncStreamRunner(QObject):
    delta = Signal(str)
    succeeded = Signal(object)
    failed = Signal(str)
    finished = Signal()

    def __init__(self, runtime: AsyncRuntime, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.runtime = runtime
        self._future: concurrent.futures.Future[Any] | None = None

    def start(
        self,
        coroutine_factory: Callable[..., Coroutine[Any, Any, Any]],
        *args: Any,
        **kwargs: Any,
    ) -> None:
        if self._future is not None and not self._future.done():
            return

        def report_delta(text: str) -> None:
            self.delta.emit(text)

        kwargs["on_text"] = report_delta
        try:
            self._future = self.runtime.submit(coroutine_factory(*args, **kwargs))
        except Exception as exc:
            self.failed.emit(str(exc))
            self.finished.emit()
            return
        self._future.add_done_callback(self._completed)

    def _completed(self, future: concurrent.futures.Future[Any]) -> None:
        try:
            self.succeeded.emit(future.result())
        except concurrent.futures.CancelledError:
            self.failed.emit("Request cancelled.")
        except Exception as exc:
            logger.warning("Quick UI request failed (%s)", type(exc).__name__)
            self.failed.emit(str(exc))
        finally:
            self.finished.emit()

    def cancel(self) -> None:
        if self._future is not None:
            self._future.cancel()
