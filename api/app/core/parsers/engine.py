"""Multi-format layout-aware document parsing engine.

Supports:
- Markdown (.md): exact heading-tree stack, fenced code blocks, GFM tables
- Plain text (.txt): Chinese/numeric section heading heuristics, paragraph blocks
- Word (.docx): pure-Python ZIP + word/document.xml parser (headings, paragraphs, tables -> Markdown)
- PDF (.pdf):
  * Full mode (Docker): PyMuPDF (`fitz`) column-ordered blocks + `pdfplumber` tables
  * Serverless/Lightweight mode (Vercel): `pypdf` layout extraction + table heuristics
  * Cross-page table continuation merging (same column count across page boundary)
  * Explicit scanned-page detection & OCR warning emission (never silent skip)
"""

from __future__ import annotations

import io
import re
import zipfile
from xml.etree import ElementTree as ET

from app.core.parsers.ir import ParsedBlock, ParsedDocument

_MD_HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*#*$")
_MD_TABLE_SEP_RE = re.compile(r"^\s*\|?(?:\s*:?-{2,}:?\s*\|)+\s*:?-{2,}:?\s*\|?\s*$")
_CN_CHAPTER_RE = re.compile(r"^(第[一二三四五六七八九十百零\d]+[章节篇条部分][\s:：].*|\d+(?:\.\d+){0,2}\s+\S.*)$")


def _push_heading(stack: list[tuple[int, str]], level: int, title: str) -> list[str]:
    cleaned = title.strip()
    while stack and stack[-1][0] >= level:
        stack.pop()
    stack.append((level, cleaned))
    return [item[1] for item in stack]


def _rows_to_markdown_table(rows: list[list[str]]) -> str:
    cleaned_rows: list[list[str]] = []
    max_cols = 0
    for row in rows:
        cells = [re.sub(r"\s+", " ", (c or "").strip()).replace("|", "\\|") for c in row]
        if any(cells):
            cleaned_rows.append(cells)
            max_cols = max(max_cols, len(cells))
    if not cleaned_rows or max_cols == 0:
        return ""
    padded = [r + [""] * (max_cols - len(r)) for r in cleaned_rows]
    header = padded[0]
    sep = ["---"] * max_cols
    lines = [
        "| " + " | ".join(header) + " |",
        "| " + " | ".join(sep) + " |",
    ]
    for row in padded[1:]:
        lines.append("| " + " | ".join(row) + " |")
    return "\n".join(lines)


def _count_md_table_cols(table_md: str) -> int:
    first_line = table_md.splitlines()[0].strip() if table_md.strip() else ""
    if "|" not in first_line:
        return 0
    return len([c for c in first_line.strip("|").split("|")])


def _merge_cross_page_tables(blocks: list[ParsedBlock]) -> list[ParsedBlock]:
    """Merge tables split across consecutive pages when column counts match."""
    if not blocks:
        return blocks
    merged: list[ParsedBlock] = []
    for blk in blocks:
        if (
            merged
            and blk.block_type == "table"
            and merged[-1].block_type == "table"
            and blk.page_num == merged[-1].page_num + 1
        ):
            prev_cols = _count_md_table_cols(merged[-1].text)
            curr_cols = _count_md_table_cols(blk.text)
            if prev_cols > 1 and prev_cols == curr_cols:
                curr_lines = blk.text.splitlines()
                prev_header = merged[-1].text.splitlines()[0].strip()
                # Skip duplicated header+separator if repeated on next page, else skip synthetic separator
                body_start = 2 if len(curr_lines) >= 2 and curr_lines[0].strip() == prev_header else 0
                if body_start == 0 and len(curr_lines) >= 2 and _MD_TABLE_SEP_RE.match(curr_lines[1]):
                    # Keep first row as data row, drop separator line
                    extra_lines = [curr_lines[0]] + curr_lines[2:]
                else:
                    extra_lines = curr_lines[body_start:]
                merged[-1].text = merged[-1].text + "\n" + "\n".join(extra_lines)
                merged[-1].metadata["cross_page_merged"] = "true"
                merged[-1].metadata["end_page"] = str(blk.page_num)
                continue
        merged.append(blk)
    return merged


