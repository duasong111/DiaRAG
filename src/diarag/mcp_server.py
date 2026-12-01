from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .cache import AnswerCache
from .config import Settings
from .db import Database
from .embedder import get_embedder
from .ingest.importer import Importer
from .memory import MemoryStore
from .retrieve import Retriever

INSTRUCTIONS = """DiaRAG 是用户自己的个人对话记忆库（导入的 ChatGPT / Claude 等历史 + 本机产生的问答）。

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
- import_history(path)：导入本机上的 ChatGPT/Claude 导出文件。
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
                counts[table] = conn.execute(
                    sql, (self.settings.user_id,)
                ).fetchone()["c"]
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
            payload["hint"] = (
                "可以直接采用 answer，并告诉用户这是上次（as_of）问过的问题。"
            )
        elif result.decision == "history":
            payload["hint"] = (
                "相似历史回答，可采用，但要说明相似度和上次问答时间；"
                "如果内容与当前问题不完全一致，可再调用 recall 核实。"
            )
        else:
            payload["hint"] = (
                "低置信参考，不要直接照搬；请用 recall 获取检索结果后再回答。"
            )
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
                "历史答案置信度低，仅供参考；优先依据 hits 回答，"
                "必要时说明这是较早的记录。"
            )
        else:
            payload["instruction"] = (
                "知识库未命中；依据 hits 回答并标注来源；hits 为空则说明没有相关记录。"
            )
        return payload

    # -------------------------------------------------------------- search

    def search_history(
        self, query: str, limit: int = 5, source: str | None = None
    ) -> dict:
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
                    "text": hit.text[: _MAX_SNIPPET_CHARS],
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

    # -------------------------------------------------------------- import

    def import_history(self, path: str, source: str = "chatgpt") -> dict:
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
        version="0.1.0",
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
        return tools.save_qa(
            question, answer, session_id=session_id, title=title, client=client
        )

    @server.tool()
    def feedback(cache_id: str, helpful: bool) -> dict:
        """对某条缓存答案给出反馈：helpful=false 会降低它的置信度/状态。"""
        return tools.feedback(cache_id, helpful)

    @server.tool()
    def import_history(path: str, source: str = "chatgpt") -> dict:
        """导入本机上的 ChatGPT/Claude 导出文件（.zip 或 .json）。大文件可能耗时较久。"""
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
