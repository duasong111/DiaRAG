# 开发指南

## 环境

- Python 3.10+
- Windows / macOS / Linux
- 不需要 Node.js：前端是原生 HTML / CSS / JS，由 FastAPI 直接托管

## 本地开发

```bash
git clone https://github.com/duasong111/DiaRAG.git
cd DiaRAG

python -m venv .venv
# Windows
.venv\Scripts\activate
# macOS / Linux
# source .venv/bin/activate

pip install -e ".[dev]"
# 可选：本地嵌入模型（推荐）
pip install -e ".[fastembed]"
# 可选：LangChain 适配层（跑完整测试时也建议安装）
pip install -e ".[langchain]"
```

启动：

```bash
diarag serve --reload
# 或
python -m diarag.cli serve --reload
```

打开 `http://127.0.0.1:8000`。

### 不装真实数据也能跑

```bash
python scripts/make_sample_export.py
# 生成 samples/sample_chatgpt_export.zip
diarag import samples/sample_chatgpt_export.zip
diarag search "FastAPI 怎么部署"
```

### 用 hash 嵌入快速跑通

```bash
DIARAG_EMBED_PROVIDER=hash DIARAG_EMBED_MODEL=hash diarag serve
```

语义质量有限，只适合验证流程和跑测试。

## 测试

```bash
pytest
# 或
.venv/Scripts/python.exe -m pytest -q
```

测试覆盖：

- ChatGPT / Grok 分支裁剪、新旧导出格式、幂等导入
- 工具 / 隐藏消息过滤、切片
- 混合检索、缓存回填 / 阈值 / 晋升 / 反馈
- 长短期记忆整合 / 强化 / 遗忘
- 记忆引擎：规则提取、LLM 提取回退、去重 / 整合 / 冲突消解、已处理标记与重新扫描、老库迁移
- MCP `recall` 命中与未命中回退、长期记忆工具 CRUD / 时间线 / 关联 / 反馈
- RAG 问答 prompt
- LLM 配置存储 / 掩码 / 厂商切换 / 连通性
- 上传与问答 API

MCP 冒烟测试（启动真实 stdio 子进程，使用临时目录）：

```bash
.venv/Scripts/python.exe scripts/mcp_smoke_test.py
```

## 目录结构

```text
src/diarag/
├── config.py          # 配置（自动加载 .env）
├── db.py              # SQLite schema / 连接
├── models.py          # 数据模型
├── chunker.py         # 问答切片
├── embedder.py        # 嵌入 provider
├── retrieve.py        # 混合检索
├── memory.py          # 长短期记忆
├── memory_engine.py   # 记忆提取 / 去重 / 整合 / 冲突消解
├── cache.py           # 答案缓存
├── llm.py             # OpenAI 兼容 LLM 客户端
├── llm_config.py      # 厂商预设 + 本机 LLM 配置
├── chat.py            # RAG 问答编排
├── mcp_server.py      # MCP stdio server
├── cli.py             # 命令行
├── ingest/
│   ├── chatgpt.py     # ChatGPT 导出解析
│   ├── grok.py        # Grok 导出解析
│   └── importer.py    # 自动识别来源 + 幂等导入
└── api/
    └── main.py        # FastAPI
index/                 # 零构建前端
scripts/               # 示例生成 / MCP 冒烟测试
tests/                 # pytest
docs/                  # 文档
```

## 代码约定

- 使用 `from __future__ import annotations`，类型标注优先用内置泛型（`list[str]`、`dict[str, Any]`）。
- 文件顶部写模块 docstring，说明职责；公共函数写简短 docstring。
- 只用标准库 + 已声明的依赖；新增依赖要写进 `pyproject.toml` 并说明用途。
- 数据库访问统一走 `Database.connect()`，不要自己 `sqlite3.connect`。
- 后台任务里的异常必须写回 `import_jobs`，不能静默吞掉。
- 不要提交 `.env`、`data/`、真实聊天导出、SQLite 文件。

### 格式化与静态检查

```bash
ruff check .
ruff format --check .
```

配置在 `pyproject.toml` 的 `[tool.ruff]`。如果本地没装：

```bash
pip install -e ".[dev]"
```

## 扩展导入器

新增一个来源（例如 Claude 导出）时：

1. 在 `src/diarag/ingest/` 下新建解析模块，产出 `ParsedConversation`：
   - `source`：来源标识；
   - `source_conv_id`：源会话 ID；
   - `messages`：按时间排序的消息；
   - `qa_pairs`：配对后的问答；
   - `raw_hash`：内容哈希，用于幂等。
2. 在 `ingest/importer.py` 的 `detect_export_source()` 里识别文件；
3. 在 `import_path()` 里选择解析器；
4. 在 `ingest/__init__.py` 导出；
5. 补测试：分支裁剪、幂等、格式异常、时间戳解析。

## 数据库

Schema 在 `db.py` 的 `SCHEMA` 里，启动时 `CREATE TABLE IF NOT EXISTS`。当前没有迁移框架；修改已有表结构时需要：

- 新表：直接加进 `SCHEMA`；
- 加列：用 `ALTER TABLE` 写一次性迁移，或在 `Database._migrate()` 里做版本判断（如果后续引入）；
- 改语义：同时更新 `meta` 里的版本号，避免内存索引和缓存矩阵读到旧数据。

## 重新生成索引 / 缓存

| 场景 | 操作 |
|---|---|
| 换了嵌入模型 | 重新导入数据（旧向量维度不匹配会被跳过） |
| 导入后想提高缓存命中 | `diarag cache build` |
| 缓存里有错误答案 | 页面点「没用」，或 `POST /api/cache/{id}/feedback` |
| 删除了某个会话 | 重新导入会自动把引用它的缓存标记为 `stale` |

## 发布检查清单

- [ ] `pytest` 全绿
- [ ] `ruff check .` 通过
- [ ] `python scripts/make_sample_export.py` 能生成示例
- [ ] `scripts/mcp_smoke_test.py` 能跑通
- [ ] 更新 `CHANGELOG.md`
- [ ] 确认 `.env`、`data/`、`*.db`、`*.zip` 没有被提交
- [ ] README / docs 里的命令和路径与实际一致
- [ ] 版本号只改 `src/diarag/__init__.py`（`pyproject.toml` 动态读取）

## 调试

- FastAPI 交互式文档：`http://127.0.0.1:8000/docs`
- 健康检查：`GET /api/health`
- 缓存判定：`GET /api/cache/lookup?q=...`
- 检索：`GET /api/search?q=...`
- 导入任务：`GET /api/imports`
- MCP server 没有界面；用 `scripts/mcp_smoke_test.py` 或客户端日志排查。
