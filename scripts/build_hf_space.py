"""把仓库打包成一个可以直接推送到 Hugging Face Spaces 的目录。

Spaces 的 Docker SDK 目前是付费功能，所以默认生成免费的 Gradio SDK 版本：
它不弹 Gradio 界面，只用容器启动 DiaRAG 自己的 FastAPI 服务。
`--sdk static` 生成纯静态预览：只有前端页面，API 由 `mock-api.js` 拦截，
适合先把界面公开展示出来（没有后端、没有真实数据）。

用法：

    python scripts/build_hf_space.py --repo <用户名>/<space名>
    python scripts/build_hf_space.py --repo <用户名>/<space名> --sdk static
    python scripts/build_hf_space.py --repo <用户名>/<space名> --sdk docker  # 付费 Docker

生成 `build/hf-space/`（static 为 `build/hf-static/`）后，按脚本末尾提示推送即可。
重复执行会覆盖内容，但保留该目录里的 `.git`，方便增量更新。
"""

from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BUILD = ROOT / "build"
DEPLOY = ROOT / "deploy" / "huggingface"

DIRS = ("src", "index", "scripts")
IGNORE = shutil.ignore_patterns(
    "__pycache__",
    "*.pyc",
    "*.pyo",
    ".pytest_cache",
    ".ruff_cache",
    ".DS_Store",
    "*.db",
    "*.db-wal",
    "*.db-shm",
    "samples",
    "data",
)

FILE_SOURCES = {
    "gradio": {
        "app.py": DEPLOY / "app.py",
        "requirements.txt": DEPLOY / "requirements.txt",
        "LICENSE": ROOT / "LICENSE",
    },
    "docker": {
        "Dockerfile": DEPLOY / "Dockerfile",
        "docker-entrypoint.sh": ROOT / "docker-entrypoint.sh",
        "pyproject.toml": ROOT / "pyproject.toml",
        "LICENSE": ROOT / "LICENSE",
    },
}

# 静态 Space 没有后端，页面里的链接和资源路径要改成静态主机能直接找到的形式。
STATIC_REPLACEMENTS = (
    ('href="/import"', 'href="/import.html"'),
    (
        '<script src="/static/common.js"></script>',
        '<script src="/static/mock-api.js"></script>\n  <script src="/static/common.js"></script>',
    ),
)
STATIC_PAGES = ("index.html", "import.html")
STATIC_ASSETS = ("style.css", "common.js")


def _clear(out: Path) -> None:
    """清空输出目录，但保留 .git，避免每次更新都丢失远程和历史。"""
    if not out.exists():
        out.mkdir(parents=True)
        return
    for child in out.iterdir():
        if child.name == ".git":
            continue
        if child.is_dir():
            shutil.rmtree(child)
        else:
            child.unlink()


def build_static(out: Path) -> Path:
    """生成纯静态预览目录：页面 + 样式 + mock API。"""
    _clear(out)
    shutil.copy2(DEPLOY / "README.static.md", out / "README.md")

    static_dir = out / "static"
    static_dir.mkdir()
    for name in STATIC_ASSETS:
        shutil.copy2(ROOT / "index" / name, static_dir / name)
    shutil.copy2(DEPLOY / "mock-api.js", static_dir / "mock-api.js")

    for page in STATIC_PAGES:
        text = (ROOT / "index" / page).read_text(encoding="utf-8")
        for old, new in STATIC_REPLACEMENTS:
            if old not in text:
                raise ValueError(f"{page} 里找不到预期的片段：{old}")
            text = text.replace(old, new)
        (out / page).write_text(text, encoding="utf-8")

    return out


def build(out: Path, sdk: str = "gradio") -> Path:
    if sdk == "static":
        return build_static(out)
    if sdk not in FILE_SOURCES:
        raise ValueError(f"不支持的 SDK: {sdk}")
    _clear(out)

    shutil.copy2(DEPLOY / f"README.{sdk}.md", out / "README.md")
    for name, source in FILE_SOURCES[sdk].items():
        shutil.copy2(source, out / name)
    for name in DIRS:
        shutil.copytree(ROOT / name, out / name, ignore=IGNORE)

    return out


def _print_next_steps(sdk: str, shown: Path, remote: str) -> None:
    print("下一步：")
    if sdk == "static":
        print("  1. 在 https://huggingface.co/new-space 新建 Space：")
        print("       SDK 选 Static，模板选 Blank（完全免费）")
        print("  2. 进入生成的目录，推送到 Space 仓库：")
    else:
        print("  1. 在 https://huggingface.co/new-space 新建 Space：")
        if sdk == "gradio":
            print("       SDK 选 Gradio，模板选 Blank，硬件选 CPU Basic（免费）")
        else:
            print("       SDK 选 Docker，模板选 Blank（注意：Docker SDK 目前需要付费）")
        print("  2. 进入生成的目录，推送到 Space 仓库：")
    print(f"       cd {shown}")
    print("       git init -b main            # 首次")
    print(f"       git remote add origin {remote}")
    print("       git add .")
    print('       git commit -m "deploy: DiaRAG demo"')
    print("       git push -u origin main --force   # 首次会覆盖 Space 自带的初始提交")
    print()
    print("  推送时用户名填 Hugging Face 用户名，密码填有 write 权限的 Access Token。")
    if sdk == "static":
        print("  静态 Space 无需构建，推送后几十秒即可在 Space 页面打开。")
    else:
        print("  首次构建约 3-8 分钟，完成后 Space 页面会显示公开地址。")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="生成 Hugging Face Spaces 部署目录")
    parser.add_argument(
        "--out",
        type=Path,
        default=None,
        help="输出目录（默认 build/hf-space；--sdk static 时为 build/hf-static）",
    )
    parser.add_argument(
        "--repo",
        help="Space 仓库，形如 用户名/space名；填了会打印可直接执行的命令",
    )
    parser.add_argument(
        "--sdk",
        choices=("gradio", "docker", "static"),
        default="gradio",
        help="Space 使用的 SDK；gradio 免费（默认），static 只有界面，docker 目前需要付费",
    )
    args = parser.parse_args(argv)

    default_name = "hf-static" if args.sdk == "static" else "hf-space"
    out = args.out or BUILD / default_name
    if not out.is_absolute():
        out = ROOT / out
    build(out, args.sdk)

    remote = (
        f"https://huggingface.co/spaces/{args.repo}"
        if args.repo
        else "https://huggingface.co/spaces/<用户名>/<space名>"
    )
    shown = out.relative_to(ROOT) if out.is_relative_to(ROOT) else out
    print(f"已生成（{args.sdk}）: {out}")
    print()
    _print_next_steps(args.sdk, shown, remote)
    return 0


if __name__ == "__main__":
    sys.exit(main())
