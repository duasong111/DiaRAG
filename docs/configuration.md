# 配置说明

DiaRAG 的配置分两类：

1. **LLM 配置**：页面「模型设置」保存到数据目录的 `llm_config.json`（源码默认 `data/`，安装默认 `~/.diarag/`），优先级高于 `.env`。
2. **运行配置**：数据目录、嵌入模型、上传上限等，通过环境变量或 `.env` 设置，修改后需要重启服务。

## LLM 配置

### 方式一：页面（推荐）

1. 打开 `http://127.0.0.1:8000`。
2. 点右上角 **模型设置**。
3. 选择厂商。
4. 填 API Key；Ollama / LM Studio 可以留空。
5. 点 **测试连接**，成功后选择或填写模型。
6. 点 **保存并生效**。

保存后热替换 `ChatLLM`，不需要重启。页面和 API 只显示掩码（例如 `••••1234`），完整 key 只在本机文件里。

### 方式二：`.env`

```dotenv
LLM_API_KEY="sk-your-key"
LLM_BASE_URL="https://api.deepseek.com"
LLM_MODEL_ID="deepseek-chat"
```

页面保存过配置后，`.env` 会被忽略。删除数据目录下的 `llm_config.json` 即可回到 `.env`。

### 厂商预设

| ID | 名称 | 默认 Base URL | 需要 Key |
|---|---|---|---|
| `deepseek` | DeepSeek | `https://api.deepseek.com` | 是 |
| `openai` | OpenAI | `https://api.openai.com/v1` | 是 |
| `moonshot` | Moonshot / Kimi | `https://api.moonshot.cn/v1` | 是 |
| `zhipu` | 智谱 GLM | `https://open.bigmodel.cn/api/paas/v4` | 是 |
| `qwen` | 通义千问 / DashScope | `https://dashscope.aliyuncs.com/compatible-mode/v1` | 是 |
| `siliconflow` | 硅基流动 SiliconFlow | `https://api.siliconflow.cn/v1` | 是 |
| `openrouter` | OpenRouter | `https://openrouter.ai/api/v1` | 是 |
| `groq` | Groq | `https://api.groq.com/openai/v1` | 是 |
| `ollama` | Ollama（本地） | `http://127.0.0.1:11434/v1` | 否 |
| `lmstudio` | LM Studio（本地） | `http://127.0.0.1:1234/v1` | 否 |
| `custom` | 自定义 OpenAI 兼容 | 空，需要自己填 | 否 |

预设只是默认值；真实可用模型以厂商 `/models` 返回为准。Base URL 一般填到 `/v1` 结尾；填成 `.../chat/completions` 会自动去掉后缀。

### 合并规则

- API Key 留空保存 → 沿用已有 key；换厂商时建议重新填写。
- 切换厂商且没有手动填 Base URL → 自动填该厂商的预设地址。
- 切换到 `custom` 且 Base URL 为空 → 保存失败，提示必须填写。
- 远程地址建议用 `https`；本地 Ollama / LM Studio 允许 `http`。

### 测试连接

`POST /api/llm/test` 会：

1. 请求 `GET {base_url}/models`，成功则返回模型列表；
2. 如果接口返回 404 / 405 / 501，退化为一次 `max_tokens=1` 的最小对话；
3. 401 / 403 视为 key 无效。

## 运行配置

所有变量都可以写在 `.env`（优先项目根目录，其次当前工作目录）或系统环境变量里。`.env` 不会覆盖已存在的环境变量。

