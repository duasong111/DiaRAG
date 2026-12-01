# DiaRAG

个人 AI 对话记忆库：导入 ChatGPT / Grok 聊天记录，做切片 / 嵌入 / 混合检索，并提供长短期记忆。通过 MCP 让 AI 在回答重复问题前先查历史，命中就直接复用，减少重复推理和 token 消耗。

当前阶段：**ChatGPT / Grok 导出导入 + RAG + 长短期记忆 + 答案缓存 + 多厂商 LLM 知识库问答 + MCP server + 简单 Web 上传**。

## 能力

- 直接上传 ChatGPT / Grok 导出的 `.zip`，会自动识别来源：
  - ChatGPT：旧版单文件 `conversations.json`
  - ChatGPT：新版分片 `conversations-000.json`、`conversations-001.json` …
  - Grok：`prod-grok-backend.json`（导出包内任意层级都可以）
- 正确裁剪对话树：只导入当前激活分支，跳过被“重新生成”丢弃的旧回答
  - ChatGPT 从 `current_node` 沿 `parent` 回溯
  - Grok 从 `leaf_response_id` 沿 `parent_response_id` 回溯；leaf 缺失时退化为终端节点
- 过滤系统消息、工具调用、代码解释器中间消息、隐藏消息
- 按「问 + 答」轮次切片，长答案滑动窗口切分并保留问题前缀
- 向量检索 + SQLite FTS5（trigram，中文友好）混合检索，RRF 融合
- 检索结果 + 长期记忆作为上下文，调用 OpenAI 兼容接口生成回答，并标注来源；页面「模型设置」可在 DeepSeek / OpenAI / Kimi / 智谱 / 通义 / 硅基流动 / OpenRouter / Groq / Ollama / LM Studio / 自定义之间切换，测试连通性、拉取模型列表、保存后立即生效
- 重复导入幂等：内容未变化的会话自动跳过
- 短期记忆：按会话保存最近轮次，带 TTL
- 左侧历史会话栏：列出最近会话（首条提问、时间、轮数），点击回放并继续对话
- 长期记忆：重要性、强度、遗忘曲线、命中强化、会话整合
- 答案缓存：历史问答回填 + 语义问句匹配，命中直接返回、不调用 LLM；新回答先进 `candidate`，经反馈/重复命中晋升 `active`
- MCP server（stdio）：核心工具 `recall` 在服务端完成“缓存优先、未命中再检索”，一次调用即可；另有 `get_conversation` / `save_qa` / `save_turn` / `feedback` / `import_history` / `stats`，接入 Claude Code、Claude Desktop、Cursor、Trae 等客户端
- FastAPI 后端 + 零构建前端，拆成两个页面，顶部导航切换：
  - `index/index.html`：知识库问答、检索历史、左侧会话列表、模型设置
  - `index/import.html`：上传 ChatGPT / Grok 导出、查看导入任务与进度
  - 公共样式和脚本放在 `index/style.css`、`index/common.js`
  - 回答按 Markdown 渲染（标题 / 列表 / 表格 / 代码块 / 链接），并支持 `<box> <row> <badge> <icon> <caption> <text> <Link>` 组件语法渲染成卡片式界面（全部先转义再渲染，链接仅允许 http/https/mailto）

## 快速开始

```bash
# Python 3.10+
python -m venv .venv
# Windows
.venv\Scripts\activate
# macOS / Linux
# source .venv/bin/activate

pip install -e ".[dev]"

# 可选：安装本地嵌入模型（推荐，中文效果远好于兜底哈希）
pip install -e ".[fastembed]"

# 可选：配置 LLM
# 方式一（推荐）：启动后点右上角「模型设置」，选择厂商、填 API Key、测试并保存
# 方式二：cp .env.example .env，编辑 .env 填写 LLM_API_KEY（页面配置优先于 .env）
```

启动：

```bash
diarag serve
# 打开 http://127.0.0.1:8000
```

打开 http://127.0.0.1:8000 ，先到顶部导航的「导入数据」页上传 ChatGPT 或 Grok 导出的 zip；没有真实数据时可以先生成演示文件：

