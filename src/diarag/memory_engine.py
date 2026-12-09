"""AI Memory Engine：自动提取、去重、整合和冲突消解长期记忆。

设计取舍：

- 默认走启发式规则（不需要 LLM、不花钱），在导入和会话整理后自动运行；
- `use_llm=True` 且配置了模型时，提取和整合可以交给 LLM，失败自动回退到规则；
- 所有写入都落回 `memories`，通过 `subject` / `value` / `superseded_by` 记录冲突关系。
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from difflib import SequenceMatcher
from typing import Any

import numpy as np

from .db import Database
from .embedder import Embedder
from .memory import MemoryStore, _content_hash, _now_iso

ALLOWED_KINDS = {"fact", "preference", "decision", "note"}
DEFAULT_ACTIONS = ("extract", "conflicts", "dedupe", "consolidate")

_CODE_FENCE_RE = re.compile(r"```.*?```", re.S)
_SENTENCE_RE = re.compile(r"[^。！？!?\n]+")
_QUESTION_RE = re.compile(
    r"(怎么|如何|为什么|为啥|是否|能不能|可不可以|有没有|哪一个|哪些|吗|呢|请教)"
)
_BAD_FACT_RE = re.compile(r"(不知道|不确定|没想好|随便|无所谓|猜|可能吧)")
_REQUEST_PREFIXES = (
    "帮我",
    "请帮",
    "麻烦",
    "你能",
    "能否",
    "可以帮",
    "怎么",
    "如何",
    "我想问",
    "问一下",
)
_THIRD_PARTY_PREFIXES = ("我建议", "我认为", "我推荐", "我觉得", "我会", "我可以", "我来")

_INSTRUCTION_RE = re.compile(r"(记住|记一下|以后|下次|默认|务必|必须|不要|别再|千万)")
_DECISION_RE = re.compile(
    r"(决定|约定|确定下来|统一|采用|选用|选择|改成|改为|换成|以后就|定下来|最终用)"
)
_PREFERENCE_RE = re.compile(
    r"我(?:们)?[^。；;，,\n]{0,8}"
    r"(?:喜欢|偏好|习惯|不喜欢|讨厌|希望|要求|倾向于|一般用|通常用|平时用|常用|用的是|现在用)"
)
_FACT_RE = re.compile(
    r"我(?:们)?(?:的)?[^。；;，,\n]{0,12}"
    r"(?:是|在|有|负责|从事|住在|用的|用的是|部署在|跑在)"
)

_SUBJECT_VALUE_RE = re.compile(
    r"(?P<subject>[一-龥A-Za-z][一-龥A-Za-z0-9_\-]{1,15}?)"
    r"\s*(?:现在|目前|已经|后来|统一|默认)?\s*"
    r"(?:改?用|采用|使用|设为|改成|改为|换成|是|为)\s*"
    r"(?P<value>[一-龥A-Za-z0-9_\-./+]{1,30})"
)
_SUBJECT_STRIP_RE = re.compile(
    r"^(?:我们|我|你|平时|通常|一般|现在|目前|以后|下次|默认|统一|建议|决定|约定)+"
)
_SUBJECT_BLOCK_WORDS = (
    "决定",
    "约定",
    "统一",
    "以后",
    "现在",
    "目前",
    "平时",
    "通常",
    "一般",
    "建议",
    "喜欢",
    "希望",
)
_SUBJECT_STOPWORDS = {"我", "我们", "你", "你们", "他", "她", "它", "这个", "那个", "这", "那"}
_VALUE_STOPWORDS = {"这个", "那个", "一下", "什么", "东西"}

_IMPORTANCE = {"note": 0.85, "decision": 0.8, "preference": 0.7, "fact": 0.55}
_MAX_COMPARE = 2000


@dataclass(frozen=True)
class ExtractedMemory:
    content: str
    kind: str
    importance: float
    subject: str | None = None
    value: str | None = None
    confidence: float = 0.6


def _norm_text(text: str) -> str:
    return re.sub(r"\s+", "", text.strip().lower())


def _tokens(text: str) -> set[str]:
    lowered = text.lower()
    words = set(re.findall(r"[a-z0-9_]+", lowered))
    chars = re.findall(r"[一-鿿]", lowered)
    words.update(chars)
    words.update("".join(pair) for pair in zip(chars, chars[1:]))
    return words


def _text_similarity(a: str, b: str) -> float:
    if not a or not b:
        return 0.0
    return SequenceMatcher(None, a, b).ratio()


def _clean_subject(subject: str) -> str | None:
    value = _SUBJECT_STRIP_RE.sub("", subject.strip())
    value = value.lstrip("的").strip(" 　，,。.;；:：")
    if len(value) < 2 or value in _SUBJECT_STOPWORDS:
        return None
    if any(word in value for word in _SUBJECT_BLOCK_WORDS):
        return None
    return value


def _subject_value(sentence: str) -> tuple[str | None, str | None]:
    match = _SUBJECT_VALUE_RE.search(sentence)
    if match is None:
        return None, None
    subject = _clean_subject(match.group("subject"))
    value = match.group("value").strip(" 　，,。.;；:：的了吧呢")
    value = value.lstrip("的是").strip()
    if subject is None or len(value) < 2 or value in _VALUE_STOPWORDS:
        return None, None
    return subject, value


def _classify(sentence: str) -> str | None:
    if _DECISION_RE.search(sentence):
        return "decision"
    if _INSTRUCTION_RE.search(sentence):
        return "note"
    if _PREFERENCE_RE.search(sentence):
        return "preference"
    if _FACT_RE.search(sentence):
        return "fact"
    return None


def extract_candidates(text: str, *, limit: int = 3) -> list[ExtractedMemory]:
    """从一段用户消息里提取值得长期保留的陈述（启发式，不调用 LLM）。"""
    text = _CODE_FENCE_RE.sub(" ", text)
    candidates: list[ExtractedMemory] = []
    seen: set[str] = set()

    for raw in _SENTENCE_RE.findall(text):
        sentence = raw.strip(" \t\r\n-*•·，,；;：:")
        if not sentence or not (6 <= len(sentence) <= 160):
            continue
        if "？" in raw or "?" in raw:
            continue
        if _QUESTION_RE.search(sentence) or _BAD_FACT_RE.search(sentence):
            continue
        if sentence.startswith(_REQUEST_PREFIXES) or sentence.startswith(_THIRD_PARTY_PREFIXES):
            continue

        kind = _classify(sentence)
        if kind is None:
            continue
        subject, value = _subject_value(sentence)
        key = _norm_text(sentence)
        if key in seen:
            continue
        seen.add(key)

        importance = _IMPORTANCE[kind]
        if "重要" in sentence or "务必" in sentence:
            importance = min(1.0, importance + 0.05)
        candidates.append(
            ExtractedMemory(
                content=sentence,
                kind=kind,
                importance=importance,
                subject=subject,
                value=value,
            )
        )
        if len(candidates) >= limit:
            break
    return candidates


class MemoryEngine:
    """四件事：提取、冲突消解、去重、整合。"""

    def __init__(
        self,
        db: Database,
        embedder: Embedder,
        memory: MemoryStore | None = None,
        *,
        llm: Any | None = None,
        user_id: str = "local",
        dedupe_threshold: float = 0.92,
        consolidate_threshold: float = 0.80,
    ):
        self.db = db
        self.embedder = embedder
        self.memory = memory or MemoryStore(db, embedder, user_id=user_id)
        self.llm = llm
        self.user_id = user_id
        self.dedupe_threshold = min(1.0, max(0.5, float(dedupe_threshold)))
        self.consolidate_threshold = min(
            self.dedupe_threshold, max(0.5, float(consolidate_threshold))
        )

    # ------------------------------------------------------------------ run

    def run(
        self,
        *,
        source: str = "imported",
        session_id: str | None = None,
        use_llm: bool = False,
        limit: int = 200,
        actions: list[str] | tuple[str, ...] | None = None,
        reprocess: bool = False,
    ) -> dict:
        source = (source or "imported").strip().lower()
        if source not in {"imported", "session", "all"}:
            raise ValueError("source 只能是 imported / session / all")
        if source in {"session", "all"} and not session_id:
            raise ValueError("source 为 session/all 时必须提供 session_id")

        selected = tuple(actions or DEFAULT_ACTIONS)
        unknown = [action for action in selected if action not in DEFAULT_ACTIONS]
        if unknown:
            raise ValueError(f"不支持的 action: {', '.join(unknown)}")

        result: dict[str, Any] = {"source": source, "session_id": session_id}
        if "extract" in selected:
            result["extract"] = self.extract(
                source=source,
                session_id=session_id,
                use_llm=use_llm,
                limit=limit,
                reprocess=reprocess,
            )
        # 冲突先于合并：避免把「数据库用 MySQL / PostgreSQL」这类矛盾值合并掉
        if "conflicts" in selected:
            result["conflicts"] = self.resolve_conflicts()
        if "dedupe" in selected:
            result["dedupe"] = self.deduplicate(use_llm=use_llm)
        if "consolidate" in selected:
            result["consolidate"] = self.consolidate(use_llm=use_llm)
        result["active"] = self.memory.stats().get("long_term:active", 0)
        return result

    # -------------------------------------------------------------- extract

    def extract(
        self,
        *,
        source: str = "imported",
        session_id: str | None = None,
        use_llm: bool = False,
        limit: int = 200,
        reprocess: bool = False,
    ) -> dict:
        rows = self._fetch_unprocessed(
            source, session_id=session_id, limit=limit, reprocess=reprocess
        )
        stats = {
            "messages_scanned": len(rows),
            "candidates": 0,
            "added": 0,
            "duplicates": 0,
            "conflicts": 0,
            "llm_used": False,
        }
        if not rows:
            return stats

        texts = [row["content"] for row in rows]
        per_message: list[list[ExtractedMemory]] | None = None
        if use_llm and self.llm is not None and getattr(self.llm, "configured", False):
            llm_results = self._llm_extract(texts)
            stats["llm_used"] = any(llm_results)
            if stats["llm_used"]:
                # LLM 没给的条目继续用规则兜底，避免漏掉整段消息
                per_message = [
                    candidates or extract_candidates(text)
                    for candidates, text in zip(llm_results, texts, strict=True)
                ]
        if per_message is None:
            per_message = [extract_candidates(text) for text in texts]

        flat: list[tuple[int, ExtractedMemory]] = []
        for index, candidates in enumerate(per_message):
            for candidate in candidates:
                flat.append((index, candidate))
        stats["candidates"] = len(flat)
        if not flat:
            self._mark_seen(rows)
            return stats

        vectors = self.embedder.embed_documents([candidate.content for _, candidate in flat])
        for (index, candidate), vector in zip(flat, vectors, strict=True):
            row = rows[index]
            memory_id, created = self.memory.add_long_term(
                candidate.content,
                kind=candidate.kind,
                importance=candidate.importance,
                source_ref=row["source_ref"],
                session_id=session_id if row["source_ref"].startswith("turn:") else None,
                subject=candidate.subject,
                value=candidate.value,
                confidence=candidate.confidence,
                embedding=vector,
            )
            if not created:
                stats["duplicates"] += 1
                continue
            stats["added"] += 1
            if candidate.subject and candidate.value:
                with self.db.connect() as conn:
                    replaced = conn.execute(
                        "SELECT COUNT(*) AS c FROM memories WHERE superseded_by = ?",
                        (memory_id,),
                    ).fetchone()["c"]
                stats["conflicts"] += int(replaced)
        self._mark_seen(rows)
        return stats

    @staticmethod
    def _seen_clause(alias: str, prefix: str) -> str:
        return (
            "  AND NOT EXISTS (SELECT 1 FROM memory_seen seen "
            "                  WHERE seen.user_id = ? "
            f"                    AND seen.source_ref = ('{prefix}:' || {alias}.id)) "
        )

    def _fetch_unprocessed(
        self,
        source: str,
        *,
        session_id: str | None,
        limit: int,
        reprocess: bool = False,
    ) -> list[dict]:
        rows: list[dict] = []
        limit = max(1, min(int(limit), 2000))
        with self.db.connect() as conn:
            if source in {"imported", "all"}:
                seen_sql = "" if reprocess else self._seen_clause("m", "msg")
                params: list = [self.user_id, self.user_id]
                if not reprocess:
                    params.append(self.user_id)
                params.append(limit)
                messages = conn.execute(
                    "SELECT m.id, m.content, m.created_at FROM messages m "
                    "JOIN conversations c ON c.id = m.conversation_id "
                    "WHERE m.user_id = ? AND c.user_id = ? AND m.role = 'user' "
                    "  AND m.on_active_path = 1 "
                    + seen_sql
                    + "ORDER BY m.created_at ASC, m.id ASC LIMIT ?",
                    params,
                ).fetchall()
                rows.extend({**dict(row), "source_ref": f"msg:{row['id']}"} for row in messages)
            if source in {"session", "all"} and session_id:
                seen_sql = "" if reprocess else self._seen_clause("t", "turn")
                params = [session_id, self.user_id]
                if not reprocess:
                    params.append(self.user_id)
                params.append(limit)
                turns = conn.execute(
                    "SELECT t.id, t.content, t.created_at FROM session_turns t "
                    "JOIN sessions s ON s.id = t.session_id "
                    "WHERE t.session_id = ? AND s.user_id = ? AND t.role = 'user' "
                    + seen_sql
                    + "ORDER BY t.created_at ASC, t.id ASC LIMIT ?",
                    params,
                ).fetchall()
                rows.extend({**dict(row), "source_ref": f"turn:{row['id']}"} for row in turns)
        return rows[:limit]

    def _mark_seen(self, rows: list[dict]) -> None:
        if not rows:
            return
        now = _now_iso()
        with self.db.connect() as conn:
            conn.executemany(
                "INSERT OR IGNORE INTO memory_seen (user_id, source_ref, created_at) "
                "VALUES (?, ?, ?)",
                [(self.user_id, row["source_ref"], now) for row in rows],
            )

    def _llm_extract(self, texts: list[str]) -> list[list[ExtractedMemory]]:
        results: list[list[ExtractedMemory]] = [[] for _ in texts]
        batch_size = 8
        for start in range(0, len(texts), batch_size):
            batch = texts[start : start + batch_size]
            numbered = "\n".join(f"{index + 1}. {text[:500]}" for index, text in enumerate(batch))
            prompt = (
                "从下面的用户消息里提取值得长期记住的信息（事实、偏好、决定、约定）。\n"
                "忽略提问、寒暄、一次性任务和助手口吻的建议。\n"
                "只输出 JSON 数组，每项包含：message_index（从 1 开始）、content（一句独立成立的陈述）、"
                "kind（fact/preference/decision/note）、importance（0-1）、subject（可空）、value（可空）。\n"
                "没有可提取内容时输出 []。\n\n" + numbered
            )
            try:
                response = self.llm.chat(
                    [
                        {"role": "system", "content": "你是严格的记忆提取器，只输出 JSON。"},
                        {"role": "user", "content": prompt},
                    ],
                    temperature=0.0,
                    max_tokens=800,
                )
                payload = self._parse_json_array(response.get("content") or "")
            except Exception:  # noqa: BLE001 - LLM 失败时回退到规则提取
                continue
            for item in payload:
                try:
                    index = int(item.get("message_index", 0)) - 1
                    content = str(item.get("content", "")).strip()
                    kind = str(item.get("kind", "fact")).strip().lower()
                except (TypeError, ValueError):
                    continue
                if index < 0 or index >= len(batch) or not content:
                    continue
                if kind not in ALLOWED_KINDS:
                    kind = "fact"
                try:
                    importance = min(1.0, max(0.0, float(item.get("importance", 0.6))))
                except (TypeError, ValueError):
                    importance = 0.6
                subject = item.get("subject")
                value = item.get("value")
                results[start + index].append(
                    ExtractedMemory(
                        content=content[:200],
                        kind=kind,
                        importance=importance,
                        subject=str(subject).strip() if subject else None,
                        value=str(value).strip() if value else None,
                        confidence=0.85,
                    )
                )
        return results

    @staticmethod
    def _parse_json_array(text: str) -> list[dict]:
        text = text.strip()
        if text.startswith("```"):
            text = re.sub(r"^```[a-zA-Z]*\s*", "", text)
            text = re.sub(r"\s*```$", "", text)
        start = text.find("[")
        end = text.rfind("]")
        if start < 0 or end <= start:
            return []
        data = json.loads(text[start : end + 1])
        return [item for item in data if isinstance(item, dict)]

    # --------------------------------------------------------- dedupe/merge

    def deduplicate(self, *, use_llm: bool = False) -> dict:
        return self._cluster_merge(
            threshold=self.dedupe_threshold,
            mode="dedupe",
            use_llm=use_llm,
        )

    def consolidate(self, *, use_llm: bool = False) -> dict:
        return self._cluster_merge(
            threshold=self.consolidate_threshold,
            mode="consolidate",
            use_llm=use_llm,
        )

    def _load_active(self) -> list[dict]:
        # 只比较最近的若干条，避免 O(n²) 在超大记忆库上失控
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT id, content, kind, subject, value, embedding, embedding_dim, "
                "       embedding_model, importance, access_count, created_at "
                "FROM memories WHERE user_id = ? AND scope = 'long_term' "
                "  AND status = 'active' AND embedding IS NOT NULL "
                "ORDER BY created_at DESC LIMIT ?",
                (self.user_id, _MAX_COMPARE),
            ).fetchall()
        loaded: list[dict] = []
        for row in rows:
            vector = np.frombuffer(row["embedding"], dtype=np.float32)
            if (
                int(row["embedding_dim"] or 0) != self.embedder.dim
                or row["embedding_model"] != self.embedder.name
                or vector.size != self.embedder.dim
            ):
                continue
            item = dict(row)
            item["vector"] = vector
            item["norm"] = _norm_text(row["content"])
            item["tokens"] = _tokens(row["content"])
            loaded.append(item)
        return loaded

    def _cluster_merge(self, *, threshold: float, mode: str, use_llm: bool) -> dict:
        rows = self._load_active()
        count = len(rows)
        if count < 2:
            return {"checked": count, "groups": 0, "merged": 0, "updated": 0}

        parent = list(range(count))

        def find(index: int) -> int:
            while parent[index] != index:
                parent[index] = parent[parent[index]]
                index = parent[index]
            return index

        def union(left: int, right: int) -> None:
            root_left, root_right = find(left), find(right)
            if root_left != root_right:
                parent[root_right] = root_left

        for i in range(count):
            for j in range(i + 1, count):
                left, right = rows[i], rows[j]
                # 同一 subject 的不同取值是冲突，不是重复，不能合并
                if (
                    left["subject"]
                    and left["subject"] == right["subject"]
                    and left["value"] != right["value"]
                ):
                    continue
                cosine = float(left["vector"] @ right["vector"])
                if cosine < 0.45:
                    jaccard = len(left["tokens"] & right["tokens"]) / max(
                        1, len(left["tokens"] | right["tokens"])
                    )
                    if jaccard < 0.35:
                        continue
                similarity = max(cosine, _text_similarity(left["norm"], right["norm"]))
                if similarity >= threshold:
                    union(i, j)

        groups: dict[int, list[int]] = {}
        for index in range(count):
            groups.setdefault(find(index), []).append(index)

        merged = 0
        updated = 0
        now = _now_iso()
        for members in groups.values():
            if len(members) < 2:
                continue
            cluster = [rows[index] for index in members]
            cluster.sort(
                key=lambda item: (
                    float(item["importance"]),
                    len(item["content"]),
                    item["created_at"],
                ),
                reverse=True,
            )
            canonical = cluster[0]
            others = cluster[1:]
            total_access = sum(int(item["access_count"]) for item in cluster)
            importance = max(float(item["importance"]) for item in cluster)

            if mode == "dedupe":
                with self.db.connect() as conn:
                    conn.execute(
                        "UPDATE memories SET importance = MAX(importance, ?), "
                        "access_count = ?, updated_at = ? WHERE id = ?",
                        (importance, total_access, now, canonical["id"]),
                    )
                    conn.executemany(
                        "UPDATE memories SET status = 'duplicate', superseded_by = ?, "
                        "updated_at = ? WHERE id = ?",
                        [(canonical["id"], now, item["id"]) for item in others],
                    )
                merged += len(others)
                continue

            contents = [item["content"] for item in cluster]
            merged_content = None
            if use_llm and self.llm is not None and getattr(self.llm, "configured", False):
                merged_content = self._llm_merge(contents)
            if not merged_content:
                merged_content = self._join_unique(contents)
            if not merged_content or merged_content == canonical["content"]:
                # 没有可合并的新内容时，退化为去重，避免重复记录一直留在 active
                with self.db.connect() as conn:
                    conn.execute(
                        "UPDATE memories SET importance = MAX(importance, ?), "
                        "access_count = ?, updated_at = ? WHERE id = ?",
                        (importance, total_access, now, canonical["id"]),
                    )
                    conn.executemany(
                        "UPDATE memories SET status = 'duplicate', superseded_by = ?, "
                        "updated_at = ? WHERE id = ?",
                        [(canonical["id"], now, item["id"]) for item in others],
                    )
                merged += len(others)
                continue
            vector = self.embedder.embed_documents([merged_content])[0]
            with self.db.connect() as conn:
                conn.execute(
                    "UPDATE memories SET content = ?, content_hash = ?, embedding = ?, "
                    "embedding_dim = ?, embedding_model = ?, importance = ?, "
                    "access_count = ?, merged_from = ?, updated_at = ? WHERE id = ?",
                    (
                        merged_content,
                        _content_hash(str(canonical["kind"]), merged_content),
                        np.asarray(vector, dtype=np.float32).tobytes(),
                        self.embedder.dim,
                        self.embedder.name,
                        importance,
                        total_access,
                        json.dumps([item["id"] for item in cluster], ensure_ascii=False),
                        now,
                        canonical["id"],
                    ),
                )
                conn.executemany(
                    "UPDATE memories SET status = 'merged', superseded_by = ?, "
                    "updated_at = ? WHERE id = ?",
                    [(canonical["id"], now, item["id"]) for item in others],
                )
            merged += len(others)
            updated += 1

        return {
            "checked": count,
            "groups": sum(1 for members in groups.values() if len(members) > 1),
            "merged": merged,
            "updated": updated,
        }

    def _join_unique(self, contents: list[str]) -> str | None:
        seen: set[str] = set()
        sentences: list[str] = []
        for content in contents:
            for sentence in _SENTENCE_RE.findall(content):
                cleaned = sentence.strip()
                key = _norm_text(cleaned)
                if len(cleaned) < 2 or key in seen:
                    continue
                seen.add(key)
                sentences.append(cleaned)
        if len(sentences) < 2:
            return None
        merged = "；".join(sentences)
        if len(merged) > 600:
            merged = merged[:599] + "…"
        return merged

    def _llm_merge(self, contents: list[str]) -> str | None:
        prompt = (
            "把下面几条记忆合并成一条简洁、稳定、可独立理解的中文记忆。\n"
            "保留共同事实，去掉重复；如果互相矛盾，保留最新的说法。只输出合并后的句子。\n\n"
            + "\n".join(f"- {content}" for content in contents[:8])
        )
        try:
            response = self.llm.chat(
                [
                    {"role": "system", "content": "你是记忆整理器，只输出一句话。"},
                    {"role": "user", "content": prompt},
                ],
                temperature=0.0,
                max_tokens=200,
            )
        except Exception:  # noqa: BLE001
            return None
        text = (response.get("content") or "").strip().strip("\"'“”")
        if not text or len(text) > 600:
            return None
        return text

    # ------------------------------------------------------------- conflicts

    def resolve_conflicts(self) -> dict:
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT id, kind, subject, value, confidence, created_at, importance "
                "FROM memories WHERE user_id = ? AND scope = 'long_term' "
                "  AND status = 'active' AND subject IS NOT NULL AND value IS NOT NULL "
                "ORDER BY created_at ASC",
                (self.user_id,),
            ).fetchall()

        groups: dict[str, list[Any]] = {}
        for row in rows:
            groups.setdefault(row["subject"], []).append(row)

        superseded = 0
        rescan = 0
        now = _now_iso()
        for members in groups.values():
            if len({member["value"] for member in members}) < 2:
                continue
            rescan += 1
            winner = max(
                members,
                key=lambda item: (item["created_at"], float(item["confidence"])),
            )
            losers = [item for item in members if item["id"] != winner["id"]]
            if not losers:
                continue
            with self.db.connect() as conn:
                conn.executemany(
                    "UPDATE memories SET status = 'superseded', superseded_by = ?, "
                    "updated_at = ? WHERE id = ?",
                    [(winner["id"], now, item["id"]) for item in losers],
                )
            superseded += len(losers)
        return {"groups": rescan, "superseded": superseded}
