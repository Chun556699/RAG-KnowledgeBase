# 部署指南

本文档介绍在**本地开发环境**与**云服务器**上部署 AI 知识库平台与 MACC 工业多智能体 Demo 的方法。

---

## 1. 环境要求

| 场景 | 依赖 |
| --- | --- |
| Docker 部署（推荐） | Docker 20.10+ 与 Docker Compose v2 |
| 本地开发 | Python 3.10+、Node.js 22.12+ |

---

## 2. Docker 一键部署（推荐）

### 2.1 启动

在项目根目录执行：

```bash
docker compose up -d --build
```

Compose 会构建并启动三个服务：

- **backend**（`aikb-backend`）：FastAPI，暴露 `8000` 端口，数据持久化到命名卷 `backend_data`（挂载到容器 `/app/data`）。镜像默认包含 Chroma/Milvus Lite 可选依赖。
- **frontend**（`aikb-frontend`）：原 React RAG 工作台，Nginx 托管静态资源并将 `/api` 反向代理到 backend，暴露 `80` 端口。
- **macc-uniapp**（`macc-industrial-uniapp`）：MACC 工业多智能体 UniApp/Vue H5 演示端，暴露 `8080` 端口。前端在 backend 健康后才启动（`depends_on: condition: service_healthy`）。

### 2.2 访问

- MACC 工业智能体 Demo：<http://localhost:8080>
- 原 RAG React 前端：<http://localhost>
- 后端 API 文档：<http://localhost:8000/docs>

### 2.3 常用命令

```bash
docker compose ps              # 查看状态
docker compose logs -f backend # 查看后端日志
docker compose down            # 停止并移除容器（数据卷保留）
docker compose down -v         # 连同数据卷一并删除（清空数据）
```

### 2.4 配置模型密钥

方式一：直接编辑 `docker-compose.yml` 中 `backend.environment`，取消注释并填入密钥：

```yaml
environment:
  DEFAULT_LLM_PROVIDER: deepseek
  DEEPSEEK_API_KEY: sk-xxxxxxxx
  # 或小米 MiMo
  # MIMO_API_KEY: xxxxxxxx
```

方式二：在项目根目录创建 `.env` 文件（Compose 会自动读取 `${VAR}` 引用）：

```ini
DEFAULT_LLM_PROVIDER=deepseek
DEEPSEEK_API_KEY=sk-xxxxxxxx
```

修改后重建后端：`docker compose up -d --build backend`。

---

## 3. 本地开发部署

### 3.1 后端

```bash
cd backend
python -m venv .venv
.venv\Scripts\Activate.ps1        # Windows PowerShell
# source .venv/bin/activate       # macOS / Linux

pip install -r requirements.txt
copy .env.example .env            # Windows；macOS/Linux 用 cp
uvicorn app.main:app --reload --port 8000
```

数据默认写入 `backend/data/`（本地向量库 vectorstore.json、SQLite、上传文件）。首次启动会自动创建目录。

### 3.2 MACC UniApp/Vue 前端（岗位 Demo）

```bash
cd frontend-uniapp
npm ci
npm run dev:h5     # 开发服务器 http://localhost:5173/#/
```

开发模式默认请求 `http://localhost:8000`；生产构建在非 Vite 端口访问时默认走同源 `/api`，可由 `VITE_API_BASE` 覆盖。

### 3.3 原 React 前端（可选）

```bash
cd frontend
npm ci
npm run dev        # 开发服务器 http://localhost:5173
```

Vite 通过 `vite.config.ts` 中的代理把 `/api` 转发到 `http://localhost:8000`。若后端不在默认地址，可设置环境变量 `VITE_API_TARGET`。

### 3.4 前端生产构建

```bash
cd frontend-uniapp
npm run type-check
npm run build:h5   # MACC Demo，产物输出到 dist/build/h5

cd ../frontend
npm run build      # 原 React 工作台，产物输出到 dist/
npm run preview    # 本地预览生产包
```

---

## 4. 云服务器部署

以一台安装了 Docker 的 Linux 云主机为例：

