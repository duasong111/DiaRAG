"""生成一个演示用的 ChatGPT 导出 zip，方便本地验证上传/检索流程。

用法:
    python scripts/make_sample_export.py [output.zip]
"""

from __future__ import annotations

import json
import sys
import zipfile
from pathlib import Path


def _message(role: str, text: str, ts: float) -> dict:
    return {
        "author": {"role": role},
        "create_time": ts,
        "content": {"content_type": "text", "parts": [text]},
        "recipient": "all",
        "metadata": {"model_slug": "gpt-4o"},
    }


def _node(node_id: str, parent: str | None, children: list[str], msg: dict | None) -> dict:
    return {"id": node_id, "parent": parent, "children": children, "message": msg}


def _conversation(conv_id: str, title: str, pairs: list[tuple[str, str]], start_ts: float) -> dict:
    """把 (问题, 回答) 列表拼成 ChatGPT 的 mapping 树结构。"""
    mapping: dict = {}
    parent: str | None = None
    ts = start_ts
    for index, (question, answer) in enumerate(pairs):
        user_id = f"u{index}"
        answer_id = f"a{index}"
        mapping[user_id] = _node(user_id, parent, [answer_id], _message("user", question, ts))
        ts += 10
        mapping[answer_id] = _node(answer_id, user_id, [], _message("assistant", answer, ts))
        ts += 10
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


def build_sample() -> list[dict]:
    return [
        _conversation(
            "sample-fastapi",
            "FastAPI 部署与数据库",
            [
                (
                    "FastAPI 怎么部署？",
                    "用 uvicorn 启动，例如 uvicorn main:app --host 0.0.0.0 --port 8000。",
                ),
                (
                    "数据库怎么选？",
                    "单机推荐 SQLite 并开启 WAL 模式；多用户并发再上 PostgreSQL + pgvector。",
                ),
            ],
            1700000000.0,
        ),
        _conversation(
            "sample-react",
            "React 上传组件",
            [
                (
                    "React 上传组件怎么写？",
                    "用 input type=file 配合 FormData，把文件 POST 到后端接口。",
                ),
            ],
            1700001000.0,
        ),
        _conversation(
            "sample-git",
            "Git 常用操作",
            [
                ("怎么撤销最近一次提交？", "git reset --soft HEAD~1 保留改动；--hard 会丢弃改动。"),
                (
                    "怎么查看某个文件的修改历史？",
                    "git log -p -- path/to/file 可以查看该文件的完整提交与差异。",
                ),
            ],
            1700002000.0,
        ),
    ]


def main() -> int:
    output = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("samples/sample_chatgpt_export.zip")
    output.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(build_sample(), ensure_ascii=False)
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("conversations.json", payload)
    print(f"已生成: {output} ({output.stat().st_size} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
