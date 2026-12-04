from __future__ import annotations

from dataclasses import replace

from fastapi.testclient import TestClient

from diarag.api.main import create_app
from diarag.demo import DailyCounter, SlidingWindowLimiter


def test_sliding_window_limiter():
    limiter = SlidingWindowLimiter(2, 3600)
    assert limiter.allow("a")
    assert limiter.allow("a")
    assert not limiter.allow("a")
    assert limiter.allow("b")


def test_daily_counter():
    counter = DailyCounter(2)
    assert counter.allow()
    assert counter.allow()
    assert not counter.allow()
    assert counter.snapshot()["count"] == 2


def test_demo_mode_guards(settings):
    app = create_app(
        replace(settings, demo_mode=True, demo_chat_per_hour=1, demo_llm_daily_calls=10)
    )
    with TestClient(app) as client:
        assert client.get("/api/stats").json()["demo"] is True
        assert client.get("/api/chat/config").json()["demo"] is True
        assert client.get("/api/health").json()["demo"] is True

        blocked = client.post(
            "/api/llm/config",
            json={"provider": "deepseek", "model": "deepseek-chat"},
        )
        assert blocked.status_code == 403

        blocked = client.post("/api/cache/build")
        assert blocked.status_code == 403


def test_demo_chat_rate_limit(settings, fake_llm):
    app = create_app(
        replace(settings, demo_mode=True, demo_chat_per_hour=1, demo_llm_daily_calls=10)
    )
    with TestClient(app) as client:
        app.state.chat.llm = fake_llm
        app.state.llm = fake_llm

        first = client.post("/api/chat", json={"question": "体验版限流测试"})
        assert first.status_code == 200

        second = client.post("/api/chat", json={"question": "体验版限流测试"})
        assert second.status_code == 429


def test_demo_allows_user_supplied_key(settings, fake_llm, monkeypatch):
    import diarag.api.main as api_main

    app = create_app(
        replace(settings, demo_mode=True, demo_chat_per_hour=5, demo_llm_daily_calls=10)
    )
    with TestClient(app) as client:
        app.state.chat.llm = fake_llm
        monkeypatch.setattr(api_main, "build_chat_llm", lambda config, **kwargs: fake_llm)

        res = client.post(
            "/api/chat",
            json={
                "question": "用我自己的 key 回答",
                "llm": {"provider": "deepseek", "api_key": "sk-test"},
            },
        )
        assert res.status_code == 200
        assert res.json()["model"] == "fake-llm"
        assert fake_llm.calls == 1

    # 用户带来的 key 只用于本次请求，不会写进服务器配置
    assert not (settings.data_dir / "llm_config.json").exists()


def test_demo_llm_test_is_allowed_but_not_persisted(settings):
    app = create_app(replace(settings, demo_mode=True))
    with TestClient(app) as client:
        res = client.post(
            "/api/llm/test",
            json={"provider": "deepseek", "model": "deepseek-chat"},
        )
        # 体验版可以测试连接；没有 key 时返回 ok=false，而不是之前的 403 禁止操作
        assert res.status_code == 200
        data = res.json()
        assert data["ok"] is False
        assert data["persisted"] is False