```bash
python scripts/make_sample_export.py
# 生成 samples/sample_chatgpt_export.zip，可在页面直接上传
```

命令行导入与检索：

```bash
diarag import samples/sample_chatgpt_export.zip
diarag search "FastAPI 怎么部署"
diarag cache build          # 把已有问答回填进答案缓存（幂等，可重复执行）
diarag cache stats
diarag stats
diarag mcp                  # 启动 MCP server（stdio，供 AI 客户端调用）
```

## 模型配置

不写 `.env` 也能用：打开页面 → 右上角「模型设置」→ 选择厂商 → 填 API Key（本地 Ollama / LM Studio 可留空）→「测试连接」→「保存并生效」。

- 支持的预设：DeepSeek、OpenAI、Moonshot / Kimi、智谱 GLM、通义千问 / DashScope、硅基流动、OpenRouter、Groq、Ollama、LM Studio、自定义 OpenAI 兼容接口
- 「测试连接」先请求 `GET {base_url}/models` 拉取可用模型；接口不支持时自动退化为一次 `max_tokens=1` 的最小对话
- 保存后热替换 `ChatLLM`，不需要重启服务
- 配置保存在 `data/llm_config.json`，权限尽量设为 `0600`；页面和 API 只回显掩码（如 `••••1234`），不会把完整 key 发给浏览器
- 优先级：页面保存的 `llm_config.json` > `.env`。删除该文件即可回到 `.env` 配置
- API Key 留空保存表示沿用已有 key；换厂商时建议重新填写
- Base URL 一般填到 `/v1` 结尾；填成 `.../chat/completions` 会自动去掉后缀
- 请求走 OpenAI 兼容的 `/chat/completions`，所以任何兼容该协议的网关都能用

## 架构

```
上传 zip / CLI import
        │
        ▼
  ingest/chatgpt.py      流式解析 conversations.json
        │                 · mapping 树 → 激活路径
        │                 · 过滤 non-text / tool / hidden
  ingest/grok.py         流式解析 prod-grok-backend.json
        │                 · leaf_response_id → parent 链 → 激活路径
        │                 · 兼容 ISO / Unix / Mongo $date 时间戳
        ▼
  ingest/importer.py     幂等 upsert（content hash）
        │
        ├── chunker.py   按问答轮次切片
        └── embedder.py  向量化（fastembed / sentence-transformers / hash）
        │
        ▼
  SQLite (WAL)
   ├── conversations / messages / qa_pairs
   ├── chunks + embedding BLOB
   ├── chunks_fts (FTS5 trigram)
   ├── sessions / session_turns      ← 短期记忆
   ├── memories                      ← 长期记忆
   └── answer_cache                  ← 答案缓存
        │
        ▼
  retrieve.py            向量 top-k + FTS top-k → RRF 融合
  memory.py              短期窗口 / 长期召回 + 遗忘 + 强化
  cache.py               canonical question / 语义命中 / 反馈晋升
        │
        ├── chat.py      缓存命中 → 直接返回；未命中 → 检索 + 记忆 → LLM
        ├── llm.py       OpenAI 兼容客户端（chat / models / 连通性测试）
        └── llm_config.py 厂商预设 + 本机配置存储（页面优先，回退 .env）
        │
        ▼
  api/main.py            FastAPI + 两页前端（问答 / 导入）
        │
        ▼
  mcp_server.py          MCP stdio：recall（缓存优先 + 未命中自动检索）/ get / save / feedback
```

### 为什么只导入激活分支

ChatGPT 导出的每个会话是 `mapping` 树：用户点“重新生成”会产生兄弟节点。如果按数组全量导入，废弃回答也会进入检索，之后做答案缓存时会污染结果。导入器从 `current_node` 沿 `parent` 回溯到根，只保留当前路径。

Grok 的 `prod-grok-backend.json` 是 `responses` 数组：每条 response 带 `parent_response_id`，会话带 `leaf_response_id`。导入器从 leaf 沿 parent 回溯，得到当前激活分支；部分会话 leaf 为空或不在导出中，此时选择没有子节点的终端 response。发送者 `human` / `assistant`（含大写 `ASSISTANT`）会归一化为 `user` / `assistant`，其他角色跳过。

