"""FastAPI application entrypoint shared by Vercel Serverless (`api/index.py`) and local/Docker Uvicorn."""

from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.config import get_settings
from app.routers import chat, documents, evaluation, health, kbs, settings as settings_router
from app.services.container import get_container


@asynccontextmanager
async def lifespan(_app: FastAPI):
    container = get_container()
    await container.ensure_demo_seeded()
    yield


def create_app() -> FastAPI:
    cfg = get_settings()
    application = FastAPI(
        title=cfg.app_name,
        version=cfg.app_version,
        docs_url="/api/docs",
        openapi_url="/api/openapi.json",
        lifespan=lifespan,
    )

    application.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @application.exception_handler(Exception)
    async def _unhandled_exception_handler(_req: Request, exc: Exception) -> JSONResponse:
        return JSONResponse(
            status_code=500,
            content={"detail": f"Internal Server Error: {type(exc).__name__}: {exc}"},
        )

    application.include_router(health.router)
    application.include_router(kbs.router)
    application.include_router(documents.router)
    application.include_router(chat.router)
    application.include_router(evaluation.router)
    application.include_router(settings_router.router)
    return application


app = create_app()
