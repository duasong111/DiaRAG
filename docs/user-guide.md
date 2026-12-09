# DiaRAG 使用指南

> 面向使用者的操作手册：如何导出 ChatGPT / Grok 的聊天记录、导入 DiaRAG，以及把 DiaRAG 的 MCP 接入 Trae 等 AI 客户端。
>
> 不需要懂代码，按步骤操作即可。所有聊天数据都保存在你自己的电脑上。
>
> 文档索引：[docs/README.md](README.md) · 项目主页：[README.md](../README.md) · 开发文档：[architecture.md](architecture.md) / [configuration.md](configuration.md) / [mcp.md](mcp.md)

## 目录

1. [开始之前](#1-开始之前)
2. [导出 ChatGPT 聊天记录](#2-导出-chatgpt-聊天记录)
3. [导出 Grok 聊天记录](#3-导出-grok-聊天记录)
4. [把导出文件导入 DiaRAG](#4-把导出文件导入-diarag)
5. [配置问答模型](#5-配置问答模型)
6. [在 Trae 中接入 MCP](#6-在-trae-中接入-mcp)
7. [在其他客户端接入 MCP](#7-在其他客户端接入-mcp)
8. [常见问题](#8-常见问题)
9. [隐私与安全](#9-隐私与安全)

---

## 1. 开始之前

你需要准备：

- 一台自己的电脑（Windows / macOS / Linux 都可以）
- 已安装并启动 DiaRAG
- 从 ChatGPT 或 Grok 导出的聊天记录压缩包（`.zip`）

启动 DiaRAG 后，浏览器打开：

```text
http://127.0.0.1:8000
```

页面顶部有两个入口：

| 页面 | 用途 |
|---|---|
| **知识库问答** | 提问、检索历史、查看历史会话 |
| **导入数据** | 上传 ChatGPT / Grok 导出文件，查看导入进度 |

> 建议先导入数据，再去问答。没有数据时，问答只能使用你手动保存的长期记忆。

---

## 2. 导出 ChatGPT 聊天记录

1. 登录 [ChatGPT](https://chatgpt.com)。
2. 点击左下角头像 → **设置（Settings）**。
3. 找到 **数据控制（Data controls）**。
4. 点击 **导出数据（Export data）**，再确认导出。
5. 等待 ChatGPT 准备数据。通常几分钟到几小时，准备好后会给你发一封邮件，里面有下载链接。
6. 从邮件下载 `.zip` 文件。**不要解压**，DiaRAG 直接读取压缩包。

导出的压缩包里通常有：

```text
conversations.json              ← 旧版导出
conversations-000.json          ← 新版分片导出
conversations-001.json
...
```

两种格式 DiaRAG 都支持，导入时会自动识别。

> 下载链接一般有时效，收到邮件后尽快下载。压缩包只保存在你的电脑上，不会自动上传到任何地方。

---

## 3. 导出 Grok 聊天记录

1. 登录 [Grok](https://grok.com)。
2. 打开 **设置（Settings）**。
3. 找到 **数据控制 / Data controls**。
4. 点击 **下载我的数据 / Download my data**（不同版本可能叫 **导出数据 / Export data**）。
5. 按提示确认。Grok 准备好后会提供下载链接或发邮件。
6. 下载 `.zip` 文件。**不要解压**。

Grok 的压缩包目录比较深，里面真正有用的是：

```text
ttl/30d/export_data/<你的用户ID>/prod-grok-backend.json
```

DiaRAG 会自动在压缩包里找到它，你不需要手动解压或改名。

> Grok 导出文件可能比较大（例如 100–200 MB）。导入时主要时间花在“向量化”上，属于正常现象，详见下一节。

---

## 4. 把导出文件导入 DiaRAG

### 4.1 上传

1. 打开 `http://127.0.0.1:8000`。
2. 点击顶部导航的 **导入数据**。
3. 点击虚线框选择 `.zip` 文件，或直接把文件拖进去。
4. 点击 **开始导入**。
5. 页面会显示任务状态：

```text
排队 → 处理中 → 完成 / 失败
```

不需要选择“这是 ChatGPT 还是 Grok”，DiaRAG 会根据压缩包内容自动识别。

### 4.2 导入需要多久

- 解析文件通常很快，几秒到几十秒。
- 主要耗时在把问答内容转成向量（嵌入）。文件越大、问答越多，时间越长。
- 参考：一个约 162 MB 的 Grok 导出（约 1000 个会话、5000 多轮问答、3 万多个片段），在 20 核 CPU 上大约需要 35–45 分钟。
- ChatGPT 的导出通常小一些，一般几分钟到十几分钟。

导入在后台进行，**离开页面不会中断**。你可以切回问答页，稍后再回导入页查看；回到导入页时，正在运行的任务会自动继续显示进度。

### 4.3 重复导入会怎样

DiaRAG 是幂等的：

- 同一个文件再上传一次，内容没变化的会话会被跳过。
- 看到“新增 0 个，跳过 N 个”是正常的，说明之前已经导入过。
- 如果导出里新增了对话，再次导入只会补新增部分。

### 4.4 导入后建议做一次缓存构建

导入完成后，回到 **知识库问答** 页，点击 **构建 / 更新缓存**（导入新数据后再点一次即可）。

这一步会把**导入的历史问答**回填进答案缓存。之后遇到相同或相似的问题，DiaRAG 可以直接返回历史答案，不调用 LLM，更快也更省 token。

> 注意区分：
> - **构建 / 更新缓存**：只回填导入的历史问答，适合在导入后做一次。
> - **新问答**：在网页里问完一轮后，如果有检索来源，回答会自动以“候选”状态写入缓存，不需要每次手动点。
> - **存入长期记忆**：把**当前会话**的问答整理进长期记忆表，不是导入数据的替代品；导入的数据本身已经可以检索。

### 4.5 缓存、长期记忆、导入数据是什么关系

| 数据 | 在哪里 | 怎么进来 | 用来做什么 |
|---|---|---|---|
| 导入数据 | `conversations` / `messages` / `qa_pairs` / `chunks` | 上传导出文件 | 混合检索的永久语料 |
| 答案缓存 | `answer_cache` | 构建缓存、网页新回答、MCP `save_qa` | 相同/相似问题直接返回，不调用 LLM |
| 短期记忆 | `sessions` / `session_turns` | 每次对话自动写入 | 当前会话的最近上下文，默认 24 小时过期 |
| 长期记忆 | `memories` | 点“存入长期记忆”、MCP，或记忆引擎自动提取（导入后 / 每轮问答） | 跨会话的偏好、结论，参与问答召回 |

导入的数据**不是**长期记忆表里的记录，但它会参与检索，所以照样能被问答和搜索用到。

---

## 5. 配置问答模型

DiaRAG 支持任意 OpenAI 兼容接口。最少配置一次即可问答。

### 方式一：在页面上配置（推荐）

1. 打开 **知识库问答** 页。
2. 点击右上角 **模型设置**。
3. 选择厂商，例如 DeepSeek、OpenAI、Kimi、智谱、通义千问、硅基流动、OpenRouter、Groq、Ollama、LM Studio。
4. 填写 **API Key**。
   - 使用 Ollama / LM Studio 本地模型时可以留空。
   - 留空保存表示沿用之前已保存的 Key。
5. 点击 **测试连接**。成功后会显示可用模型列表。
6. 选择或填写模型名，点击 **保存并生效**。

Key 只保存在你本机的数据目录（源码运行默认 `data/llm_config.json`，普通安装默认 `~/.diarag/llm_config.json`），页面只显示掩码（例如 `••••1234`），不会把完整 Key 发到浏览器。

### 方式二：使用 `.env`

复制 `.env.example` 为 `.env`，填写：

```dotenv
LLM_API_KEY="你的 key"
LLM_BASE_URL="https://api.deepseek.com"
LLM_MODEL_ID="deepseek-chat"
```

页面保存的配置优先级高于 `.env`。删除数据目录下的 `llm_config.json` 就会回到 `.env` 配置。

---

## 6. 在 Trae 中接入 MCP

MCP 是 AI 客户端调用 DiaRAG 的协议。接入后，Trae 在回答前可以先查你的本地知识库，命中历史答案时直接复用。

> 你消息里写的 “Trea” 就是 **Trae**。Trae 国际版和 Trae CN（国内版）配置方式一样，只是目录不同。

### 6.1 找到配置文件

先退出 Trae（避免它退出时覆盖你的修改），然后编辑：

**Windows**

```text
国际版：%APPDATA%\Trae\User\mcp.json
国内版：%APPDATA%\Trae CN\User\mcp.json
```

把 `%APPDATA%` 展开通常是：

```text
C:\Users\<你的用户名>\AppData\Roaming\Trae\User\mcp.json
C:\Users\<你的用户名>\AppData\Roaming\Trae CN\User\mcp.json
```

**macOS**

```text
国际版：~/Library/Application Support/Trae/User/mcp.json
国内版：~/Library/Application Support/Trae CN/User/mcp.json
```

如果文件不存在，就新建一个。

### 6.2 写入配置

Windows 示例（请把路径换成你自己的 DiaRAG 路径）：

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

macOS / Linux 示例：

```json
{
  "mcpServers": {
    "diarag": {
      "command": "/path/to/DiaRAG/.venv/bin/python",
      "args": ["-m", "diarag.cli", "mcp"],
      "env": {
        "DIARAG_DATA_DIR": "/path/to/DiaRAG/data"
      }
    }
  }
}
```

注意事项：

- Windows 路径在 JSON 里要写成**双反斜杠** `\\`；也可以全部用正斜杠 `/`。
- `command` 建议写虚拟环境里 `python.exe` 的**绝对路径**，不要依赖系统 PATH。
- `DIARAG_DATA_DIR` 必须和 Web 服务使用同一个数据目录，否则 MCP 看到的是空知识库。
- 如果 `mcp.json` 里已经有其他服务器，只把 `"diarag": { ... }` 加到 `mcpServers` 里面，不要删掉原有内容。

### 6.3 在 Trae 界面里添加（可选）

如果不想手动改文件，也可以：

1. 打开 Trae 设置。
2. 找到 **MCP / MCP Servers**。
3. 选择 **添加 / 手动配置 / JSON**。
4. 填入和上面相同的 `command`、`args`、`env`。

不同版本的入口名称略有差异，找带有 “MCP Servers” 或 “自定义” 的页面即可。

### 6.4 验证是否成功

1. 保存配置，完全退出并重新打开 Trae。
2. 打开 MCP 面板，确认 `diarag` 已连接。
3. 应该能看到 14 个工具：

```text
recall
get_conversation
save_turn
save_qa
feedback
recall_memory
save_memory
update_memory
delete_memory
search_timeline
get_related_memories
memory_feedback
import_history
stats
```

如果没有连接成功，看第 8 节的排查步骤。

### 6.5 推荐加三条 Trae 规则

Trae 没有 Claude Code 那样的 hooks，所以“先查历史、答完写回”需要靠规则让模型执行。

在 Trae 的 **规则（Rules）** 里添加：

**规则一：回答前先查历史**

```text
回答技术问题前，先调用 diarag 的 recall(question)。
如果返回的 decision 是 hit 或 history，直接原样使用 answer，并在开头注明「上次问答：<as_of>」，不要改写、不要联网搜索。
如果 decision 是 weak，优先依据 hits 回答，reference_answer 只作参考。
如果 decision 是 miss，依据 hits 回答；hits 为空就说明知识库没有相关记录。
```

**规则二：答完把可复用的问答写回**

```text
当本轮问答包含可复用的技术结论、方案、命令或踩坑记录时，回答完成后调用 diarag 的 save_qa(question, answer) 把这一轮写回；
问候、闲聊、一次性信息不要保存。
```

写回后，下一次相同或相似的问题就能被 `recall` 命中，直接复用历史答案。

> 这是“模型驱动”的准实时写回，不是严格实时：是否调用取决于模型是否遵守规则。想更省 token，可以只保存“结论型”问答。

**规则三：维护长期记忆**

```text
回答涉及我的稳定偏好、长期决定或项目约定时，先调用 diarag 的 recall_memory(question) 检索长期记忆。
当我明确说“记住……”或表达稳定偏好时，调用 save_memory(content, kind) 保存。
当我纠正记忆时，调用 memory_feedback(memory_id, helpful=false, correction="正确的内容")，不要直接覆盖或新增重复记录。
只有我明确要求删除时才调用 delete_memory。
```

这组规则让 `recall`（历史问答）和 `recall_memory`（长期记忆）各司其职：前者找“以前怎么答的”，后者找“我一直是什么偏好”。

---

## 7. 在其他客户端接入 MCP

DiaRAG 的 MCP server 使用标准 stdio 协议，配置结构基本一致。

### 7.1 Claude Code

在项目根目录新建 `.mcp.json`：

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

### 7.2 Claude Desktop

编辑：

```text
Windows：%APPDATA%\Claude\claude_desktop_config.json
macOS：~/Library/Application Support/Claude/claude_desktop_config.json
```

写入同样的 `mcpServers` 结构，保存后重启 Claude Desktop。

### 7.3 Cursor

编辑：

```text
~/.cursor/mcp.json
```

写入同样的 `mcpServers` 结构，保存后在 Cursor 的 MCP 面板确认连接。

### 7.4 DeepSeek Harness（桌面版）

DeepSeek Harness 使用它自带的 MCP 管理器，不读取 `mcpServers` 格式，而是写 profile 补丁文件。

1. 打开 **Settings → Built-in plugins → MCP server manager**。
2. 点击 **Open configuration file**，或者手动编辑：

```text
Windows：%USERPROFILE%\.dsh\profiles\desktop\cordis.patch.yml
```

3. 在文件末尾追加：

```yaml
- id: mcp-manager
  config:
    servers:
      diarag:
        transport: stdio
        command: 'D:/path/to/DiaRAG/.venv/Scripts/python.exe'
        cwd: 'D:/path/to/DiaRAG'
        args: ['-m', 'diarag.cli', 'mcp']
        env:
          DIARAG_DATA_DIR: 'D:/path/to/DiaRAG/data'
          PYTHONIOENCODING: 'utf-8'
```

4. 保存后重启 DeepSeek Harness。
5. 回到 **MCP server manager**，确认 `diarag` 状态是 Running，并能看到工具。

> YAML 里用单引号包住路径时，反斜杠是普通字符；写成正斜杠也可以，Windows 能正常识别。

### 7.5 让 Harness 把对话写回知识库

Harness 的 MCP 是“模型主动调用工具”，**不会**自动把每轮回答写进 DiaRAG：

- `recall` 只读：查缓存和检索，不写数据库。
- `save_qa` 才写：同时写入切片、向量和答案缓存，之后可以被检索和 `recall` 命中。
- `save_turn` 只写短期会话记忆，不进入可检索的长期知识库。
- Harness 自己的会话记录保存在 `~/.dsh/sessions/...`，DiaRAG 不会自动读取。

建议在 Harness 的全局指令文件 `~/.dsh/AGENTS.md`（Windows 为 `C:\Users\<你的用户名>\.dsh\AGENTS.md`）里加入：

```text
回答任何问题前，先调用 diarag 的 recall(question)。
即使 recall 返回 hit 或 history，只要本轮回答包含历史记录里没有的新结论、修正或更完整的版本，
回答完成后也要调用 save_qa(question, answer) 写回知识库。
问候、闲聊、一次性信息不要保存。
```

> 规则是“模型驱动”的，不能保证 100% 执行。如果发现某轮没有写回，可以直接对 Harness 说：
> “把刚才这轮问答用 save_qa 写回知识库。”

---

## 8. 常见问题

### 导入很慢，是不是卡住了？

大概率没有卡住。解析很快，主要时间在向量化。打开 **导入数据** 页看任务状态：

- “已处理 N 个会话，已导入 M 个，X 个片段”说明仍在推进。
- 大文件几十分钟是正常的。
- 可以离开页面，任务在后台继续。

如果长时间完全不变，查看服务端日志确认是否报错。

### 重复导入显示“新增 0 个”

说明这些会话之前已经导入过，属于正常的幂等行为。只有内容变化的会话会更新。

### 导入失败

1. 看任务行里的失败信息。
2. 确认文件是完整的 `.zip`，不是下载了一半的文件。
3. 确认没有超过上传大小限制（默认 2048 MB，可用 `DIARAG_MAX_UPLOAD_MB` 调整）。
4. 确认磁盘空间足够。

### 问答返回 503 / 提示未配置 LLM

打开 **知识库问答 → 模型设置**，选择厂商、填写 API Key、测试连接、保存。也可以改用 `.env` 配置后重启服务。

### Trae 里看不到 diarag 或连接失败

按顺序检查：

1. `command` 是否是虚拟环境里 `python.exe` 的绝对路径。
2. JSON 里 Windows 路径是否写成了双反斜杠 `\\`。
3. `DIARAG_DATA_DIR` 是否和 Web 服务一致。
4. 在终端手动运行一次：

```powershell
D:\path\to\DiaRAG\.venv\Scripts\python.exe -m diarag.cli mcp
```

  正常表现是“没有输出、一直等待输入”，这表示 MCP server 能启动。按 `Ctrl+C` 退出。
5. 修改配置后是否完全重启了 Trae。
6. 依赖是否安装（在项目目录下执行）：

```powershell
cd D:\path\to\DiaRAG
.venv\Scripts\python.exe -m pip install -e ".[dev]"
```

### MCP 连上了，但查不到我导入的数据

检查 `DIARAG_DATA_DIR` 是否指向 Web 服务实际使用的 `data` 目录。两边目录不一致时，MCP 会打开另一个空数据库。

### 搜索/问答没有结果

- 确认数据已经导入成功，**导入数据** 页能看到“完成”。
- 更换过嵌入模型后，旧向量不能复用，需要重新导入。
- 答案缓存没构建时，第一次问答会走完整检索和 LLM，属于正常现象。

### 缓存命中率低

- 确认导入后点过 **构建 / 更新缓存**。
- 问句和缓存里的问句差异太大时不会命中，这是正常的。
- 含“最新、现在、价格、版本号”等时效性词汇的问题会绕过直接命中，避免返回过时答案。
- 新回答先进入“候选”状态；被重复命中或点“有用”后会晋升，命中率会逐渐提高。

### 网页里问完，需要手动点“构建 / 更新缓存”或“存入长期记忆”吗

一般不需要。

- 网页里的新回答如果有检索来源，会自动以“候选”状态写入答案缓存，下一次相同问题可以直接命中。
- **构建 / 更新缓存**只用于把导入的历史问答回填进缓存，导入后点一次即可。
- **存入长期记忆**只影响 `memories` 表，适合把当前会话的结论长期保留；不点也不会影响导入数据的检索。
- 如果希望新回答进入**可检索的切片**（而不只是缓存），需要通过 MCP 调用 `save_qa`，或者重新导入。

### 在 Harness 里问过，几分钟后在网页问同一个问题会命中吗

只有在 Harness 那一轮调用了 `save_qa` 时才会。`recall` 只读，不会写库；窗口关闭、新开会话、等待都不会补写。是否调用取决于模型是否遵守规则，建议在 Harness 的全局指令里写清楚，或者直接对它说“把这轮问答用 save_qa 写回知识库”。

### 在 Trae 里保存的记忆，换到 Cursor / Harness 还能用吗

能。所有客户端都通过 `DIARAG_DATA_DIR` 指向同一个 `diarag.db`，共享的是数据，不是进程：

- 在一个客户端里 `save_memory` 保存的偏好，另一个客户端 `recall_memory` 立刻能查到；
- 关掉客户端不影响记忆，下次打开还在；
- 前提是各客户端的 MCP 配置里写**同一个数据目录**，并且使用同一份代码 / 虚拟环境（否则旧版本客户端看不到 14 个工具）。

### 需要手动整理长期记忆吗

一般不需要。导入完成和每轮本地问答后，记忆引擎会自动提取、去重、整合，并处理同一 `subject` 下的新旧值冲突。只有两种情况值得手动介入：

- 想查看记了什么：`search_timeline`，或在 MCP 里问“我最近记了哪些偏好”；
- 发现记错了：用 `memory_feedback(correction=...)` 纠正，旧记录会标为 `superseded`，不会直接消失。

---

## 9. 隐私与安全

- DiaRAG 的数据库是本地 SQLite；源码运行默认在 `data/diarag.db`，普通安装默认在 `~/.diarag/diarag.db`。
- MCP server 使用 stdio，只由本机 AI 客户端拉起，不监听网络端口。
- 只有真正调用 LLM 时，问题、检索到的片段和记忆才会发送给你选择的模型厂商；缓存命中时不会调用 LLM。
- `.env` 和 `data/` 不要提交到 Git，也不要把导出的原始聊天记录发给不可信的服务。
- 页面上的 API Key 只显示掩码；完整 Key 保存在本机数据目录的 `llm_config.json`（页面配置）或 `.env` 中。

---

## 附：命令行速查

在 DiaRAG 项目目录下：

```bash
# 启动 Web 服务
diarag serve

# 命令行导入（也可以直接用网页）
diarag import path/to/export.zip

# 检索
diarag search "FastAPI 怎么部署"

# 回填答案缓存（幂等，可重复执行）
diarag cache build

# 启动 MCP server（stdio，一般由客户端自动拉起）
diarag mcp

# 统计
diarag stats
```

Windows 虚拟环境下的完整路径示例：

```powershell
D:\path\to\DiaRAG\.venv\Scripts\python.exe -m diarag.cli serve
D:\path\to\DiaRAG\.venv\Scripts\python.exe -m diarag.cli import D:\downloads\export.zip
```
