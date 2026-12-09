# MCP 参考

`diarag mcp` 启动一个 **stdio MCP server**，由 AI 客户端自动拉起。它和 Web 服务共用同一个 SQLite，数据始终留在本机。

MCP 解决的是「AI 回答前先查你的历史」：

- 你以前问过、且已经写回知识库的问题 → `recall` 直接返回历史答案；
- 没写过 → `recall` 返回检索片段，模型据此回答；
- 回答有价值 → 模型调用 `save_qa` 写回，下次就能命中。

## 工具

| 工具 | 是否写库 | 作用 |
|---|---|---|
| `recall(question, limit=3)` | 读 | **核心工具**。先查答案缓存；命中返回 `hit` / `history`，未命中或低置信时在服务端自动检索并返回 `hits`。一次调用完成。 |
| `get_conversation(conversation_id)` | 读 | 读取整段历史会话 |
| `save_qa(question, answer, session_id?, title?, client?)` | 写 | 写入切片 + 向量 + 答案缓存；之后可被 `recall` 命中 |
| `save_turn(role, content, session_id?, client?)` | 写 | 只写短期会话记忆，不进入可检索知识库 |
| `feedback(cache_id, helpful)` | 写 | 校正缓存条目；`helpful=false` 会降级或淘汰 |
| `recall_memory(question, limit=5)` | 读 | 按语义检索长期记忆（偏好、决定、事实） |
| `save_memory(content, kind, importance, subject?, value?)` | 写 | 保存一条长期记忆；同 `subject` 不同 `value` 会取代旧记录 |
| `update_memory(memory_id, content?, kind?, importance?, subject?, value?)` | 写 | 修改记忆；内容变化会重建哈希和向量 |
| `delete_memory(memory_id, hard=false)` | 写 | 默认软删除（`status=deleted`），`hard=true` 物理删除 |
| `search_timeline(query?, since?, until?, kind?, limit=20)` | 读 | 按时间范围 + 关键词查看记忆时间线 |
| `get_related_memories(memory_id, limit=5)` | 读 | 获取关联记忆，用于判断重复或冲突 |
| `memory_feedback(memory_id, helpful, correction?)` | 写 | 强化 / 拒绝记忆；提供 `correction` 会新建并取代旧记忆 |
| `import_history(path, source="auto")` | 写 | 导入本机上的 ChatGPT / Grok 导出文件 |
| `stats()` | 读 | 知识库、缓存、长期记忆统计 |

> `recall` 是只读的；它不会把回答写进知识库。真正写回靠 `save_qa`。

## `recall` 决策协议

`recall` 返回 `decision`，客户端应按下面的规则处理：

| decision | 含义 | 模型应该怎么做 |
|---|---|---|
| `hit` | 完全命中或高置信命中 | 直接原样使用 `answer`，开头注明「上次问答：`as_of`」；不要改写、不要联网搜索 |
| `history` | 相似历史，但没有高到直接命中 | 可以使用 `answer`，说明相似度和上次时间；内容不完全一致时用 `hits` 核实 |
| `weak` | 低置信参考 | `reference_answer` 只作参考，优先依据 `hits` 回答 |
| `miss` | 缓存未命中 | 依据 `hits` 回答；`hits` 为空说明知识库没有相关记录 |

返回里的 `instruction` 字段已经包含同样的要求；MCP server 的 `instructions` 也会在初始化时发给客户端。

## 长期记忆工具

`recall` 查的是「历史问答」，`recall_memory` 查的是「长期记忆」。两者互补：

| 场景 | 工具 |
|---|---|
| 回答技术问题前找历史答案 / 片段 | `recall` |
| 回答涉及用户偏好、长期决定、个人事实 | `recall_memory` |
| 用户说「记住…」或明确表达稳定偏好 | `save_memory` |
| 用户说「不对，应该是…」 | `memory_feedback(correction=...)` |
| 用户要求删除某条记忆 | `delete_memory` |
| 查看某段时间内的记忆 | `search_timeline` |
| 改一条记忆的措辞 / 重要性 | `update_memory` |
| 判断两条记忆是否重复或冲突 | `get_related_memories` |

推荐给客户端加的规则：

```text
记忆规则：
1. 回答与用户偏好、历史决定相关的问题前，调用 recall_memory 检索长期记忆。
2. 用户明确说“记住”或透露稳定偏好/决定时，调用 save_memory。
3. 用户纠正记忆时，调用 memory_feedback 并传 correction，不要直接覆盖。
4. 只有用户明确要求时才调用 delete_memory。
```

记忆写入默认参与冲突检测：同一 `subject` 下出现不同 `value` 时，旧记录会被标记为 `superseded`，不会被删除，之后可以通过 `search_timeline` 或状态字段追溯。

## 客户端配置

所有客户端都需要：

- `command`：虚拟环境里 Python 的**绝对路径**，不要依赖 PATH；
- `args`：`["-m", "diarag.cli", "mcp"]`；
- `env.DIARAG_DATA_DIR`：必须和 Web 服务使用同一个数据目录，否则 MCP 看到的是空库；
- Windows 建议加 `PYTHONIOENCODING=utf-8`。

