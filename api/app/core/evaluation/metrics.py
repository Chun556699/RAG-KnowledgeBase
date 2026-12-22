"""Deterministic Retrieval IR Metrics + Grounded Generation Quality Metrics.

Layer 1 (Pure-code, 100% deterministic retrieval metrics):
- HitRate@K, Recall@K, MRR@K, NDCG@K

Layer 2 (Generation quality: deterministic grounded rubric + optional LLM-as-a-Judge):
- Faithfulness (are key claims/numbers supported by retrieved evidence?)
- Answer Relevancy (does answer address the question & expected key facts?)
- Citation Precision (do cited evidences actually support the answer?)
- Refusal Accuracy (refuses when unanswerable/unauthorized; answers when evidence exists)
"""

from __future__ import annotations

import json
import math
import re

from app.core.providers.base import LLMClient
from app.core.retrieval.fusion import SelectedEvidence
from app.core.tokenizer import HybridTokenizer
from app.models.schemas import CitationItem

_NUMBER_RE = re.compile(r"\d+(?:\.\d+)?%?")


def _evidence_matches_case(
    ev: SelectedEvidence,
    expected_doc_titles: list[str],
    expected_keywords: list[str],
) -> bool:
    hay = f"{ev.doc_title} {ev.section_path} {ev.context_text}".lower()
    title_ok = (
        not expected_doc_titles
        or any(t.lower() in ev.doc_title.lower() for t in expected_doc_titles)
    )
    if not expected_keywords:
        return title_ok
    kw_hits = sum(1 for kw in expected_keywords if kw.lower() in hay)
    return title_ok and kw_hits >= 1


def compute_retrieval_metrics(
    *,
    evidences: list[SelectedEvidence],
    expected_doc_titles: list[str],
    expected_keywords: list[str],
    should_refuse: bool,
) -> tuple[float, float, float, float]:
    """Compute (hit_at_k, recall_at_k, mrr, ndcg)."""
    if should_refuse:
        # For unanswerable/unauthorized queries, retrieving 0 evidences is ideal
        perfect = 1.0 if len(evidences) == 0 else 0.0
        return (perfect, perfect, perfect, perfect)

    if not evidences:
        return (0.0, 0.0, 0.0, 0.0)

    relevances: list[float] = []
    first_rel_rank: int | None = None

    for rank, ev in enumerate(evidences, start=1):
        hay = f"{ev.doc_title} {ev.section_path} {ev.context_text}".lower()
        title_match = (
            not expected_doc_titles
            or any(t.lower() in ev.doc_title.lower() for t in expected_doc_titles)
        )
        if expected_keywords:
            kw_ratio = sum(1 for kw in expected_keywords if kw.lower() in hay) / len(expected_keywords)
        else:
            kw_ratio = 1.0 if title_match else 0.0

        rel = kw_ratio if title_match else kw_ratio * 0.4
        relevances.append(rel)
        if first_rel_rank is None and _evidence_matches_case(ev, expected_doc_titles, expected_keywords):
            first_rel_rank = rank

    hit = 1.0 if first_rel_rank is not None else 0.0
    mrr = round(1.0 / first_rel_rank, 4) if first_rel_rank is not None else 0.0

    # Recall@K: fraction of expected keywords + expected doc titles covered across Top-K contexts
    combined_ctx = " ".join(f"{e.doc_title} {e.context_text}" for e in evidences).lower()
    targets = [t.lower() for t in expected_keywords] + [d.lower() for d in expected_doc_titles]
    if targets:
        covered = sum(1 for t in targets if t in combined_ctx)
        recall = round(covered / len(targets), 4)
    else:
        recall = hit

    # NDCG@K using graded keyword relevance
    dcg = sum((2**rel - 1) / math.log2(idx + 2) for idx, rel in enumerate(relevances))
    ideal = sorted(relevances, reverse=True)
    idcg = sum((2**rel - 1) / math.log2(idx + 2) for idx, rel in enumerate(ideal))
    ndcg = round(dcg / idcg, 4) if idcg > 1e-9 else 0.0
    return (hit, recall, mrr, ndcg)


