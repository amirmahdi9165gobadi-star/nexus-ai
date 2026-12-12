"""One persistent asyncio loop shared by desktop and local API work."""

from __future__ import annotations
import asyncio
import concurrent.futures
import threading
from collections.abc import Coroutine
from typing import Any


class AsyncRuntime:
    def __init__(self) -> None:
        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None
        self._ready = threading.Event()

    @property
    def is_running(self) -> bool:
        return bool(self._loop and self._thread and self._thread.is_alive())

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._ready.clear()
        self._thread = threading.Thread(target=self._run, name="NexusAsyncRuntime", daemon=False)
        self._thread.start()
        if not self._ready.wait(timeout=10):
            raise RuntimeError("Async runtime did not start within 10 seconds")

    def _run(self) -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        self._loop = loop
        self._ready.set()
        loop.run_forever()
        pending = asyncio.all_tasks(loop)
        for task in pending:
            task.cancel()
        if pending:
            loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
        loop.run_until_complete(loop.shutdown_asyncgens())
        try:
            loop.run_until_complete(
                loop.shutdown_default_executor(timeout=10.0)  # type: ignore[call-arg]
            )
        except TypeError:  # Python 3.11 test environments do not expose the timeout parameter.
            loop.run_until_complete(loop.shutdown_default_executor())
        loop.close()

    def submit(self, coro: Coroutine[Any, Any, Any]) -> concurrent.futures.Future[Any]:
        if not self._loop or not self._thread or not self._thread.is_alive():
            coro.close()
            raise RuntimeError("Async runtime is not running")
        return asyncio.run_coroutine_threadsafe(coro, self._loop)

    def stop(self, timeout: float = 10.0) -> None:
        if not self._loop or not self._thread:
            return
        self._loop.call_soon_threadsafe(self._loop.stop)
        if self._thread is not threading.current_thread():
            self._thread.join(timeout)
        if self._thread.is_alive():
            raise TimeoutError("Async runtime did not stop cleanly")
        self._loop = None
        self._thread = None
