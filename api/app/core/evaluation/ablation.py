"""Multi-Strategy Ablation Benchmark Runner & Markdown Report Exporter."""

from __future__ import annotations

import time
import uuid

from app.core.evaluation.metrics import (
    compute_heuristic_generation_metrics,
    compute_retrieval_metrics,
    judge_with_llm,
)
from app.core.generation.citations import validate_and_reindex_citations
from app.core.generation.prompt import build_grounded_messages
from app.core.providers.base import EmbeddingClient, LLMClient, RerankerClient
from app.core.retrieval.pipeline import RetrievalPipeline
from app.core.tokenizer import HybridTokenizer
from app.infra.sqlite_store import utc_now
from app.models.schemas import (
    AblationProfile,
    AblationProfileResult,
    AblationRunResponse,
    EvalCaseResult,
    RetrievalStrategyConfig,
)


def default_ablation_profiles() -> list[AblationProfile]:
    """5 progressive ablation strategies proving value of every RAG pipeline layer."""
    return [
        AblationProfile(
            profile_id="exp1_dense_only",
            label="Baseline · 纯向量检索",
            description="仅 Dense 向量召回 + 子块直出，无 BM25 / 重排 / 父子扩展 / 指代消解",
            strategy=RetrievalStrategyConfig(
                use_dense=True,
                use_sparse=False,
                use_rerank=False,
                use_parent_child=False,
                use_query_rewrite=False,
                use_semantic_cache=False,
                top_k=5,
                min_score=0.25,
            ),
        ),
        AblationProfile(
            profile_id="exp2_hybrid_rrf",
            label="+ FTS5 BM25 混合 & RRF",
            description="Dense + 持久化 FTS5 BM25 双路召回 + 动态加权 RRF 融合",
            strategy=RetrievalStrategyConfig(
                use_dense=True,
                use_sparse=True,
                use_rerank=False,
                use_parent_child=False,
                use_query_rewrite=False,
                use_semantic_cache=False,
                top_k=5,
                min_score=0.25,
            ),
        ),
        AblationProfile(
            profile_id="exp3_rerank",
            label="+ Cross-Encoder 精排",
            description="在混合召回基础上增加精排漏斗与双阈值截断",
            strategy=RetrievalStrategyConfig(
                use_dense=True,
                use_sparse=True,
                use_rerank=True,
                use_parent_child=False,
                use_query_rewrite=False,
                use_semantic_cache=False,
                top_k=5,
                min_score=0.25,
            ),
        ),
        AblationProfile(
            profile_id="exp4_parent_child",
            label="+ 父子分块 (Small-to-Big)",
            description="子块高精度召回 -> 归并扩展为完整章节父块注入上下文",
            strategy=RetrievalStrategyConfig(
                use_dense=True,
                use_sparse=True,
                use_rerank=True,
                use_parent_child=True,
                use_query_rewrite=False,
                use_semantic_cache=False,
                top_k=5,
                min_score=0.25,
            ),
        ),
        AblationProfile(
            profile_id="exp5_full_verity",
            label="完整 VerityRAG (+ 指代改写/拆解)",
            description="全链路开启：多轮指代消解 + 多跳拆解 + 混合 RRF + 精排 + 父子上下文",
            strategy=RetrievalStrategyConfig(
                use_dense=True,
                use_sparse=True,
                use_rerank=True,
                use_parent_child=True,
                use_query_rewrite=True,
                use_semantic_cache=False,
                top_k=5,
                min_score=0.25,
            ),
        ),
    ]


def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, int(round((pct / 100.0) * (len(ordered) - 1)))))
    return round(ordered[idx], 2)


