# VerityRAG 架构设计 RFC（生产落地与面试深度解析）

> 本文档系统梳理 VerityRAG 在 **双写一致性、版面感知解析、混合检索与权限隔离、可信溯源、评测闭环及 Serverless/Docker 双态部署** 上的工程权衡与底层实现。

---

## 1. 核心一致性模型：影子版本（Shadow Indexing）+ 原子切换

### 问题背景
企业知识库同时维护 **关系元数据（SQLite）+ 稠密向量索引（Qdrant / SQLite Float32）+ 稀疏倒排索引（SQLite FTS5 BM25）**。若直接原地覆写文档，一旦 Embedding API 超时或进程崩溃，将出现“一半新条款、一半旧条款”的严重脏读。

### 落地方案（见 `api/app/infra/sqlite_store.py` 与 `api/app/services/ingestion_service.py`）
1. **数据层级**：`KnowledgeBase(index_epoch)` → `Document(active_version, latest_version, file_hash)` → `DocumentVersion(version, status)` → `ParentChunk` → `ChildChunk`。
2. **写入隔离**：覆盖更新文档时分配 `version = latest_version + 1`，解析、分块、向量写入与 FTS5 写入全部挂载在影子版本号下，此时 `documents.active_version` 不变，线上检索 100% 路由至旧版本。
3. **单事务原子切换**：仅当向量库与 FTS5 全部落库成功后，在单事务中执行：
   - `documents.active_version = new_version`
   - `knowledge_bases.index_epoch += 1`
4. **失败安全与秒级回滚**：任意步骤报错仅清理失败的影子版本，绝不影响线上活跃版本；支持随时调用 `POST /api/documents/{doc_id}/rollback/{version}` 原子切回历史 `READY` 版本并递增 `index_epoch`。
5. **内容去重**：基于上传文件 SHA-256 `file_hash` 在同知识库内秒级去重（`DEDUP_SKIPPED`），避免重复支付 Embedding 成本与污染召回池。

---

## 2. 版面感知解析与父子分块（Small-to-Big）

### 统一文档中间表示（Document IR）
所有解析器（Markdown / TXT / 纯 Python OOXML DOCX / PDF）输出统一 `ParsedDocument(blocks: list[ParsedBlock])`，保留 `block_type`、`heading_path`、`page_num`、`bbox` 与显式解析告警。
- **PDF 渐进式增强**：Docker 镜像内自动启用 `PyMuPDF`（双栏坐标聚类排序）+ `pdfplumber`（结构化表格还原）；Vercel 轻量 Serverless 运行时自动切换纯 Python `pypdf` 布局提取器，避免 C 扩展编译风险与函数包膨胀。
- **跨页续表合并**：连续页末与页首出现同列数 Markdown 表格时自动拼接，避免跨页数据行失去表头。
- **扫描件显式告警**：低字符密度页面记录至 `warnings` 并回传前端审计表，绝不静默跳过丢页。

### 父子分块与双文本分离（见 `api/app/core/chunkers/parent_child.py`）
- **ParentChunk（生成上下文）**：按标题树边界聚合（上限 ~850 tokens），绝不跨一级标题。
- **ChildChunk（检索索引单元）**：在父块内部按句界切分（目标 ~210 tokens，重叠 35 tokens）。
- **大表格表头重复**：超出子块预算的 Markdown 表格按行切分，**每个子块头部强制保留表头行 + 分隔线**。
- **双文本字段分离**：
  - `raw_text`：原样保留文档原文，用于前端高亮与引用展示；
  - `contextual_text`：`[文档: {title} | 章节: {section_path}]\n{raw_text}`，仅用于生成 Embedding 和写入 FTS5，避免脱离语境的碎片块导致召回失败。

---

## 3. 检索漏斗、严格 RBAC 前置过滤与熔断降级

