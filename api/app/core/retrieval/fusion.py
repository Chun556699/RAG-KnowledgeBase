"""Weighted RRF fusion, Small-to-Big Parent aggregation, dual-threshold cutoff & token budgeting."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class FusedCandidate:
    child_id: str
    dense_rank: int | None = None
    dense_score: float | None = None
    sparse_rank: int | None = None
    sparse_score: float | None = None
    rrf_score: float = 0.0
    rrf_rank: int | None = None
    rerank_score: float | None = None
    rerank_rank: int | None = None


@dataclass
class SelectedEvidence:
    evidence_id: str
    parent_id: str
    doc_id: str
    doc_title: str
    section_path: str
    page_range: str
    context_text: str
    full_parent_text: str
    best_child_snippet: str
    matched_child_snippets: list[str] = field(default_factory=list)
    score: float = 0.0
    token_count: int = 0
    bbox: list[float] | None = None


def weighted_rrf_fuse(
    *,
    dense_hits: list[tuple[str, float]],
    sparse_hits: list[tuple[str, float]],
    dense_weight: float,
    sparse_weight: float,
    k: int = 60,
) -> list[FusedCandidate]:
    """Combine Dense and Sparse ranked lists using weighted Reciprocal Rank Fusion."""
    pool: dict[str, FusedCandidate] = {}

    for rank, (cid, score) in enumerate(dense_hits, start=1):
        item = pool.setdefault(cid, FusedCandidate(child_id=cid))
        if item.dense_rank is None or rank < item.dense_rank:
            item.dense_rank = rank
            item.dense_score = score
        item.rrf_score += dense_weight / (k + rank)

    for rank, (cid, score) in enumerate(sparse_hits, start=1):
        item = pool.setdefault(cid, FusedCandidate(child_id=cid))
        if item.sparse_rank is None or rank < item.sparse_rank:
            item.sparse_rank = rank
            item.sparse_score = score
        item.rrf_score += sparse_weight / (k + rank)

    # Normalize RRF score to a human-readable [0, 1] scale relative to theoretical rank-1 max
    max_possible = (dense_weight + sparse_weight) / (k + 1)
    fused = list(pool.values())
    for item in fused:
        item.rrf_score = round(min(1.0, item.rrf_score / max(max_possible, 1e-9)), 6)

    fused.sort(key=lambda c: c.rrf_score, reverse=True)
    for idx, item in enumerate(fused, start=1):
        item.rrf_rank = idx
    return fused


def aggregate_and_budget_evidences(
    *,
    ranked_candidates: list[FusedCandidate],
    hydrated: dict[str, dict[str, Any]],
    use_parent_child: bool,
    top_k: int,
    min_score: float,
    relative_dropoff_ratio: float,
    max_context_tokens: int,
) -> tuple[list[SelectedEvidence], set[str]]:
    """Collapse child hits into deduplicated Parent chunks, apply dual thresholds & token budget."""
    if not ranked_candidates:
        return [], set()

    def _effective_score(c: FusedCandidate) -> float:
        if c.rerank_score is not None:
            return c.rerank_score
        # When rerank is skipped/degraded, blend best raw retriever score with RRF
        best_raw = max(c.dense_score or 0.0, c.sparse_score or 0.0)
        return round(0.55 * best_raw + 0.45 * c.rrf_score, 6)

    # Group by parent_id when Small-to-Big enabled, otherwise keep child-level granularity
    grouped: dict[str, dict[str, Any]] = {}
    for cand in ranked_candidates:
        meta = hydrated.get(cand.child_id)
        if not meta:
            continue
        score = _effective_score(cand)
        key = meta["parent_id"] if use_parent_child else cand.child_id
        if key not in grouped:
            grouped[key] = {
                "meta": meta,
                "best_score": score,
                "hit_count": 1,
                "child_ids": [cand.child_id],
                "snippets": [meta["child_raw"]],
            }
        else:
            grouped[key]["hit_count"] += 1
            grouped[key]["child_ids"].append(cand.child_id)
            if meta["child_raw"] not in grouped[key]["snippets"]:
                grouped[key]["snippets"].append(meta["child_raw"])
            if score > grouped[key]["best_score"]:
                grouped[key]["best_score"] = score
                grouped[key]["meta"] = meta

    # Slight multi-child reinforcement bonus ONLY when best child already clears min_score
    # (prevents multiple low-scoring irrelevant children from bypassing refusal cutoff)
    ranked_groups: list[tuple[float, dict[str, Any]]] = []
    for entry in grouped.values():
        best = entry["best_score"]
        bonus = min(0.06, 0.02 * max(0, entry["hit_count"] - 1)) if best >= min_score else 0.0
        final_score = round(min(0.999, best + bonus), 6)
        ranked_groups.append((final_score, entry))
    ranked_groups.sort(key=lambda x: x[0], reverse=True)

    if not ranked_groups:
        return [], set()

    top1_score = ranked_groups[0][0]
    if top1_score < min_score:
        return [], set()

    relative_floor = top1_score * relative_dropoff_ratio
    selected: list[SelectedEvidence] = []
    selected_child_ids: set[str] = set()
    used_tokens = 0

    for score, entry in ranked_groups:
        if len(selected) >= top_k:
            break
        if score < min_score or score < relative_floor:
            continue

        meta = entry["meta"]
        ctx_text = meta["parent_raw"] if use_parent_child else meta["child_raw"]
        tok = int(meta["parent_tokens"] if use_parent_child else meta["child_tokens"])
        if selected and used_tokens + tok > max_context_tokens:
            continue

        ev_id = f"C{len(selected) + 1}"
        selected.append(
            SelectedEvidence(
                evidence_id=ev_id,
                parent_id=meta["parent_id"],
                doc_id=meta["doc_id"],
                doc_title=meta["doc_title"],
                section_path=meta["parent_section"] if use_parent_child else meta["child_section"],
                page_range=meta["page_range"] if use_parent_child else f"P{meta['page_num']}",
                context_text=ctx_text,
                full_parent_text=meta["parent_raw"],
                best_child_snippet=meta["child_raw"][:260],
                matched_child_snippets=[s[:220] for s in entry["snippets"][:3]],
                score=score,
                token_count=tok,
                bbox=meta["bbox"],
            )
        )
        selected_child_ids.update(entry["child_ids"])
        used_tokens += tok

    return selected, selected_child_ids
