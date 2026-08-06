import os
import tempfile
from pathlib import Path

from astrbot.core.agent.layered_memory import (
    LayeredMemoryStore,
    MemoryStatus,
    MemoryType,
)


def test_add_and_query_memory():
    db = Path(tempfile.gettempdir()) / f"test_lm_add_{os.getpid()}.db"
    store = LayeredMemoryStore(database_path=db)
    entry = store.add(
        subject_id="user-a", scope="group-1",
        memory_type=MemoryType.SEMANTIC,
        content="Alice prefers short replies.",
        confidence=0.7,
    )
    assert entry.memory_id
    assert entry.status == MemoryStatus.ACTIVE
    results = store.query(scope="group-1")
    assert len(results) >= 1


def test_confirm_increases_confidence():
    db = Path(tempfile.gettempdir()) / f"test_lm_conf_{os.getpid()}.db"
    store = LayeredMemoryStore(database_path=db)
    entry = store.add(
        subject_id="user-a", scope="group-1",
        memory_type=MemoryType.SEMANTIC,
        content="User likes cats.", confidence=0.5,
    )
    confirmed = store.confirm(entry.memory_id)
    assert confirmed is not None
    assert confirmed.confidence > 0.5


def test_scope_isolation():
    db = Path(tempfile.gettempdir()) / f"test_lm_scope_{os.getpid()}.db"
    store = LayeredMemoryStore(database_path=db)
    store.add(subject_id="u1", scope="group-a", memory_type=MemoryType.EPISODIC, content="secret")
    results = store.query(scope="group-b")
    assert len(results) == 0


def test_delete_and_query():
    db = Path(tempfile.gettempdir()) / f"test_lm_del_{os.getpid()}.db"
    store = LayeredMemoryStore(database_path=db)
    entry = store.add(subject_id="u1", scope="g1", memory_type=MemoryType.EPISODIC, content="temp")
    store.delete(entry.memory_id)
    results = store.query(scope="g1")
    assert all(r.memory_id != entry.memory_id for r in results)


def test_type_filter():
    db = Path(tempfile.gettempdir()) / f"test_lm_type_{os.getpid()}.db"
    store = LayeredMemoryStore(database_path=db)
    store.add(subject_id="u1", scope="g1", memory_type=MemoryType.EPISODIC, content="episodic")
    store.add(subject_id="u1", scope="g1", memory_type=MemoryType.PERSON_PROFILE, content="profile")
    episodes = store.query(scope="g1", memory_type=MemoryType.EPISODIC)
    profiles = store.query(scope="g1", memory_type=MemoryType.PERSON_PROFILE)
    assert len(episodes) >= 1
    assert len(profiles) >= 1
    assert episodes[0].content == "episodic"


def test_ttl_expiry():
    db = Path(tempfile.gettempdir()) / f"test_lm_ttl_{os.getpid()}.db"
    store = LayeredMemoryStore(database_path=db)
    entry = store.add(
        subject_id="u1", scope="g1", memory_type=MemoryType.EPISODIC,
        content="temporary", ttl_seconds=0.01,
    )
    import time
    time.sleep(0.05)
    count = store.expire_stale()
    assert count >= 1
    results = store.query(scope="g1")
    assert all(r.memory_id != entry.memory_id for r in results)


def test_duplicate_add_confirms():
    db = Path(tempfile.gettempdir()) / f"test_lm_dup_{os.getpid()}.db"
    store = LayeredMemoryStore(database_path=db)
    e1 = store.add(subject_id="u1", scope="g1", memory_type=MemoryType.SEMANTIC, content="same")
    e2 = store.add(subject_id="u1", scope="g1", memory_type=MemoryType.SEMANTIC, content="same")
    assert e2.confidence >= e1.confidence