def build_markdown_report(
    *,
    kb_name: str,
    case_count: int,
    judge_mode: str,
    results: list[AblationProfileResult],
) -> str:
    lines = [
        f"## VerityRAG 消融实验评测报告 · {kb_name}",
        "",
        f"- **评测样本数**：{case_count} 条（覆盖单跳事实、跨段多跳对比、表格数值、多轮指代、拒答与 RBAC 隔离）",
        f"- **评测模式**：`{judge_mode}`",
        "",
        "| 实验策略 | Hit@5 | Recall@5 | MRR@5 | NDCG@5 | 忠实度 | 答案相关性 | 引用准确率 | 拒答准确率 | 平均延迟 | P95 延迟 |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for p in results:
        lines.append(
            f"| **{p.label}** | {p.hit_rate_at_5*100:.1f}% | {p.recall_at_5*100:.1f}% | "
            f"{p.mrr_at_5:.3f} | {p.ndcg_at_5:.3f} | {p.faithfulness*100:.1f}% | "
            f"{p.answer_relevancy*100:.1f}% | {p.citation_precision*100:.1f}% | "
            f"{p.refusal_accuracy*100:.1f}% | {p.avg_latency_ms:.1f}ms | {p.p95_latency_ms:.1f}ms |"
        )

    if len(results) >= 2:
        base = results[0]
        full = results[-1]
        lines.extend(
            [
                "",
                "### 核心提升结论（Baseline → Full VerityRAG）",
                f"- **Recall@5**：`{base.recall_at_5*100:.1f}%` → **`{full.recall_at_5*100:.1f}%`**（`{(full.recall_at_5 - base.recall_at_5)*100:+.1f} pp`）",
                f"- **MRR@5**：`{base.mrr_at_5:.3f}` → **`{full.mrr_at_5:.3f}`**（`{full.mrr_at_5 - base.mrr_at_5:+.3f}`）",
                f"- **答案相关性**：`{base.answer_relevancy*100:.1f}%` → **`{full.answer_relevancy*100:.1f}%`**（`{(full.answer_relevancy - base.answer_relevancy)*100:+.1f} pp`）",
                f"- **拒答准确率**：`{base.refusal_accuracy*100:.1f}%` → **`{full.refusal_accuracy*100:.1f}%`**",
            ]
        )
    return "\n".join(lines)


async def run_ablation_benchmark(
    *,
    kb_id: str,
    kb_name: str,
    cases: list[dict],
    profiles: list[AblationProfile],
    pipeline: RetrievalPipeline,
    llm: LLMClient,
    embedder: EmbeddingClient,
    reranker: RerankerClient,
    custom_glossary: list[str] | None = None,
    use_llm_judge: bool = False,
) -> AblationRunResponse:
    tokenizer = HybridTokenizer(custom_glossary)
    judge_mode = "llm_judge" if (use_llm_judge and llm.provider_name != "local") else "deterministic_grounded"
    profile_results: list[AblationProfileResult] = []

    for prof in profiles:
        case_results: list[EvalCaseResult] = []
        latencies: list[float] = []

        for case in cases:
            t0 = time.perf_counter()
            ret = await pipeline.run(
                kb_id=kb_id,
                query=case["question"],
                history=case.get("conversation_history", []),
                user_roles=case.get("user_roles", ["public"]),
                strategy=prof.strategy,
                llm=llm,
                embedder=embedder,
                reranker=reranker,
                custom_glossary=custom_glossary,
            )

            refused = len(ret.evidences) == 0
            if refused:
                answer = "当前知识库中未检索到与该问题相关的授权证据，为避免编造事实，无法回答。"
                citations = []
            else:
                messages = build_grounded_messages(
                    question=ret.analysis.standalone_query or case["question"],
                    evidences=ret.evidences,
                    history=case.get("conversation_history", []),
                )
                raw_answer = await llm.chat(messages, temperature=0.0, max_tokens=600)
                validated = validate_and_reindex_citations(raw_answer, ret.evidences)
                answer = validated.rendered_text
                citations = validated.citations

            latency_ms = round((time.perf_counter() - t0) * 1000, 2)
            latencies.append(latency_ms)

            hit, recall, mrr, ndcg = compute_retrieval_metrics(
                evidences=ret.evidences,
                expected_doc_titles=case.get("expected_doc_titles", []),
                expected_keywords=case.get("expected_keywords", []),
                should_refuse=bool(case.get("should_refuse", False)),
            )

            faith, relev, cite_prec, ref_acc = compute_heuristic_generation_metrics(
                question=case["question"],
                answer=answer,
                evidences=ret.evidences,
                citations=citations,
                expected_keywords=case.get("expected_keywords", []),
                should_refuse=bool(case.get("should_refuse", False)),
                refused=refused,
                tokenizer=tokenizer,
            )

            if judge_mode == "llm_judge" and not refused:
                llm_scores = await judge_with_llm(
                    llm=llm,
                    question=case["question"],
                    answer=answer,
                    evidences=ret.evidences,
                    reference_answer=case.get("reference_answer", ""),
                    should_refuse=bool(case.get("should_refuse", False)),
                )
                if llm_scores:
                    faith, relev, cite_prec = llm_scores

            case_results.append(
                EvalCaseResult(
                    case_id=case["case_id"],
                    question=case["question"],
                    category=case["category"],
                    should_refuse=bool(case.get("should_refuse", False)),
                    refused=refused,
                    hit_at_k=hit,
                    recall_at_k=recall,
                    mrr=mrr,
                    ndcg=ndcg,
                    faithfulness=faith,
                    answer_relevancy=relev,
                    citation_precision=cite_prec,
                    refusal_correct=ref_acc,
                    latency_ms=latency_ms,
                    answer_preview=answer[:180],
                    retrieved_docs=list(dict.fromkeys(e.doc_title for e in ret.evidences)),
                )
            )

        n = max(1, len(case_results))
        profile_results.append(
            AblationProfileResult(
                profile_id=prof.profile_id,
                label=prof.label,
                description=prof.description,
                hit_rate_at_5=round(sum(c.hit_at_k for c in case_results) / n, 4),
                recall_at_5=round(sum(c.recall_at_k for c in case_results) / n, 4),
                mrr_at_5=round(sum(c.mrr for c in case_results) / n, 4),
                ndcg_at_5=round(sum(c.ndcg for c in case_results) / n, 4),
                faithfulness=round(sum(c.faithfulness for c in case_results) / n, 4),
                answer_relevancy=round(sum(c.answer_relevancy for c in case_results) / n, 4),
                citation_precision=round(sum(c.citation_precision for c in case_results) / n, 4),
                refusal_accuracy=round(sum(c.refusal_correct for c in case_results) / n, 4),
                avg_latency_ms=round(sum(latencies) / n, 2),
                p95_latency_ms=_percentile(latencies, 95),
                case_results=case_results,
            )
        )

    report = build_markdown_report(
        kb_name=kb_name,
        case_count=len(cases),
        judge_mode=judge_mode,
        results=profile_results,
    )
    return AblationRunResponse(
        run_id=f"run_{uuid.uuid4().hex[:10]}",
        kb_id=kb_id,
        case_count=len(cases),
        judge_mode=judge_mode,
        profiles=profile_results,
        markdown_report=report,
        created_at=utc_now(),
    )
