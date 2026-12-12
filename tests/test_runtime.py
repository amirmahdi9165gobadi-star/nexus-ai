from __future__ import annotations
import asyncio
from nexus.ai.runtime import AsyncRuntime


def test_runtime_reuses_one_background_event_loop() -> None:
    runtime = AsyncRuntime()
    runtime.start()

    async def identify_loop() -> tuple[int, str]:
        await asyncio.sleep(0)
        return id(asyncio.get_running_loop()), asyncio.current_task().get_name()

    try:
        first = runtime.submit(identify_loop()).result(timeout=2)
        second = runtime.submit(identify_loop()).result(timeout=2)
        assert first[0] == second[0]
        assert first[1] != second[1]
    finally:
        runtime.stop()
