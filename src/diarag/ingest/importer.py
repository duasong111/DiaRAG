"""导入编排：识别来源、幂等 upsert、切片和嵌入。"""

from __future__ import annotations

import hashlib
import json
import re
import time
import zipfile
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

from ..chunker import chunk_qa_pair
from ..db import Database, bump_cache_version, bump_chunks_version
from ..embedder import Embedder
from ..models import ParsedConversation, ParsedMessage, ParsedQAPair
from .chatgpt import (
    ExportFormatError,
    iter_export_conversations,
    parse_conversation,
)
from .grok import (
    GROK_BACKEND_JSON,
    iter_grok_conversations,
    parse_grok_conversation,
)

ProgressFn = Callable[["ImportReport"], None]


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _stable_id(*parts: object) -> str:
    digest = hashlib.sha256()
    for part in parts:
        digest.update(str(part).encode("utf-8"))
        digest.update(b"\x1f")
    return digest.hexdigest()[:32]


_CHATGPT_FILE_RE = re.compile(r"^conversations(?:-\d+)?\.json$")


def detect_export_source(path: str | Path) -> str | None:
    """根据文件内容判断是 ChatGPT 还是 Grok 导出，判断不了返回 None。"""
    p = Path(path)
    if not p.exists():
        return None
    suffix = p.suffix.lower()
    if suffix == ".zip":
        try:
            with zipfile.ZipFile(p) as zf:
                leaves = {
                    info.filename.rsplit("/", 1)[-1] for info in zf.infolist() if not info.is_dir()
                }
        except (OSError, zipfile.BadZipFile):
            return None
        if GROK_BACKEND_JSON in leaves:
            return "grok"
        if "conversations.json" in leaves or any(_CHATGPT_FILE_RE.match(name) for name in leaves):
            return "chatgpt"
        return None
    if suffix == ".json":
        try:
            with p.open("rb") as handle:
                head = handle.read(65536).lstrip(b"\xef\xbb\xbf \t\r\n")
        except OSError:
            return None
        if head.startswith(b"{"):
            return "grok" if b'"conversations"' in head else None
        if head.startswith(b"["):
            return "chatgpt"
    return None


@dataclass
class ImportReport:
    conversations_seen: int = 0
    conversations_imported: int = 0
    conversations_skipped: int = 0
    messages: int = 0
    qa_pairs: int = 0
    chunks: int = 0
    memories_added: int = 0
    errors: list[str] = field(default_factory=list)
    duration_sec: float = 0.0
    finished_at: str | None = None
    source: str | None = None

    def to_dict(self) -> dict:
        return asdict(self)


