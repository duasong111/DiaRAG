from __future__ import annotations

from diarag.ingest.importer import Importer
from diarag.retrieve import Retriever


def test_vector_search_finds_relevant_chunk(db, embedder, sample_zip):
    Importer(db, embedder).import_path(sample_zip)
    hits = Retriever(db, embedder).search("uvicorn 部署 FastAPI", limit=5)

    assert hits
    assert any("uvicorn" in hit.text for hit in hits)
    assert all(hit.conversation_id for hit in hits)


def test_short_chinese_query_falls_back_to_like(db, embedder, sample_zip):
    Importer(db, embedder).import_path(sample_zip)
    hits = Retriever(db, embedder).search("部署", limit=5)

    assert hits
    assert any("部署" in hit.text for hit in hits)


def test_search_respects_source_filter(db, embedder, sample_zip):
    Importer(db, embedder).import_path(sample_zip)
    retriever = Retriever(db, embedder)

    hits = retriever.search("uvicorn", limit=5, source="chatgpt")
    assert hits
    assert all(hit.source == "chatgpt" for hit in hits)

    assert retriever.search("uvicorn", limit=5, source="gemini") == []


def test_empty_query_returns_nothing(db, embedder):
    assert Retriever(db, embedder).search("   ") == []
