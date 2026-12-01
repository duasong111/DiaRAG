from __future__ import annotations

import hashlib
import math
import uuid
from datetime import datetime, timezone

import numpy as np

from diarag.cache import AnswerCache, normalize_question, question_hash
from diarag.embedder import Embedder


class FixedEmbedder(Embedder):
    """返回固定查询向量，用于精确控制相似度阈值测试。"""

    name = "fixed"
    dim = 2

    def __init__(self, vector):
        self._vector = np.asarray(vector, dtype=np.float32)

    def embed(self, texts):
        return [self._vector.copy() for _ in texts]


def _seed_conversation(db, conv_id: str, title: str = "测试会话") -> None:
    now = datetime.now(timezone.utc).isoformat()
    with db.connect() as conn:
        conn.execute(
            "INSERT OR IGNORE INTO conversations "
            "(id, user_id, source, source_conv_id, title, imported_at) "
            "VALUES (?, 'local', 'chatgpt', ?, ?, ?)",
            (conv_id, conv_id, title, now),
        )


def _seed_qa(db, qa_id: str, conv_id: str, question: str, answer: str, as_of: str) -> None:
    _seed_conversation(db, conv_id)
    with db.connect() as conn:
        conn.execute(
            "INSERT INTO qa_pairs "
            "(id, conversation_id, user_id, question, answer, as_of, created_at) "
            "VALUES (?, ?, 'local', ?, ?, ?, ?)",
            (qa_id, conv_id, question, answer, as_of, as_of),
        )


def test_normalize_question_ignores_case_space_and_punctuation():
    assert normalize_question("  FastAPI，怎么部署？ ") == "fastapi怎么部署"
    assert question_hash("FastAPI 怎么部署？") == question_hash("fastapi怎么部署")


def test_build_filters_quality_and_dedupes(db, embedder):
    _seed_qa(
        db, "qa1", "c1",
        "FastAPI 怎么部署？",
        "使用 uvicorn 启动 FastAPI，并配置好反向代理。",
        "2024-01-01T00:00:00+00:00",
    )
    _seed_qa(
        db, "qa2", "c2",
        "FastAPI 怎么部署？",
        "更新后的回答：使用 uvicorn 启动，再用 systemd 守护进程。",
        "2025-01-01T00:00:00+00:00",
    )
    _seed_qa(db, "qa3", "c3", "你好", "你好，有什么可以帮你？" * 3, "2024-01-01T00:00:00+00:00")
    _seed_qa(
        db, "qa4", "c4",
        "这个怎么处理？",
        "作为一个 AI 语言模型，我无法帮助你处理这个问题。",
        "2024-01-01T00:00:00+00:00",
    )

    cache = AnswerCache(db, embedder)
    report = cache.build_from_qa_pairs()

    assert report["scanned"] == 4
    assert report["inserted"] == 1
    assert report["duplicates"] == 1
    assert report["skipped_quality"] == 2
    assert cache.stats()["total"] == 1

    lookup = cache.lookup("FastAPI 怎么部署？")
    assert lookup.decision == "hit"
    assert lookup.entry is not None
    # 同题保留时间最新的一条
    assert "systemd" in lookup.entry.answer


def _insert_cache_entry(db, embedder, question, answer, vector, status="active"):
    now = datetime.now(timezone.utc).isoformat()
    cache_id = uuid.uuid4().hex
    with db.connect() as conn:
        conn.execute(
            "INSERT INTO answer_cache "
            "(id, user_id, canonical_question, question_hash, question_embedding, "
            " embedding_dim, embedding_model, answer, answer_hash, source_kind, "
            " source_ref, sources_json, status, confidence, hit_count, "
            " positive_feedback, negative_feedback, as_of, last_hit_at, "
            " created_at, updated_at) "
            "VALUES (?, 'local', ?, ?, ?, ?, ?, ?, ?, 'imported', NULL, '[]', ?, 0.65, 0, 0, 0, ?, NULL, ?, ?)",
            (
                cache_id,
                question,
                question_hash(question),
                np.asarray(vector, dtype=np.float32).tobytes(),
                embedder.dim,
                embedder.name,
                answer,
                hashlib.sha1(answer.encode("utf-8")).hexdigest(),
                status,
                now,
                now,
                now,
            ),
        )
    return cache_id


