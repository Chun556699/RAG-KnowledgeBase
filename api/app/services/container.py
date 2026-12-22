"""Dependency Injection Container, Runtime Provider Resolver & Cold-Start Auto-Seeder."""

from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass
from pathlib import Path

from app.config import Settings, get_settings
from app.core.cache.semantic_cache import EpochSemanticCache
from app.core.providers.base import EmbeddingClient, LLMClient, RerankerClient
from app.core.providers.local_engine import (
    LocalCrossEncoderReranker,
    LocalDeterministicEmbedder,
    LocalGroundedLLM,
)
from app.core.providers.openai_compat import (
    OpenAICompatibleEmbedder,
    OpenAICompatibleLLM,
    OpenAICompatibleReranker,
)
from app.core.retrieval.pipeline import RetrievalPipeline
from app.infra.seed_data import (
    SEED_DOCUMENTS,
    SEED_EVAL_CASES,
    SHOWCASE_GLOSSARY,
    SHOWCASE_KB_DESC,
    SHOWCASE_KB_ID,
    SHOWCASE_KB_NAME,
)
from app.infra.sqlite_store import SQLiteStore
from app.infra.vector_store import QdrantVectorStore, SQLiteVectorStore, VectorStore
from app.models.schemas import MaskedProviderConfig, RuntimeProviderConfig
from app.services.chat_service import ChatService
from app.services.eval_service import EvalService
from app.services.ingestion_service import IngestionService


def mask_secret(key: str) -> str:
    cleaned = (key or "").strip()
    if not cleaned:
        return ""
    if len(cleaned) <= 8:
        return "*" * len(cleaned)
    return f"{cleaned[:4]}••••{cleaned[-4:]}"


@dataclass
class ResolvedProviders:
    config: RuntimeProviderConfig
    llm: LLMClient
    embedder: EmbeddingClient
    reranker: RerankerClient


