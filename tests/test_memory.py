from __future__ import annotations

from pathlib import Path

from nexus.memory.store import MemoryStore


def test_conversation_history_add_and_get(tmp_path: Path) -> None:
    db_path = tmp_path / "memory.db"
    store = MemoryStore(db_path=str(db_path))

    store.add_message("user", "Hello NEXUS")
    store.add_message("assistant", "Hello! How can I help?")

    history = store.get_history(limit=10)
    assert len(history) == 2
    assert history[0]["role"] == "user"
    assert history[0]["content"] == "Hello NEXUS"
    assert history[1]["role"] == "assistant"
    assert history[1]["content"] == "Hello! How can I help?"


def test_configurable_memory_set_and_get_all(tmp_path: Path) -> None:
    db_path = tmp_path / "memory.db"
    store = MemoryStore(db_path=str(db_path))

    store.set_memory("user_name", "Amir")
    store.set_memory("preferred_language", "fa")

    all_mem = store.get_all_memory()
    assert all_mem["user_name"] == "Amir"
    assert all_mem["preferred_language"] == "fa"