### Grok 导出补充

Grok 的「下载我的数据」zip 里通常包含：

```
ttl/30d/export_data/<user-id>/prod-grok-backend.json   ← 只读这个
ttl/30d/export_data/<user-id>/prod-mc-asset-server/…   ← 图片/附件，忽略
```

- 上传时 `source=auto`（默认）即可，页面会根据压缩包内容自动识别为 `grok`
- 时间戳兼容 ISO 字符串、Unix 秒/毫秒、Mongo `{"$date": {"$numberLong": ...}}`
- 实测一个 162MB 导出：1077 个会话 / 11161 条消息 / 5553 轮问答 / 33604 个片段，解析约 2 秒；主要耗时在向量化，20 核 CPU、16 线程约 15 片段/秒，整体约 35–45 分钟（后台任务，页面可看进度）
- 导入是幂等的：同样的导出重复上传会跳过未变化的会话

## 长短期记忆

| | 短期记忆 | 长期记忆 |
|---|---|---|
| 存储 | `sessions` + `session_turns` | `memories` |
| 范围 | 当前会话最近 N 轮 | 跨会话 |
| 过期 | TTL（默认 24h） | 遗忘曲线 + 归档 |
| 写入 | 对话过程中逐轮追加 | 手动添加 / 会话整合 |
| 召回 | 最近轮次 | 向量相似度 × 重要性 × 时间衰减 |

长期记忆打分：

```
score = similarity × (0.55 + 0.45 × importance) × (0.5 + 0.5 × recency)
recency = exp(-days_since_access / (30 × strength))
```

- 命中会更新 `last_accessed_at` 与 `access_count`
- `reinforce` 每次提高 `strength`（上限 3.0），记忆更“抗遗忘”
- `decay` 把长期未访问且不重要的记忆归档

> `consolidate` 目前是无 LLM 的保守版本：把会话中的问答直接写入长期记忆。后续接入 LLM 后可改成事实/偏好抽取。

## 答案缓存

目标：同一个问题问第二次时不再重新推理、不再消耗生成 token。

```
用户提问
   │
   ├─ 规范化问句哈希 → 完全命中？ ──是──► 直接返回（hit）
   │
   └─ 问句向量与缓存矩阵求相似度
        ├─ ≥ 0.90 且 active      → 直接返回（hit）
        ├─ ≥ 0.97 且 candidate   → 直接返回（hit）
        ├─ ≥ 0.70 且 active      → 直接返回历史问答（history），标注上次时间与相似度
        ├─ ≥ 0.60                → 作为参考注入 prompt（weak，仍调用 LLM）
        └─ < 0.60                → 正常 RAG（miss）
```

- **相似历史回答**：相似度 0.70–0.90 时不调用 LLM，直接把上次的问答内容返回给用户，前端显示「上次 YYYY-MM-DD · 相似度 0.xx」以及当时的问题，并可点「有用 / 没用」校正
- **来源**：`diarag cache build` 把导入的 `qa_pairs` 回填为 `active`（幂等，只补新增问题）；问答过程中新生成的回答以 `candidate` 写入
- **质量过滤**：问题 < 4 字、回答 < 20 字、寒暄、拒答类回答不进缓存；没有检索来源的回答也不进缓存
- **晋升 / 淘汰**：`candidate` 被命中 2 次且无负反馈 → `active`；用户点“有用”直接 `active`；负反馈累积后降级或 `rejected`
- **时效性**：含“最新 / 现在 / 价格 / 版本号 / 2025…”等词的问题不走直接命中，只作为 `weak` 参考，避免返回过时答案
- **失效**：删除/重新导入会话时，引用其问答的缓存条目一并删除；`cache_version` 变化后内存向量矩阵自动重建
- `estimated_tokens_saved` 是粗估：每次命中按省约 1200 tokens 计

> 阈值在 `AnswerCache` 构造函数里可调，换嵌入模型后需要 `diarag cache build` 重新回填（旧维度的条目会被跳过）。

## 检索原理

