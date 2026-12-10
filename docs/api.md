# API 文档

所有接口以 `/api` 为前缀。开发环境经 Vite 代理、生产环境经 Nginx 反向代理转发到后端。

- **交互式文档（Swagger UI）**：<http://localhost:8000/docs>
- **OpenAPI Schema**：<http://localhost:8000/openapi.json>

统一错误响应体：

```json
{ "error": "ValidationError", "message": "错误描述" }
```

---

## 系统

### `GET /api/health`
健康检查，返回服务状态与已索引片段数。

```json
{
  "status": "ok",
  "app": "AI Knowledge Base",
  "env": "development",
  "default_provider": "deepseek",
  "indexed_chunks": 12
}
```

---

## 模型 / 提示词

### `GET /api/models`
列出全部 LLM 提供商及可用状态（真实厂商需配置密钥）。

```json
[
  { "provider": "deepseek", "model": "deepseek-chat", "available": true, "description": "DeepSeek 深度求索（OpenAI 兼容）" },
  { "provider": "mimo", "model": "mimo-7b-rl", "available": false, "description": "小米 MiMo（OpenAI 兼容）" }
]
```

### `GET /api/models/prompts`
列出全部内置提示词模板（提示工程展示）。

```json
[
  { "name": "rag_system", "description": "RAG 系统提示", "template": "……参考资料：{context}" }
]
```

---

## 文档 / RAG

### `POST /api/documents/upload`
上传并索引文档。`multipart/form-data`，字段名 `file`。支持 PDF / Word(.docx) / TXT / Markdown。

**响应**

```json
{
  "document": {
    "document_id": "a1b2c3",
    "filename": "guide.pdf",
    "chunk_count": 8,
    "size_bytes": 20480,
    "created_at": 1721520000.0
  },
  "message": "文档上传并索引成功"
}
```

### `GET /api/documents`
列出已索引文档（按上传时间降序）。

### `DELETE /api/documents/{document_id}`
删除文档及其向量索引与磁盘文件。返回 `{ "success": true, "message": "文档已删除" }`。

### `POST /api/documents/search`
纯语义检索（不经 LLM 生成）。

**请求**

```json
{ "query": "什么是向量检索", "top_k": 5 }
```

**响应**

```json
{
  "query": "什么是向量检索",
  "chunks": [
    { "text": "向量检索是……", "score": 0.87, "filename": "guide.pdf" }
  ]
}
```

---

## 对话（RAG）

### `POST /api/chat`
一次性返回完整回答。

**请求**

```json
{
  "message": "介绍一下这份文档的主题",
  "session_id": null,
  "provider": "deepseek",
  "model": "deepseek-chat",
  "use_rag": true,
  "top_k": 4
}
```

**响应**

```json
{
  "session_id": "f7e6d5",
  "answer": "根据知识库检索到的资料……",
  "sources": [ { "text": "……", "score": 0.83, "filename": "guide.pdf" } ],
  "provider": "deepseek",
  "model": "deepseek-chat"
}
```

### `POST /api/chat/stream`
SSE 流式对话。请求体同上，响应 `Content-Type: text/event-stream`。

每个事件为一行 `data: {json}\n\n`，类型如下：

| 事件 | 载荷 | 说明 |
| --- | --- | --- |
| `meta` | `{ type, session_id, provider, model, sources }` | 首个事件，携带会话与检索来源 |
| `delta` | `{ type, content }` | 文本增量（打字机效果） |
| `done` | `{ type }` | 结束标记 |

> 提示：为支持流式实时下发，Nginx 侧已关闭 `proxy_buffering`。

---

## Agent 智能体

### `POST /api/agent`
运行智能体任务，返回完整执行轨迹。

**请求**

```json
{ "query": "帮我计算 (128 + 56) * 3", "provider": "deepseek", "model": "deepseek-chat" }
```

**响应**

```json
{
  "query": "帮我计算 (128 + 56) * 3",
  "plan": [ { "step": 1, "description": "计算表达式", "tool": "calculator" } ],
  "steps": [ { "step": 1, "description": "计算表达式", "tool": "calculator", "output": "计算结果：(128 + 56) * 3 = 552" } ],
  "answer": "最终答案……",
  "reflection": "回答已满足需求。",
  "iterations": 1
}
```

### `GET /api/agent/tools`
列出可用工具。

```json
[ { "name": "calculator", "description": "计算数学算术表达式……" } ]
```

---

## 记忆管理

### 会话

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| `POST` | `/api/memory/sessions` | 创建会话，body `{ "title": "新会话" }` |
| `GET` | `/api/memory/sessions` | 列出会话（按最近更新） |
| `GET` | `/api/memory/sessions/{id}/messages` | 获取会话历史消息 |
| `DELETE` | `/api/memory/sessions/{id}` | 删除会话及其消息 |

### 历史检索

### `GET /api/memory/search?keyword=xxx&limit=20`
跨会话按关键词检索历史消息。

### 长期记忆

