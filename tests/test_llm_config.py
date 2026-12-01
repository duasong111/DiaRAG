from __future__ import annotations

from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from diarag.api.main import create_app
from diarag.llm import ChatLLM
from diarag.llm_config import (
    LLMConfig,
    LLMConfigStore,
    infer_provider,
    mask_api_key,
    merge_config,
)


def make_store(tmp_path: Path, **overrides) -> LLMConfigStore:
    fallback = LLMConfig(
        provider="deepseek",
        base_url="https://api.deepseek.com",
        model="deepseek-chat",
        api_key="env-key-123456",
        **overrides,
    )
    return LLMConfigStore(tmp_path / "llm_config.json", fallback=fallback)


def test_store_falls_back_to_env(tmp_path: Path) -> None:
    store = make_store(tmp_path)
    config = store.load()
    assert config.provider == "deepseek"
    assert config.api_key == "env-key-123456"
    public = store.public(config)
    assert public["source"] == "env"
    assert public["api_key_masked"] == "••••3456"
    assert "env-key-123456" not in str(public)


def test_store_save_roundtrip_and_mask(tmp_path: Path) -> None:
    store = make_store(tmp_path)
    saved = store.save(
        LLMConfig(
            provider="openai",
            base_url="https://api.openai.com/v1/",
            model="gpt-4o-mini",
            api_key="sk-test-abcd1234",
        )
    )
    assert saved.base_url == "https://api.openai.com/v1"
    loaded = store.load()
    assert loaded.provider == "openai"
    assert loaded.api_key == "sk-test-abcd1234"
    public = store.public(loaded)
    assert public["source"] == "ui"
    assert public["api_key_masked"] == "••••1234"
    assert "sk-test" not in str(public)


def test_store_blank_key_keeps_saved_key(tmp_path: Path) -> None:
    store = make_store(tmp_path)
    store.save(
        LLMConfig(
            provider="openai",
            base_url="https://api.openai.com/v1",
            model="gpt-4o-mini",
            api_key="sk-keep-me-1234",
        )
    )
    merged = merge_config(store.load(), api_key=None, model="gpt-4o")
    assert merged.api_key == "sk-keep-me-1234"
    assert merged.model == "gpt-4o"


def test_blank_key_keeps_existing_key_when_base_changes(tmp_path: Path) -> None:
    store = make_store(tmp_path)
    merged = merge_config(
        store.load(),
        provider="openai",
        base_url="https://api.openai.com/v1",
        api_key=None,
    )
    assert merged.api_key == "env-key-123456"  # 留空表示沿用已有 key


def test_merge_switch_provider_fills_defaults() -> None:
    current = LLMConfig(
        provider="deepseek",
        base_url="https://api.deepseek.com",
        model="deepseek-chat",
        api_key="k",
    )
    merged = merge_config(current, provider="openai")
    assert merged.base_url == "https://api.openai.com/v1"
    assert merged.model == "gpt-4o-mini"
    assert merged.api_key == "k"


def test_infer_provider() -> None:
    assert infer_provider("https://api.deepseek.com") == "deepseek"
    assert infer_provider("https://api.openai.com/v1") == "openai"
    assert infer_provider("https://dashscope.aliyuncs.com/compatible-mode/v1") == "qwen"
    assert infer_provider("https://example.com/v1") == "custom"
    assert infer_provider("") == "custom"


def test_mask_api_key() -> None:
    assert mask_api_key("") == ""
    assert mask_api_key("short") == "••••"
    assert mask_api_key("sk-1234567890") == "••••7890"


def test_save_rejects_invalid_base_url(tmp_path: Path) -> None:
    store = make_store(tmp_path)
    with pytest.raises(ValueError):
        store.save(LLMConfig(provider="custom", base_url="ftp://x", model="m", api_key=""))


def test_local_url_needs_no_key() -> None:
    local = ChatLLM(api_key="", base_url="http://127.0.0.1:11434/v1", model="qwen2.5")
    assert local.configured
    remote = ChatLLM(api_key="", base_url="https://api.example.com/v1", model="x")
    assert not remote.configured


def test_test_connection_reads_models() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v1/models"
        assert request.headers["Authorization"] == "Bearer sk-test"
        return httpx.Response(
            200, json={"data": [{"id": "model-b"}, {"id": "model-a"}]}
        )

    llm = ChatLLM(
        api_key="sk-test",
        base_url="https://example.com/v1",
        model="model-a",
        transport=httpx.MockTransport(handler),
    )
    result = llm.test_connection()
    assert result["ok"] is True
    assert result["models"] == ["model-a", "model-b"]
    assert result["latency_ms"] >= 0


def test_test_connection_reports_bad_key() -> None:
    transport = httpx.MockTransport(
        lambda request: httpx.Response(401, json={"error": "invalid key"})
    )
    llm = ChatLLM(
        api_key="sk-bad", base_url="https://example.com/v1", model="x", transport=transport
    )
    result = llm.test_connection()
    assert result["ok"] is False
    assert "API Key" in result["message"]


def test_test_connection_falls_back_to_chat() -> None:
    paths: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        paths.append(request.url.path)
        if request.url.path.endswith("/models"):
            return httpx.Response(404, json={"error": "not found"})
        return httpx.Response(
            200, json={"choices": [{"message": {"content": "pong"}}], "model": "x"}
        )

    llm = ChatLLM(
        api_key="sk-test",
        base_url="https://example.com/v1",
        model="x",
        transport=httpx.MockTransport(handler),
    )
    result = llm.test_connection()
    assert result["ok"] is True
    assert paths == ["/v1/models", "/v1/chat/completions"]


def test_llm_config_api_roundtrip(settings) -> None:
    app = create_app(settings)
    with TestClient(app) as client:
        config = client.get("/api/llm/config").json()
        assert config["provider"] == "deepseek"
        assert config["api_key_set"] is False
        assert config["source"] == "env"

        providers = client.get("/api/llm/providers").json()["providers"]
        assert any(p["id"] == "deepseek" for p in providers)
        assert any(p["id"] == "ollama" and p["api_key_required"] is False for p in providers)

        saved = client.post(
            "/api/llm/config",
            json={
                "provider": "openai",
                "base_url": "https://api.openai.com/v1",
                "model": "gpt-4o-mini",
                "api_key": "sk-test-1234",
            },
        )
        assert saved.status_code == 200
        body = saved.json()
        assert body["api_key_masked"] == "••••1234"
        assert "sk-test" not in str(body)
        assert body["source"] == "ui"

        chat_config = client.get("/api/chat/config").json()
        assert chat_config["configured"] is True
        assert chat_config["provider"] == "openai"
        assert chat_config["model"] == "gpt-4o-mini"

        # 保存后立即热替换，新请求用的是新模型
        assert app.state.llm.model == "gpt-4o-mini"
        assert app.state.chat.llm.model == "gpt-4o-mini"


def test_llm_config_api_rejects_bad_base_url(settings) -> None:
    app = create_app(settings)
    with TestClient(app) as client:
        response = client.post(
            "/api/llm/config",
            json={"provider": "custom", "base_url": "ftp://x", "model": "m", "api_key": ""},
        )
        assert response.status_code == 400
        test_response = client.post(
            "/api/llm/test",
            json={"provider": "custom", "base_url": "not-a-url", "model": "m", "api_key": ""},
        )
        assert test_response.status_code == 400

        # 切到「自定义」但不填地址/模型，不应该悄悄沿用旧厂商配置
        custom = client.post("/api/llm/config", json={"provider": "custom"})
        assert custom.status_code == 400
