"""Offline Evaluation Dataset CRUD, Multi-Strategy Ablation Runner & Markdown Export."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import PlainTextResponse

from app.core.evaluation.ablation import default_ablation_profiles
from app.models.schemas import (
    AblationProfile,
    AblationRunRequest,
    AblationRunResponse,
    EvalCaseCreate,
    EvalCaseResponse,
    RuntimeProviderConfig,
)
from app.routers.deps import get_ready_container, parse_byok_header
from app.services.container import ServiceContainer

router = APIRouter(tags=["evaluation"])


@router.get("/api/eval/profiles", response_model=list[AblationProfile])
async def list_ablation_profiles() -> list[AblationProfile]:
    return default_ablation_profiles()


@router.get("/api/kbs/{kb_id}/eval/cases", response_model=list[EvalCaseResponse])
async def list_eval_cases(
    kb_id: str,
    container: ServiceContainer = Depends(get_ready_container),
) -> list[dict]:
    return container.store.list_eval_cases(kb_id)


@router.post("/api/kbs/{kb_id}/eval/cases", response_model=EvalCaseResponse, status_code=201)
async def create_eval_case(
    kb_id: str,
    body: EvalCaseCreate,
    container: ServiceContainer = Depends(get_ready_container),
) -> dict:
    if not container.store.get_kb(kb_id):
        raise HTTPException(status_code=404, detail="知识库不存在")
    payload = body.model_dump()
    payload["kb_id"] = kb_id
    return container.store.create_eval_case(payload, source="manual")


@router.delete("/api/eval/cases/{case_id}")
async def delete_eval_case(
    case_id: str,
    container: ServiceContainer = Depends(get_ready_container),
) -> dict:
    if not container.store.delete_eval_case(case_id):
        raise HTTPException(status_code=404, detail="评测用例不存在")
    return {"deleted": True, "case_id": case_id}


@router.post("/api/eval/ablation", response_model=AblationRunResponse)
async def run_ablation(
    body: AblationRunRequest,
    container: ServiceContainer = Depends(get_ready_container),
    byok: RuntimeProviderConfig | None = Depends(parse_byok_header),
) -> AblationRunResponse:
    kb = container.store.get_kb(body.kb_id)
    if not kb:
        raise HTTPException(status_code=404, detail="知识库不存在")
    providers = container.resolve_providers(byok, custom_glossary=kb["custom_glossary"])
    try:
        return await container.eval_service.run_ablation(
            req=body,
            llm=providers.llm,
            embedder=providers.embedder,
            reranker=providers.reranker,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/api/kbs/{kb_id}/eval/runs", response_model=list[AblationRunResponse])
async def list_ablation_runs(
    kb_id: str,
    container: ServiceContainer = Depends(get_ready_container),
) -> list[dict]:
    return container.store.list_ablation_runs(kb_id)


@router.get("/api/eval/runs/{run_id}/report", response_class=PlainTextResponse)
async def export_ablation_markdown(
    run_id: str,
    container: ServiceContainer = Depends(get_ready_container),
) -> str:
    run = container.store.get_ablation_run(run_id)
    if not run:
        raise HTTPException(status_code=404, detail="评测记录不存在")
    return str(run["markdown_report"])
