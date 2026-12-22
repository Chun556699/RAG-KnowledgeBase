"""Health & runtime telemetry endpoint."""

from __future__ import annotations

from fastapi import APIRouter, Depends

from app.models.schemas import RuntimeProviderConfig
from app.routers.deps import get_ready_container, parse_byok_header
from app.services.container import ServiceContainer

router = APIRouter(tags=["health"])


@router.get("/api/health")
@router.get("/health")
async def health(
    container: ServiceContainer = Depends(get_ready_container),
    byok: RuntimeProviderConfig | None = Depends(parse_byok_header),
) -> dict:
    kbs = container.store.list_kbs()
    resolved = container.resolve_providers(byok)
    return {
        "status": "ok",
        "app": container.settings.app_name,
        "version": container.settings.app_version,
        "runtime": "vercel_serverless" if container.settings.is_vercel else "persistent_server",
        "vector_backend": container.vector_store.backend_name,
        "sparse_backend": "sqlite_fts5_bm25",
        "llm_active": f"{resolved.llm.provider_name}/{resolved.llm.model_name}",
        "embedding_active": f"{resolved.embedder.provider_name}/{resolved.embedder.model_name}",
        "reranker_active": f"{resolved.reranker.provider_name}/{resolved.reranker.model_name}",
        "kb_count": len(kbs),
        "total_docs": sum(k["doc_count"] for k in kbs),
        "total_child_chunks": sum(k["child_chunk_count"] for k in kbs),
    }