def parse_markdown(content: str, title: str) -> ParsedDocument:
    """Parse Markdown into heading-scoped paragraphs, tables, and fenced code blocks."""
    doc = ParsedDocument(title=title, source_type="markdown", parser_engine="markdown_ast_v1")
    lines = content.replace("\r\n", "\n").split("\n")
    stack: list[tuple[int, str]] = []
    i = 0
    n = len(lines)

    while i < n:
        line = lines[i]
        stripped = line.strip()

        if not stripped:
            i += 1
            continue

        # 1. Fenced code block
        if stripped.startswith("```"):
            fence = stripped[:3]
            code_lines = [line]
            i += 1
            while i < n:
                code_lines.append(lines[i])
                if lines[i].strip().startswith(fence):
                    i += 1
                    break
                i += 1
            doc.blocks.append(
                ParsedBlock(
                    block_type="code",
                    text="\n".join(code_lines).strip(),
                    heading_path=[h[1] for h in stack],
                    page_num=1,
                )
            )
            continue

        # 2. Markdown heading
        hm = _MD_HEADING_RE.match(stripped)
        if hm:
            level = len(hm.group(1))
            heading_text = hm.group(2).strip()
            path = _push_heading(stack, level, heading_text)
            doc.blocks.append(
                ParsedBlock(
                    block_type="heading",
                    text=heading_text,
                    heading_path=path,
                    heading_level=level,
                    page_num=1,
                )
            )
            i += 1
            continue

        # 3. GFM Table
        if "|" in stripped and i + 1 < n and _MD_TABLE_SEP_RE.match(lines[i + 1].strip()):
            table_lines = [line.strip(), lines[i + 1].strip()]
            i += 2
            while i < n and "|" in lines[i] and lines[i].strip():
                table_lines.append(lines[i].strip())
                i += 1
            doc.blocks.append(
                ParsedBlock(
                    block_type="table",
                    text="\n".join(table_lines),
                    heading_path=[h[1] for h in stack],
                    page_num=1,
                )
            )
            continue

        # 4. Paragraph / list aggregation until blank line or structural break
        para_lines = [line]
        i += 1
        while i < n:
            nxt = lines[i]
            nxt_s = nxt.strip()
            if not nxt_s or nxt_s.startswith("```") or _MD_HEADING_RE.match(nxt_s):
                break
            if "|" in nxt_s and i + 1 < n and _MD_TABLE_SEP_RE.match(lines[i + 1].strip()):
                break
            para_lines.append(nxt)
            i += 1

        raw_para = "\n".join(para_lines).strip()
        is_list = all(
            re.match(r"^\s*(?:[-*+]|\d+\.)\s+", ln) for ln in para_lines if ln.strip()
        )
        doc.blocks.append(
            ParsedBlock(
                block_type="list" if is_list else "paragraph",
                text=raw_para,
                heading_path=[h[1] for h in stack],
                page_num=1,
            )
        )

    return doc


def parse_plain_text(content: str, title: str) -> ParsedDocument:
    """Parse plain text using chapter/numeric heading heuristics."""
    doc = ParsedDocument(title=title, source_type="text", parser_engine="text_heuristic_v1")
    stack: list[tuple[int, str]] = []
    paragraphs = re.split(r"\n\s*\n", content.replace("\r\n", "\n"))
    for para in paragraphs:
        cleaned = para.strip()
        if not cleaned:
            continue
        lines = [ln.strip() for ln in cleaned.splitlines() if ln.strip()]
        if len(lines) == 1 and len(lines[0]) <= 80 and _CN_CHAPTER_RE.match(lines[0]):
            level = 1 if lines[0].startswith("第") or "." not in lines[0].split()[0] else 2
            path = _push_heading(stack, level, lines[0])
            doc.blocks.append(
                ParsedBlock(
                    block_type="heading",
                    text=lines[0],
                    heading_path=path,
                    heading_level=level,
                    page_num=1,
                )
            )
        else:
            doc.blocks.append(
                ParsedBlock(
                    block_type="paragraph",
                    text=cleaned,
                    heading_path=[h[1] for h in stack],
                    page_num=1,
                )
            )
    return doc


