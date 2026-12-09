"""MCP stdio server：把 DiaRAG 能力暴露给 AI 客户端。"""

from __future__ import annotations

from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import __version__
from .cache import AnswerCache
from .config import Settings
from .db import Database
from .embedder import get_embedder
from .ingest.importer import Importer
from .memory import MemoryStore
from .retrieve import Retriever

INSTRUCTIONS = """DiaRAG 是用户自己的个人对话记忆库（导入的 ChatGPT / Grok / Claude 等历史 + 本机产生的问答）。

最重要的一条：回答任何问题前，先调用 recall(question)。它会在服务端完成“先查缓存，未命中再检索”，
你不需要再调用其他检索工具，也不要为了确认而联网搜索。
- decision = "hit" / "history"：直接原样使用 answer（不要改写、不要补充），
  开头用一行注明「上次问答：<as_of>」。
- decision = "weak"：reference_answer 只是低置信参考，优先依据 hits 回答。
- decision = "miss"：依据 hits 回答；hits 为空就说明知识库没有相关记录。

其他工具：
- get_conversation(conversation_id)：需要更多上下文时读取整段历史会话。
- feedback(cache_id, helpful=false)：用户纠正历史答案时调用，避免下次继续命中错误答案。
- save_qa(question, answer)：把一轮有价值的问答写回知识库和缓存（之后可被 recall 命中）。
- save_turn(role, content)：只写短期会话记忆。
- import_history(path)：导入本机上的 ChatGPT / Grok 导出文件。

长期记忆工具（跨会话的偏好、决定、事实）：
- recall_memory(question)：按语义检索长期记忆；和用户偏好/历史决定相关时先调用。
- save_memory(content, kind, importance, subject, value)：用户说“记住”或透露稳定偏好/决定时保存。
- update_memory(memory_id, content/kind/importance/subject/value)：修正某条记忆；内容变化会重建向量。
- delete_memory(memory_id, hard=false)：用户要求删除时使用；默认软删除，可追溯。
- search_timeline(query, since, until, kind)：按时间范围和关键词查看记忆时间线。
- get_related_memories(memory_id)：查看关联记忆，判断是否重复/冲突前可用。
- memory_feedback(memory_id, helpful, correction)：用户纠正记忆时调用；提供 correction 会新建并替代旧记忆。
"""

_MAX_ANSWER_CHARS = 8000
_MAX_RECALL_ANSWER_CHARS = 6000
_MAX_SNIPPET_CHARS = 600


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _truncate(text: str, limit: int) -> tuple[str, bool]:
    text = text or ""
    if len(text) <= limit:
        return text, False
    return text[:limit], True