| 变量 | 默认值 | 说明 |
|---|---|---|
| `DIARAG_DATA_DIR` | 源码 `./data`；安装后 `~/.diarag` | 数据根目录 |
| `DIARAG_DB_PATH` | `data/diarag.db` | SQLite 路径 |
| `DIARAG_UPLOAD_DIR` | `data/uploads` | 上传临时目录 |
| `DIARAG_MODEL_CACHE_DIR` | `data/models` | 嵌入模型缓存 |
| `DIARAG_EMBED_PROVIDER` | `auto` | `auto` / `fastembed` / `sentence_transformers` / `st` / `hash` |
| `DIARAG_EMBED_MODEL` | `BAAI/bge-small-zh-v1.5` | 嵌入模型名 |
| `DIARAG_QUERY_PREFIX` | 空 | 部分模型需要的查询前缀 |
| `DIARAG_EMBED_THREADS` | `0` | ONNX 线程数；`0` = `min(16, CPU 核数)` |
| `DIARAG_USER_ID` | `local` | 当前用户命名空间 |
| `DIARAG_SHORT_TERM_TTL_HOURS` | `24` | 短期记忆 TTL |
| `DIARAG_MAX_UPLOAD_MB` | `2048` | 上传文件上限 |
| `DIARAG_MAX_JSON_MB` | `4096` | 解压后 JSON 上限（防 zip 炸弹） |
| `DIARAG_HOST` / `DIARAG_PORT` | `127.0.0.1` / `8000` | Web 服务地址 |
| `DIARAG_LLM_TIMEOUT_SEC` | `90` | LLM 请求超时 |
| `DIARAG_LLM_MAX_TOKENS` | `1200` | 单次回答最大 token |
| `DIARAG_CHAT_BACKEND` | `builtin` | 问答后端：`builtin` 或 `langchain` |
| `DIARAG_MEMORY_ENGINE_AUTO` | `1` | 导入后自动运行记忆提取/去重/整合 |
| `DIARAG_MEMORY_ENGINE_LIMIT` | `200` | 单次最多扫描的用户消息数 |
| `DIARAG_DEMO_MODE` | `0` | 公开 demo 模式：不保存模型配置 + 限流 |
| `DIARAG_DEMO_CHAT_PER_HOUR` | `20` | demo 每 IP 每小时问答数；`0` 不限制 |
| `DIARAG_DEMO_IMPORT_PER_HOUR` | `3` | demo 每 IP 每小时导入数；`0` 不限制 |
| `DIARAG_DEMO_LLM_DAILY_CALLS` | `300` | demo 全局每日问答上限；`0` 不限制 |
| `LLM_API_KEY` | 无 | 页面未保存配置时使用 |
| `LLM_BASE_URL` | `https://api.deepseek.com` | 页面未保存配置时使用 |
| `LLM_MODEL_ID` | `deepseek-chat` | 页面未保存配置时使用 |
| `DIARAG_LLM_API_KEY` | 无 | 优先级高于 `LLM_API_KEY` |
| `DIARAG_LLM_BASE_URL` | 无 | 优先级高于 `LLM_BASE_URL` |
| `DIARAG_LLM_MODEL` | 无 | 优先级高于 `LLM_MODEL_ID` |

## LangChain 适配层

默认 `DIARAG_CHAT_BACKEND=builtin`，使用内置实现。设为 `langchain` 后会：

- 通过 `langchain-openai` 的 `ChatOpenAI` 调用模型，消息内容与内置实现完全一致；
- 提供 `DiaragEmbeddings` / `DiaragRetriever` 适配器，包装现有 Embedder 和混合检索；
- 检索、答案缓存、长短期记忆、SQLite 结构、MCP 和 HTTP API 都保持不变。

先安装可选依赖：

```bash
pip install -e ".[langchain]"
```

然后设置：

```bash
DIARAG_CHAT_BACKEND=langchain
```

如果选了 `langchain` 但没有安装依赖，启动时会报 `ImportError`；切回 `builtin` 或补装依赖即可。适配层默认不启用，现有部署和测试行为不受影响。

### 修改后何时生效

- 页面保存的 LLM 配置：立即生效。
- `.env` 或系统环境变量：重启 `diarag serve` 后生效。
- 嵌入模型：换模型后旧向量不能复用，需要重新导入数据或重新嵌入。

## 记忆引擎

导入完成后会自动运行（可以用 `DIARAG_MEMORY_ENGINE_AUTO=0` 关闭），做四件事：

| 阶段 | 行为 | 写入 |
|---|---|---|
| 提取 | 从用户消息里识别偏好、决定、事实、约定 | 新增 `memories`，`kind` 为 `preference` / `decision` / `fact` / `note` |
| 冲突消解 | 同一 `subject` 下出现不同 `value` 时，旧记录标记 `superseded` | `superseded_by` 指向新记录 |
| 去重 | 相似度 ≥ 0.92 的记忆合并到一条 | 其余标记 `duplicate` |
| 整合 | 相似度 ≥ 0.80 的相关记忆合并成一条更完整的表述 | 其余标记 `merged`，`merged_from` 记录来源 |

