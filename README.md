# VerityRAG · 生产级可信企业 RAG 知识库与评测工作台

> 面向 **AI 应用开发工程实践** 独立设计与实现的端到端 RAG 平台：打通 **版面感知解析与父子分块 → 影子版本原子切换 → RBAC 前置权限过滤 → SQLite FTS5 BM25 + 向量混合检索与精排熔断 → 循证内联溯源与白盒 Trace → 五策略消融评测实验室** 完整闭环。  
> 原生符合 **Vercel 全栈规范**（零密钥冷启动自动预置企业演示库，支持 BYOK 访客隔离接入真实大模型），同时支持 **Docker Compose + Qdrant** 生产级自托管部署。

[![Deploy with Vercel](https://vercel.com/button)](https://vercel.com/new/clone?repository-url=https%3A%2F%2Fgithub.com%2FChun556699%2FRAG-KnowledgeBase)

> **线上真实演示地址**：<https://rag-knowledge-base-alpha.vercel.app>（零密钥开箱即用，支持在右上角切换 RBAC 角色与左下角 BYOK 接入真实大模型）

---

## 核心工程亮点（经得起业务落地与深度技术追问）

| 核心维度 | 工程落地实现 | 解决的真实业务痛点 |
| --- | --- | --- |
| **双写一致性与版本安全** | **Shadow Indexing（影子版本）+ 单事务原子切换** + **SHA-256 去重** + **一键原子回滚** | 防止文档更新中途失败产生新旧条款混杂脏读；杜绝重复上传浪费 Embedding 费用 |
| **版面解析与父子分块** | 统一 Document IR（PDF/DOCX/MD/TXT）+ **跨页续表合并** + **超大表格子块表头重复** + **Small-to-Big** + `raw_text / contextual_text` 双字段分离 | 避免大表格丢失列名、碎片块脱离章节语境，同时不破坏前端原文高亮定位 |
| **混合检索与严格 RBAC** | 零依赖领域词典 FMM 分词 → **持久化 SQLite FTS5 BM25** + **Qdrant / SQLite Float32 向量库**，权限与活跃版本全部 **Pre-filtering** 下推 | 杜绝 Post-filtering 导致 Top-K 被滤空或机密文档越权泄露；无内存 BM25 重建开销 |
| **高可用精排与可信生成** | **动态加权 RRF** + **Cross-Encoder 超时熔断降级** + **Epoch-Aware 语义缓存** + **Prompt Injection 隔离** + **后置引用校验器** | 精排超时自动无感回退 RRF；文档变更递增 `index_epoch` O(1) 清除脏缓存；拦截模型编造 `[C9]` 幻觉角标 |
| **白盒观测与评测飞轮** | 全链路 **SSE 阶段事件流** + **候选排名跃迁表** + **Badcase 👎 一键回流评测集** + **5 策略自动化消融引擎** | 用可复现的检索/生成/耗时数据量化证明每一层优化的收益，形成持续迭代闭环 |
| **Vercel & Docker 双态** | 单源码 `api/app/` + `api/index.py` 轻量纯 Python 依赖（~15MB）+ 访客 **BYOK 密钥隔离透传**；Docker 版自动挂载 Qdrant + PyMuPDF/pdfplumber | 一键部署 Vercel 线上真实演示零报错、多访客密钥零串扰；本地/服务器平滑切生产集群 |

---

## 系统架构

```mermaid
flowchart TB
    subgraph Client["前端工作台 · React 18 + TypeScript + Vite"]
        UI["问答与原文溯源 | 白盒 Trace | 知识库与分块透视 | 5策略消融实验室 | BYOK 设置"]
    end

    subgraph Edge["路由与部署层"]
        V["Vercel Edge (Static SPA + /api/* -> api/index.py)"]
        N["Nginx 反代 (Docker Compose 生产模式)"]
    end

    subgraph API["FastAPI 应用层 · api/app"]
        R["Routers: health / kbs / documents / chat(SSE) / evaluation / settings"]
        ING["IngestionService<br/>SHA-256 去重 · Shadow Version · 原子切换"]
        CHAT["ChatService<br/>指代消解 · 路由 · Epoch缓存 · 引用校验"]
        EVAL["EvalService<br/>5 策略消融引擎 · Markdown 报告导出"]
    end

    subgraph Core["核心能力层 · api/app/core"]
        PARSE["Document IR 解析器<br/>PDF / DOCX XML / MD / 跨页续表"]
        CHUNK["Parent-Child 分块器<br/>Small-to-Big + 表头重复 + 双文本分离"]
        RET["Hybrid Retrieval<br/>Pre-Filter -> Dense + FTS5 BM25 -> 动态 RRF -> 精排熔断"]
        GEN["Prompt 隔离 + Citation Validator"]
    end

    subgraph Storage["双态存储层 · api/app/infra"]
        SQL["SQLite WAL + FTS5 BM25 + document_acl"]
        VEC["VectorStore Protocol<br/>SQLite Float32 (Vercel/单测) | Qdrant HNSW (Docker/云)"]
    end

    UI -->|"HTTPS / SSE + BYOK Header"| V
    UI -->|"HTTP / SSE"| N
    V --> R
    N --> R
    R --> ING & CHAT & EVAL
    ING --> PARSE --> CHUNK --> SQL & VEC
    CHAT --> RET --> SQL & VEC
    CHAT --> GEN
    EVAL --> RET
```

> 深入的工程权衡与面试追问拆解请参阅 [`docs/architecture-rfc.md`](./docs/architecture-rfc.md)。

---

## 实测消融实验数据（内置 10 题企业基准评测集）

内置演示知识库包含 4 篇结构化企业文档（差旅报销表、网关错误码与 SLA 手册、RAG 架构规范及 **仅限 `hr/admin` 查阅的机密薪酬方案**）与 10 条覆盖单跳、表格数值、多跳对比、多轮指代、越权拒答与超纲拒答的标准测试集。在离线确定性引擎下的实测消融对比如下（接入 DeepSeek + `bge-m3` + `bge-reranker-v2-m3` 后可直接在「评测实验室」复跑生成真模型报告）：

| 实验策略 | Hit@5 | Recall@5 | MRR@5 | NDCG@5 | 忠实度 | 答案相关性 | 引用准确率 | 拒答准确率 | 平均延迟 | P95 延迟 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **Baseline · 纯向量检索** | 80.0% | 80.0% | 0.683 | 0.703 | 78.9% | 77.5% | 80.0% | 80.0% | 4.0ms | 4.6ms |
| **+ FTS5 BM25 混合 & RRF** | 80.0% | 80.0% | 0.800 | 0.800 | 78.8% | 77.5% | 80.0% | 80.0% | 5.0ms | 5.5ms |
| **+ Cross-Encoder 精排** | 100.0% | 100.0% | 1.000 | 0.990 | 98.4% | 100.0% | 100.0% | 100.0% | 8.7ms | 10.1ms |
| **+ 父子分块 (Small-to-Big)** | 100.0% | 100.0% | 1.000 | 1.000 | 98.2% | 100.0% | 100.0% | 100.0% | 9.0ms | 10.1ms |
| **完整 VerityRAG (+ 指代改写/拆解)** | **100.0%** | **100.0%** | **1.000** | **1.000** | **98.4%** | **100.0%** | **100.0%** | **100.0%** | 9.8ms | 15.3ms |

- **Recall@5**：`80.0%` → **`100.0%` (+20.0 pp)**
- **MRR@5**：`0.683` → **`1.000` (+0.317)**
- **拒答准确率（OOS + RBAC 越权拦截）**：`80.0%` → **`100.0%` (+20.0 pp)**

---

## 一键部署到 Vercel（线上真实演示）

本仓库已严格按照 Vercel 规范配置 [`vercel.json`](./vercel.json)、[`api/index.py`](./api/index.py) 与轻量 [`requirements.txt`](./requirements.txt)：

1. 在 [Vercel Dashboard](https://vercel.com/new) 导入本 GitHub 仓库（保持 Root Directory 为仓库根目录，不要覆盖 `vercel.json` 中的 `framework: null`）。
2. **零环境变量即可直接 Deploy**：部署完成后首次访问将自动预置演示知识库，访客可立即体验混合检索、RBAC 角色切换、精排熔断演练与 5 策略消融实验室。
3. **可选接入真实生产模型**（两种方式任选）：
   - **访客自带密钥（BYOK，推荐公开演示）**：直接在页面左下角「系统设置」填入 DeepSeek / 硅基流动 API Key，密钥仅存访客浏览器并随请求头隔离透传。
   - **环境变量全局配置**：在 Vercel Project Settings → Environment Variables 中配置 `.env.example` 里的 `LLM_*`、`EMBEDDING_*`、`RERANKER_*` 以及可选的 `QDRANT_URL` / `QDRANT_API_KEY`（Qdrant Cloud 免费层即可实现跨冷启动持久化向量库）。

---

## 本地开发与 Docker Compose 生产部署

### 方式一：本地开发

```bash
# 1. 启动 FastAPI 后端（Python 3.12+）
python3 -m venv .venv
source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
uvicorn api.index:app --reload --port 8000

# 2. 启动 React 前端（Node.js 20+）
cd frontend
npm ci
npm run dev
```

访问 <http://localhost:5173>（API 文档：<http://localhost:8000/api/docs>）。

### 方式二：Docker Compose（含 Qdrant 向量库 + PyMuPDF 完整 PDF 引擎）

```bash
cp .env.example .env   # 可选填入 DeepSeek / 硅基流动密钥
docker compose up -d --build
```

启动后访问 <http://localhost>（Qdrant Dashboard: <http://localhost:6333/dashboard>）。

---

## 自动化测试

```bash
.venv/bin/pytest -v
```

测试完全离线可运行，覆盖：
- `tests/test_parser_and_chunker.py`：领域词典分词、纯 Python DOCX 解析、跨页续表拼接、父子分块大表格表头重复保全与双文本分离
- `tests/test_shadow_version_and_dedup.py`：SHA-256 去重、影子版本写入失败零脏读隔离、原子切换与秒级回滚
- `tests/test_hybrid_acl_and_cache.py`：RBAC 前置过滤机密文档隔离、精排超时熔断降级回退、后置引用校验器拦截幻觉角标、Epoch 语义缓存失效与角色隔离
- `tests/test_api_and_ablation_e2e.py`：按 Vercel `importlib` 方式加载 `api/index.py`、SSE 事件流、语义缓存命中、Badcase 回流评测集飞轮与 5 策略消融验证

---

## 推荐面试现场 3 分钟演示动线

1. **展示 RBAC 前置权限隔离**：保持顶部身份为「普通员工 (public)」，点击示例问「S 级绩效年终奖系数」→ 展示诚实拒答且右侧 Trace 零机密片段泄露；一键切换顶部为「HR / 管理员」重问 → 秒级召回机密表格并带 `[1]` 溯源。
2. **展示白盒检索透视 & 精排熔断**：提问 `ERR-5032` → 点击回答 `[1]` 展开完整父块上下文，切换右侧「白盒 Trace」看动态 RRF 权重与排名跃迁；勾选左侧「模拟精排超时」再次提问，现场演示自动降级 RRF 零报错。
3. **展示影子版本回滚 & 分块透视**：进入「知识库」，打开某篇文档「分块透视」切换 `Contextual` / `Raw` 视图，展示表格表头保全与上下文头注入。
4. **展示量化消融实验室**：进入「评测实验室」，点击「一键运行 5 策略消融」→ 展示 Baseline 到 Full VerityRAG 的 Recall/MRR/拒答率跃升曲线，并展示 Badcase 👎 回流闭环。

## License

MIT License
