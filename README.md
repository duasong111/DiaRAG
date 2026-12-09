# DiaRAG

[![Python](https://img.shields.io/badge/python-3.10%2B-blue)](https://www.python.org/)
[![License](https://img.shields.io/badge/license-MIT-green)](LICENSE)
[![Status](https://img.shields.io/badge/status-alpha-orange)](#项目状态)
[![Hugging Face Spaces](https://img.shields.io/badge/%F0%9F%A4%97%20Hugging%20Face-Spaces-yellow)](docs/deploy.md)
[![UI Preview](https://img.shields.io/badge/UI%20Preview-%E2%9C%A8%20Static%20Demo-blue)](https://duasong-diarag-static.static.hf.space/)

个人 AI 对话记忆库：导入 ChatGPT / Grok 聊天记录，做切片、嵌入、混合检索，并提供长短期记忆。通过 MCP 让 AI 在回答重复问题前先查历史，命中就直接复用，减少重复推理和 token 消耗。

> [在线界面预览](https://duasong-diarag-static.static.hf.space/)（静态页面，无后端、示例数据）· [English summary](README.en.md) · [完整文档](docs/README.md) · [使用指南](docs/user-guide.md)

## 它解决什么问题

你和 AI 的很多对话是有长期价值的：排查过的报错、定下来的方案、写过的命令、踩过的坑。但换一个会话、换一个客户端，这些经验就丢了，只能重新问一遍。

DiaRAG 把导出的历史对话变成**可检索的本地知识库**，再通过 MCP 接到你日常用的 AI 客户端：

```text
你：上次那个 FastAPI 部署是怎么配的？
AI：（先 recall）上次问答：2026-11-20
    用 uvicorn 启动，Nginx 反代到 127.0.0.1:8000，systemd 托管……
    —— 直接复用历史，不重新推理
```

## 功能

- **导入**：ChatGPT 旧版 / 新版分片导出、Grok 导出，上传 `.zip` 自动识别；重复导入幂等
- **只保留激活分支**：跳过被「重新生成」丢弃的旧回答，避免污染检索
- **混合检索**：向量检索 + SQLite FTS5（trigram，中文友好），RRF 融合
- **长短期记忆**：短期会话窗口 + 长期记忆（重要性、强度、遗忘曲线）
- **自动化记忆引擎**：导入后自动提取事实/偏好/决定，并做去重、整合和冲突消解
- **答案缓存**：历史问答回填 + 语义匹配，命中直接返回，不调用 LLM
- **多厂商 LLM**：页面切换 DeepSeek / OpenAI / Kimi / 智谱 / 通义 / 硅基流动 / OpenRouter / Groq / Ollama / LM Studio / 自定义
- **MCP server**：14 个工具，`recall` 一次调用完成「缓存优先 + 未命中检索」，另有 `save_memory` / `search_timeline` / `memory_feedback` 等长期记忆工具
- **可选 LangChain 后端**：`DIARAG_CHAT_BACKEND=langchain` 时用 LCEL 编排调用，检索/缓存/记忆不变
- **零构建前端**：FastAPI + 原生 HTML / CSS / JS，两个页面（问答 / 导入）

## 快速开始

需要 Python 3.10+。

```bash
git clone https://github.com/duasong111/DiaRAG.git
cd DiaRAG

python -m venv .venv
# Windows
.venv\Scripts\activate
# macOS / Linux
# source .venv/bin/activate

pip install -e ".[dev]"

# 可选：本地嵌入模型（推荐，中文效果远好于兜底 hash）
pip install -e ".[fastembed]"
```

启动：

```bash
diarag serve
# 打开 http://127.0.0.1:8000
```

配置模型（二选一）：

1. **页面（推荐）**：右上角「模型设置」→ 选厂商 → 填 API Key → 测试连接 → 保存并生效。
2. **`.env`**：`cp .env.example .env`，填写 `LLM_API_KEY` / `LLM_BASE_URL` / `LLM_MODEL_ID`。页面配置优先于 `.env`。

导入数据：

```bash
python scripts/make_sample_export.py   # 没有真实导出时先生成演示文件
diarag import samples/sample_chatgpt_export.zip

# 或者打开页面 → 顶部「导入数据」→ 上传 ChatGPT / Grok 导出的 zip
```

命令行常用：

```bash
diarag search "FastAPI 怎么部署"   # 混合检索
diarag cache build                 # 把导入的问答回填进答案缓存（幂等）
diarag cache stats
diarag stats
diarag mcp                         # 启动 MCP server（stdio）
```

## 页面

| 页面 | 路径 | 用途 |
|---|---|---|
| 知识库问答 | `/` | 提问、检索历史、左侧会话列表、模型设置 |
| 导入数据 | `/import` | 上传导出文件、查看导入进度 |

`diarag serve` 同时托管两个页面和静态资源。

> 想部署成公网体验版？见 [部署指南](docs/deploy.md)。GitHub Pages 只能托管静态页面，Vercel 的 Serverless 文件系统也不适合 SQLite；推荐 Hugging Face Spaces（免费、无需银行卡）。

## 部署到公网

推荐 **Hugging Face Spaces**：免费、不需要银行卡。Spaces 的 Docker SDK 目前是付费功能，所以部署脚本默认生成免费的 **Gradio SDK** 版本，用它的容器直接启动 DiaRAG 的 FastAPI 服务。

```bash
python scripts/build_hf_space.py --repo <你的用户名>/<space名>
cd build/hf-space
git init -b main
git remote add origin https://huggingface.co/spaces/<你的用户名>/<space名>
git add .
git commit -m "deploy: DiaRAG demo"
git push -u origin main --force
```

在 [huggingface.co/new-space](https://huggingface.co/new-space) 新建 **Gradio / Blank** Space 后执行上面的推送，构建完成即可访问 `https://<用户名>-<space名>.hf.space`。

- 服务器**不需要** LLM Key：示例问题会命中答案缓存；
- 访客想体验 AI 回答时，在页面「模型设置」填自己的 Key，Key 只保存在访客浏览器；
- 免费 Space 48 小时无人访问会休眠，访问时自动唤醒；
- 磁盘是临时的，重启/重建后数据重置，并自动重新灌示例数据；
- 默认开启体验版限流：每 IP 每小时 20 次问答 / 3 次导入，全局每天 300 次问答；
- 详细步骤、免费层限制和每日重置方案见 [部署指南](docs/deploy.md)；也保留了 [Render 方案](docs/deploy.md#备选render)。

## MCP 接入

`diarag mcp` 启动 stdio MCP server，和 Web 服务共用同一个 SQLite。以 Claude Code 为例，在项目根目录新建 `.mcp.json`：

```json
{
  "mcpServers": {
    "diarag": {
      "command": "D:\\path\\to\\DiaRAG\\.venv\\Scripts\\python.exe",
      "args": ["-m", "diarag.cli", "mcp"],
      "env": {
        "DIARAG_DATA_DIR": "D:\\path\\to\\DiaRAG\\data",
        "PYTHONIOENCODING": "utf-8"
      }
    }
  }
}
```

14 个工具：

| 工具 | 作用 |
|---|---|
| `recall` | 先查缓存，未命中自动检索；核心工具 |
| `get_conversation` | 读取整段历史会话 |
| `save_qa` | 把一轮问答写回知识库和缓存 |
| `save_turn` | 只写短期记忆 |
| `feedback` | 校正缓存答案 |
| `recall_memory` | 语义检索长期记忆 |
| `save_memory` | 保存长期记忆（带冲突检测） |
| `update_memory` | 修改记忆并重建向量 |
| `delete_memory` | 删除记忆（默认软删除） |
| `search_timeline` | 按时间范围 + 关键词查记忆 |
| `get_related_memories` | 查看关联记忆 |
| `memory_feedback` | 强化 / 拒绝 / 纠正记忆 |
| `import_history` | 导入本机导出文件 |
| `stats` | 统计 |

Trae、Claude Desktop、Cursor、DeepSeek Harness 的配置，以及「为什么 Harness 不会自动写回」，见 [MCP 参考](docs/mcp.md)。

## 文档

| 文档 | 内容 |
|---|---|
| [使用指南](docs/user-guide.md) | 导出 ChatGPT / Grok、导入、配置模型、Trae / Claude / Cursor / Harness 接入、FAQ |
| [架构设计](docs/architecture.md) | 导入管线、数据表、切片、嵌入、检索、记忆、缓存、问答流程 |
| [配置说明](docs/configuration.md) | 环境变量、厂商预设、优先级、嵌入模型、上传限制 |
| [MCP 参考](docs/mcp.md) | 工具协议、客户端配置、写回策略、排查 |
| [HTTP API](docs/api.md) | 路由、参数、响应、错误码 |
| [部署指南](docs/deploy.md) | 部署到 Hugging Face Spaces / Render / Docker 公网演示、免费层限制 |
| [开发指南](docs/development.md) | 本地开发、测试、目录结构、扩展导入器、发布清单 |

## 架构一览

```text
ChatGPT / Grok 导出
        │
        ▼
 ingest/chatgpt.py · grok.py     只保留激活分支
        │
        ▼
    ingest/importer.py           幂等 upsert
        │
        ├── chunker.py           按问答切片
        └── embedder.py          向量化
        │
        ▼
   SQLite (WAL) + FTS5
        │
        ├── retrieve.py          向量 + FTS → RRF
        ├── memory.py            短期 / 长期记忆
        ├── memory_engine.py     记忆提取 / 去重 / 整合 / 冲突消解
        └── cache.py             答案缓存
        │
        ▼
     chat.py                   缓存 → 检索 → 记忆 → LLM
        │
        ├── api/main.py          FastAPI + 两页前端
        └── mcp_server.py        MCP stdio server
```

## 项目结构

```text
src/diarag/          # Python 包
  ingest/            # ChatGPT / Grok 解析与导入
  api/main.py        # FastAPI
  mcp_server.py      # MCP stdio server
  chat.py            # RAG 编排
  cache.py           # 答案缓存
  memory.py          # 长短期记忆
  memory_engine.py   # 记忆引擎（提取/去重/整合/冲突）
  retrieve.py        # 混合检索
  llm.py             # OpenAI 兼容客户端
  llm_config.py      # 厂商预设 + 本机配置
index/               # 零构建前端
scripts/             # 示例生成 / MCP 冒烟测试 / Space 打包
deploy/huggingface/  # Hugging Face Spaces 部署文件
tests/               # pytest
docs/                # 文档
```

## 测试

```bash
pytest
```

MCP 冒烟测试（临时目录，不碰现有数据）：

```bash
.venv/Scripts/python.exe scripts/mcp_smoke_test.py
```

测试覆盖分支裁剪、新旧导出格式、幂等导入、过滤、切片、检索、记忆、缓存、MCP、LLM 配置和 API。详见 [开发指南](docs/development.md#测试)。

## 隐私

- 数据库是本地 SQLite；源码运行默认 `data/diarag.db`，普通安装默认 `~/.diarag/diarag.db`。
- MCP server 使用 stdio，只由本机客户端拉起，不监听端口。
- 只有真正调用 LLM 时，问题、检索片段和记忆才会发给你选择的厂商；缓存命中时不调用 LLM。
- `.env`、`data/`、`*.db`、`*.zip` 已在 `.gitignore` 中。
- 不要把真实聊天导出、API Key 或数据库发到 issue / PR。

## 项目状态

当前是 `0.1.0` alpha：核心流程可用，但数据库 schema、API 和配置项仍可能调整。适合个人本地使用和试验，不建议直接作为多用户服务部署。

已知限制：

- 没有认证和权限控制，默认只监听 `127.0.0.1`。
- SQLite + 内存向量矩阵适合单机几十万 chunk。
- Trae / Harness 等客户端是否写回知识库取决于模型是否遵守规则。
- 导入器目前只支持 ChatGPT 和 Grok。

## 路线图

- [ ] 确定性写回：监听 Harness 会话文件，自动 `save_qa`
- [ ] 更多来源：Claude、Gemini Takeout、通用 JSON / Markdown
- [ ] 多用户：认证 + 行级隔离 + pgvector
- [ ] 分发：发布 pip 包（安装后数据目录已默认 `~/.diarag`）

## 贡献

欢迎 issue 和 PR。开始前请阅读 [CONTRIBUTING.md](CONTRIBUTING.md)；安全问题请按 [SECURITY.md](SECURITY.md) 私下报告。

## 许可证

[MIT](LICENSE)。

DiaRAG 是非官方项目，与 OpenAI、xAI、DeepSeek 等公司没有隶属关系。导入格式来自各产品自己的导出功能，接口变化可能导致解析失败，欢迎提 issue。
