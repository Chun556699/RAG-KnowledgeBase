"""Document ingestion, Shadow-Version history/rollback, RBAC updates, jobs & chunk inspector."""

from __future__ import annotations

import json

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from pydantic import BaseModel

from app.models.schemas import (
    DocumentResponse,
    DocumentVersionSummary,
    IngestionJobResponse,
    ParentChunkView,
    RuntimeProviderConfig,
    TextIngestRequest,
)
from app.routers.deps import get_ready_container, parse_byok_header
from app.services.container import ServiceContainer

router = APIRouter(tags=["documents"])

ALLOWED_EXTENSIONS = (".pdf", ".docx", ".md", ".markdown", ".txt")
MAX_UPLOAD_BYTES = 12 * 1024 * 1024  # 12 MB safety bound (Vercel payload friendly)


class UpdateAclRequest(BaseModel):
    acl_roles: list[str]


@router.get("/api/kbs/{kb_id}/documents", response_model=list[DocumentResponse])
async def list_documents(
    kb_id: str,
    container: ServiceContainer = Depends(get_ready_container),
) -> list[dict]:
    if not container.store.get_kb(kb_id):
        raise HTTPException(status_code=404, detail="知识库不存在")
    return container.store.list_documents(kb_id)


@router.post("/api/kbs/{kb_id}/documents/upload", response_model=IngestionJobResponse)
async def upload_document(
    kb_id: str,
    file: UploadFile = File(...),
    title: str | None = Form(default=None),
    acl_roles: str = Form(default='["public"]'),
    doc_id: str | None = Form(default=None),
    chunking_strategy: str = Form(default="parent_child"),
    sync: bool | None = Query(default=None),
    container: ServiceContainer = Depends(get_ready_container),
    byok: RuntimeProviderConfig | None = Depends(parse_byok_header),
) -> dict:
    kb = container.store.get_kb(kb_id)
    if not kb:
        raise HTTPException(status_code=404, detail="知识库不存在")

    filename = file.filename or "document.txt"
    if not filename.lower().endswith(ALLOWED_EXTENSIONS):
        raise HTTPException(
            status_code=400,
            detail=f"不支持的文件格式，仅支持: {', '.join(ALLOWED_EXTENSIONS)}",
        )
    raw = await file.read()
    if not raw:
        raise HTTPException(status_code=400, detail="上传文件内容为空")
    if len(raw) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="文件超过 12MB 大小限制")

    try:
        parsed_roles = json.loads(acl_roles)
        if not isinstance(parsed_roles, list):
            parsed_roles = [str(parsed_roles)]
    except json.JSONDecodeError:
        parsed_roles = [r.strip() for r in acl_roles.split(",") if r.strip()] or ["public"]

    providers = container.resolve_providers(byok, custom_glossary=kb["custom_glossary"])
    return await container.ingestion_service.ingest_bytes(
        kb_id=kb_id,
        filename=filename,
        raw_bytes=raw,
        embedder=providers.embedder,
        title=title or filename,
        acl_roles=parsed_roles,
        doc_id=doc_id or None,
        chunking_strategy=chunking_strategy,
        sync=sync,
    )


@router.post("/api/kbs/{kb_id}/documents/text", response_model=IngestionJobResponse)
async def ingest_text_document(
    kb_id: str,
    body: TextIngestRequest,
    sync: bool | None = Query(default=None),
    container: ServiceContainer = Depends(get_ready_container),
    byok: RuntimeProviderConfig | None = Depends(parse_byok_header),
) -> dict:
    kb = container.store.get_kb(kb_id)
    if not kb:
        raise HTTPException(status_code=404, detail="知识库不存在")

    filename = body.title if body.title.endswith((".md", ".txt")) else f"{body.title}{body.file_ext}"
    providers = container.resolve_providers(byok, custom_glossary=kb["custom_glossary"])
    return await container.ingestion_service.ingest_bytes(
        kb_id=kb_id,
        filename=filename,
        raw_bytes=body.content.encode("utf-8"),
        embedder=providers.embedder,
        title=filename,
        acl_roles=body.acl_roles,
        doc_id=body.doc_id,
        chunking_strategy=body.chunking_strategy,
        sync=sync,
    )


@router.get("/api/kbs/{kb_id}/jobs", response_model=list[IngestionJobResponse])
async def list_jobs(
    kb_id: str,
    container: ServiceContainer = Depends(get_ready_container),
) -> list[dict]:
    return container.store.list_jobs(kb_id)


@router.get("/api/jobs/{job_id}", response_model=IngestionJobResponse)
async def get_job(
    job_id: str,
    container: ServiceContainer = Depends(get_ready_container),
) -> dict:
    job = container.store.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="摄取任务不存在")
    return job


@router.get("/api/documents/{doc_id}/versions", response_model=list[DocumentVersionSummary])
async def list_versions(
    doc_id: str,
    container: ServiceContainer = Depends(get_ready_container),
) -> list[dict]:
    if not container.store.get_document(doc_id):
        raise HTTPException(status_code=404, detail="文档不存在")
    return container.store.list_document_versions(doc_id)


@router.post("/api/documents/{doc_id}/rollback/{version}", response_model=DocumentResponse)
async def rollback_version(
    doc_id: str,
    version: int,
    container: ServiceContainer = Depends(get_ready_container),
) -> dict:
    updated = container.store.rollback_document_version(doc_id, version)
    if not updated:
        raise HTTPException(status_code=404, detail="指定文档版本不存在或未就绪")
    return updated


@router.patch("/api/documents/{doc_id}/acl", response_model=DocumentResponse)
async def update_acl(
    doc_id: str,
    body: UpdateAclRequest,
    container: ServiceContainer = Depends(get_ready_container),
) -> dict:
    updated = container.store.update_document_acl(doc_id, body.acl_roles)
    if not updated:
        raise HTTPException(status_code=404, detail="文档不存在")
    return updated


@router.get("/api/documents/{doc_id}/chunks", response_model=list[ParentChunkView])
async def inspect_chunks(
    doc_id: str,
    version: int | None = Query(default=None),
    container: ServiceContainer = Depends(get_ready_container),
) -> list[dict]:
    if not container.store.get_document(doc_id):
        raise HTTPException(status_code=404, detail="文档不存在")
    return container.store.get_document_chunks(doc_id, version=version)


@router.delete("/api/documents/{doc_id}")
async def delete_document(
    doc_id: str,
    container: ServiceContainer = Depends(get_ready_container),
) -> dict:
    await container.vector_store.delete_document(doc_id)
    kb_id = container.store.delete_document(doc_id)
    if not kb_id:
        raise HTTPException(status_code=404, detail="文档不存在")
    return {"deleted": True, "doc_id": doc_id, "kb_id": kb_id}
