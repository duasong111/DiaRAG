# 架构设计

本文说明 DiaRAG 的数据流、存储模型和几个关键设计取舍。面向想读代码、改代码或排查行为的开发者；只想使用的话看 [使用指南](user-guide.md)。

## 总览

```text
ChatGPT / Grok 导出 (.zip / .json)
              │
              ▼
     ingest/chatgpt.py · ingest/grok.py
       流式解析 + 只保留激活分支
              │
              ▼
        ingest/importer.py
       幂等 upsert（内容哈希）
              │
              ├── chunker.py    按「问 + 答」切片
              └── embedder.py   向量化
              │
              ▼
     SQLite (WAL) + FTS5
              │
              ├── retrieve.py   向量 top-k + FTS top-k → RRF
              ├── memory.py     短期窗口 / 长期记忆
              └── cache.py      答案缓存
              │
              ▼
          chat.py            缓存 → 检索 → 记忆 → LLM
              │
              ├── api/main.py   FastAPI + 两页前端
              └── mcp_server.py MCP stdio server
```

## 设计原则

1. **本地优先**：SQLite、嵌入模型、缓存全部在本机；只有真正调用 LLM 时才把问题、检索片段和记忆发给你选择的厂商。
2. **幂等导入**：同一份导出重复导入不会产生重复会话；内容变化才覆盖。
3. **缓存优先**：回答重复问题时先查答案缓存，命中就不调用 LLM。
4. **证据可追溯**：检索片段、缓存来源、上次问答时间都随结果返回。
5. **模型无关**：LLM 走 OpenAI 兼容的 `/chat/completions`，页面可切换厂商。

## 数据模型

数据库默认在 `data/diarag.db`，由 `db.py` 中的 `SCHEMA` 初始化。

| 表 | 作用 |
|---|---|
| `conversations` | 一段导入的会话；`UNIQUE(user_id, source, source_conv_id)` 保证幂等 |
| `messages` | 会话中的原始消息；`on_active_path` 标记是否在当前分支上 |
| `qa_pairs` | 从消息中配对出的「问 + 答」轮次 |
| `chunks` | 检索单元；一条问答可能切成多个 chunk，带向量 BLOB |
| `chunks_fts` | FTS5 虚表，`trigram` 分词，中文子串也能命中 |
| `sessions` / `session_turns` | 短期记忆；按 TTL 过期 |
| `memories` | 长期记忆；重要度、强度、遗忘曲线 |
| `memory_seen` | 记忆引擎已处理过的消息，避免重复提取 |
| `answer_cache` | 答案缓存；`active` / `candidate` / `stale` / `rejected` |
| `import_jobs` | 后台导入任务状态 |
| `meta` | 内部版本号（`chunks_version` / `cache_version`） |

所有业务表都带 `user_id`，默认 `local`。当前应用层没有认证，多用户隔离是后续工作。

## 导入管线

### 只导入激活分支

ChatGPT 导出的每个会话是 `mapping` 树。用户点「重新生成」会产生兄弟节点；如果把数组全量导入，废弃回答也会进入检索，之后做缓存时会污染结果。导入器从 `current_node` 沿 `parent` 回溯到根，只保留当前路径。

Grok 的 `prod-grok-backend.json` 是 `responses` 数组：每条 response 带 `parent_response_id`，会话带 `leaf_response_id`。导入器从 leaf 沿 parent 回溯；leaf 缺失或不在导出中时，退化为没有子节点的终端 response。发送者 `human` / `assistant`（含大写 `ASSISTANT`）会归一化为 `user` / `assistant`，其他角色跳过。

### 过滤与配对

- 过滤系统消息、工具调用、代码解释器中间消息、隐藏消息、空文本。
- 按时间顺序把用户消息和紧随其后的助手消息配成 `qa_pairs`。
- 同一会话内没有回答的最后一问不会生成问答对。

### 幂等

导入时对「来源 + 源会话 ID + 内容」计算哈希：

- 相同内容再次导入 → 跳过；
- 内容变化 → 覆盖会话、消息、问答和切片；
- 删除/重新导入会使引用旧问答的缓存条目失效（`stale`）。

### 切片

`chunker.py` 以一轮问答为单位：

- 短答案整轮一个 chunk；
- 长答案按 `max_chars=1200`、`overlap=200` 滑动窗口切分；
- 每个窗口都带问题前缀，保证单独拿出来也能被理解。

## 嵌入

`embedder.py` 支持三种 provider：

| 值 | 说明 |
|---|---|
| `auto`（默认） | 依次尝试 fastembed → sentence-transformers → hash |
| `fastembed` | ONNX，体积小，默认模型 `BAAI/bge-small-zh-v1.5` |
| `sentence_transformers` / `st` | 需要 PyTorch |
| `hash` | 无依赖兜底，仅用于离线跑通流程，语义质量有限 |

向量只和 `embedding_model` 相同的 chunk 比较；换模型后需要重新导入或重新嵌入。

## 混合检索

`retrieve.py` 做两路召回：

1. 查询向量与内存中的 chunk 向量矩阵做余弦相似度，取 top-k；
2. SQLite FTS5 用 `trigram` 分词检索，查询少于 3 个字符时退化为 `LIKE`。

两路结果用 Reciprocal Rank Fusion 融合：

```text
rrf_score = Σ 1 / (60 + rank)
```

向量矩阵常驻内存；导入后通过 `chunks_version` 自动重载，避免每次查询都读 BLOB。

## 长短期记忆

