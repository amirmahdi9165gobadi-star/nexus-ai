from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from nexus.memory.store import MemoryStore


def test_memory_store_serializes_concurrent_reads_and_writes(tmp_path: Path) -> None:
    store = MemoryStore(tmp_path / "nexus.db", max_history=200)
    session_id = store.active_session_id

    def exercise(worker_id: int) -> None:
        for index in range(15):
            key = f"worker-{worker_id}-fact-{index}"
            store.add_message("user", f"message {worker_id}:{index}", session_id=session_id)
            store.set_fact(key, str(index), "concurrency-test")
            store.get_recent_messages(limit=5, session_id=session_id)
            store.get_fact_records(key)

    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(exercise, range(8)))

    assert len(store.get_messages(session_id)) == 120
    assert len(store.get_fact_records()) == 120
    store.close()
