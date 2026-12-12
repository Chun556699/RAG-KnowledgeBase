# MACC 工业多智能体平台 Demo 指南

> 面向「全栈应用工程师（AI 智能体应用开发方向）」岗位构建的可运行作品集：在既有 RAG 知识库工程之上，扩展出工业数据大屏、资源管理后台、MACC/Agent 场景编排、向量知识库/Prompt 调试台、UniApp 移动巡检端与 MQTT/REST 数据总线。

## 1. 岗位技术栈映射

| 岗位要求 | 本 Demo 的可验证实现 | 入口 / 证据 |
| --- | --- | --- |
| UniApp + Vue 数据大屏、管理后台、多端页面 | Vue3 + uni-app + TypeScript；数据大屏、管理后台、Agent 编排、RAG 调试、移动巡检 5 个页面；Wot Design Uni + uCharts | `frontend-uniapp/`；`/#/` |
| 多终端适配与效果调优 | 同一套 uni-app 页面可编译 H5/小程序/App；响应式网格、移动端窄栏布局、shadcn 风格浅色工业视觉体系（shadcn-uniapp + Wot UI 适配）；开发模式支持局域网 IP 联调 | `src/styles/industrial.css` |
| MACC/Agent 场景编排与业务配置 | 场景、节点、边、条件分支、动作参数持久化在 SQLite；前端 JSON 编辑器可保存/复制/启停场景 | `GET/PUT /api/industrial/scenarios` |
| LangChain/LangGraph 原理 | 真实使用 LangGraph `StateGraph` 编译数据库编排；展示状态、节点、边、条件路由、执行 trace、逐节点耗时 | `backend/app/industrial/workflow.py` |
| Milvus/Chroma 向量知识库 | 统一 `VectorStoreRouter` 适配 numpy/Chroma/Milvus Lite；未安装可选依赖自动降级，切换后端时按需同步索引 | `GET /api/industrial/vector-status` |
| RAG 检索与 Prompt 调试 | 查询响应返回命中片段、相似度、后端、fallback 标记与最终注入 Prompt；前端可修改 top_k/backend/template | `POST /api/industrial/rag/query` |
| Python 后端 CRUD 与 API 集成 | FastAPI + Pydantic + SQLite Repository；设备、遥测、工单、知识、场景、运行记录完整 CRUD | `backend/app/api/industrial.py` |
| 标准 REST 接口与数据上报 | 第三方系统统一报数入口，把 MES/SCADA/ERP 数据写入总线并转换为遥测点 | `POST /api/industrial/integrations/http-report` |
| MQTT/HTTP 通信 | `aiomqtt` 真实 broker 桥接 + 离线模拟总线；支持发布、订阅、遥测入库、事件审计 | `GET/POST /api/industrial/mqtt/*` |
| 独立开发、测试、部署、上线验证 | 91 个离线 pytest、Vue 类型检查、H5 生产构建、Docker Compose、一键启动脚本、截图文档 | 本文第 6/7 节 |
| 工业数字化系统思维 | 设备接入 → 数据总线 → 规则/知识/RAG → Agent 决策 → 工单 → 现场闭环 → 大屏态势 | 页面与种子数据全流程 |

## 2. 系统架构

```mermaid
flowchart LR
    subgraph Clients["多端前端"]
        H5["Vue3 + uni-app H5<br/>数据大屏 / 后台 / Agent / RAG"]
        Mobile["uni-app 移动巡检<br/>H5 / 小程序 / App 同源"]
    end

    subgraph API["FastAPI 后端"]
        REST["工业 REST API<br/>设备 / 工单 / 知识 / 场景 CRUD"]
        INGEST["标准 REST 报数入口"]
        MACC["MACC 场景服务"]
        RAGAPI["RAG / Prompt 调试 API"]
    end

    subgraph Runtime["运行时核心"]
        LG["LangGraph StateGraph<br/>状态 / 节点 / 边 / 条件路由"]
        VR["VectorStoreRouter<br/>numpy / Chroma / Milvus Lite"]
        BUS["MQTT / 模拟数据总线<br/>publish / subscribe / audit"]
    end

    subgraph Data["持久化与外部系统"]
        SQLite[("SQLite<br/>设备/工单/知识/场景/运行记录")]
        Chroma[("Chroma 可选")]
        Milvus[("Milvus Lite / Server 可选")]
        Broker[["MQTT Broker 可选"]]
        MES[["MES / SCADA / ERP"]]
    end

    H5 --> REST
    Mobile --> REST
    REST --> SQLite
    INGEST --> BUS
    BUS --> SQLite
    BUS --> Broker
    MACC --> LG
    LG --> VR
    LG --> BUS
    LG --> SQLite
    RAGAPI --> VR
    VR --> Chroma
    VR --> Milvus
    MES --> INGEST
```

