"""LangChain 适配层。

只接管「检索结果 → 文档」「消息 → LLM 调用」这两段，其余（SQLite、FTS5、
RRF、答案缓存、长短期记忆、MCP、HTTP API）保持原样。通过
``DIARAG_CHAT_BACKEND=langchain`` 启用，默认仍是内置实现。

这样做的目的：可以在不改数据格式和行为的前提下使用 LangChain 的
Embeddings / Retriever / Runnable 抽象，也方便以后替换成别的矢量库。
"""

from __future__ import annotations

from typing import Any

from langchain_core.documents import Document
from langchain_core.embeddings import Embeddings
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage
from langchain_core.retrievers import BaseRetriever
from langchain_core.runnables import Runnable, RunnableLambda
from langchain_openai import ChatOpenAI
from pydantic import ConfigDict

from .embedder import Embedder
from .llm import ChatLLM, LLMError
from .llm_config import LLMConfig
from .models import SearchHit
from .retrieve import Retriever

_ROLE_MESSAGES = {
    "system": SystemMessage,
    "user": HumanMessage,
    "assistant": AIMessage,
}


def _to_lc_messages(messages: list[dict[str, str]]) -> list[BaseMessage]:
    """把现有的 OpenAI 风格消息列表转成 LangChain 消息，内容不做任何改动。"""
    converted: list[BaseMessage] = []
    for message in messages:
        role = str(message.get("role", "user"))
        content = str(message.get("content", ""))
        message_cls = _ROLE_MESSAGES.get(role, HumanMessage)
        converted.append(message_cls(content=content))
    return converted


def _hit_to_document(hit: SearchHit) -> Document:
    return Document(
        page_content=hit.text,
        metadata={
            "chunk_id": hit.chunk_id,
            "qa_pair_id": hit.qa_pair_id,
            "conversation_id": hit.conversation_id,
            "title": hit.title,
            "source": hit.source,
            "as_of": hit.as_of,
            "score": hit.score,
            "vector_score": hit.vector_score,
            "snippet": hit.text[:300],
        },
    )


class DiaragEmbeddings(Embeddings):
    """把 DiaRAG 的 Embedder 暴露成 LangChain Embeddings。"""

    def __init__(self, embedder: Embedder):
        self._embedder = embedder

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [vector.tolist() for vector in self._embedder.embed_documents(texts)]

    def embed_query(self, text: str) -> list[float]:
        return self._embedder.embed_query(text).tolist()


class DiaragRetriever(BaseRetriever):
    """包装现有混合检索，输出 LangChain Document。

    检索逻辑（向量 + FTS5 + RRF）完全不动，这里只做结果映射。
    """

    model_config = ConfigDict(arbitrary_types_allowed=True)

    retriever: Retriever
    k: int = 6
    source: str | None = None

    def _get_relevant_documents(self, query: str, *, run_manager: Any = None) -> list[Document]:
        hits = self.retriever.search(query, limit=self.k, source=self.source)
        return [_hit_to_document(hit) for hit in hits]


class LangChainChatLLM:
    """ChatLLM 的 LangChain 版本，接口保持一致，方便热替换。"""

    def __init__(self, config: LLMConfig, *, model: Runnable | None = None):
        self._http = ChatLLM(
            api_key=config.api_key,
            base_url=config.base_url,
            model=config.model,
            timeout_sec=config.timeout_sec,
            max_tokens=config.max_tokens,
        )
        self.model = self._http.model
        self.base_url = self._http.base_url
        self.max_tokens = self._http.max_tokens
        self._model: Runnable = model or ChatOpenAI(
            api_key=config.api_key or "not-needed",
            base_url=config.base_url,
            model=config.model,
            temperature=0.2,
            max_tokens=config.max_tokens,
            timeout=config.timeout_sec,
        )

    @property
    def configured(self) -> bool:
        return self._http.configured

    def chat(
        self,
        messages: list[dict[str, str]],
        *,
        temperature: float = 0.2,
        max_tokens: int | None = None,
    ) -> dict[str, Any]:
        if not self.configured:
            raise LLMError("未配置 LLM API Key，请点右上角「模型设置」填写后保存")

        model = self._model.bind(
            temperature=temperature,
            max_tokens=max_tokens or self.max_tokens,
        )
        chain = RunnableLambda(_to_lc_messages) | model
        try:
            result = chain.invoke(messages)
        except Exception as exc:  # noqa: BLE001 - 统一转成项目内的 LLMError
            detail = str(exc)[:300].replace("\n", " ")
            raise LLMError(f"LLM 调用失败: {exc.__class__.__name__}: {detail}") from exc

        content = result.content
        if isinstance(content, list):
            content = "".join(
                str(part.get("text", "")) if isinstance(part, dict) else str(part)
                for part in content
            )
        usage = getattr(result, "usage_metadata", None)
        usage_dict = (
            {
                "prompt_tokens": usage.get("input_tokens"),
                "completion_tokens": usage.get("output_tokens"),
                "total_tokens": usage.get("total_tokens"),
            }
            if usage
            else None
        )
        metadata = getattr(result, "response_metadata", {}) or {}
        return {
            "content": str(content),
            "model": metadata.get("model_name") or self.model,
            "usage": usage_dict,
        }

    def list_models(self) -> list[str]:
        return self._http.list_models()

    def test_connection(self) -> dict[str, Any]:
        return self._http.test_connection()