def compute_heuristic_generation_metrics(
    *,
    question: str,
    answer: str,
    evidences: list[SelectedEvidence],
    citations: list[CitationItem],
    expected_keywords: list[str],
    should_refuse: bool,
    refused: bool,
    tokenizer: HybridTokenizer,
) -> tuple[float, float, float, float]:
    """Compute deterministic (faithfulness, answer_relevancy, citation_precision, refusal_correct)."""
    refusal_correct = 1.0 if (refused == should_refuse) else 0.0

    if should_refuse:
        if refused:
            return (1.0, 1.0, 1.0, 1.0)
        return (0.0, 0.0, 0.0, 0.0)

    if refused or not answer.strip():
        return (0.5, 0.0, 0.0, 0.0)

    # 1. Faithfulness: fraction of answer tokens & numbers supported by retrieved evidence
    ctx_text = "\n".join(f"{e.doc_title} {e.section_path} {e.context_text}" for e in evidences)
    ctx_tokens = set(tokenizer.tokenize(ctx_text, include_bigrams=False, remove_stopwords=True))
    ans_clean = re.sub(r"> 提示：.*$", "", answer, flags=re.DOTALL)
    ans_tokens = tokenizer.tokenize(ans_clean, include_bigrams=False, remove_stopwords=True)
    if ans_tokens and ctx_tokens:
        supported = sum(1 for t in ans_tokens if t in ctx_tokens)
        tok_faith = supported / len(ans_tokens)
    else:
        tok_faith = 0.0

    ans_nums = set(_NUMBER_RE.findall(ans_clean))
    ctx_nums = set(_NUMBER_RE.findall(ctx_text))
    if ans_nums:
        # Exclude citation indices [1]..[9] when checking numeric fidelity
        non_cite_nums = {n for n in ans_nums if not re.search(rf"\[{re.escape(n)}\]", ans_clean)}
        if non_cite_nums:
            num_faith = sum(1 for n in non_cite_nums if n in ctx_nums) / len(non_cite_nums)
        else:
            num_faith = 1.0
    else:
        num_faith = 1.0
    faithfulness = round(min(1.0, 0.55 * tok_faith + 0.45 * num_faith), 4)

    # 2. Answer Relevancy: coverage of expected key facts + question topic overlap
    ans_lower = ans_clean.lower()
    if expected_keywords:
        kw_cov = sum(1 for kw in expected_keywords if kw.lower() in ans_lower) / len(expected_keywords)
    else:
        q_toks = set(tokenizer.tokenize(question, include_bigrams=False, remove_stopwords=True))
        a_toks = set(ans_tokens)
        kw_cov = len(q_toks & a_toks) / max(1, len(q_toks))
    answer_relevancy = round(min(1.0, kw_cov), 4)

    # 3. Citation Precision: ratio of cited sources containing relevant terms from the answer/keywords
    if not citations:
        citation_precision = 0.0
    else:
        ans_tok_set = set(ans_tokens)
        supported_cites = 0
        for cite in citations:
            cite_text = f"{cite.doc_title} {cite.section_path} {cite.full_parent_text}".lower()
            cite_toks = set(tokenizer.tokenize(cite_text, include_bigrams=False, remove_stopwords=True))
            kw_ok = bool(expected_keywords) and any(kw.lower() in cite_text for kw in expected_keywords)
            overlap_ok = len(ans_tok_set & cite_toks) >= 2
            if kw_ok or overlap_ok:
                supported_cites += 1
        citation_precision = round(supported_cites / len(citations), 4)

    return (faithfulness, answer_relevancy, citation_precision, refusal_correct)


async def judge_with_llm(
    *,
    llm: LLMClient,
    question: str,
    answer: str,
    evidences: list[SelectedEvidence],
    reference_answer: str,
    should_refuse: bool,
) -> tuple[float, float, float] | None:
    """Optional temperature=0 LLM-as-a-Judge returning (faithfulness, answer_relevancy, citation_precision)."""
    if llm.provider_name == "local":
        return None
    ctx = "\n\n".join(f"[{e.evidence_id}] {e.doc_title}: {e.context_text[:500]}" for e in evidences)
    prompt = (
        "你是严格的 RAG 评测裁判。根据问题、检索证据、参考答案与模型回答，仅返回 0~1 之间的 JSON 打分：\n"
        '{"faithfulness": 0.0, "answer_relevancy": 0.0, "citation_precision": 0.0}\n'
        f"是否应拒答: {should_refuse}\n"
        f"问题: {question}\n"
        f"参考答案: {reference_answer or '(无)'}\n"
        f"检索证据:\n{ctx or '(无)'}\n"
        f"模型回答:\n{answer}"
    )
    try:
        raw = await llm.chat(
            [
                {"role": "system", "content": "Return strict JSON floats in [0, 1]."},
                {"role": "user", "content": prompt},
            ],
            temperature=0.0,
            max_tokens=160,
        )
        m = re.search(r"\{.*\}", raw, re.DOTALL)
        if not m:
            return None
        parsed = json.loads(m.group(0))
        return (
            round(min(1.0, max(0.0, float(parsed.get("faithfulness", 0.0)))), 4),
            round(min(1.0, max(0.0, float(parsed.get("answer_relevancy", 0.0)))), 4),
            round(min(1.0, max(0.0, float(parsed.get("citation_precision", 0.0)))), 4),
        )
    except Exception:
        return None
