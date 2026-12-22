"""Post-generation Citation Validator & consecutive re-indexer.

Prevents citation hallucinations:
- Parses `[C1]`, `[C2]` (and gracefully normalizes bare `[1]` when model slips)
- Strips out-of-range / hallucinated citation tags (recorded in `dropped_invalid_citations`)
- Re-numbers actually referenced evidences sequentially to `[1]`, `[2]`, ... so every
  inline clickable badge matches the Evidence Drawer 1-to-1.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from app.core.retrieval.fusion import SelectedEvidence
from app.models.schemas import CitationItem

_CITATION_TAG_RE = re.compile(r"\[(?:C|c)?(\d{1,2})\]")


@dataclass
class ValidatedCitationOutput:
    rendered_text: str
    citations: list[CitationItem] = field(default_factory=list)
    dropped_invalid_citations: list[str] = field(default_factory=list)


def validate_and_reindex_citations(
    raw_answer: str,
    evidences: list[SelectedEvidence],
) -> ValidatedCitationOutput:
    """Validate LLM citation markers against retrieved evidence and re-index to [1], [2]..."""
    if not evidences:
        dropped = [m.group(0) for m in _CITATION_TAG_RE.finditer(raw_answer)]
        cleaned = _CITATION_TAG_RE.sub("", raw_answer)
        return ValidatedCitationOutput(
            rendered_text=cleaned,
            citations=[],
            dropped_invalid_citations=dropped,
        )

    valid_by_num: dict[int, SelectedEvidence] = {
        idx: ev for idx, ev in enumerate(evidences, start=1)
    }
    remap: dict[int, int] = {}
    ordered_evidences: list[tuple[int, SelectedEvidence]] = []
    dropped: list[str] = []

    def _replace(match: re.Match[str]) -> str:
        num = int(match.group(1))
        if num not in valid_by_num:
            dropped.append(match.group(0))
            return ""
        if num not in remap:
            new_idx = len(remap) + 1
            remap[num] = new_idx
            ordered_evidences.append((new_idx, valid_by_num[num]))
        return f"[{remap[num]}]"

    rendered = _CITATION_TAG_RE.sub(_replace, raw_answer)

    # If the model produced a substantive answer without citing explicitly, attach top evidence reference list
    # only in Citations metadata (do not fake inline tags), keeping `citations` accurate.
    citations: list[CitationItem] = [
        CitationItem(
            index=new_idx,
            evidence_id=ev.evidence_id,
            doc_id=ev.doc_id,
            doc_title=ev.doc_title,
            parent_id=ev.parent_id,
            section_path=ev.section_path,
            page_range=ev.page_range,
            quote_text=ev.best_child_snippet,
            full_parent_text=ev.full_parent_text,
            score=ev.score,
            matched_child_snippets=ev.matched_child_snippets,
            bbox=ev.bbox,
        )
        for new_idx, ev in ordered_evidences
    ]

    return ValidatedCitationOutput(
        rendered_text=rendered,
        citations=citations,
        dropped_invalid_citations=dropped,
    )
