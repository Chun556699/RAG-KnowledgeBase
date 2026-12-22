"""OpenAI-compatible async HTTP clients for LLM, Embeddings, and Cross-Encoder Rerankers.

Compatible with DeepSeek, SiliconFlow (bge-m3 / bge-reranker-v2-m3), Qwen DashScope,
OpenAI, Moonshot, MiMo, vLLM, and Ollama OpenAI endpoints without heavy SDK bloat.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator

import httpx

from app.core.providers.base import RerankItem


class OpenAICompatibleLLM:
    provider_name = "openai_compatible"

    def __init__(
        self,
        *,
        base_url: str,
        api_key: str,
        model: str,
        timeout_s: float = 45.0,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model_name = model
        self.timeout_s = timeout_s

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }

    async def chat(
        self,
        messages: list[dict[str, str]],
        *,
        temperature: float = 0.2,
        max_tokens: int = 1200,
    ) -> str:
        payload = {
            "model": self.model_name,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "stream": False,
        }
        async with httpx.AsyncClient(timeout=self.timeout_s) as client:
            resp = await client.post(
                f"{self.base_url}/chat/completions",
                headers=self._headers(),
                json=payload,
            )
            resp.raise_for_status()
            data = resp.json()
            return str(data["choices"][0]["message"]["content"] or "")

    async def stream_chat(
        self,
        messages: list[dict[str, str]],
        *,
        temperature: float = 0.2,
        max_tokens: int = 1200,
    ) -> AsyncIterator[str]:
        payload = {
            "model": self.model_name,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "stream": True,
        }
        async with httpx.AsyncClient(timeout=self.timeout_s) as client:
            async with client.stream(
                "POST",
                f"{self.base_url}/chat/completions",
                headers=self._headers(),
                json=payload,
            ) as resp:
                resp.raise_for_status()
                async for line in resp.aiter_lines():
                    if not line or not line.startswith("data:"):
                        continue
                    data_str = line[5:].strip()
                    if data_str == "[DONE]":
                        break
                    try:
                        chunk = json.loads(data_str)
                        delta = chunk["choices"][0].get("delta", {}).get("content")
                        if delta:
                            yield str(delta)
                    except (json.JSONDecodeError, KeyError, IndexError):
                        continue


class OpenAICompatibleEmbedder:
    provider_name = "openai_compatible"

    def __init__(
        self,
        *,
        base_url: str,
        api_key: str,
        model: str,
        timeout_s: float = 20.0,
        batch_size: int = 24,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model_name = model
        self.timeout_s = timeout_s
        self.batch_size = batch_size

    async def embed_texts(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        all_vectors: list[list[float]] = []
        async with httpx.AsyncClient(timeout=self.timeout_s) as client:
            for i in range(0, len(texts), self.batch_size):
                batch = texts[i : i + self.batch_size]
                resp = await client.post(
                    f"{self.base_url}/embeddings",
                    headers=headers,
                    json={"model": self.model_name, "input": batch},
                )
                resp.raise_for_status()
                data = resp.json().get("data", [])
                data.sort(key=lambda item: int(item.get("index", 0)))
                for item in data:
                    all_vectors.append([float(v) for v in item["embedding"]])
        return all_vectors


class OpenAICompatibleReranker:
    """SiliconFlow / Jina / Cohere compatible `/rerank` HTTP client with tight timeout."""

    provider_name = "openai_compatible"

    def __init__(
        self,
        *,
        base_url: str,
        api_key: str,
        model: str,
        timeout_ms: int = 1800,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model_name = model
        self.timeout_s = max(0.3, timeout_ms / 1000.0)

    async def rerank(
        self,
        query: str,
        documents: list[str],
        *,
        top_n: int | None = None,
    ) -> list[RerankItem]:
        if not documents:
            return []
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        payload: dict[str, object] = {
            "model": self.model_name,
            "query": query,
            "documents": documents,
            "return_documents": False,
        }
        if top_n is not None:
            payload["top_n"] = min(top_n, len(documents))

        async with httpx.AsyncClient(timeout=self.timeout_s) as client:
            resp = await client.post(
                f"{self.base_url}/rerank",
                headers=headers,
                json=payload,
            )
            resp.raise_for_status()
            results = resp.json().get("results", [])

        items = [
            RerankItem(
                index=int(r["index"]),
                score=round(float(r.get("relevance_score", r.get("score", 0.0))), 6),
            )
            for r in results
        ]
        items.sort(key=lambda x: x.score, reverse=True)
        return items
