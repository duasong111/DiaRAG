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
