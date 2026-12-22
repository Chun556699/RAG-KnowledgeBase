"""End-to-end white-box Hybrid Retrieval Pipeline with RBAC Pre-filtering & Reranker Circuit Breaker."""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field

from app.core.providers.base import EmbeddingClient, LLMClient, RerankerClient
from app.core.retrieval.fusion import (
    SelectedEvidence,
    aggregate_and_budget_evidences,
    weighted_rrf_fuse,
)
from app.core.retrieval.query_understanding import QueryAnalysis, analyze_query
from app.core.tokenizer import HybridTokenizer
from app.infra.sqlite_store import SQLiteStore
from app.infra.vector_store import VectorStore
from app.models.schemas import CandidateScoreTrace, RetrievalStrategyConfig


@dataclass
class RetrievalPipelineResult:
    analysis: QueryAnalysis
    evidences: list[SelectedEvidence] = field(default_factory=list)
    candidates_trace: list[CandidateScoreTrace] = field(default_factory=list)
    dynamic_weights: dict[str, float] = field(default_factory=dict)
    stage_timings_ms: dict[str, float] = field(default_factory=dict)
    dense_hit_count: int = 0
    sparse_hit_count: int = 0
    rerank_degraded: bool = False
    rerank_error: str = ""
    query_vector: list[float] = field(default_factory=list)
    context_tokens: int = 0


