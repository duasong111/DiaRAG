from __future__ import annotations

import pytest

from diarag.mcp_server import DiaRAGTools


def test_import_search_and_lookup(settings, sample_zip):
    tools = DiaRAGTools(settings)

    report = tools.import_history(str(sample_zip))
    assert report["report"]["conversations_imported"] == 2

    search = tools.search_history("uvicorn", limit=3)
    assert search["count"] > 0
    assert any("uvicorn" in hit["text"] for hit in search["hits"])

    conversation = tools.get_conversation(search["hits"][0]["conversation_id"])
    assert conversation["qa_count"] >= 1
    assert conversation["qa_pairs"]

    built = tools.cache.build_from_qa_pairs()
    assert built["inserted"] == 3

    hit = tools.lookup_answer("FastAPI 怎么部署？")
    assert hit["decision"] == "hit"
    assert "uvicorn" in hit["answer"]
    assert hit["as_of"]

    stats = tools.stats()
    assert stats["counts"]["conversations"] == 2
    assert stats["cache"]["total"] == 3


def test_recall_falls_back_to_search_on_miss(settings, sample_zip):
    tools = DiaRAGTools(settings)
    tools.import_history(str(sample_zip))

    result = tools.recall("uvicorn")
    assert result["decision"] == "miss"
    assert result["hits"]
    assert any("uvicorn" in hit["text"] for hit in result["hits"])
    assert "answer" not in result
    assert "知识库未命中" in result["instruction"]


def test_recall_hit_returns_answer_without_second_call(settings, sample_zip):
    tools = DiaRAGTools(settings)
    tools.import_history(str(sample_zip))
    tools.cache.build_from_qa_pairs()

    result = tools.recall("FastAPI 怎么部署？")
    assert result["decision"] == "hit"
    assert "uvicorn" in result["answer"]
    assert result["as_of"]
    assert result["matched_question"]
    assert "原样返回" in result["instruction"]
    assert all(set(source) == {"title", "as_of"} for source in result["sources"])
    assert "hits" not in result


def test_recall_on_empty_knowledge_base(settings):
    tools = DiaRAGTools(settings)

    result = tools.recall("完全不存在的冷门问题 xyz")
    assert result["decision"] == "miss"
    assert result["hits"] == []
    assert result["instruction"]


def test_save_qa_persists_to_knowledge_base_and_cache(settings):
    tools = DiaRAGTools(settings)

    saved = tools.save_qa(
        "怎么用 uvicorn 启动服务？",
        "使用 uvicorn main:app --host 0.0.0.0 --port 8000 启动。",
    )
    assert saved["session_id"]
    assert saved["conversation_id"]
    assert saved["chunks"] >= 1
    assert saved["cache_stored"] is True

    search = tools.search_history("uvicorn 启动", limit=5)
    assert any("uvicorn" in hit["text"] for hit in search["hits"])

    lookup = tools.lookup_answer("怎么用 uvicorn 启动服务？")
    assert lookup["decision"] == "hit"
    assert lookup["status"] == "candidate"
    assert "uvicorn" in lookup["answer"]

    sessions = tools.list_sessions()
    assert sessions["count"] == 1
    session = tools.get_session(saved["session_id"])
    assert session["count"] == 2
    assert [turn["role"] for turn in session["turns"]] == ["user", "assistant"]

    feedback = tools.feedback(saved["cache_id"], True)
    assert feedback["status"] == "active"


def test_memory_crud_and_search(settings):
    tools = DiaRAGTools(settings)

    saved = tools.save_memory(
        "部署 FastAPI 用 uvicorn，端口 8000",
        kind="fact",
        importance=0.8,
        subject="部署",
        value="uvicorn",
    )
    assert saved["created"] is True
    memory_id = saved["memory_id"]
    assert saved["memory"]["subject"] == "部署"

    recalled = tools.recall_memory("FastAPI 怎么部署", limit=5)
    assert recalled["count"] >= 1
    assert any("uvicorn" in hit["content"] for hit in recalled["hits"])

    second = tools.save_memory("部署 FastAPI 也可以先用 uvicorn 调试")
    related = tools.get_related_memories(memory_id, limit=5)
    assert related["count"] == 1
    assert related["related"][0]["id"] == second["memory_id"]

    updated = tools.update_memory(memory_id, content="部署 FastAPI 用 gunicorn，端口 8000")
    assert updated["memory"]["content"].startswith("部署 FastAPI 用 gunicorn")
    assert updated["memory"]["updated_at"]

    timeline = tools.search_timeline(query="gunicorn")
    assert timeline["count"] == 1
    assert timeline["memories"][0]["id"] == memory_id
    assert tools.search_timeline(since="2999-01-01")["count"] == 0

    deleted = tools.delete_memory(memory_id)
    assert deleted["deleted"] is True
    assert tools.memory.get_memory(memory_id)["status"] == "deleted"
    assert tools.search_timeline(query="gunicorn")["count"] == 0

    hard = tools.save_memory("临时记忆")
    assert tools.delete_memory(hard["memory_id"], hard=True)["hard"] is True
    assert tools.memory.get_memory(hard["memory_id"]) is None


def test_memory_feedback(settings):
    tools = DiaRAGTools(settings)

    first = tools.save_memory("数据库用 PostgreSQL", subject="数据库", value="PostgreSQL")
    reinforced = tools.memory_feedback(first["memory_id"], helpful=True)
    assert reinforced["helpful"] is True
    assert reinforced["status"] == "active"

    rejected = tools.save_memory("这条记忆不准确")
    result = tools.memory_feedback(rejected["memory_id"], helpful=False)
    assert result["status"] == "rejected"

    corrected = tools.save_memory("数据库是 MySQL")
    feedback = tools.memory_feedback(
        corrected["memory_id"],
        correction="数据库是 MySQL 8.0",
    )
    assert feedback["superseded"] == corrected["memory_id"]
    assert "MySQL 8.0" in feedback["memory"]["content"]
    old = tools.memory.get_memory(corrected["memory_id"])
    assert old["status"] == "superseded"
    assert old["superseded_by"] == feedback["memory_id"]

    with pytest.raises(ValueError):
        tools.memory_feedback("does-not-exist", helpful=True)
    with pytest.raises(ValueError):
        tools.update_memory("does-not-exist", content="x")
    with pytest.raises(ValueError):
        tools.delete_memory("does-not-exist")
    with pytest.raises(ValueError):
        tools.save_memory("   ")


def test_save_turn_and_validation(settings):
    tools = DiaRAGTools(settings)

    first = tools.save_turn("user", "你好，这是第一轮。")
    assert first["session_created"] is True
    session_id = first["session_id"]

    second = tools.save_turn("assistant", "收到。", session_id=session_id)
    assert second["session_id"] == session_id
    assert tools.get_session(session_id)["count"] == 2

    with pytest.raises(ValueError):
        tools.save_turn("system", "x")
    with pytest.raises(ValueError):
        tools.save_turn("user", "   ")
    with pytest.raises(ValueError):
        tools.feedback("does-not-exist", True)
    with pytest.raises(ValueError):
        tools.import_history("no-such-file.zip")
    with pytest.raises(ValueError):
        tools.get_conversation("does-not-exist")
