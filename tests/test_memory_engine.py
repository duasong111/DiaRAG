from __future__ import annotations

import sqlite3
import time

from conftest import new_format_conversation, write_export_zip
from fastapi.testclient import TestClient

from diarag.api.main import create_app
from diarag.db import Database
from diarag.ingest.importer import Importer
from diarag.memory import MemoryStore
from diarag.memory_engine import MemoryEngine, extract_candidates


def _status(db, memory_id: str) -> dict:
    with db.connect() as conn:
        row = conn.execute(
            "SELECT status, superseded_by FROM memories WHERE id = ?", (memory_id,)
        ).fetchone()
    return dict(row)


class _JsonLLM:
    configured = True

    def chat(self, messages, **kwargs):  # noqa: ANN001, ARG002
        return {
            "content": (
                "```json\n"
                '[{"message_index": 1, "content": "用户偏好使用 PostgreSQL", '
                '"kind": "preference", "importance": 0.8, "subject": "数据库", '
                '"value": "PostgreSQL"}]\n'
                "```"
            )
        }


class _BrokenLLM:
    configured = True

    def chat(self, messages, **kwargs):  # noqa: ANN001, ARG002
        raise RuntimeError("boom")


def test_llm_extraction_uses_json_response(settings, db, embedder):
    conversation = new_format_conversation(
        "conv-llm", "LLM 提取", [("最近在折腾一些东西。", "好。")]
    )
    path = write_export_zip(settings.data_dir / "llm.zip", [conversation])
    Importer(db, embedder).import_path(path)

    engine = MemoryEngine(db, embedder, llm=_JsonLLM())
    stats = engine.extract(source="imported", use_llm=True)

    assert stats["llm_used"] is True
    assert stats["added"] == 1
    assert engine.memory.list_memories()[0]["content"] == "用户偏好使用 PostgreSQL"


def test_llm_failure_falls_back_to_rules(settings, db, embedder):
    conversation = new_format_conversation(
        "conv-fallback", "回退", [("我平时用 Vim 写代码。", "好。")]
    )
    path = write_export_zip(settings.data_dir / "fallback.zip", [conversation])
    Importer(db, embedder).import_path(path)

    engine = MemoryEngine(db, embedder, llm=_BrokenLLM())
    stats = engine.extract(source="imported", use_llm=True)

    assert stats["llm_used"] is False
    assert stats["added"] == 1
    assert "Vim" in engine.memory.list_memories()[0]["content"]


def test_old_memories_table_gets_new_columns(tmp_path):
    path = tmp_path / "old.db"
    conn = sqlite3.connect(path)
    conn.execute(
        "CREATE TABLE memories ("
        "id TEXT PRIMARY KEY, user_id TEXT NOT NULL DEFAULT 'local', "
        "scope TEXT NOT NULL DEFAULT 'long_term', kind TEXT NOT NULL DEFAULT 'note', "
        "content TEXT NOT NULL, content_hash TEXT, embedding BLOB, embedding_dim INTEGER, "
        "embedding_model TEXT, importance REAL NOT NULL DEFAULT 0.5, "
        "strength REAL NOT NULL DEFAULT 1.0, access_count INTEGER NOT NULL DEFAULT 0, "
        "last_accessed_at TEXT, created_at TEXT NOT NULL, expires_at TEXT, "
        "source_ref TEXT, session_id TEXT, status TEXT NOT NULL DEFAULT 'active')"
    )
    conn.commit()
    conn.close()

    db = Database(path)
    with db.connect() as conn:
        columns = {row["name"] for row in conn.execute("PRAGMA table_info(memories)")}
    assert {
        "subject",
        "value",
        "confidence",
        "superseded_by",
        "merged_from",
        "updated_at",
    } <= columns


def test_extract_candidates_ignores_questions_and_requests():
    assert extract_candidates("FastAPI 怎么部署？") == []
    assert extract_candidates("帮我写一个上传组件") == []

    candidates = extract_candidates("我平时用 Windows + VSCode 写 Python。")
    assert candidates
    assert candidates[0].kind == "preference"
    assert "Windows" in candidates[0].content


def test_extract_candidates_classifies_decisions():
    candidates = extract_candidates("我们决定以后统一用 PostgreSQL 做数据库。")
    assert candidates
    assert candidates[0].kind in {"decision", "note"}
    assert "PostgreSQL" in candidates[0].content


def test_extract_candidates_parses_subject_and_value():
    candidates = extract_candidates("数据库用 PostgreSQL，我们决定以后都这样。")
    assert candidates
    assert candidates[0].kind == "decision"
    assert candidates[0].subject == "数据库"
    assert candidates[0].value == "PostgreSQL"


