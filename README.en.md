# DiaRAG

[![Python](https://img.shields.io/badge/python-3.10%2B-blue)](https://www.python.org/)
[![License](https://img.shields.io/badge/license-MIT-green)](LICENSE)
[![Status](https://img.shields.io/badge/status-alpha-orange)](#status)
[![Deploy to Render](https://render.com/images/deploy-to-render-button.svg)](https://render.com/deploy?repo=https://github.com/duasong111/DiaRAG)

A local-first personal AI conversation memory. Import your ChatGPT / Grok exports, chunk and embed them, retrieve with hybrid search, and expose the knowledge base over MCP so your AI clients can reuse past answers instead of re-reasoning from scratch.

> Full documentation is currently in Chinese: [docs/README.md](docs/README.md). This file is a short English overview.

## Why

Useful answers get lost between chats and clients: debugging notes, commands, architecture decisions, hardware setup. DiaRAG turns exported conversations into a searchable local SQLite knowledge base and gives AI clients a `recall` tool that checks the cache and retrieved history before answering.

## Features

- Import ChatGPT (legacy and sharded exports) and Grok exports from a `.zip`; idempotent re-import.
- Keep only the active conversation branch, skipping regenerated/discarded answers.
- Hybrid retrieval: embeddings + SQLite FTS5 (trigram) fused with RRF.
- Short-term session memory and long-term memory with importance, strength and decay.
- Answer cache: exact and semantic hits return historical answers without calling an LLM.
- Any OpenAI-compatible LLM provider, configurable from the web UI (DeepSeek, OpenAI, Kimi, Zhipu, Qwen, SiliconFlow, OpenRouter, Groq, Ollama, LM Studio, custom).
- MCP stdio server with 7 tools; `recall` does cache-first lookup and server-side retrieval in one call.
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

Tools: `recall`, `get_conversation`, `save_qa`, `save_turn`, `feedback`, `import_history`, `stats`. See [docs/mcp.md](docs/mcp.md) (Chinese) for Trae, Claude Desktop, Cursor and DeepSeek Harness.

## Status

`0.1.0` alpha. Core flows work, but the schema, API and configuration may change. Intended for local personal use; there is no authentication, so do not expose the server to the public internet.

For a hosted demo, use the Render deploy button above or see [docs/deploy.md](docs/deploy.md) (Chinese). GitHub Pages cannot host the Python backend; Vercel's serverless filesystem is not suitable for SQLite.

## Privacy

All data stays in local SQLite: `data/` when running from a source checkout, `~/.diarag/` for a regular install. Only actual LLM calls send the question, retrieved snippets and memories to your chosen provider. API keys are stored in `<data dir>/llm_config.json` and masked in the UI.

## License

[MIT](LICENSE). Not affiliated with OpenAI, xAI or DeepSeek.