```bash
# 1. 拉取代码
git clone <your-repo-url> && cd RAG-KnowledgeBase

# 2.（可选）配置模型密钥（对话/Agent 所需；嵌入与检索离线可用）
echo "DEFAULT_LLM_PROVIDER=deepseek" >> .env
echo "DEEPSEEK_API_KEY=sk-xxxxxxxx" >> .env

# 3. 启动
docker compose up -d --build

# 4. 开放安全组/防火墙端口 8080（MACC Demo）、80（原前端）和 8000（如需直接访问 API 文档）
```

### 4.1 建议的生产加固

- **HTTPS**：在 `frontend` 容器前再挂一层反向代理（如 Caddy / Traefik / 云厂商 LB）终止 TLS，或在 `nginx.conf` 中配置证书。
- **CORS**：生产下前端与 API 同源（都经 Nginx），默认无需放宽；`APP_ENV=production` 会自动关闭局域网私有 Origin regex，只信任显式设置的 `CORS_ORIGINS`。
- **数据备份**：定期备份 `backend_data` 卷（含向量库与记忆库）。
- **资源限制**：在 compose 中为服务添加 `deploy.resources.limits` 约束内存/CPU。
- **仅内网暴露 API**：如不需外部直连后端，可移除 `backend` 的 `ports` 映射，仅通过前端 Nginx 访问。

---

## 5. 关键环境变量

完整清单见 `backend/.env.example`，常用项：

| 变量 | 默认 | 说明 |
| --- | --- | --- |
| `DEFAULT_LLM_PROVIDER` | `deepseek` | 默认 LLM 提供商：deepseek/mimo |
| `EMBEDDING_PROVIDER` | `mock` | 嵌入提供商：固定 mock（离线） |
| `DEEPSEEK_API_KEY` | 空 | DeepSeek 密钥 |
| `MIMO_API_KEY` | 空 | 小米 MiMo 密钥 |
| `VECTOR_STORE_PATH` | `./data/vectorstore.json` | 本地向量库持久化文件 |
| `MEMORY_DB_PATH` | `./data/memory.db` | 记忆库路径 |
| `UPLOAD_DIR` | `./data/uploads` | 上传文件目录（含文档元数据） |
| `CHUNK_SIZE` / `CHUNK_OVERLAP` | `500` / `50` | 分块参数 |
| `RETRIEVAL_TOP_K` | `4` | 默认检索片段数 |
| `MEMORY_TTL_DAYS` | `30` | 长期记忆默认存活天数 |
| `CORS_ORIGINS` | `http://localhost:5173,http://localhost:5174,http://localhost:3000` | 允许跨域来源（逗号分隔） |
| `INDUSTRIAL_VECTOR_BACKEND` | `auto` | 工业知识向量后端：auto/numpy/chroma/milvus |
| `INDUSTRIAL_DB_PATH` | `./data/industrial.db` | 工业设备/工单/场景/运行记录 SQLite 路径 |
| `INDUSTRIAL_CHROMA_PATH` | `./data/chroma` | Chroma 持久化目录 |
| `INDUSTRIAL_MILVUS_URI` | `./data/milvus_lite.db` | Milvus Lite 文件或生产 Milvus URI |
| `MQTT_ENABLED` | `false` | 是否连接真实 MQTT broker；false 使用内置模拟总线 |
| `MQTT_HOST` / `MQTT_PORT` | `localhost` / `1883` | MQTT broker 地址 |
| `INDUSTRIAL_HTTP_ALLOW_PRIVATE_CALLBACKS` | `false` | 是否允许真实 HTTP 回调访问环回/内网地址；默认 false 以降低 SSRF 风险 |

---

## 6. 故障排查

| 现象 | 排查 |
| --- | --- |
| 前端显示「服务离线」 | 后端未启动或健康检查失败；`docker compose logs -f backend` |
| 流式对话无增量输出 | 反向代理未关闭缓冲；确认 `nginx.conf` 的 `proxy_buffering off` |
| 上传报「不支持的文件格式」 | 仅支持 .pdf/.docx/.txt/.md/.markdown |
| 对话报密钥错误或不可用 | 检查 `.env` 中 `DEEPSEEK_API_KEY` / `MIMO_API_KEY` 是否填写并已重启后端 |
| `vector-status` 显示 numpy | 可选依赖未安装；执行 `pip install -r backend/requirements-vector.txt` 或使用 Docker 镜像 |
| Windows 安装 milvus-lite 失败 | Windows 原生支持有限；建议使用 Docker，或仅使用 numpy/Chroma |
