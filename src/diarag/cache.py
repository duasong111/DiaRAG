from __future__ import annotations

import hashlib
import json
import re
import threading
import time
import unicodedata
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable

import numpy as np

from .db import Database, bump_cache_version, get_meta
from .embedder import Embedder

# 时效性问题不走直接命中：让 LLM 结合最新检索结果重新判断
_TIME_SENSITIVE_RE = re.compile(
    r"(最新|现在|目前|今天|本周|今年|当前|实时|价格|多少钱|版本号|发布时间|"
    r"release|latest|current|version|202[5-9]|203\d)",
    re.IGNORECASE,
)
_REFUSAL_RE = re.compile(
    r"(作为(一个)?\s*(AI|人工智能|语言模型)|我无法(帮助|提供|回答|满足)|"
    r"I'?m sorry|I cannot|I can'?t assist|As an AI)",
    re.IGNORECASE,
)
_GREETINGS = {
    "你好", "您好", "hi", "hello", "谢谢", "多谢", "好的", "ok", "okk",
    "继续", "嗯", "在吗", "测试", "test", "早", "晚安",
}


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def normalize_question(text: str) -> str:
    """去掉大小写、空白和标点，用于识别“完全同一个问题”。"""
    text = unicodedata.normalize("NFKC", text or "").lower()
    chars = [
        ch
        for ch in text
        if not ch.isspace() and not unicodedata.category(ch).startswith("P")
    ]
    return "".join(chars)


def question_hash(text: str) -> str:
    return hashlib.sha1(normalize_question(text).encode("utf-8")).hexdigest()


def is_time_sensitive(text: str) -> bool:
    return bool(_TIME_SENSITIVE_RE.search(text or ""))


@dataclass
class CacheHit:
    id: str
    question: str
    answer: str
    status: str
    confidence: float
    similarity: float
    as_of: str | None
    source_kind: str
    source_ref: str | None
    hit_count: int
    sources: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class CacheLookup:
    decision: str  # hit | weak | miss
    entry: CacheHit | None
    similarity: float
    reason: str

    def to_dict(self) -> dict:
        return {
            "decision": self.decision,
            "similarity": round(self.similarity, 4),
            "reason": self.reason,
            "id": self.entry.id if self.entry else None,
            "status": self.entry.status if self.entry else None,
            "as_of": self.entry.as_of if self.entry else None,
            "matched_question": self.entry.question if self.entry else None,
            "hit_count": self.entry.hit_count if self.entry else 0,
        }


