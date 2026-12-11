from pathlib import Path
from nexus.memory.store import MemoryStore


def test_memory_persistence_and_limit(tmp_path: Path) -> None:
    mem_file = tmp_path / "memory.json"
    store = MemoryStore(mem_file, max_history=3)

    store.add_message("user", "سلام")
    store.add_message("assistant", "سلام! چطور کمکت کنم؟")
    store.add_message("user", "ساعت چنده؟")
    store.add_message("assistant", "الان ساعت ۵ است.")

    recent = store.get_recent_messages(limit=10)
    assert len(recent) == 3
    assert recent[0].content == "سلام! چطور کمکت کنم؟"

    reloaded = MemoryStore(mem_file, max_history=3)
    assert len(reloaded.get_recent_messages()) == 3


def test_memory_facts(tmp_path: Path) -> None:
    mem_file = tmp_path / "facts.json"
    store = MemoryStore(mem_file)
    store.set_fact("language", "fa")

    reloaded = MemoryStore(mem_file)
    assert reloaded.get_all_facts() == {"language": "fa"}