def parse_docx(raw_bytes: bytes, title: str) -> ParsedDocument:
    """Zero-dependency pure-Python DOCX parser preserving headings and tables."""
    doc = ParsedDocument(title=title, source_type="docx", parser_engine="docx_xml_stdlib_v1")
    ns = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
    stack: list[tuple[int, str]] = []

    with zipfile.ZipFile(io.BytesIO(raw_bytes)) as zf:
        if "word/document.xml" not in zf.namelist():
            doc.warnings.append("DOCX 缺少 word/document.xml 正文节点。")
            return doc
        xml_bytes = zf.read("word/document.xml")

    root = ET.fromstring(xml_bytes)
    body = root.find("w:body", ns)
    if body is None:
        return doc

    for child in list(body):
        tag = child.tag.rsplit("}", 1)[-1]
        if tag == "p":
            texts = [t.text or "" for t in child.findall(".//w:t", ns)]
            text = "".join(texts).strip()
            if not text:
                continue
            style_el = child.find("./w:pPr/w:pStyle", ns)
            style_val = (
                style_el.attrib.get(f"{{{ns['w']}}}val", "") if style_el is not None else ""
            )
            heading_match = re.match(r"^(?:Heading|标题)\s*(\d)$", style_val, re.IGNORECASE)
            if heading_match:
                level = int(heading_match.group(1))
                path = _push_heading(stack, level, text)
                doc.blocks.append(
                    ParsedBlock(
                        block_type="heading",
                        text=text,
                        heading_path=path,
                        heading_level=level,
                        page_num=1,
                    )
                )
            else:
                doc.blocks.append(
                    ParsedBlock(
                        block_type="paragraph",
                        text=text,
                        heading_path=[h[1] for h in stack],
                        page_num=1,
                    )
                )
        elif tag == "tbl":
            rows: list[list[str]] = []
            for tr in child.findall("./w:tr", ns):
                row_cells: list[str] = []
                for tc in tr.findall("./w:tc", ns):
                    cell_text = "".join(t.text or "" for t in tc.findall(".//w:t", ns)).strip()
                    row_cells.append(cell_text)
                if row_cells:
                    rows.append(row_cells)
            md_table = _rows_to_markdown_table(rows)
            if md_table:
                doc.blocks.append(
                    ParsedBlock(
                        block_type="table",
                        text=md_table,
                        heading_path=[h[1] for h in stack],
                        page_num=1,
                    )
                )

    return doc


def _extract_tables_from_text_lines(lines: list[str]) -> list[tuple[str, str]]:
    """Heuristic table detector for lightweight PDF text streams (multi-space / tab columns)."""
    result: list[tuple[str, str]] = []
    i = 0
    n = len(lines)
    while i < n:
        # Check if >= 2 consecutive lines have consistent 2+ multi-space separated columns
        if re.search(r"\S\s{2,}\S", lines[i]):
            run: list[list[str]] = []
            j = i
            while j < n and re.search(r"\S\s{2,}\S", lines[j]):
                cols = [c.strip() for c in re.split(r"\s{2,}|\t+", lines[j].strip()) if c.strip()]
                if len(cols) >= 2:
                    run.append(cols)
                    j += 1
                else:
                    break
            if len(run) >= 3 and len({len(r) for r in run}) <= 2:
                result.append(("table", _rows_to_markdown_table(run)))
                i = j
                continue
        result.append(("line", lines[i]))
        i += 1
    return result


