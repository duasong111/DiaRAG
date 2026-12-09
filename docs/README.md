# DiaRAG 文档

DiaRAG 是一个本地优先的个人 AI 对话记忆库：导入 ChatGPT / Grok 导出，切片、嵌入、混合检索，并通过 MCP 让 AI 客户端在回答前先查历史。

- 项目主页：[README.md](../README.md)
- 当前版本：`0.1.0`（alpha，接口和数据格式仍可能调整）

## 使用者

| 文档 | 内容 |
|---|---|
| [使用指南](user-guide.md) | 导出 ChatGPT / Grok、导入数据、配置问答模型、在 Trae / Claude / Cursor / DeepSeek Harness 中接入 MCP、常见问题 |

## 开发者

| 文档 | 内容 |
|---|---|
| [架构设计](architecture.md) | 导入管线、数据表、切片、嵌入、混合检索、长短期记忆、记忆引擎、答案缓存、问答流程 |
| [配置说明](configuration.md) | 环境变量、页面模型设置、厂商预设、优先级、记忆引擎、嵌入模型、上传限制 |
| [MCP 参考](mcp.md) | 14 个 MCP 工具（含长期记忆工具集）、`recall` 决策协议、各客户端配置、写回策略与限制 |
| [HTTP API](api.md) | FastAPI 路由、请求参数、响应示例、错误码 |
| [部署指南](deploy.md) | 部署到 Hugging Face Spaces / Render / Docker 公网演示、免费层限制 |
| [开发指南](development.md) | 本地开发、测试、目录结构、扩展导入器、发布检查清单 |

## 快速导航

- 想直接跑起来：[README → 快速开始](../README.md#快速开始)
- 想导出自己的聊天记录：[使用指南 → 导出 ChatGPT](user-guide.md#2-导出-chatgpt-聊天记录) / [导出 Grok](user-guide.md#3-导出-grok-聊天记录)
- 想接入 Trae：[使用指南 → 在 Trae 中接入 MCP](user-guide.md#6-在-trae-中接入-mcp)
- 想了解缓存为什么命中 / 不命中：[架构设计 → 答案缓存](architecture.md#答案缓存)
- 想贡献代码：[CONTRIBUTING.md](../CONTRIBUTING.md)

## 文档约定

- 命令默认在项目根目录执行，Python 指虚拟环境里的解释器。
- 路径示例使用 `D:\path\to\DiaRAG` 或 `/path/to/DiaRAG` 作为占位符，请替换成自己的实际路径。
- 所有数据默认保存在本机 `data/`，不会上传到 DiaRAG 自己的服务器（项目没有服务器）。
