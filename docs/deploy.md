# 部署到公网

这份文档说明如何把 DiaRAG 部署成一个可以分享的演示地址。

## 先排除两个选项

| 平台 | 能不能跑 DiaRAG | 原因 |
|---|---|---|
| GitHub Pages | 不能 | 只能托管静态文件，没有 Python 后端、没有 SQLite、不能执行导入/问答 |
| Vercel | 不建议 | 有 Python Serverless，但文件系统只读/临时，SQLite 无法可靠持久化，后台导入线程和嵌入模型也不适合 Serverless |

GitHub Pages 可以作为“落地页”，放一个按钮跳到真正的 demo；真正运行 DiaRAG 需要能跑长期进程的容器。

## 最快：静态界面预览（Static SDK）

如果只想先把**界面**公开展示出来、暂时不跑后端，可以用 Spaces 的 **Static SDK**：完全免费、推送后几十秒就能打开，不需要构建，也没有休眠冷启动。

```bash
python scripts/build_hf_space.py --repo <你的用户名>/<space名> --sdk static
```

它会生成 `build/hf-static/`：

- `index.html` / `import.html`：真实前端页面；
- `static/style.css`、`static/common.js`：真实样式和脚本；
- `static/mock-api.js`：拦截所有 `/api/*` 请求，返回示例数据。

然后按脚本提示创建 Space（SDK 选 **Static**，模板 **Blank**）并推送：

```bash
cd build/hf-static
git init -b main
git remote add origin https://huggingface.co/spaces/<你的用户名>/<space名>
git add .
git commit -m "deploy: DiaRAG static preview"
git push -u origin main --force
```

限制：页面能点、能看交互，但**不会真的导入文件、不会调用模型、不会写数据库**；顶部会显示“静态预览”提示。需要真实功能时再用下面的 Gradio SDK 方案。

> 静态 Space 的直链形如 `https://<用户名>-<space名>.static.hf.space/`，比 Gradio 版多一段 `.static`；`https://<用户名>-<space名>.hf.space` 会 404。分享时也可以直接发 Space 页面地址 `https://huggingface.co/spaces/<用户名>/<space名>`。

## 推荐：Hugging Face Spaces（Gradio SDK，免费）

免费、**不需要银行卡**。

> **注意：Spaces 的 Docker SDK 目前是付费功能。** 所以这里用免费的 **Gradio SDK** 容器：`app.py` 不弹 Gradio 界面，而是直接启动 DiaRAG 的 FastAPI 服务。这是社区常用做法，但属于非官方用法，HF 以后如果调整运行方式，可能需要再适配。

| 项目 | 免费版 |
|---|---|
| 公网地址 | `https://<用户名>-<space名>.hf.space` |
| 资源 | CPU Basic（2 vCPU / 16 GB 内存） |
| 休眠 | 48 小时无人访问后休眠，下次访问自动唤醒 |
| 磁盘 | 临时，重启/重新构建后清空 |
| 费用 | 0，无需绑卡 |

### 1. 生成部署目录

在仓库根目录执行：

```bash
python scripts/build_hf_space.py --repo <你的用户名>/<space名>
```

它会生成 `build/hf-space/`，里面是完整的 Space 仓库：`app.py`、`requirements.txt`、Space 卡片 `README.md`、源码和前端。这个目录已在 `.gitignore` 中，不会污染主仓库。

### 2. 创建 Space