def parse_pdf(raw_bytes: bytes, title: str) -> ParsedDocument:
    """Layout-aware PDF parser with two-column sorting, table extraction, and scan alerts.

    Uses PyMuPDF (`fitz`) + `pdfplumber` when installed (full Docker image), and falls back
    gracefully to pure-Python `pypdf` on lightweight Serverless runtimes (Vercel).
    """
    # Prefer PyMuPDF + pdfplumber when available
    try:
        import fitz  # type: ignore[import-not-found]

        return _parse_pdf_pymupdf(raw_bytes, title, fitz)
    except ImportError:
        pass

    return _parse_pdf_pypdf(raw_bytes, title)


def _parse_pdf_pymupdf(raw_bytes: bytes, title: str, fitz: object) -> ParsedDocument:
    doc = ParsedDocument(title=title, source_type="pdf", parser_engine="pymupdf_layout_v1")
    stack: list[tuple[int, str]] = []
    pdf_doc = fitz.open(stream=raw_bytes, filetype="pdf")  # type: ignore[attr-defined]
    doc.page_count = len(pdf_doc)

    pdfplumber_mod = None
    try:
        import pdfplumber  # type: ignore[import-not-found]

        pdfplumber_mod = pdfplumber.open(io.BytesIO(raw_bytes))
    except ImportError:
        pdfplumber_mod = None

    try:
        for page_idx in range(len(pdf_doc)):
            page_num = page_idx + 1
            page = pdf_doc[page_idx]
            page_width = float(page.rect.width or 595.0)
            raw_blocks = page.get_text("blocks")

            # Extract structured tables via pdfplumber if present
            table_bboxes: list[tuple[float, float, float, float]] = []
            if pdfplumber_mod is not None:
                pl_page = pdfplumber_mod.pages[page_idx]
                for tbl in pl_page.find_tables():
                    extracted = tbl.extract()
                    if extracted:
                        md_tbl = _rows_to_markdown_table(
                            [[c or "" for c in row] for row in extracted]
                        )
                        if md_tbl:
                            bbox = [round(float(v), 1) for v in tbl.bbox]
                            table_bboxes.append(tuple(tbl.bbox))
                            doc.blocks.append(
                                ParsedBlock(
                                    block_type="table",
                                    text=md_tbl,
                                    heading_path=[h[1] for h in stack],
                                    page_num=page_num,
                                    bbox=bbox,
                                )
                            )

            # Column-aware reading order: classify left vs right column for two-column PDFs
            text_blocks = []
            total_chars = 0
            for b in raw_blocks:
                x0, y0, x1, y1, text, _, btype = b[:7]
                if btype != 0:
                    continue
                cleaned = (text or "").strip()
                if not cleaned:
                    continue
                total_chars += len(cleaned)
                # Skip blocks overlapping already extracted tables
                if any(
                    x0 >= tx0 - 4 and x1 <= tx1 + 4 and y0 >= ty0 - 4 and y1 <= ty1 + 4
                    for tx0, ty0, tx1, ty1 in table_bboxes
                ):
                    continue
                col_bucket = 0 if (x1 <= page_width * 0.54) else (1 if x0 >= page_width * 0.46 else 0)
                text_blocks.append((col_bucket, y0, x0, [round(x0, 1), round(y0, 1), round(x1, 1), round(y1, 1)], cleaned))

            if total_chars < 25 and len(page.get_images()) > 0:
                doc.scanned_pages.append(page_num)
                doc.warnings.append(
                    f"第 {page_num} 页疑似扫描件/纯图片页（仅提取到 {total_chars} 字符），建议配置视觉模型或 OCR 通道。"
                )
                continue

            text_blocks.sort(key=lambda item: (item[0], item[1], item[2]))
            for _, _, _, bbox, cleaned in text_blocks:
                if len(cleaned) <= 80 and "\n" not in cleaned and _CN_CHAPTER_RE.match(cleaned):
                    level = 1 if cleaned.startswith("第") else 2
                    path = _push_heading(stack, level, cleaned)
                    doc.blocks.append(
                        ParsedBlock(
                            block_type="heading",
                            text=cleaned,
                            heading_path=path,
                            heading_level=level,
                            page_num=page_num,
                            bbox=bbox,
                        )
                    )
                else:
                    doc.blocks.append(
                        ParsedBlock(
                            block_type="paragraph",
                            text=cleaned,
                            heading_path=[h[1] for h in stack],
                            page_num=page_num,
                            bbox=bbox,
                        )
                    )
    finally:
        pdf_doc.close()
        if pdfplumber_mod is not None:
            pdfplumber_mod.close()

    doc.blocks = _merge_cross_page_tables(doc.blocks)
    return doc


