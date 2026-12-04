from __future__ import annotations

import pytest

pytest.importorskip("langchain_core")
pytest.importorskip("langchain_openai")

from langchain_core.language_models.fake_chat_models import FakeListChatModel  # noqa: E402

from diarag.db import Database  # noqa: E402
from diarag.embedder import HashEmbedder  # noqa: E402
from diarag.langchain_backend import (  # noqa: E402
    DiaragEmbeddings,
    DiaragRetriever,
    LangChainChatLLM,
)
from diarag.llm import ChatLLM, LLMError  # noqa: E402
from diarag.llm_config import LLMConfig, build_chat_llm  # noqa: E402
from diarag.models import SearchHit  # noqa: E402
from diarag.retrieve import Retriever  # noqa: E402


def test_embeddings_adapter_roundtrip():
    embedder = HashEmbedder(dim=8)
    adapter = DiaragEmbeddings(embedder)

    vectors = adapter.embed_documents(["FastAPI 部署", "SQLite WAL"])
    assert len(vectors) == 2
    assert all(isinstance(vector, list) for vector in vectors)
    assert all(len(vector) == 8 for vector in vectors)
    assert adapter.embed_query("FastAPI 部署") == embedder.embed_query("FastAPI 部署").tolist()


def test_retriever_adapter_maps_hits(tmp_path, monkeypatch):
    retriever = Retriever(Database(tmp_path / "test.db"), HashEmbedder(dim=8))
    hit = SearchHit(
        chunk_id="chunk-1",
        qa_pair_id="qa-1",
        conversation_id="conv-1",
        text="用 uvicorn 启动 FastAPI [1]",
        title="FastAPI 部署",
        source="chatgpt",
        model="gpt-4o",
        as_of="2026-01-01T00:00:00+00:00",
        score=0.5,
        vector_score=0.4,
    )

    def fake_search(query: str, *, limit: int = 6, source: str | None = None):
        assert query == "怎么部署"
        assert limit == 3
        return [hit]

    monkeypatch.setattr(retriever, "search", fake_search)
    docs = DiaragRetriever(retriever=retriever, k=3).invoke("怎么部署")

    assert len(docs) == 1
    assert docs[0].page_content == hit.text
    assert docs[0].metadata["chunk_id"] == "chunk-1"
    assert docs[0].metadata["source"] == "chatgpt"


def test_langchain_chat_maps_content_and_model():
    config = LLMConfig(
        provider="custom",
        base_url="http://127.0.0.1:9/v1",
        model="test-model",
        api_key="sk-test",
    )
    llm = LangChainChatLLM(config, model=FakeListChatModel(responses=["你好，世界"]))

    result = llm.chat(
        [
            {"role": "system", "content": "system"},
            {"role": "user", "content": "question"},
        ]
    )

    assert result["content"] == "你好，世界"
    assert result["model"] == "test-model"
    assert result["usage"] is None


def test_langchain_chat_requires_api_key():
    config = LLMConfig(
        provider="deepseek",
        base_url="https://api.deepseek.com",
        model="deepseek-chat",
        api_key="",
    )
    llm = LangChainChatLLM(config)

    with pytest.raises(LLMError):
        llm.chat([{"role": "user", "content": "hello"}])


def test_build_chat_llm_backend_switch():
    config = LLMConfig(api_key="sk-test", model="test-model")

    assert isinstance(build_chat_llm(config), ChatLLM)
    assert isinstance(build_chat_llm(config, backend="langchain"), LangChainChatLLM)


def test_app_starts_with_langchain_backend(settings):
    from dataclasses import replace

    from fastapi.testclient import TestClient

    from diarag.api.main import create_app

    app = create_app(replace(settings, chat_backend="langchain"))
    with TestClient(app) as client:
        assert client.get("/api/chat/config").status_code == 200
