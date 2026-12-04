"""LLM 厂商预设、本机配置存储和热替换。"""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from .llm import ChatLLM

# 常见 OpenAI 兼容厂商。models 只是建议列表，真实模型以 /models 返回为准。
PROVIDERS: list[dict[str, Any]] = [
    {
        "id": "deepseek",
        "name": "DeepSeek",
        "base_url": "https://api.deepseek.com",
        "models": ["deepseek-chat", "deepseek-reasoner"],
        "api_key_required": True,
    },
    {
        "id": "openai",
        "name": "OpenAI",
        "base_url": "https://api.openai.com/v1",
        "models": ["gpt-4o-mini", "gpt-4o", "o3-mini"],
        "api_key_required": True,
    },
    {
        "id": "moonshot",
        "name": "Moonshot / Kimi",
        "base_url": "https://api.moonshot.cn/v1",
        "models": ["moonshot-v1-8k", "moonshot-v1-32k", "moonshot-v1-128k", "kimi-latest"],
        "api_key_required": True,
    },
    {
        "id": "zhipu",
        "name": "智谱 GLM",
        "base_url": "https://open.bigmodel.cn/api/paas/v4",
        "models": ["glm-4-flash", "glm-4-plus", "glm-4-air"],
        "api_key_required": True,
    },
    {
        "id": "qwen",
        "name": "通义千问 / DashScope",
        "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "models": ["qwen-turbo", "qwen-plus", "qwen-max", "qwen-long"],
        "api_key_required": True,
    },
    {
        "id": "siliconflow",
        "name": "硅基流动 SiliconFlow",
        "base_url": "https://api.siliconflow.cn/v1",
        "models": ["Qwen/Qwen2.5-7B-Instruct", "deepseek-ai/DeepSeek-V3"],
        "api_key_required": True,
    },
    {
        "id": "openrouter",
        "name": "OpenRouter",
        "base_url": "https://openrouter.ai/api/v1",
        "models": ["openai/gpt-4o-mini", "anthropic/claude-3.5-sonnet", "deepseek/deepseek-chat"],
        "api_key_required": True,
    },
    {
        "id": "groq",
        "name": "Groq",
        "base_url": "https://api.groq.com/openai/v1",
        "models": ["llama-3.3-70b-versatile", "llama-3.1-8b-instant", "mixtral-8x7b-32768"],
        "api_key_required": True,
    },
    {
        "id": "ollama",
        "name": "Ollama（本地）",
        "base_url": "http://127.0.0.1:11434/v1",
        "models": ["qwen2.5", "llama3.1", "deepseek-r1"],
        "api_key_required": False,
    },
    {
        "id": "lmstudio",
        "name": "LM Studio（本地）",
        "base_url": "http://127.0.0.1:1234/v1",
        "models": ["local-model"],
        "api_key_required": False,
    },
    {
        "id": "custom",
        "name": "自定义 OpenAI 兼容",
        "base_url": "",
        "models": [],
        "api_key_required": False,
    },
]

PROVIDER_MAP = {provider["id"]: provider for provider in PROVIDERS}
_LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1", "host.docker.internal"}


def is_local_base_url(base_url: str) -> bool:
    host = (urlparse(base_url or "").hostname or "").lower()
    return host in _LOCAL_HOSTS


def infer_provider(base_url: str | None) -> str:
    text = (base_url or "").strip().rstrip("/").lower()
    if not text:
        return "custom"
    for provider in PROVIDERS:
        candidate = (provider.get("base_url") or "").rstrip("/").lower()
        if candidate and candidate == text:
            return str(provider["id"])
    for provider in PROVIDERS:
        candidate = (provider.get("base_url") or "").rstrip("/").lower()
        if candidate and text.startswith(candidate):
            return str(provider["id"])
    if "deepseek" in text:
        return "deepseek"
    if "openai" in text:
        return "openai"
    if "moonshot" in text or "kimi" in text:
        return "moonshot"
    if "bigmodel" in text:
        return "zhipu"
    if "dashscope" in text or "aliyuncs" in text:
        return "qwen"
    return "custom"


def normalize_base_url(value: str | None) -> str:
    text = (value or "").strip().rstrip("/")
    suffix = "/chat/completions"
    if text.lower().endswith(suffix):
        text = text[: -len(suffix)].rstrip("/")
    return text


def mask_api_key(api_key: str) -> str:
    key = (api_key or "").strip()
    if not key:
        return ""
    if len(key) <= 8:
        return "••••"
    return f"••••{key[-4:]}"


@dataclass
class LLMConfig:
    provider: str = "deepseek"
    base_url: str = "https://api.deepseek.com"
    model: str = "deepseek-chat"
    api_key: str = ""
    timeout_sec: float = 90.0
    max_tokens: int = 1200


