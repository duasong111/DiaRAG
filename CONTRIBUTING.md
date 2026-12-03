# 贡献指南

感谢你愿意改进 DiaRAG。这个项目还处于 alpha 阶段，欢迎 bug 报告、文档修正、导入器扩展和检索 / 缓存方面的改进。

## 开始之前

- 先搜索现有 issue，避免重复。
- 大功能或行为变更建议先开 issue 讨论，确认方向再写代码。
- 不要在 issue / PR 里粘贴真实聊天记录、API Key、数据库文件或 `.env`。

## 开发环境

```bash
git clone https://github.com/duasong111/DiaRAG.git
cd DiaRAG
python -m venv .venv
# Windows
.venv\Scripts\activate
# macOS / Linux
# source .venv/bin/activate

pip install -e ".[dev]"
```

需要 Python 3.10+。前端不需要 Node.js。

## 运行与测试

```bash
diarag serve --reload
pytest
ruff check .
ruff format --check .
```

MCP 冒烟测试：

```bash
.venv/Scripts/python.exe scripts/mcp_smoke_test.py
```

提交前至少保证 `pytest` 和 `ruff check .` 通过。

## 代码约定

- 使用 `from __future__ import annotations`，类型标注用内置泛型。
- 模块顶部写 docstring；公共函数写简短 docstring。
- 数据库访问统一走 `Database.connect()`。
- 后台任务异常要写回任务状态，不能静默吞掉。
- 新增依赖写进 `pyproject.toml`，并说明用途。
- 不要提交 `.env`、`data/`、`*.db`、`*.zip`、真实导出。

## 提交 PR

1. Fork 并从 `main` 新建分支。
2. 保持改动聚焦；一个 PR 解决一个问题。
3. 补测试（尤其是解析、缓存、检索、MCP 行为变更）。
4. 更新相关文档（README / docs）。
5. PR 描述写清楚：改了什么、为什么、怎么验证。

提交信息建议用简短的祈使句，例如：

```text
fix: keep blank API key when switching base URL
docs: split architecture notes out of README
feat: support sharded ChatGPT exports
```

## 报告问题

请附上：

- 操作系统、Python 版本、DiaRAG 版本；
- 复现步骤；
- 期望行为和实际行为；
- 相关日志或报错（先脱敏）。

不要附真实聊天内容；可以用 `scripts/make_sample_export.py` 生成最小复现数据。

## 安全问题

不要公开开 issue。按 [SECURITY.md](SECURITY.md) 的方式私下报告。
