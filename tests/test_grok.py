from __future__ import annotations

import json
import time
import zipfile
from pathlib import Path

from fastapi.testclient import TestClient

from diarag.api.main import create_app
from diarag.db import Database
from diarag.embedder import HashEmbedder
from diarag.ingest.grok import iter_grok_conversations, parse_grok_conversation
from diarag.ingest.importer import Importer, detect_export_source


def response(
    response_id: str,
    sender: str,
    text: str,
    parent: str | None = None,
    created: object = "2026-11-27T14:17:54.327984Z",
    model: str = "",
) -> dict:
    return {
        "response": {
            "_id": response_id,
            "conversation_id": "grok-conv",
            "message": text,
            "sender": sender,
            "create_time": created,
            "parent_response_id": parent,
            "metadata": {},
            "model": model,
        }
    }


def conversation(
    conv_id: str,
    title: str,
    responses: list[dict],
    *,
    leaf: str | None,
) -> dict:
    return {
        "conversation": {
            "id": conv_id,
            "title": title,
            "create_time": "2026-11-27T14:17:54.327984Z",
            "modify_time": "2026-11-27T14:20:24.586Z",
            "leaf_response_id": leaf,
        },
        "responses": responses,
    }


def write_grok_zip(path: Path, conversations: list[dict]) -> Path:
    payload = json.dumps({"conversations": conversations}, ensure_ascii=False)
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(
            "ttl/30d/export_data/user/prod-grok-backend.json", payload
        )
    return path


def test_parse_grok_keeps_only_active_branch():
    raw = conversation(
        "grok-branch",
        "分支测试",
        [
            response(
                "r1",
                "human",
                "第一个问题？",
                created={"$date": {"$numberLong": "1700000000000"}},
            ),
            response("old", "assistant", "被重新生成丢弃的旧回答", "r1"),
            response("r2", "ASSISTANT", "采用的新回答", "r1"),
            response("r3", "human", "第二个问题？", "r2"),
            response("r4", "assistant", "第二个回答", "r3"),
        ],
        leaf="r4",
    )

    parsed = parse_grok_conversation(raw)

    assert [message.role for message in parsed.messages] == [
        "user",
        "assistant",
        "user",
        "assistant",
    ]
    assert [message.text for message in parsed.messages] == [
        "第一个问题？",
        "采用的新回答",
        "第二个问题？",
        "第二个回答",
    ]
    assert len(parsed.qa_pairs) == 2
    assert parsed.qa_pairs[0].answer == "采用的新回答"
    assert parsed.qa_pairs[0].as_of
    assert parsed.qa_pairs[1].created_at
    assert parsed.source == "grok"


def test_parse_grok_missing_leaf_falls_back_to_terminal():
    raw = conversation(
        "grok-linear",
        "没有 leaf",
        [
            response("u1", "human", "线性问题？"),
            response("a1", "assistant", "线性回答。", "u1"),
        ],
        leaf=None,
    )

    parsed = parse_grok_conversation(raw)

    assert [message.role for message in parsed.messages] == ["user", "assistant"]
    assert parsed.qa_pairs[0].answer == "线性回答。"


def test_detect_and_import_grok_zip(settings, tmp_path):
    export = write_grok_zip(
        tmp_path / "grok.zip",
        [
            conversation(
                "grok-a",
                "Grok A",
                [
                    response("a1", "human", "Grok 怎么部署？"),
                    response("a2", "assistant", "用 Docker 部署。", "a1"),
                ],
                leaf="a2",
            ),
            conversation(
                "grok-b",
                "Grok B",
                [
                    response("b1", "human", "Grok 支持 MCP 吗？"),
                    response("b2", "assistant", "支持 stdio MCP。", "b1"),
                ],
                leaf=None,
            ),
        ],
    )

    assert detect_export_source(export) == "grok"
    raws = list(
        iter_grok_conversations(export, max_json_bytes=settings.max_json_bytes)
    )
    assert len(raws) == 2

    db = Database(settings.db_path)
    importer = Importer(
        db,
        HashEmbedder(),
        user_id="local",
        max_json_bytes=settings.max_json_bytes,
    )
    report = importer.import_path(export, source="chatgpt")

    assert report.source == "grok"
    assert report.conversations_imported == 2
    assert report.qa_pairs == 2
    assert report.chunks >= 2

    with db.connect() as conn:
        rows = conn.execute(
            "SELECT source, COUNT(*) AS c FROM conversations GROUP BY source"
        ).fetchall()
    assert [(row["source"], row["c"]) for row in rows] == [("grok", 2)]


def test_detect_chatgpt_zip_still_works(sample_zip):
    assert detect_export_source(sample_zip) == "chatgpt"


def test_api_upload_grok_autodetects_source(settings, tmp_path):
    export = write_grok_zip(
        tmp_path / "grok-api.zip",
        [
            conversation(
                "grok-api",
                "Grok API",
                [
                    response("api1", "human", "Grok 怎么用 Docker 部署？"),
                    response(
                        "api2",
                        "assistant",
                        "用 Docker 部署 Grok 代理服务。",
                        "api1",
                    ),
                ],
                leaf="api2",
            )
        ],
    )

    app = create_app(settings)
    with TestClient(app) as client:
        upload = client.post(
            "/api/import",
            files={
                "file": ("grok.zip", export.read_bytes(), "application/zip")
            },
            data={"source": "auto"},
        )
        assert upload.status_code == 200
        job_id = upload.json()["job_id"]

        deadline = time.time() + 10
        job: dict = {}
        while time.time() < deadline:
            job = client.get(f"/api/imports/{job_id}").json()
            if job.get("status") in ("success", "failed"):
                break
            time.sleep(0.05)

        assert job["status"] == "success", job
        assert job["source"] == "grok"
        assert job["report"]["source"] == "grok"
        assert job["report"]["conversations_imported"] == 1

        search = client.get("/api/search", params={"q": "Docker"}).json()
        assert search["count"] >= 1
        assert all(hit["source"] == "grok" for hit in search["hits"])