默认只走规则，不调用 LLM、不产生费用。需要更好的提取/整合质量时，在已配置模型的前提下显式开启：

```bash
# 命令行：--llm 使用 data/llm_config.json 或环境变量里的模型
diarag memory engine --source imported --llm

# 或 HTTP
curl -X POST http://127.0.0.1:8000/api/memories/engine/run \
  -H "Content-Type: application/json" \
  -d '{"source":"imported","use_llm":true}'
```

`source` 可选 `imported`（导入的历史对话）、`session`（单个会话，需带 `session_id`）、`all`。`actions` 可以只跑其中几步，例如 `["dedupe","consolidate"]`；`reprocess=true` 会忽略已处理标记、重新扫描历史消息（内容不变时不会重复写入）。LLM 调用失败会自动回退到规则提取。

本地运行 `diarag serve` 时，每轮问答后还会对当前会话做一次轻量提取；公开 demo 模式不会写额外记忆。

## 嵌入模型

首次使用 `fastembed` 会下载模型到 `data/models/`。下载失败会自动降级到 `hash`，并在日志里提示。

- 中文场景推荐 `BAAI/bge-small-zh-v1.5`。
- `hash` 只用于离线跑通流程，语义检索和缓存命中率都很低。
- `sentence-transformers` 需要额外安装 PyTorch，包体积较大。

## 上传与资源限制

| 限制 | 默认 | 调整方式 |
|---|---|---|
| 上传文件大小 | 2048 MB | `DIARAG_MAX_UPLOAD_MB` |
| 解压后 JSON 大小 | 4096 MB | `DIARAG_MAX_JSON_MB` |
| zip 成员数量 / 单成员大小 | 代码内限制 | `ingest/chatgpt.py` 中的常量 |
| 问答 top-k | 6 | `/api/chat` 的 `top_k`，最大 20 |
| 缓存列表 | 100 | `/api/cache?limit=`，最大 500 |

## 公开 demo 模式

设置 `DIARAG_DEMO_MODE=1` 后：

- 服务器不需要配置 API Key；访客在「模型设置」里填自己的 Key，Key 只保存在其浏览器 `localStorage`，每次问答临时带给服务端，不写入服务器；
- `POST /api/llm/test` 允许测试访客自己的 Key，但不会保存；
- `POST /api/llm/config` 仍返回 403（服务器不落盘模型配置）；
- `POST /api/cache/build` 返回 403，避免手动触发重活；
- `/api/chat` 按 IP 限流，并受全局每日上限约束；
- `/api/import` 按 IP 限流，且同一时间只允许一个导入任务；
- 页面顶部显示“公共体验版”提示。

没有 Key 时页面仍能使用：命中历史问答缓存不调用 LLM；新问题才需要访客自己的 Key。

这个模式只防误操作和基本滥用，不是完整的多租户/鉴权方案。公网部署仍然建议：

- 访客使用自己的 LLM key（默认行为），避免消耗你的额度；
- 限制上传大小；
- 用反向代理加 HTTPS 和额外限流；
- 不要放真实聊天数据。

## 数据目录

默认位置：

- 从源码 / editable 安装运行：项目根目录下的 `data/`；
- 普通安装（wheel）运行：`~/.diarag/`。

可以用 `DIARAG_DATA_DIR` 显式覆盖。

```text
data/
├── diarag.db          # SQLite 主库
├── diarag.db-wal      # WAL
├── diarag.db-shm
├── llm_config.json    # 页面保存的 LLM 配置（含 key，尽量 0600）
├── uploads/           # 上传临时文件，任务结束后删除
└── models/            # 嵌入模型缓存
```

`data/`、`.env`、`*.db` 都已在 `.gitignore` 中。开源仓库里不要提交这些内容。

## 安全建议

- 默认只监听 `127.0.0.1`，不要直接把服务暴露到公网；当前没有认证。
- 不要把 `llm_config.json`、`.env` 或真实聊天导出发给别人。
- 如果 key 曾经出现在日志、截图或提交里，去厂商控制台吊销并重新生成。
- 导入的聊天记录可能包含个人信息；分享数据库前先脱敏。
