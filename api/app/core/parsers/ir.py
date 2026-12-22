"""Unified Document Intermediate Representation (Document IR).

Every parser (PDF / DOCX / Markdown / TXT) normalizes source content into a
typed stream of `ParsedBlock` records carrying heading hierarchy, page number,
and optional bounding box coordinates. Downstream chunkers consume ONLY this IR.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

BlockType = Literal["heading", "paragraph", "table", "code", "list", "image_note"]


@dataclass
class ParsedBlock:
    block_type: BlockType
    text: str
    heading_path: list[str] = field(default_factory=list)
    heading_level: int = 0
    page_num: int = 1
    bbox: list[float] | None = None
    metadata: dict[str, str] = field(default_factory=dict)

    @property
    def section_path_str(self) -> str:
        return " > ".join(self.heading_path) if self.heading_path else "正文"


@dataclass
class ParsedDocument:
    title: str
    source_type: str
    parser_engine: str
    blocks: list[ParsedBlock] = field(default_factory=list)
    page_count: int = 1
    warnings: list[str] = field(default_factory=list)
    scanned_pages: list[int] = field(default_factory=list)