def _parse_pdf_pypdf(raw_bytes: bytes, title: str) -> ParsedDocument:
    from pypdf import PdfReader

    doc = ParsedDocument(title=title, source_type="pdf", parser_engine="pypdf_layout_v1")
    stack: list[tuple[int, str]] = []
    reader = PdfReader(io.BytesIO(raw_bytes))
    doc.page_count = len(reader.pages)

    for idx, page in enumerate(reader.pages):
        page_num = idx + 1
        try:
            text = page.extract_text(extraction_mode="layout") or ""
        except Exception:
            text = page.extract_text() or ""

        non_ws = re.sub(r"\s+", "", text)
        if len(non_ws) < 20:
            doc.scanned_pages.append(page_num)
            doc.warnings.append(
                f"第 {page_num} 页有效文本密度过低（{len(non_ws)} 字符），疑似扫描件或图表页，建议启用 OCR / VLM 解析。"
            )
            continue

        lines = [ln.rstrip() for ln in text.replace("\r\n", "\n").splitlines() if ln.strip()]
        segmented = _extract_tables_from_text_lines(lines)
        para_buf: list[str] = []

        def _flush_para() -> None:
            if not para_buf:
                return
            joined = "\n".join(para_buf).strip()
            para_buf.clear()
            if joined:
                doc.blocks.append(
                    ParsedBlock(
                        block_type="paragraph",
                        text=joined,
                        heading_path=[h[1] for h in stack],
                        page_num=page_num,
                    )
                )

        for kind, val in segmented:
            if kind == "table":
                _flush_para()
                doc.blocks.append(
                    ParsedBlock(
                        block_type="table",
                        text=val,
                        heading_path=[h[1] for h in stack],
                        page_num=page_num,
                    )
                )
            else:
                line_s = val.strip()
                if len(line_s) <= 80 and _CN_CHAPTER_RE.match(line_s):
                    _flush_para()
                    level = 1 if line_s.startswith("第") or "." not in line_s.split()[0] else 2
                    path = _push_heading(stack, level, line_s)
                    doc.blocks.append(
                        ParsedBlock(
                            block_type="heading",
                            text=line_s,
                            heading_path=path,
                            heading_level=level,
                            page_num=page_num,
                        )
                    )
                else:
                    para_buf.append(line_s)
        _flush_para()

    doc.blocks = _merge_cross_page_tables(doc.blocks)
    return doc


def parse_document(raw_bytes: bytes, filename: str, title: str | None = None) -> ParsedDocument:
    """Dispatch document bytes to the matching format parser."""
    display_title = title or filename
    lower = filename.lower()
    if lower.endswith(".pdf"):
        return parse_pdf(raw_bytes, display_title)
    if lower.endswith(".docx"):
        return parse_docx(raw_bytes, display_title)
    text = raw_bytes.decode("utf-8", errors="replace")
    if lower.endswith(".md") or lower.endswith(".markdown"):
        return parse_markdown(text, display_title)
    return parse_plain_text(text, display_title)
