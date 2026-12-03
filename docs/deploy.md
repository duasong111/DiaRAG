# 部署到公网

这份文档说明如何把 DiaRAG 部署成一个可以分享的演示地址。

## 先排除两个选项

| 平台 | 能不能跑 DiaRAG | 原因 |
|---|---|---|
| GitHub Pages | 不能 | 只能托管静态文件，没有 Python 后端、没有 SQLite、不能执行导入/问答 |
| Vercel | 不建议 | 有 Python Serverless，但文件系统只读/临时，SQLite 无法可靠持久化，后台导入线程和嵌入模型也不适合 Serverless |

GitHub Pages 可以作为“落地页”，放一个按钮跳到真正的 demo；真正运行 DiaRAG 需要能跑长期进程的容器/服务器。

## 推荐：Render 免费 Web Service

Render 免费层提供：

- 公网域名 `https://<service>.onrender.com`
- 从 GitHub 仓库自动构建 Docker
- 免费实例（会休眠，冷启动几十秒）
- 临时文件系统：**重启/重新部署后数据会丢**，对演示来说反而省事

### 1. 推到 GitHub

```bash
git add .
git commit -m "chore: add docker deployment"
git push
```

确认仓库根目录有：

```text
Dockerfile
docker-entrypoint.sh
render.yaml
pyproject.toml
src/
index/
scripts/
```

### 2. 在 Render 创建 Blueprint

1. 登录 [render.com](https://render.com)，用 GitHub 账号登录。
2. 点 **New → Blueprint**。
3. 选择你的 DiaRAG 仓库。
4. Render 会读取 `render.yaml`，创建一个 `diarag-demo` Web Service。
5. **不需要填任何 API Key**：体验者自己在页面的「模型设置」里填自己的 Key。
6. 点 **Apply / Deploy**。

第一次构建大约 3–8 分钟。构建完成后打开：

```text
https://diarag-demo.onrender.com
```

> 实际域名可能带随机后缀，以 Render 控制台显示的为准。

> **不需要服务器端 Key。** 示例数据里的问题（例如「FastAPI 怎么部署？」）会命中答案缓存，不调用 LLM；访客想体验 AI 回答时，点「模型设置」填自己的 Key 即可，Key 只存在访客浏览器里，不会写入服务器。

### 3. 首次启动会自动灌示例数据

`docker-entrypoint.sh` 会检查 `/data/diarag.db`：

- 不存在 → 生成 `scripts/make_sample_export.py` 的示例 zip，执行 `diarag import`；
- 已存在 → 直接启动。

免费实例重启后 `/data` 被清空，下次启动会重新灌示例数据，所以演示站不会长期空库。

### 4. 把链接放到 GitHub

部署成功后：

1. 打开 GitHub 仓库 → **Settings → General → Website**，填 demo URL。
2. 在 `README.md` 顶部加徽章：

```markdown
[![Live Demo](https://img.shields.io/badge/Live%20Demo-在线体验-brightgreen)](https://diarag-demo.onrender.com)
```

3. 在 README 加一段说明：

```markdown
## 在线体验

https://diarag-demo.onrender.com

- 公共演示库，所有人共享
- 免费实例重启后会重置数据
- 请勿上传隐私数据、真实聊天记录或密钥
```

## 免费层的限制

`render.yaml` 默认开启 `DIARAG_DEMO_MODE=1`，所以公网实例会：

- 服务器不保存任何模型配置；访客的 Key 只存在各自浏览器的 `localStorage`，每次请求临时传给服务端；
- 访客可以「测试连接」和保存到本机浏览器，但不会写入服务器；
- 每 IP 每小时最多 20 次问答、3 次导入；
- 全局每天最多 300 次问答；
- 同一时间只允许一个导入任务；
- 页面顶部显示“公共体验版”提示。

| 限制 | 影响 | 处理 |
|---|---|---|
| 15 分钟无请求休眠 | 下次打开冷启动几十秒 | 正常现象；可升级 paid 保持常驻 |
| 临时磁盘 | 重启/重新部署丢数据 | 演示可接受；要持久化需挂 Render Disk（付费） |
| 512 MB 内存 | fastembed 可能 OOM | `render.yaml` 默认用 `hash` 嵌入 |
| 单实例 | 不能跑多 worker | 演示够用；SQLite 也建议单 worker |
| 公共无鉴权 | 任何人可访问 API | 不要放真实数据；体验者用自己的 Key，服务器不保存 |

> 这些限流是进程内计数，重启会清零；它们只防基本滥用，不是完整的安全方案。

### 想要更好的语义检索

免费层用 `hash` 嵌入，只能做近似词面匹配。升级到 2 GB 内存后，把 `render.yaml` 改成：

```yaml
- key: DIARAG_EMBED_PROVIDER
  value: fastembed
- key: DIARAG_EMBED_MODEL
  value: BAAI/bge-small-zh-v1.5
```

首次启动会下载模型到 `/data/models`；临时磁盘下每次重启都要重新下载，建议同时挂持久磁盘。

## 其他可选平台

- **Hugging Face Spaces（Docker）**：免费 CPU/内存更充裕，适合 fastembed；公开 URL 形如 `https://<user>-<space>.hf.space`。需要创建 Space 并推送到 HF 仓库。
- **Fly.io / Railway / Koyeb**：支持 Docker 和持久卷，配置比 Render 多一点，通常需要绑卡。
- **VPS + Docker + Caddy**：最可控，适合长期运行和自定义域名；需要自己维护系统、证书和防火墙。

## 关于“每天凌晨自动清空”

当前这版**还没有**每日重置逻辑。Render 免费实例的行为是：

- 重启 / 重新部署 → 数据丢失；
- 一直不休眠 → 数据会保留。

如果要做“每天 00:00（Asia/Shanghai）自动清空并重新灌示例”，需要再加一个 demo 模式：

- 启动时/请求时检查日期，跨天则重置；
- 或外部 cron 调 `POST /api/demo/reset`；
- 重置后重新 seed + `cache build`。

这部分可以等公网地址跑通后再加，不影响现在部署。

## 安全提醒

- 公网 demo 没有登录和权限控制，**不要上传真实聊天记录、密钥或个人信息**。
- 服务器不需要 Key；访客用自己的 Key，且只保存在各自浏览器里。提醒访客不要在公共电脑上保存。
- 如果你自己给实例配了服务器端 Key，记得在厂商控制台设置预算/告警，并注意 `/api/chat` 是公开可调的。
- 如果 key 曾经出现在仓库、日志或截图里，立即吊销并重新生成。
- 免费实例的 URL 是公开的，任何人拿到都能调用 `/api/import`、`/api/chat`；上线前最好先加限流，或者暂时关闭上传。