class RetrievalPipeline:
    """Coordinates query understanding, pre-filtered Dense+Sparse recall, RRF, rerank, and expansion."""

    def __init__(
        self,
        *,
        store: SQLiteStore,
        vector_store: VectorStore,
        max_context_tokens: int = 3600,
        dense_top_k: int = 24,
        sparse_top_k: int = 24,
        rerank_top_n: int = 12,
        relative_dropoff_ratio: float = 0.38,
    ) -> None:
        self.store = store
        self.vector_store = vector_store
        self.max_context_tokens = max_context_tokens
        self.dense_top_k = dense_top_k
        self.sparse_top_k = sparse_top_k
        self.rerank_top_n = rerank_top_n
        self.relative_dropoff_ratio = relative_dropoff_ratio

    async def run(
        self,
        *,
        kb_id: str,
        query: str,
        history: list[dict[str, str]],
        user_roles: list[str],
        strategy: RetrievalStrategyConfig,
        llm: LLMClient,
        embedder: EmbeddingClient,
        reranker: RerankerClient,
        custom_glossary: list[str] | None = None,
    ) -> RetrievalPipelineResult:
        timings: dict[str, float] = {}
        tokenizer = HybridTokenizer(custom_glossary)

        # Stage 1: Query Understanding (Multi-turn rewrite + Intent routing + Multi-hop decomposition)
        t0 = time.perf_counter()
        analysis = await analyze_query(
            query=query,
            history=history,
            llm=llm,
            enable_rewrite=strategy.use_query_rewrite,
        )
        timings["query_understanding_ms"] = round((time.perf_counter() - t0) * 1000, 2)

        if analysis.intent != "kb_qa":
            return RetrievalPipelineResult(analysis=analysis, stage_timings_ms=timings)

        sub_queries = analysis.sub_queries or [analysis.standalone_query or query]

        # Resolve active document versions allowed for this user's ACL roles (Pre-filter source of truth)
        active_doc_versions = self.store.get_active_doc_versions(kb_id, user_roles)
        if not active_doc_versions:
            return RetrievalPipelineResult(analysis=analysis, stage_timings_ms=timings)

        # Stage 2: Embed standalone & sub-queries (always embed standalone_query for semantic cache too)
        t_emb = time.perf_counter()
        embed_inputs = list(sub_queries)
        if analysis.standalone_query not in embed_inputs:
            embed_inputs.insert(0, analysis.standalone_query)
        vectors = await embedder.embed_texts(embed_inputs)
        vec_map = dict(zip(embed_inputs, vectors))
        primary_vec = vec_map.get(analysis.standalone_query, vectors[0] if vectors else [])
        timings["query_embed_ms"] = round((time.perf_counter() - t_emb) * 1000, 2)

        # Stage 3: Concurrent Dense (VectorStore) + Sparse (SQLite FTS5 BM25) recall with strict Pre-filtering
        t_ret = time.perf_counter()
        dense_merged: dict[str, float] = {}
        sparse_merged: dict[str, float] = {}

        async def _recall_one(sq: str) -> tuple[list[tuple[str, float]], list[tuple[str, float]]]:
            d_hits: list[tuple[str, float]] = []
            s_hits: list[tuple[str, float]] = []
            if strategy.use_dense:
                d_hits = await self.vector_store.search(
                    kb_id=kb_id,
                    query_vector=vec_map[sq],
                    allowed_roles=user_roles,
                    active_doc_versions=active_doc_versions,
                    top_k=self.dense_top_k,
                )
            if strategy.use_sparse:
                fts_q = tokenizer.to_fts_query(sq)
                s_hits = self.store.search_fts5(
                    kb_id=kb_id,
                    fts_query=fts_q,
                    allowed_roles=user_roles,
                    top_k=self.sparse_top_k,
                )
            return d_hits, s_hits

        recall_results = await asyncio.gather(*(_recall_one(sq) for sq in sub_queries))
        for d_hits, s_hits in recall_results:
            for cid, sc in d_hits:
                if sc > dense_merged.get(cid, -1.0):
                    dense_merged[cid] = sc
            for cid, sc in s_hits:
                if sc > sparse_merged.get(cid, -1.0):
                    sparse_merged[cid] = sc

        dense_list = sorted(dense_merged.items(), key=lambda x: x[1], reverse=True)[: self.dense_top_k]
        sparse_list = sorted(sparse_merged.items(), key=lambda x: x[1], reverse=True)[: self.sparse_top_k]
        timings["hybrid_recall_ms"] = round((time.perf_counter() - t_ret) * 1000, 2)

        # Stage 4: Dynamic Weighted RRF Fusion
        rec_dw, rec_sw = tokenizer.recommend_rrf_weights(analysis.standalone_query)
        dw = strategy.dense_weight if strategy.dense_weight is not None else (rec_dw if strategy.use_dense else 0.0)
        sw = strategy.sparse_weight if strategy.sparse_weight is not None else (rec_sw if strategy.use_sparse else 0.0)
        if dw + sw <= 0:
            dw, sw = 1.0, 0.0

        fused = weighted_rrf_fuse(
            dense_hits=dense_list,
            sparse_hits=sparse_list,
            dense_weight=dw,
            sparse_weight=sw,
        )
        top_for_hydrate = fused[: max(self.rerank_top_n, strategy.top_k * 3)]
        hydrated = self.store.fetch_children_with_parents([c.child_id for c in top_for_hydrate])

        # Stage 5: Cross-Encoder Rerank with Circuit-Breaker Graceful Degradation
        rerank_degraded = False
        rerank_error = ""
        ranked = list(top_for_hydrate)

        if strategy.use_rerank and top_for_hydrate:
            t_rr = time.perf_counter()
            rr_pool = [c for c in top_for_hydrate[: self.rerank_top_n] if c.child_id in hydrated]
            rr_docs = [hydrated[c.child_id]["child_ctx"] for c in rr_pool]
            try:
                if strategy.simulate_rerank_failure:
                    raise TimeoutError("Simulated Cross-Encoder reranker timeout (>1800ms)")
                rr_items = await reranker.rerank(
                    analysis.standalone_query,
                    rr_docs,
                    top_n=len(rr_docs),
                )
                reordered = []
                for rank_pos, item in enumerate(rr_items, start=1):
                    cand = rr_pool[item.index]
                    cand.rerank_score = item.score
                    cand.rerank_rank = rank_pos
                    reordered.append(cand)
                ranked = reordered
            except Exception as exc:
                # Circuit-breaker fallback: seamlessly revert to RRF order without failing the request
                rerank_degraded = True
                rerank_error = str(exc)
                ranked = top_for_hydrate
            timings["rerank_ms"] = round((time.perf_counter() - t_rr) * 1000, 2)
        else:
            timings["rerank_ms"] = 0.0

        # Stage 6: Parent-Chunk Aggregation + Dual-Threshold Cutoff + Context Budget Packing
        t_agg = time.perf_counter()
        evidences, selected_child_ids = aggregate_and_budget_evidences(
            ranked_candidates=ranked,
            hydrated=hydrated,
            use_parent_child=strategy.use_parent_child,
            top_k=strategy.top_k,
            min_score=strategy.min_score,
            relative_dropoff_ratio=self.relative_dropoff_ratio,
            max_context_tokens=self.max_context_tokens,
        )
        timings["parent_aggregate_ms"] = round((time.perf_counter() - t_agg) * 1000, 2)

        # Build White-Box Candidate Trace (top 12 candidates showing rank jump from RRF -> Rerank)
        trace_candidates: list[CandidateScoreTrace] = []
        for cand in ranked[:12]:
            meta = hydrated.get(cand.child_id)
            if not meta:
                continue
            trace_candidates.append(
                CandidateScoreTrace(
                    child_id=cand.child_id,
                    parent_id=meta["parent_id"],
                    doc_id=meta["doc_id"],
                    doc_title=meta["doc_title"],
                    section_path=meta["child_section"],
                    page_num=meta["page_num"],
                    snippet=meta["child_raw"][:180],
                    dense_rank=cand.dense_rank,
                    dense_score=cand.dense_score,
                    sparse_rank=cand.sparse_rank,
                    sparse_score=cand.sparse_score,
                    rrf_rank=cand.rrf_rank,
                    rrf_score=cand.rrf_score,
                    rerank_rank=cand.rerank_rank,
                    rerank_score=cand.rerank_score,
                    selected=cand.child_id in selected_child_ids,
                )
            )

        return RetrievalPipelineResult(
            analysis=analysis,
            evidences=evidences,
            candidates_trace=trace_candidates,
            dynamic_weights={"dense": round(dw, 3), "sparse": round(sw, 3)},
            stage_timings_ms=timings,
            dense_hit_count=len(dense_list),
            sparse_hit_count=len(sparse_list),
            rerank_degraded=rerank_degraded,
            rerank_error=rerank_error,
            query_vector=primary_vec,
            context_tokens=sum(e.token_count for e in evidences),
        )