class DiaRAGTools:
    """MCP 工具的实际实现，与协议层解耦，方便直接测试。"""

    def __init__(self, settings: Settings):
        self.settings = settings
        self.db = Database(settings.db_path)
        self.embedder = get_embedder(settings)
        self.retriever = Retriever(self.db, self.embedder, user_id=settings.user_id)
        self.memory = MemoryStore(
            self.db,
            self.embedder,
            user_id=settings.user_id,
            short_term_ttl_hours=settings.short_term_ttl_hours,
        )
        self.cache = AnswerCache(self.db, self.embedder, user_id=settings.user_id)
        self.importer = Importer(
            self.db,
            self.embedder,
            user_id=settings.user_id,
            max_json_bytes=settings.max_json_bytes,
        )

    # --------------------------------------------------------------- stats

    def stats(self) -> dict:
        queries = {
            "conversations": "SELECT COUNT(*) AS c FROM conversations WHERE user_id = ?",
            "messages": "SELECT COUNT(*) AS c FROM messages WHERE user_id = ?",
            "qa_pairs": "SELECT COUNT(*) AS c FROM qa_pairs WHERE user_id = ?",
            "chunks": "SELECT COUNT(*) AS c FROM chunks WHERE user_id = ?",
            "sessions": "SELECT COUNT(*) AS c FROM sessions WHERE user_id = ?",
            "session_turns": (
                "SELECT COUNT(*) AS c FROM session_turns t "
                "JOIN sessions s ON s.id = t.session_id WHERE s.user_id = ?"
            ),
        }
        counts: dict[str, Any] = {}
        with self.db.connect() as conn:
            for table, sql in queries.items():
                counts[table] = conn.execute(sql, (self.settings.user_id,)).fetchone()["c"]
        return {
            "user_id": self.settings.user_id,
            "embedder": self.embedder.name,
            "counts": counts,
            "cache": self.cache.stats(),
            "memories": self.memory.stats(),
        }

    # -------------------------------------------------------------- lookup

    def lookup_answer(self, question: str) -> dict:
        question = (question or "").strip()
        if not question:
            raise ValueError("question 不能为空")

        result = self.cache.lookup(question)
        payload = result.to_dict()
        if result.entry is None:
            payload["answer"] = None
            payload["sources"] = []
            payload["hint"] = "没有命中缓存，请调用 recall 检索历史后再回答。"
            return payload

        entry = result.entry
        answer, truncated = _truncate(entry.answer, _MAX_ANSWER_CHARS)
        payload.update(
            {
                "answer": answer,
                "answer_truncated": truncated,
                "confidence": round(entry.confidence, 3),
                "sources": entry.sources[:5],
            }
        )
        if result.decision == "hit":
            payload["hint"] = "可以直接采用 answer，并告诉用户这是上次（as_of）问过的问题。"
        elif result.decision == "history":
            payload["hint"] = (
                "相似历史回答，可采用，但要说明相似度和上次问答时间；"
                "如果内容与当前问题不完全一致，可再调用 recall 核实。"
            )
        else:
            payload["hint"] = "低置信参考，不要直接照搬；请用 recall 获取检索结果后再回答。"
        return payload

    # -------------------------------------------------------------- recall

    def recall(self, question: str, limit: int = 3) -> dict:
        """一次调用完成“先查缓存，未命中再检索”，减少客户端往返和工具调用。"""
        question = (question or "").strip()
        if not question:
            raise ValueError("question 不能为空")
        limit = max(1, min(int(limit), 8))

        result = self.cache.lookup(question)
        payload = result.to_dict()
        payload["question"] = question

        if result.decision in ("hit", "history") and result.entry is not None:
            entry = result.entry
            answer, truncated = _truncate(entry.answer, _MAX_RECALL_ANSWER_CHARS)
            payload.update(
                {
                    "answer": answer,
                    "answer_truncated": truncated,
                    "confidence": round(entry.confidence, 3),
                    # 只保留标题和时间，避免把大段来源塞进上下文
                    "sources": [
                        {"title": source.get("title"), "as_of": source.get("as_of")}
                        for source in entry.sources[:3]
                    ],
                    "instruction": (
                        "直接原样返回 answer，不要改写、补充或联网搜索；"
                        "开头一行注明「上次问答：<as_of>」。"
                    ),
                }
            )
            return payload

        # weak / miss：服务端直接检索，客户端不需要再调一次搜索工具
        hits = self.retriever.search(question, limit=limit)
        payload["hits"] = [
            {
                "conversation_id": hit.conversation_id,
                "title": hit.title,
                "as_of": hit.as_of,
                "score": round(hit.score, 4),
                "text": (hit.text or "")[:_MAX_SNIPPET_CHARS],
            }
            for hit in hits
        ]
        if result.decision == "weak" and result.entry is not None:
            reference, _ = _truncate(result.entry.answer, 1200)
            payload["reference_answer"] = reference
            payload["instruction"] = (
                "历史答案置信度低，仅供参考；优先依据 hits 回答，必要时说明这是较早的记录。"
            )
        else:
            payload["instruction"] = (
                "知识库未命中；依据 hits 回答并标注来源；hits 为空则说明没有相关记录。"
            )
        return payload

    # -------------------------------------------------------------- search

    def search_history(self, query: str, limit: int = 5, source: str | None = None) -> dict:
        query = (query or "").strip()
        if not query:
            raise ValueError("query 不能为空")
        limit = max(1, min(int(limit), 20))
        hits = self.retriever.search(query, limit=limit, source=source)
        return {
            "query": query,
            "count": len(hits),
            "hits": [
                {
                    "conversation_id": hit.conversation_id,
                    "qa_pair_id": hit.qa_pair_id,
                    "title": hit.title,
                    "source": hit.source,
                    "as_of": hit.as_of,
                    "score": round(hit.score, 4),
                    "text": hit.text[:_MAX_SNIPPET_CHARS],
                }
                for hit in hits
            ],
        }

    # -------------------------------------------------------- conversations

    def get_conversation(self, conversation_id: str) -> dict:
        conversation_id = (conversation_id or "").strip()
        if not conversation_id:
            raise ValueError("conversation_id 不能为空")
        with self.db.connect() as conn:
            conversation = conn.execute(
                "SELECT id, source, title, model, created_at, updated_at, imported_at "
                "FROM conversations WHERE id = ? AND user_id = ?",
                (conversation_id, self.settings.user_id),
            ).fetchone()
            if conversation is None:
                raise ValueError(f"会话不存在: {conversation_id}")
            rows = conn.execute(
                "SELECT question, answer, as_of FROM qa_pairs "
                "WHERE conversation_id = ? ORDER BY COALESCE(as_of, created_at) ASC",
                (conversation_id,),
            ).fetchall()
        return {
            **dict(conversation),
            "qa_count": len(rows),
            "qa_pairs": [
                {
                    "question": row["question"],
                    "answer": _truncate(row["answer"], _MAX_ANSWER_CHARS)[0],
                    "answer_truncated": len(row["answer"] or "") > _MAX_ANSWER_CHARS,
                    "as_of": row["as_of"],
                }
                for row in rows
            ],
        }

    # ------------------------------------------------------------- sessions

    def list_sessions(self, limit: int = 10) -> dict:
        limit = max(1, min(int(limit), 50))
        sessions = self.memory.list_sessions(limit=limit)
        return {"count": len(sessions), "sessions": sessions}

    def get_session(self, session_id: str, limit: int = 100) -> dict:
        session_id = (session_id or "").strip()
        if not session_id:
            raise ValueError("session_id 不能为空")
        limit = max(1, min(int(limit), 500))
        turns = self.memory.get_turns(session_id, limit=limit)
        if not turns:
            raise ValueError(f"会话不存在或没有内容: {session_id}")
        return {
            "session_id": session_id,
            "count": len(turns),
            "turns": [
                {
                    **turn,
                    "content": _truncate(turn["content"], _MAX_ANSWER_CHARS)[0],
                }
                for turn in turns
            ],
        }

    # --------------------------------------------------------------- write

    def save_turn(
        self,
        role: str,
        content: str,
        session_id: str | None = None,
        client: str = "mcp",
    ) -> dict:
        role = (role or "").strip().lower()
        if role not in ("user", "assistant"):
            raise ValueError("role 只能是 user 或 assistant")
        content = (content or "").strip()
        if not content:
            raise ValueError("content 不能为空")

        created = False
        if session_id:
            try:
                turn = self.memory.append_turn(session_id, role, content)
            except KeyError:
                session_id = None
        if not session_id:
            session_id = self.memory.create_session(client=client)
            created = True
            turn = self.memory.append_turn(session_id, role, content)
        return {
            "session_id": session_id,
            "session_created": created,
            "turn": turn,
        }

    def save_qa(
        self,
        question: str,
        answer: str,
        session_id: str | None = None,
        title: str | None = None,
        client: str = "mcp",
    ) -> dict:
        question = (question or "").strip()
        answer = (answer or "").strip()
        if not question or not answer:
            raise ValueError("question 和 answer 都不能为空")

        saved = self.save_turn("user", question, session_id=session_id, client=client)
        session_id = saved["session_id"]
        self.memory.append_turn(session_id, "assistant", answer)

        stored = self.importer.store_qa_pair(
            question,
            answer,
            source="mcp",
            as_of=_now_iso(),
            title=title,
        )
        cache_id = self.cache.store(
            question,
            answer,
            sources=[
                {
                    "title": (title or question[:40]).strip(),
                    "conversation_id": stored["conversation_id"],
                    "as_of": _now_iso(),
                    "snippet": answer[:300],
                    "score": 1.0,
                }
            ],
            source_kind="chat",
            source_ref=session_id,
        )
        return {
            "session_id": session_id,
            "conversation_id": stored["conversation_id"],
            "chunks": stored["chunks"],
            "stored": stored["stored"],
            "cache_id": cache_id,
            "cache_stored": cache_id is not None,
        }

    def feedback(self, cache_id: str, helpful: bool) -> dict:
        cache_id = (cache_id or "").strip()
        if not cache_id:
            raise ValueError("cache_id 不能为空")
        result = self.cache.feedback(cache_id, bool(helpful))
        if result is None:
            raise ValueError(f"缓存条目不存在: {cache_id}")
        return result

    # --------------------------------------------------------- memory tools

    def recall_memory(self, question: str, limit: int = 5) -> dict:
        question = (question or "").strip()
        if not question:
            raise ValueError("question 不能为空")
        limit = max(1, min(int(limit), 20))
        hits = self.memory.recall(question, top_k=limit)
        return {
            "query": question,
            "count": len(hits),
            "hits": [asdict(hit) for hit in hits],
            "instruction": (
                "这些是用户的长期记忆；与当前问题相关时据此回答并说明来源；不相关就不要强行使用。"
            ),
        }

    def save_memory(
        self,
        content: str,
        kind: str = "note",
        importance: float = 0.6,
        subject: str | None = None,
        value: str | None = None,
        source_ref: str | None = None,
        confidence: float = 0.7,
    ) -> dict:
        content = (content or "").strip()
        if not content:
            raise ValueError("content 不能为空")
        memory_id, created = self.memory.add_long_term(
            content,
            kind=(kind or "note").strip(),
            importance=importance,
            source_ref=source_ref or "mcp",
            subject=subject,
            value=value,
            confidence=confidence,
        )
        return {
            "memory_id": memory_id,
            "created": created,
            "memory": self.memory.get_memory(memory_id),
        }

    def update_memory(
        self,
        memory_id: str,
        content: str | None = None,
        kind: str | None = None,
        importance: float | None = None,
        subject: str | None = None,
        value: str | None = None,
        confidence: float | None = None,
    ) -> dict:
        updated = self.memory.update_memory(
            memory_id,
            content=content,
            kind=kind,
            importance=importance,
            subject=subject,
            value=value,
            confidence=confidence,
        )
        if updated is None:
            raise ValueError(f"记忆不存在或已删除: {memory_id}")
        return {"memory_id": updated["id"], "memory": updated}

    def delete_memory(self, memory_id: str, hard: bool = False) -> dict:
        if not self.memory.delete_memory(memory_id, hard=hard):
            raise ValueError(f"记忆不存在或已删除: {memory_id}")
        return {"memory_id": memory_id, "deleted": True, "hard": bool(hard)}

    def search_timeline(
        self,
        query: str | None = None,
        since: str | None = None,
        until: str | None = None,
        kind: str | None = None,
        limit: int = 20,
    ) -> dict:
        memories = self.memory.timeline(
            query=query,
            since=since,
            until=until,
            kind=kind,
            limit=limit,
        )
        return {"count": len(memories), "memories": memories}

    def get_related_memories(self, memory_id: str, limit: int = 5) -> dict:
        if self.memory.get_memory(memory_id) is None:
            raise ValueError(f"记忆不存在: {memory_id}")
        related = self.memory.related_memories(memory_id, limit=limit)
        return {"memory_id": memory_id, "count": len(related), "related": related}

    def memory_feedback(
        self,
        memory_id: str,
        helpful: bool = True,
        correction: str | None = None,
        kind: str | None = None,
    ) -> dict:
        current = self.memory.get_memory(memory_id)
        if current is None or current["status"] == "deleted":
            raise ValueError(f"记忆不存在或已删除: {memory_id}")

        correction = (correction or "").strip()
        if correction:
            new_id, created = self.memory.add_long_term(
                correction,
                kind=kind or current["kind"],
                importance=max(0.6, float(current.get("importance") or 0.6)),
                source_ref=f"feedback:{memory_id}",
                confidence=max(0.7, float(current.get("confidence") or 0.5)),
            )
            self.memory.supersede_memory(memory_id, new_id)
            return {
                "memory_id": new_id,
                "created": created,
                "superseded": memory_id,
                "memory": self.memory.get_memory(new_id),
                "instruction": "旧记忆已标记为 superseded，之后请使用新的记忆内容。",
            }

        if helpful:
            if not self.memory.reinforce(memory_id):
                raise ValueError(f"记忆不存在: {memory_id}")
            return {"memory_id": memory_id, "helpful": True, "status": "active"}

        if not self.memory.reject_memory(memory_id):
            raise ValueError(f"记忆不存在: {memory_id}")
        return {"memory_id": memory_id, "helpful": False, "status": "rejected"}

    # -------------------------------------------------------------- import

    def import_history(self, path: str, source: str = "auto") -> dict:
        target = Path(path or "").expanduser()
        if not target.is_absolute():
            target = (Path.cwd() / target).resolve()
        if not target.exists():
            raise ValueError(f"文件不存在: {target}")
        if target.suffix.lower() not in (".zip", ".json"):
            raise ValueError("只支持 .zip 或 .json 文件")
        size = target.stat().st_size
        if size > self.settings.max_upload_bytes:
            raise ValueError(
                f"文件过大（{size} bytes），上限 {self.settings.max_upload_bytes} bytes"
            )
        report = self.importer.import_path(target, source=source)
        return {"path": str(target), "report": report.to_dict()}


