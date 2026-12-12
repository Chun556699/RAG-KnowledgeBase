# MACC 工业多智能体平台 · AI Knowledge Base Platform

<p><b>简体中文</b>　｜　<a href="#english-introduction">English</a></p>

> **一句话**：这是一个面向「全栈应用工程师（AI 智能体应用开发方向）」岗位打造的**可运行全栈作品集**。项目在原有 RAG 知识库平台基础上扩展为 **MACC 工业多智能体平台**，覆盖 **UniApp/Vue 多端页面、工业数据大屏、管理后台、FastAPI CRUD、LangGraph Agent 编排、Chroma/Milvus 向量知识库、RAG/Prompt 调试、MQTT/REST 数据总线、工单闭环与 Docker 部署**。

它不是静态截图 Demo：页面操作会真实调用 API、写入 SQLite、更新向量索引、执行 LangGraph、生成工单与运行轨迹。默认零密钥、零外部服务即可离线运行；填入模型密钥或安装可选依赖后可切换真实 LLM、Chroma/Milvus 和 MQTT Broker。

---

## 界面预览

### 工业数据管控大屏

![MACC 工业数据大屏](./docs/assets/macc-dashboard.jpg)

### MACC / LangGraph 智能体编排

![MACC Agent 编排](./docs/assets/macc-agent-topology.jpg)

### RAG 知识库与 Prompt 调试台

![RAG Prompt 调试台](./docs/assets/macc-rag-debugger.jpg)

### 管理后台与移动巡检

| 工业资源管理后台 | UniApp 移动巡检 |
| --- | --- |
| ![管理后台](./docs/assets/macc-admin-crud.jpg) | ![移动巡检](./docs/assets/macc-mobile-field.jpg) |

更多截图、API 示例、验证命令与面试讲解路线见：[`docs/macc-industrial-demo.md`](./docs/macc-industrial-demo.md)。

---

## 岗位技术栈覆盖

| 岗位能力 | 项目实现 |
| --- | --- |
| UniApp / Vue 数据大屏、后台、多端页面 | Vue3 + uni-app + TypeScript，包含大屏、后台、Agent 编排、RAG 调试、移动巡检 5 个页面 |
| 多终端适配与效果调优 | Wot Design Uni、uCharts、shadcn 风格浅色工业视觉体系（shadcn-uniapp 主题变量 + Wot UI 适配）；开发模式支持局域网 IP 联调，小程序/App 同源编译 |
| MACC/Agent 场景编排 | 场景、节点、边、条件分支、Prompt、阈值、MQTT Topic、REST 回调均可持久化配置 |
| LangChain / LangGraph 原理 | 使用真实 LangGraph `StateGraph` 编译执行，保留节点输入/输出/分支/耗时 trace |
| Milvus / Chroma 向量知识库 | `VectorStoreRouter` 统一适配 numpy / Chroma / Milvus Lite，可用性检测、自动降级与跨后端按需同步 |
| RAG 检索与 Prompt 调试 | 返回答案、命中片段、相似度、向量后端、fallback 标记与最终注入 Prompt |
| Python 后端 CRUD / API 集成 | FastAPI + Pydantic + SQLite Repository，覆盖设备/遥测/工单/知识/场景/运行记录 |
| MQTT / HTTP 通信 | `aiomqtt` 真实 broker 桥接 + 内置模拟总线；REST 报数统一进入数据总线 |
| 独立开发、测试、部署 | 90 个离线 pytest、Vue 类型检查、H5 构建、Docker Compose、一键启动脚本 |
| 工业数字化系统思维 | 设备接入 → 数据总线 → 知识/RAG → Agent 决策 → 工单 → 现场闭环 → 大屏态势 |

## UI 组件体系说明

官方 shadcn/ui 主要面向 React/Radix；本项目主演示端是 Vue3 + uni-app，因此采用 **shadcn-uniapp 生成的 shadcn 语义主题变量 + Wot UI 2.x 组件适配**，保留 shadcn 的浅色、低阴影、细边框、清晰层级和紧凑密度，而不是直接复制深蓝 AI 风。原 React RAG 工作台也同步替换为同一套锌灰 + 祖母绿的克制配色。

---

## 系统架构

