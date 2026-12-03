"""RAG 问答编排：缓存 → 检索 → 记忆 → LLM。"""

from __future__ import annotations

import logging
from datetime import datetime, timezone

from .cache import AnswerCache
from .llm import ChatLLM
from .memory import MemoryStore
from .retrieve import Retriever

logger = logging.getLogger(__name__)

SYSTEM_PROMPT = """你是 DiaRAG 的个人知识库问答助手。

回答规则：
1. 优先依据用户提供的【参考资料】和【长期记忆】回答。
2. 引用参考资料时用 [1]、[2] 这样的编号标注来源；不要编造编号。
3. 如果资料不足以回答，明确说明“知识库中没有找到相关内容”，再基于常识给出简短建议，并说明这部分不是来自知识库。
4. 资料可能过时，若涉及版本、价格、时效性信息，提醒用户核实。
5. 用中文回答，简洁、直接、可执行。"""


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class RAGChat:
    def __init__(
        self,
        retriever: Retriever,
        memory: MemoryStore,
        llm: ChatLLM,
        *,
        cache: AnswerCache | None = None,
        default_top_k: int = 6,
        max_context_chars: int = 7000,
        max_chunk_chars: int = 1400,
        history_turns: int = 8,
    ):
        self.retriever = retriever
        self.memory = memory
        self.llm = llm
        self.cache = cache
        self.default_top_k = max(1, default_top_k)
        self.max_context_chars = max(500, max_context_chars)
        self.max_chunk_chars = max(200, max_chunk_chars)
        self.history_turns = max(0, history_turns)

    def answer(
        self,
        question: str,
        *,
        session_id: str | None = None,
        top_k: int | None = None,
        use_memory: bool = True,
        use_cache: bool = True,
        llm: ChatLLM | None = None,
    ) -> dict:
        # 演示模式下用户可以带自己的 key，这里只在单次请求内使用，不落盘。
        client = llm or self.llm
        question = question.strip()
        if not question:
            raise ValueError("问题不能为空")

        lookup = self.cache.lookup(question) if self.cache is not None and use_cache else None

        # 高置信度命中 / 相似历史回答：直接返回历史内容，不调用 LLM
        if (
            lookup is not None
            and lookup.decision in ("hit", "history")
            and lookup.entry is not None
        ):
            entry = lookup.entry
            session_id = self._save_turns(session_id, question, entry.answer)
            return {
                "answer": entry.answer,
                "session_id": session_id,
                "model": "cache",
                "usage": None,
                "cached": True,
                "cache": {
                    **lookup.to_dict(),
                    "confidence": entry.confidence,
                    "source_kind": entry.source_kind,
                    "source_ref": entry.source_ref,
                },
                "sources": entry.sources,
                "memories": [],
            }

        k = top_k or self.default_top_k
        hits = self.retriever.search(question, limit=k)
        memories = self.memory.recall(question, top_k=3, touch=True) if use_memory else []

        weak_block = None
        if lookup is not None and lookup.decision == "weak" and lookup.entry is not None:
            entry = lookup.entry
            weak_block = (
                f"【历史相近回答（相似度 {lookup.similarity:.2f}，"
                f"时间 {entry.as_of or '未知'}，可能过时，仅供参考）】\n"
                f"{entry.answer[:1500]}"
            )

        context_text = self._build_context(hits, memories, weak_block)
        history = (
            self.memory.get_short_term(session_id, limit=self.history_turns) if session_id else []
        )

        messages: list[dict[str, str]] = [{"role": "system", "content": SYSTEM_PROMPT}]
        for turn in history:
            messages.append({"role": turn["role"], "content": turn["content"][:1500]})
        messages.append(
            {
                "role": "user",
                "content": f"【参考资料】\n{context_text}\n\n【问题】\n{question}",
            }
        )

        result = client.chat(messages)
        answer = (result.get("content") or "").strip()

        session_id = self._save_turns(session_id, question, answer)

        sources = [
            {
                "chunk_id": hit.chunk_id,
                "qa_pair_id": hit.qa_pair_id,
                "conversation_id": hit.conversation_id,
                "title": hit.title,
                "source": hit.source,
                "as_of": hit.as_of,
                "score": hit.score,
                "vector_score": hit.vector_score,
                "snippet": hit.text[:300],
            }
            for hit in hits
        ]

        cache_id = None
        if self.cache is not None and use_cache and sources:
            try:
                cache_id = self.cache.store(
                    question,
                    answer,
                    sources=sources,
                    source_kind="chat",
                    source_ref=session_id,
                    as_of=_now_iso(),
                )
            except Exception:  # noqa: BLE001 - 缓存失败不影响主流程
                logger.warning("写入答案缓存失败", exc_info=True)

        return {
            "answer": answer,
            "session_id": session_id,
            "model": result.get("model"),
            "usage": result.get("usage"),
            "cached": False,
            "cache": lookup.to_dict() if lookup is not None else None,
            "cache_id": cache_id,
            "sources": sources,
            "memories": [
                {
                    "id": memory.id,
                    "content": memory.content[:300],
                    "kind": memory.kind,
                    "score": memory.score,
                }
                for memory in memories
            ],
        }

    def _save_turns(self, session_id: str | None, question: str, answer: str) -> str:
        if session_id:
            try:
                self.memory.append_turn(session_id, "user", question)
            except KeyError:
                session_id = None
        if not session_id:
            session_id = self.memory.create_session(client="web")
            self.memory.append_turn(session_id, "user", question)
        self.memory.append_turn(session_id, "assistant", answer)
        return session_id

    def _build_context(self, hits, memories, weak_block: str | None = None) -> str:  # noqa: ANN001
        blocks: list[str] = []
        used = 0
        if weak_block:
            blocks.append(weak_block)
            used += len(weak_block)

        for index, hit in enumerate(hits, start=1):
            title = hit.title or "未命名会话"
            date = (hit.as_of or "")[:10]
            header = f"[{index}] 《{title}》{(' ' + date) if date else ''}"
            body = hit.text[: self.max_chunk_chars]
            block = f"{header}\n{body}"
            if used + len(block) > self.max_context_chars:
                break
            blocks.append(block)
            used += len(block)

        for index, memory in enumerate(memories, start=1):
            block = f"[M{index}] {memory.content[:400]}"
            if used + len(block) > self.max_context_chars:
                break
            blocks.append(block)
            used += len(block)

        return "\n\n".join(blocks) if blocks else "（知识库中没有检索到相关内容）"
