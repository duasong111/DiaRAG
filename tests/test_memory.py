from __future__ import annotations

from datetime import datetime, timedelta, timezone

from diarag.memory import MemoryStore


def test_short_term_memory_roundtrip(db, embedder):
    store = MemoryStore(db, embedder)
    session_id = store.create_session(client="test")

    store.append_turn(session_id, "user", "FastAPI 怎么部署？")
    store.append_turn(session_id, "assistant", "用 uvicorn 启动。")

    turns = store.get_short_term(session_id)
    assert [turn["role"] for turn in turns] == ["user", "assistant"]


def test_consolidate_dedupes_and_recalls(db, embedder):
    store = MemoryStore(db, embedder)
    session_id = store.create_session()
    store.append_turn(session_id, "user", "FastAPI 怎么部署？")
    store.append_turn(session_id, "assistant", "用 uvicorn 启动 FastAPI 应用。")

    first = store.consolidate_session(session_id)
    second = store.consolidate_session(session_id)
    assert first["added"] == 1
    assert second["added"] == 0

    hits = store.recall("FastAPI 部署", top_k=3)
    assert hits
    assert "uvicorn" in hits[0].content


def test_reinforce_increases_strength(db, embedder):
    store = MemoryStore(db, embedder)
    memory_id, created = store.add_long_term("部署 FastAPI 用 uvicorn", importance=0.5)
    assert created

    before = _strength(db, memory_id)
    assert store.reinforce(memory_id)
    after = _strength(db, memory_id)
    assert after > before


def test_decay_archives_stale_untouched_memory(db, embedder):
    store = MemoryStore(db, embedder)
    memory_id, _ = store.add_long_term("过时的临时笔记", importance=0.2)

    old = (datetime.now(timezone.utc) - timedelta(days=200)).isoformat()
    with db.connect() as conn:
        conn.execute(
            "UPDATE memories SET last_accessed_at = ?, created_at = ?, "
            "access_count = 0, importance = 0.2 WHERE id = ?",
            (old, old, memory_id),
        )

    result = store.decay(stale_days=90)
    assert result["archived"] == 1

    with db.connect() as conn:
        row = conn.execute(
            "SELECT status FROM memories WHERE id = ?", (memory_id,)
        ).fetchone()
    assert row["status"] == "archived"


def test_prune_short_term_removes_expired_turns(db, embedder):
    store = MemoryStore(db, embedder)
    session_id = store.create_session()
    store.append_turn(session_id, "user", "临时问题")

    old = (datetime.now(timezone.utc) - timedelta(days=3)).isoformat()
    with db.connect() as conn:
        conn.execute("UPDATE session_turns SET created_at = ? WHERE session_id = ?", (old, session_id))
        conn.execute("UPDATE sessions SET last_active_at = ? WHERE id = ?", (old, session_id))

    result = store.prune_short_term()
    assert result["turns"] == 1
    assert store.get_short_term(session_id) == []


def _strength(db, memory_id: str) -> float:
    with db.connect() as conn:
        row = conn.execute(
            "SELECT strength FROM memories WHERE id = ?", (memory_id,)
        ).fetchone()
    return float(row["strength"])
