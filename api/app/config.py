"""Application configuration with Vercel Serverless & Docker auto-adaptation."""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


def _clean_env(value: str | None) -> str:
    """Treat present-but-empty env vars identically to unset (common on Vercel UI)."""
    return (value or "").strip()


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "VerityRAG · Production RAG Knowledge Base"
    app_version: str = "2.0.0"
    app_env: str = Field(default="development")

    # Storage & Deployment
    data_dir: str = Field(default="")
    auto_seed_demo: bool = Field(default=True)
    vector_backend: str = Field(default="sqlite")  # sqlite | qdrant
    qdrant_url: str = Field(default="")
    qdrant_api_key: str = Field(default="")
    qdrant_collection: str = Field(default="verity_rag_chunks")

    # Provider defaults (overridable per-request via BYOK headers)
    llm_provider: str = Field(default="local")  # local | openai_compatible
    llm_base_url: str = Field(default="https://api.deepseek.com/v1")
    llm_api_key: str = Field(default="")
    llm_model: str = Field(default="deepseek-chat")
    llm_timeout_s: float = Field(default=45.0)

    embedding_provider: str = Field(default="local")  # local | openai_compatible
    embedding_base_url: str = Field(default="https://api.siliconflow.cn/v1")
    embedding_api_key: str = Field(default="")
    embedding_model: str = Field(default="BAAI/bge-m3")
    embedding_dim: int = Field(default=384)
    embedding_timeout_s: float = Field(default=20.0)

    reranker_provider: str = Field(default="local")  # local | openai_compatible
    reranker_base_url: str = Field(default="https://api.siliconflow.cn/v1")
    reranker_api_key: str = Field(default="")
    reranker_model: str = Field(default="BAAI/bge-reranker-v2-m3")
    reranker_timeout_ms: int = Field(default=1800)

    # Retrieval & Cache defaults
    semantic_cache_enabled: bool = Field(default=True)
    semantic_cache_threshold: float = Field(default=0.95)
    max_context_tokens: int = Field(default=3600)
    dense_top_k: int = Field(default=24)
    sparse_top_k: int = Field(default=24)
    rerank_top_n: int = Field(default=12)
    final_top_k: int = Field(default=5)
    min_relevance_score: float = Field(default=0.18)
    relative_dropoff_ratio: float = Field(default=0.38)

    @field_validator(
        "data_dir",
        "qdrant_url",
        "qdrant_api_key",
        "llm_base_url",
        "llm_api_key",
        "llm_model",
        "embedding_base_url",
        "embedding_api_key",
        "embedding_model",
        "reranker_base_url",
        "reranker_api_key",
        "reranker_model",
        mode="before",
    )
    @classmethod
    def _strip_empty(cls, v: object) -> str:
        return _clean_env(str(v) if v is not None else "")

    @property
    def is_vercel(self) -> bool:
        return bool(os.getenv("VERCEL")) or bool(os.getenv("VERCEL_ENV"))

    @property
    def resolved_data_dir(self) -> Path:
        if self.data_dir:
            p = Path(self.data_dir)
        elif self.is_vercel:
            p = Path("/tmp/verity_rag_data")
        else:
            p = Path(__file__).resolve().parents[2] / "data"
        p.mkdir(parents=True, exist_ok=True)
        return p

    @property
    def sqlite_path(self) -> Path:
        return self.resolved_data_dir / "verity_rag.db"

    @property
    def uploads_dir(self) -> Path:
        p = self.resolved_data_dir / "uploads"
        p.mkdir(parents=True, exist_ok=True)
        return p

    @property
    def active_vector_backend(self) -> str:
        if self.vector_backend.lower() == "qdrant" and self.qdrant_url:
            return "qdrant"
        return "sqlite"


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
