"""Small-to-Big Parent-Child chunking with table header preservation & dual-text separation.

Key design decisions:
1. ParentChunk (generation context): groups blocks under a common section boundary up to
   `parent_max_tokens`, ensuring LLM sees coherent section context instead of fragmented bits.
2. ChildChunk (retrieval unit): finer-grained slices (`child_target_tokens`, with overlap)
   for high-precision Dense + BM25 matching.
3. Table-aware splitting: oversized Markdown tables are split by rows while ALWAYS repeating
   the Markdown header + alignment divider on every child chunk so numeric values never lose
   their column semantics.
4. Dual-text separation:
   - `raw_text`: verbatim source text used for UI highlighting & evidence display
   - `contextual_text`: enriched with `[文档: ... | 章节: ...]` prefix for indexing/embedding
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass, field

from app.core.parsers.ir import ParsedBlock, ParsedDocument
from app.core.tokenizer import estimate_tokens

_SENTENCE_SPLIT_RE = re.compile(r"(?<=[。！？；.!?;])\s*|\n+")


@dataclass
class ChildChunkRecord:
    child_id: str
    parent_id: str
    doc_id: str
    version: int
    chunk_index: int
    raw_text: str
    contextual_text: str
    section_path: str
    block_type: str
    page_num: int
    bbox: list[float] | None
    token_count: int


@dataclass
class ParentChunkRecord:
    parent_id: str
    doc_id: str
    version: int
    chunk_index: int
    section_path: str
    page_range: str
    raw_text: str
    token_count: int
    children: list[ChildChunkRecord] = field(default_factory=list)


def _format_contextual_text(doc_title: str, section_path: str, raw_text: str) -> str:
    return f"[文档: {doc_title} | 章节: {section_path}]\n{raw_text}"


def _split_markdown_table_rows(table_md: str, max_tokens: int) -> list[str]:
    """Split a large Markdown table into row batches while preserving header on every chunk."""
    lines = [ln for ln in table_md.splitlines() if ln.strip()]
    if len(lines) <= 3 or estimate_tokens(table_md) <= max_tokens:
        return [table_md]

    header = lines[:2]
    body_rows = lines[2:]
    header_tokens = estimate_tokens("\n".join(header))
    budget = max(80, max_tokens - header_tokens)

    chunks: list[str] = []
    cur_rows: list[str] = []
    cur_tokens = 0
    for row in body_rows:
        rtok = estimate_tokens(row)
        if cur_rows and cur_tokens + rtok > budget:
            chunks.append("\n".join(header + cur_rows))
            # Repeat last row as lightweight boundary overlap only if helpful; here header suffices
            cur_rows = [row]
            cur_tokens = rtok
        else:
            cur_rows.append(row)
            cur_tokens += rtok
    if cur_rows:
        chunks.append("\n".join(header + cur_rows))
    return chunks


def _split_text_with_overlap(text: str, target_tokens: int, overlap_tokens: int) -> list[str]:
    """Split prose along sentence boundaries with configurable token overlap."""
    if estimate_tokens(text) <= target_tokens:
        return [text.strip()]

    units = [u.strip() for u in _SENTENCE_SPLIT_RE.split(text) if u.strip()]
    if not units:
        return [text.strip()]

    slices: list[str] = []
    buf: list[str] = []
    buf_tokens = 0

    for unit in units:
        utok = estimate_tokens(unit)
        # Hard wrap single extraordinarily long unit
        if utok > target_tokens:
            if buf:
                slices.append("\n".join(buf).strip())
                buf = []
                buf_tokens = 0
            step = max(60, int(target_tokens * 1.1))
            ov = max(15, int(overlap_tokens * 1.1))
            start = 0
            while start < len(unit):
                end = min(len(unit), start + step)
                slices.append(unit[start:end].strip())
                if end >= len(unit):
                    break
                start = max(start + 1, end - ov)
            continue

        if buf and buf_tokens + utok > target_tokens:
            slices.append("\n".join(buf).strip())
            # Build overlap tail from previous buffer
            ov_buf: list[str] = []
            ov_tok = 0
            for prev in reversed(buf):
                ptok = estimate_tokens(prev)
                if ov_buf and ov_tok + ptok > overlap_tokens:
                    break
                ov_buf.insert(0, prev)
                ov_tok += ptok
            buf = ov_buf + [unit]
            buf_tokens = ov_tok + utok
        else:
            buf.append(unit)
            buf_tokens += utok

    if buf:
        slices.append("\n".join(buf).strip())
    return [s for s in slices if s]


def _page_range(pages: list[int]) -> str:
    if not pages:
        return "P1"
    lo, hi = min(pages), max(pages)
    return f"P{lo}" if lo == hi else f"P{lo}-P{hi}"


class ParentChildChunker:
    """Produces Small-to-Big Parent/Child chunk hierarchies from Document IR."""

    def __init__(
        self,
        parent_max_tokens: int = 850,
        child_target_tokens: int = 210,
        child_overlap_tokens: int = 35,
    ) -> None:
        self.parent_max_tokens = parent_max_tokens
        self.child_target_tokens = child_target_tokens
        self.child_overlap_tokens = child_overlap_tokens

    def chunk(
        self,
        parsed_doc: ParsedDocument,
        *,
        doc_id: str,
        version: int,
        strategy: str = "parent_child",
    ) -> list[ParentChunkRecord]:
        if strategy == "fixed":
            return self._chunk_fixed(parsed_doc, doc_id=doc_id, version=version)

        # Group non-heading blocks into section-bounded parent groups
        groups: list[tuple[str, list[ParsedBlock]]] = []
        current_section = ""
        current_blocks: list[ParsedBlock] = []
        current_tokens = 0

        def _flush_group() -> None:
            nonlocal current_blocks, current_tokens
            if current_blocks:
                groups.append((current_section or "正文", current_blocks))
                current_blocks = []
                current_tokens = 0

        for blk in parsed_doc.blocks:
            sec = blk.section_path_str
            if blk.block_type == "heading":
                # Major heading starts a clean parent boundary
                if current_blocks and (blk.heading_level <= 2 or current_tokens >= self.parent_max_tokens * 0.45):
                    _flush_group()
                current_section = sec
                continue

            btok = estimate_tokens(blk.text)
            section_changed = bool(current_blocks and sec != current_section)
            top_changed = bool(
                current_blocks
                and current_blocks[0].heading_path
                and blk.heading_path
                and current_blocks[0].heading_path[0] != blk.heading_path[0]
            )

            if top_changed or (section_changed and current_tokens + btok > self.parent_max_tokens * 0.72):
                _flush_group()
            elif current_blocks and current_tokens + btok > self.parent_max_tokens:
                _flush_group()

            current_section = sec
            current_blocks.append(blk)
            current_tokens += btok

        _flush_group()

        parents: list[ParentChunkRecord] = []
        global_child_idx = 0

        for p_idx, (sec_path, blks) in enumerate(groups):
            parent_id = f"p_{uuid.uuid4().hex[:12]}"
            parent_raw = "\n\n".join(b.text for b in blks).strip()
            pages = [b.page_num for b in blks]
            for b in blks:
                if "end_page" in b.metadata:
                    pages.append(int(b.metadata["end_page"]))

            parent_rec = ParentChunkRecord(
                parent_id=parent_id,
                doc_id=doc_id,
                version=version,
                chunk_index=p_idx,
                section_path=sec_path,
                page_range=_page_range(pages),
                raw_text=parent_raw,
                token_count=estimate_tokens(parent_raw),
            )

            # Build fine-grained children within this parent
            pending_prose: list[ParsedBlock] = []

            def _emit_child(raw_text: str, block_type: str, page_num: int, bbox: list[float] | None, child_sec: str) -> None:
                nonlocal global_child_idx
                cleaned = raw_text.strip()
                if not cleaned:
                    return
                cid = f"c_{uuid.uuid4().hex[:12]}"
                parent_rec.children.append(
                    ChildChunkRecord(
                        child_id=cid,
                        parent_id=parent_id,
                        doc_id=doc_id,
                        version=version,
                        chunk_index=global_child_idx,
                        raw_text=cleaned,
                        contextual_text=_format_contextual_text(parsed_doc.title, child_sec, cleaned),
                        section_path=child_sec,
                        block_type=block_type,
                        page_num=page_num,
                        bbox=bbox,
                        token_count=estimate_tokens(cleaned),
                    )
                )
                global_child_idx += 1

            def _flush_prose() -> None:
                if not pending_prose:
                    return
                joined = "\n\n".join(b.text for b in pending_prose)
                first = pending_prose[0]
                for sl in _split_text_with_overlap(
                    joined, self.child_target_tokens, self.child_overlap_tokens
                ):
                    _emit_child(sl, first.block_type, first.page_num, first.bbox, first.section_path_str)
                pending_prose.clear()

            for blk in blks:
                if blk.block_type == "table":
                    _flush_prose()
                    for tbl_slice in _split_markdown_table_rows(blk.text, self.child_target_tokens):
                        _emit_child(tbl_slice, "table", blk.page_num, blk.bbox, blk.section_path_str)
                elif blk.block_type == "code":
                    _flush_prose()
                    _emit_child(blk.text, "code", blk.page_num, blk.bbox, blk.section_path_str)
                else:
                    pending_prose.append(blk)
            _flush_prose()

            if parent_rec.children:
                parents.append(parent_rec)

        return parents

    def _chunk_fixed(
        self,
        parsed_doc: ParsedDocument,
        *,
        doc_id: str,
        version: int,
    ) -> list[ParentChunkRecord]:
        """Fixed-size baseline chunker (1:1 parent-child) for ablation comparison."""
        full_text = "\n\n".join(b.text for b in parsed_doc.blocks if b.block_type != "heading").strip()
        slices = _split_text_with_overlap(full_text, self.child_target_tokens, self.child_overlap_tokens)
        parents: list[ParentChunkRecord] = []
        for idx, sl in enumerate(slices):
            pid = f"p_{uuid.uuid4().hex[:12]}"
            cid = f"c_{uuid.uuid4().hex[:12]}"
            tok = estimate_tokens(sl)
            child = ChildChunkRecord(
                child_id=cid,
                parent_id=pid,
                doc_id=doc_id,
                version=version,
                chunk_index=idx,
                raw_text=sl,
                contextual_text=sl,
                section_path="正文",
                block_type="paragraph",
                page_num=1,
                bbox=None,
                token_count=tok,
            )
            parents.append(
                ParentChunkRecord(
                    parent_id=pid,
                    doc_id=doc_id,
                    version=version,
                    chunk_index=idx,
                    section_path="正文",
                    page_range="P1",
                    raw_text=sl,
                    token_count=tok,
                    children=[child],
                )
            )
        return parents