def test_semantic_thresholds(db, embedder):
    # 缓存问题的向量是 [1, 0]
    fixed = FixedEmbedder([1.0, 0.0])
    _insert_cache_entry(db, fixed, "FastAPI 怎么部署？", "使用 uvicorn 启动。", [1.0, 0.0])

    def lookup_with(cosine: float):
        vector = [cosine, math.sqrt(max(0.0, 1 - cosine * cosine))]
        return AnswerCache(db, FixedEmbedder(vector)).lookup("接口服务怎么上线")

    assert lookup_with(0.95).decision == "hit"
    assert lookup_with(0.85).decision == "history"
    assert lookup_with(0.65).decision == "weak"
    assert lookup_with(0.50).decision == "miss"


def test_history_tier_returns_entry_with_time(db, embedder):
    fixed = FixedEmbedder([1.0, 0.0])
    as_of = "2025-03-08T10:00:00+00:00"
    _insert_cache_entry(
        db, fixed, "FastAPI 怎么部署？", "使用 uvicorn 启动。", [1.0, 0.0]
    )
    with db.connect() as conn:
        conn.execute(
            "UPDATE answer_cache SET as_of = ? WHERE user_id = 'local'", (as_of,)
        )

    vector = [0.8, 0.6]
    cache = AnswerCache(db, FixedEmbedder(vector))
    result = cache.lookup("接口服务怎么上线")

    assert result.decision == "history"
    assert result.reason == "similar_history"
    assert result.entry is not None
    assert result.entry.as_of == as_of
    assert result.entry.question == "FastAPI 怎么部署？"
    assert result.to_dict()["matched_question"] == "FastAPI 怎么部署？"
    assert result.entry.hit_count == 1


def test_time_sensitive_question_is_never_direct_hit(db, embedder):
    fixed = FixedEmbedder([1.0, 0.0])
    _insert_cache_entry(
        db, fixed, "FastAPI 最新版本是多少？", "最新版本是 0.115。", [1.0, 0.0]
    )
    cache = AnswerCache(db, FixedEmbedder([1.0, 0.0]))
    result = cache.lookup("FastAPI 最新版本是多少？")
    assert result.decision == "weak"
    assert result.reason == "time_sensitive"


def test_store_as_candidate_then_promote_on_repeat(db, embedder):
    cache = AnswerCache(db, embedder)
    cache_id = cache.store(
        "一个新的问题怎么解决？",
        "这是一个足够长的回答，用来通过缓存质量门槛。",
        sources=[{"title": "测试", "snippet": "x", "as_of": None}],
        source_ref="session-1",
    )
    assert cache_id

    first = cache.lookup("一个新的问题怎么解决？")
    assert first.decision == "hit"
    assert first.entry.status == "candidate"
    assert first.entry.hit_count == 1

    second = cache.lookup("一个新的问题怎么解决？")
    assert second.decision == "hit"
    assert second.entry.status == "active"
    assert second.entry.hit_count == 2


def test_feedback_rejects_bad_entry(db, embedder):
    cache = AnswerCache(db, embedder)
    cache_id = cache.store(
        "另一个问题怎么处理？",
        "这是一个足够长的回答，用来测试反馈机制。",
        sources=[{"title": "测试", "snippet": "x", "as_of": None}],
    )
    assert cache_id

    first = cache.feedback(cache_id, helpful=False)
    assert first is not None
    assert first["status"] == "candidate"

    second = cache.feedback(cache_id, helpful=False)
    assert second is not None
    assert second["status"] == "rejected"

    # rejected 不再参与缓存检索
    assert cache.lookup("另一个问题怎么处理？").decision == "miss"
