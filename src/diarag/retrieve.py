"""混合检索：向量 top-k + FTS5 top-k，RRF 融合。"""

from __future__ import annotations

import sqlite3
import threading
from collections.abc import Iterable

import numpy as np

from .db import Database, get_meta
from .embedder import Embedder
from .models import SearchHit


class Retriever:
    """向量 + FTS5 混合检索，RRF 融合。

    向量矩阵常驻内存，导入完成后通过 chunks_version 自动失效重载。
    单机几十万 chunk 以内足够用；更大规模应换 pgvector / Qdrant。
    """

    def __init__(
        self, db: Database, embedder: Embedder, *, user_id: str = "local", rrf_k: int = 60
    ):
        self.db = db
        self.embedder = embedder
        self.user_id = user_id
        self.rrf_k = rrf_k
        self._lock = threading.RLock()
        self._matrix: np.ndarray | None = None
        self._ids: list[str] = []
        self._sources: list[str] = []
        self._version: str | None = None

    # ---------------------------------------------------------------- index

    def _ensure_index(self) -> tuple[np.ndarray, list[str], list[str]]:
        with self._lock:
            with self.db.connect() as conn:
                version = get_meta(conn, "chunks_version", "0") or "0"
                if self._matrix is not None and self._version == version:
                    return self._matrix, self._ids, self._sources

                rows = conn.execute(
                    "SELECT c.id, c.embedding, cv.source "
                    "FROM chunks c JOIN conversations cv ON cv.id = c.conversation_id "
                    "WHERE c.user_id = ? AND c.embedding IS NOT NULL "
                    "  AND c.embedding_dim = ? AND c.embedding_model = ?",
                    (self.user_id, self.embedder.dim, self.embedder.name),
                ).fetchall()

            ids: list[str] = []
            sources: list[str] = []
            vectors: list[np.ndarray] = []
            for row in rows:
                vector = np.frombuffer(row["embedding"], dtype=np.float32)
                if vector.size != self.embedder.dim:
                    continue
                ids.append(row["id"])
                sources.append(row["source"])
                vectors.append(vector)

            matrix = (
                np.vstack(vectors).astype(np.float32, copy=False)
                if vectors
                else np.zeros((0, self.embedder.dim), dtype=np.float32)
            )
            self._matrix, self._ids, self._sources, self._version = (
                matrix,
                ids,
                sources,
                version,
            )
            return matrix, ids, sources

    # --------------------------------------------------------------- search

    def search(
        self,
        query: str,
        *,
        limit: int = 10,
        source: str | None = None,
    ) -> list[SearchHit]:
        query = query.strip()
        if not query:
            return []
        limit = max(1, min(limit, 100))

        query_vec = np.asarray(self.embedder.embed_query(query), dtype=np.float32)
        matrix, ids, sources = self._ensure_index()

        vector_ranks: dict[str, tuple[int, float]] = {}
        if matrix.shape[0] > 0:
            scores = matrix @ query_vec
            if source:
                mask = np.array([s == source for s in sources], dtype=bool)
                scores = np.where(mask, scores, -np.inf)
            pool = min(len(ids), max(limit * 5, 50))
            if pool > 0:
                top = np.argpartition(-scores, pool - 1)[:pool]
                top = top[np.argsort(-scores[top])]
                rank = 0
                for idx in top:
                    score = float(scores[int(idx)])
                    if not np.isfinite(score):
                        continue
                    rank += 1
                    vector_ranks[ids[int(idx)]] = (rank, score)

        with self.db.connect() as conn:
            fts_ids = self._fts_search(conn, query, source=source, limit=max(limit * 5, 50))

        fused: dict[str, dict] = {}
        for chunk_id, (rank, score) in vector_ranks.items():
            fused[chunk_id] = {
                "rrf": 1.0 / (self.rrf_k + rank),
                "vector_rank": rank,
                "vector_score": score,
                "fts_rank": None,
            }
        for rank, chunk_id in enumerate(fts_ids, start=1):
            entry = fused.setdefault(
                chunk_id,
                {"rrf": 0.0, "vector_rank": None, "vector_score": None, "fts_rank": None},
            )
            entry["rrf"] += 1.0 / (self.rrf_k + rank)
            entry["fts_rank"] = rank

        if not fused:
            return []

        ordered = sorted(fused.items(), key=lambda item: item[1]["rrf"], reverse=True)
        top_items = ordered[:limit]
        details = self._fetch_details([chunk_id for chunk_id, _ in top_items])

        hits: list[SearchHit] = []
        for chunk_id, entry in top_items:
            detail = details.get(chunk_id)
            if detail is None:
                continue
            hits.append(
                SearchHit(
                    chunk_id=chunk_id,
                    qa_pair_id=detail["qa_pair_id"],
                    conversation_id=detail["conversation_id"],
                    text=detail["text"],
                    title=detail["title"],
                    source=detail["source"],
                    model=detail["model"],
                    as_of=detail["as_of"],
                    score=round(float(entry["rrf"]), 6),
                    vector_score=entry["vector_score"],
                    vector_rank=entry["vector_rank"],
                    fts_rank=entry["fts_rank"],
                )
            )
        return hits

    def _fts_search(
        self, conn: sqlite3.Connection, query: str, *, source: str | None, limit: int
    ) -> list[str]:
        if len(query) < 3:
            escaped = query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            sql = (
                "SELECT c.id FROM chunks c "
                "JOIN conversations cv ON cv.id = c.conversation_id "
                "WHERE c.user_id = ? AND c.text LIKE ? ESCAPE '\\'"
            )
            params: list = [self.user_id, f"%{escaped}%"]
            if source:
                sql += " AND cv.source = ?"
                params.append(source)
            sql += " LIMIT ?"
            params.append(limit)
        else:
            # 整体包成短语，屏蔽 FTS 运算符注入；trigram 分词要求 >= 3 字符
            match = '"' + query.replace('"', '""') + '"'
            sql = (
                "SELECT chunks_fts.chunk_id AS id FROM chunks_fts "
                "JOIN chunks c ON c.id = chunks_fts.chunk_id "
                "JOIN conversations cv ON cv.id = c.conversation_id "
                "WHERE chunks_fts MATCH ? AND c.user_id = ?"
            )
            params = [match, self.user_id]
            if source:
                sql += " AND cv.source = ?"
                params.append(source)
            sql += " ORDER BY rank LIMIT ?"
            params.append(limit)

        try:
            rows = conn.execute(sql, params).fetchall()
        except sqlite3.OperationalError:
            return []
        return [row["id"] for row in rows]

    def _fetch_details(self, chunk_ids: Iterable[str]) -> dict[str, dict]:
        ids = list(chunk_ids)
        if not ids:
            return {}
        placeholders = ",".join("?" for _ in ids)
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT c.id, c.text, c.qa_pair_id, c.conversation_id, "
                "       cv.title, cv.source, cv.model, q.as_of "
                "FROM chunks c "
                "JOIN qa_pairs q ON q.id = c.qa_pair_id "
                "JOIN conversations cv ON cv.id = c.conversation_id "
                f"WHERE c.id IN ({placeholders})",
                ids,
            ).fetchall()
        return {
            row["id"]: {
                "text": row["text"],
                "qa_pair_id": row["qa_pair_id"],
                "conversation_id": row["conversation_id"],
                "title": row["title"],
                "source": row["source"],
                "model": row["model"],
                "as_of": row["as_of"],
            }
            for row in rows
        }