def build_server(settings: Settings | None = None):  # noqa: ANN201
    """构建 MCP server（stdio）。导入放在函数里，方便无 mcp 依赖时测试业务逻辑。"""
    from mcp.server.mcpserver import MCPServer

    settings = settings or Settings.from_env()
    tools = DiaRAGTools(settings)

    server = MCPServer(
        name="diarag",
        version=__version__,
        instructions=INSTRUCTIONS,
    )

    @server.tool()
    def recall(question: str, limit: int = 3) -> dict:
        """先查个人记忆库缓存；命中直接返回历史答案，未命中则服务端自动检索。

        返回 decision：hit / history 直接原样使用 answer；weak 参考 reference_answer；
        miss 依据 hits 回答。一次调用即可，不需要再调搜索工具。
        """
        return tools.recall(question, limit=limit)

    @server.tool()
    def get_conversation(conversation_id: str) -> dict:
        """按 conversation_id 读取一整段历史会话及其中的问答。"""
        return tools.get_conversation(conversation_id)

    @server.tool()
    def save_turn(
        role: str,
        content: str,
        session_id: str | None = None,
        client: str = "mcp",
    ) -> dict:
        """把一轮对话写入短期记忆；session_id 为空时自动创建新会话。"""
        return tools.save_turn(role, content, session_id=session_id, client=client)

    @server.tool()
    def save_qa(
        question: str,
        answer: str,
        session_id: str | None = None,
        title: str | None = None,
        client: str = "mcp",
    ) -> dict:
        """把完整的一轮问答写进知识库（切片 + 嵌入）和答案缓存，之后可被 recall 命中。"""
        return tools.save_qa(question, answer, session_id=session_id, title=title, client=client)

    @server.tool()
    def feedback(cache_id: str, helpful: bool) -> dict:
        """对某条缓存答案给出反馈：helpful=false 会降低它的置信度/状态。"""
        return tools.feedback(cache_id, helpful)

    @server.tool()
    def recall_memory(question: str, limit: int = 5) -> dict:
        """按语义检索长期记忆（跨会话的偏好、决定、事实），返回相似度排序的记忆列表。"""
        return tools.recall_memory(question, limit=limit)

    @server.tool()
    def save_memory(
        content: str,
        kind: str = "note",
        importance: float = 0.6,
        subject: str | None = None,
        value: str | None = None,
        source_ref: str | None = None,
        confidence: float = 0.7,
    ) -> dict:
        """保存一条长期记忆；subject/value 相同的不同 value 会自动把旧记忆标记为 superseded。"""
        return tools.save_memory(
            content,
            kind=kind,
            importance=importance,
            subject=subject,
            value=value,
            source_ref=source_ref,
            confidence=confidence,
        )

    @server.tool()
    def update_memory(
        memory_id: str,
        content: str | None = None,
        kind: str | None = None,
        importance: float | None = None,
        subject: str | None = None,
        value: str | None = None,
        confidence: float | None = None,
    ) -> dict:
        """更新指定记忆；只传需要改的字段，内容变化会重新计算哈希和向量。"""
        return tools.update_memory(
            memory_id,
            content=content,
            kind=kind,
            importance=importance,
            subject=subject,
            value=value,
            confidence=confidence,
        )

    @server.tool()
    def delete_memory(memory_id: str, hard: bool = False) -> dict:
        """删除记忆；默认软删除（status=deleted），hard=true 才物理删除。"""
        return tools.delete_memory(memory_id, hard=hard)

    @server.tool()
    def search_timeline(
        query: str | None = None,
        since: str | None = None,
        until: str | None = None,
        kind: str | None = None,
        limit: int = 20,
    ) -> dict:
        """按时间范围（ISO 日期）+ 关键词检索记忆时间线，默认从新到旧。"""
        return tools.search_timeline(query=query, since=since, until=until, kind=kind, limit=limit)

    @server.tool()
    def get_related_memories(memory_id: str, limit: int = 5) -> dict:
        """获取和指定记忆最接近的其他记忆，用于判断重复、补充或冲突。"""
        return tools.get_related_memories(memory_id, limit=limit)

    @server.tool()
    def memory_feedback(
        memory_id: str,
        helpful: bool = True,
        correction: str | None = None,
        kind: str | None = None,
    ) -> dict:
        """用户纠正记忆：helpful 用来强化；提供 correction 会新建一条并替代旧记忆。"""
        return tools.memory_feedback(memory_id, helpful=helpful, correction=correction, kind=kind)

    @server.tool()
    def import_history(path: str, source: str = "auto") -> dict:
        """导入本机上的 ChatGPT / Grok 导出文件（.zip 或 .json，自动识别来源）。"""
        return tools.import_history(path, source=source)

    @server.tool()
    def stats() -> dict:
        """知识库统计：会话/问答/片段数量、缓存命中、长期记忆概况。"""
        return tools.stats()

    return server


def run(settings: Settings | None = None) -> None:
    build_server(settings).run("stdio")


def main() -> None:
    run()


if __name__ == "__main__":
    main()