| | 短期记忆 | 长期记忆 |
|---|---|---|
| 存储 | `sessions` + `session_turns` | `memories` |
| 范围 | 当前会话最近 N 轮 | 跨会话 |
| 过期 | TTL（默认 24h） | 遗忘曲线 + 归档 |
| 写入 | 对话过程中逐轮追加 | 手动添加 / 会话整合 |
| 召回 | 最近轮次 | 向量相似度 × 重要性 × 时间衰减 |

长期记忆打分：

```text
score = similarity × (0.55 + 0.45 × importance) × (0.5 + 0.5 × recency)
recency = exp(-days_since_access / (30 × strength))
```

- 命中会更新 `last_accessed_at` 与 `access_count`；
- `reinforce` 每次提高 `strength`（上限 3.0）；
- `decay` 把长期未访问且不重要的记忆归档。

> `consolidate` 目前是无 LLM 的保守版本：把会话中的问答直接写入长期记忆。后续可改成事实/偏好抽取。

## 记忆引擎

`memory_engine.py` 在导入和手动触发时管理长期记忆的生命周期：

```text
用户消息（messages / session_turns）
   │  规则提取（默认）或 LLM 提取（显式开启）
   ▼
候选记忆 → 冲突检查 → 去重 → 整合
```

- **提取**：只扫描用户消息，跳过提问、请求和寒暄；按 `记住/决定/偏好/我…是` 等线索分类为 `note` / `decision` / `preference` / `fact`。
- **冲突消解**：提取时尽量解析 `subject` / `value`（例如「数据库用 PostgreSQL」）。同一 `subject` 出现不同 `value` 时，旧记录改为 `superseded`，`superseded_by` 指向新记录；`resolve_conflicts()` 也会扫描历史数据。
- **去重**：向量余弦 + 文本相似度 ≥ 0.92 时合并，保留重要度高、内容更完整的一条，其余标记 `duplicate`。
- **整合**：相似度 ≥ 0.80 的相关记忆合并成一条更完整的表述，其余标记 `merged`，来源记在 `merged_from`。

所有动作都只作用于 `memories`，不修改导入的 `qa_pairs` / `chunks`；被替代的记录保留在库里，方便追溯。默认不调用 LLM，因此公开 demo 也能运行。触发点有三个：导入完成、`diarag serve` 每轮问答（只提取当前会话）、以及手动 API / CLI。

## 答案缓存

目标：同一个问题问第二次时不再重新推理、不再消耗生成 token。

### 状态

| 状态 | 含义 |
|---|---|
| `candidate` | 新生成、尚未验证的回答 |
| `active` | 已回填或已通过反馈验证的回答 |
| `stale` | 引用的会话被删除/重新导入，等待重建 |
| `rejected` | 负反馈累积后淘汰 |

### 判定

```text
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

- **完全命中**：规范化会去掉空白和标点差异，所以只要问题是同一个，即使 `candidate` 也能命中。
- **时效性**：含「最新 / 现在 / 价格 / 版本号 / 2025…」等词的问题不走直接命中，只作为 `weak` 参考，避免返回过时答案。
- **质量过滤**：问题少于 4 字、回答少于 20 字、寒暄、拒答类回答不进缓存；没有检索来源的回答也不进缓存。
- **晋升 / 淘汰**：`candidate` 被命中 2 次且无负反馈 → `active`；用户点「有用」直接 `active`；负反馈累积后降级或 `rejected`。

缓存阈值在 `AnswerCache` 构造函数里可调。换嵌入模型后需要重新 `diarag cache build`。

## 问答流程

`chat.py` 的 `RAGChat.answer()`：

1. 规范化问题，查答案缓存；
2. `hit` / `history` → 直接返回，不调用 LLM；
3. `weak` → 把历史回答作为低置信参考；
4. `miss` → 调用 `Retriever` 做混合检索，并召回长期记忆；
5. 组装 system prompt + 检索片段 + 记忆 + 最近短期对话；
6. 调用 LLM；
7. 把本轮用户消息和助手回答写入短期记忆；
8. 如果回答有检索来源且可缓存，以 `candidate` 写入答案缓存。

> 第 6 步默认由 `llm.py` 的 OpenAI 兼容客户端完成；设置 `DIARAG_CHAT_BACKEND=langchain` 后改由 `langchain_backend.py` 用 LCEL（`ChatOpenAI`）完成，消息内容与默认实现一致，其余步骤不变。

> 注意：第 8 步只写答案缓存，不自动写 `chunks`。要让新问答进入可检索知识库，需要调用 MCP 的 `save_qa`（或重新导入）。

## MCP 层

`mcp_server.py` 把上面这些能力封装成 14 个工具，核心是 `recall`：

- 先查缓存；
- `hit` / `history` 直接返回答案；
- `weak` / `miss` 在服务端继续检索，返回 `hits`。

这样客户端只需要一次调用，不必先 `cache_lookup` 再 `search`。

长期记忆有独立的工具集：`recall_memory` / `save_memory` / `update_memory` / `delete_memory` / `search_timeline` / `get_related_memories` / `memory_feedback`。它们直接操作 `memories` 表，写入时复用记忆引擎的冲突检测（同 `subject` 不同 `value` → 旧记录 `superseded`）；删除默认软删除，保留 `deleted` 状态以便追溯。详细协议见 [MCP 参考](mcp.md)。

## 已知限制

- 没有认证和权限控制，默认只监听 `127.0.0.1`；不要直接暴露到公网。
- SQLite + 内存向量矩阵适合单机几十万 chunk；更大规模应换 pgvector / Qdrant。
- 导入是单进程后台线程；同一时间大量并发导入会争用 SQLite 写锁。
- 缓存语义匹配依赖嵌入模型；换模型后旧向量需要重建。
- Harness / Trae 等客户端是否写回取决于模型是否遵守规则，见 [MCP 参考](mcp.md#写回策略)。
