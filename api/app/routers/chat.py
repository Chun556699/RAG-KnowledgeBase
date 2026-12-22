"""Chat SSE streaming, session history, white-box retrieval trace & Badcase feedback flywheel."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse

from app.models.schemas import (
    ChatFeedbackRequest,
    ChatFeedbackResponse,
    ChatRequest,
    RetrievalTrace,
    RuntimeProviderConfig,
    SessionMessageView,
    SessionSummary,
)
from app.routers.deps import get_ready_container, parse_byok_header
from app.services.container import ServiceContainer

router = APIRouter(tags=["chat"])


@router.post("/api/chat/stream")
async def stream_chat(
    body: ChatRequest,
    container: ServiceContainer = Depends(get_ready_container),
    byok: RuntimeProviderConfig | None = Depends(parse_byok_header),
) -> StreamingResponse:
    kb = container.store.get_kb(body.kb_id)
    if not kb:
        raise HTTPException(status_code=404, detail="知识库不存在")

    providers = container.resolve_providers(byok, custom_glossary=kb["custom_glossary"])
    generator = container.chat_service.stream_chat(
        req=body,
        llm=providers.llm,
        embedder=providers.embedder,
        reranker=providers.reranker,
    )
    return StreamingResponse(
        generator,
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.get("/api/kbs/{kb_id}/sessions", response_model=list[SessionSummary])
async def list_sessions(
    kb_id: str,
    container: ServiceContainer = Depends(get_ready_container),
) -> list[dict]:
    return container.store.list_sessions(kb_id)


@router.get("/api/sessions/{session_id}/messages", response_model=list[SessionMessageView])
async def get_session_messages(
    session_id: str,
    container: ServiceContainer = Depends(get_ready_container),
) -> list[dict]:
    return container.store.get_session_messages(session_id)


@router.delete("/api/sessions/{session_id}")
async def delete_session(
    session_id: str,
    container: ServiceContainer = Depends(get_ready_container),
) -> dict:
    deleted = container.store.delete_session(session_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="会话不存在")
    return {"deleted": True, "session_id": session_id}


@router.get("/api/traces/{trace_id}", response_model=RetrievalTrace)
async def get_trace(
    trace_id: str,
    container: ServiceContainer = Depends(get_ready_container),
) -> dict:
    trace = container.store.get_trace(trace_id)
    if not trace:
        raise HTTPException(status_code=404, detail="Trace 记录不存在")
    return trace


@router.post("/api/chat/feedback", response_model=ChatFeedbackResponse)
async def submit_feedback(
    body: ChatFeedbackRequest,
    container: ServiceContainer = Depends(get_ready_container),
) -> ChatFeedbackResponse:
    try:
        return container.chat_service.submit_feedback(body)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
