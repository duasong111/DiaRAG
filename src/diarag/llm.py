from __future__ import annotations

from typing import Any

import httpx


class LLMError(RuntimeError):
    """LLM 调用失败（配置缺失、网络错误、上游返回错误等）。"""


class ChatLLM:
    """OpenAI 兼容的 Chat Completions 客户端（DeepSeek 默认）。"""

    def __init__(
        self,
        *,
        api_key: str,
        base_url: str,
        model: str,
        timeout_sec: float = 90.0,
        max_tokens: int = 1200,
    ):
        self.api_key = (api_key or "").strip()
        self.base_url = (base_url or "https://api.deepseek.com").rstrip("/")
        self.model = model or "deepseek-chat"
        self.timeout_sec = max(1.0, float(timeout_sec))
        self.max_tokens = max(64, int(max_tokens))

    @property
    def configured(self) -> bool:
        return bool(self.api_key)

    def chat(
        self,
        messages: list[dict[str, str]],
        *,
        temperature: float = 0.2,
        max_tokens: int | None = None,
    ) -> dict[str, Any]:
        if not self.configured:
            raise LLMError("未配置 LLM_API_KEY，请在 .env 中填写后重启服务")

        url = f"{self.base_url}/chat/completions"
        payload = {
            "model": self.model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens or self.max_tokens,
            "stream": False,
        }
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        try:
            with httpx.Client(timeout=self.timeout_sec) as client:
                response = client.post(url, headers=headers, json=payload)
        except httpx.HTTPError as exc:
            raise LLMError(f"LLM 网络请求失败: {exc.__class__.__name__}") from exc

        if response.status_code >= 400:
            detail = response.text[:300].replace("\n", " ")
            raise LLMError(f"LLM 返回错误（HTTP {response.status_code}）: {detail}")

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
