"""Provider configuration, masked status & live connectivity testing."""

from __future__ import annotations

import time

from fastapi import APIRouter, Depends

from app.models.schemas import (
    MaskedProviderConfig,
    ProviderTestRequest,
    ProviderTestResponse,
    RuntimeProviderConfig,
)
from app.routers.deps import get_ready_container, parse_byok_header
from app.services.container import ServiceContainer

router = APIRouter(prefix="/api/settings", tags=["settings"])


@router.get("", response_model=MaskedProviderConfig)
async def get_settings_view(
    container: ServiceContainer = Depends(get_ready_container),
    byok: RuntimeProviderConfig | None = Depends(parse_byok_header),
) -> MaskedProviderConfig:
    return container.get_masked_provider_config(byok)


@router.put("", response_model=MaskedProviderConfig)
async def update_server_settings(
    body: RuntimeProviderConfig,
    container: ServiceContainer = Depends(get_ready_container),
) -> MaskedProviderConfig:
    return container.update_server_provider_config(body)


@router.post("/test", response_model=ProviderTestResponse)
async def test_provider(
    body: ProviderTestRequest,
    container: ServiceContainer = Depends(get_ready_container),
) -> ProviderTestResponse:
    resolved = container.resolve_providers(body.config)
    t0 = time.perf_counter()
    try:
        if body.target == "llm":
            reply = await resolved.llm.chat(
                [{"role": "user", "content": "<user_question>你好，请回复 OK</user_question>"}],
                temperature=0.0,
                max_tokens=32,
            )
            ms = round((time.perf_counter() - t0) * 1000, 2)
            return ProviderTestResponse(
                ok=True,
                target="llm",
                provider=resolved.llm.provider_name,
                model=resolved.llm.model_name,
                latency_ms=ms,
                detail=f"连接成功，响应预览：{reply[:80]}",
            )
        if body.target == "embedding":
            vecs = await resolved.embedder.embed_texts(["VerityRAG 连通性检测"])
            ms = round((time.perf_counter() - t0) * 1000, 2)
            dim = len(vecs[0]) if vecs else 0
            return ProviderTestResponse(
                ok=dim > 0,
                target="embedding",
                provider=resolved.embedder.provider_name,
                model=resolved.embedder.model_name,
                latency_ms=ms,
                detail=f"连接成功，向量维度：{dim}",
            )
        items = await resolved.reranker.rerank(
            "一线城市住宿标准",
            ["一线城市住宿费上限 650 元/晚", "今天天气晴朗"],
            top_n=2,
        )
        ms = round((time.perf_counter() - t0) * 1000, 2)
        top_score = items[0].score if items else 0.0
        return ProviderTestResponse(
            ok=len(items) > 0,
            target="reranker",
            provider=resolved.reranker.provider_name,
            model=resolved.reranker.model_name,
            latency_ms=ms,
            detail=f"连接成功，Top-1 相关性得分：{top_score:.4f}",
        )
    except Exception as exc:
        ms = round((time.perf_counter() - t0) * 1000, 2)
        return ProviderTestResponse(
            ok=False,
            target=body.target,
            provider=getattr(body.config, f"{body.target}_provider", "unknown"),
            model=getattr(body.config, f"{body.target}_model", ""),
            latency_ms=ms,
            detail=f"连接失败：{exc}",
        )
