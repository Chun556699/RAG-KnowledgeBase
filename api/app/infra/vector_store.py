"""Pluggable VectorStore Protocol with SQLite Float32 BLOB and Qdrant REST implementations.

Both backends enforce strict Pre-filtering on:
- `kb_id` (multi-knowledge-base isolation)
- active `(doc_id, version)` pairs (shadow-version zero-dirty-read)
- `acl_roles` intersection (document-level RBAC before Top-K truncation)
"""

from __future__ import annotations

import array
import math
import uuid
from dataclasses import dataclass
from typing import Protocol

import httpx

from app.infra.sqlite_store import SQLiteStore


@dataclass
class VectorRecord:
    child_id: str
    parent_id: str
    doc_id: str
    version: int
    vector: list[float]


def pack_float32(vec: list[float]) -> bytes:
    arr = array.array("f", vec)
    return arr.tobytes()


def unpack_float32(blob: bytes) -> array.array:
    arr = array.array("f")
    arr.frombytes(blob)
    return arr


def l2_normalize(vec: list[float]) -> list[float]:
    norm = math.sqrt(sum(v * v for v in vec))
    if norm <= 1e-12:
        return vec
    return [v / norm for v in vec]


def cosine_dot(a: list[float], b: array.array | list[float]) -> float:
    if len(a) != len(b):
        return 0.0
    return float(sum(x * y for x, y in zip(a, b)))


class VectorStore(Protocol):
    backend_name: str

    async def upsert(
        self,
        *,
        kb_id: str,
        doc_id: str,
        version: int,
        acl_roles: list[str],
        records: list[VectorRecord],
    ) -> None: ...

    async def search(
        self,
        *,
        kb_id: str,
        query_vector: list[float],
        allowed_roles: list[str],
        active_doc_versions: dict[str, int],
        top_k: int = 24,
    ) -> list[tuple[str, float]]: ...

    async def delete_document_version(self, doc_id: str, version: int) -> None: ...

    async def delete_document(self, doc_id: str) -> None: ...

    async def delete_kb(self, kb_id: str) -> None: ...


