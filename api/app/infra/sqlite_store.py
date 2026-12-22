"""SQLite WAL Metadata Store + Persistent FTS5 Sparse BM25 Index + Shadow-Version Cutover.

Key production guarantees implemented here:
1. Shadow Indexing & Atomic Cutover: new document versions are written with `version = N+1`
   while `documents.active_version` remains `N`. Only after vectors + FTS5 succeed does
   `activate_document_version` atomically flip `active_version` and bump `kb.index_epoch += 1`.
2. Strict SQL Pre-filtering for RBAC & Active Version: `document_acl` join table enforces
   role intersection and `d.active_version = c.version` BEFORE FTS5 BM25 Top-K truncation.
3. Version Rollback: any previous READY version can be re-activated atomically while
   incrementing `index_epoch` to invalidate stale semantic cache entries immediately.
"""

from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from app.core.chunkers.parent_child import ChildChunkRecord, ParentChunkRecord
from app.core.tokenizer import HybridTokenizer


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


SCHEMA_SQL = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS knowledge_bases (
    kb_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    index_epoch INTEGER NOT NULL DEFAULT 1,
    default_acl_roles_json TEXT NOT NULL DEFAULT '["public"]',
    custom_glossary_json TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS documents (
    doc_id TEXT PRIMARY KEY,
    kb_id TEXT NOT NULL REFERENCES knowledge_bases(kb_id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    source_type TEXT NOT NULL,
    file_hash TEXT NOT NULL,
    active_version INTEGER NOT NULL DEFAULT 0,
    latest_version INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'PENDING',
    acl_roles_json TEXT NOT NULL DEFAULT '["public"]',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_documents_kb_hash ON documents(kb_id, file_hash);

CREATE TABLE IF NOT EXISTS document_acl (
    doc_id TEXT NOT NULL REFERENCES documents(doc_id) ON DELETE CASCADE,
    role TEXT NOT NULL,
    PRIMARY KEY (doc_id, role)
);

CREATE INDEX IF NOT EXISTS idx_document_acl_role ON document_acl(role, doc_id);

CREATE TABLE IF NOT EXISTS document_versions (
    doc_id TEXT NOT NULL REFERENCES documents(doc_id) ON DELETE CASCADE,
    version INTEGER NOT NULL,
    file_hash TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'PENDING',
    parser_engine TEXT NOT NULL DEFAULT '',
    warnings_json TEXT NOT NULL DEFAULT '[]',
    parent_count INTEGER NOT NULL DEFAULT 0,
    child_count INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    PRIMARY KEY (doc_id, version)
);

CREATE TABLE IF NOT EXISTS parent_chunks (
    parent_id TEXT PRIMARY KEY,
    kb_id TEXT NOT NULL REFERENCES knowledge_bases(kb_id) ON DELETE CASCADE,
    doc_id TEXT NOT NULL REFERENCES documents(doc_id) ON DELETE CASCADE,
    version INTEGER NOT NULL,
    chunk_index INTEGER NOT NULL,
    section_path TEXT NOT NULL,
    page_range TEXT NOT NULL,
    raw_text TEXT NOT NULL,
    token_count INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_parent_doc_ver ON parent_chunks(doc_id, version, chunk_index);

CREATE TABLE IF NOT EXISTS child_chunks (
    child_id TEXT PRIMARY KEY,
    parent_id TEXT NOT NULL REFERENCES parent_chunks(parent_id) ON DELETE CASCADE,
    kb_id TEXT NOT NULL REFERENCES knowledge_bases(kb_id) ON DELETE CASCADE,
    doc_id TEXT NOT NULL REFERENCES documents(doc_id) ON DELETE CASCADE,
    version INTEGER NOT NULL,
    chunk_index INTEGER NOT NULL,
    raw_text TEXT NOT NULL,
    contextual_text TEXT NOT NULL,
    section_path TEXT NOT NULL,
    block_type TEXT NOT NULL,
    page_num INTEGER NOT NULL,
    bbox_json TEXT,
    token_count INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_child_doc_ver ON child_chunks(doc_id, version, chunk_index);
CREATE INDEX IF NOT EXISTS idx_child_parent ON child_chunks(parent_id);

CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(
    child_id UNINDEXED,
    kb_id UNINDEXED,
    doc_id UNINDEXED,
    version UNINDEXED,
    tokens,
    tokenize = 'unicode61'
);

CREATE TABLE IF NOT EXISTS chunk_vectors (
    child_id TEXT PRIMARY KEY REFERENCES child_chunks(child_id) ON DELETE CASCADE,
    kb_id TEXT NOT NULL,
    doc_id TEXT NOT NULL,
    version INTEGER NOT NULL,
    dim INTEGER NOT NULL,
    vector_blob BLOB NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_chunk_vectors_kb ON chunk_vectors(kb_id, doc_id, version);

CREATE TABLE IF NOT EXISTS ingestion_jobs (
    job_id TEXT PRIMARY KEY,
    kb_id TEXT NOT NULL,
    doc_id TEXT NOT NULL,
    version INTEGER NOT NULL,
    status TEXT NOT NULL,
    progress_pct INTEGER NOT NULL DEFAULT 0,
    stage_timings_json TEXT NOT NULL DEFAULT '{}',
    warnings_json TEXT NOT NULL DEFAULT '[]',
    error_message TEXT NOT NULL DEFAULT '',
    deduplicated INTEGER NOT NULL DEFAULT 0,
    parent_chunks INTEGER NOT NULL DEFAULT 0,
    child_chunks INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS chat_sessions (
    session_id TEXT PRIMARY KEY,
    kb_id TEXT NOT NULL REFERENCES knowledge_bases(kb_id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS chat_messages (
    message_id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL REFERENCES chat_sessions(session_id) ON DELETE CASCADE,
    role TEXT NOT NULL,
    content TEXT NOT NULL,
    trace_id TEXT,
    citations_json TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_messages_session ON chat_messages(session_id, created_at);

CREATE TABLE IF NOT EXISTS retrieval_traces (
    trace_id TEXT PRIMARY KEY,
    kb_id TEXT NOT NULL,
    session_id TEXT NOT NULL,
    trace_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS chat_feedback (
    feedback_id TEXT PRIMARY KEY,
    trace_id TEXT NOT NULL,
    rating TEXT NOT NULL,
    reason_tag TEXT NOT NULL,
    comment TEXT NOT NULL DEFAULT '',
    promoted_case_id TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS eval_cases (
    case_id TEXT PRIMARY KEY,
    kb_id TEXT NOT NULL REFERENCES knowledge_bases(kb_id) ON DELETE CASCADE,
    question TEXT NOT NULL,
    category TEXT NOT NULL,
    expected_keywords_json TEXT NOT NULL DEFAULT '[]',
    expected_doc_titles_json TEXT NOT NULL DEFAULT '[]',
    reference_answer TEXT NOT NULL DEFAULT '',
    should_refuse INTEGER NOT NULL DEFAULT 0,
    user_roles_json TEXT NOT NULL DEFAULT '["public"]',
    conversation_history_json TEXT NOT NULL DEFAULT '[]',
    source TEXT NOT NULL DEFAULT 'manual',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS ablation_runs (
    run_id TEXT PRIMARY KEY,
    kb_id TEXT NOT NULL,
    case_count INTEGER NOT NULL,
    judge_mode TEXT NOT NULL,
    profiles_json TEXT NOT NULL,
    markdown_report TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS semantic_cache (
    cache_id TEXT PRIMARY KEY,
    kb_id TEXT NOT NULL,
    index_epoch INTEGER NOT NULL,
    acl_hash TEXT NOT NULL,
    strategy_hash TEXT NOT NULL,
    standalone_query TEXT NOT NULL,
    query_dim INTEGER NOT NULL,
    query_vec_blob BLOB NOT NULL,
    answer_text TEXT NOT NULL,
    citations_json TEXT NOT NULL,
    trace_snapshot_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_cache_lookup ON semantic_cache(kb_id, index_epoch, acl_hash, strategy_hash);
"""


class SQLiteStore:
    """Thread-safe SQLite WAL repository & FTS5 sparse BM25 engine."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=15.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode = WAL;")
        conn.execute("PRAGMA foreign_keys = ON;")
        conn.execute("PRAGMA busy_timeout = 5000;")
        return conn

    @contextmanager
    def connection(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            conn = self._connect()
            try:
                yield conn
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.close()

    def _init_schema(self) -> None:
        with self.connection() as conn:
            conn.executescript(SCHEMA_SQL)

    # ------------------------------------------------------------------
    # Knowledge Bases
    # ------------------------------------------------------------------

    def create_kb(
        self,
        *,
        name: str,
        description: str = "",
        default_acl_roles: list[str] | None = None,
        custom_glossary: list[str] | None = None,
        kb_id: str | None = None,
    ) -> dict[str, Any]:
        kid = kb_id or f"kb_{uuid.uuid4().hex[:10]}"
        now = utc_now()
        roles = sorted(set(default_acl_roles or ["public"]))
        glossary = sorted(set(t.strip() for t in (custom_glossary or []) if t.strip()))
        with self.connection() as conn:
            conn.execute(
                """
                INSERT INTO knowledge_bases (
                    kb_id, name, description, index_epoch,
                    default_acl_roles_json, custom_glossary_json, created_at, updated_at
                ) VALUES (?, ?, ?, 1, ?, ?, ?, ?)
                """,
                (kid, name, description, json.dumps(roles), json.dumps(glossary), now, now),
            )
        return self.get_kb(kid)  # type: ignore[return-value]

    def get_kb(self, kb_id: str) -> dict[str, Any] | None:
        with self.connection() as conn:
            row = conn.execute(
                "SELECT * FROM knowledge_bases WHERE kb_id = ?", (kb_id,)
            ).fetchone()
            if not row:
                return None
            return self._enrich_kb(conn, row)

    def list_kbs(self) -> list[dict[str, Any]]:
        with self.connection() as conn:
            rows = conn.execute(
                "SELECT * FROM knowledge_bases ORDER BY created_at ASC"
            ).fetchall()
            return [self._enrich_kb(conn, r) for r in rows]

    def update_kb(
        self,
        kb_id: str,
        *,
        name: str | None = None,
        description: str | None = None,
        default_acl_roles: list[str] | None = None,
        custom_glossary: list[str] | None = None,
    ) -> dict[str, Any] | None:
        existing = self.get_kb(kb_id)
        if not existing:
            return None
        new_name = name if name is not None else existing["name"]
        new_desc = description if description is not None else existing["description"]
        new_roles = (
            sorted(set(default_acl_roles))
            if default_acl_roles is not None
            else existing["default_acl_roles"]
        )
        new_glossary = (
            sorted(set(t.strip() for t in custom_glossary if t.strip()))
            if custom_glossary is not None
            else existing["custom_glossary"]
        )
        with self.connection() as conn:
            conn.execute(
                """
                UPDATE knowledge_bases
                SET name = ?, description = ?, default_acl_roles_json = ?,
                    custom_glossary_json = ?, updated_at = ?
                WHERE kb_id = ?
                """,
                (
                    new_name,
                    new_desc,
                    json.dumps(new_roles),
                    json.dumps(new_glossary),
                    utc_now(),
                    kb_id,
                ),
            )
        return self.get_kb(kb_id)

    def delete_kb(self, kb_id: str) -> bool:
        with self.connection() as conn:
            conn.execute("DELETE FROM chunks_fts WHERE kb_id = ?", (kb_id,))
            conn.execute("DELETE FROM semantic_cache WHERE kb_id = ?", (kb_id,))
            cur = conn.execute("DELETE FROM knowledge_bases WHERE kb_id = ?", (kb_id,))
            return cur.rowcount > 0

    def _enrich_kb(self, conn: sqlite3.Connection, row: sqlite3.Row) -> dict[str, Any]:
        kb_id = row["kb_id"]
        doc_count = conn.execute(
            "SELECT COUNT(*) FROM documents WHERE kb_id = ?", (kb_id,)
        ).fetchone()[0]
        parent_count = conn.execute(
            """
            SELECT COUNT(*) FROM parent_chunks p
            JOIN documents d ON d.doc_id = p.doc_id AND d.active_version = p.version
            WHERE p.kb_id = ?
            """,
            (kb_id,),
        ).fetchone()[0]
        child_count = conn.execute(
            """
            SELECT COUNT(*) FROM child_chunks c
            JOIN documents d ON d.doc_id = c.doc_id AND d.active_version = c.version
            WHERE c.kb_id = ?
            """,
            (kb_id,),
        ).fetchone()[0]
        return {
            "kb_id": kb_id,
            "name": row["name"],
            "description": row["description"],
            "index_epoch": int(row["index_epoch"]),
            "default_acl_roles": json.loads(row["default_acl_roles_json"]),
            "custom_glossary": json.loads(row["custom_glossary_json"]),
            "doc_count": int(doc_count),
            "parent_chunk_count": int(parent_count),
            "child_chunk_count": int(child_count),
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    def bump_kb_epoch(self, kb_id: str) -> int:
        with self.connection() as conn:
            conn.execute(
                "UPDATE knowledge_bases SET index_epoch = index_epoch + 1, updated_at = ? WHERE kb_id = ?",
                (utc_now(), kb_id),
            )
            row = conn.execute(
                "SELECT index_epoch FROM knowledge_bases WHERE kb_id = ?", (kb_id,)
            ).fetchone()
            return int(row["index_epoch"]) if row else 1

    # ------------------------------------------------------------------
    # Documents, Shadow Versions & Ingestion Jobs
    # ------------------------------------------------------------------

    def find_document_by_hash(self, kb_id: str, file_hash: str) -> dict[str, Any] | None:
        with self.connection() as conn:
            row = conn.execute(
                "SELECT * FROM documents WHERE kb_id = ? AND file_hash = ? AND status = 'READY'",
                (kb_id, file_hash),
            ).fetchone()
            return self._format_doc(conn, row) if row else None

    def get_document(self, doc_id: str) -> dict[str, Any] | None:
        with self.connection() as conn:
            row = conn.execute(
                "SELECT * FROM documents WHERE doc_id = ?", (doc_id,)
            ).fetchone()
            return self._format_doc(conn, row) if row else None

    def list_documents(self, kb_id: str) -> list[dict[str, Any]]:
        with self.connection() as conn:
            rows = conn.execute(
                "SELECT * FROM documents WHERE kb_id = ? ORDER BY updated_at DESC",
                (kb_id,),
            ).fetchall()
            return [self._format_doc(conn, r) for r in rows]

    def _format_doc(self, conn: sqlite3.Connection, row: sqlite3.Row) -> dict[str, Any]:
        doc_id = row["doc_id"]
        active_ver = int(row["active_version"])
        ver_row = conn.execute(
            "SELECT * FROM document_versions WHERE doc_id = ? AND version = ?",
            (doc_id, active_ver or int(row["latest_version"])),
        ).fetchone()
        return {
            "doc_id": doc_id,
            "kb_id": row["kb_id"],
            "title": row["title"],
            "source_type": row["source_type"],
            "file_hash": row["file_hash"],
            "active_version": active_ver,
            "latest_version": int(row["latest_version"]),
            "status": row["status"],
            "acl_roles": json.loads(row["acl_roles_json"]),
            "parent_chunk_count": int(ver_row["parent_count"]) if ver_row else 0,
            "child_chunk_count": int(ver_row["child_count"]) if ver_row else 0,
            "warnings": json.loads(ver_row["warnings_json"]) if ver_row else [],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    def prepare_shadow_version(
        self,
        *,
        kb_id: str,
        title: str,
        source_type: str,
        file_hash: str,
        acl_roles: list[str],
        doc_id: str | None = None,
    ) -> tuple[str, int]:
        """Create a document or allocate `version = latest_version + 1` without touching active_version."""
        now = utc_now()
        roles = sorted(set(acl_roles or ["public"]))
        with self.connection() as conn:
            existing = None
            if doc_id:
                existing = conn.execute(
                    "SELECT * FROM documents WHERE doc_id = ? AND kb_id = ?", (doc_id, kb_id)
                ).fetchone()
            if existing is None:
                # Also match by title inside same KB if updating same filename
                existing = conn.execute(
                    "SELECT * FROM documents WHERE kb_id = ? AND title = ?", (kb_id, title)
                ).fetchone()

            if existing:
                did = existing["doc_id"]
                next_ver = int(existing["latest_version"]) + 1
                conn.execute(
                    """
                    UPDATE documents
                    SET latest_version = ?, acl_roles_json = ?, updated_at = ?
                    WHERE doc_id = ?
                    """,
                    (next_ver, json.dumps(roles), now, did),
                )
            else:
                did = doc_id or f"doc_{uuid.uuid4().hex[:10]}"
                next_ver = 1
                conn.execute(
                    """
                    INSERT INTO documents (
                        doc_id, kb_id, title, source_type, file_hash,
                        active_version, latest_version, status, acl_roles_json, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, 0, 1, 'INDEXING', ?, ?, ?)
                    """,
                    (did, kb_id, title, source_type, file_hash, json.dumps(roles), now, now),
                )

            conn.execute("DELETE FROM document_acl WHERE doc_id = ?", (did,))
            conn.executemany(
                "INSERT OR IGNORE INTO document_acl (doc_id, role) VALUES (?, ?)",
                [(did, r) for r in roles],
            )
            conn.execute(
                """
                INSERT INTO document_versions (
                    doc_id, version, file_hash, status, parser_engine, warnings_json,
                    parent_count, child_count, created_at
                ) VALUES (?, ?, ?, 'PENDING', '', '[]', 0, 0, ?)
                """,
                (did, next_ver, file_hash, now),
            )
            return did, next_ver

    def write_shadow_chunks_and_fts(
        self,
        *,
        kb_id: str,
        doc_id: str,
        version: int,
        parents: list[ParentChunkRecord],
        tokenizer: HybridTokenizer,
        parser_engine: str,
        warnings: list[str],
    ) -> tuple[int, int]:
        """Write parent/child chunks + FTS5 entries for a shadow version (not yet active)."""
        child_count = 0
        with self.connection() as conn:
            for p in parents:
                conn.execute(
                    """
                    INSERT INTO parent_chunks (
                        parent_id, kb_id, doc_id, version, chunk_index,
                        section_path, page_range, raw_text, token_count
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        p.parent_id,
                        kb_id,
                        doc_id,
                        version,
                        p.chunk_index,
                        p.section_path,
                        p.page_range,
                        p.raw_text,
                        p.token_count,
                    ),
                )
                for c in p.children:
                    child_count += 1
                    conn.execute(
                        """
                        INSERT INTO child_chunks (
                            child_id, parent_id, kb_id, doc_id, version, chunk_index,
                            raw_text, contextual_text, section_path, block_type,
                            page_num, bbox_json, token_count
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            c.child_id,
                            c.parent_id,
                            kb_id,
                            doc_id,
                            version,
                            c.chunk_index,
                            c.raw_text,
                            c.contextual_text,
                            c.section_path,
                            c.block_type,
                            c.page_num,
                            json.dumps(c.bbox) if c.bbox else None,
                            c.token_count,
                        ),
                    )
                    fts_tokens = tokenizer.to_fts_document(c.contextual_text)
                    conn.execute(
                        """
                        INSERT INTO chunks_fts (child_id, kb_id, doc_id, version, tokens)
                        VALUES (?, ?, ?, ?, ?)
                        """,
                        (c.child_id, kb_id, doc_id, str(version), fts_tokens),
                    )
            conn.execute(
                """
                UPDATE document_versions
                SET parser_engine = ?, warnings_json = ?, parent_count = ?, child_count = ?
                WHERE doc_id = ? AND version = ?
                """,
                (parser_engine, json.dumps(warnings), len(parents), child_count, doc_id, version),
            )
        return len(parents), child_count

    def activate_document_version(
        self,
        *,
        kb_id: str,
        doc_id: str,
        version: int,
        file_hash: str,
    ) -> int:
        """Atomically promote shadow version to active and bump kb.index_epoch."""
        now = utc_now()
        with self.connection() as conn:
            conn.execute(
                "UPDATE document_versions SET status = 'READY' WHERE doc_id = ? AND version = ?",
                (doc_id, version),
            )
            conn.execute(
                """
                UPDATE documents
                SET active_version = ?, file_hash = ?, status = 'READY', updated_at = ?
                WHERE doc_id = ?
                """,
                (version, file_hash, now, doc_id),
            )
            conn.execute(
                """
                UPDATE knowledge_bases
                SET index_epoch = index_epoch + 1, updated_at = ?
                WHERE kb_id = ?
                """,
                (now, kb_id),
            )
            row = conn.execute(
                "SELECT index_epoch FROM knowledge_bases WHERE kb_id = ?", (kb_id,)
            ).fetchone()
            return int(row["index_epoch"]) if row else 1

    def fail_shadow_version(self, doc_id: str, version: int) -> None:
        """Mark failed shadow version without disturbing the currently active version."""
        with self.connection() as conn:
            conn.execute(
                "UPDATE document_versions SET status = 'FAILED' WHERE doc_id = ? AND version = ?",
                (doc_id, version),
            )
            conn.execute(
                "DELETE FROM chunks_fts WHERE doc_id = ? AND version = ?",
                (doc_id, str(version)),
            )
            # Only set document status FAILED if no active version exists yet
            conn.execute(
                """
                UPDATE documents
                SET status = CASE WHEN active_version = 0 THEN 'FAILED' ELSE status END,
                    updated_at = ?
                WHERE doc_id = ?
                """,
                (utc_now(), doc_id),
            )

    def rollback_document_version(self, doc_id: str, target_version: int) -> dict[str, Any] | None:
        """Atomically roll back active_version to a previous READY version and bump index_epoch."""
        with self.connection() as conn:
            doc = conn.execute("SELECT * FROM documents WHERE doc_id = ?", (doc_id,)).fetchone()
            if not doc:
                return None
            ver = conn.execute(
                "SELECT * FROM document_versions WHERE doc_id = ? AND version = ? AND status = 'READY'",
                (doc_id, target_version),
            ).fetchone()
            if not ver:
                return None
            now = utc_now()
            conn.execute(
                """
                UPDATE documents
                SET active_version = ?, file_hash = ?, status = 'READY', updated_at = ?
                WHERE doc_id = ?
                """,
                (target_version, ver["file_hash"], now, doc_id),
            )
            conn.execute(
                "UPDATE knowledge_bases SET index_epoch = index_epoch + 1, updated_at = ? WHERE kb_id = ?",
                (now, doc["kb_id"]),
            )
        return self.get_document(doc_id)

    def list_document_versions(self, doc_id: str) -> list[dict[str, Any]]:
        with self.connection() as conn:
            doc = conn.execute(
                "SELECT active_version FROM documents WHERE doc_id = ?", (doc_id,)
            ).fetchone()
            if not doc:
                return []
            active_ver = int(doc["active_version"])
            rows = conn.execute(
                "SELECT * FROM document_versions WHERE doc_id = ? ORDER BY version DESC",
                (doc_id,),
            ).fetchall()
            return [
                {
                    "version": int(r["version"]),
                    "file_hash": r["file_hash"],
                    "status": r["status"],
                    "parser_engine": r["parser_engine"],
                    "parent_count": int(r["parent_count"]),
                    "child_count": int(r["child_count"]),
                    "warnings": json.loads(r["warnings_json"]),
                    "is_active": int(r["version"]) == active_ver,
                    "created_at": r["created_at"],
                }
                for r in rows
            ]

    def update_document_acl(self, doc_id: str, acl_roles: list[str]) -> dict[str, Any] | None:
        roles = sorted(set(acl_roles or ["public"]))
        with self.connection() as conn:
            doc = conn.execute("SELECT kb_id FROM documents WHERE doc_id = ?", (doc_id,)).fetchone()
            if not doc:
                return None
            now = utc_now()
            conn.execute(
                "UPDATE documents SET acl_roles_json = ?, updated_at = ? WHERE doc_id = ?",
                (json.dumps(roles), now, doc_id),
            )
            conn.execute("DELETE FROM document_acl WHERE doc_id = ?", (doc_id,))
            conn.executemany(
                "INSERT OR IGNORE INTO document_acl (doc_id, role) VALUES (?, ?)",
                [(doc_id, r) for r in roles],
            )
            conn.execute(
                "UPDATE knowledge_bases SET index_epoch = index_epoch + 1, updated_at = ? WHERE kb_id = ?",
                (now, doc["kb_id"]),
            )
        return self.get_document(doc_id)

    def delete_document(self, doc_id: str) -> str | None:
        with self.connection() as conn:
            doc = conn.execute("SELECT kb_id FROM documents WHERE doc_id = ?", (doc_id,)).fetchone()
            if not doc:
                return None
            kb_id = doc["kb_id"]
            conn.execute("DELETE FROM chunks_fts WHERE doc_id = ?", (doc_id,))
            conn.execute("DELETE FROM documents WHERE doc_id = ?", (doc_id,))
            conn.execute(
                "UPDATE knowledge_bases SET index_epoch = index_epoch + 1, updated_at = ? WHERE kb_id = ?",
                (utc_now(), kb_id),
            )
            return kb_id

    def get_document_chunks(self, doc_id: str, version: int | None = None) -> list[dict[str, Any]]:
        with self.connection() as conn:
            doc = conn.execute(
                "SELECT active_version, latest_version FROM documents WHERE doc_id = ?", (doc_id,)
            ).fetchone()
            if not doc:
                return []
            ver = version if version is not None else (int(doc["active_version"]) or int(doc["latest_version"]))
            parents = conn.execute(
                """
                SELECT * FROM parent_chunks
                WHERE doc_id = ? AND version = ?
                ORDER BY chunk_index ASC
                """,
                (doc_id, ver),
            ).fetchall()
            children = conn.execute(
                """
                SELECT * FROM child_chunks
                WHERE doc_id = ? AND version = ?
                ORDER BY chunk_index ASC
                """,
                (doc_id, ver),
            ).fetchall()
            by_parent: dict[str, list[dict[str, Any]]] = {}
            for c in children:
                by_parent.setdefault(c["parent_id"], []).append(
                    {
                        "child_id": c["child_id"],
                        "parent_id": c["parent_id"],
                        "chunk_index": int(c["chunk_index"]),
                        "raw_text": c["raw_text"],
                        "contextual_text": c["contextual_text"],
                        "section_path": c["section_path"],
                        "block_type": c["block_type"],
                        "page_num": int(c["page_num"]),
                        "bbox": json.loads(c["bbox_json"]) if c["bbox_json"] else None,
                        "token_count": int(c["token_count"]),
                    }
                )
            return [
                {
                    "parent_id": p["parent_id"],
                    "doc_id": p["doc_id"],
                    "version": int(p["version"]),
                    "chunk_index": int(p["chunk_index"]),
                    "section_path": p["section_path"],
                    "page_range": p["page_range"],
                    "raw_text": p["raw_text"],
                    "token_count": int(p["token_count"]),
                    "children": by_parent.get(p["parent_id"], []),
                }
                for p in parents
            ]

    # ------------------------------------------------------------------
    # Ingestion Jobs
    # ------------------------------------------------------------------

    def upsert_job(
        self,
        *,
        job_id: str,
        kb_id: str,
        doc_id: str,
        version: int,
        status: str,
        progress_pct: int,
        stage_timings_ms: dict[str, float] | None = None,
        warnings: list[str] | None = None,
        error_message: str = "",
        deduplicated: bool = False,
        parent_chunks: int = 0,
        child_chunks: int = 0,
    ) -> dict[str, Any]:
        now = utc_now()
        with self.connection() as conn:
            existing = conn.execute(
                "SELECT created_at FROM ingestion_jobs WHERE job_id = ?", (job_id,)
            ).fetchone()
            created = existing["created_at"] if existing else now
            conn.execute(
                """
                INSERT INTO ingestion_jobs (
                    job_id, kb_id, doc_id, version, status, progress_pct,
                    stage_timings_json, warnings_json, error_message, deduplicated,
                    parent_chunks, child_chunks, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(job_id) DO UPDATE SET
                    status = excluded.status,
                    progress_pct = excluded.progress_pct,
                    stage_timings_json = excluded.stage_timings_json,
                    warnings_json = excluded.warnings_json,
                    error_message = excluded.error_message,
                    deduplicated = excluded.deduplicated,
                    parent_chunks = excluded.parent_chunks,
                    child_chunks = excluded.child_chunks,
                    updated_at = excluded.updated_at
                """,
                (
                    job_id,
                    kb_id,
                    doc_id,
                    version,
                    status,
                    progress_pct,
                    json.dumps(stage_timings_ms or {}),
                    json.dumps(warnings or []),
                    error_message,
                    1 if deduplicated else 0,
                    parent_chunks,
                    child_chunks,
                    created,
                    now,
                ),
            )
        return self.get_job(job_id)  # type: ignore[return-value]

    def get_job(self, job_id: str) -> dict[str, Any] | None:
        with self.connection() as conn:
            r = conn.execute(
                "SELECT * FROM ingestion_jobs WHERE job_id = ?", (job_id,)
            ).fetchone()
            if not r:
                return None
            return self._format_job(r)

    def list_jobs(self, kb_id: str, limit: int = 20) -> list[dict[str, Any]]:
        with self.connection() as conn:
            rows = conn.execute(
                "SELECT * FROM ingestion_jobs WHERE kb_id = ? ORDER BY updated_at DESC LIMIT ?",
                (kb_id, limit),
            ).fetchall()
            return [self._format_job(r) for r in rows]

    def _format_job(self, r: sqlite3.Row) -> dict[str, Any]:
        return {
            "job_id": r["job_id"],
            "kb_id": r["kb_id"],
            "doc_id": r["doc_id"],
            "version": int(r["version"]),
            "status": r["status"],
            "progress_pct": int(r["progress_pct"]),
            "stage_timings_ms": json.loads(r["stage_timings_json"]),
            "warnings": json.loads(r["warnings_json"]),
            "error_message": r["error_message"],
            "deduplicated": bool(r["deduplicated"]),
            "parent_chunks": int(r["parent_chunks"]),
            "child_chunks": int(r["child_chunks"]),
            "created_at": r["created_at"],
            "updated_at": r["updated_at"],
        }

    # ------------------------------------------------------------------
    # Persistent FTS5 BM25 Sparse Search with Strict Pre-filtering
    # ------------------------------------------------------------------

    def search_fts5(
        self,
        *,
        kb_id: str,
        fts_query: str,
        allowed_roles: list[str],
        top_k: int = 24,
    ) -> list[tuple[str, float]]:
        """Execute SQLite FTS5 BM25 search with Pre-filtering on active_version & RBAC."""
        if not fts_query.strip():
            return []
        roles = sorted(set(allowed_roles or ["public"]))
        placeholders = ",".join("?" for _ in roles)
        sql = f"""
            SELECT f.child_id, bm25(chunks_fts) AS raw_bm25
            FROM chunks_fts f
            JOIN child_chunks c ON c.child_id = f.child_id
            JOIN documents d ON d.doc_id = c.doc_id AND d.active_version = c.version
            WHERE chunks_fts MATCH ?
              AND f.kb_id = ?
              AND d.kb_id = ?
              AND d.status = 'READY'
              AND EXISTS (
                  SELECT 1 FROM document_acl a
                  WHERE a.doc_id = d.doc_id AND a.role IN ({placeholders})
              )
            ORDER BY raw_bm25 ASC
            LIMIT ?
        """
        params: list[Any] = [fts_query, kb_id, kb_id, *roles, top_k]
        with self.connection() as conn:
            try:
                rows = conn.execute(sql, params).fetchall()
            except sqlite3.OperationalError:
                return []

        # SQLite FTS5 bm25() returns negative scores (closer to -inf is better).
        # Convert to monotonic positive (0, 1] score: 1 / (1 + exp(raw)) or -raw / (1 - raw).
        hits: list[tuple[str, float]] = []
        for r in rows:
            raw = float(r["raw_bm25"])
            pos = max(0.0, -raw)
            norm_score = round(pos / (1.0 + pos), 6) if pos > 0 else 0.05
            hits.append((r["child_id"], norm_score))
        return hits

    def get_active_doc_versions(self, kb_id: str, allowed_roles: list[str]) -> dict[str, int]:
        """Return `{doc_id: active_version}` accessible to `allowed_roles` in `kb_id`."""
        roles = sorted(set(allowed_roles or ["public"]))
        placeholders = ",".join("?" for _ in roles)
        sql = f"""
            SELECT d.doc_id, d.active_version
            FROM documents d
            WHERE d.kb_id = ?
              AND d.status = 'READY'
              AND d.active_version > 0
              AND EXISTS (
                  SELECT 1 FROM document_acl a
                  WHERE a.doc_id = d.doc_id AND a.role IN ({placeholders})
              )
        """
        with self.connection() as conn:
            rows = conn.execute(sql, [kb_id, *roles]).fetchall()
            return {r["doc_id"]: int(r["active_version"]) for r in rows}

    def fetch_children_with_parents(self, child_ids: list[str]) -> dict[str, dict[str, Any]]:
        """Hydrate child chunks together with their parent chunk and document metadata."""
        if not child_ids:
            return {}
        placeholders = ",".join("?" for _ in child_ids)
        sql = f"""
            SELECT
                c.child_id, c.parent_id, c.doc_id, c.version, c.raw_text AS child_raw,
                c.contextual_text AS child_ctx, c.section_path AS child_section,
                c.block_type, c.page_num, c.bbox_json, c.token_count AS child_tokens,
                p.raw_text AS parent_raw, p.section_path AS parent_section,
                p.page_range, p.token_count AS parent_tokens,
                d.title AS doc_title
            FROM child_chunks c
            JOIN parent_chunks p ON p.parent_id = c.parent_id
            JOIN documents d ON d.doc_id = c.doc_id
            WHERE c.child_id IN ({placeholders})
        """
        with self.connection() as conn:
            rows = conn.execute(sql, child_ids).fetchall()
            out: dict[str, dict[str, Any]] = {}
            for r in rows:
                out[r["child_id"]] = {
                    "child_id": r["child_id"],
                    "parent_id": r["parent_id"],
                    "doc_id": r["doc_id"],
                    "version": int(r["version"]),
                    "doc_title": r["doc_title"],
                    "child_raw": r["child_raw"],
                    "child_ctx": r["child_ctx"],
                    "child_section": r["child_section"],
                    "block_type": r["block_type"],
                    "page_num": int(r["page_num"]),
                    "bbox": json.loads(r["bbox_json"]) if r["bbox_json"] else None,
                    "child_tokens": int(r["child_tokens"]),
                    "parent_raw": r["parent_raw"],
                    "parent_section": r["parent_section"],
                    "page_range": r["page_range"],
                    "parent_tokens": int(r["parent_tokens"]),
                }
            return out

    # ------------------------------------------------------------------
    # Chat Sessions, Messages, Traces & Feedback
    # ------------------------------------------------------------------

    def ensure_session(self, kb_id: str, session_id: str | None, first_query: str) -> str:
        sid = session_id or f"sess_{uuid.uuid4().hex[:10]}"
        now = utc_now()
        title = first_query.strip()[:42] + ("..." if len(first_query.strip()) > 42 else "")
        with self.connection() as conn:
            exists = conn.execute(
                "SELECT session_id FROM chat_sessions WHERE session_id = ?", (sid,)
            ).fetchone()
            if not exists:
                conn.execute(
                    "INSERT INTO chat_sessions (session_id, kb_id, title, created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
                    (sid, kb_id, title or "新对话", now, now),
                )
            else:
                conn.execute(
                    "UPDATE chat_sessions SET updated_at = ? WHERE session_id = ?", (now, sid)
                )
        return sid

    def add_message(
        self,
        *,
        session_id: str,
        role: str,
        content: str,
        trace_id: str | None = None,
        citations: list[dict[str, Any]] | None = None,
    ) -> str:
        mid = f"msg_{uuid.uuid4().hex[:10]}"
        now = utc_now()
        with self.connection() as conn:
            conn.execute(
                """
                INSERT INTO chat_messages (message_id, session_id, role, content, trace_id, citations_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (mid, session_id, role, content, trace_id, json.dumps(citations or []), now),
            )
            conn.execute(
                "UPDATE chat_sessions SET updated_at = ? WHERE session_id = ?", (now, session_id)
            )
        return mid

    def get_session_messages(self, session_id: str, limit: int = 40) -> list[dict[str, Any]]:
        with self.connection() as conn:
            rows = conn.execute(
                """
                SELECT * FROM chat_messages
                WHERE session_id = ?
                ORDER BY created_at ASC
                LIMIT ?
                """,
                (session_id, limit),
            ).fetchall()
            return [
                {
                    "message_id": r["message_id"],
                    "role": r["role"],
                    "content": r["content"],
                    "trace_id": r["trace_id"],
                    "citations": json.loads(r["citations_json"]),
                    "created_at": r["created_at"],
                }
                for r in rows
            ]

    def list_sessions(self, kb_id: str, limit: int = 30) -> list[dict[str, Any]]:
        with self.connection() as conn:
            rows = conn.execute(
                """
                SELECT s.*, COUNT(m.message_id) AS message_count
                FROM chat_sessions s
                LEFT JOIN chat_messages m ON m.session_id = s.session_id
                WHERE s.kb_id = ?
                GROUP BY s.session_id
                ORDER BY s.updated_at DESC
                LIMIT ?
                """,
                (kb_id, limit),
            ).fetchall()
            return [
                {
                    "session_id": r["session_id"],
                    "kb_id": r["kb_id"],
                    "title": r["title"],
                    "message_count": int(r["message_count"]),
                    "updated_at": r["updated_at"],
                }
                for r in rows
            ]

    def delete_session(self, session_id: str) -> bool:
        with self.connection() as conn:
            cur = conn.execute("DELETE FROM chat_sessions WHERE session_id = ?", (session_id,))
            return cur.rowcount > 0

    def save_trace(self, trace_id: str, kb_id: str, session_id: str, trace_data: dict[str, Any]) -> None:
        with self.connection() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO retrieval_traces (trace_id, kb_id, session_id, trace_json, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (trace_id, kb_id, session_id, json.dumps(trace_data), utc_now()),
            )

    def get_trace(self, trace_id: str) -> dict[str, Any] | None:
        with self.connection() as conn:
            r = conn.execute(
                "SELECT trace_json FROM retrieval_traces WHERE trace_id = ?", (trace_id,)
            ).fetchone()
            return json.loads(r["trace_json"]) if r else None

    def save_feedback(
        self,
        *,
        trace_id: str,
        rating: str,
        reason_tag: str,
        comment: str,
        promoted_case_id: str | None = None,
    ) -> dict[str, Any]:
        fid = f"fb_{uuid.uuid4().hex[:10]}"
        now = utc_now()
        with self.connection() as conn:
            conn.execute(
                """
                INSERT INTO chat_feedback (feedback_id, trace_id, rating, reason_tag, comment, promoted_case_id, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (fid, trace_id, rating, reason_tag, comment, promoted_case_id, now),
            )
        return {
            "feedback_id": fid,
            "trace_id": trace_id,
            "rating": rating,
            "reason_tag": reason_tag,
            "promoted_case_id": promoted_case_id,
            "created_at": now,
        }

    # ------------------------------------------------------------------
    # Evaluation Cases & Ablation Runs
    # ------------------------------------------------------------------

    def create_eval_case(self, data: dict[str, Any], *, source: str = "manual") -> dict[str, Any]:
        cid = data.get("case_id") or f"eval_{uuid.uuid4().hex[:10]}"
        now = utc_now()
        with self.connection() as conn:
            conn.execute(
                """
                INSERT INTO eval_cases (
                    case_id, kb_id, question, category, expected_keywords_json,
                    expected_doc_titles_json, reference_answer, should_refuse,
                    user_roles_json, conversation_history_json, source, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    cid,
                    data["kb_id"],
                    data["question"],
                    data.get("category", "single_hop"),
                    json.dumps(data.get("expected_keywords", [])),
                    json.dumps(data.get("expected_doc_titles", [])),
                    data.get("reference_answer", ""),
                    1 if data.get("should_refuse") else 0,
                    json.dumps(data.get("user_roles", ["public"])),
                    json.dumps(data.get("conversation_history", [])),
                    source,
                    now,
                ),
            )
        return self.get_eval_case(cid)  # type: ignore[return-value]

    def get_eval_case(self, case_id: str) -> dict[str, Any] | None:
        with self.connection() as conn:
            r = conn.execute("SELECT * FROM eval_cases WHERE case_id = ?", (case_id,)).fetchone()
            return self._format_eval_case(r) if r else None

    def list_eval_cases(self, kb_id: str) -> list[dict[str, Any]]:
        with self.connection() as conn:
            rows = conn.execute(
                "SELECT * FROM eval_cases WHERE kb_id = ? ORDER BY created_at ASC", (kb_id,)
            ).fetchall()
            return [self._format_eval_case(r) for r in rows]

    def delete_eval_case(self, case_id: str) -> bool:
        with self.connection() as conn:
            cur = conn.execute("DELETE FROM eval_cases WHERE case_id = ?", (case_id,))
            return cur.rowcount > 0

    def _format_eval_case(self, r: sqlite3.Row) -> dict[str, Any]:
        return {
            "case_id": r["case_id"],
            "kb_id": r["kb_id"],
            "question": r["question"],
            "category": r["category"],
            "expected_keywords": json.loads(r["expected_keywords_json"]),
            "expected_doc_titles": json.loads(r["expected_doc_titles_json"]),
            "reference_answer": r["reference_answer"],
            "should_refuse": bool(r["should_refuse"]),
            "user_roles": json.loads(r["user_roles_json"]),
            "conversation_history": json.loads(r["conversation_history_json"]),
            "source": r["source"],
            "created_at": r["created_at"],
        }

    def save_ablation_run(self, run: dict[str, Any]) -> None:
        with self.connection() as conn:
            conn.execute(
                """
                INSERT INTO ablation_runs (
                    run_id, kb_id, case_count, judge_mode, profiles_json, markdown_report, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run["run_id"],
                    run["kb_id"],
                    run["case_count"],
                    run["judge_mode"],
                    json.dumps(run["profiles"]),
                    run["markdown_report"],
                    run["created_at"],
                ),
            )

    def get_ablation_run(self, run_id: str) -> dict[str, Any] | None:
        with self.connection() as conn:
            r = conn.execute("SELECT * FROM ablation_runs WHERE run_id = ?", (run_id,)).fetchone()
            if not r:
                return None
            return {
                "run_id": r["run_id"],
                "kb_id": r["kb_id"],
                "case_count": int(r["case_count"]),
                "judge_mode": r["judge_mode"],
                "profiles": json.loads(r["profiles_json"]),
                "markdown_report": r["markdown_report"],
                "created_at": r["created_at"],
            }

    def list_ablation_runs(self, kb_id: str, limit: int = 15) -> list[dict[str, Any]]:
        with self.connection() as conn:
            rows = conn.execute(
                "SELECT * FROM ablation_runs WHERE kb_id = ? ORDER BY created_at DESC LIMIT ?",
                (kb_id, limit),
            ).fetchall()
            return [
                {
                    "run_id": r["run_id"],
                    "kb_id": r["kb_id"],
                    "case_count": int(r["case_count"]),
                    "judge_mode": r["judge_mode"],
                    "profiles": json.loads(r["profiles_json"]),
                    "markdown_report": r["markdown_report"],
                    "created_at": r["created_at"],
                }
                for r in rows
            ]
