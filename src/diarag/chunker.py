"""问答切片：短答案整轮一个 chunk，长答案滑动窗口并保留问题前缀。"""

from __future__ import annotations

import re

from .models import ChunkDraft, ParsedQAPair

_MULTI_NEWLINE = re.compile(r"\n{3,}")


def normalize_text(text: str) -> str:
    text = text.replace("\x00", "").replace("\r\n", "\n").replace("\r", "\n")
    text = _MULTI_NEWLINE.sub("\n\n", text)
    return text.strip()


def chunk_qa_pair(
    qa: ParsedQAPair,
    *,
    title: str | None = None,
    max_chars: int = 1200,
    overlap: int = 200,
) -> list[ChunkDraft]:
    """按一轮问答切片。

    短答案整轮一个 chunk；长答案按窗口滑动，每个窗口都带上问题前缀，
    保证任意 chunk 单独拿出来也能被问题和上下文理解。
    """
    question = normalize_text(qa.question)
    answer = normalize_text(qa.answer)
    if not question and not answer:
        return []

    max_chars = max(200, max_chars)
    overlap = max(0, min(overlap, max_chars // 2))
    header = f"会话：{normalize_text(title)}\n" if title else ""
    q_text = question if len(question) <= 1000 else question[:1000] + "…"
    q_line = f"问：{q_text}"

    if len(answer) <= max_chars:
        text = f"{header}{q_line}\n答：{answer}".strip()
        return [ChunkDraft(text=text, ordinal=0, char_count=len(text))]

    step = max(1, max_chars - overlap)
    chunks: list[ChunkDraft] = []
    start = 0
    ordinal = 0
    while start < len(answer):
        piece = answer[start : start + max_chars]
        if ordinal == 0:
            text = f"{header}{q_line}\n答：{piece}"
        else:
            q_short = q_text[:120]
            text = f"{header}问（续）：{q_short}\n答（续）：{piece}"
        text = text.strip()
        chunks.append(ChunkDraft(text=text, ordinal=ordinal, char_count=len(text)))
        if start + max_chars >= len(answer):
            break
        start += step
        ordinal += 1
    return chunks
