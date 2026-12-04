---
title: DiaRAG Demo
emoji: 🧠
colorFrom: indigo
colorTo: green
sdk: gradio
app_file: app.py
pinned: false
license: mit
short_description: 导入 ChatGPT/Grok 历史，做 RAG 检索与缓存问答
---

# DiaRAG 在线体验

把你的 ChatGPT / Grok 聊天记录变成可检索的个人知识库，回答重复问题前先查历史。

这个 Space 是公共体验版：

- 示例数据会在首次启动时自动导入；
- 命中历史问答的答案缓存时**不需要任何 API Key**；
- 想体验 AI 生成回答，点右上角「模型设置」，填**你自己的** API Key；
- Key 只保存在你的浏览器里，不会写入服务器；
- 所有访客共享同一个知识库，**请勿上传真实聊天记录、隐私数据或密钥**；
- Space 重启 / 重新构建后数据会重置。

## 试试这些问题

- FastAPI 怎么部署？
- 数据库怎么选？
- 怎么撤销最近一次提交？

## 本地使用

```bash
git clone https://github.com/duasong111/DiaRAG.git
cd DiaRAG
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
diarag serve
```

完整文档：[GitHub 仓库](https://github.com/duasong111/DiaRAG) · [使用指南](https://github.com/duasong111/DiaRAG/blob/main/docs/user-guide.md) · [MCP 接入](https://github.com/duasong111/DiaRAG/blob/main/docs/mcp.md)
