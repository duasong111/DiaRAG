"""OpenAI 兼容 LLM 客户端：chat / models / 连通性测试。"""

from __future__ import annotations

import time
from typing import Any
from urllib.parse import urlparse

import httpx

_LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1", "host.docker.internal"}


def _is_local_url(base_url: str) -> bool:
    host = (urlparse(base_url or "").hostname or "").lower()
    return host in _LOCAL_HOSTS


class LLMError(RuntimeError):
    """LLM 调用失败（配置缺失、网络错误、上游返回错误等）。"""


class LLMHTTPError(LLMError):
    def __init__(self, status_code: int, detail: str):
        self.status_code = status_code
        self.detail = detail
        super().__init__(f"LLM 返回错误（HTTP {status_code}）: {detail}")


class ChatLLM:
    """OpenAI 兼容的 Chat Completions 客户端。"""

    def __init__(
        self,
        *,
        api_key: str,
        base_url: str,
        model: str,
        timeout_sec: float = 90.0,
        max_tokens: int = 1200,
        transport: httpx.BaseTransport | None = None,
    ):
        self.api_key = (api_key or "").strip()
        self.base_url = (base_url or "https://api.deepseek.com").rstrip("/")
        self.model = model or "deepseek-chat"
        self.timeout_sec = max(1.0, float(timeout_sec))
        self.max_tokens = max(64, int(max_tokens))
        self.transport = transport

    @property
    def configured(self) -> bool:
        return bool(self.api_key) or _is_local_url(self.base_url)

    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        return headers

    def _client(self) -> httpx.Client:
        return httpx.Client(timeout=self.timeout_sec, transport=self.transport)

    def _request(
        self, method: str, path: str, *, json: dict[str, Any] | None = None
    ) -> httpx.Response:
        if not self.configured:
            raise LLMError("未配置 LLM API Key，请点右上角「模型设置」填写后保存")
        url = f"{self.base_url}{path}"
        try:
            with self._client() as client:
                return client.request(method, url, headers=self._headers(), json=json)
        except httpx.HTTPError as exc:
            raise LLMError(f"LLM 网络请求失败: {exc.__class__.__name__}") from exc

    def chat(
        self,
        messages: list[dict[str, str]],
        *,
        temperature: float = 0.2,
        max_tokens: int | None = None,
    ) -> dict[str, Any]:
        response = self._request(
            "POST",
            "/chat/completions",
            json={
                "model": self.model,
                "messages": messages,
                "temperature": temperature,
                "max_tokens": max_tokens or self.max_tokens,
                "stream": False,
            },
        )
        if response.status_code >= 400:
            detail = response.text[:300].replace("\n", " ")
            raise LLMHTTPError(response.status_code, detail)

        try:
            data = response.json()
            content = data["choices"][0]["message"]["content"]
        except (KeyError, IndexError, ValueError, TypeError) as exc:
            raise LLMError("LLM 返回格式异常") from exc

        return {
            "content": content,
            "model": data.get("model", self.model),
            "usage": data.get("usage"),
        }

    def list_models(self) -> list[str]:
        response = self._request("GET", "/models")
        if response.status_code >= 400:
            detail = response.text[:300].replace("\n", " ")
            raise LLMHTTPError(response.status_code, detail)
        try:
            data = response.json()
        except ValueError as exc:
            raise LLMError("模型列表返回格式异常") from exc
        items = data.get("data") if isinstance(data, dict) else data
        if not isinstance(items, list):
            return []
        models: list[str] = []
        for item in items:
            if isinstance(item, dict):
                model_id = item.get("id") or item.get("name")
            else:
                model_id = item
            if model_id:
                models.append(str(model_id))
        return sorted(set(models))

    def test_connection(self) -> dict[str, Any]:
        """先用 /models 探测；不支持该端点时，发一条 max_tokens=1 的最小对话。"""
        started = time.monotonic()
        models: list[str] = []
        try:
            models = self.list_models()
            latency = int((time.monotonic() - started) * 1000)
            message = (
                f"连接成功，可用模型 {len(models)} 个"
                if models
                else "连接成功（该接口未返回模型列表）"
            )
            return {
                "ok": True,
                "message": message,
                "models": models,
                "latency_ms": latency,
            }
        except LLMHTTPError as exc:
            if exc.status_code in (401, 403):
                return {
                    "ok": False,
                    "message": f"API Key 无效或没有权限（HTTP {exc.status_code}）",
                    "models": [],
                    "latency_ms": int((time.monotonic() - started) * 1000),
                }
            if exc.status_code not in (404, 405, 501):
                return {
                    "ok": False,
                    "message": str(exc),
                    "models": [],
                    "latency_ms": int((time.monotonic() - started) * 1000),
                }
        except LLMError as exc:
            return {
                "ok": False,
                "message": str(exc),
                "models": [],
                "latency_ms": int((time.monotonic() - started) * 1000),
            }

        # 端点不存在（部分厂商不支持 /models）→ 用最小对话验证
        try:
            self.chat([{"role": "user", "content": "ping"}], max_tokens=1)
        except LLMHTTPError as exc:
            message = (
                f"API Key 无效或没有权限（HTTP {exc.status_code}）"
                if exc.status_code in (401, 403)
                else str(exc)
            )
            return {
                "ok": False,
                "message": message,
                "models": [],
                "latency_ms": int((time.monotonic() - started) * 1000),
            }
        except LLMError as exc:
            return {
                "ok": False,
                "message": str(exc),
                "models": [],
                "latency_ms": int((time.monotonic() - started) * 1000),
            }
        return {
            "ok": True,
            "message": "连接成功（该接口不支持 /models，已用一次最小对话验证）",
            "models": models,
            "latency_ms": int((time.monotonic() - started) * 1000),
        }