1. 打开 [huggingface.co/new-space](https://huggingface.co/new-space)。
2. 填 Space 名称，例如 `diarag-demo`。
3. **SDK 选 Gradio**，模板选 **Blank**。
4. 硬件选 **CPU Basic**（免费）。
5. 可见性选 **Public**，点 **Create Space**。

### 3. 推送到 Space 仓库

首次推送：

```bash
cd build/hf-space
git init -b main
git remote add origin https://huggingface.co/spaces/<你的用户名>/<space名>
git add .
git commit -m "deploy: DiaRAG demo"
git push -u origin main --force
```

第一次用 `--force` 覆盖 Space 创建时自带的初始 README；之后更新不需要再加。

推送时会要求输入账号和密码：

- 用户名：Hugging Face 用户名；
- 密码：**Access Token**（不是登录密码），在 [settings/tokens](https://huggingface.co/settings/tokens) 新建一个带 **write** 权限的 token。

### 4. 等待构建

Space 页面会显示构建日志，首次大约 3–8 分钟。完成后访问：

```text
https://<用户名>-<space名>.hf.space
```

例如 `https://duasong-diarag-demo.hf.space`。

### 5. 更新部署

改了代码后，重新生成并推送：

```bash
python scripts/build_hf_space.py --repo <你的用户名>/<space名>
cd build/hf-space
git add .
git commit -m "deploy: update demo"
git push
```

脚本会保留 `build/hf-space/.git`，所以远程地址和提交历史都不会丢。

### 6. 把链接放到 GitHub

1. 打开 GitHub 仓库 → **Settings → General → Website**，填 Space 地址。
2. 把 `README.md` 顶部的体验徽章换成你的真实地址：

```markdown
[![Live Demo](https://img.shields.io/badge/Live%20Demo-%F0%9F%A4%97%20Hugging%20Face-yellow)](https://<用户名>-<space名>.hf.space)
```

## 首次启动会自动灌示例数据

Gradio 版的 `app.py` 会在启动前检查数据目录里的 `diarag.db`：

- 不存在 → 生成 `scripts/make_sample_export.py` 的示例 zip，执行 `diarag import` 和 `diarag cache build`；
- 已存在 → 直接启动。

Docker 版由 `docker-entrypoint.sh` 做同样的事。Space 免费实例重启/重建后数据被清空，下次启动会重新灌示例数据，所以演示站不会长期空库。

## 模型 Key 怎么处理

服务器**不配置任何 Key**：

- 示例数据里的问题（例如「FastAPI 怎么部署？」）会命中答案缓存，不调用 LLM；
- 访客想体验 AI 生成回答时，点「模型设置」填**自己的** Key；
- Key 只保存在访客浏览器的 `localStorage`，每次问答临时传给服务端，不写盘；
- 体验版会拒绝 `POST /api/llm/config`，避免有人把 Key 写进共享实例。

如果你确实想给所有访客提供一个公共 Key，可以在 Space 的 **Settings → Variables and secrets** 里添加 secret `DIARAG_LLM_API_KEY`。但这意味着任何人都能消耗你的额度，**不推荐**。

## 免费层的限制

`deploy/huggingface/app.py` 默认开启 `DIARAG_DEMO_MODE=1`，所以公网实例会：

- 服务器不保存任何模型配置；访客的 Key 只存在各自浏览器；
- 每 IP 每小时最多 20 次问答、3 次导入；
- 全局每天最多 300 次问答；
- 同一时间只允许一个导入任务；
- 页面顶部显示“公共体验版”提示。

| 限制 | 影响 | 处理 |
|---|---|---|
| 48 小时无请求休眠 | 下次打开冷启动几十秒 | 正常现象；付费可保持常驻 |
| 临时磁盘 | 重启/重建丢数据 | 演示可接受；需要持久化可买 Space 持久存储（付费） |
| 默认 hash 嵌入 | 只能做近似词面匹配 | 见下方“想要更好的语义检索” |
| 单实例 | 不能跑多 worker | 演示够用；SQLite 也建议单 worker |
| 公共无鉴权 | 任何人可访问 API | 不要放真实数据；体验者用自己的 Key |

> 这些限流是进程内计数，重启会清零；它们只防基本滥用，不是完整的安全方案。

### 想要更好的语义检索

免费 Space 有 16 GB 内存，可以直接跑 fastembed，效果远好于 hash。

1. 在 `deploy/huggingface/requirements.txt` 末尾加一行：

```text
fastembed>=0.4
```

2. 把 `deploy/huggingface/app.py` 里的嵌入配置改成：

```python
os.environ.setdefault("DIARAG_EMBED_PROVIDER", "fastembed")
os.environ.setdefault("DIARAG_EMBED_MODEL", "BAAI/bge-small-zh-v1.5")
```

3. 重新生成并推送。首次启动会下载模型，冷启动会慢一些；临时磁盘下每次重启都要重新下载。

### 如果用付费的 Docker SDK

如果你有付费计划，也可以继续用仓库里的 Docker 方案：

```bash
python scripts/build_hf_space.py --repo <你的用户名>/<space名> --sdk docker
```

然后创建 Space 时 **SDK 选 Docker**。镜像定义在 `deploy/huggingface/Dockerfile`，端口、体验版默认值和 `/data` 权限都已经配好。

## 备选：Render

仓库里保留了 `render.yaml` 和通用的根目录 `Dockerfile`。Render 免费 Web Service 通常也不需要银行卡，但注册时可能触发风控验证，以控制台为准。

1. 用 GitHub 登录 [render.com](https://render.com)。
2. **New → Blueprint**，选择仓库，Render 会读取 `render.yaml` 创建 `diarag-demo`。
3. 不需要填任何 Key，直接 **Apply / Deploy**。

限制与 Spaces 类似：15 分钟无请求休眠、临时磁盘、512 MB 内存（所以 `render.yaml` 默认用 hash 嵌入）。

## 其他可选平台

- **Fly.io / Railway / Koyeb**：支持 Docker 和持久卷，配置比 Spaces 多一点，通常需要绑卡。
- **VPS + Docker + Caddy**：最可控，适合长期运行和自定义域名；需要自己维护系统、证书和防火墙。
- **Cloudflare Tunnel / ngrok**：在自己电脑上跑 `diarag serve`，临时映射一个公网地址；零成本、不用注册绑卡，但电脑要一直开着，地址可能变化。

## 关于“每天凌晨自动清空”

当前这版**还没有**每日重置逻辑。Hugging Face Spaces 免费实例的行为是：

- 重启 / 重新构建 → 数据丢失；
- 一直不休眠 → 数据会保留。

如果要做“每天 00:00（Asia/Shanghai）自动清空并重新灌示例”，需要再加一个 demo 模式：

- 启动时/请求时检查日期，跨天则重置；
- 或外部 cron 调 `POST /api/demo/reset`；
- 重置后重新 seed + `cache build`。

这部分可以等公网地址跑通后再加，不影响现在部署。

## 安全提醒

- 公网 demo 没有登录和权限控制，**不要上传真实聊天记录、密钥或个人信息**。
- 服务器不需要 Key；访客用自己的 Key，且只保存在各自浏览器里。提醒访客不要在公共电脑上保存。
- 如果 key 曾经出现在仓库、日志或截图里，立即吊销并重新生成。
- 公开 Space 的 URL 任何人拿到都能调用 `/api/import`、`/api/chat`；限流只是基本防护。
