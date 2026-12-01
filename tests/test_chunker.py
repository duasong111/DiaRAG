from __future__ import annotations

from diarag.chunker import chunk_qa_pair, normalize_text
from diarag.models import ParsedQAPair


def test_short_answer_is_one_chunk():
    qa = ParsedQAPair(question="问题", answer="简短答案")
    chunks = chunk_qa_pair(qa, title="标题")
    assert len(chunks) == 1
    assert "问：问题" in chunks[0].text
    assert "答：简短答案" in chunks[0].text


def test_long_answer_is_split_with_question_prefix():
    qa = ParsedQAPair(question="长文问题", answer="x" * 3000)
    chunks = chunk_qa_pair(qa, title="长文", max_chars=1000, overlap=100)

    assert len(chunks) >= 3
    assert chunks[0].text.startswith("会话：长文")
    assert "问：长文问题" in chunks[0].text
    assert all(chunk.text for chunk in chunks)


def test_normalize_text_collapses_blank_lines_and_nulls():
    assert normalize_text("a\x00\r\n\r\n\r\n\r\nb") == "a\n\nb"
