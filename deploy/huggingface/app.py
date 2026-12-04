"""Hugging Face Spaces（Gradio SDK）启动入口。

Spaces 的 Docker SDK 目前是付费功能，Gradio SDK 仍然免费。
这里不使用 Gradio 界面，只借用它的容器启动 DiaRAG 自己的 FastAPI 服务。
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from pathlib import Path

import uvicorn

ROOT = Path(__file__).resolve().parent
SRC = ROOT / "src"
sys.path.insert(0, str(SRC))

os.environ.setdefault("DIARAG_HOST", "0.0.0.0")
os.environ.setdefault("DIARAG_PORT", "7860")
os.environ.setdefault("DIARAG_DEMO_MODE", "1")
os.environ.setdefault("DIARAG_EMBED_PROVIDER", "hash")
os.environ.setdefault("DIARAG_EMBED_MODEL", "hash")
os.environ.setdefault("DIARAG_EMBED_THREADS", "1")

# Gradio 容器里只有 HOME 和 /tmp 可写；数据是临时的，正好符合体验版定位。
DATA_DIR = Path(os.environ.get("DIARAG_DATA_DIR") or (Path.home() / "diarag-data"))
DATA_DIR.mkdir(parents=True, exist_ok=True)
os.environ["DIARAG_DATA_DIR"] = str(DATA_DIR)


def _run(args: list[str]) -> None:
    env = dict(os.environ, PYTHONPATH=str(SRC))
    subprocess.run(args, env=env, check=False)


def _seed_if_needed() -> None:
    if (DATA_DIR / "diarag.db").exists():
        return
    print("首次启动：导入示例数据并构建缓存…", flush=True)
    with tempfile.TemporaryDirectory() as tmp:
        sample = Path(tmp) / "sample.zip"
        _run([sys.executable, str(ROOT / "scripts" / "make_sample_export.py"), str(sample)])
        _run([sys.executable, "-m", "diarag.cli", "import", str(sample)])
    _run([sys.executable, "-m", "diarag.cli", "cache", "build"])


# ZeroGPU 硬件要求启动时至少存在一个 @spaces.GPU 函数，否则 Space 会直接
# RUNTIME_ERROR（"No @spaces.GPU function detected during startup"）。
# DiaRAG 本身不用 GPU，这里定义一个顶层占位函数满足检查；本地没有 spaces
# 包时用空装饰器兜底。
try:
    import spaces
except ImportError:  # 本地 / 非 ZeroGPU 环境

    class _SpacesStub:
        @staticmethod
        def GPU(func):  # noqa: N802 - 模拟 spaces.GPU
            return func

    spaces = _SpacesStub()  # type: ignore[assignment]


@spaces.GPU
def _zerogpu_probe() -> str:
    return "ok"


if __name__ == "__main__":
    _seed_if_needed()
    uvicorn.run(
        "diarag.api.main:app",
        host=os.environ["DIARAG_HOST"],
        port=int(os.environ["DIARAG_PORT"]),
    )