1. 查询向量与所有 chunk 向量做余弦相似度（矩阵常驻内存，导入后按 `chunks_version` 自动重载）
2. FTS5 使用 `trigram` 分词，中文子串也能命中；查询 < 3 字符时退化为 `LIKE`
3. 两路结果用 Reciprocal Rank Fusion 融合：`1 / (60 + rank)`
4. 返回 chunk、会话标题、来源、时间、两路排名，便于后续做置信度判定和答案缓存

> 注意：向量检索只会比较 `embedding_model` 与当前 embedder 一致的 chunk。更换嵌入模型后，需要重新导入数据重建索引。

## 嵌入模型

`DIARAG_EMBED_PROVIDER` 可选：

| 值 | 说明 |
|---|---|
| `auto`（默认） | 依次尝试 fastembed → sentence-transformers → hash |
| `fastembed` | ONNX，体积小，推荐；默认模型 `BAAI/bge-small-zh-v1.5` |
| `sentence_transformers` / `st` | 需要 PyTorch |
| `hash` | 无依赖兜底，仅用于离线跑通流程，语义质量有限 |

首次使用 fastembed 会下载模型到 `data/models/`。若下载失败会自动降级到 hash，并在日志中提示。

## 环境变量

| 变量 | 默认值 | 说明 |
|---|---|---|
| `DIARAG_DATA_DIR` | `./data` | 数据根目录 |
| `DIARAG_DB_PATH` | `data/diarag.db` | SQLite 路径 |
| `DIARAG_UPLOAD_DIR` | `data/uploads` | 上传临时目录 |
| `DIARAG_MODEL_CACHE_DIR` | `data/models` | 嵌入模型缓存 |
| `DIARAG_EMBED_PROVIDER` | `auto` | 见上表 |
| `DIARAG_EMBED_MODEL` | `BAAI/bge-small-zh-v1.5` | 嵌入模型名 |
| `DIARAG_EMBED_THREADS` | `0` | fastembed / ONNX 线程数；`0` = `min(16, CPU 核数)`。导入大文件时可调大，查询服务可调小 |
| `DIARAG_USER_ID` | `local` | 当前用户命名空间 |
| `DIARAG_SHORT_TERM_TTL_HOURS` | `24` | 短期记忆 TTL |
| `DIARAG_MAX_UPLOAD_MB` | `2048` | 上传文件上限 |
| `DIARAG_MAX_JSON_MB` | `4096` | `conversations.json` 解压后上限（防 zip 炸弹） |
| `DIARAG_HOST` / `DIARAG_PORT` | `127.0.0.1` / `8000` | Web 服务地址 |
| `LLM_API_KEY` | 无 | OpenAI 兼容接口的 key；页面「模型设置」未保存时使用 |
| `LLM_BASE_URL` | `https://api.deepseek.com` | LLM 接口地址（页面未保存时使用） |
| `LLM_MODEL_ID` | `deepseek-chat` | 模型名（页面未保存时使用） |
| `DIARAG_LLM_TIMEOUT_SEC` | `90` | LLM 请求超时 |
| `DIARAG_LLM_MAX_TOKENS` | `1200` | 单次回答最大 token |

`.env` 会在导入配置时自动加载（不覆盖已有环境变量），修改后重启服务生效。页面保存的 `data/llm_config.json` 优先级更高，保存后立即生效、无需重启。

