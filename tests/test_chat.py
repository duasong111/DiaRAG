from __future__ import annotations

import numpy as np

from diarag.cache import AnswerCache
from diarag.chat import RAGChat
from diarag.embedder import Embedder
from diarag.ingest.importer import Importer
from diarag.memory import MemoryStore
from diarag.retrieve import Retriever


class FixedEmbedder(Embedder):
    name = "fixed"
    dim = 2

    def __init__(self, vector) -> None:
        self._vector = np.asarray(vector, dtype=np.float32)

    def embed(self, texts):
        return [self._vector.copy() for _ in texts]


def _chat(db, embedder, fake_llm) -> RAGChat:
    return RAGChat(Retriever(db, embedder), MemoryStore(db, embedder), fake_llm)


def test_chat_uses_knowledge_base_and_saves_turns(db, embedder, sample_zip, fake_llm):
    Importer(db, embedder).import_path(sample_zip)
    chat = _chat(db, embedder, fake_llm)

    result = chat.answer("FastAPI 怎么部署？")

    assert "uvicorn" in result["answer"]
    assert result["sources"]
    assert any("uvicorn" in source["snippet"] for source in result["sources"])
    assert result["session_id"]

    # 检索到的资料确实进了 prompt
    user_message = fake_llm.last_messages[-1]["content"]
    assert "【参考资料】" in user_message
    assert "uvicorn" in user_message

    turns = chat.memory.get_short_term(result["session_id"])
    assert [turn["role"] for turn in turns] == ["user", "assistant"]


def test_chat_follow_up_reuses_session(db, embedder, sample_zip, fake_llm):
    Importer(db, embedder).import_path(sample_zip)
    chat = _chat(db, embedder, fake_llm)

    first = chat.answer("FastAPI 怎么部署？")
    second = chat.answer("那数据库呢？", session_id=first["session_id"])

    assert second["session_id"] == first["session_id"]
    turns = chat.memory.get_short_term(first["session_id"])
    assert len(turns) == 4
    # 历史轮次作为 messages 传给模型
    roles = [message["role"] for message in fake_llm.last_messages]
    assert roles.count("assistant") >= 1


def test_chat_with_empty_knowledge_base(db, embedder, fake_llm):
    chat = _chat(db, embedder, fake_llm)
    result = chat.answer("完全没有记录的问题")

    assert result["sources"] == []
    assert result["memories"] == []
    assert "没有检索到相关内容" in fake_llm.last_messages[-1]["content"]


def test_chat_uses_long_term_memory(db, embedder, fake_llm):
    memory = MemoryStore(db, embedder)
    memory.add_long_term("用户偏好使用 uvicorn 部署 FastAPI", importance=0.9)
    chat = RAGChat(Retriever(db, embedder), memory, fake_llm)

    result = chat.answer("FastAPI 部署方式")

    assert result["memories"]
    assert "uvicorn" in result["memories"][0]["content"]
    assert "[M1]" in fake_llm.last_messages[-1]["content"]


def test_cache_hit_skips_llm(db, embedder, sample_zip, fake_llm):
    Importer(db, embedder).import_path(sample_zip)
    cache = AnswerCache(db, embedder)
    built = cache.build_from_qa_pairs()
    assert built["inserted"] == 3

    chat = RAGChat(
        Retriever(db, embedder), MemoryStore(db, embedder), fake_llm, cache=cache
    )
    result = chat.answer("FastAPI 怎么部署？")

    assert result["cached"] is True
    assert result["model"] == "cache"
    assert result["sources"]
    assert fake_llm.calls == 0
    # 缓存命中也要写入短期记忆
    turns = chat.memory.get_short_term(result["session_id"])
    assert [turn["role"] for turn in turns] == ["user", "assistant"]


def test_cache_miss_calls_llm_then_repeat_hits(db, embedder, sample_zip, fake_llm):
    Importer(db, embedder).import_path(sample_zip)
    cache = AnswerCache(db, embedder)
    cache.build_from_qa_pairs()

    chat = RAGChat(
        Retriever(db, embedder), MemoryStore(db, embedder), fake_llm, cache=cache
    )
    first = chat.answer("量子纠缠的物理原理是什么？")
    assert first["cached"] is False
    assert fake_llm.calls == 1
    assert first["cache_id"]

    second = chat.answer("量子纠缠的物理原理是什么？")
    assert second["cached"] is True
    assert fake_llm.calls == 1


def test_cache_can_be_disabled_per_request(db, embedder, sample_zip, fake_llm):
    Importer(db, embedder).import_path(sample_zip)
    cache = AnswerCache(db, embedder)
    cache.build_from_qa_pairs()

    chat = RAGChat(
        Retriever(db, embedder), MemoryStore(db, embedder), fake_llm, cache=cache
    )
    result = chat.answer("FastAPI 怎么部署？", use_cache=False)

    assert result["cached"] is False
    assert fake_llm.calls == 1


def test_similar_history_returns_old_answer_with_time(db, embedder, fake_llm):
    cache = AnswerCache(db, FixedEmbedder([0.8, 0.6]))
    cache_id = cache.store(
        "FastAPI 怎么部署？",
        "使用 uvicorn 启动 FastAPI 应用，例如 uvicorn main:app。",
        sources=[
            {
                "title": "历史会话",
                "snippet": "uvicorn main:app",
                "as_of": "2025-03-08T10:00:00+00:00",
            }
        ],
        as_of="2025-03-08T10:00:00+00:00",
        question_vector=np.asarray([1.0, 0.0], dtype=np.float32),
    )
    assert cache_id
    cache.feedback(cache_id, helpful=True)  # candidate → active

    chat = RAGChat(
        Retriever(db, embedder), MemoryStore(db, embedder), fake_llm, cache=cache
    )
    result = chat.answer("接口服务怎么上线")

    assert result["cached"] is True
    assert result["model"] == "cache"
    assert result["cache"]["decision"] == "history"
    assert result["cache"]["as_of"] == "2025-03-08T10:00:00+00:00"
    assert result["cache"]["matched_question"] == "FastAPI 怎么部署？"
    assert "uvicorn" in result["answer"]
    assert fake_llm.calls == 0