class LLMConfigStore:
    """把页面里配置的 LLM 设置保存在本机 JSON，文件不存在时回退到 .env。"""

    def __init__(self, path: str | Path, *, fallback: LLMConfig):
        self.path = Path(path)
        self.fallback = fallback

    @property
    def source(self) -> str:
        return "ui" if self.path.exists() else "env"

    def load(self) -> LLMConfig:
        if not self.path.exists():
            return LLMConfig(**asdict(self.fallback))
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return LLMConfig(**asdict(self.fallback))
        if not isinstance(data, dict):
            return LLMConfig(**asdict(self.fallback))

        base_url = normalize_base_url(str(data.get("base_url") or self.fallback.base_url))
        provider = str(data.get("provider") or "").strip()
        if provider not in PROVIDER_MAP:
            provider = infer_provider(base_url)

        api_key = data.get("api_key")
        if api_key is None:
            api_key = self.fallback.api_key
        api_key = str(api_key).strip()
        # 页面留空表示沿用已有 key；只有地址也回到 .env 时才回退环境变量
        if not api_key and base_url.rstrip("/") == normalize_base_url(self.fallback.base_url):
            api_key = self.fallback.api_key

        return LLMConfig(
            provider=provider,
            base_url=base_url,
            model=str(data.get("model") or self.fallback.model).strip(),
            api_key=api_key,
            timeout_sec=float(data.get("timeout_sec") or self.fallback.timeout_sec),
            max_tokens=int(data.get("max_tokens") or self.fallback.max_tokens),
        )

    def save(self, config: LLMConfig) -> LLMConfig:
        normalized = LLMConfig(
            provider=config.provider if config.provider in PROVIDER_MAP else "custom",
            base_url=normalize_base_url(config.base_url),
            model=(config.model or "").strip(),
            api_key=(config.api_key or "").strip(),
            timeout_sec=max(1.0, float(config.timeout_sec)),
            max_tokens=max(64, int(config.max_tokens)),
        )
        validate_config(normalized)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(self.path.name + ".tmp")
        tmp.write_text(
            json.dumps(asdict(normalized), ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        os.replace(tmp, self.path)
        try:  # Windows 上是尽力而为；Unix 下为 0600
            os.chmod(self.path, 0o600)
        except OSError:
            pass
        return normalized

    def public(self, config: LLMConfig | None = None) -> dict[str, Any]:
        config = config or self.load()
        provider = PROVIDER_MAP.get(config.provider, PROVIDER_MAP["custom"])
        return {
            "provider": config.provider,
            "provider_name": provider.get("name", "自定义"),
            "base_url": config.base_url,
            "model": config.model,
            "configured": bool(config.api_key) or is_local_base_url(config.base_url),
            "api_key_set": bool(config.api_key),
            "api_key_masked": mask_api_key(config.api_key),
            "api_key_required": bool(provider.get("api_key_required", False)),
            "timeout_sec": config.timeout_sec,
            "max_tokens": config.max_tokens,
            "source": self.source,
        }


def validate_config(config: LLMConfig) -> None:
    if config.provider not in PROVIDER_MAP:
        raise ValueError("未知的厂商")
    if not config.base_url.startswith(("http://", "https://")):
        raise ValueError("Base URL 必须以 http:// 或 https:// 开头")
    if not config.model:
        raise ValueError("模型名不能为空")


def merge_config(
    current: LLMConfig,
    *,
    provider: str | None = None,
    base_url: str | None = None,
    model: str | None = None,
    api_key: str | None = None,
    timeout_sec: float | None = None,
    max_tokens: int | None = None,
) -> LLMConfig:
    next_provider = (provider or current.provider).strip() or "custom"
    if next_provider not in PROVIDER_MAP:
        next_provider = "custom"
    preset = PROVIDER_MAP[next_provider]
    changed_provider = next_provider != current.provider

    if (base_url or "").strip():
        next_base = base_url.strip()
    elif changed_provider:
        next_base = str(preset.get("base_url") or "")
    else:
        next_base = current.base_url

    if (model or "").strip():
        next_model = model.strip()
    elif changed_provider:
        suggestions = preset.get("models") or []
        next_model = str(suggestions[0]) if suggestions else current.model
    else:
        next_model = current.model

    next_key = api_key.strip() if api_key and api_key.strip() else current.api_key

    return LLMConfig(
        provider=next_provider,
        base_url=normalize_base_url(next_base),
        model=next_model,
        api_key=next_key,
        timeout_sec=float(timeout_sec if timeout_sec is not None else current.timeout_sec),
        max_tokens=int(max_tokens if max_tokens is not None else current.max_tokens),
    )


def build_chat_llm(config: LLMConfig, *, backend: str = "builtin") -> ChatLLM:
    if backend == "langchain":
        from .langchain_backend import LangChainChatLLM

        return LangChainChatLLM(config)  # type: ignore[return-value]
    return ChatLLM(
        api_key=config.api_key,
        base_url=config.base_url,
        model=config.model,
        timeout_sec=config.timeout_sec,
        max_tokens=config.max_tokens,
    )
