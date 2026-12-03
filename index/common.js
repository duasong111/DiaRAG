/* 两个页面共用的小工具 */

const $ = (id) => document.getElementById(id);

function esc(value) {
  return String(value ?? "").replace(/[&<>"']/g, (c) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"
  }[c]));
}

async function refreshStats() {
  try {
    const res = await fetch("/api/stats");
    const data = await res.json();
    if (data.demo && !document.querySelector(".demo-banner")) {
      const banner = document.createElement("div");
      banner.className = "demo-banner";
      banner.textContent =
        "公共体验版：所有人共享知识库，服务重启后数据会重置；请使用你自己的模型 Key（只保存在你的浏览器），勿上传隐私数据。";
      document.body.prepend(banner);
    }
    const c = data.counts || {};
    const mem = c.memories || {};
    const cache = c.cache || {};
    const longTerm = Object.entries(mem)
      .filter(([key]) => key.startsWith("long_term"))
      .reduce((sum, [, value]) => sum + value, 0);
    const items = [
      ["会话", c.conversations], ["问答", c.qa_pairs], ["片段", c.chunks],
      ["短期记忆", c.session_turns], ["长期记忆", longTerm],
      ["缓存", cache.total], ["缓存命中", cache.total_hits]
    ];
    const stats = $("stats");
    if (stats) {
      stats.innerHTML = items.map(([label, value]) =>
        `<div class="stat"><b>${esc(value ?? 0)}</b>${esc(label)}</div>`).join("");
    }
    const embedder = $("embedder");
    if (embedder) embedder.textContent = `embedding: ${data.embedder || "?"}`;
    const cacheInfo = $("cacheInfo");
    if (cacheInfo && cache.total !== undefined) {
      const saved = cache.estimated_tokens_saved ?? 0;
      cacheInfo.textContent =
        `答案缓存 ${cache.total} 条 · 命中 ${cache.total_hits ?? 0} 次 · 约省 ${saved} tokens`;
    }
  } catch (err) { /* ignore */ }
}