class ServiceContainer:
    """Single Composition Root shared across FastAPI routers & tests."""

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()
        self.store = SQLiteStore(self.settings.sqlite_path)
        self.vector_store: VectorStore = self._build_vector_store()
        self.semantic_cache = EpochSemanticCache(
            self.store,
            similarity_threshold=self.settings.semantic_cache_threshold,
        )
        self.pipeline = RetrievalPipeline(
            store=self.store,
            vector_store=self.vector_store,
            max_context_tokens=self.settings.max_context_tokens,
            dense_top_k=self.settings.dense_top_k,
            sparse_top_k=self.settings.sparse_top_k,
            rerank_top_n=self.settings.rerank_top_n,
            relative_dropoff_ratio=self.settings.relative_dropoff_ratio,
        )
        self.ingestion_service = IngestionService(
            settings=self.settings,
            store=self.store,
            vector_store=self.vector_store,
        )
        self.chat_service = ChatService(
            store=self.store,
            pipeline=self.pipeline,
            semantic_cache=self.semantic_cache,
        )
        self.eval_service = EvalService(store=self.store, pipeline=self.pipeline)
        self._runtime_cfg_path: Path = self.settings.resolved_data_dir / "runtime_providers.json"
        self._server_provider_cfg: RuntimeProviderConfig = self._load_server_provider_config()
        self._seed_lock = asyncio.Lock()
        self._seeded = False

    def _build_vector_store(self) -> VectorStore:
        if self.settings.active_vector_backend == "qdrant":
            return QdrantVectorStore(
                url=self.settings.qdrant_url,
                api_key=self.settings.qdrant_api_key,
                collection=self.settings.qdrant_collection,
            )
        return SQLiteVectorStore(self.store)

    def _load_server_provider_config(self) -> RuntimeProviderConfig:
        base = RuntimeProviderConfig(
            llm_provider="openai_compatible"
            if (self.settings.llm_provider == "openai_compatible" and self.settings.llm_api_key)
            else "local",
            llm_base_url=self.settings.llm_base_url,
            llm_api_key=self.settings.llm_api_key,
            llm_model=self.settings.llm_model,
            embedding_provider="openai_compatible"
            if (self.settings.embedding_provider == "openai_compatible" and self.settings.embedding_api_key)
            else "local",
            embedding_base_url=self.settings.embedding_base_url,
            embedding_api_key=self.settings.embedding_api_key,
            embedding_model=self.settings.embedding_model,
            reranker_provider="openai_compatible"
            if (self.settings.reranker_provider == "openai_compatible" and self.settings.reranker_api_key)
            else "local",
            reranker_base_url=self.settings.reranker_base_url,
            reranker_api_key=self.settings.reranker_api_key,
            reranker_model=self.settings.reranker_model,
            reranker_timeout_ms=self.settings.reranker_timeout_ms,
        )
        if not self.settings.is_vercel and self._runtime_cfg_path.exists():
            try:
                saved = json.loads(self._runtime_cfg_path.read_text(encoding="utf-8"))
                return RuntimeProviderConfig(**{**base.model_dump(), **saved})
            except Exception:
                return base
        return base

    def update_server_provider_config(self, cfg: RuntimeProviderConfig) -> MaskedProviderConfig:
        # Preserve existing secret if user leaves field blank while keeping openai_compatible
        merged = cfg.model_copy()
        if not merged.llm_api_key and merged.llm_provider == "openai_compatible":
            merged.llm_api_key = self._server_provider_cfg.llm_api_key
        if not merged.embedding_api_key and merged.embedding_provider == "openai_compatible":
            merged.embedding_api_key = self._server_provider_cfg.embedding_api_key
        if not merged.reranker_api_key and merged.reranker_provider == "openai_compatible":
            merged.reranker_api_key = self._server_provider_cfg.reranker_api_key

        self._server_provider_cfg = merged
        if not self.settings.is_vercel:
            self._runtime_cfg_path.write_text(
                json.dumps(merged.model_dump(), ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        return self.get_masked_provider_config(merged)

    def get_masked_provider_config(
        self, override: RuntimeProviderConfig | None = None
    ) -> MaskedProviderConfig:
        cfg = self._merge_override(override)
        return MaskedProviderConfig(
            llm_provider=cfg.llm_provider,
            llm_base_url=cfg.llm_base_url,
            llm_api_key_masked=mask_secret(cfg.llm_api_key),
            llm_model=cfg.llm_model,
            embedding_provider=cfg.embedding_provider,
            embedding_base_url=cfg.embedding_base_url,
            embedding_api_key_masked=mask_secret(cfg.embedding_api_key),
            embedding_model=cfg.embedding_model,
            reranker_provider=cfg.reranker_provider,
            reranker_base_url=cfg.reranker_base_url,
            reranker_api_key_masked=mask_secret(cfg.reranker_api_key),
            reranker_model=cfg.reranker_model,
            reranker_timeout_ms=cfg.reranker_timeout_ms,
            is_vercel=self.settings.is_vercel,
            vector_backend=self.vector_store.backend_name,
        )

    def _merge_override(self, override: RuntimeProviderConfig | None) -> RuntimeProviderConfig:
        base = self._server_provider_cfg
        if override is None:
            return base
        return RuntimeProviderConfig(
            llm_provider=override.llm_provider,
            llm_base_url=override.llm_base_url or base.llm_base_url,
            llm_api_key=override.llm_api_key or base.llm_api_key,
            llm_model=override.llm_model or base.llm_model,
            embedding_provider=override.embedding_provider,
            embedding_base_url=override.embedding_base_url or base.embedding_base_url,
            embedding_api_key=override.embedding_api_key or base.embedding_api_key,
            embedding_model=override.embedding_model or base.embedding_model,
            reranker_provider=override.reranker_provider,
            reranker_base_url=override.reranker_base_url or base.reranker_base_url,
            reranker_api_key=override.reranker_api_key or base.reranker_api_key,
            reranker_model=override.reranker_model or base.reranker_model,
            reranker_timeout_ms=override.reranker_timeout_ms or base.reranker_timeout_ms,
        )

    def resolve_providers(
        self,
        override: RuntimeProviderConfig | None = None,
        *,
        custom_glossary: list[str] | None = None,
    ) -> ResolvedProviders:
        cfg = self._merge_override(override)

        if cfg.llm_provider == "openai_compatible" and cfg.llm_api_key:
            llm: LLMClient = OpenAICompatibleLLM(
                base_url=cfg.llm_base_url,
                api_key=cfg.llm_api_key,
                model=cfg.llm_model,
                timeout_s=self.settings.llm_timeout_s,
            )
        else:
            llm = LocalGroundedLLM(custom_glossary=custom_glossary)

        if cfg.embedding_provider == "openai_compatible" and cfg.embedding_api_key:
            embedder: EmbeddingClient = OpenAICompatibleEmbedder(
                base_url=cfg.embedding_base_url,
                api_key=cfg.embedding_api_key,
                model=cfg.embedding_model,
                timeout_s=self.settings.embedding_timeout_s,
            )
        else:
            embedder = LocalDeterministicEmbedder(
                dim=self.settings.embedding_dim,
                custom_glossary=custom_glossary,
            )

        if cfg.reranker_provider == "openai_compatible" and cfg.reranker_api_key:
            reranker: RerankerClient = OpenAICompatibleReranker(
                base_url=cfg.reranker_base_url,
                api_key=cfg.reranker_api_key,
                model=cfg.reranker_model,
                timeout_ms=cfg.reranker_timeout_ms,
            )
        else:
            reranker = LocalCrossEncoderReranker(custom_glossary=custom_glossary)

        return ResolvedProviders(config=cfg, llm=llm, embedder=embedder, reranker=reranker)

    async def ensure_demo_seeded(self) -> None:
        """Idempotently seed the showcase enterprise KB on empty DB (including Vercel cold start)."""
        if self._seeded or not self.settings.auto_seed_demo:
            return
        async with self._seed_lock:
            if self._seeded:
                return
            existing_kbs = self.store.list_kbs()
            if existing_kbs:
                self._seeded = True
                return

            self.store.create_kb(
                kb_id=SHOWCASE_KB_ID,
                name=SHOWCASE_KB_NAME,
                description=SHOWCASE_KB_DESC,
                default_acl_roles=["public", "employee"],
                custom_glossary=SHOWCASE_GLOSSARY,
            )
            embedder = LocalDeterministicEmbedder(
                dim=self.settings.embedding_dim,
                custom_glossary=SHOWCASE_GLOSSARY,
            )
            for doc in SEED_DOCUMENTS:
                await self.ingestion_service.ingest_bytes(
                    kb_id=SHOWCASE_KB_ID,
                    filename=doc["title"],
                    raw_bytes=doc["content"].encode("utf-8"),
                    embedder=embedder,
                    title=doc["title"],
                    acl_roles=doc["acl_roles"],
                    sync=True,
                )
            for case in SEED_EVAL_CASES:
                self.store.create_eval_case(
                    {**case, "kb_id": SHOWCASE_KB_ID},
                    source="builtin_benchmark",
                )
            self._seeded = True


_container: ServiceContainer | None = None


def get_container() -> ServiceContainer:
    global _container
    if _container is None:
        _container = ServiceContainer()
    return _container


def reset_container(settings: Settings | None = None) -> ServiceContainer:
    global _container
    _container = ServiceContainer(settings)
    return _container