class Importer:
    def __init__(
        self,
        db: Database,
        embedder: Embedder,
        *,
        user_id: str = "local",
        max_json_bytes: int = 4 * 1024 * 1024 * 1024,
        chunk_max_chars: int = 1200,
        chunk_overlap: int = 200,
        embed_batch_size: int = 32,
    ):
        self.db = db
        self.embedder = embedder
        self.user_id = user_id
        self.max_json_bytes = max_json_bytes
        self.chunk_max_chars = chunk_max_chars
        self.chunk_overlap = chunk_overlap
        self.embed_batch_size = max(1, embed_batch_size)

    def import_path(
        self,
        path: str | Path,
        *,
        user_id: str | None = None,
        source: str = "auto",
        progress: ProgressFn | None = None,
    ) -> ImportReport:
        user = user_id or self.user_id
        report = ImportReport()
        started = time.perf_counter()
        imported_any = False

        effective_source = (source or "auto").strip().lower() or "auto"
        if effective_source != "grok":
            detected = detect_export_source(path)
            if detected is not None:
                effective_source = detected
        if effective_source == "grok":
            raw_iter = iter_grok_conversations(path, max_json_bytes=self.max_json_bytes)
            parser = parse_grok_conversation
        else:
            raw_iter = iter_export_conversations(path, max_json_bytes=self.max_json_bytes)
            parser = parse_conversation
        report.source = effective_source

        for raw in raw_iter:
            report.conversations_seen += 1
            label = (
                raw.get("conversation_id")
                or (raw.get("conversation") or {}).get("id")
                or raw.get("id")
                or "?"
            )
            try:
                conversation = parser(raw, source=effective_source)
                if not conversation.qa_pairs:
                    report.conversations_skipped += 1
                else:
                    chunk_count = self._store_conversation(conversation, user, effective_source)
                    if chunk_count is None:
                        report.conversations_skipped += 1
                    else:
                        imported_any = True
                        report.conversations_imported += 1
                        report.messages += len(conversation.messages)
                        report.qa_pairs += len(conversation.qa_pairs)
                        report.chunks += chunk_count
            except ExportFormatError:
                raise
            except Exception as exc:  # noqa: BLE001 - 单个会话失败不应中断整包
                report.errors.append(f"{label}: {exc}")
            if progress is not None:
                progress(report)
        if imported_any:
            with self.db.connect() as conn:
                bump_chunks_version(conn)

        report.duration_sec = round(time.perf_counter() - started, 3)
        report.finished_at = _now_iso()
        return report

    def import_many(
        self,
        paths: list[str | Path],
        *,
        user_id: str | None = None,
        source: str = "auto",
        progress: ProgressFn | None = None,
    ) -> ImportReport:
        total = ImportReport()
        started = time.perf_counter()
        for path in paths:
            report = self.import_path(path, user_id=user_id, source=source, progress=progress)
            total.conversations_seen += report.conversations_seen
            total.conversations_imported += report.conversations_imported
            total.conversations_skipped += report.conversations_skipped
            total.messages += report.messages
            total.qa_pairs += report.qa_pairs
            total.chunks += report.chunks
            total.memories_added += report.memories_added
            total.errors.extend(report.errors)
            if total.source is None:
                total.source = report.source
            elif report.source != total.source:
                total.source = "mixed"
        total.duration_sec = round(time.perf_counter() - started, 3)
        total.finished_at = _now_iso()
        return total

    def store_qa_pair(
        self,
        question: str,
        answer: str,
        *,
        source: str = "mcp",
        as_of: str | None = None,
        title: str | None = None,
        user_id: str | None = None,
    ) -> dict:
        """把一轮问答直接写进知识库（切片 + 嵌入），供检索使用。

        以问答内容哈希作为稳定 ID：同样的内容重复写入会被跳过，回答变化则覆盖旧记录。
        """
        question = (question or "").strip()
        answer = (answer or "").strip()
        if not question or not answer:
            raise ValueError("question 和 answer 都不能为空")
        user = user_id or self.user_id
        now = as_of or _now_iso()
        digest = hashlib.sha1(f"{question}\n{answer}".encode()).hexdigest()
        conversation = ParsedConversation(
            source=source,
            source_conv_id=f"qa-{digest[:16]}",
            title=(title or question[:40]).strip(),
            model=None,
            created_at=now,
            updated_at=now,
            messages=[
                ParsedMessage(
                    node_id="q",
                    parent_id=None,
                    role="user",
                    text=question,
                    created_at=now,
                ),
                ParsedMessage(
                    node_id="a",
                    parent_id="q",
                    role="assistant",
                    text=answer,
                    created_at=now,
                ),
            ],
            qa_pairs=[
                ParsedQAPair(
                    question=question,
                    answer=answer,
                    question_msg_id="q",
                    answer_msg_id="a",
                    as_of=now,
                    created_at=now,
                )
            ],
            raw_hash=digest,
            metadata={"origin": source},
        )
        chunk_count = self._store_conversation(conversation, user, source)
        conv_id = _stable_id("conv", user, source, conversation.source_conv_id)
        if chunk_count:
            with self.db.connect() as conn:
                bump_chunks_version(conn)
        return {
            "conversation_id": conv_id,
            "chunks": chunk_count or 0,
            "stored": chunk_count is not None,
        }

    # ------------------------------------------------------------------ store

    def _store_conversation(
        self, conversation: ParsedConversation, user_id: str, source: str
    ) -> int | None:
        conv_id = _stable_id("conv", user_id, source, conversation.source_conv_id)

        with self.db.connect() as conn:
            existing = conn.execute(
                "SELECT content_hash FROM conversations "
                "WHERE user_id = ? AND source = ? AND source_conv_id = ?",
                (user_id, source, conversation.source_conv_id),
            ).fetchone()
        if existing is not None and existing["content_hash"] == conversation.raw_hash:
            return None

        # 先在事务外完成切片和向量化，缩短写锁持有时间
        qa_rows: list[tuple] = []
        chunk_meta: list[tuple] = []
        for qa in conversation.qa_pairs:
            qa_id = _stable_id("qa", conv_id, qa.answer_msg_id or "", qa.question)
            qa_rows.append(
                (
                    qa_id,
                    conv_id,
                    user_id,
                    qa.question_msg_id,
                    qa.answer_msg_id,
                    qa.question,
                    qa.answer,
                    qa.as_of,
                    qa.created_at or _now_iso(),
                )
            )
            for draft in chunk_qa_pair(
                qa,
                title=conversation.title,
                max_chars=self.chunk_max_chars,
                overlap=self.chunk_overlap,
            ):
                chunk_meta.append(
                    (
                        _stable_id("chunk", qa_id, draft.ordinal, draft.text),
                        qa_id,
                        conv_id,
                        user_id,
                        draft.ordinal,
                        draft.text,
                        draft.char_count,
                    )
                )

        vectors: list[np.ndarray] = []
        texts = [row[5] for row in chunk_meta]
        for start in range(0, len(texts), self.embed_batch_size):
            vectors.extend(
                self.embedder.embed_documents(texts[start : start + self.embed_batch_size])
            )

        message_rows = [
            (
                _stable_id("msg", conv_id, message.node_id),
                conv_id,
                user_id,
                message.node_id,
                message.parent_id,
                message.role,
                message.text,
                message.created_at,
                message.model,
                1,
                hashlib.sha1(message.text.encode("utf-8")).hexdigest(),
            )
            for message in conversation.messages
        ]

        imported_at = _now_iso()
        with self.db.connect() as conn:
            self._delete_conversation(conn, conv_id)
            conn.execute(
                "INSERT INTO conversations "
                "(id, user_id, source, source_conv_id, title, model, created_at, "
                " updated_at, imported_at, content_hash, metadata_json) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    conv_id,
                    user_id,
                    source,
                    conversation.source_conv_id,
                    conversation.title,
                    conversation.model,
                    conversation.created_at,
                    conversation.updated_at,
                    imported_at,
                    conversation.raw_hash,
                    json.dumps(conversation.metadata, ensure_ascii=False),
                ),
            )
            if message_rows:
                conn.executemany(
                    "INSERT INTO messages "
                    "(id, conversation_id, user_id, source_msg_id, parent_id, role, "
                    " content, created_at, model, on_active_path, content_hash) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    message_rows,
                )
            if qa_rows:
                conn.executemany(
                    "INSERT INTO qa_pairs "
                    "(id, conversation_id, user_id, question_msg_id, answer_msg_id, "
                    " question, answer, as_of, created_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    qa_rows,
                )
            if chunk_meta:
                chunk_rows = [
                    (
                        chunk_id,
                        qa_id,
                        conv_id,
                        user_id,
                        ordinal,
                        text,
                        np.asarray(vector, dtype=np.float32).tobytes(),
                        self.embedder.dim,
                        self.embedder.name,
                        char_count,
                        imported_at,
                    )
                    for (
                        chunk_id,
                        qa_id,
                        conv_id,
                        user_id,
                        ordinal,
                        text,
                        char_count,
                    ), vector in zip(chunk_meta, vectors)
                ]
                conn.executemany(
                    "INSERT INTO chunks "
                    "(id, qa_pair_id, conversation_id, user_id, ordinal, text, "
                    " embedding, embedding_dim, embedding_model, char_count, created_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    chunk_rows,
                )
                conn.executemany(
                    "INSERT INTO chunks_fts (chunk_id, text) VALUES (?, ?)",
                    [(row[0], row[5]) for row in chunk_meta],
                )

        return len(chunk_meta)

    @staticmethod
    def _delete_conversation(conn, conv_id: str) -> None:
        rows = conn.execute(
            "SELECT id FROM chunks WHERE conversation_id = ?", (conv_id,)
        ).fetchall()
        chunk_ids = [row["id"] for row in rows]
        for start in range(0, len(chunk_ids), 500):
            batch = chunk_ids[start : start + 500]
            placeholders = ",".join("?" for _ in batch)
            conn.execute(f"DELETE FROM chunks_fts WHERE chunk_id IN ({placeholders})", batch)
        conn.execute("DELETE FROM chunks WHERE conversation_id = ?", (conv_id,))
        # 会话被重新导入时，引用它问答的缓存条目也失效
        qa_ids = [
            row["id"]
            for row in conn.execute(
                "SELECT id FROM qa_pairs WHERE conversation_id = ?", (conv_id,)
            ).fetchall()
        ]
        removed_cache = 0
        for start in range(0, len(qa_ids), 500):
            batch = qa_ids[start : start + 500]
            placeholders = ",".join("?" for _ in batch)
            removed_cache += conn.execute(
                f"DELETE FROM answer_cache "
                f"WHERE source_kind = 'imported' AND source_ref IN ({placeholders})",
                batch,
            ).rowcount
        if removed_cache:
            bump_cache_version(conn)
        conn.execute("DELETE FROM qa_pairs WHERE conversation_id = ?", (conv_id,))
        conn.execute("DELETE FROM messages WHERE conversation_id = ?", (conv_id,))
        conn.execute("DELETE FROM conversations WHERE id = ?", (conv_id,))
