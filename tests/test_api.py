from __future__ import annotations

import time

from fastapi.testclient import TestClient

from diarag.api.main import create_app


def _wait_job(client: TestClient, job_id: str, timeout: float = 10.0) -> dict:
    deadline = time.time() + timeout
    job: dict = {}
    while time.time() < deadline:
        job = client.get(f"/api/imports/{job_id}").json()
        if job.get("status") in ("success", "failed"):
            return job
        time.sleep(0.05)
    return job


def test_upload_import_search_and_memory(settings, sample_zip):
    app = create_app(settings)
    with TestClient(app) as client:
        health = client.get("/api/health").json()
        assert health["status"] == "ok"
        assert health["embedder"] == "hash"

        response = client.post(
            "/api/import",
            files={"file": ("export.zip", sample_zip.read_bytes(), "application/zip")},
            data={"source": "chatgpt"},
        )
        assert response.status_code == 200
        job = _wait_job(client, response.json()["job_id"])
        assert job["status"] == "success", job
        assert job["report"]["conversations_imported"] == 2

        stats = client.get("/api/stats").json()["counts"]
        assert stats["conversations"] == 2
        assert stats["qa_pairs"] == 3
        assert stats["chunks"] == 3

        search = client.get("/api/search", params={"q": "uvicorn"}).json()
        assert search["count"] > 0
        assert any("uvicorn" in hit["text"] for hit in search["hits"])

        session_id = client.post("/api/sessions", json={"client": "test"}).json()["session_id"]
        client.post(
            f"/api/sessions/{session_id}/turns",
            json={"role": "user", "content": "FastAPI 怎么部署？"},
        )
        client.post(
            f"/api/sessions/{session_id}/turns",
            json={"role": "assistant", "content": "用 uvicorn 启动。"},
        )
        turns = client.get(f"/api/sessions/{session_id}/turns").json()
        assert turns["count"] == 2

        listing = client.get("/api/sessions").json()
        assert listing["count"] >= 1
        item = next(s for s in listing["sessions"] if s["id"] == session_id)
        assert item["turn_count"] == 2
        assert item["first_question"] == "FastAPI 怎么部署？"

        all_turns = client.get(
            f"/api/sessions/{session_id}/turns",
            params={"include_expired": "true"},
        ).json()
        assert all_turns["count"] == 2

        consolidated = client.post(f"/api/sessions/{session_id}/consolidate").json()
        assert consolidated["added"] == 1

        recall = client.get("/api/memories/recall", params={"q": "FastAPI 部署"}).json()
        assert recall["count"] >= 1
        assert "uvicorn" in recall["hits"][0]["content"]


def test_rejects_unsupported_upload(settings):
    app = create_app(settings)
    with TestClient(app) as client:
        response = client.post(
            "/api/import",
            files={"file": ("notes.txt", b"hello", "text/plain")},
        )
        assert response.status_code == 400


def test_missing_session_returns_404(settings):
    app = create_app(settings)
    with TestClient(app) as client:
        response = client.post(
            "/api/sessions/does-not-exist/turns",
            json={"role": "user", "content": "hi"},
        )
        assert response.status_code == 404


def test_chat_returns_503_without_llm_key(settings):
    app = create_app(settings)
    with TestClient(app) as client:
        config = client.get("/api/chat/config").json()
        assert config["configured"] is False

        response = client.post("/api/chat", json={"question": "你好"})
        assert response.status_code == 503
        assert "模型设置" in response.json()["detail"]


def test_chat_endpoint_with_fake_llm(settings, sample_zip, fake_llm):
    app = create_app(settings)
    with TestClient(app) as client:
        page = client.get("/")
        assert page.status_code == 200
        assert "知识库问答" in page.text

        response = client.post(
            "/api/import",
            files={"file": ("export.zip", sample_zip.read_bytes(), "application/zip")},
            data={"source": "chatgpt"},
        )
        job = _wait_job(client, response.json()["job_id"])
        assert job["status"] == "success"

        client.app.state.chat.llm = fake_llm
        chat = client.post(
            "/api/chat", json={"question": "FastAPI 怎么部署？", "top_k": 5}
        )
        assert chat.status_code == 200
        data = chat.json()
        assert "uvicorn" in data["answer"]
        assert data["sources"]
        assert data["session_id"]

        turns = client.get(f"/api/sessions/{data['session_id']}/turns").json()
        assert turns["count"] == 2


def test_pages_and_static_assets(settings):
    app = create_app(settings)
    with TestClient(app) as client:
        home = client.get("/")
        assert home.status_code == 200
        assert 'id="chatForm"' in home.text
        assert 'id="uploadBtn"' not in home.text  # 导入已拆到独立页面
        assert 'href="/import"' in home.text

        import_page = client.get("/import")
        assert import_page.status_code == 200
        assert 'id="uploadBtn"' in import_page.text
        assert 'id="jobs"' in import_page.text
        assert 'href="/import" class="active"' in import_page.text

        css = client.get("/static/style.css")
        assert css.status_code == 200
        assert ".topnav" in css.text

        js = client.get("/static/common.js")
        assert js.status_code == 200
        assert "refreshStats" in js.text


def test_cache_build_chat_hit_and_feedback(settings, sample_zip, fake_llm):
    app = create_app(settings)
    with TestClient(app) as client:
        response = client.post(
            "/api/import",
            files={"file": ("export.zip", sample_zip.read_bytes(), "application/zip")},
            data={"source": "chatgpt"},
        )
        assert _wait_job(client, response.json()["job_id"])["status"] == "success"

        built = client.post("/api/cache/build").json()
        assert built["inserted"] == 3
        stats = client.get("/api/cache/stats").json()
        assert stats["total"] == 3

        client.app.state.chat.llm = fake_llm
        chat = client.post("/api/chat", json={"question": "FastAPI 怎么部署？"})
        assert chat.status_code == 200
        data = chat.json()
        assert data["cached"] is True
        assert data["model"] == "cache"
        assert data["cache"]["status"] == "active"
        assert fake_llm.calls == 0

        cache_id = data["cache"]["id"]
        feedback = client.post(
            f"/api/cache/{cache_id}/feedback", json={"helpful": True}
        ).json()
        assert feedback["status"] == "active"

        lookup = client.get(
            "/api/cache/lookup", params={"q": "FastAPI 怎么部署？"}
        ).json()
        assert lookup["decision"] == "hit"