### `POST /api/memory/long-term`
写入长期记忆。

```json
{ "key": "用户偏好语言", "value": "中文", "topic": "偏好", "importance": 5 }
```

### `GET /api/memory/long-term?topic=偏好&limit=20`
检索长期记忆（自动过滤已过期项，按重要度与时间排序）。

### `POST /api/memory/cleanup`
手动触发过期长期记忆清理，返回 `{ "success": true, "message": "已清理 N 条过期记忆" }`。

---

## 工业 MACC 多智能体演示域

完整联调说明见 [`macc-industrial-demo.md`](./macc-industrial-demo.md)。所有接口前缀为 `/api/industrial`。

### 能力映射与数据大屏

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| `GET` | `/capabilities` | 岗位技术栈能力映射与对应 API |
| `GET` | `/overview` | 大屏聚合数据：设备 KPI、趋势、产线、事件、工单、向量/MQTT 状态 |
| `GET` | `/events?limit=50&source=api` | 数据总线事件，可按来源过滤 |

### 设备 / 遥测 / MQTT / REST 报数

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| `GET/POST` | `/devices` | 设备列表 / 创建设备 |
| `GET/PUT/DELETE` | `/devices/{device_id}` | 设备详情 / 更新 / 删除 |
| `GET/POST` | `/devices/{device_id}/telemetry` | 设备遥测历史 / 上报遥测 |
| `GET` | `/mqtt/status` | MQTT 桥接状态 |
| `POST` | `/mqtt/publish` | 发布 MQTT 或模拟总线消息 |
| `POST` | `/mqtt/simulate` | 生成一轮高保真模拟遥测 |
| `POST` | `/integrations/http-report` | MES/SCADA/ERP 标准 REST 报数进入数据总线 |

REST 报数请求示例：

```json
{
  "source": "MES-DEMO",
  "payload": {
    "device_id": "dev-3603cc159e",
    "metrics": { "temperature": 81.5, "vibration": 3.6 },
    "units": { "temperature": "°C", "vibration": "mm/s" }
  }
}
```

### 工单 / 知识库 / 向量检索

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| `GET/POST` | `/work-orders` | 工单列表 / 创建 |
| `GET/PUT/DELETE` | `/work-orders/{order_id}` | 工单详情 / 更新 / 删除 |
| `GET` | `/vector-status` | numpy/Chroma/Milvus 可用性与索引数量 |
| `GET/POST` | `/knowledge-docs` | 工业知识列表 / 创建 |
| `GET/PUT/DELETE` | `/knowledge-docs/{doc_id}` | 工业知识详情 / 更新 / 删除 |
| `POST` | `/knowledge-docs/reindex` | 重建向量索引 |
| `POST` | `/rag/query` | RAG 检索与 Prompt 注入调试 |

`/rag/query` 响应包含最终注入 Prompt：

```json
{
  "query": "空压机排气温度高应该怎么排查？",
  "answer": "……",
  "prompt": "你是工业数字化智能体……",
  "hits": [
    { "doc_id": "kd-…", "title": "空压机排气高温与压力波动排查规范", "score": 0.386, "backend": "chroma" }
  ],
  "backend": "chroma",
  "fallback_used": false,
  "llm_mode": "offline_mock"
}
```

`use_real_llm` 默认为 `true`：检测到 DeepSeek/MiMo 密钥时使用真实模型生成；未配置或调用失败会自动降级为 `offline_mock`，保证离线演示不中断。

### MACC / LangGraph 场景

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| `GET/POST` | `/scenarios` | 场景列表 / 创建 |
| `GET/PUT/DELETE` | `/scenarios/{scenario_id}` | 场景详情 / 更新 / 删除 |
| `POST` | `/scenarios/{scenario_id}/run` | 运行场景并返回节点级 trace |
| `GET` | `/runs` | 运行记录列表 |
| `GET` | `/runs/{run_id}` | 运行详情 |

运行请求示例：

```json
{
  "input": {
    "device_id": "dev-3603cc159e",
    "device_name": "CNC-01 五轴加工中心",
    "metric": "temperature",
    "value": 86,
    "alarm": "主轴温度连续越限",
    "query": "CNC 主轴温度异常怎么办"
  }
}
```

---

## 使用示例（curl）

```bash
# 健康检查
curl http://localhost:8000/api/health

# 上传文档
curl -F "file=@./guide.pdf" http://localhost:8000/api/documents/upload

# 语义检索
curl -X POST http://localhost:8000/api/documents/search \
  -H "Content-Type: application/json" \
  -d '{"query":"向量检索","top_k":3}'

# 一次性对话
curl -X POST http://localhost:8000/api/chat \
  -H "Content-Type: application/json" \
  -d '{"message":"总结这份文档","use_rag":true}'

# 运行 Agent
curl -X POST http://localhost:8000/api/agent \
  -H "Content-Type: application/json" \
  -d '{"query":"帮我计算 (128 + 56) * 3"}'
```
