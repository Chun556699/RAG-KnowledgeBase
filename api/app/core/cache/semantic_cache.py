"""Epoch-Aware Semantic Cache keyed by (kb_id, index_epoch, acl_hash, strategy_hash).

Why Epoch-Aware?
Whenever ANY document in a KB is added, updated (shadow cutover), rolled back, ACL-modified,
or deleted, `knowledge_bases.index_epoch` atomically increments by 1. Cache lookups strictly
filter on `index_epoch = current_epoch`, yielding instant O(1) logical invalidation with
zero race conditions or stale-answer leaks across RBAC boundaries.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import dataclass
from typing import Any

from app.infra.sqlite_store import SQLiteStore, utc_now
from app.infra.vector_store import cosine_dot, l2_normalize, pack_float32, unpack_float32
from app.models.schemas import RetrievalStrategyConfig


def _acl_hash(user_roles: list[str]) -> str:
    norm = ",".join(sorted(set(user_roles or ["public"])))
    return hashlib.sha256(norm.encode("utf-8")).hexdigest()[:16]


def _strategy_hash(strategy: RetrievalStrategyConfig, model_sig: str) -> str:
    payload = {
        "dense": strategy.use_dense,
        "sparse": strategy.use_sparse,
        "rerank": strategy.use_rerank,
        "parent": strategy.use_parent_child,
        "top_k": strategy.top_k,
        "min_score": strategy.min_score,
        "model": model_sig,
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()[:16]


@dataclass
class SemanticCacheHit:
    answer_text: str
    citations: list[dict[str, Any]]
    trace_snapshot: dict[str, Any]
    similarity: float


class EpochSemanticCache:
    """SQLite-backed epoch-scoped cosine semantic cache."""

    def __init__(self, store: SQLiteStore, similarity_threshold: float = 0.95) -> None:
        self.store = store
        self.similarity_threshold = similarity_threshold

    def lookup(
        self,
        *,
        kb_id: str,
        index_epoch: int,
        user_roles: list[str],
        strategy: RetrievalStrategyConfig,
        model_sig: str,
        query_vector: list[float],
    ) -> SemanticCacheHit | None:
        if not query_vector:
            return None
        q_norm = l2_normalize(query_vector)
        ah = _acl_hash(user_roles)
        sh = _strategy_hash(strategy, model_sig)

        with self.store.connection() as conn:
            rows = conn.execute(
                """
                SELECT query_vec_blob, answer_text, citations_json, trace_snapshot_json
                FROM semantic_cache
                WHERE kb_id = ? AND index_epoch = ? AND acl_hash = ? AND strategy_hash = ? AND query_dim = ?
                ORDER BY created_at DESC
                LIMIT 60
                """,
                (kb_id, index_epoch, ah, sh, len(q_norm)),
            ).fetchall()

        best_row = None
        best_sim = -1.0
        for r in rows:
            vec = unpack_float32(r["query_vec_blob"])
            sim = cosine_dot(q_norm, vec)
            if sim > best_sim:
                best_sim = sim
                best_row = r

        if best_row is not None and best_sim >= self.similarity_threshold:
            return SemanticCacheHit(
                answer_text=best_row["answer_text"],
                citations=json.loads(best_row["citations_json"]),
                trace_snapshot=json.loads(best_row["trace_snapshot_json"]),
                similarity=round(best_sim, 4),
            )
        return None

    def put(
        self,
        *,
        kb_id: str,
        index_epoch: int,
        user_roles: list[str],
        strategy: RetrievalStrategyConfig,
        model_sig: str,
        standalone_query: str,
        query_vector: list[float],
        answer_text: str,
        citations: list[dict[str, Any]],
        trace_snapshot: dict[str, Any],
    ) -> None:
        if not query_vector:
            return
        q_norm = l2_normalize(query_vector)
        ah = _acl_hash(user_roles)
        sh = _strategy_hash(strategy, model_sig)
        cid = f"cache_{uuid.uuid4().hex[:10]}"
        with self.store.connection() as conn:
            # Opportunistically prune superseded epochs for this KB
            conn.execute(
                "DELETE FROM semantic_cache WHERE kb_id = ? AND index_epoch < ?",
                (kb_id, index_epoch),
            )
            conn.execute(
                """
                INSERT INTO semantic_cache (
                    cache_id, kb_id, index_epoch, acl_hash, strategy_hash,
                    standalone_query, query_dim, query_vec_blob, answer_text,
                    citations_json, trace_snapshot_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    cid,
                    kb_id,
                    index_epoch,
                    ah,
                    sh,
                    standalone_query,
                    len(q_norm),
                    pack_float32(q_norm),
                    answer_text,
                    json.dumps(citations),
                    json.dumps(trace_snapshot),
                    utc_now(),
                ),
            )
