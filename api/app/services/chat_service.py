"""End-to-end Chat & SSE White-Box Trace Service with Epoch Cache & Badcase Flywheel."""

from __future__ import annotations

import asyncio
import json
import time
import uuid
from collections.abc import AsyncIterator

from app.core.cache.semantic_cache import EpochSemanticCache
from app.core.generation.citations import validate_and_reindex_citations
from app.core.generation.prompt import build_chitchat_messages, build_grounded_messages
from app.core.providers.base import EmbeddingClient, LLMClient, RerankerClient
from app.core.retrieval.pipeline import RetrievalPipeline
from app.infra.sqlite_store import SQLiteStore, utc_now
from app.models.schemas import (
    ChatFeedbackRequest,
    ChatFeedbackResponse,
    ChatRequest,
    CitationItem,
    RetrievalTrace,
)


def _sse(event: str, payload: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"


class ChatService:
    def __init__(
        self,
        *,
        store: SQLiteStore,
        pipeline: RetrievalPipeline,
        semantic_cache: EpochSemanticCache,
    ) -> None:
        self.store = store
        self.pipeline = pipeline
        self.semantic_cache = semantic_cache

    async def stream_chat(
        self,
        *,
        req: ChatRequest,
        llm: LLMClient,
        embedder: EmbeddingClient,
        reranker: RerankerClient,
    ) -> AsyncIterator[str]:
        t_start = time.perf_counter()
        kb = self.store.get_kb(req.kb_id)
        if not kb:
            yield _sse("error", {"message": f"知识库不存在: {req.kb_id}"})
            return

        session_id = self.store.ensure_session(req.kb_id, req.session_id, req.query)
        history = self.store.get_session_messages(session_id, limit=12)
        self.store.add_message(session_id=session_id, role="user", content=req.query)

        trace_id = f"tr_{uuid.uuid4().hex[:12]}"
        kb_epoch = int(kb["index_epoch"])
        model_sig = f"{llm.provider_name}:{llm.model_name}|{embedder.model_name}"

        yield _sse(
            "session",
            {
                "session_id": session_id,
                "trace_id": trace_id,
                "kb_index_epoch": kb_epoch,
                "llm_model": f"{llm.provider_name}/{llm.model_name}",
            },
        )

        # Run Query Understanding + Hybrid Retrieval Pipeline
        ret = await self.pipeline.run(
            kb_id=req.kb_id,
            query=req.query,
            history=[{"role": m["role"], "content": m["content"]} for m in history],
            user_roles=req.user_roles,
            strategy=req.strategy,
            llm=llm,
            embedder=embedder,
            reranker=reranker,
            custom_glossary=kb["custom_glossary"],
        )

        yield _sse(
            "stage",
            {
                "step": "rewrite",
                "intent": ret.analysis.intent,
                "standalone_query": ret.analysis.standalone_query,
                "sub_queries": ret.analysis.sub_queries,
                "rewritten": ret.analysis.rewritten,
                "ms": ret.stage_timings_ms.get("query_understanding_ms", 0.0),
            },
        )

        # Case A: Chitchat / Clarify routing (skip RAG retrieval completely)
        if ret.analysis.intent in ("chitchat", "clarify"):
            ttft_ms = 0.0
            full_text = ""
            if ret.analysis.intent == "clarify":
                full_text = "您的问题信息较少，请补充具体想查询的制度、错误码或架构模块名称，我将立即为您检索原文依据。"
                yield _sse("token", {"delta": full_text})
                ttft_ms = round((time.perf_counter() - t_start) * 1000, 2)
            else:
                messages = build_chitchat_messages(req.query)
                first = True
                async for chunk in llm.stream_chat(messages, temperature=0.3, max_tokens=400):
                    if first:
                        ttft_ms = round((time.perf_counter() - t_start) * 1000, 2)
                        first = False
                    full_text += chunk
                    yield _sse("token", {"delta": chunk})

            total_ms = round((time.perf_counter() - t_start) * 1000, 2)
            trace = RetrievalTrace(
                trace_id=trace_id,
                kb_id=req.kb_id,
                kb_index_epoch=kb_epoch,
                session_id=session_id,
                original_query=req.query,
                intent=ret.analysis.intent,
                standalone_query=ret.analysis.standalone_query,
                sub_queries=[],
                user_roles=req.user_roles,
                strategy=req.strategy,
                stage_timings_ms=ret.stage_timings_ms,
                ttft_ms=ttft_ms,
                total_ms=total_ms,
                created_at=utc_now(),
            )
            self.store.save_trace(trace_id, req.kb_id, session_id, trace.model_dump())
            self.store.add_message(
                session_id=session_id,
                role="assistant",
                content=full_text,
                trace_id=trace_id,
                citations=[],
            )
            yield _sse(
                "final",
                {
                    "rendered_text": full_text,
                    "citations": [],
                    "trace": trace.model_dump(),
                },
            )
            yield _sse("done", {"trace_id": trace_id})
            return

        # Case B: Epoch-Aware Semantic Cache Lookup (bound to kb_index_epoch + acl_hash + strategy_hash)
        if req.strategy.use_semantic_cache and ret.query_vector:
            t_cache = time.perf_counter()
            cache_hit = self.semantic_cache.lookup(
                kb_id=req.kb_id,
                index_epoch=kb_epoch,
                user_roles=req.user_roles,
                strategy=req.strategy,
                model_sig=model_sig,
                query_vector=ret.query_vector,
            )
            ret.stage_timings_ms["cache_lookup_ms"] = round((time.perf_counter() - t_cache) * 1000, 2)
            if cache_hit:
                yield _sse(
                    "stage",
                    {
                        "step": "cache",
                        "cache_hit": True,
                        "similarity": cache_hit.similarity,
                        "kb_index_epoch": kb_epoch,
                        "ms": ret.stage_timings_ms["cache_lookup_ms"],
                    },
                )
                ttft_ms = round((time.perf_counter() - t_start) * 1000, 2)
                # Stream cached answer quickly for smooth UX
                ans = cache_hit.answer_text
                for i in range(0, len(ans), 36):
                    yield _sse("token", {"delta": ans[i : i + 36]})
                    await asyncio.sleep(0.005)
                total_ms = round((time.perf_counter() - t_start) * 1000, 2)
                snap = dict(cache_hit.trace_snapshot)
                snap.update(
                    {
                        "trace_id": trace_id,
                        "session_id": session_id,
                        "original_query": req.query,
                        "cache_hit": True,
                        "kb_index_epoch": kb_epoch,
                        "ttft_ms": ttft_ms,
                        "total_ms": total_ms,
                        "created_at": utc_now(),
                    }
                )
                self.store.save_trace(trace_id, req.kb_id, session_id, snap)
                self.store.add_message(
                    session_id=session_id,
                    role="assistant",
                    content=ans,
                    trace_id=trace_id,
                    citations=cache_hit.citations,
                )
                yield _sse(
                    "final",
                    {
                        "rendered_text": ans,
                        "citations": cache_hit.citations,
                        "trace": snap,
                    },
                )
                yield _sse("done", {"trace_id": trace_id})
                return

        # Emit Retrieval & Rerank Telemetry Stages
        yield _sse(
            "stage",
            {
                "step": "retrieval",
                "dense_hits": ret.dense_hit_count,
                "sparse_hits": ret.sparse_hit_count,
                "weights": ret.dynamic_weights,
                "cache_hit": False,
                "ms": ret.stage_timings_ms.get("hybrid_recall_ms", 0.0),
            },
        )
        yield _sse(
            "stage",
            {
                "step": "rerank",
                "kept": len(ret.evidences),
                "degraded": ret.rerank_degraded,
                "error": ret.rerank_error,
                "context_tokens": ret.context_tokens,
                "ms": ret.stage_timings_ms.get("rerank_ms", 0.0),
            },
        )

        # Case C: Low-Confidence / RBAC-Filtered Honest Refusal
        if not ret.evidences:
            refusal_text = (
                "当前知识库（基于您当前的角色权限范围）未检索到满足相关性阈值的有效原文依据。\n\n"
                "为防止幻觉编造，系统已触发**低置信度拒答保护**。你可以尝试：\n"
                "- 检查顶部「当前角色权限」切换器（例如部分薪酬机密文档仅授权 `hr` / `admin` 查阅）；\n"
                "- 更换更明确的关键词，或在「知识库中心」上传相关文档。"
            )
            ttft_ms = round((time.perf_counter() - t_start) * 1000, 2)
            yield _sse("token", {"delta": refusal_text})
            total_ms = round((time.perf_counter() - t_start) * 1000, 2)
            trace = RetrievalTrace(
                trace_id=trace_id,
                kb_id=req.kb_id,
                kb_index_epoch=kb_epoch,
                session_id=session_id,
                original_query=req.query,
                intent="kb_qa",
                standalone_query=ret.analysis.standalone_query,
                sub_queries=ret.analysis.sub_queries,
                user_roles=req.user_roles,
                cache_hit=False,
                rerank_degraded=ret.rerank_degraded,
                rerank_error=ret.rerank_error,
                refused=True,
                refusal_reason="无满足权限前置过滤与相关性双阈值的证据片段",
                dynamic_weights=ret.dynamic_weights,
                strategy=req.strategy,
                stage_timings_ms=ret.stage_timings_ms,
                candidates=ret.candidates_trace,
                citations=[],
                context_tokens=0,
                ttft_ms=ttft_ms,
                total_ms=total_ms,
                created_at=utc_now(),
            )
            self.store.save_trace(trace_id, req.kb_id, session_id, trace.model_dump())
            self.store.add_message(
                session_id=session_id,
                role="assistant",
                content=refusal_text,
                trace_id=trace_id,
                citations=[],
            )
            yield _sse(
                "final",
                {
                    "rendered_text": refusal_text,
                    "citations": [],
                    "trace": trace.model_dump(),
                },
            )
            yield _sse("done", {"trace_id": trace_id})
            return

        # Case D: Evidence-Grounded Streaming Generation + Post-Generation Citation Validation
        messages = build_grounded_messages(
            question=ret.analysis.standalone_query or req.query,
            evidences=ret.evidences,
            history=[{"role": m["role"], "content": m["content"]} for m in history],
        )
        t_gen = time.perf_counter()
        raw_answer = ""
        ttft_ms = 0.0
        first_tok = True
        try:
            async for delta in llm.stream_chat(messages, temperature=0.15, max_tokens=1100):
                if first_tok:
                    ttft_ms = round((time.perf_counter() - t_start) * 1000, 2)
                    first_tok = False
                raw_answer += delta
                yield _sse("token", {"delta": delta})
        except Exception as exc:
            yield _sse("error", {"message": f"模型生成调用失败：{exc}"})
            return

        ret.stage_timings_ms["generation_ms"] = round((time.perf_counter() - t_gen) * 1000, 2)

        # Validate & re-index inline citations ([C1] -> [1], drop hallucinated indices)
        validated = validate_and_reindex_citations(raw_answer, ret.evidences)
        citations_dicts = [c.model_dump() for c in validated.citations]
        total_ms = round((time.perf_counter() - t_start) * 1000, 2)

        trace = RetrievalTrace(
            trace_id=trace_id,
            kb_id=req.kb_id,
            kb_index_epoch=kb_epoch,
            session_id=session_id,
            original_query=req.query,
            intent="kb_qa",
            standalone_query=ret.analysis.standalone_query,
            sub_queries=ret.analysis.sub_queries,
            user_roles=req.user_roles,
            cache_hit=False,
            rerank_degraded=ret.rerank_degraded,
            rerank_error=ret.rerank_error,
            refused=False,
            dynamic_weights=ret.dynamic_weights,
            strategy=req.strategy,
            stage_timings_ms=ret.stage_timings_ms,
            candidates=ret.candidates_trace,
            citations=validated.citations,
            dropped_invalid_citations=validated.dropped_invalid_citations,
            context_tokens=ret.context_tokens,
            ttft_ms=ttft_ms,
            total_ms=total_ms,
            created_at=utc_now(),
        )
        trace_dict = trace.model_dump()
        self.store.save_trace(trace_id, req.kb_id, session_id, trace_dict)
        self.store.add_message(
            session_id=session_id,
            role="assistant",
            content=validated.rendered_text,
            trace_id=trace_id,
            citations=citations_dicts,
        )

        # Populate Epoch-Aware Semantic Cache (only for clean non-degraded grounded answers)
        if req.strategy.use_semantic_cache and not ret.rerank_degraded and ret.query_vector:
            self.semantic_cache.put(
                kb_id=req.kb_id,
                index_epoch=kb_epoch,
                user_roles=req.user_roles,
                strategy=req.strategy,
                model_sig=model_sig,
                standalone_query=ret.analysis.standalone_query,
                query_vector=ret.query_vector,
                answer_text=validated.rendered_text,
                citations=citations_dicts,
                trace_snapshot=trace_dict,
            )

        yield _sse(
            "final",
            {
                "rendered_text": validated.rendered_text,
                "citations": citations_dicts,
                "dropped_invalid_citations": validated.dropped_invalid_citations,
                "trace": trace_dict,
            },
        )
        yield _sse("done", {"trace_id": trace_id})

    def submit_feedback(self, req: ChatFeedbackRequest) -> ChatFeedbackResponse:
        trace = self.store.get_trace(req.trace_id)
        if not trace:
            raise ValueError(f"Trace 不存在: {req.trace_id}")

        promoted_case_id: str | None = None
        if req.promote_to_eval:
            should_refuse = req.reason_tag == "wrong_refusal" and not trace.get("refused", False)
            expected_docs = list(
                dict.fromkeys(c["doc_title"] for c in trace.get("citations", []) if c.get("doc_title"))
            )
            created_case = self.store.create_eval_case(
                {
                    "kb_id": trace["kb_id"],
                    "question": trace["original_query"],
                    "category": "unanswerable" if should_refuse else "single_hop",
                    "expected_doc_titles": [] if should_refuse else expected_docs,
                    "expected_keywords": [],
                    "reference_answer": req.expected_answer or req.comment,
                    "should_refuse": should_refuse,
                    "user_roles": trace.get("user_roles", ["public"]),
                },
                source=f"badcase:{req.reason_tag}",
            )
            promoted_case_id = created_case["case_id"]

        saved = self.store.save_feedback(
            trace_id=req.trace_id,
            rating=req.rating,
            reason_tag=req.reason_tag,
            comment=req.comment,
            promoted_case_id=promoted_case_id,
        )
        return ChatFeedbackResponse(**saved)