class AnswerCache:
    """语义答案缓存。

    - 导入的历史问答先回填为 active
    - 新生成、尚未验证的回答先作为 candidate
    - 完全命中或高相似度命中时直接返回，不再调用 LLM
    - 中等相似度（history，≥0.70）直接把历史问答交给用户，并标注上次时间
    - 低相似度（weak，≥0.60）时把旧回答作为参考交给 LLM，由它判断是否采用
    """

    def __init__(
        self,
        db: Database,
        embedder: Embedder,
        *,
        user_id: str = "local",
        hit_threshold: float = 0.90,
        candidate_hit_threshold: float = 0.97,
        history_threshold: float = 0.70,
        weak_threshold: float = 0.60,
        min_question_chars: int = 4,
        min_answer_chars: int = 20,
    ):
        self.db = db
        self.embedder = embedder
        self.user_id = user_id
        self.hit_threshold = hit_threshold
        self.candidate_hit_threshold = candidate_hit_threshold
        self.history_threshold = history_threshold
        self.weak_threshold = weak_threshold
        self.min_question_chars = min_question_chars
        self.min_answer_chars = min_answer_chars
        self._lock = threading.RLock()
        self._matrix: np.ndarray | None = None
        self._ids: list[str] = []
        self._version: str | None = None

    # ------------------------------------------------------------- quality

    def is_cacheable(self, question: str, answer: str) -> bool:
        normalized = normalize_question(question)
        if len(normalized) < self.min_question_chars:
            return False
        if normalized in _GREETINGS:
            return False
        if len(answer.strip()) < self.min_answer_chars:
            return False
        if _REFUSAL_RE.search(answer[:300]):
            return False
        return True

    # --------------------------------------------------------------- build

    def build_from_qa_pairs(
        self,
        *,
        batch_size: int = 128,
        progress: Callable[[int, int], None] | None = None,
    ) -> dict:
        """把已有问答回填进缓存；幂等，只处理还没缓存的问题。"""
        started = time.perf_counter()
        with self.db.connect() as conn:
            existing = {
                row["question_hash"]
                for row in conn.execute(
                    "SELECT question_hash FROM answer_cache WHERE user_id = ?",
                    (self.user_id,),
                )
            }
            rows = conn.execute(
                "SELECT q.id, q.question, q.answer, q.as_of, q.created_at, "
                "       q.conversation_id "
                "FROM qa_pairs q WHERE q.user_id = ? "
                "ORDER BY COALESCE(q.as_of, q.created_at) DESC, q.id DESC",
                (self.user_id,),
            ).fetchall()

        candidates: list[tuple] = []
        seen: set[str] = set()
        skipped_existing = 0
        skipped_quality = 0
        duplicates = 0
        for row in rows:
            question = (row["question"] or "").strip()
            answer = (row["answer"] or "").strip()
            if not self.is_cacheable(question, answer):
                skipped_quality += 1
                continue
            qhash = question_hash(question)
            if qhash in existing:
                skipped_existing += 1
                continue
            if qhash in seen:
                duplicates += 1
                continue
            seen.add(qhash)
            candidates.append(
                (qhash, question, answer, row["as_of"], row["id"], row["conversation_id"])
            )

        inserted = 0
        now = _now_iso()
        for start in range(0, len(candidates), batch_size):
            batch = candidates[start : start + batch_size]
            vectors = self.embedder.embed_queries([item[1] for item in batch])
            with self.db.connect() as conn:
                for (qhash, question, answer, as_of, qa_id, conv_id), vector in zip(
                    batch, vectors
                ):
                    sources = [
                        {
                            "qa_pair_id": qa_id,
                            "conversation_id": conv_id,
                            "as_of": as_of,
                        }
                    ]
                    conn.execute(
                        "INSERT INTO answer_cache "
                        "(id, user_id, canonical_question, question_hash, "
                        " question_embedding, embedding_dim, embedding_model, "
                        " answer, answer_hash, source_kind, source_ref, sources_json, "
                        " status, confidence, hit_count, positive_feedback, "
                        " negative_feedback, as_of, last_hit_at, created_at, updated_at) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'imported', ?, ?, "
                        "        'active', 0.65, 0, 0, 0, ?, NULL, ?, ?) "
                        "ON CONFLICT(user_id, question_hash) DO NOTHING",
                        (
                            uuid.uuid4().hex,
                            self.user_id,
                            question,
                            qhash,
                            np.asarray(vector, dtype=np.float32).tobytes(),
                            self.embedder.dim,
                            self.embedder.name,
                            answer,
                            hashlib.sha1(answer.encode("utf-8")).hexdigest(),
                            qa_id,
                            json.dumps(sources, ensure_ascii=False),
                            as_of,
                            now,
                            now,
                        ),
                    )
                    inserted += conn.execute("SELECT changes()").fetchone()[0]
            if progress is not None:
                progress(min(start + batch_size, len(candidates)), len(candidates))

        with self.db.connect() as conn:
            bump_cache_version(conn)

        return {
            "scanned": len(rows),
            "inserted": inserted,
            "skipped_existing": skipped_existing,
            "skipped_quality": skipped_quality,
            "duplicates": duplicates,
            "duration_sec": round(time.perf_counter() - started, 3),
        }

    # -------------------------------------------------------------- lookup

    def lookup(self, question: str) -> CacheLookup:
        question = (question or "").strip()
        if not question:
            return CacheLookup("miss", None, 0.0, "empty")

        time_sensitive = is_time_sensitive(question)
        qhash = question_hash(question)

        with self.db.connect() as conn:
            exact = conn.execute(
                "SELECT * FROM answer_cache "
                "WHERE user_id = ? AND question_hash = ? "
                "  AND status IN ('active', 'candidate')",
                (self.user_id, qhash),
            ).fetchone()
            if exact is not None:
                hit = self._row_to_hit(conn, exact)
                hit.similarity = 1.0
                if time_sensitive:
                    return CacheLookup("weak", hit, 1.0, "time_sensitive")
                status, confidence, hit_count = self._record_hit(conn, exact)
                hit.status, hit.confidence, hit.hit_count = status, confidence, hit_count
                return CacheLookup("hit", hit, 1.0, "exact")

        query_vector = np.asarray(
            self.embedder.embed_query(question), dtype=np.float32
        )
        matrix, ids = self._ensure_index()
        if matrix.shape[0] == 0:
            return CacheLookup("miss", None, 0.0, "empty_cache")

        scores = matrix @ query_vector
        best_index = int(np.argmax(scores))
        similarity = float(scores[best_index])
        if similarity < self.weak_threshold:
            return CacheLookup("miss", None, max(0.0, similarity), "below_threshold")

        best_id = ids[best_index]
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT * FROM answer_cache WHERE id = ? AND user_id = ?",
                (best_id, self.user_id),
            ).fetchone()
            if row is None:
                return CacheLookup("miss", None, similarity, "gone")
            hit = self._row_to_hit(conn, row)
            hit.similarity = similarity

            if time_sensitive:
                return CacheLookup("weak", hit, similarity, "time_sensitive")
            if row["status"] == "active" and similarity >= self.hit_threshold:
                status, confidence, hit_count = self._record_hit(conn, row)
                hit.status, hit.confidence, hit.hit_count = status, confidence, hit_count
                return CacheLookup("hit", hit, similarity, "semantic_active")
            if (
                row["status"] == "candidate"
                and similarity >= self.candidate_hit_threshold
            ):
                status, confidence, hit_count = self._record_hit(conn, row)
                hit.status, hit.confidence, hit.hit_count = status, confidence, hit_count
                return CacheLookup("hit", hit, similarity, "semantic_candidate")
            if row["status"] == "active" and similarity >= self.history_threshold:
                # 相似但不够确信：直接把历史问答交给用户，并附上时间与相似度
                status, confidence, hit_count = self._record_hit(conn, row)
                hit.status, hit.confidence, hit.hit_count = status, confidence, hit_count
                return CacheLookup("history", hit, similarity, "similar_history")

        return CacheLookup("weak", hit, similarity, "semantic_weak")

    # --------------------------------------------------------------- store

    def store(
        self,
        question: str,
        answer: str,
        *,
        sources: list[dict[str, Any]] | None = None,
        source_kind: str = "chat",
        source_ref: str | None = None,
        as_of: str | None = None,
        confidence: float = 0.5,
        question_vector: np.ndarray | None = None,
    ) -> str | None:
        """保存一次新生成的回答，作为 candidate 等待反馈晋升。"""
        question = (question or "").strip()
        answer = (answer or "").strip()
        if not question or not self.is_cacheable(question, answer):
            return None
        sources = sources or []
        if not sources:
            # 没有检索依据的通用回答不进入缓存，避免污染
            return None
        if is_time_sensitive(question):
            return None

        qhash = question_hash(question)
        now = _now_iso()
        with self.db.connect() as conn:
            existing = conn.execute(
                "SELECT id, status FROM answer_cache "
                "WHERE user_id = ? AND question_hash = ?",
                (self.user_id, qhash),
            ).fetchone()
            if existing is not None:
                if existing["status"] == "stale":
                    conn.execute(
                        "UPDATE answer_cache SET answer = ?, sources_json = ?, "
                        "status = 'candidate', confidence = ?, as_of = ?, "
                        "updated_at = ? WHERE id = ?",
                        (
                            answer,
                            json.dumps(sources, ensure_ascii=False),
                            confidence,
                            as_of or now,
                            now,
                            existing["id"],
                        ),
                    )
                    bump_cache_version(conn)
                    return existing["id"]
                return None

        vector = question_vector
        if vector is None:
            vector = self.embedder.embed_query(question)
        cache_id = uuid.uuid4().hex
        with self.db.connect() as conn:
            conn.execute(
                "INSERT INTO answer_cache "
                "(id, user_id, canonical_question, question_hash, question_embedding, "
                " embedding_dim, embedding_model, answer, answer_hash, source_kind, "
                " source_ref, sources_json, status, confidence, hit_count, "
                " positive_feedback, negative_feedback, as_of, last_hit_at, "
                " created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'candidate', ?, 0, 0, 0, ?, NULL, ?, ?)",
                (
                    cache_id,
                    self.user_id,
                    question,
                    qhash,
                    np.asarray(vector, dtype=np.float32).tobytes(),
                    self.embedder.dim,
                    self.embedder.name,
                    answer,
                    hashlib.sha1(answer.encode("utf-8")).hexdigest(),
                    source_kind,
                    source_ref,
                    json.dumps(sources, ensure_ascii=False),
                    confidence,
                    as_of or now,
                    now,
                    now,
                ),
            )
            bump_cache_version(conn)
        return cache_id

    # ------------------------------------------------------------ feedback

    def feedback(self, cache_id: str, helpful: bool) -> dict | None:
        now = _now_iso()
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT status, confidence, positive_feedback, negative_feedback "
                "FROM answer_cache WHERE id = ? AND user_id = ?",
                (cache_id, self.user_id),
            ).fetchone()
            if row is None:
                return None

            positive = int(row["positive_feedback"])
            negative = int(row["negative_feedback"])
            confidence = float(row["confidence"])
            status = row["status"]

            if helpful:
                positive += 1
                confidence = min(1.0, confidence + 0.1)
                status = "active"
            else:
                negative += 1
                confidence = max(0.0, confidence - 0.2)
                if negative > positive and confidence < 0.3:
                    status = "rejected"
                elif status == "active":
                    status = "candidate"

            conn.execute(
                "UPDATE answer_cache SET positive_feedback = ?, negative_feedback = ?, "
                "confidence = ?, status = ?, updated_at = ? WHERE id = ?",
                (positive, negative, confidence, status, now, cache_id),
            )
            bump_cache_version(conn)
        return {
            "id": cache_id,
            "helpful": helpful,
            "status": status,
            "confidence": round(confidence, 3),
            "positive_feedback": positive,
            "negative_feedback": negative,
        }

    # --------------------------------------------------------------- stats

    def stats(self) -> dict:
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT status, COUNT(*) AS count, COALESCE(SUM(hit_count), 0) AS hits "
                "FROM answer_cache WHERE user_id = ? GROUP BY status",
                (self.user_id,),
            ).fetchall()
        by_status = {row["status"]: row["count"] for row in rows}
        total = sum(by_status.values())
        hits = sum(int(row["hits"]) for row in rows)
        return {
            "total": total,
            "by_status": by_status,
            "total_hits": hits,
            # 粗估：一次命中省掉约 1200 个生成/上下文 token
            "estimated_tokens_saved": hits * 1200,
        }

    def list_entries(
        self, *, status: str | None = None, limit: int = 100
    ) -> list[dict]:
        sql = (
            "SELECT id, canonical_question, status, confidence, hit_count, "
            "       positive_feedback, negative_feedback, as_of, source_kind, "
            "       created_at, updated_at "
            "FROM answer_cache WHERE user_id = ?"
        )
        params: list[Any] = [self.user_id]
        if status:
            sql += " AND status = ?"
            params.append(status)
        sql += " ORDER BY updated_at DESC LIMIT ?"
        params.append(max(1, min(limit, 500)))
        with self.db.connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [dict(row) for row in rows]

    # ------------------------------------------------------------- helpers

    def _record_hit(self, conn, row) -> tuple[str, float, int]:
        hit_count = int(row["hit_count"]) + 1
        status = row["status"]
        confidence = float(row["confidence"])
        if status == "candidate" and hit_count >= 2 and int(row["negative_feedback"]) == 0:
            status = "active"
            confidence = max(confidence, 0.6)
        conn.execute(
            "UPDATE answer_cache SET hit_count = ?, last_hit_at = ?, "
            "status = ?, confidence = ? WHERE id = ?",
            (hit_count, _now_iso(), status, confidence, row["id"]),
        )
        return status, confidence, hit_count

    def _row_to_hit(self, conn, row) -> CacheHit:
        return CacheHit(
            id=row["id"],
            question=row["canonical_question"],
            answer=row["answer"],
            status=row["status"],
            confidence=float(row["confidence"]),
            similarity=0.0,
            as_of=row["as_of"],
            source_kind=row["source_kind"],
            source_ref=row["source_ref"],
            hit_count=int(row["hit_count"]),
            sources=self._sources_for(conn, row),
        )

    def _sources_for(self, conn, row) -> list[dict[str, Any]]:
        if row["source_kind"] == "imported" and row["source_ref"]:
            qa = conn.execute(
                "SELECT q.answer, q.as_of, q.conversation_id, cv.title, cv.source "
                "FROM qa_pairs q JOIN conversations cv ON cv.id = q.conversation_id "
                "WHERE q.id = ?",
                (row["source_ref"],),
            ).fetchone()
            if qa is not None:
                return [
                    {
                        "qa_pair_id": row["source_ref"],
                        "conversation_id": qa["conversation_id"],
                        "title": qa["title"],
                        "source": qa["source"],
                        "as_of": qa["as_of"],
                        "snippet": (qa["answer"] or "")[:300],
                        "score": 1.0,
                    }
                ]
        try:
            stored = json.loads(row["sources_json"] or "[]")
            return stored if isinstance(stored, list) else []
        except (ValueError, TypeError):
            return []

    def _ensure_index(self) -> tuple[np.ndarray, list[str]]:
        with self._lock:
            with self.db.connect() as conn:
                version = get_meta(conn, "cache_version", "0") or "0"
                if self._matrix is not None and self._version == version:
                    return self._matrix, self._ids
                rows = conn.execute(
                    "SELECT id, question_embedding FROM answer_cache "
                    "WHERE user_id = ? AND status IN ('active', 'candidate') "
                    "  AND question_embedding IS NOT NULL "
                    "  AND embedding_dim = ? AND embedding_model = ?",
                    (self.user_id, self.embedder.dim, self.embedder.name),
                ).fetchall()

            ids: list[str] = []
            vectors: list[np.ndarray] = []
            for row in rows:
                vector = np.frombuffer(row["question_embedding"], dtype=np.float32)
                if vector.size != self.embedder.dim:
                    continue
                ids.append(row["id"])
                vectors.append(vector)
            matrix = (
                np.vstack(vectors).astype(np.float32, copy=False)
                if vectors
                else np.zeros((0, self.embedder.dim), dtype=np.float32)
            )
            self._matrix, self._ids, self._version = matrix, ids, version
            return matrix, ids
