# HTTP API

DiaRAG 的 Web 服务基于 FastAPI，默认监听 `http://127.0.0.1:8000`。交互式文档在 `/docs`（FastAPI 自带 Swagger UI），但生产环境建议只用本机。

> 当前没有认证。不要把服务直接暴露到公网。

## 页面与静态资源

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/` | 知识库问答页 |
| GET | `/import` | 导入数据页 |
| GET | `/static/*` | 前端 CSS / JS |
| GET | `/docs` | Swagger UI |
| GET | `/openapi.json` | OpenAPI schema |

## 健康检查与统计

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/health` | `{"status":"ok","embedder":"...","dim":512}` |
| GET | `/api/stats` | 会话、问答、片段、记忆、缓存、导入任务统计 |

## 导入

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/api/import` | 上传 `.zip` / `.json`；multipart 字段：`file`、`source`（`auto` / `chatgpt` / `grok`）、`user_id`（可选） |
| GET | `/api/imports/{job_id}` | 单个任务状态与报告 |
| GET | `/api/imports?limit=10` | 最近导入任务 |

上传后立即返回，任务在后台线程执行：

```json
{
  "job_id": "8f3c...",
  "status": "queued",
  "filename": "export.zip",
  "bytes": 12345678
}
```

任务状态：

```json
{
  "id": "8f3c...",
  "filename": "export.zip",
  "source": "chatgpt",
  "status": "success",
  "message": "导入完成（chatgpt）：新增 12 个会话，跳过 0 个，30 轮问答，42 个片段",
  "report": {
    "conversations_seen": 12,
    "conversations_imported": 12,
    "conversations_skipped": 0,
    "messages": 120,
    "qa_pairs": 30,
    "chunks": 42,
    "errors": [],
    "duration_sec": 8.21,
    "finished_at": "2026-12-02T10:00:00+00:00",
    "source": "chatgpt"
  },
  "created_at": "2026-12-02T09:59:51+00:00",
  "finished_at": "2026-12-02T10:00:00+00:00"
}
```

## 检索

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/search?q=&limit=10&source=` | 混合检索，不调用 LLM |

```json
{
  "query": "FastAPI 怎么部署",
  "count": 2,
  "hits": [
    {
      "chunk_id": "...",
      "qa_pair_id": "...",
      "conversation_id": "...",
      "text": "会话：...\n问：...\n答：...",
      "title": "FastAPI 部署与数据库",
      "source": "chatgpt",
      "model": "gpt-4o",
      "as_of": "2023-11-14T22:13:20+00:00",
      "score": 0.0328,
      "vector_score": 0.81,
      "vector_rank": 1,
      "fts_rank": 2
    }
  ]
}
```

`score` 是 RRF 融合分，不是余弦相似度；详见图 [架构设计](architecture.md#混合检索)。

## 问答

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/chat/config` | 当前 LLM 状态；不返回 key |
| POST | `/api/chat` | 知识库问答 |

请求：

```json
{
  "question": "FastAPI 怎么部署？",
  "session_id": "可选，复用短期记忆",
  "top_k": 6,
  "use_memory": true,
  "use_cache": true
}
```

响应包含：

- `answer`：最终回答；
- `cached`：是否直接命中缓存；
- `cache`：缓存判定（`decision` / `similarity` / `status` / `reason`）；
- `cache_id`：本轮新回答写入缓存后的 ID（未写入时为 `null`）；
- `sources`：检索片段或缓存来源；
- `memories`：本轮召回并注入 prompt 的长期记忆；
- `session_id`：短期记忆会话 ID；
- `model` / `usage`：实际调用的模型与 token 用量（缓存命中时 `model` 为 `cache`）。

缓存命中时不会调用 LLM，`sources` 来自缓存条目；未命中时会调用 LLM，响应时间取决于厂商。

错误：

| 状态码 | 含义 |
|---|---|
| 400 | 参数不合法（空问题、session 不存在等） |
| 503 | LLM 未配置或调用失败 |

## 会话与长期记忆

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/api/sessions` | 创建短期会话 |
| GET | `/api/sessions?limit=50` | 最近会话列表 |
| POST | `/api/sessions/{id}/turns` | 追加一轮 |
| GET | `/api/sessions/{id}/turns?include_expired=true` | 读取轮次；默认只返回 TTL 内 |
| POST | `/api/sessions/{id}/consolidate` | 会话整合为长期记忆 |
| POST | `/api/sessions/prune` | 清理过期短期记忆 |
| POST | `/api/memories` | 添加长期记忆 |
| GET | `/api/memories/recall?q=&limit=5` | 长期记忆召回 |
| GET | `/api/memories?status=active&kind=&limit=100` | 长期记忆列表 |
| POST | `/api/memories/{id}/reinforce` | 强化记忆 |
| POST | `/api/memories/decay` | 执行遗忘 |
| POST | `/api/memories/engine/run` | 记忆引擎：提取 / 冲突消解 / 去重 / 整合 |

添加长期记忆：

```json
{
  "content": "本机开发用 Python 3.12，虚拟环境在 .venv",
  "kind": "note",
  "importance": 0.7,
  "source_ref": "manual",
  "scope": "long_term",
  "ttl_hours": null
}
```

手动跑记忆引擎：

```json
{
  "source": "imported",
  "use_llm": false,
  "limit": 200,
  "actions": ["extract", "conflicts", "dedupe", "consolidate"],
  "reprocess": false
}
```

返回每一阶段的计数（`extract.added`、`dedupe.merged`、`consolidate.merged`、`conflicts.superseded`）和当前 active 记忆数。`source=session` 时必须带 `session_id`。

## 答案缓存

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/cache/stats` | 条数、状态、命中次数、估算节省 token |
| POST | `/api/cache/build` | 从已有问答回填缓存（幂等） |
| GET | `/api/cache?status=&limit=100` | 缓存条目列表 |
| GET | `/api/cache/lookup?q=` | 只看缓存判定，不调用 LLM |
| POST | `/api/cache/{id}/feedback` | `{"helpful": true}` / `false` |

`/api/cache/lookup` 返回 `decision`：`hit` / `history` / `weak` / `miss`，以及 `similarity`、`status`、`reason`。排查「为什么没命中」时先看它。

## LLM 配置

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/llm/providers` | 预设厂商列表 |
| GET | `/api/llm/config` | 当前配置；key 只返回掩码 |
| POST | `/api/llm/test` | 测试连通性 |
| POST | `/api/llm/config` | 保存并热替换 |

测试请求：

```json
{
  "provider": "deepseek",
  "base_url": "https://api.deepseek.com",
  "model": "deepseek-chat",
  "api_key": "sk-..."
}
```

留空的字段会沿用已保存配置；`api_key` 留空表示不修改已有 key。

## 错误格式

FastAPI 默认返回：

```json
{ "detail": "错误说明" }
```

常见：

- `400`：参数不合法、Base URL 不合法、自定义厂商缺少 Base URL；
- `404`：任务 / 会话 / 缓存条目 / 记忆不存在；
- `413`：上传文件超过限制；
- `503`：LLM 未配置或调用失败。

## 安全边界

- 所有数据都在本机 SQLite；API 没有鉴权。
- 上传接口只接受 `.zip` / `.json`，并限制文件大小和解压后大小。
- LLM API Key 只保存在 `data/llm_config.json`，接口只返回掩码。
- 不要把 `diarag serve --host 0.0.0.0` 直接暴露到公网。