### Claude Code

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

也可以使用 `claude mcp add`，但会修改用户配置；建议先手动确认。

### Claude Desktop

编辑：

```text
Windows：%APPDATA%\Claude\claude_desktop_config.json
macOS：~/Library/Application Support/Claude/claude_desktop_config.json
```

写入同样的 `mcpServers` 结构，保存后完全重启 Claude Desktop。

### Cursor

编辑 `~/.cursor/mcp.json`，写入同样的 `mcpServers` 结构，保存后在 Cursor 的 MCP 面板确认连接。

### Trae

Trae 国际版和 Trae CN（国内版）配置方式一样，只是目录不同：

```text
Windows 国际版：%APPDATA%\Trae\User\mcp.json
Windows 国内版：%APPDATA%\Trae CN\User\mcp.json
macOS 国际版：~/Library/Application Support/Trae/User/mcp.json
macOS 国内版：~/Library/Application Support/Trae CN/User/mcp.json
```

写入同样的 `mcpServers` 结构。也可以走界面：设置 → MCP → 添加 / 手动配置 / JSON，填入 `command`、`args`、`env`。

### DeepSeek Harness

Harness 使用自带的 MCP 管理器，不读 `mcpServers`，而是写 profile 补丁：

```text
Windows：%USERPROFILE%\.dsh\profiles\desktop\cordis.patch.yml
```

在文件末尾追加：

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

保存后**完全重启 Harness**，回到 Settings → Built-in plugins → MCP server manager，确认 `diarag` 是 Running 且能看到 14 个工具。

> YAML 里用单引号包住路径时，反斜杠是普通字符；写成正斜杠也可以。不要用双引号包 Windows 路径，除非把反斜杠写成 `\\`。

## 验证

### 手动启动

```powershell
D:\path\to\DiaRAG\.venv\Scripts\python.exe -m diarag.cli mcp
```

正常表现是「没有输出、一直等待输入」，说明 server 能启动。按 `Ctrl+C` 退出。

### 冒烟测试

```bash
.venv/Scripts/python.exe scripts/mcp_smoke_test.py
```

脚本会在临时目录启动真实 stdio server（使用 `hash` 嵌入，不碰现有数据），依次验证：

1. `initialize`
2. `list_tools`
3. `import_history`
4. `recall`（未命中 → 检索）
5. `save_qa`
6. `recall`（命中）
7. `stats`

## 写回策略

MCP server 看不到客户端的完整对话，只能等模型主动调用 `save_qa`。不同客户端的可靠性不同：

### 1. 显式要求（最可靠）

在对话里直接说：

```text
把这轮问答用 save_qa 写回知识库。
```

模型基本一定会调用。

### 2. 全局规则（半可靠）

在客户端的规则 / 全局指令里写：

```text
回答任何问题前，先调用 diarag 的 recall(question)。
即使 recall 返回 hit 或 history，只要本轮回答包含历史记录里没有的新结论、修正或更完整的版本，
回答完成后也要调用 save_qa(question, answer) 写回知识库。
问候、闲聊、一次性信息不要保存。
```

Trae 放在 **规则（Rules）**；DeepSeek Harness 放在 `~/.dsh/AGENTS.md`。

这是「模型驱动」的：模型可能遵守，也可能漏掉。没有固定触发节点——不会在窗口关闭、新开会话、空闲超时或普通轮次结束时自动补写。

### 3. 确定性 watcher（最可靠，但需要额外工具）

监听 Harness 的会话文件（`~/.dsh/sessions/*.jsonl.zstd`），解析出新的「问 + 答」，自动调用 `save_qa`。这样不依赖模型是否记得；模型已经写过的内容会因为内容哈希相同自动跳过。

> 这是后续可选的增强，当前仓库还没有内置 `watch-harness` 命令。

### 写回范围建议

值得写：

- 排查出的原因和最终结论（踩坑记录、报错根因）
- 可执行的方案、步骤、架构选型及理由
- 命令、配置片段、参数、路径
- 硬件 / 相机 / 网络设备的对接方式、标定流程

不值得写：

- 问候、闲聊、情绪表达
- 只对当前会话有效的临时状态
- 密钥、token 原文
- 一次性信息（「现在几点」「这个文件多大」）

## 故障排查

| 现象 | 检查 |
|---|---|
| 客户端看不到 `diarag` | `command` 是否是 venv 里 `python.exe` 的绝对路径；JSON 路径是否写成 `\\`；是否完全重启客户端 |
| 连接成功但查不到数据 | `DIARAG_DATA_DIR` 是否和 Web 服务一致 |
| 工具调用报编码错误 | Windows 加 `PYTHONIOENCODING=utf-8` |
| `recall` 总是 `miss` | 知识库是否导入过；是否构建过缓存；问题是否和缓存里的问句差异太大 |
| 写回后仍不命中 | 是否调用了 `save_qa`（不是 `save_turn`）；问题是否含时效性词汇（会降级为 `weak`） |
| Harness 重启后仍没有 | 确认 `cordis.patch.yml` YAML 合法；看 MCP server manager 的日志 |
