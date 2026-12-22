"""Document Ingestion Service with SHA-256 deduplication, Shadow Versions & Atomic Cutover.

Adapts cleanly to both runtime topologies:
- Persistent server (Docker / local uvicorn): runs ingestion asynchronously via asyncio Task
  while returning job_id immediately so UI tracks real-time stage progression.
- Serverless (Vercel): executes inline within the request lifecycle (or when `sync=True`)
  so serverless instance freeze never kills an in-flight indexing job.
"""

from __future__ import annotations

import asyncio
import hashlib
import time
import uuid

from app.config import Settings
from app.core.chunkers.parent_child import ParentChildChunker
from app.core.parsers.engine import parse_document
from app.core.providers.base import EmbeddingClient
from app.core.tokenizer import HybridTokenizer
from app.infra.sqlite_store import SQLiteStore
from app.infra.vector_store import VectorRecord, VectorStore


class IngestionService:
    def __init__(
        self,
        *,
        settings: Settings,
        store: SQLiteStore,
        vector_store: VectorStore,
    ) -> None:
        self.settings = settings
        self.store = store
        self.vector_store = vector_store
        self.chunker = ParentChildChunker()
        self._bg_tasks: set[asyncio.Task] = set()

    @staticmethod
    def compute_hash(raw_bytes: bytes) -> str:
        return hashlib.sha256(raw_bytes).hexdigest()

    async def ingest_bytes(
        self,
        *,
        kb_id: str,
        filename: str,
        raw_bytes: bytes,
        embedder: EmbeddingClient,
        title: str | None = None,
        acl_roles: list[str] | None = None,
        doc_id: str | None = None,
        chunking_strategy: str = "parent_child",
        sync: bool | None = None,
    ) -> dict:
        kb = self.store.get_kb(kb_id)
        if not kb:
            raise ValueError(f"知识库不存在: {kb_id}")

        display_title = (title or filename).strip()
        file_hash = self.compute_hash(raw_bytes)
        effective_roles = sorted(set(acl_roles or kb["default_acl_roles"] or ["public"]))
        job_id = f"job_{uuid.uuid4().hex[:10]}"

        # Content-Hash deduplication (unless updating a specific doc_id to a different version)
        if not doc_id:
            dup = self.store.find_document_by_hash(kb_id, file_hash)
            if dup:
                return self.store.upsert_job(
                    job_id=job_id,
                    kb_id=kb_id,
                    doc_id=dup["doc_id"],
                    version=dup["active_version"],
                    status="DEDUP_SKIPPED",
                    progress_pct=100,
                    warnings=[f"检测到与现有文档《{dup['title']}》(v{dup['active_version']}) 完全相同的 SHA-256 哈希，已自动去重跳过。"],
                    deduplicated=True,
                    parent_chunks=dup["parent_chunk_count"],
                    child_chunks=dup["child_chunk_count"],
                )

        # Allocate Shadow Version (does NOT alter currently active_version!)
        ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else "txt"
        prepared_doc_id, shadow_version = self.store.prepare_shadow_version(
            kb_id=kb_id,
            title=display_title,
            source_type=ext,
            file_hash=file_hash,
            acl_roles=effective_roles,
            doc_id=doc_id,
        )

        job = self.store.upsert_job(
            job_id=job_id,
            kb_id=kb_id,
            doc_id=prepared_doc_id,
            version=shadow_version,
            status="PENDING",
            progress_pct=5,
        )

        # Inline execution on Vercel Serverless or explicit sync calls; async task in persistent mode
        run_inline = sync if sync is not None else self.settings.is_vercel
        if run_inline:
            return await self._execute_pipeline(
                job_id=job_id,
                kb_id=kb_id,
                doc_id=prepared_doc_id,
                version=shadow_version,
                filename=filename,
                display_title=display_title,
                file_hash=file_hash,
                raw_bytes=raw_bytes,
                acl_roles=effective_roles,
                custom_glossary=kb["custom_glossary"],
                chunking_strategy=chunking_strategy,
                embedder=embedder,
            )

        task = asyncio.create_task(
            self._execute_pipeline(
                job_id=job_id,
                kb_id=kb_id,
                doc_id=prepared_doc_id,
                version=shadow_version,
                filename=filename,
                display_title=display_title,
                file_hash=file_hash,
                raw_bytes=raw_bytes,
                acl_roles=effective_roles,
                custom_glossary=kb["custom_glossary"],
                chunking_strategy=chunking_strategy,
                embedder=embedder,
            )
        )
        self._bg_tasks.add(task)
        task.add_done_callback(self._bg_tasks.discard)
        return job

    async def _execute_pipeline(
        self,
        *,
        job_id: str,
        kb_id: str,
        doc_id: str,
        version: int,
        filename: str,
        display_title: str,
        file_hash: str,
        raw_bytes: bytes,
        acl_roles: list[str],
        custom_glossary: list[str],
        chunking_strategy: str,
        embedder: EmbeddingClient,
    ) -> dict:
        timings: dict[str, float] = {}
        warnings: list[str] = []
        try:
            # Stage 1: Layout-Aware Parsing -> Document IR
            self.store.upsert_job(
                job_id=job_id,
                kb_id=kb_id,
                doc_id=doc_id,
                version=version,
                status="PARSING",
                progress_pct=20,
                stage_timings_ms=timings,
            )
            t0 = time.perf_counter()
            parsed = await asyncio.to_thread(parse_document, raw_bytes, filename, display_title)
            timings["parsing_ms"] = round((time.perf_counter() - t0) * 1000, 2)
            warnings.extend(parsed.warnings)
            if not parsed.blocks:
                raise ValueError("未能从文档中提取出有效文本内容（可能是空白文档或纯扫描件）。")

            # Stage 2: Parent-Child Chunking (Small-to-Big + Table Header Preservation)
            self.store.upsert_job(
                job_id=job_id,
                kb_id=kb_id,
                doc_id=doc_id,
                version=version,
                status="CHUNKING",
                progress_pct=45,
                stage_timings_ms=timings,
                warnings=warnings,
            )
            t1 = time.perf_counter()
            parents = self.chunker.chunk(
                parsed,
                doc_id=doc_id,
                version=version,
                strategy=chunking_strategy,
            )
            all_children = [c for p in parents for c in p.children]
            if not all_children:
                raise ValueError("分块结果为空，请检查文档内容。")
            timings["chunking_ms"] = round((time.perf_counter() - t1) * 1000, 2)

            # Stage 3: Dense Embedding over contextual_text
            self.store.upsert_job(
                job_id=job_id,
                kb_id=kb_id,
                doc_id=doc_id,
                version=version,
                status="EMBEDDING",
                progress_pct=70,
                stage_timings_ms=timings,
                warnings=warnings,
                parent_chunks=len(parents),
                child_chunks=len(all_children),
            )
            t2 = time.perf_counter()
            ctx_texts = [c.contextual_text for c in all_children]
            vectors = await embedder.embed_texts(ctx_texts)
            if len(vectors) != len(all_children):
                raise RuntimeError("Embedding 返回向量数与分块数不一致。")
            timings["embedding_ms"] = round((time.perf_counter() - t2) * 1000, 2)

            # Stage 4: Dual Write (SQLite Chunks + FTS5 Sparse + VectorStore) & Atomic Shadow Cutover
            self.store.upsert_job(
                job_id=job_id,
                kb_id=kb_id,
                doc_id=doc_id,
                version=version,
                status="INDEXING",
                progress_pct=88,
                stage_timings_ms=timings,
                warnings=warnings,
                parent_chunks=len(parents),
                child_chunks=len(all_children),
            )
            t3 = time.perf_counter()
            tokenizer = HybridTokenizer(custom_glossary)
            p_cnt, c_cnt = self.store.write_shadow_chunks_and_fts(
                kb_id=kb_id,
                doc_id=doc_id,
                version=version,
                parents=parents,
                tokenizer=tokenizer,
                parser_engine=parsed.parser_engine,
                warnings=warnings,
            )
            vec_records = [
                VectorRecord(
                    child_id=child.child_id,
                    parent_id=child.parent_id,
                    doc_id=doc_id,
                    version=version,
                    vector=vec,
                )
                for child, vec in zip(all_children, vectors)
            ]
            await self.vector_store.upsert(
                kb_id=kb_id,
                doc_id=doc_id,
                version=version,
                acl_roles=acl_roles,
                records=vec_records,
            )

            # Atomic Cutover: flip active_version & bump kb.index_epoch += 1
            self.store.activate_document_version(
                kb_id=kb_id,
                doc_id=doc_id,
                version=version,
                file_hash=file_hash,
            )
            timings["indexing_cutover_ms"] = round((time.perf_counter() - t3) * 1000, 2)

            return self.store.upsert_job(
                job_id=job_id,
                kb_id=kb_id,
                doc_id=doc_id,
                version=version,
                status="READY",
                progress_pct=100,
                stage_timings_ms=timings,
                warnings=warnings,
                parent_chunks=p_cnt,
                child_chunks=c_cnt,
            )
        except Exception as exc:
            # Clean up failed shadow artifacts without ever breaking active_version
            self.store.fail_shadow_version(doc_id, version)
            try:
                await self.vector_store.delete_document_version(doc_id, version)
            except Exception:
                pass
            return self.store.upsert_job(
                job_id=job_id,
                kb_id=kb_id,
                doc_id=doc_id,
                version=version,
                status="FAILED",
                progress_pct=100,
                stage_timings_ms=timings,
                warnings=warnings,
                error_message=str(exc),
            )
