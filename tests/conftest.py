from __future__ import annotations

import json
import zipfile
from pathlib import Path

import pytest

from diarag.config import Settings
from diarag.db import Database
from diarag.embedder import HashEmbedder


def make_settings(tmp_path: Path) -> Settings:
    return Settings(
        data_dir=tmp_path,
        db_path=tmp_path / "test.db",
        upload_dir=tmp_path / "uploads",
        model_cache_dir=tmp_path / "models",
        embed_provider="hash",
        embed_model="hash",
        query_prefix="",
        user_id="local",
        short_term_ttl_hours=24.0,
        max_upload_bytes=64 * 1024 * 1024,
        max_json_bytes=64 * 1024 * 1024,
        host="127.0.0.1",
        port=8000,
    )


def message(role: str, text: str) -> dict:
    content_type = "text"
    return {
        "id": f"{role}-{abs(hash(text)) % 100000}",
        "author": {"role": role},
        "create_time": 1700000000.0,
        "content": {"content_type": content_type, "parts": [text]},
        "recipient": "all",
        "metadata": {"model_slug": "gpt-4o"},
    }


def node(node_id: str, parent: str | None, children: list[str], msg: dict | None) -> dict:
    return {"id": node_id, "parent": parent, "children": children, "message": msg}


def sample_conversations() -> list[dict]:
    first_mapping = {
        "u1": node("u1", None, ["a_old", "a_new"], message("user", "FastAPI 怎么部署？")),
        "a_old": node(
            "a_old", "u1", [], message("assistant", "这是被重新生成丢弃的旧回答，不应被导入。")
        ),
        "a_new": node(
            "a_new",
            "u1",
            ["u2"],
            message(
                "assistant",
                "用 uvicorn 启动 FastAPI 应用，例如 uvicorn main:app --host 0.0.0.0 --port 8000。",
            ),
        ),
        "u2": node("u2", "a_new", ["a2"], message("user", "数据库怎么选？")),
        "a2": node(
            "a2",
            "u2",
            [],
            message("assistant", "单机推荐 SQLite 并开启 WAL；多用户并发再上 PostgreSQL。"),
        ),
    }
    first = {
        "conversation_id": "conv-fastapi",
        "title": "FastAPI 部署",
        "create_time": 1700000000.0,
        "update_time": 1700000100.0,
        "default_model_slug": "gpt-4o",
        "mapping": first_mapping,
        "current_node": "a2",
    }

    second_mapping = {
        "u10": node("u10", None, ["a10"], message("user", "React 上传组件怎么写？")),
        "a10": node(
            "a10",
            "u10",
            [],
            message("assistant", "用 input type=file 配合 FormData，把文件 POST 到后端接口。"),
        ),
    }
    second = {
        "conversation_id": "conv-react",
        "title": "React 上传",
        "create_time": 1700000200.0,
        "update_time": 1700000300.0,
        "default_model_slug": "gpt-4o-mini",
        "mapping": second_mapping,
        "current_node": "a10",
    }
    return [first, second]


def write_export_zip(path: Path, conversations: list[dict]) -> Path:
    payload = json.dumps(conversations, ensure_ascii=False)
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("conversations.json", payload)
    return path


def write_sharded_export_zip(path: Path, shards: list[list[dict]]) -> Path:
    """模拟新版 ChatGPT 导出：conversations-000.json、conversations-001.json …"""
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        for index, conversations in enumerate(shards):
            zf.writestr(
                f"conversations-{index:03d}.json",
                json.dumps(conversations, ensure_ascii=False),
            )
    return path


def new_format_conversation(
    conv_id: str, title: str, pairs: list[tuple[str, str]], start_ts: float = 1700000000.0
) -> dict:
    """新版导出：节点没有 children，消息没有 recipient。"""
    mapping: dict = {}
    parent: str | None = None
    ts = start_ts
    for index, (question, answer) in enumerate(pairs):
        user_id = f"u{index}"
        answer_id = f"a{index}"
        mapping[user_id] = {
            "id": user_id,
            "parent": parent,
            "message": {
                "author": {"role": "user"},
                "create_time": ts,
                "content": {"content_type": "text", "parts": [question]},
                "metadata": {},
            },
        }
        ts += 1
        mapping[answer_id] = {
            "id": answer_id,
            "parent": user_id,
            "message": {
                "author": {"role": "assistant"},
                "create_time": ts,
                "content": {"content_type": "text", "parts": [answer]},
                "metadata": {"model_slug": "gpt-4o"},
            },
        }
        ts += 1
        parent = answer_id
    return {
        "conversation_id": conv_id,
        "title": title,
        "create_time": start_ts,
        "update_time": ts,
        "default_model_slug": "gpt-4o",
        "mapping": mapping,
        "current_node": parent,
    }


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return make_settings(tmp_path)


@pytest.fixture
def db(settings: Settings) -> Database:
    return Database(settings.db_path)


@pytest.fixture
def embedder() -> HashEmbedder:
    return HashEmbedder()


@pytest.fixture
def sample_zip(tmp_path: Path) -> Path:
    return write_export_zip(tmp_path / "export.zip", sample_conversations())


@pytest.fixture
def sharded_zip(tmp_path: Path) -> Path:
    shards = [
        [
            new_format_conversation(
                "shard-a",
                "分片 A",
                [("第一个分片的问题？", "第一个分片的回答，使用 FastAPI。")],
                1700000000.0,
            )
        ],
        [
            new_format_conversation(
                "shard-b",
                "分片 B",
                [("第二个分片的问题？", "第二个分片的回答，使用 SQLite。")],
                1700001000.0,
            )
        ],
    ]
    return write_sharded_export_zip(tmp_path / "sharded.zip", shards)


class FakeLLM:
    """测试用 LLM，避免真实网络调用。"""

    configured = True
    model = "fake-llm"

    def __init__(self) -> None:
        self.last_messages: list[dict[str, str]] | None = None
        self.calls = 0

    def chat(self, messages, **kwargs):  # noqa: ANN001, ARG002
        self.calls += 1
        self.last_messages = messages
        return {
            "content": "根据历史记录，用 uvicorn 启动 FastAPI [1]。",
            "model": self.model,
            "usage": {"prompt_tokens": 10, "completion_tokens": 10, "total_tokens": 20},
        }


@pytest.fixture
def fake_llm() -> FakeLLM:
    return FakeLLM()
