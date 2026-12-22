"""Pydantic v2 domain and API schemas."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field


# ---------------------------------------------------------------------------
# Provider / Runtime Configuration (Supports BYOK per-request overrides)
# ---------------------------------------------------------------------------


class RuntimeProviderConfig(BaseModel):
    llm_provider: Literal["local", "openai_compatible"] = "local"
    llm_base_url: str = "https://api.deepseek.com/v1"
    llm_api_key: str = ""
    llm_model: str = "deepseek-chat"

    embedding_provider: Literal["local", "openai_compatible"] = "local"
    embedding_base_url: str = "https://api.siliconflow.cn/v1"
    embedding_api_key: str = ""
    embedding_model: str = "BAAI/bge-m3"

    reranker_provider: Literal["local", "openai_compatible"] = "local"
    reranker_base_url: str = "https://api.siliconflow.cn/v1"
    reranker_api_key: str = ""
    reranker_model: str = "BAAI/bge-reranker-v2-m3"
    reranker_timeout_ms: int = 1800


class MaskedProviderConfig(BaseModel):
    llm_provider: str
    llm_base_url: str
    llm_api_key_masked: str
    llm_model: str
    embedding_provider: str
    embedding_base_url: str
    embedding_api_key_masked: str
    embedding_model: str
    reranker_provider: str
    reranker_base_url: str
    reranker_api_key_masked: str
    reranker_model: str
    reranker_timeout_ms: int
    is_vercel: bool
    vector_backend: str


class ProviderTestRequest(BaseModel):
    target: Literal["llm", "embedding", "reranker"] = "llm"
    config: RuntimeProviderConfig


class ProviderTestResponse(BaseModel):
    ok: bool
    target: str
    provider: str
    model: str
    latency_ms: float
    detail: str


# ---------------------------------------------------------------------------
# Knowledge Base & RBAC
# ---------------------------------------------------------------------------


class KnowledgeBaseCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    description: str = Field(default="", max_length=500)
    default_acl_roles: list[str] = Field(default_factory=lambda: ["public"])
    custom_glossary: list[str] = Field(default_factory=list)


class KnowledgeBaseUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=500)
    default_acl_roles: list[str] | None = None
    custom_glossary: list[str] | None = None


class KnowledgeBaseResponse(BaseModel):
    kb_id: str
    name: str
    description: str
    index_epoch: int
    default_acl_roles: list[str]
    custom_glossary: list[str]
    doc_count: int = 0
    parent_chunk_count: int = 0
    child_chunk_count: int = 0
    created_at: str
    updated_at: str


# ---------------------------------------------------------------------------
# Documents, Shadow Versions & Ingestion Jobs
# ---------------------------------------------------------------------------


class TextIngestRequest(BaseModel):
    title: str = Field(..., min_length=1, max_length=200)
    content: str = Field(..., min_length=1)
    file_ext: Literal[".md", ".txt"] = ".md"
    acl_roles: list[str] = Field(default_factory=lambda: ["public"])
    doc_id: str | None = Field(
        default=None,
        description="Pass an existing doc_id to trigger Shadow-Version atomic update.",
    )
    chunking_strategy: Literal["parent_child", "fixed"] = "parent_child"


class IngestionJobResponse(BaseModel):
    job_id: str
    kb_id: str
    doc_id: str
    version: int
    status: Literal[
        "PENDING",
        "PARSING",
        "CHUNKING",
        "EMBEDDING",
        "INDEXING",
        "READY",
        "FAILED",
        "DEDUP_SKIPPED",
    ]
    progress_pct: int
    stage_timings_ms: dict[str, float] = Field(default_factory=dict)
    warnings: list[str] = Field(default_factory=list)
    error_message: str = ""
    deduplicated: bool = False
    parent_chunks: int = 0
    child_chunks: int = 0
    created_at: str
    updated_at: str


class DocumentVersionSummary(BaseModel):
    version: int
    file_hash: str
    status: str
    parser_engine: str
    parent_count: int
    child_count: int
    warnings: list[str] = Field(default_factory=list)
    is_active: bool
    created_at: str


class DocumentResponse(BaseModel):
    doc_id: str
    kb_id: str
    title: str
    source_type: str
    file_hash: str
    active_version: int
    latest_version: int
    status: str
    acl_roles: list[str]
    parent_chunk_count: int
    child_chunk_count: int
    warnings: list[str] = Field(default_factory=list)
    created_at: str
    updated_at: str


class ChildChunkView(BaseModel):
    child_id: str
    parent_id: str
    chunk_index: int
    raw_text: str
    contextual_text: str
    section_path: str
    block_type: str
    page_num: int
    bbox: list[float] | None = None
    token_count: int


class ParentChunkView(BaseModel):
    parent_id: str
    doc_id: str
    version: int
    chunk_index: int
    section_path: str
    page_range: str
    raw_text: str
    token_count: int
    children: list[ChildChunkView] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Retrieval, Strategy Switches, Citations & Trace
# ---------------------------------------------------------------------------


class RetrievalStrategyConfig(BaseModel):
    use_dense: bool = True
    use_sparse: bool = True
    use_rerank: bool = True
    use_parent_child: bool = True
    use_query_rewrite: bool = True
    use_semantic_cache: bool = True
    dense_weight: float | None = None
    sparse_weight: float | None = None
    top_k: int = Field(default=5, ge=1, le=12)
    min_score: float = Field(default=0.25, ge=0.0, le=1.0)
    simulate_rerank_failure: bool = False


class ChatRequest(BaseModel):
    kb_id: str
    session_id: str | None = None
    query: str = Field(..., min_length=1, max_length=2000)
    user_roles: list[str] = Field(default_factory=lambda: ["public"])
    strategy: RetrievalStrategyConfig = Field(default_factory=RetrievalStrategyConfig)


class CandidateScoreTrace(BaseModel):
    child_id: str
    parent_id: str
    doc_id: str
    doc_title: str
    section_path: str
    page_num: int
    snippet: str
    dense_rank: int | None = None
    dense_score: float | None = None
    sparse_rank: int | None = None
    sparse_score: float | None = None
    rrf_rank: int | None = None
    rrf_score: float | None = None
    rerank_rank: int | None = None
    rerank_score: float | None = None
    selected: bool = False


class CitationItem(BaseModel):
    index: int
    evidence_id: str
    doc_id: str
    doc_title: str
    parent_id: str
    section_path: str
    page_range: str
    quote_text: str
    full_parent_text: str
    score: float
    matched_child_snippets: list[str] = Field(default_factory=list)
    bbox: list[float] | None = None


class RetrievalTrace(BaseModel):
    trace_id: str
    kb_id: str
    kb_index_epoch: int
    session_id: str
    original_query: str
    intent: Literal["kb_qa", "chitchat", "clarify"]
    standalone_query: str
    sub_queries: list[str] = Field(default_factory=list)
    user_roles: list[str] = Field(default_factory=list)
    cache_hit: bool = False
    rerank_degraded: bool = False
    rerank_error: str = ""
    refused: bool = False
    refusal_reason: str = ""
    dynamic_weights: dict[str, float] = Field(default_factory=dict)
    strategy: RetrievalStrategyConfig
    stage_timings_ms: dict[str, float] = Field(default_factory=dict)
    candidates: list[CandidateScoreTrace] = Field(default_factory=list)
    citations: list[CitationItem] = Field(default_factory=list)
    dropped_invalid_citations: list[str] = Field(default_factory=list)
    context_tokens: int = 0
    ttft_ms: float = 0.0
    total_ms: float = 0.0
    created_at: str = ""


class ChatFeedbackRequest(BaseModel):
    trace_id: str
    rating: Literal["up", "down"]
    reason_tag: Literal[
        "none",
        "missed_retrieval",
        "bad_ranking",
        "chunk_context_lost",
        "hallucination",
        "citation_mismatch",
        "wrong_refusal",
    ] = "none"
    comment: str = ""
    promote_to_eval: bool = False
    expected_answer: str = ""


class ChatFeedbackResponse(BaseModel):
    feedback_id: str
    trace_id: str
    rating: str
    reason_tag: str
    promoted_case_id: str | None = None
    created_at: str


class SessionMessageView(BaseModel):
    message_id: str
    role: Literal["user", "assistant"]
    content: str
    trace_id: str | None = None
    citations: list[CitationItem] = Field(default_factory=list)
    created_at: str


class SessionSummary(BaseModel):
    session_id: str
    kb_id: str
    title: str
    message_count: int
    updated_at: str


# ---------------------------------------------------------------------------
# Offline Evaluation & Ablation Lab
# ---------------------------------------------------------------------------


class EvalCaseCreate(BaseModel):
    kb_id: str
    question: str = Field(..., min_length=1)
    category: Literal["single_hop", "multi_hop", "table_numeric", "unanswerable"] = "single_hop"
    expected_keywords: list[str] = Field(default_factory=list)
    expected_doc_titles: list[str] = Field(default_factory=list)
    reference_answer: str = ""
    should_refuse: bool = False
    user_roles: list[str] = Field(default_factory=lambda: ["public"])
    conversation_history: list[dict[str, str]] = Field(default_factory=list)


class EvalCaseResponse(EvalCaseCreate):
    case_id: str
    source: str = "manual"
    created_at: str


class AblationProfile(BaseModel):
    profile_id: str
    label: str
    description: str
    strategy: RetrievalStrategyConfig


class AblationRunRequest(BaseModel):
    kb_id: str
    case_ids: list[str] | None = None
    profiles: list[AblationProfile] | None = None
    use_llm_judge: bool = False


class EvalCaseResult(BaseModel):
    case_id: str
    question: str
    category: str
    should_refuse: bool
    refused: bool
    hit_at_k: float
    recall_at_k: float
    mrr: float
    ndcg: float
    faithfulness: float
    answer_relevancy: float
    citation_precision: float
    refusal_correct: float
    latency_ms: float
    answer_preview: str
    retrieved_docs: list[str] = Field(default_factory=list)


class AblationProfileResult(BaseModel):
    profile_id: str
    label: str
    description: str
    hit_rate_at_5: float
    recall_at_5: float
    mrr_at_5: float
    ndcg_at_5: float
    faithfulness: float
    answer_relevancy: float
    citation_precision: float
    refusal_accuracy: float
    avg_latency_ms: float
    p95_latency_ms: float
    case_results: list[EvalCaseResult] = Field(default_factory=list)


class AblationRunResponse(BaseModel):
    run_id: str
    kb_id: str
    case_count: int
    judge_mode: str
    profiles: list[AblationProfileResult]
    markdown_report: str
    created_at: str
