# DiaRAG

[![Python](https://img.shields.io/badge/python-3.10%2B-blue)](https://www.python.org/)
[![License](https://img.shields.io/badge/license-MIT-green)](LICENSE)
[![Status](https://img.shields.io/badge/status-alpha-orange)](#status)
[![Hugging Face Spaces](https://img.shields.io/badge/%F0%9F%A4%97%20Hugging%20Face-Spaces-yellow)](docs/deploy.md)
[![UI Preview](https://img.shields.io/badge/UI%20Preview-%E2%9C%A8%20Static%20Demo-blue)](https://duasong-diarag-static.static.hf.space/)

A local-first personal AI conversation memory. Import your ChatGPT / Grok exports, chunk and embed them, retrieve with hybrid search, and expose the knowledge base over MCP so your AI clients can reuse past answers instead of re-reasoning from scratch.

> [Online UI preview](https://duasong-diarag-static.static.hf.space/) (static pages, no backend, sample data). Full documentation is currently in Chinese: [docs/README.md](docs/README.md). This file is a short English overview.

## Why

Useful answers get lost between chats and clients: debugging notes, commands, architecture decisions, hardware setup. DiaRAG turns exported conversations into a searchable local SQLite knowledge base and gives AI clients a `recall` tool that checks the cache and retrieved history before answering.

## Features

- Import ChatGPT (legacy and sharded exports) and Grok exports from a `.zip`; idempotent re-import.
- Keep only the active conversation branch, skipping regenerated/discarded answers.
- Hybrid retrieval: embeddings + SQLite FTS5 (trigram) fused with RRF.
- Short-term session memory and long-term memory with importance, strength and decay.
- Automatic memory engine: extracts facts, preferences and decisions after import, then deduplicates, consolidates and resolves conflicting values.
- Answer cache: exact and semantic hits return historical answers without calling an LLM.
- Any OpenAI-compatible LLM provider, configurable from the web UI (DeepSeek, OpenAI, Kimi, Zhipu, Qwen, SiliconFlow, OpenRouter, Groq, Ollama, LM Studio, custom).
- MCP stdio server with 14 tools; `recall` does cache-first lookup and server-side retrieval in one call, plus long-term memory tools (`save_memory`, `update_memory`, `delete_memory`, `search_timeline`, `memory_feedback`, ...).
- Zero-build frontend: FastAPI + plain HTML/CSS/JS.

## Quick start

Requires Python 3.10+.

```bash
git clone https://github.com/duasong111/DiaRAG.git
cd DiaRAG

python -m venv .venv
# Windows
.venv\Scripts\activate
# macOS / Linux
# source .venv/bin/activate

pip install -e ".[dev]"
pip install -e ".[fastembed]"   # optional, recommended for Chinese

diarag serve
# open http://127.0.0.1:8000
```

Configure an LLM either in the UI (top-right **Model settings**) or via `.env`:

```dotenv
LLM_API_KEY="sk-your-key"
LLM_BASE_URL="https://api.deepseek.com"
LLM_MODEL_ID="deepseek-chat"
```

Generate a demo export if you do not have real data:

```bash
python scripts/make_sample_export.py
diarag import samples/sample_chatgpt_export.zip
diarag search "how to deploy FastAPI"
```

## MCP

Add `diarag` to your client's MCP config. Example for Claude Code (`.mcp.json`):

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

Tools (14): `recall`, `get_conversation`, `save_qa`, `save_turn`, `feedback`, `import_history`, `stats`, plus the long-term memory set `recall_memory`, `save_memory`, `update_memory`, `delete_memory`, `search_timeline`, `get_related_memories`, `memory_feedback`. See [docs/mcp.md](docs/mcp.md) (Chinese) for Trae, Claude Desktop, Cursor and DeepSeek Harness.

## Status

`0.1.0` alpha. Core flows work, but the schema, API and configuration may change. Intended for local personal use; there is no authentication, so do not expose the server to the public internet.

For a hosted demo, deploy to Hugging Face Spaces (free, no credit card). The Spaces Docker SDK is a paid feature, so the build script generates a free Gradio-SDK package that starts DiaRAG's FastAPI app directly: `python scripts/build_hf_space.py --repo <user>/<space>` and follow [docs/deploy.md](docs/deploy.md) (Chinese). Visitors bring their own LLM key, stored only in their browser; cached answers need no key. GitHub Pages cannot host the Python backend; Vercel's serverless filesystem is not suitable for SQLite. A Render blueprint is kept as an alternative.

## Privacy

All data stays in local SQLite: `data/` when running from a source checkout, `~/.diarag/` for a regular install. Only actual LLM calls send the question, retrieved snippets and memories to your chosen provider. API keys are stored in `<data dir>/llm_config.json` and masked in the UI.

## License

[MIT](LICENSE). Not affiliated with OpenAI, xAI or DeepSeek.
