"""运行配置：环境变量、.env 加载和默认路径。"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

PACKAGE_ROOT = Path(__file__).resolve().parent
PROJECT_ROOT = PACKAGE_ROOT.parent.parent

# 读取 .env（优先项目根目录，其次当前工作目录；不覆盖已存在的环境变量）
_ENV_FILE = PROJECT_ROOT / ".env"
if not _ENV_FILE.is_file():
    _ENV_FILE = Path.cwd() / ".env"
load_dotenv(_ENV_FILE, override=False)


def _default_data_dir() -> Path:
    """源码运行时用仓库下的 data/；安装后（没有 pyproject.toml）用 ~/.diarag。"""
    if (PROJECT_ROOT / "pyproject.toml").is_file():
        return PROJECT_ROOT / "data"
    return Path.home() / ".diarag"


def find_static_dir() -> Path:
    """定位前端静态目录：源码在仓库 index/，wheel 安装在 site-packages/index。"""
    candidates = [PROJECT_ROOT / "index", PACKAGE_ROOT.parent / "index"]
    for candidate in candidates:
        if candidate.is_dir():
            return candidate
    return candidates[0]


def _env(name: str, default: str) -> str:
    value = os.environ.get(name)
    return value if value not in (None, "") else default


def _env_int(name: str, default: int) -> int:
    try:
        return int(_env(name, str(default)))
    except ValueError:
        return default


def _env_float(name: str, default: float) -> float:
    try:
        return float(_env(name, str(default)))
    except ValueError:
        return default


def _chat_backend() -> str:
    value = _env("DIARAG_CHAT_BACKEND", "builtin").strip().lower()
    return value if value in {"builtin", "langchain"} else "builtin"


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    db_path: Path
    upload_dir: Path
    model_cache_dir: Path
    embed_provider: str
    embed_model: str
    query_prefix: str
    user_id: str
    short_term_ttl_hours: float
    max_upload_bytes: int
    max_json_bytes: int
    host: str
    port: int
    # fastembed/ONNX 线程数；0 = 自动（min(16, CPU 核数)）
    embed_threads: int = 0
    # LLM（默认读取 .env 中的 LLM_API_KEY / LLM_BASE_URL / LLM_MODEL_ID）
    llm_api_key: str = ""
    llm_base_url: str = "https://api.deepseek.com"
    llm_model: str = "deepseek-chat"
    llm_timeout_sec: float = 90.0
    llm_max_tokens: int = 1200
    # 问答后端：builtin = 现有实现；langchain = LangChain 适配层
    chat_backend: str = "builtin"
    # 公开 demo：只读配置 + 限流（0 表示不限制）
    demo_mode: bool = False
    demo_chat_per_hour: int = 20
    demo_import_per_hour: int = 3
    demo_llm_daily_calls: int = 300
    # 记忆引擎：导入后自动提取（规则，不调用 LLM）；LLM 只在显式请求时使用
    memory_engine_auto: bool = True
    memory_engine_limit: int = 200

    @classmethod
    def from_env(cls) -> Settings:
        data_dir = Path(_env("DIARAG_DATA_DIR", str(_default_data_dir()))).expanduser().resolve()
        db_path = Path(_env("DIARAG_DB_PATH", str(data_dir / "diarag.db"))).expanduser().resolve()
        upload_dir = (
            Path(_env("DIARAG_UPLOAD_DIR", str(data_dir / "uploads"))).expanduser().resolve()
        )
        model_cache_dir = (
            Path(_env("DIARAG_MODEL_CACHE_DIR", str(data_dir / "models"))).expanduser().resolve()
        )
        return cls(
            data_dir=data_dir,
            db_path=db_path,
            upload_dir=upload_dir,
            model_cache_dir=model_cache_dir,
            # auto: fastembed -> sentence-transformers -> hash（离线兜底）
            embed_provider=_env("DIARAG_EMBED_PROVIDER", "auto").strip().lower(),
            embed_model=_env("DIARAG_EMBED_MODEL", "BAAI/bge-small-zh-v1.5").strip(),
            query_prefix=_env("DIARAG_QUERY_PREFIX", ""),
            user_id=_env("DIARAG_USER_ID", "local").strip(),
            short_term_ttl_hours=_env_float("DIARAG_SHORT_TERM_TTL_HOURS", 24.0),
            max_upload_bytes=_env_int("DIARAG_MAX_UPLOAD_MB", 2048) * 1024 * 1024,
            # conversations.json 解压后的上限，防 zip 炸弹
            max_json_bytes=_env_int("DIARAG_MAX_JSON_MB", 4096) * 1024 * 1024,
            host=_env("DIARAG_HOST", "127.0.0.1"),
            # 云平台通常注入 PORT（Render / Railway / Cloud Run），本地仍用 DIARAG_PORT
            port=_env_int("DIARAG_PORT", _env_int("PORT", 8000)),
            embed_threads=_env_int("DIARAG_EMBED_THREADS", 0),
            llm_api_key=_env("DIARAG_LLM_API_KEY", _env("LLM_API_KEY", "")).strip(),
            llm_base_url=_env(
                "DIARAG_LLM_BASE_URL", _env("LLM_BASE_URL", "https://api.deepseek.com")
            ).strip(),
            llm_model=_env("DIARAG_LLM_MODEL", _env("LLM_MODEL_ID", "deepseek-chat")).strip(),
            llm_timeout_sec=_env_float("DIARAG_LLM_TIMEOUT_SEC", 90.0),
            llm_max_tokens=_env_int("DIARAG_LLM_MAX_TOKENS", 1200),
            chat_backend=_chat_backend(),
            demo_mode=_env("DIARAG_DEMO_MODE", "0").strip().lower() in {"1", "true", "yes", "on"},
            demo_chat_per_hour=_env_int("DIARAG_DEMO_CHAT_PER_HOUR", 20),
            demo_import_per_hour=_env_int("DIARAG_DEMO_IMPORT_PER_HOUR", 3),
            demo_llm_daily_calls=_env_int("DIARAG_DEMO_LLM_DAILY_CALLS", 300),
            memory_engine_auto=_env("DIARAG_MEMORY_ENGINE_AUTO", "1").strip().lower()
            in {"1", "true", "yes", "on"},
            memory_engine_limit=_env_int("DIARAG_MEMORY_ENGINE_LIMIT", 200),
        )
