from __future__ import annotations
import json
from pathlib import Path
from nexus.memory.store import MemoryStore


def test_memory_persistence_and_context_limit(tmp_path: Path) -> None:
    db = tmp_path / "nexus.db"
    store = MemoryStore(db, max_history=3)
    assert store._conn.execute("PRAGMA journal_mode").fetchone()[0].lower() == "wal"
    store.add_message("user", "سلام")
    store.add_message("assistant", "سلام! چطور کمکت کنم؟")
    store.add_message("user", "ساعت چنده؟")
    store.add_message("assistant", "الان ساعت ۵ است.")
    assert [m.content for m in store.get_recent_messages(10)] == [
        "سلام! چطور کمکت کنم؟",
        "ساعت چنده؟",
        "الان ساعت ۵ است.",
    ]
    store.close()
    reloaded = MemoryStore(db, max_history=3)
    assert len(reloaded.get_recent_messages()) == 3
    reloaded.close()


def test_multi_session_crud_search_and_title(tmp_path: Path) -> None:
    store = MemoryStore(tmp_path / "nexus.db")
    one = store.active_session_id
    store.add_message("user", "Plan a trip to Dallas")
    assert store.list_sessions()[0].title == "Plan a trip to Dallas"
    two = store.create_session("Work notes")
    store.add_message("user", "Confidential project note", session_id=two.id)
    store.switch_session(two.id)
    assert store.active_session_id == two.id
    assert store.get_recent_messages()[0].content == "Confidential project note"
    assert {s.id for s in store.search_sessions("Dallas")} == {one}
    assert store.rename_session(two.id, "Renamed")
    assert store.delete_session(two.id)
    assert not store.delete_session(two.id)
    assert len(store.list_sessions()) == 1
    store.close()


def test_facts_crud_and_category(tmp_path: Path) -> None:
    store = MemoryStore(tmp_path / "nexus.db")
    store.set_fact("language", "Persian", "preference")
    record = store.get_fact_records()[0]
    assert (record.key, record.value, record.category, record.updated_at) == (
        "language",
        "Persian",
        "preference",
        record.updated_at,
    )
    store.set_fact("language", "Turkish", "preference")
    assert store.get_all_facts() == {"language": "Turkish"}
    assert store.delete_fact("language") is True
    assert store.delete_fact("language") is False
    store.close()


def test_legacy_json_migration_is_safe_and_idempotent(tmp_path: Path) -> None:
    legacy = tmp_path / "memory.json"
    legacy.write_text(
        json.dumps(
            {
                "messages": [
                    {"role": "user", "content": "hello"},
                    {"role": "assistant", "content": "hi"},
                ],
                "facts": {"city": "Dallas"},
            }
        ),
        encoding="utf-8",
    )
    store = MemoryStore(legacy)
    assert store.file_path.name == "nexus.db"
    assert [m.content for m in store.get_messages()] == ["hello", "hi"]
    assert store.get_all_facts() == {"city": "Dallas"}
    assert legacy.with_suffix(".json.migrated").exists()
    store.close()
    again = MemoryStore(legacy)
    assert len(again.get_messages()) == 2
    again.close()
