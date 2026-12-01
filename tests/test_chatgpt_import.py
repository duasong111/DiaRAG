from __future__ import annotations

import json
import zipfile

import pytest

from diarag.ingest.chatgpt import ExportFormatError, parse_conversation
from diarag.ingest.importer import Importer


def test_import_zip_imports_only_active_branch(db, embedder, sample_zip):
    importer = Importer(db, embedder)
    report = importer.import_path(sample_zip)

    assert report.conversations_seen == 2
    assert report.conversations_imported == 2
    assert report.qa_pairs == 3
    assert report.chunks == 3
    assert report.errors == []

    with db.connect() as conn:
        answers = [row["answer"] for row in conn.execute("SELECT answer FROM qa_pairs")]
        assert any("uvicorn" in answer for answer in answers)
        assert any("SQLite" in answer for answer in answers)
        # 被重新生成的旧分支不应出现
        assert not any("旧回答" in answer for answer in answers)

        message_count = conn.execute("SELECT COUNT(*) AS c FROM messages").fetchone()["c"]
        assert message_count == 6

        titles = {
            row["title"]
            for row in conn.execute("SELECT title FROM conversations").fetchall()
        }
        assert titles == {"FastAPI 部署", "React 上传"}


def test_reimport_is_idempotent(db, embedder, sample_zip):
    importer = Importer(db, embedder)
    first = importer.import_path(sample_zip)
    second = importer.import_path(sample_zip)

    assert first.conversations_imported == 2
    assert second.conversations_imported == 0
    assert second.conversations_skipped == 2

    with db.connect() as conn:
        assert conn.execute("SELECT COUNT(*) AS c FROM qa_pairs").fetchone()["c"] == 3
        assert conn.execute("SELECT COUNT(*) AS c FROM chunks").fetchone()["c"] == 3


def test_hidden_and_tool_messages_are_filtered():
    mapping = {
        "u1": {
            "id": "u1",
            "parent": None,
            "children": ["tool", "final"],
            "message": {
                "author": {"role": "user"},
                "content": {"content_type": "text", "parts": ["部署命令是什么？"]},
                "recipient": "all",
                "create_time": 1.0,
            },
        },
        "tool": {
            "id": "tool",
            "parent": "u1",
            "children": ["final"],
            "message": {
                "author": {"role": "assistant"},
                "content": {"content_type": "code", "parts": ["print('intermediate')"]},
                "recipient": "python",
                "create_time": 2.0,
            },
        },
        "final": {
            "id": "final",
            "parent": "tool",
            "children": [],
            "message": {
                "author": {"role": "assistant"},
                "content": {"content_type": "text", "parts": ["最终答案：uvicorn main:app"]},
                "recipient": "all",
                "create_time": 3.0,
                "metadata": {"model_slug": "gpt-4o"},
            },
        },
    }
    raw = {
        "conversation_id": "c-hidden",
        "title": "过滤测试",
        "mapping": mapping,
        "current_node": "final",
    }
    parsed = parse_conversation(raw)
    assert len(parsed.messages) == 2
    assert len(parsed.qa_pairs) == 1
    assert "uvicorn" in parsed.qa_pairs[0].answer


def test_rejects_non_export_zip(db, embedder, tmp_path):
    bad = tmp_path / "bad.zip"
    with zipfile.ZipFile(bad, "w") as zf:
        zf.writestr("hello.txt", "not an export")

    importer = Importer(db, embedder)
    with pytest.raises(ExportFormatError):
        importer.import_path(bad)


def test_rejects_oversized_json(db, embedder, tmp_path):
    big = tmp_path / "big.json"
    big.write_text("[]", encoding="utf-8")
    importer = Importer(db, embedder, max_json_bytes=1)
    with pytest.raises(ExportFormatError):
        importer.import_path(big)


def test_import_sharded_new_export_format(db, embedder, sharded_zip):
    report = Importer(db, embedder).import_path(sharded_zip)

    assert report.conversations_imported == 2
    assert report.qa_pairs == 2
    assert report.errors == []

    with db.connect() as conn:
        titles = {
            row["title"]
            for row in conn.execute("SELECT title FROM conversations").fetchall()
        }
        assert titles == {"分片 A", "分片 B"}
        answers = [row["answer"] for row in conn.execute("SELECT answer FROM qa_pairs")]
        assert any("FastAPI" in answer for answer in answers)
        assert any("SQLite" in answer for answer in answers)


def test_import_plain_json(db, embedder, sample_zip, tmp_path):
    with zipfile.ZipFile(sample_zip) as zf:
        payload = zf.read("conversations.json")

    path = tmp_path / "conversations.json"
    path.write_bytes(payload)
    # 确保 payload 是合法 JSON
    assert isinstance(json.loads(payload), list)

    report = Importer(db, embedder).import_path(path)
    assert report.conversations_imported == 2
