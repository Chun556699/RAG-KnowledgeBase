"""Tests for HybridTokenizer, multi-format Document IR parser, and Parent-Child chunker."""

from __future__ import annotations

import io
import zipfile

from app.core.chunkers.parent_child import ParentChildChunker
from app.core.parsers.engine import _merge_cross_page_tables, parse_document
from app.core.parsers.ir import ParsedBlock
from app.core.tokenizer import HybridTokenizer


def _build_minimal_docx(heading: str, paragraph: str, table_rows: list[list[str]]) -> bytes:
    """Create a genuine OOXML .docx archive in memory for zero-dependency parser testing."""
    rows_xml = []
    for row in table_rows:
        cells = "".join(f"<w:tc><w:p><w:r><w:t>{c}</w:t></w:r></w:p></w:tc>" for c in row)
        rows_xml.append(f"<w:tr>{cells}</w:tr>")
    doc_xml = f"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
    <w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
      <w:body>
        <w:p>
          <w:pPr><w:pStyle w:val="Heading1"/></w:pPr>
          <w:r><w:t>{heading}</w:t></w:r>
        </w:p>
        <w:p><w:r><w:t>{paragraph}</w:t></w:r></w:p>
        <w:tbl>{''.join(rows_xml)}</w:tbl>
      </w:body>
    </w:document>"""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("word/document.xml", doc_xml.encode("utf-8"))
    return buf.getvalue()


def test_tokenizer_preserves_domain_glossary_and_tech_codes() -> None:
    tok = HybridTokenizer(["差旅报销", "ERR-5032"])
    tokens = tok.tokenize("接口报错 ERR-5032 触发熔断降级，查看差旅报销标准")
    assert "err-5032" in tokens
    assert "差旅报销" in tokens
    assert "熔断降级" in tokens

    dw_code, sw_code = tok.recommend_rrf_weights("ERR-5032 错误码原因")
    dw_sem, sw_sem = tok.recommend_rrf_weights("请介绍一下公司整体文化价值观")
    assert sw_code > dw_code
    assert dw_sem > sw_sem


def test_docx_parser_extracts_headings_paragraphs_and_markdown_table() -> None:
    raw = _build_minimal_docx(
        "差旅补贴规定",
        "出差须提前 24 小时提交审批。",
        [["城市", "住宿上限"], ["一线城市", "650元"], ["二线城市", "380元"]],
    )
    parsed = parse_document(raw, "policy.docx")
    assert parsed.parser_engine == "docx_xml_stdlib_v1"
    types = [b.block_type for b in parsed.blocks]
    assert types == ["heading", "paragraph", "table"]
    assert parsed.blocks[2].heading_path == ["差旅补贴规定"]
    assert "| 城市 | 住宿上限 |" in parsed.blocks[2].text
    assert "| 一线城市 | 650元 |" in parsed.blocks[2].text


def test_cross_page_table_merging() -> None:
    b1 = ParsedBlock(
        block_type="table",
        text="| 城市 | 上限 |\n| --- | --- |\n| 北京 | 650 |",
        heading_path=["第二章"],
        page_num=2,
    )
    b2 = ParsedBlock(
        block_type="table",
        text="| 城市 | 上限 |\n| --- | --- |\n| 杭州 | 500 |",
        heading_path=["第二章"],
        page_num=3,
    )
    merged = _merge_cross_page_tables([b1, b2])
    assert len(merged) == 1
    assert "| 北京 | 650 |" in merged[0].text
    assert "| 杭州 | 500 |" in merged[0].text
    assert merged[0].metadata["cross_page_merged"] == "true"
    assert merged[0].metadata["end_page"] == "3"


def test_parent_child_chunker_repeats_table_headers_and_separates_dual_text() -> None:
    rows = "\n".join(f"| 城市{i} | {300 + i * 10} 元/晚 | 需部门总监审批且附详细说明条目 {i} |" for i in range(1, 22))
    md = f"""# 第二章 城市标准

## 2.1 详细补贴表

| 城市名称 | 住宿上限 | 审批要求说明 |
| --- | --- | --- |
{rows}
"""
    parsed = parse_document(md.encode("utf-8"), "travel.md")
    chunker = ParentChildChunker(parent_max_tokens=1200, child_target_tokens=130, child_overlap_tokens=20)
    parents = chunker.chunk(parsed, doc_id="doc_1", version=1)

    assert len(parents) >= 1
    table_children = [c for p in parents for c in p.children if c.block_type == "table"]
    assert len(table_children) >= 2
    for ch in table_children:
        # Every split child chunk MUST preserve table header + divider
        assert ch.raw_text.startswith("| 城市名称 | 住宿上限 | 审批要求说明 |")
        assert "| --- | --- | --- |" in ch.raw_text
        # Dual-text separation: raw_text untouched, contextual_text enriched
        assert not ch.raw_text.startswith("[文档:")
        assert ch.contextual_text.startswith("[文档: travel.md | 章节: 第二章 城市标准 > 2.1 详细补贴表]")
