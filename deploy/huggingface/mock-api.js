/* 静态预览用的 mock API：只拦截 /api/*，不改变界面本身的代码。 */
(() => {
  const now = new Date().toISOString();
  const asOf = "2026-11-20T10:00:00+00:00";

  const stats = {
    counts: {
      conversations: 3,
      messages: 10,
      qa_pairs: 5,
      chunks: 5,
      sessions: 2,
      session_turns: 4,
      import_jobs: 1,
      memories: { long_term_fact: 2, long_term_pref: 1 },
      cache: {
        total: 5,
        by_status: { active: 5 },
        total_hits: 12,
        estimated_tokens_saved: 2400,
      },
    },
    embedder: "hash",
    demo: false,
  };

  const llmConfig = {
    provider: "deepseek",
    provider_name: "DeepSeek",
    base_url: "https://api.deepseek.com",
    model: "deepseek-chat",
    configured: false,
    api_key_set: false,
    api_key_masked: "",
    api_key_required: true,
    timeout_sec: 90,
    max_tokens: 1200,
    source: "preview",
    demo: true,
  };

  const providers = {
    providers: [
      {
        id: "deepseek",
        name: "DeepSeek",
        base_url: "https://api.deepseek.com",
        models: ["deepseek-chat", "deepseek-reasoner"],
        api_key_required: true,
      },
      {
        id: "openai",
        name: "OpenAI",
        base_url: "https://api.openai.com/v1",
        models: ["gpt-4o-mini"],
        api_key_required: true,
      },
      {
        id: "custom",
        name: "自定义 OpenAI 兼容",
        base_url: "http://127.0.0.1:11434/v1",
        models: ["local-model"],
        api_key_required: false,
      },
    ],
  };

  const sessions = [
    {
      id: "preview-fastapi",
      first_question: "FastAPI 怎么部署？",
      turn_count: 4,
      last_active_at: asOf,
    },
    {
      id: "preview-git",
      first_question: "怎么撤销最近一次提交？",
      turn_count: 2,
      last_active_at: now,
    },
  ];

  const turns = [
    { role: "user", content: "FastAPI 怎么部署？" },
    {
      role: "assistant",
      content: "用 uvicorn 启动，例如：\n\n```bash\nuvicorn main:app --host 0.0.0.0 --port 8000\n```",
    },
    { role: "user", content: "数据库怎么选？" },
    {
      role: "assistant",
      content: "单机推荐 SQLite 并开启 WAL；多用户并发再上 PostgreSQL + pgvector。",
    },
  ];

  const chatAnswer = {
    answer:
      "用 `uvicorn` 启动 FastAPI：\n\n```bash\nuvicorn main:app --host 0.0.0.0 --port 8000\n```\n\n> 静态预览：这是示例回答，接入后端后会命中真实知识库。",
    session_id: "preview-session",
    model: "static-preview",
    usage: null,
    cached: true,
    cache: {
      decision: "hit",
      similarity: 1,
      reason: "exact",
      id: "preview-cache",
      status: "active",
      as_of: asOf,
      matched_question: "FastAPI 怎么部署？",
      hit_count: 1,
      confidence: 0.65,
      source_kind: "imported",
      source_ref: "preview-qa",
    },
    sources: [
      {
        qa_pair_id: "preview-qa",
        conversation_id: "preview-conv",
        title: "FastAPI 部署与数据库",
        source: "chatgpt",
        as_of: asOf,
        snippet: "用 uvicorn 启动，例如 uvicorn main:app --host 0.0.0.0 --port 8000。",
      },
    ],
    memories: [],
  };

  const searchHits = [
    {
      chunk_id: "preview-chunk-1",
      title: "FastAPI 部署与数据库",
      source: "chatgpt",
      as_of: asOf,
      score: 0.0328,
      text: "用 uvicorn 启动，例如 uvicorn main:app --host 0.0.0.0 --port 8000。",
    },
    {
      chunk_id: "preview-chunk-2",
      title: "FastAPI 部署与数据库",
      source: "chatgpt",
      as_of: asOf,
      score: 0.0161,
      text: "单机推荐 SQLite 并开启 WAL；多用户并发再上 PostgreSQL + pgvector。",
    },
  ];

  const importJob = {
    id: "preview-job",
    filename: "sample_chatgpt_export.zip",
    source: "chatgpt",
    status: "success",
    message: "示例任务：已导入 3 段会话（静态预览）",
    created_at: now,
    finished_at: now,
  };

  const routes = [
    [/^\/api\/stats$/, () => stats],
    [/^\/api\/chat\/config$/, () => llmConfig],
    [/^\/api\/llm\/config$/, () => llmConfig],
    [/^\/api\/llm\/providers$/, () => providers],
    [
      /^\/api\/llm\/test$/,
      () => ({
        ok: true,
        message: "静态预览：不会真的调用模型",
        models: ["deepseek-chat"],
        latency_ms: 0,
        persisted: false,
      }),
    ],
    [/^\/api\/sessions$/, () => ({ sessions })],
    [/^\/api\/sessions\/[^/]+\/turns$/, () => ({ turns })],
    [/^\/api\/sessions\/[^/]+\/consolidate$/, () => ({ ok: true })],
    [/^\/api\/chat$/, () => chatAnswer],
    [/^\/api\/search$/, () => ({ query: "", count: searchHits.length, hits: searchHits })],
    [
      /^\/api\/cache\/stats$/,
      () => ({
        total: 5,
        by_status: { active: 5 },
        total_hits: 12,
        estimated_tokens_saved: 2400,
      }),
    ],
    [
      /^\/api\/cache\/build$/,
      () => ({
        scanned: 5,
        inserted: 5,
        skipped_existing: 0,
        skipped_quality: 0,
        duplicates: 0,
        duration_sec: 0,
      }),
    ],
    [/^\/api\/cache\/[^/]+\/feedback$/, () => ({ ok: true })],
    [/^\/api\/imports$/, () => ({ jobs: [importJob] })],
    [/^\/api\/import$/, () => ({ job_id: importJob.id, status: "queued" })],
    [/^\/api\/imports\/[^/]+$/, () => importJob],
  ];

  const originalFetch = window.fetch.bind(window);

  window.fetch = (input, init = {}) => {
    const raw = typeof input === "string" ? input : (input && input.url) || "";
    let path;
    try {
      path = new URL(raw, window.location.href).pathname;
    } catch (err) {
      return originalFetch(input, init);
    }

    for (const [pattern, handler] of routes) {
      if (pattern.test(path)) {
        return Promise.resolve(
          new Response(JSON.stringify(handler()), {
            status: 200,
            headers: { "Content-Type": "application/json; charset=utf-8" },
          })
        );
      }
    }

    if (path.startsWith("/api/")) {
      return Promise.resolve(
        new Response(JSON.stringify({}), {
          status: 200,
          headers: { "Content-Type": "application/json; charset=utf-8" },
        })
      );
    }

    return originalFetch(input, init);
  };

  document.addEventListener("DOMContentLoaded", () => {
    if (document.querySelector(".demo-banner")) return;
    const banner = document.createElement("div");
    banner.className = "demo-banner";
    banner.textContent =
      "静态预览：这里只展示界面，后端未运行；统计、回答和导入进度均为示例数据。";
    document.body.prepend(banner);
  });
})();