## API

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/api/import` | 上传 zip/json（multipart: `file`, `source`=`auto`/`chatgpt`/`grok`, `user_id`），自动识别来源 |
| GET | `/api/imports/{job_id}` | 导入任务状态与报告 |
| GET | `/api/imports` | 最近导入任务 |
| GET | `/api/search?q=&limit=&source=` | 混合检索（不调用 LLM） |
| GET | `/api/chat/config` | LLM 配置状态（厂商 / 模型 / 来源，不返回 key） |
| GET | `/api/llm/providers` | 预设厂商列表（名称、Base URL、建议模型） |
| GET | `/api/llm/config` | 当前 LLM 配置（key 只返回掩码） |
| POST | `/api/llm/test` | 测试连通性（`provider` / `base_url` / `model` / `api_key`） |
| POST | `/api/llm/config` | 保存并热替换 LLM 配置 |
| POST | `/api/chat` | 知识库问答（`question`, `session_id`, `top_k`, `use_memory`） |
| POST | `/api/sessions` | 创建短期记忆会话 |
| GET | `/api/sessions?limit=` | 最近会话列表（首条提问、轮数、最后活跃时间） |
| POST | `/api/sessions/{id}/turns` | 追加一轮对话 |
| GET | `/api/sessions/{id}/turns?include_expired=true` | 读取会话轮次（默认只返回 TTL 内，`include_expired` 用于前端回放） |
| POST | `/api/sessions/{id}/consolidate` | 会话整合为长期记忆 |
| POST | `/api/sessions/prune` | 清理过期短期记忆 |
| POST | `/api/memories` | 添加长期记忆 |
| GET | `/api/memories/recall?q=` | 长期记忆召回 |
| GET | `/api/memories` | 列表 |
| POST | `/api/memories/{id}/reinforce` | 强化记忆 |
| POST | `/api/memories/decay` | 执行遗忘 |
| GET | `/api/cache/stats` | 缓存统计（条数、状态、命中次数、估算省下的 token） |
| POST | `/api/cache/build` | 从已有问答回填缓存（幂等） |
| GET | `/api/cache?status=&limit=` | 缓存条目列表 |
| GET | `/api/cache/lookup?q=` | 只看缓存判定（hit / weak / miss，不调用 LLM） |
| POST | `/api/cache/{id}/feedback` | 反馈（`{"helpful": true/false}`），影响晋升与淘汰 |
| GET | `/api/stats` | 统计 |
| GET | `/api/health` | 健康检查 |

## MCP（Claude Code / Claude Desktop / Cursor / Trae）

`diarag mcp` 启动一个 stdio MCP server（**没有界面**），由 AI 客户端自动拉起，和 Web 服务共用同一个 SQLite。数据始终留在本机。

### 工具（7 个）

| 工具 | 作用 |
|---|---|
| `recall(question, limit=3)` | **核心工具**。先查答案缓存；命中直接返回历史答案（`hit` / `history`，含上次时间 `as_of`），未命中或低置信时在服务端自动做混合检索并返回 `hits`。一次调用完成，不需要再调搜索工具。 |
| `get_conversation(conversation_id)` | 读取整段历史会话 |
| `save_qa(question, answer, session_id?, title?)` | 把一轮问答写进知识库（切片 + 嵌入）和答案缓存 |
| `save_turn(role, content, session_id?)` | 只写短期会话记忆 |
| `feedback(cache_id, helpful)` | 校正缓存条目 |
| `import_history(path, source)` | 导入本机上的 ChatGPT / Grok 导出文件（自动识别来源） |
| `stats()` | 知识库与缓存统计 |

为了少花 token，做了三件事：

1. 工具数从 10 个减到 7 个，减少每轮随请求发送的 schema；
2. `recall` 命中时只返回 `answer` + 标题/时间（不再塞长 snippet），并用 `instruction` 要求模型原样返回，减少改写带来的输出 token；
3. 未命中时默认只取 3 条、每条 600 字，避免把整段历史灌进上下文。

推荐流程（server 的 `instructions` 已内置）：

1. 回答前调用 `recall(question)`；
2. `decision=hit` / `history` → 直接原样使用 `answer`，开头注明「上次问答：as_of」，不要联网搜索；
3. `decision=weak` → 优先依据 `hits`，`reference_answer` 仅作参考；
4. `decision=miss` → 依据 `hits` 回答；`hits` 为空说明知识库没有相关记录。

### 配置

Claude Code（`.mcp.json`，也可以 `claude mcp add`）：

```json
{
  "mcpServers": {
    "diarag": {
      "command": "D:\\path\\to\\DiaRAG\\.venv\\Scripts\\python.exe",
      "args": ["-m", "diarag.cli", "mcp"],
      "env": { "DIARAG_DATA_DIR": "D:\\path\\to\\DiaRAG\\data" }
    }
  }
}
```

- Claude Desktop：写入 `%APPDATA%\Claude\claude_desktop_config.json`（macOS 为 `~/Library/Application Support/Claude/claude_desktop_config.json`）
- Cursor：写入 `~/.cursor/mcp.json`，格式相同
- Trae：设置 → MCP → 添加 / 手动配置（不同版本入口名称略有差异，找 MCP Servers 里的“自定义 / JSON”）。JSON 结构与上面相同；如果界面只给 command / args / env 三个输入框，分别填：
  - command：`D:\path\to\DiaRAG\.venv\Scripts\python.exe`
  - args：`-m`、`diarag.cli`、`mcp`（逐行）
  - env：`DIARAG_DATA_DIR=D:\path\to\DiaRAG\data`
- Windows 上建议 `command` 直接写 venv 里 `python.exe` 的绝对路径，不要依赖 PATH
- `DIARAG_DATA_DIR` 要指向和 Web 服务相同的数据目录；不写则使用项目下的 `data/`
- 保存后在客户端的 MCP 面板确认 `diarag` 已连接、能看到 7 个工具；必要时重启客户端

### 让 Trae 把对话写回来

MCP 是“客户端调用工具”，server 看不到完整对话；Trae 目前也没有 Claude Code 那样的 hooks。因此 Trae 里的“实时加入”要靠模型按规则调用 `save_qa`：

在 Trae 的 **规则（Rules）** 里加一条用户规则：

```text
当本轮问答包含可复用的技术结论、方案、命令或踩坑记录时，回答完成后调用 diarag 的
save_qa(question, answer) 把这一轮写回；问候、闲聊、一次性信息不要保存。
```

- 写回后 `save_qa` 会切片、嵌入并写入缓存，下一次相同/相似问题就能被 `recall` 命中；
- 这是“模型驱动”的准实时，不是严格实时（取决于模型是否遵守规则）；
- 想更省 token，就只保存“结论型”问答，或定期在 Web 界面上传导出文件；
- Claude Code 可以用 hooks 做确定性写回（见「下一步」）。

验证（会在临时目录启动真实 stdio server，不碰现有数据）：

```bash
.venv/Scripts/python.exe scripts/mcp_smoke_test.py
```

## 目录

```
src/diarag/
├── config.py          # 配置（自动加载 .env）
├── db.py              # SQLite schema / 连接
├── models.py          # 数据模型
├── chunker.py         # 问答切片
├── embedder.py        # 嵌入 provider
├── retrieve.py        # 混合检索
├── memory.py          # 长短期记忆
├── cache.py           # 答案缓存（命中 / 晋升 / 反馈）
├── llm.py             # OpenAI 兼容 LLM 客户端
├── llm_config.py      # 厂商预设 + 本机 LLM 配置（页面优先，回退 .env）
├── chat.py            # RAG 问答编排
├── mcp_server.py      # MCP stdio server（工具封装）
├── cli.py             # 命令行
├── ingest/
│   ├── chatgpt.py     # ChatGPT 导出解析（单文件 + 分片）
│   ├── grok.py        # Grok 导出解析（prod-grok-backend.json）
│   └── importer.py    # 自动识别来源 + 幂等导入 + 索引写入
└── api/
    └── main.py        # FastAPI
index/
├── index.html         # 问答 / 检索 / 历史会话 / 模型设置
├── import.html        # 导入数据与任务进度
├── style.css          # 两页共用样式
└── common.js          # 两页共用工具（统计刷新等）
```

## 测试

```bash
pytest
```

覆盖：分支裁剪、新旧导出格式、幂等导入、工具/隐藏消息过滤、切片、检索、过滤、记忆整合/强化/遗忘、RAG 问答 prompt、缓存回填/阈值/晋升/反馈、MCP `recall` 命中与未命中回退、LLM 配置存储/掩码/厂商切换/连通性测试、上传与问答 API。

## 下一步

1. **写回闭环**：Claude Code hook 在会话结束时自动调用 `save_qa`；Trae 等没有 hook 的客户端用规则让模型在回答后写回
2. **其他来源**：Claude、Gemini Takeout、通用 JSON/Markdown 导入器
3. **多用户**：认证 + 行级隔离（当前数据表已带 `user_id`，但应用层未做鉴权）+ pgvector
4. **分发**：发布 pip 包，数据目录默认改为 `~/.diarag`