关键工程取舍：

1. **不是静态展示页**：所有按钮背后都有真实 API、SQLite 持久化和可重复执行的业务链路。
2. **离线可跑**：无 API Key、无 MQTT broker、无 Chroma/Milvus 依赖时，仍可使用内置 mock LLM/embedder、模拟总线和 numpy 向量后端完成演示。
3. **可平滑升级**：填入 DeepSeek/MiMo 密钥可启用真实模型；安装可选依赖可切换 Chroma/Milvus；配置 broker 可连接真实 MQTT。
4. **编排与执行分离**：业务人员在数据库/前端配置节点和边，执行层将其编译为真实 LangGraph，而不是写死 if/else 流程。
5. **UI 工程化适配**：官方 shadcn/ui 以 React/Radix 为主，主演示端使用 shadcn-uniapp 主题 token 与 Wot UI 2.x 组件落地同一视觉语言；移动端导航、图表密度和中文字体栈均按真实设备约束调优。

## 3. 页面预览

### 3.1 工业数据管控大屏

![MACC 工业数据大屏](./assets/macc-dashboard.jpg)

覆盖设备 KPI、温度/能耗趋势、产线健康度、MQTT/向量库状态、实时事件流、工单闭环和岗位能力证明。

### 3.2 MACC/Agent 场景编排

![MACC Agent 编排](./assets/macc-agent-topology.jpg)

场景库、业务输入、节点拓扑、条件路由、业务配置编辑器集中在一页。默认内置「设备异常诊断与工单闭环」「夜班能耗优化建议」「REST 报数质量巡检」三个场景。

### 3.3 LangGraph 节点级执行轨迹

![LangGraph 节点轨迹](./assets/macc-agent-trace.jpg)

每次运行保存节点输入快照、输出、状态、耗时、条件分支和最终工单/MQTT/REST 闭环结果，便于面试时讲解可观测性设计。

### 3.4 RAG 知识库与 Prompt 调试台

![RAG Prompt 调试台](./assets/macc-rag-debugger.jpg)

支持知识 CRUD、重建索引、后端切换、top_k 调整、Prompt 模板编辑，并直接展示命中片段、相似度和最终注入 Prompt。

### 3.5 工业资源管理后台

![工业资源管理后台](./assets/macc-admin-crud.jpg)

覆盖设备台账 CRUD、状态维护、工单状态流转和 REST 数据上报联调。

### 3.6 移动巡检端

![移动巡检端](./assets/macc-mobile-field.jpg)

模拟现场人员扫码/选择设备、上报异常、自动触发 Agent 诊断、现场确认工单完成。

## 4. 快速启动

### 4.1 Windows 一键脚本（推荐面试演示）

前置要求：Python 3.10+、Node.js 22.12+。

```bat
git clone https://github.com/Chun556699/RAG-KnowledgeBase.git
cd RAG-KnowledgeBase
scripts\start-demo.bat
```

启动后访问：

- MACC Demo：<http://localhost:5173/#/>
- Swagger API：<http://localhost:8000/docs>
- 健康检查：<http://localhost:8000/api/health>

### 4.2 macOS / Linux 一键脚本

```bash
git clone https://github.com/Chun556699/RAG-KnowledgeBase.git
cd RAG-KnowledgeBase
./scripts/start-demo.sh
```

### 4.3 小程序 / 局域网多端联调

H5 开发模式会按当前访问主机推导后端地址，后端在 `APP_ENV=development` 时放行本机与私有网段 CORS，因此手机/平板可直接访问 `http://电脑局域网IP:5173/#/` 联调；生产模式只信任显式配置的 `CORS_ORIGINS`。微信小程序等无 `window` 环境编译时需要显式指定后端：

