"""Tests for RBAC Pre-filtering, Reranker Circuit Breaker, Citation Validator & Epoch Semantic Cache."""

from __future__ import annotations

import pytest

from app.core.generation.citations import validate_and_reindex_citations
from app.core.retrieval.fusion import SelectedEvidence
from app.infra.seed_data import SHOWCASE_KB_ID
from app.models.schemas import RetrievalStrategyConfig
from app.services.container import ServiceContainer


@pytest.mark.asyncio
async def test_rbac_prefiltering_isolates_confidential_documents(
    seeded_container: ServiceContainer,
) -> None:
    c = seeded_container
    await c.ensure_demo_seeded()
    providers = c.resolve_providers()
    strat = RetrievalStrategyConfig()

    # Public role MUST NEVER see the HR-only compensation document
    res_public = await c.pipeline.run(
        kb_id=SHOWCASE_KB_ID,
        query="S 级绩效员工的年终奖发放系数是多少个月？",
        history=[],
        user_roles=["public"],
        strategy=strat,
        llm=providers.llm,
        embedder=providers.embedder,
        reranker=providers.reranker,
    )
    assert len(res_public.evidences) == 0
    assert all("薪酬激励机密方案" not in cand.doc_title for cand in res_public.candidates_trace)

    # HR role retrieves the confidential document cleanly
    res_hr = await c.pipeline.run(
        kb_id=SHOWCASE_KB_ID,
        query="S 级绩效员工的年终奖发放系数是多少个月？",
        history=[],
        user_roles=["hr"],
        strategy=strat,
        llm=providers.llm,
        embedder=providers.embedder,
        reranker=providers.reranker,
    )
    assert len(res_hr.evidences) >= 1
    assert any("薪酬激励机密方案" in ev.doc_title for ev in res_hr.evidences)


@pytest.mark.asyncio
async def test_reranker_circuit_breaker_gracefully_degrades_to_rrf(
    seeded_container: ServiceContainer,
) -> None:
    c = seeded_container
    await c.ensure_demo_seeded()
    providers = c.resolve_providers()
    strat = RetrievalStrategyConfig(simulate_rerank_failure=True)

    res = await c.pipeline.run(
        kb_id=SHOWCASE_KB_ID,
        query="错误码 ERR-5032 是什么原因？",
        history=[],
        user_roles=["public"],
        strategy=strat,
        llm=providers.llm,
        embedder=providers.embedder,
        reranker=providers.reranker,
    )
    assert res.rerank_degraded is True
    assert "timeout" in res.rerank_error.lower()
    assert len(res.evidences) >= 1
    assert any("ERR-5032" in ev.context_text for ev in res.evidences)


def test_citation_validator_strips_hallucinated_tags_and_reindexes() -> None:
    evidences = [
        SelectedEvidence(
            evidence_id="C1",
            parent_id="p1",
            doc_id="d1",
            doc_title="DocA.md",
            section_path="S1",
            page_range="P1",
            context_text="A",
            full_parent_text="A",
            best_child_snippet="A",
            score=0.9,
        ),
        SelectedEvidence(
            evidence_id="C2",
            parent_id="p2",
            doc_id="d2",
            doc_title="DocB.md",
            section_path="S2",
            page_range="P2",
            context_text="B",
            full_parent_text="B",
            best_child_snippet="B",
            score=0.8,
        ),
    ]
    # Model cites C2 first, then hallucinates C7, then cites C1
    raw = "根据政策[C2]，并且编造来源[C7]，详见规定[C1]。"
    out = validate_and_reindex_citations(raw, evidences)
    assert out.rendered_text == "根据政策[1]，并且编造来源，详见规定[2]。"
    assert out.dropped_invalid_citations == ["[C7]"]
    assert [ci.index for ci in out.citations] == [1, 2]
    assert out.citations[0].doc_title == "DocB.md"
    assert out.citations[1].doc_title == "DocA.md"


@pytest.mark.asyncio
async def test_epoch_semantic_cache_invalidates_on_epoch_bump_and_isolates_roles(
    seeded_container: ServiceContainer,
) -> None:
    c = seeded_container
    await c.ensure_demo_seeded()
    kb = c.store.get_kb(SHOWCASE_KB_ID)
    assert kb is not None
    epoch1 = kb["index_epoch"]
    strat = RetrievalStrategyConfig()
    q_vec = [0.5, 0.5, 0.5, 0.5]

    c.semantic_cache.put(
        kb_id=SHOWCASE_KB_ID,
        index_epoch=epoch1,
        user_roles=["hr"],
        strategy=strat,
        model_sig="local",
        standalone_query="S 级年终奖是多少？",
        query_vector=q_vec,
        answer_text="4.5 个月 [1]",
        citations=[],
        trace_snapshot={},
    )

    # Same epoch + same role -> HIT
    hit = c.semantic_cache.lookup(
        kb_id=SHOWCASE_KB_ID,
        index_epoch=epoch1,
        user_roles=["hr"],
        strategy=strat,
        model_sig="local",
        query_vector=q_vec,
    )
    assert hit is not None and hit.answer_text == "4.5 个月 [1]"

    # Different role (`public`) -> MISS (ACL cache isolation!)
    miss_role = c.semantic_cache.lookup(
        kb_id=SHOWCASE_KB_ID,
        index_epoch=epoch1,
        user_roles=["public"],
        strategy=strat,
        model_sig="local",
        query_vector=q_vec,
    )
    assert miss_role is None

    # Bump epoch (simulating KB doc mutation) -> instant MISS
    epoch2 = c.store.bump_kb_epoch(SHOWCASE_KB_ID)
    miss_epoch = c.semantic_cache.lookup(
        kb_id=SHOWCASE_KB_ID,
        index_epoch=epoch2,
        user_roles=["hr"],
        strategy=strat,
        model_sig="local",
        query_vector=q_vec,
    )
    assert miss_epoch is None