```mermaid
flowchart LR
    subgraph Clients["多端前端"]
        H5["Vue3 + uni-app H5<br/>大屏 / 后台 / Agent / RAG"]
        Mobile["uni-app 移动巡检"]
        React["原 React RAG 工作台"]
    end

    subgraph Backend["FastAPI 后端"]
        API["工业 REST API<br/>设备 / 工单 / 知识 / 场景 CRUD"]
        RAGAPI["RAG + Prompt 调试"]
        MACC["MACC 场景服务"]
        INGEST["REST 报数入口"]
    end

    subgraph Core["运行时核心"]
        LG["LangGraph StateGraph<br/>状态 / 节点 / 边 / 条件路由"]
        VS["VectorStoreRouter<br/>numpy / Chroma / Milvus"]
        BUS["MQTT / 模拟数据总线"]
    end

    subgraph Infra["持久化与外部系统"]
        DB[("SQLite")]
        CH[("Chroma 可选")]
        MI[("Milvus Lite / Server 可选")]
        MQ[["MQTT Broker 可选"]]
        MES[["MES / SCADA / ERP"]]
    end

    H5 --> API
    Mobile --> API
    React --> RAGAPI
    API --> DB
    MACC --> LG
    RAGAPI --> VS
    LG --> VS
    LG --> BUS
    INGEST --> BUS
    BUS --> MQ
    VS --> CH
    VS --> MI
    MES --> INGEST
```

原平台的四层后端、RAG 混合检索、ReAct Agent、知识图谱、记忆与质量评估能力仍然保留；更详细说明见 [`docs/system-overview.md`](./docs/system-overview.md)。

---

## 快速开始

### 方式一：Windows 一键脚本

前置：Python 3.10+、Node.js 22.12+。

```bat
git clone https://github.com/Chun556699/RAG-KnowledgeBase.git
cd RAG-KnowledgeBase
scripts\start-demo.bat
```

访问：

- MACC 工业智能体 Demo：<http://localhost:5173/#/>
- 后端 Swagger API：<http://localhost:8000/docs>

### 方式二：macOS / Linux 一键脚本

```bash
git clone https://github.com/Chun556699/RAG-KnowledgeBase.git
cd RAG-KnowledgeBase
./scripts/start-demo.sh
```

### 方式三：Docker Compose

```bash
docker compose up -d --build
```

访问：

- MACC 工业 Demo：<http://localhost:8080>
- 原 RAG React 前端：<http://localhost>
- 后端 Swagger：<http://localhost:8000/docs>

### 手动开发模式

```bash
# 终端 1：后端
cd backend
python -m venv .venv
source .venv/bin/activate       # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env            # Windows: copy .env.example .env
uvicorn app.main:app --reload --port 8000

# 终端 2：UniApp/Vue 工业 Demo
cd frontend-uniapp
npm ci
npm run dev:h5
```

---

## 可选真实依赖

### 真实模型密钥

编辑 `backend/.env`：

```ini
DEFAULT_LLM_PROVIDER=deepseek
DEEPSEEK_API_KEY=sk-xxxxxxxx
EMBEDDING_PROVIDER=openai
EMBEDDING_BASE_URL=https://api.siliconflow.cn/v1
EMBEDDING_API_KEY=sk-xxxxxxxx
EMBEDDING_MODEL=BAAI/bge-m3
```

不要把密钥提交到 Git。

### Chroma / Milvus Lite

```bash
cd backend
pip install -r requirements-vector.txt
```

配置：

```ini
INDUSTRIAL_VECTOR_BACKEND=auto     # auto / numpy / chroma / milvus
INDUSTRIAL_CHROMA_PATH=./data/chroma
INDUSTRIAL_MILVUS_URI=./data/milvus_lite.db
```

生产 Milvus Server：

```ini
INDUSTRIAL_VECTOR_BACKEND=milvus
INDUSTRIAL_MILVUS_URI=http://localhost:19530
```

### 真实 MQTT Broker

```ini
MQTT_ENABLED=true
MQTT_HOST=localhost
MQTT_PORT=1883
MQTT_TOPIC_PREFIX=factory
```

broker 不可用时服务不会阻塞，会继续使用本地模拟总线并在 `/api/industrial/mqtt/status` 中暴露状态。

---

## 测试与构建验证

```bash
cd backend
source .venv/bin/activate
pytest -q

cd ../frontend-uniapp
npm run type-check
npm run build:h5
```

