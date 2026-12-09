# Changelog

本项目遵循 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/) 的结构，版本号遵循 [Semantic Versioning](https://semver.org/lang/zh-CN/)。

## [Unreleased]

### Added

- 公网体验版：`DIARAG_DEMO_MODE` 限流、服务器不保存模型 Key、访客 Key 仅存浏览器
- 自动化记忆引擎（`memory_engine.py`）：从用户消息提取事实/偏好/决定，自动去重、整合、冲突消解；支持 `diarag memory engine` 和 `POST /api/memories/engine/run`
- MCP 长期记忆工具：`recall_memory` / `save_memory` / `update_memory` / `delete_memory` / `search_timeline` / `get_related_memories` / `memory_feedback`（MCP 工具总数 7 → 14）
- 可选 LangChain 适配层：`DIARAG_CHAT_BACKEND=langchain`，检索/缓存/记忆/MCP 不变
- Hugging Face Spaces 部署：`deploy/huggingface/` 与 `scripts/build_hf_space.py`（默认 Gradio SDK 免费方案，Docker SDK 需付费）
- 静态界面预览：`--sdk static` 生成纯前端版（`mock-api.js` 提供示例数据），不需要后端
- Docker / Render 部署文件（`Dockerfile`、`docker-entrypoint.sh`、`render.yaml`）

### Planned

- 确定性写回：监听 Harness 会话文件并自动 `save_qa`
- 更多导入来源：Claude、Gemini Takeout、通用 JSON / Markdown
- 多用户认证与行级隔离
- 发布 pip 包

## [0.1.0] - 2026-12-02

首个公开 alpha 版本。

### Added

- ChatGPT 导出导入：旧版 `conversations.json`、新版 `conversations-*.json` 分片
- Grok 导出导入：`prod-grok-backend.json`，兼容 ISO / Unix / Mongo `$date` 时间戳
- 只保留激活分支，过滤系统 / 工具 / 隐藏消息
- 按「问 + 答」切片，长答案滑动窗口
- 向量检索 + SQLite FTS5（trigram）混合检索，RRF 融合
- 短期记忆（会话 + TTL）与长期记忆（重要性、强度、遗忘曲线）
- 答案缓存：回填、语义匹配、`candidate` / `active` / `stale` / `rejected` 状态、反馈晋升
- 多厂商 LLM 配置：DeepSeek、OpenAI、Kimi、智谱、通义、硅基流动、OpenRouter、Groq、Ollama、LM Studio、自定义
- 页面「模型设置」：测试连接、拉取模型、保存热替换、API Key 掩码
- FastAPI 后端 + 零构建双页前端（知识库问答 / 导入数据）
- MCP stdio server：`recall` / `get_conversation` / `save_qa` / `save_turn` / `feedback` / `import_history` / `stats`
- 命令行：`serve` / `import` / `search` / `stats` / `memory` / `session` / `consolidate` / `cache` / `mcp`
- 测试：导入、检索、记忆、缓存、MCP、LLM 配置、API
- 文档：使用指南、架构设计、配置说明、MCP 参考、HTTP API、开发指南

### Security

- LLM API Key 只保存在本机，接口只返回掩码
- 上传大小、解压后大小、zip 成员数量限制
- 默认只监听 `127.0.0.1`
