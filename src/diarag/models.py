"""内部数据模型：解析结果、切片、检索与记忆命中。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class ParsedMessage:
    node_id: str
    parent_id: str | None
    role: str
    text: str
    created_at: str | None = None
    model: str | None = None


@dataclass
class ParsedQAPair:
    question: str
    answer: str
    question_msg_id: str | None = None
    answer_msg_id: str | None = None
    as_of: str | None = None
    created_at: str | None = None


@dataclass
class ParsedConversation:
    source: str
    source_conv_id: str
    title: str | None
    model: str | None
    created_at: str | None
    updated_at: str | None
    messages: list[ParsedMessage] = field(default_factory=list)
    qa_pairs: list[ParsedQAPair] = field(default_factory=list)
    raw_hash: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class ChunkDraft:
    text: str
    ordinal: int
    char_count: int


@dataclass
class SearchHit:
    chunk_id: str
    qa_pair_id: str
    conversation_id: str
    text: str
    title: str | None
    source: str
    model: str | None
    as_of: str | None
    score: float
    vector_score: float | None = None
    vector_rank: int | None = None
    fts_rank: int | None = None


@dataclass
class MemoryHit:
    id: str
    content: str
    kind: str
    score: float
    similarity: float
    importance: float
    strength: float
    access_count: int
    created_at: str
    last_accessed_at: str | None
    source_ref: str | None