```bash
cd frontend-uniapp
VITE_API_BASE=http://电脑局域网IP:8000 npm run build:mp-weixin
```

然后用微信开发者工具导入 `frontend-uniapp/dist/build/mp-weixin`。Windows PowerShell 可用 `$env:VITE_API_BASE="http://电脑局域网IP:8000"` 设置同一变量。

### 4.4 Docker Compose

```bash
docker compose up -d --build
```

访问：

- MACC 工业 Demo：<http://localhost:8080>
- 原 RAG React 前端：<http://localhost>
- 后端 Swagger：<http://localhost:8000/docs>

后端镜像默认安装 `requirements-vector.txt`，因此容器内可以直接演示 Chroma/Milvus Lite；如需最小镜像：

```bash
docker build --build-arg WITH_VECTOR_EXTRAS=false -t macc-backend ./backend
```

## 5. 可选能力配置

### 5.1 真实 LLM / Embedding

编辑 `backend/.env`：

```ini
DEFAULT_LLM_PROVIDER=deepseek
DEEPSEEK_API_KEY=sk-xxxxxxxx
EMBEDDING_PROVIDER=openai
EMBEDDING_BASE_URL=https://api.siliconflow.cn/v1
EMBEDDING_API_KEY=sk-xxxxxxxx
EMBEDDING_MODEL=BAAI/bge-m3
```

密钥只保存在本地 `.env` 或网页运行时配置中，不应提交到 Git。

### 5.2 Chroma / Milvus Lite

```bash
cd backend
source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements-vector.txt
```

然后配置：

```ini
INDUSTRIAL_VECTOR_BACKEND=auto     # auto / numpy / chroma / milvus
INDUSTRIAL_CHROMA_PATH=./data/chroma
INDUSTRIAL_MILVUS_URI=./data/milvus_lite.db
```

连接生产 Milvus Server 时把 URI 改为服务地址：

```ini
INDUSTRIAL_VECTOR_BACKEND=milvus
INDUSTRIAL_MILVUS_URI=http://localhost:19530
```

### 5.3 真实 MQTT Broker

```ini
MQTT_ENABLED=true
MQTT_HOST=localhost
MQTT_PORT=1883
MQTT_TOPIC_PREFIX=factory
```

遥测消息建议格式：

```json
{
  "device_id": "dev-3603cc159e",
  "metric": "temperature",
  "value": 82.5,
  "unit": "°C",
  "ts": 1765286400,
  "quality": "good"
}
```

即使 broker 不可用，API 也不会阻塞；状态会通过 `/api/industrial/mqtt/status` 暴露，同时保留本地模拟总线事件。

### 5.4 真实 HTTP 回调安全边界

场景中的 HTTP 节点默认 `mock=true`，不会发出外部请求。把它改成 `mock=false` 后会进行真实回调；默认仅允许公网 `http/https` 目标，并阻断环回、内网、链路本地和保留地址，避免演示平台被用作 SSRF 跳板。确需回调本机或内网 MES/SCADA 测试服务时，显式配置：

```ini
INDUSTRIAL_HTTP_ALLOW_PRIVATE_CALLBACKS=true
```

## 6. API 联调示例

### 6.1 REST 报数进入数据总线

```bash
curl -X POST http://localhost:8000/api/industrial/integrations/http-report \
  -H 'Content-Type: application/json' \
  -d '{
    "source": "MES-DEMO",
    "payload": {
      "device_id": "dev-3603cc159e",
      "metrics": {"temperature": 81.5, "vibration": 3.6},
      "units": {"temperature": "°C", "vibration": "mm/s"}
    }
  }'
```

响应包含 `event_id` 与 `ingested_metrics`。

### 6.2 RAG 检索 + Prompt 注入调试

```bash
curl -X POST http://localhost:8000/api/industrial/rag/query \
  -H 'Content-Type: application/json' \
  -d '{
    "query": "空压机排气温度高应该怎么排查？",
    "top_k": 3,
    "backend": "auto"
  }'
```

响应包含：`answer`、`prompt`、`hits[]`、`backend`、`fallback_used`、`llm_mode`。

### 6.3 运行 MACC/LangGraph 场景

先查询场景：

```bash
curl http://localhost:8000/api/industrial/scenarios
```

再运行：

