"""长短期记忆：会话窗口、长期记忆召回、强化与遗忘。"""

from __future__ import annotations

import hashlib
import json
import math
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any

import numpy as np

from .db import Database
from .embedder import Embedder
from .models import MemoryHit


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _now_iso() -> str:
    return _now().isoformat()


def _parse_iso(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def _days_since(value: str | None, now: datetime) -> float:
    parsed = _parse_iso(value)
    if parsed is None:
        return 0.0
    return max(0.0, (now - parsed).total_seconds() / 86400.0)


def _content_hash(kind: str, content: str) -> str:
    return hashlib.sha1(f"{kind}\x1f{content}".encode()).hexdigest()


class MemoryStore:
    """短期记忆（会话窗口）+ 长期记忆（带遗忘曲线、强化、整合）。"""

    def __init__(
        self,
        db: Database,
        embedder: Embedder,
        *,
        user_id: str = "local",
        short_term_ttl_hours: float = 24.0,
    ):
        self.db = db
        self.embedder = embedder
        self.user_id = user_id
        self.short_term_ttl_hours = max(0.1, float(short_term_ttl_hours))

    # ------------------------------------------------------------ short term

    def create_session(self, client: str | None = None, metadata: dict | None = None) -> str:
        session_id = secrets.token_hex(16)
        now = _now_iso()
        with self.db.connect() as conn:
            conn.execute(
                "INSERT INTO sessions "
                "(id, user_id, client, created_at, last_active_at, metadata_json) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (
                    session_id,
                    self.user_id,
                    client,
                    now,
                    now,
                    json.dumps(metadata or {}, ensure_ascii=False),
                ),
            )
        return session_id

    def append_turn(self, session_id: str, role: str, content: str) -> dict:
        content = content.strip()
        if not content:
            raise ValueError("content 不能为空")
        now = _now_iso()
        turn_id = secrets.token_hex(16)
        with self.db.connect() as conn:
            session = conn.execute(
                "SELECT id FROM sessions WHERE id = ? AND user_id = ?",
                (session_id, self.user_id),
            ).fetchone()
            if session is None:
                raise KeyError(session_id)
            conn.execute(
                "INSERT INTO session_turns (id, session_id, role, content, created_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (turn_id, session_id, role, content, now),
            )
            conn.execute("UPDATE sessions SET last_active_at = ? WHERE id = ?", (now, session_id))
        return {
            "id": turn_id,
            "session_id": session_id,
            "role": role,
            "content": content,
            "created_at": now,
        }

    def get_short_term(self, session_id: str, *, limit: int = 50) -> list[dict]:
        cutoff = (_now() - timedelta(hours=self.short_term_ttl_hours)).isoformat()
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT t.id, t.role, t.content, t.created_at "
                "FROM session_turns t JOIN sessions s ON s.id = t.session_id "
                "WHERE t.session_id = ? AND s.user_id = ? AND t.created_at >= ? "
                "ORDER BY t.created_at ASC LIMIT ?",
                (session_id, self.user_id, cutoff, max(1, limit)),
            ).fetchall()
        return [dict(row) for row in rows]

    def get_turns(self, session_id: str, *, limit: int = 200) -> list[dict]:
        """读取会话的全部轮次（不受短期记忆 TTL 限制），用于前端回放历史。"""
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT t.id, t.role, t.content, t.created_at "
                "FROM session_turns t JOIN sessions s ON s.id = t.session_id "
                "WHERE t.session_id = ? AND s.user_id = ? "
                "ORDER BY t.created_at ASC LIMIT ?",
                (session_id, self.user_id, max(1, min(limit, 500))),
            ).fetchall()
        return [dict(row) for row in rows]

    def list_sessions(self, *, limit: int = 50) -> list[dict]:
        """最近的会话列表：首条提问、轮数、最后活跃时间。"""
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT s.id, s.client, s.created_at, s.last_active_at, "
                "       (SELECT COUNT(*) FROM session_turns t "
                "         WHERE t.session_id = s.id) AS turn_count, "
                "       (SELECT t.content FROM session_turns t "
                "         WHERE t.session_id = s.id AND t.role = 'user' "
                "         ORDER BY t.created_at ASC LIMIT 1) AS first_question "
                "FROM sessions s WHERE s.user_id = ? "
                "ORDER BY s.last_active_at DESC LIMIT ?",
                (self.user_id, max(1, min(limit, 200))),
            ).fetchall()
        return [dict(row) for row in rows]

    def prune_short_term(self) -> dict:
        cutoff = (_now() - timedelta(hours=self.short_term_ttl_hours)).isoformat()
        now = _now_iso()
        with self.db.connect() as conn:
            turns = conn.execute(
                "DELETE FROM session_turns WHERE created_at < ?", (cutoff,)
            ).rowcount
            sessions = conn.execute(
                "DELETE FROM sessions WHERE last_active_at < ? "
                "AND id NOT IN (SELECT DISTINCT session_id FROM session_turns)",
                (cutoff,),
            ).rowcount
            memories = conn.execute(
                "DELETE FROM memories WHERE scope = 'short_term' "
                "AND expires_at IS NOT NULL AND expires_at < ?",
                (now,),
            ).rowcount
        return {"turns": turns, "sessions": sessions, "memories": memories}

    # ------------------------------------------------------------- long term

    def add_long_term(
        self,
        content: str,
        *,
        kind: str = "note",
        importance: float = 0.5,
        source_ref: str | None = None,
        session_id: str | None = None,
        scope: str = "long_term",
        ttl_hours: float | None = None,
    ) -> tuple[str, bool]:
        content = content.strip()
        if not content:
            raise ValueError("content 不能为空")
        importance = min(1.0, max(0.0, float(importance)))
        content_hash = _content_hash(kind, content)

        with self.db.connect() as conn:
            existing = conn.execute(
                "SELECT id FROM memories WHERE user_id = ? AND content_hash = ? "
                "AND status = 'active'",
                (self.user_id, content_hash),
            ).fetchone()
        if existing is not None:
            with self.db.connect() as conn:
                conn.execute(
                    "UPDATE memories SET importance = MAX(importance, ?), "
                    "access_count = access_count + 1, last_accessed_at = ? WHERE id = ?",
                    (importance, _now_iso(), existing["id"]),
                )
            return existing["id"], False

        vector = self.embedder.embed_documents([content])[0]
        memory_id = secrets.token_hex(16)
        now = _now_iso()
        expires_at = None
        if scope == "short_term":
            hours = ttl_hours if ttl_hours is not None else self.short_term_ttl_hours
            expires_at = (_now() + timedelta(hours=max(0.1, hours))).isoformat()

        with self.db.connect() as conn:
            conn.execute(
                "INSERT INTO memories "
                "(id, user_id, scope, kind, content, content_hash, embedding, "
                " embedding_dim, embedding_model, importance, strength, access_count, "
                " last_accessed_at, created_at, expires_at, source_ref, session_id, status) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1.0, 0, ?, ?, ?, ?, ?, 'active')",
                (
                    memory_id,
                    self.user_id,
                    scope,
                    kind,
                    content,
                    content_hash,
                    np.asarray(vector, dtype=np.float32).tobytes(),
                    self.embedder.dim,
                    self.embedder.name,
                    importance,
                    now,
                    now,
                    expires_at,
                    source_ref,
                    session_id,
                ),
            )
        return memory_id, True

    def recall(
        self,
        query: str,
        *,
        top_k: int = 5,
        min_similarity: float = 0.05,
        kinds: list[str] | None = None,
        touch: bool = True,
    ) -> list[MemoryHit]:
        query = query.strip()
        if not query or top_k <= 0:
            return []

        query_vec = np.asarray(self.embedder.embed_query(query), dtype=np.float32)

        sql = (
            "SELECT id, content, kind, importance, strength, access_count, "
            "       last_accessed_at, created_at, source_ref, embedding "
            "FROM memories WHERE user_id = ? AND scope = 'long_term' "
            "  AND status = 'active' AND embedding IS NOT NULL "
            "  AND embedding_dim = ? AND embedding_model = ?"
        )
        params: list[Any] = [self.user_id, self.embedder.dim, self.embedder.name]
        if kinds:
            sql += f" AND kind IN ({','.join('?' for _ in kinds)})"
            params.extend(kinds)

        with self.db.connect() as conn:
            rows = conn.execute(sql, params).fetchall()

        now = _now()
        scored: list[tuple[float, float, Any]] = []
        for row in rows:
            vector = np.frombuffer(row["embedding"], dtype=np.float32)
            if vector.size != self.embedder.dim:
                continue
            similarity = float(vector @ query_vec)
            if similarity < min_similarity:
                continue
            age_days = _days_since(row["last_accessed_at"] or row["created_at"], now)
            stability_days = max(1.0, 30.0 * float(row["strength"]))
            recency = math.exp(-age_days / stability_days)
            importance = float(row["importance"])
            score = similarity * (0.55 + 0.45 * importance) * (0.5 + 0.5 * recency)
            scored.append((score, similarity, row))

        scored.sort(key=lambda item: item[0], reverse=True)
        selected = scored[:top_k]

        if touch and selected:
            touched_at = now.isoformat()
            with self.db.connect() as conn:
                conn.executemany(
                    "UPDATE memories SET last_accessed_at = ?, "
                    "access_count = access_count + 1 WHERE id = ?",
                    [(touched_at, row["id"]) for _, _, row in selected],
                )

        return [
            MemoryHit(
                id=row["id"],
                content=row["content"],
                kind=row["kind"],
                score=round(score, 6),
                similarity=round(similarity, 6),
                importance=float(row["importance"]),
                strength=float(row["strength"]),
                access_count=int(row["access_count"]),
                created_at=row["created_at"],
                last_accessed_at=row["last_accessed_at"],
                source_ref=row["source_ref"],
            )
            for score, similarity, row in selected
        ]

    def reinforce(self, memory_id: str) -> bool:
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT strength FROM memories WHERE id = ? AND user_id = ?",
                (memory_id, self.user_id),
            ).fetchone()
            if row is None:
                return False
            conn.execute(
                "UPDATE memories SET strength = MIN(3.0, strength + 0.2), "
                "access_count = access_count + 1, last_accessed_at = ?, "
                "status = 'active' WHERE id = ?",
                (_now_iso(), memory_id),
            )
        return True

    def consolidate_session(
        self,
        session_id: str,
        *,
        importance: float = 0.6,
        max_chars: int = 2000,
    ) -> dict:
        """把一次会话里的问答整合为长期记忆（无 LLM 时的保守版本）。"""
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT role, content FROM session_turns WHERE session_id = ? "
                "ORDER BY created_at ASC, id ASC",
                (session_id,),
            ).fetchall()

        pairs: list[tuple[str, str]] = []
        pending_question: str | None = None
        for row in rows:
            if row["role"] == "user":
                pending_question = row["content"]
            elif row["role"] == "assistant" and pending_question is not None:
                pairs.append((pending_question, row["content"]))
                pending_question = None

        added = 0
        for question, answer in pairs:
            content = f"问：{question.strip()}\n答：{answer.strip()}"
            if len(content) > max_chars:
                content = content[:max_chars] + "…"
            _, created = self.add_long_term(
                content,
                kind="qa",
                importance=importance,
                source_ref=f"session:{session_id}",
                session_id=session_id,
            )
            if created:
                added += 1
        return {"pairs": len(pairs), "added": added}

    def decay(
        self,
        *,
        stale_days: float = 90.0,
        min_importance: float = 0.7,
        strength_factor: float = 0.95,
    ) -> dict:
        """遗忘：长期未访问且不重要的记忆归档，其余缓慢衰减。"""
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT id, importance, strength, access_count, last_accessed_at, created_at "
                "FROM memories WHERE user_id = ? AND scope = 'long_term' AND status = 'active'",
                (self.user_id,),
            ).fetchall()

        now = _now()
        archived = 0
        updates: list[tuple[str, float, str]] = []
        for row in rows:
            age_days = _days_since(row["last_accessed_at"] or row["created_at"], now)
            if (
                age_days > stale_days
                and int(row["access_count"]) == 0
                and float(row["importance"]) < min_importance
            ):
                archived += 1
                updates.append(("archived", float(row["strength"]), row["id"]))
            else:
                updates.append(
                    ("active", max(0.1, float(row["strength"]) * strength_factor), row["id"])
                )

        if updates:
            with self.db.connect() as conn:
                conn.executemany(
                    "UPDATE memories SET status = ?, strength = ? WHERE id = ?", updates
                )
        return {"archived": archived, "checked": len(rows)}

    def list_memories(
        self,
        *,
        status: str = "active",
        kind: str | None = None,
        limit: int = 100,
    ) -> list[dict]:
        sql = (
            "SELECT id, scope, kind, content, importance, strength, access_count, "
            "       last_accessed_at, created_at, source_ref, status "
            "FROM memories WHERE user_id = ? AND status = ?"
        )
        params: list[Any] = [self.user_id, status]
        if kind:
            sql += " AND kind = ?"
            params.append(kind)
        sql += " ORDER BY created_at DESC LIMIT ?"
        params.append(max(1, min(limit, 500)))
        with self.db.connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [dict(row) for row in rows]

    def stats(self) -> dict:
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT scope, status, COUNT(*) AS count FROM memories "
                "WHERE user_id = ? GROUP BY scope, status",
                (self.user_id,),
            ).fetchall()
        return {f"{row['scope']}:{row['status']}": row["count"] for row in rows}
