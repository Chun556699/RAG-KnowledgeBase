"""Knowledge Base CRUD & multi-tenant metadata endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException

from app.models.schemas import KnowledgeBaseCreate, KnowledgeBaseResponse, KnowledgeBaseUpdate
from app.routers.deps import get_ready_container
from app.services.container import ServiceContainer

router = APIRouter(prefix="/api/kbs", tags=["knowledge-bases"])


@router.get("", response_model=list[KnowledgeBaseResponse])
async def list_kbs(container: ServiceContainer = Depends(get_ready_container)) -> list[dict]:
    return container.store.list_kbs()


@router.post("", response_model=KnowledgeBaseResponse, status_code=201)
async def create_kb(
    body: KnowledgeBaseCreate,
    container: ServiceContainer = Depends(get_ready_container),
) -> dict:
    return container.store.create_kb(
        name=body.name,
        description=body.description,
        default_acl_roles=body.default_acl_roles,
        custom_glossary=body.custom_glossary,
    )


@router.get("/{kb_id}", response_model=KnowledgeBaseResponse)
async def get_kb(kb_id: str, container: ServiceContainer = Depends(get_ready_container)) -> dict:
    kb = container.store.get_kb(kb_id)
    if not kb:
        raise HTTPException(status_code=404, detail="知识库不存在")
    return kb


@router.patch("/{kb_id}", response_model=KnowledgeBaseResponse)
async def update_kb(
    kb_id: str,
    body: KnowledgeBaseUpdate,
    container: ServiceContainer = Depends(get_ready_container),
) -> dict:
    kb = container.store.update_kb(
        kb_id,
        name=body.name,
        description=body.description,
        default_acl_roles=body.default_acl_roles,
        custom_glossary=body.custom_glossary,
    )
    if not kb:
        raise HTTPException(status_code=404, detail="知识库不存在")
    return kb


@router.delete("/{kb_id}")
async def delete_kb(kb_id: str, container: ServiceContainer = Depends(get_ready_container)) -> dict:
    await container.vector_store.delete_kb(kb_id)
    deleted = container.store.delete_kb(kb_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="知识库不存在")
    return {"deleted": True, "kb_id": kb_id}