class SQLiteVectorStore:
    """Zero-dependency SQLite float32 BLOB vector store with native SQL Pre-filtering."""

    backend_name = "sqlite"

    def __init__(self, store: SQLiteStore) -> None:
        self.store = store

    async def upsert(
        self,
        *,
        kb_id: str,
        doc_id: str,
        version: int,
        acl_roles: list[str],
        records: list[VectorRecord],
    ) -> None:
        if not records:
            return
        rows = [
            (
                rec.child_id,
                kb_id,
                doc_id,
                version,
                len(rec.vector),
                pack_float32(l2_normalize(rec.vector)),
            )
            for rec in records
        ]
        with self.store.connection() as conn:
            conn.executemany(
                """
                INSERT OR REPLACE INTO chunk_vectors (child_id, kb_id, doc_id, version, dim, vector_blob)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                rows,
            )

    async def search(
        self,
        *,
        kb_id: str,
        query_vector: list[float],
        allowed_roles: list[str],
        active_doc_versions: dict[str, int],
        top_k: int = 24,
    ) -> list[tuple[str, float]]:
        if not active_doc_versions or not query_vector:
            return []
        q_norm = l2_normalize(query_vector)
        q_dim = len(q_norm)
        roles = sorted(set(allowed_roles or ["public"]))
        placeholders = ",".join("?" for _ in roles)

        # Strict SQL Pre-filter: only active versions + matching KB + matching ACL role + matching vector dim
        sql = f"""
            SELECT v.child_id, v.vector_blob
            FROM chunk_vectors v
            JOIN documents d ON d.doc_id = v.doc_id AND d.active_version = v.version
            WHERE v.kb_id = ?
              AND v.dim = ?
              AND d.status = 'READY'
              AND EXISTS (
                  SELECT 1 FROM document_acl a
                  WHERE a.doc_id = d.doc_id AND a.role IN ({placeholders})
              )
        """
        with self.store.connection() as conn:
            rows = conn.execute(sql, [kb_id, q_dim, *roles]).fetchall()

        scored: list[tuple[str, float]] = []
        for r in rows:
            vec = unpack_float32(r["vector_blob"])
            score = cosine_dot(q_norm, vec)
            if score > 0.0:
                scored.append((r["child_id"], round(score, 6)))
        scored.sort(key=lambda item: item[1], reverse=True)
        return scored[:top_k]

    async def delete_document_version(self, doc_id: str, version: int) -> None:
        with self.store.connection() as conn:
            conn.execute(
                "DELETE FROM chunk_vectors WHERE doc_id = ? AND version = ?",
                (doc_id, version),
            )

    async def delete_document(self, doc_id: str) -> None:
        with self.store.connection() as conn:
            conn.execute("DELETE FROM chunk_vectors WHERE doc_id = ?", (doc_id,))

    async def delete_kb(self, kb_id: str) -> None:
        with self.store.connection() as conn:
            conn.execute("DELETE FROM chunk_vectors WHERE kb_id = ?", (kb_id,))


class QdrantVectorStore:
    """Production Qdrant VectorStore using lightweight async REST calls (zero gRPC bloat).

    Uses Qdrant HNSW + Payload Pre-filtering on `kb_id`, `acl_roles`, and active `(doc_id, version)`.
    """

    backend_name = "qdrant"

    def __init__(self, *, url: str, api_key: str = "", collection: str = "verity_rag_chunks") -> None:
        self.base_url = url.rstrip("/")
        self.api_key = api_key
        self.collection = collection
        self._ensured_dim: int | None = None

    def _headers(self) -> dict[str, str]:
        h = {"Content-Type": "application/json"}
        if self.api_key:
            h["api-key"] = self.api_key
        return h

    @staticmethod
    def _point_id(child_id: str) -> str:
        return str(uuid.uuid5(uuid.NAMESPACE_DNS, f"verityrag:{child_id}"))

    async def _ensure_collection(self, dim: int) -> None:
        if self._ensured_dim == dim:
            return
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get(
                f"{self.base_url}/collections/{self.collection}",
                headers=self._headers(),
            )
            if resp.status_code == 404:
                create_resp = await client.put(
                    f"{self.base_url}/collections/{self.collection}",
                    headers=self._headers(),
                    json={
                        "vectors": {"size": dim, "distance": "Cosine"},
                        "hnsw_config": {"m": 16, "ef_construct": 100},
                    },
                )
                create_resp.raise_for_status()
        self._ensured_dim = dim

    async def upsert(
        self,
        *,
        kb_id: str,
        doc_id: str,
        version: int,
        acl_roles: list[str],
        records: list[VectorRecord],
    ) -> None:
        if not records:
            return
        await self._ensure_collection(len(records[0].vector))
        points = [
            {
                "id": self._point_id(rec.child_id),
                "vector": l2_normalize(rec.vector),
                "payload": {
                    "child_id": rec.child_id,
                    "parent_id": rec.parent_id,
                    "kb_id": kb_id,
                    "doc_id": doc_id,
                    "version": version,
                    "acl_roles": sorted(set(acl_roles or ["public"])),
                },
            }
            for rec in records
        ]
        async with httpx.AsyncClient(timeout=20.0) as client:
            resp = await client.put(
                f"{self.base_url}/collections/{self.collection}/points?wait=true",
                headers=self._headers(),
                json={"points": points},
            )
            resp.raise_for_status()

    async def search(
        self,
        *,
        kb_id: str,
        query_vector: list[float],
        allowed_roles: list[str],
        active_doc_versions: dict[str, int],
        top_k: int = 24,
    ) -> list[tuple[str, float]]:
        if not active_doc_versions or not query_vector:
            return []
        await self._ensure_collection(len(query_vector))
        # Build strict Pre-filter: must match kb_id, allowed_roles intersection, and active (doc_id, version)
        version_clauses = [
            {
                "must": [
                    {"key": "doc_id", "match": {"value": did}},
                    {"key": "version", "match": {"value": ver}},
                ]
            }
            for did, ver in active_doc_versions.items()
        ]
        qdrant_filter = {
            "must": [
                {"key": "kb_id", "match": {"value": kb_id}},
                {"key": "acl_roles", "match": {"any": sorted(set(allowed_roles or ["public"]))}},
                {"should": version_clauses},
            ]
        }
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.post(
                f"{self.base_url}/collections/{self.collection}/points/search",
                headers=self._headers(),
                json={
                    "vector": l2_normalize(query_vector),
                    "limit": top_k,
                    "with_payload": ["child_id"],
                    "filter": qdrant_filter,
                },
            )
            resp.raise_for_status()
            data = resp.json()
        return [
            (item["payload"]["child_id"], round(float(item["score"]), 6))
            for item in data.get("result", [])
            if item.get("payload", {}).get("child_id")
        ]

    async def delete_document_version(self, doc_id: str, version: int) -> None:
        async with httpx.AsyncClient(timeout=10.0) as client:
            await client.post(
                f"{self.base_url}/collections/{self.collection}/points/delete?wait=true",
                headers=self._headers(),
                json={
                    "filter": {
                        "must": [
                            {"key": "doc_id", "match": {"value": doc_id}},
                            {"key": "version", "match": {"value": version}},
                        ]
                    }
                },
            )

    async def delete_document(self, doc_id: str) -> None:
        async with httpx.AsyncClient(timeout=10.0) as client:
            await client.post(
                f"{self.base_url}/collections/{self.collection}/points/delete?wait=true",
                headers=self._headers(),
                json={"filter": {"must": [{"key": "doc_id", "match": {"value": doc_id}}]}},
            )

    async def delete_kb(self, kb_id: str) -> None:
        async with httpx.AsyncClient(timeout=10.0) as client:
            await client.post(
                f"{self.base_url}/collections/{self.collection}/points/delete?wait=true",
                headers=self._headers(),
                json={"filter": {"must": [{"key": "kb_id", "match": {"value": kb_id}}]}},
            )
