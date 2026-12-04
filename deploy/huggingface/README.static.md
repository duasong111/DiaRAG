---
title: DiaRAG Static Preview
emoji: 🧠
colorFrom: indigo
colorTo: green
sdk: static
pinned: false
license: mit
short_description: DiaRAG 界面静态预览（后端未接入）
---

# DiaRAG 界面预览

这是 DiaRAG 前端的**静态预览**，用来先展示界面：

- 页面布局、问答、检索、导入流程都可以点击体验；
- 所有数据都是 `mock-api.js` 里的示例数据；
- 后端没有运行，不会真的导入文件、调用模型或写入数据库；
- 完整功能需要运行 FastAPI 后端（本地或 Render）。

## 本地体验完整版

```bash
git clone https://github.com/duasong111/DiaRAG.git
cd DiaRAG
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
diarag serve
```

文档：[GitHub 仓库](https://github.com/duasong111/DiaRAG) · [使用指南](https://github.com/duasong111/DiaRAG/blob/main/docs/user-guide.md)
