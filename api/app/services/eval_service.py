"""Evaluation & Ablation Experiment Service."""

from __future__ import annotations

from app.core.evaluation.ablation import default_ablation_profiles, run_ablation_benchmark
from app.core.providers.base import EmbeddingClient, LLMClient, RerankerClient
from app.core.retrieval.pipeline import RetrievalPipeline
from app.infra.sqlite_store import SQLiteStore
from app.models.schemas import AblationRunRequest, AblationRunResponse


class EvalService:
    def __init__(self, *, store: SQLiteStore, pipeline: RetrievalPipeline) -> None:
        self.store = store
        self.pipeline = pipeline

    async def run_ablation(
        self,
        *,
        req: AblationRunRequest,
        llm: LLMClient,
        embedder: EmbeddingClient,
        reranker: RerankerClient,
    ) -> AblationRunResponse:
        kb = self.store.get_kb(req.kb_id)
        if not kb:
            raise ValueError(f"知识库不存在: {req.kb_id}")

        all_cases = self.store.list_eval_cases(req.kb_id)
        if req.case_ids:
            id_set = set(req.case_ids)
            cases = [c for c in all_cases if c["case_id"] in id_set]
        else:
            cases = all_cases

        if not cases:
            raise ValueError("当前知识库尚无评测用例，请先添加评测样本。")

        profiles = req.profiles or default_ablation_profiles()
        result = await run_ablation_benchmark(
            kb_id=req.kb_id,
            kb_name=kb["name"],
            cases=cases,
            profiles=profiles,
            pipeline=self.pipeline,
            llm=llm,
            embedder=embedder,
            reranker=reranker,
            custom_glossary=kb["custom_glossary"],
            use_llm_judge=req.use_llm_judge,
        )
        self.store.save_ablation_run(result.model_dump())
        return result
