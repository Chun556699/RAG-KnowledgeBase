"""Provider Protocol definitions for LLM, Embedding, and Reranker clients."""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Protocol


@dataclass
class RerankItem:
    index: int
    score: float


class EmbeddingClient(Protocol):
    provider_name: str
    model_name: str

    async def embed_texts(self, texts: list[str]) -> list[list[float]]: ...


class RerankerClient(Protocol):
    provider_name: str
    model_name: str

    async def rerank(
        self,
        query: str,
        documents: list[str],
        *,
        top_n: int | None = None,
    ) -> list[RerankItem]: ...


class LLMClient(Protocol):
    provider_name: str
    model_name: str

    async def chat(
        self,
        messages: list[dict[str, str]],
        *,
        temperature: float = 0.2,
        max_tokens: int = 1200,
    ) -> str: ...

    async def stream_chat(
        self,
        messages: list[dict[str, str]],
        *,
        temperature: float = 0.2,
        max_tokens: int = 1200,
    ) -> AsyncIterator[str]: ...
