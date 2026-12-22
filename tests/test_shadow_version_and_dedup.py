"""Tests for SHA-256 dedup, Shadow-Version zero-dirty-read failure isolation, atomic cutover & rollback."""

from __future__ import annotations

import pytest

from app.core.providers.local_engine import LocalDeterministicEmbedder
from app.services.container import ServiceContainer


class _FailingEmbedder:
    provider_name = "broken"
    model_name = "broken-embed"

    async def embed_texts(self, texts: list[str]) -> list[list[float]]:
        raise RuntimeError("Simulated embedding provider outage")


@pytest.mark.asyncio
async def test_sha256_dedup_shadow_cutover_failure_isolation_and_rollback(
    isolated_container: ServiceContainer,
) -> None:
    c = isolated_container
    kb = c.store.create_kb(name="测试库")
    kb_id = kb["kb_id"]
    embedder = LocalDeterministicEmbedder()

    # 1. Ingest v1
    v1_content = "# 报销规范\n一线城市住宿标准为 600 元/晚。".encode("utf-8")
    job1 = await c.ingestion_service.ingest_bytes(
        kb_id=kb_id,
        filename="policy.md",
        raw_bytes=v1_content,
        embedder=embedder,
        sync=True,
    )
    assert job1["status"] == "READY"
    assert job1["version"] == 1
    doc_id = job1["doc_id"]
    epoch_after_v1 = c.store.get_kb(kb_id)["index_epoch"]
    assert epoch_after_v1 == 2

    # 2. Exact duplicate upload triggers SHA-256 dedup without bumping epoch
    dup_job = await c.ingestion_service.ingest_bytes(
        kb_id=kb_id,
        filename="policy_copy.md",
        raw_bytes=v1_content,
        embedder=embedder,
        sync=True,
    )
    assert dup_job["status"] == "DEDUP_SKIPPED"
    assert dup_job["deduplicated"] is True
    assert c.store.get_kb(kb_id)["index_epoch"] == epoch_after_v1

    # 3. Failing Shadow Version v2 MUST NOT disturb active v1!
    v2_bad = "# 报销规范 v2\n一线城市住宿标准提升至 800 元/晚。".encode("utf-8")
    failed_job = await c.ingestion_service.ingest_bytes(
        kb_id=kb_id,
        filename="policy.md",
        raw_bytes=v2_bad,
        embedder=_FailingEmbedder(),  # type: ignore[arg-type]
        doc_id=doc_id,
        sync=True,
    )
    assert failed_job["status"] == "FAILED"
    doc = c.store.get_document(doc_id)
    assert doc["active_version"] == 1
    assert doc["status"] == "READY"
    # Verify v1 is still searchable and v2 leaked zero rows
    hits = c.store.search_fts5(kb_id=kb_id, fts_query='"600"', allowed_roles=["public"])
    assert len(hits) >= 1
    leaked = c.store.search_fts5(kb_id=kb_id, fts_query='"800"', allowed_roles=["public"])
    assert len(leaked) == 0

    # 4. Successful Shadow Version v3 atomically cuts over and bumps index_epoch
    v3_ok = "# 报销规范 v3\n一线城市住宿标准调整为 720 元/晚。".encode("utf-8")
    job3 = await c.ingestion_service.ingest_bytes(
        kb_id=kb_id,
        filename="policy.md",
        raw_bytes=v3_ok,
        embedder=embedder,
        doc_id=doc_id,
        sync=True,
    )
    assert job3["status"] == "READY"
    assert job3["version"] == 3
    assert c.store.get_document(doc_id)["active_version"] == 3
    assert c.store.get_kb(kb_id)["index_epoch"] == epoch_after_v1 + 1
    assert len(c.store.search_fts5(kb_id=kb_id, fts_query='"720"', allowed_roles=["public"])) >= 1
    assert len(c.store.search_fts5(kb_id=kb_id, fts_query='"600"', allowed_roles=["public"])) == 0

    # 5. Atomic Rollback back to v1 restores 600 and bumps index_epoch again
    rolled = c.store.rollback_document_version(doc_id, 1)
    assert rolled is not None and rolled["active_version"] == 1
    assert c.store.get_kb(kb_id)["index_epoch"] == epoch_after_v1 + 2
    assert len(c.store.search_fts5(kb_id=kb_id, fts_query='"600"', allowed_roles=["public"])) >= 1
    assert len(c.store.search_fts5(kb_id=kb_id, fts_query='"720"', allowed_roles=["public"])) == 0