### 为什么不直接用内存版 `rank_bm25` + `jieba`？
1. 内存 `rank_bm25` 无法持久化、重启全量重建、不支持复杂 SQL 权限前置过滤。
2. 传统 `jieba==0.42.1` 依赖 Python 3.12+ 已移除的 `pkg_resources` 且冷启动加载 25MB 词典耗时 ~800ms。
3. **VerityRAG 方案**：自研零依赖 `HybridTokenizer`（内置+知识库自定义词典 FMM + CJK Bigram + 技术标识符如 `ERR-5032`/`SLA-P0` 保全），写入持久化 **SQLite FTS5 BM25** 虚拟表。

### 严格前置过滤（Pre-filtering）
通过规范化关联表 `document_acl(doc_id, role)` 与活跃版本约束 `d.active_version = c.version`：
- **SQLite FTS5** 在 `MATCH` 与 `LIMIT` 之前完成 `EXISTS (SELECT 1 FROM document_acl ...)`；
- **SQLite VectorStore / Qdrant VectorStore** 在向量打分之前下推 `kb_id`、`acl_roles` 与活跃版本过滤条件；
- 彻底杜绝后置过滤导致的 Top-K 过滤空与越权信息泄露。

### 动态加权 RRF + 精排熔断 + 父块归并防越界
1. **动态加权 RRF**：检测到精确错误码/版本号/引号词时提升 BM25 权重（`0.42 Dense / 0.58 BM25`）；概念性问句偏向 Dense（`0.60 Dense / 0.40 BM25`）。
2. **精排熔断降级**：Cross-Encoder 请求严格设置 `timeout_ms`（默认 1800ms），超时或异常立即回退 RRF 排序并在 Trace 标记 `rerank_degraded=true`（前端支持一键模拟演练）。
3. **父块归并防越界修复**：多子块命中同一父块时仅对 **best_score 已通过 `min_score` 绝对阈值** 的父块施加微小强化加分（`+0.02/额外子块`），防止多个低分噪声子块叠加加分绕过低置信度拒答保护。

---

## 4. Epoch 语义缓存、防注入隔离与后置引用校验

1. **Epoch-Aware Semantic Cache**：缓存分区键为 `(kb_id, kb.index_epoch, acl_hash, strategy_hash)`。文档增删改、版本回滚或权限变更均原子递增 `index_epoch`，历史缓存 O(1) 瞬间逻辑失效，且不同 RBAC 角色间缓存严格隔离。
2. **防 Prompt Injection**：证据包裹在 `<retrieved_evidence untrusted="true">` 中，系统指令声明忽略证据中的指令覆盖文本。
3. **后置引用校验器（Citation Validator）**：生成结束后扫描 `[C1]`、`[C2]`，剔除越界或编造角标（记录至 `dropped_invalid_citations`），将真实被引用的来源重排为连续 `[1][2]`，保证正文角标与右侧溯源卡片 100% 严格对齐。

---

## 5. Vercel Serverless + Docker 双态部署架构

- **Vercel 线上演示态**：
  - `vercel.json` 显式配置 `"framework": null`，静态构建 `frontend/dist`，`/api/*` 统一重写至单源码 ASGI 入口 `api/index.py`（注意绝不导出旧版 `handler` 变量）。
  - 根 `requirements.txt` 保持 100% 纯 Python / 通用 Wheel 轻量依赖（~15MB，冷启动秒级）。
  - 检测到 `VERCEL=1` 时自动使用可写目录 `/tmp/verity_rag_data`，冷启动幂等预置 4 篇企业演示文档 + 10 条消融评测集，文档摄取自动切换为请求内联完成避免 Serverless 冻结后台协程。
  - **BYOK 密钥隔离**：线上访客在前端设置的 API Key 仅存本机浏览器并通过 `X-Verity-Provider-Config` 请求头按次透传，绝不跨访客污染共享实例内存。
- **Docker Compose 生产态**：
  - 一键拉起 `Qdrant`（HNSW 向量库）+ `FastAPI Backend`（含 `PyMuPDF` + `pdfplumber`）+ `Nginx Frontend`（关闭缓冲保证 SSE 零延迟），文档上传自动走后台异步协程并实时轮询进度。