当前交付基线：

- 后端：**90 passed**
- 前端类型检查：**通过**
- H5 生产构建：**通过**
- 微信小程序生产构建：**通过**
- Docker Compose 配置与双镜像构建：**通过**
- 容器运行时冒烟：健康检查、工业 overview、Chroma 向量状态与 Nginx `/api` 反代可用
- 浏览器验证：大屏、后台 CRUD、Agent 执行、RAG 检索注入、移动巡检闭环可用

---

## 项目结构

```text
RAG-KnowledgeBase/
├── backend/                         # FastAPI 后端
│   ├── app/
│   │   ├── api/industrial.py        # 工业 MACC API
│   │   ├── industrial/              # 工业演示域
│   │   │   ├── workflow.py          # LangGraph 编排执行引擎
│   │   │   ├── vector.py            # numpy / Chroma / Milvus 适配层
│   │   │   ├── mqtt_bus.py          # MQTT / 模拟数据总线
│   │   │   ├── service.py           # 种子数据、聚合、RAG、场景运行
│   │   │   └── store.py             # SQLite Repository
│   │   ├── core/                    # 原 RAG / Agent / Memory / Graph 核心
│   │   └── services/                # 依赖容器与服务编排
│   ├── tests/                       # pytest，全离线
│   ├── requirements.txt
│   ├── requirements-vector.txt      # 可选 Chroma / Milvus Lite
│   └── Dockerfile
├── frontend-uniapp/                 # Vue3 + uni-app 工业多端 Demo
│   ├── src/pages/dashboard/         # 数据大屏
│   ├── src/pages/admin/             # 管理后台
│   ├── src/pages/agent/             # Agent 编排
│   ├── src/pages/knowledge/         # RAG/Prompt 调试
│   ├── src/pages/mobile/            # 移动巡检
│   ├── Dockerfile
│   └── nginx.conf
├── frontend/                        # 原 React RAG 工作台
├── docs/
│   ├── macc-industrial-demo.md      # MACC Demo 完整指南
│   ├── architecture.md
│   ├── api.md
│   └── deployment.md
├── scripts/
│   ├── start-demo.bat               # Windows 一键启动
│   └── start-demo.sh                # macOS/Linux 一键启动
└── docker-compose.yml
```

---

## 原 RAG 平台能力

本项目仍保留原有生产级 RAG 知识库能力：

- 多格式文档上传、解析、分块、向量化与删除
- 向量稠密检索 + BM25 稀疏检索 + RRF 融合
- 两阶段重排与 CRAG 纠正性检索
- DeepSeek / 小米 MiMo OpenAI 兼容模型接入
- ReAct Agent 工具调用、规划、执行、反思
- 多轮上下文记忆、长期记忆与 TTL 清理
- 知识图谱抽取与 GraphRAG 图增强检索
- RAGAS 风格质量评估与 Web 端密钥脱敏配置

相关文档：

- [架构设计](./docs/architecture.md)
- [API 文档](./docs/api.md)
- [部署指南](./docs/deployment.md)
- [系统深剖](./docs/system-overview.md)

---

## English Introduction

A runnable full-stack portfolio project for an **AI Agent Application Engineer** role. It extends an existing production-style RAG knowledge base into an **industrial MACC multi-agent platform** with:

- Vue3 + uni-app multi-terminal pages: data-control dashboard, admin console, Agent orchestration, RAG debugger and mobile inspection
- FastAPI + SQLite CRUD for devices, telemetry, work orders, knowledge docs, scenarios and runs
- Real LangGraph `StateGraph` orchestration with database-configured nodes, edges, conditional routing and node-level traces
- Unified vector adapter for numpy, Chroma and Milvus Lite / Milvus Server
- RAG retrieval and prompt-injection debugging with hits, scores, backend fallback and final prompt visibility
- MQTT / simulated industrial data bus plus standard REST ingestion
- Offline deterministic mock mode, optional real LLM keys, Docker Compose and one-command startup scripts

See [`docs/macc-industrial-demo.md`](./docs/macc-industrial-demo.md) for screenshots, API examples and verification commands.

---

## License

本项目基于 [MIT License](./LICENSE) 开源，可自由使用、修改与商用，保留版权声明即可。