def test_add_long_term_conflict_supersedes_old_value(db, embedder):
    memory = MemoryStore(db, embedder)
    old_id, _ = memory.add_long_term(
        "数据库用 PostgreSQL", kind="fact", subject="数据库", value="PostgreSQL"
    )
    new_id, created = memory.add_long_term(
        "数据库改成 MySQL", kind="decision", subject="数据库", value="MySQL"
    )

    assert created is True
    old = _status(db, old_id)
    assert old["status"] == "superseded"
    assert old["superseded_by"] == new_id
    assert _status(db, new_id)["status"] == "active"


def test_deduplicate_marks_near_duplicates(db, embedder):
    memory = MemoryStore(db, embedder)
    first, _ = memory.add_long_term("用户偏好使用 uvicorn 部署 FastAPI")
    second, _ = memory.add_long_term("用户偏好使用 uvicorn 部署 FastAPI。")

    engine = MemoryEngine(db, embedder, memory)
    result = engine.deduplicate()

    assert result["merged"] == 1
    statuses = {_status(db, first)["status"], _status(db, second)["status"]}
    assert statuses == {"active", "duplicate"}


def test_consolidate_merges_related_memories(db, embedder):
    memory = MemoryStore(db, embedder)
    first, _ = memory.add_long_term("部署 FastAPI 用 uvicorn，端口 8000")
    second, _ = memory.add_long_term("部署 FastAPI 用 uvicorn，端口 8080")

    engine = MemoryEngine(db, embedder, memory)
    result = engine.consolidate()

    assert result["merged"] == 1
    survivor = first if _status(db, first)["status"] == "active" else second
    with db.connect() as conn:
        row = conn.execute(
            "SELECT content, merged_from FROM memories WHERE id = ?", (survivor,)
        ).fetchone()
    assert "8000" in row["content"] and "8080" in row["content"]
    assert row["merged_from"]


def test_engine_extracts_from_imported_messages(settings, db, embedder):
    conversation = new_format_conversation(
        "conv-memory",
        "记忆测试",
        [("我平时用 Windows + VSCode 写 Python，数据库用的是 SQLite。", "好的。")],
    )
    path = write_export_zip(settings.data_dir / "memory.zip", [conversation])
    Importer(db, embedder).import_path(path)

    engine = MemoryEngine(db, embedder)
    stats = engine.extract(source="imported")

    assert stats["added"] == 1
    memories = engine.memory.list_memories()
    assert any("Windows" in item["content"] for item in memories)

    # 已处理的消息不会被重复扫描
    assert engine.extract(source="imported")["messages_scanned"] == 0
    rescanned = engine.extract(source="imported", reprocess=True)
    assert rescanned["messages_scanned"] == 1
    assert rescanned["added"] == 0


def test_memory_engine_api(settings):
    app = create_app(settings)
    with TestClient(app) as client:
        session = client.post("/api/sessions", json={"client": "test"}).json()["session_id"]
        client.post(
            f"/api/sessions/{session}/turns",
            json={"role": "user", "content": "我决定以后统一用 PostgreSQL 做数据库。"},
        )

        response = client.post(
            "/api/memories/engine/run",
            json={"source": "session", "session_id": session, "actions": ["extract"]},
        )
        assert response.status_code == 200, response.text
        payload = response.json()
        assert payload["extract"]["added"] == 1
        assert payload["active"] >= 1

        listed = client.get("/api/memories").json()
        assert any("PostgreSQL" in item["content"] for item in listed["memories"])

        again = client.post(
            "/api/memories/engine/run",
            json={"source": "session", "session_id": session, "actions": ["extract"]},
        ).json()
        assert again["extract"]["messages_scanned"] == 0


def test_memory_engine_api_validates_source(settings):
    app = create_app(settings)
    with TestClient(app) as client:
        response = client.post("/api/memories/engine/run", json={"source": "session"})
        assert response.status_code == 400


def test_import_auto_extracts_memories(settings):
    app = create_app(settings)
    conversation = new_format_conversation(
        "conv-auto",
        "自动记忆",
        [("我平时用 Windows + VSCode 写 Python。", "了解。")],
    )
    zip_path = write_export_zip(settings.data_dir / "auto.zip", [conversation])

    with TestClient(app) as client:
        response = client.post(
            "/api/import",
            files={"file": ("auto.zip", zip_path.read_bytes(), "application/zip")},
            data={"source": "chatgpt"},
        )
        assert response.status_code == 200
        job_id = response.json()["job_id"]

        deadline = time.time() + 10
        job: dict = {}
        while time.time() < deadline:
            job = client.get(f"/api/imports/{job_id}").json()
            if job.get("status") in ("success", "failed"):
                break
            time.sleep(0.05)

        assert job["status"] == "success", job
        assert job["report"]["memories_added"] >= 1
        memories = client.get("/api/memories").json()["memories"]
        assert any("Windows" in item["content"] for item in memories)