```bash
curl -X POST http://localhost:8000/api/industrial/scenarios/{scenario_id}/run \
  -H 'Content-Type: application/json' \
  -d '{
    "input": {
      "device_id": "dev-3603cc159e",
      "device_name": "CNC-01 五轴加工中心",
      "metric": "temperature",
      "value": 86,
      "alarm": "主轴温度连续越限",
      "query": "CNC 主轴温度异常怎么办"
    }
  }'
```

响应会返回完整 `trace`。高风险分支通常包括：接收告警 → 知识检索 → RAG 诊断 → 风险判断 → 创建工单 → MQTT 下发 → REST 回调 → 汇总闭环。

## 7. 验证命令

```bash
# 后端：91 个离线测试
cd backend
source .venv/bin/activate
pytest -q

# 前端类型检查
cd ../frontend-uniapp
npm run type-check

# H5 生产构建
npm run build:h5
```

本次交付基线验证结果：

- `pytest -q`：**91 passed**
- `vue-tsc --noEmit`：**通过**
- `npm run build:h5`：**通过**
- `npm run build:mp-weixin`：**通过**
- `docker compose config`：**通过**
- backend / frontend-uniapp Docker 镜像构建：**通过**
- 容器运行时冒烟：`/api/health`、工业 overview、vector-status、Nginx `/api` 反代均通过，容器内 `auto` 向量后端激活为 Chroma
- 浏览器手工验证：大屏刷新、MQTT 模拟、RAG 查询、Agent 运行、设备创建、移动巡检上报均可用

## 8. 面试讲解路线

建议按「业务闭环 → 编排原理 → 检索注入 → 工程落地」讲：

1. **数据大屏**：说明设备接入、实时遥测、工单和事件不是静态 mock，而是来自 SQLite/API 聚合。
2. **REST/MQTT**：现场演示一次 REST 报数或模拟 MQTT，刷新大屏说明数据总线入库。
3. **Agent 编排**：打开场景拓扑，讲 LangGraph 的 state、node、edge、conditional edge 和 trace。
4. **业务配置**：打开 JSON 编辑器，说明节点参数、阈值、Prompt、Topic、REST 回调可以低代码配置。
5. **RAG 调试**：修改 query/top_k/backend，展示命中片段和最终注入 Prompt。
6. **移动闭环**：在移动巡检页上报异常，说明如何触发 Agent 并生成/关闭工单。
7. **工程质量**：展示测试、Docker、启动脚本和向量后端适配层，强调离线可演示、生产可替换。

## 9. 目录速览

```text
backend/
  app/api/industrial.py          # 工业 API 路由
  app/industrial/store.py        # SQLite Repository
  app/industrial/workflow.py     # LangGraph 编排执行引擎
  app/industrial/vector.py       # numpy/Chroma/Milvus 适配层
  app/industrial/mqtt_bus.py     # MQTT/模拟数据总线
  app/industrial/service.py      # 种子数据、聚合、RAG、场景运行
  tests/test_industrial.py       # 工业域离线测试
frontend-uniapp/
  src/pages/dashboard/           # 数据大屏
  src/pages/admin/               # 管理后台
  src/pages/agent/               # Agent 编排
  src/pages/knowledge/           # RAG/Prompt 调试
  src/pages/mobile/              # 移动巡检
  src/api/industrial.ts          # API client 与类型
scripts/
  start-demo.bat                 # Windows 一键启动
  start-demo.sh                  # macOS/Linux 一键启动
```

## 10. 常见问题

**Q：没有大模型 Key 能演示吗？**<br>
A：可以。默认使用确定性 mock embedder 与离线诊断生成器，完整链路真实执行，只是不调用外部模型。

**Q：Windows 安装 Milvus Lite 失败怎么办？**<br>
A：这是 milvus-lite 的 Windows 原生支持限制。可以跳过可选依赖使用 numpy/Chroma，或使用 Docker Compose 运行完整版本。

**Q：为什么说它不是截图 Demo？**<br>
A：页面操作会真实写入 SQLite、改变向量索引、生成运行记录和工单；API 可独立调用，测试覆盖核心逻辑。

**Q：如何体现从 0 到 1 的产品理解？**<br>
A：演示时强调设备接入协议、数据总线、知识库治理、人机协同确认、工单闭环、权限/审计和可观测性，而不是只讲模型调用。
