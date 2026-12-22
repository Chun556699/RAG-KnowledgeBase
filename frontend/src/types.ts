export interface HealthStatus {
  status: string;
  app: string;
  version: string;
  runtime: 'vercel_serverless' | 'persistent_server';
  vector_backend: string;
  sparse_backend: string;
  llm_active: string;
  embedding_active: string;
  reranker_active: string;
  kb_count: number;
  total_docs: number;
  total_child_chunks: number;
}

export interface RuntimeProviderConfig {
  llm_provider: 'local' | 'openai_compatible';
  llm_base_url: string;
  llm_api_key: string;
  llm_model: string;
  embedding_provider: 'local' | 'openai_compatible';
  embedding_base_url: string;
  embedding_api_key: string;
  embedding_model: string;
  reranker_provider: 'local' | 'openai_compatible';
  reranker_base_url: string;
  reranker_api_key: string;
  reranker_model: string;
  reranker_timeout_ms: number;
}

export interface MaskedProviderConfig {
  llm_provider: string;
  llm_base_url: string;
  llm_api_key_masked: string;
  llm_model: string;
  embedding_provider: string;
  embedding_base_url: string;
  embedding_api_key_masked: string;
  embedding_model: string;
  reranker_provider: string;
  reranker_base_url: string;
  reranker_api_key_masked: string;
  reranker_model: string;
  reranker_timeout_ms: number;
  is_vercel: boolean;
  vector_backend: string;
}

export interface ProviderTestResponse {
  ok: boolean;
  target: string;
  provider: string;
  model: string;
  latency_ms: number;
  detail: string;
}

export interface KnowledgeBase {
  kb_id: string;
  name: string;
  description: string;
  index_epoch: number;
  default_acl_roles: string[];
  custom_glossary: string[];
  doc_count: number;
  parent_chunk_count: number;
  child_chunk_count: number;
  created_at: string;
  updated_at: string;
}

export interface DocumentItem {
  doc_id: string;
  kb_id: string;
  title: string;
  source_type: string;
  file_hash: string;
  active_version: number;
  latest_version: number;
  status: string;
  acl_roles: string[];
  parent_chunk_count: number;
  child_chunk_count: number;
  warnings: string[];
  created_at: string;
  updated_at: string;
}

export interface DocumentVersionSummary {
  version: number;
  file_hash: string;
  status: string;
  parser_engine: string;
  parent_count: number;
  child_count: number;
  warnings: string[];
  is_active: boolean;
  created_at: string;
}

export interface IngestionJob {
  job_id: string;
  kb_id: string;
  doc_id: string;
  version: number;
  status:
    | 'PENDING'
    | 'PARSING'
    | 'CHUNKING'
    | 'EMBEDDING'
    | 'INDEXING'
    | 'READY'
    | 'FAILED'
    | 'DEDUP_SKIPPED';
  progress_pct: number;
  stage_timings_ms: Record<string, number>;
  warnings: string[];
  error_message: string;
  deduplicated: boolean;
  parent_chunks: number;
  child_chunks: number;
  created_at: string;
  updated_at: string;
}

export interface ChildChunkView {
  child_id: string;
  parent_id: string;
  chunk_index: number;
  raw_text: string;
  contextual_text: string;
  section_path: string;
  block_type: string;
  page_num: number;
  bbox: number[] | null;
  token_count: number;
}

export interface ParentChunkView {
  parent_id: string;
  doc_id: string;
  version: number;
  chunk_index: number;
  section_path: string;
  page_range: string;
  raw_text: string;
  token_count: number;
  children: ChildChunkView[];
}

export interface RetrievalStrategyConfig {
  use_dense: boolean;
  use_sparse: boolean;
  use_rerank: boolean;
  use_parent_child: boolean;
  use_query_rewrite: boolean;
  use_semantic_cache: boolean;
  top_k: number;
  min_score: number;
  simulate_rerank_failure: boolean;
}

export interface CandidateScoreTrace {
  child_id: string;
  parent_id: string;
  doc_id: string;
  doc_title: string;
  section_path: string;
  page_num: number;
  snippet: string;
  dense_rank: number | null;
  dense_score: number | null;
  sparse_rank: number | null;
  sparse_score: number | null;
  rrf_rank: number | null;
  rrf_score: number | null;
  rerank_rank: number | null;
  rerank_score: number | null;
  selected: boolean;
}

export interface CitationItem {
  index: number;
  evidence_id: string;
  doc_id: string;
  doc_title: string;
  parent_id: string;
  section_path: string;
  page_range: string;
  quote_text: string;
  full_parent_text: string;
  score: number;
  matched_child_snippets: string[];
  bbox: number[] | null;
}

export interface RetrievalTrace {
  trace_id: string;
  kb_id: string;
  kb_index_epoch: number;
  session_id: string;
  original_query: string;
  intent: 'kb_qa' | 'chitchat' | 'clarify';
  standalone_query: string;
  sub_queries: string[];
  user_roles: string[];
  cache_hit: boolean;
  rerank_degraded: boolean;
  rerank_error: string;
  refused: boolean;
  refusal_reason: string;
  dynamic_weights: Record<string, number>;
  strategy: RetrievalStrategyConfig;
  stage_timings_ms: Record<string, number>;
  candidates: CandidateScoreTrace[];
  citations: CitationItem[];
  dropped_invalid_citations: string[];
  context_tokens: number;
  ttft_ms: number;
  total_ms: number;
  created_at: string;
}

export interface SessionSummary {
  session_id: string;
  kb_id: string;
  title: string;
  message_count: number;
  updated_at: string;
}

export interface ChatMessage {
  message_id: string;
  role: 'user' | 'assistant';
  content: string;
  trace_id?: string | null;
  citations: CitationItem[];
  trace?: RetrievalTrace;
  created_at: string;
}

export interface EvalCase {
  case_id: string;
  kb_id: string;
  question: string;
  category: 'single_hop' | 'multi_hop' | 'table_numeric' | 'unanswerable';
  expected_keywords: string[];
  expected_doc_titles: string[];
  reference_answer: string;
  should_refuse: boolean;
  user_roles: string[];
  conversation_history: Array<{ role: string; content: string }>;
  source: string;
  created_at: string;
}

export interface EvalCaseResult {
  case_id: string;
  question: string;
  category: string;
  should_refuse: boolean;
  refused: boolean;
  hit_at_k: number;
  recall_at_k: number;
  mrr: number;
  ndcg: number;
  faithfulness: number;
  answer_relevancy: number;
  citation_precision: number;
  refusal_correct: number;
  latency_ms: number;
  answer_preview: string;
  retrieved_docs: string[];
}

export interface AblationProfileResult {
  profile_id: string;
  label: string;
  description: string;
  hit_rate_at_5: number;
  recall_at_5: number;
  mrr_at_5: number;
  ndcg_at_5: number;
  faithfulness: number;
  answer_relevancy: number;
  citation_precision: number;
  refusal_accuracy: number;
  avg_latency_ms: number;
  p95_latency_ms: number;
  case_results: EvalCaseResult[];
}

export interface AblationRun {
  run_id: string;
  kb_id: string;
  case_count: number;
  judge_mode: string;
  profiles: AblationProfileResult[];
  markdown_report: string;
  created_at: string;
}
