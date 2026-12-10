"""
工业知识库向量后端适配层。

目标不是把 Demo 绑定到某一个向量数据库，而是展示工程上的「可替换适配层」：
- numpy：零依赖默认后端，离线可运行、可测试；
- Chroma：嵌入式持久化向量库，适合单机/小规模知识库；
- Milvus Lite / Milvus：同一套适配接口，便于从本地演示平滑迁移到生产集群。

Chroma 与 Milvus 均为可选依赖；未安装时自动降级 numpy，并在状态中明确暴露，
保证项目仍然低开销、开箱即用。
"""

from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

from app.core.rag.embeddings import BaseEmbedder
from app.utils.logger import get_logger

logger = get_logger(__name__)


def _cosine(a: List[float], b: List[float]) -> float:
    """计算余弦相似度（输入已归一化时仍做一次防御）。"""
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0 or nb == 0:
        return 0.0
    return dot / (na * nb)


def _stable_int_id(text: str) -> int:
    """将字符串 ID 稳定映射为正 int64，供 Milvus 主键使用。"""
    value = int.from_bytes(hashlib.sha256(text.encode("utf-8")).digest()[:8], "big")
    return value & ((1 << 63) - 1)


class BaseVectorBackend:
    """向量后端抽象接口。"""

    name = "base"

    @classmethod
    def available(cls) -> bool:
        """当前运行环境是否满足该后端依赖。"""
        return True

    def add_documents(self, docs: List[Dict[str, Any]], vectors: List[List[float]]) -> None:
        """批量写入/覆盖文档向量。"""
        raise NotImplementedError

    def search(self, vector: List[float], top_k: int) -> List[Dict[str, Any]]:
        """向量检索。"""
        raise NotImplementedError

    def delete_documents(self, doc_ids: Iterable[str]) -> None:
        """删除文档向量。"""
        raise NotImplementedError

    def clear(self) -> None:
        """清空集合。"""
        raise NotImplementedError

    def count(self) -> int:
        """返回已索引向量数。"""
        raise NotImplementedError


class NumpyVectorBackend(BaseVectorBackend):
    """零依赖本地 JSON 向量后端（适合 Demo 与单元测试）。"""

    name = "numpy"

    def __init__(self, persist_path: str) -> None:
        self.persist_path = Path(persist_path)
        self.persist_path.parent.mkdir(parents=True, exist_ok=True)
        self._items: Dict[str, Dict[str, Any]] = {}
        self._load()

    def _load(self) -> None:
        """从 JSON 文件加载向量。"""
        if not self.persist_path.exists():
            return
        try:
            raw = json.loads(self.persist_path.read_text(encoding="utf-8"))
            self._items = {item["doc_id"]: item for item in raw.get("items", [])}
        except (OSError, json.JSONDecodeError) as exc:
            logger.warning("工业向量库读取失败，将使用空索引: %s", exc)
            self._items = {}

    def _persist(self) -> None:
        """持久化到 JSON 文件。"""
        payload = {"items": list(self._items.values())}
        self.persist_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")

    def add_documents(self, docs: List[Dict[str, Any]], vectors: List[List[float]]) -> None:
        """写入向量及元数据。"""
        for doc, vector in zip(docs, vectors):
            self._items[doc["id"]] = {
                "doc_id": doc["id"],
                "title": doc["title"],
                "category": doc.get("category", "sop"),
                "content": doc["content"],
                "vector": vector,
            }
        self._persist()

    def search(self, vector: List[float], top_k: int) -> List[Dict[str, Any]]:
        """暴力余弦检索；Demo 数据量下毫秒级且行为完全可解释。"""
        scored = []
        for item in self._items.values():
            score = _cosine(vector, item["vector"])
            scored.append(
                {
                    "doc_id": item["doc_id"],
                    "title": item["title"],
                    "category": item["category"],
                    "content": item["content"],
                    "score": round(float(score), 6),
                    "backend": self.name,
                }
            )
        scored.sort(key=lambda x: x["score"], reverse=True)
        return scored[: max(1, top_k)]

    def delete_documents(self, doc_ids: Iterable[str]) -> None:
        """删除向量。"""
        changed = False
        for doc_id in doc_ids:
            changed = self._items.pop(doc_id, None) is not None or changed
        if changed:
            self._persist()

    def clear(self) -> None:
        """清空索引。"""
        self._items = {}
        self._persist()

    def count(self) -> int:
        """返回索引数量。"""
        return len(self._items)


class ChromaVectorBackend(BaseVectorBackend):
    """Chroma 嵌入式向量库后端（可选依赖）。"""

    name = "chroma"

    def __init__(self, persist_dir: str, collection: str = "industrial_knowledge") -> None:
        try:
            import chromadb  # type: ignore
        except ImportError as exc:  # pragma: no cover - 取决于可选依赖
            raise RuntimeError("未安装 chromadb，请执行 pip install chromadb") from exc

        Path(persist_dir).mkdir(parents=True, exist_ok=True)
        self._client = chromadb.PersistentClient(path=persist_dir)
        self._collection_name = collection
        self._collection = self._client.get_or_create_collection(
            name=collection,
            metadata={"hnsw:space": "cosine"},
        )

    @classmethod
    def available(cls) -> bool:
        """检测 chromadb 是否可导入。"""
        try:
            import chromadb  # noqa: F401  # type: ignore

            return True
        except ImportError:
            return False

    def add_documents(self, docs: List[Dict[str, Any]], vectors: List[List[float]]) -> None:
        """写入 Chroma 集合。"""
        if not docs:
            return
        self._collection.upsert(
            ids=[d["id"] for d in docs],
            embeddings=vectors,
            documents=[d["content"] for d in docs],
            metadatas=[
                {"title": d["title"], "category": d.get("category", "sop")}
                for d in docs
            ],
        )

    def search(self, vector: List[float], top_k: int) -> List[Dict[str, Any]]:
        """查询 Chroma 并将 cosine distance 转换为相似度分数。"""
        if self.count() == 0:
            return []
        result = self._collection.query(
            query_embeddings=[vector],
            n_results=min(max(1, top_k), self.count()),
            include=["documents", "metadatas", "distances"],
        )
        hits: List[Dict[str, Any]] = []
        ids = result.get("ids", [[]])[0]
        docs = result.get("documents", [[]])[0]
        metas = result.get("metadatas", [[]])[0]
        distances = result.get("distances", [[]])[0]
        for doc_id, content, meta, distance in zip(ids, docs, metas, distances):
            score = max(0.0, min(1.0, 1.0 - float(distance)))
            hits.append(
                {
                    "doc_id": doc_id,
                    "title": (meta or {}).get("title", "未命名"),
                    "category": (meta or {}).get("category", "sop"),
                    "content": content or "",
                    "score": round(score, 6),
                    "backend": self.name,
                }
            )
        return hits

    def delete_documents(self, doc_ids: Iterable[str]) -> None:
        """按 ID 删除 Chroma 向量。"""
        ids = list(doc_ids)
        if ids:
            self._collection.delete(ids=ids)

    def clear(self) -> None:
        """删除并重建集合。"""
        self._client.delete_collection(self._collection_name)
        self._collection = self._client.get_or_create_collection(
            name=self._collection_name,
            metadata={"hnsw:space": "cosine"},
        )

    def count(self) -> int:
        """返回 Chroma 向量数。"""
        return int(self._collection.count())


class MilvusVectorBackend(BaseVectorBackend):
    """Milvus Lite / Milvus Server 后端（可选依赖，接口与生产版 Milvus 一致）。"""

    name = "milvus"

    def __init__(
        self,
        uri: str,
        dimension: int,
        collection: str = "industrial_knowledge",
    ) -> None:
        try:
            from pymilvus import DataType, MilvusClient  # type: ignore
        except ImportError as exc:  # pragma: no cover - 取决于可选依赖
            raise RuntimeError("未安装 pymilvus，请执行 pip install 'pymilvus[milvus-lite]'") from exc

        self._data_type = DataType
        self._client = MilvusClient(uri)
        self._uri = uri
        self._collection = collection
        self._dimension = dimension
        if not self._client.has_collection(collection):
            schema = self._client.create_schema(enable_dynamic_field=False)
            schema.add_field("pk", DataType.INT64, is_primary=True)
            schema.add_field("embedding", DataType.FLOAT_VECTOR, dim=dimension)
            schema.add_field("doc_id", DataType.VARCHAR, max_length=128)
            schema.add_field("title", DataType.VARCHAR, max_length=512)
            schema.add_field("category", DataType.VARCHAR, max_length=64)
            schema.add_field("content", DataType.VARCHAR, max_length=8192)
            index_params = self._client.prepare_index_params()
            index_params.add_index(field_name="embedding", index_type="AUTOINDEX", metric_type="COSINE")
            self._client.create_collection(
                collection_name=collection,
                schema=schema,
                index_params=index_params,
            )
        self._client.load_collection(collection)

    @classmethod
    def available(cls) -> bool:
        """检测 pymilvus 是否可导入。"""
        try:
            import pymilvus  # noqa: F401  # type: ignore

            return True
        except ImportError:
            return False

    def add_documents(self, docs: List[Dict[str, Any]], vectors: List[List[float]]) -> None:
        """写入 Milvus。"""
        rows = []
        for doc, vector in zip(docs, vectors):
            rows.append(
                {
                    "pk": _stable_int_id(doc["id"]),
                    "embedding": vector,
                    "doc_id": doc["id"],
                    "title": doc["title"][:500],
                    "category": doc.get("category", "sop")[:60],
                    "content": doc["content"][:8000],
                }
            )
        if rows:
            self._client.upsert(self._collection, rows)

    def search(self, vector: List[float], top_k: int) -> List[Dict[str, Any]]:
        """Milvus 向量检索。"""
        if self.count() == 0:
            return []
        result = self._client.search(
            collection_name=self._collection,
            data=[vector],
            limit=min(max(1, top_k), self.count()),
            output_fields=["doc_id", "title", "category", "content"],
        )
        hits: List[Dict[str, Any]] = []
        for item in (result[0] if result else []):
            entity = item.get("entity", {})
            # Milvus COSINE 返回距离/相似度语义与版本有关，这里保守截断到 0~1。
            score = max(0.0, min(1.0, float(item.get("distance", 0.0))))
            hits.append(
                {
                    "doc_id": entity.get("doc_id", ""),
                    "title": entity.get("title", "未命名"),
                    "category": entity.get("category", "sop"),
                    "content": entity.get("content", ""),
                    "score": round(score, 6),
                    "backend": self.name,
                }
            )
        return hits

    def delete_documents(self, doc_ids: Iterable[str]) -> None:
        """按业务 doc_id 删除。"""
        for doc_id in doc_ids:
            escaped = doc_id.replace('"', '\\"')
            self._client.delete(self._collection, filter=f'doc_id == "{escaped}"')

    def clear(self) -> None:
        """删除并重建集合。"""
        if self._client.has_collection(self._collection):
            self._client.drop_collection(self._collection)
        self.close()
        self.__init__(uri=self._uri, dimension=self._dimension, collection=self._collection)

    def close(self) -> None:
        """释放 Milvus Lite 本地服务句柄。"""
        self._client.close()
        if "://" not in self._uri:
            try:
                from milvus_lite.server_manager import server_manager_instance

                server_manager_instance.release_server(self._uri)
            except Exception:  # noqa: BLE001 - release 是尽力而为的清理
                pass

    def count(self) -> int:
        """返回集合行数。"""
        try:
            stats = self._client.get_collection_stats(self._collection)
            return int(stats.get("row_count", 0))
        except Exception:  # noqa: BLE001 - Milvus Lite 版本差异
            result = self._client.query(
                collection_name=self._collection,
                filter="pk >= 0",
                output_fields=["count(*)"],
            )
            if result:
                return int(result[0].get("count(*)", 0))
            return 0


class VectorStoreRouter:
    """向量后端路由器：统一嵌入、索引与检索入口。"""

    def __init__(
        self,
        *,
        embedder: BaseEmbedder,
        default_backend: str,
        numpy_path: str,
        chroma_dir: str,
        milvus_uri: str,
    ) -> None:
        self.embedder = embedder
        self.default_backend = default_backend
        self._paths = {
            "numpy": numpy_path,
            "chroma": chroma_dir,
            "milvus": milvus_uri,
        }
        self._backends: Dict[str, BaseVectorBackend] = {}
        self.active_backend, self.active = self._select_backend(default_backend)
        self._backends[self.active_backend] = self.active
        logger.info("工业向量后端: requested=%s active=%s", default_backend, self.active_backend)

    @staticmethod
    def availability() -> Dict[str, bool]:
        """返回三种后端可用性。"""
        return {
            "numpy": True,
            "chroma": ChromaVectorBackend.available(),
            "milvus": MilvusVectorBackend.available(),
        }

    def _create_backend(self, name: str) -> BaseVectorBackend:
        """按名称实例化后端。"""
        if name == "numpy":
            return NumpyVectorBackend(self._paths["numpy"])
        if name == "chroma":
            return ChromaVectorBackend(self._paths["chroma"])
        if name == "milvus":
            return MilvusVectorBackend(self._paths["milvus"], dimension=self.embedder.dimension)
        raise ValueError(f"未知向量后端: {name}")

    def _select_backend(self, requested: str) -> Tuple[str, BaseVectorBackend]:
        """选择后端；auto 优先 Chroma，其次 Milvus，最后 numpy。"""
        candidates = ["chroma", "milvus", "numpy"] if requested == "auto" else [requested, "numpy"]
        last_error: Optional[Exception] = None
        for name in candidates:
            try:
                return name, self._create_backend(name)
            except Exception as exc:  # noqa: BLE001 - 可选依赖/服务不可用均降级
                last_error = exc
                logger.warning("向量后端 %s 不可用，尝试降级: %s", name, exc)
        raise RuntimeError(f"无可用向量后端: {last_error}")

    def backend(self, name: Optional[str] = None) -> Tuple[BaseVectorBackend, bool]:
        """
        获取检索后端。

        Returns:
            (backend, fallback_used): fallback_used 表示请求后端不可用而降级 numpy。
        """
        requested = (name or self.active_backend).lower()
        if requested == "auto":
            requested = self.active_backend
        if requested in self._backends:
            return self._backends[requested], False
        try:
            backend = self._create_backend(requested)
            self._backends[requested] = backend
            return backend, False
        except Exception as exc:  # noqa: BLE001
            logger.warning("请求向量后端 %s 不可用，降级 numpy: %s", requested, exc)
            if "numpy" not in self._backends:
                self._backends["numpy"] = NumpyVectorBackend(self._paths["numpy"])
            return self._backends["numpy"], True

    def reindex(self, docs: List[Dict[str, Any]], backend_name: Optional[str] = None) -> int:
        """重建知识条目索引，返回写入向量数。"""
        backend, _ = self.backend(backend_name)
        vectors = self.embedder.embed_documents([d["content"] for d in docs]) if docs else []
        backend.clear()
        backend.add_documents(docs, vectors)
        return len(docs)

    def index_documents(self, docs: List[Dict[str, Any]], backend_name: Optional[str] = None) -> int:
        """增量写入/覆盖文档向量。"""
        backend, _ = self.backend(backend_name)
        vectors = self.embedder.embed_documents([d["content"] for d in docs]) if docs else []
        backend.add_documents(docs, vectors)
        return len(docs)

    def search(
        self,
        query: str,
        *,
        top_k: int,
        backend_name: Optional[str] = None,
    ) -> Tuple[List[Dict[str, Any]], str, bool]:
        """嵌入查询并执行向量检索。"""
        backend, fallback = self.backend(backend_name)
        vector = self.embedder.embed_query(query)
        hits = backend.search(vector, top_k)
        return hits, backend.name, fallback

    def delete_documents(self, doc_ids: Iterable[str], backend_name: Optional[str] = None) -> None:
        """删除向量。"""
        backend, _ = self.backend(backend_name)
        backend.delete_documents(doc_ids)

    def status(self) -> Dict[str, Any]:
        """返回向量后端状态，用于前端能力矩阵展示。"""
        return {
            "requested": self.default_backend,
            "active": self.active_backend,
            "available": self.availability(),
            "indexed_count": self.active.count(),
            "note": (
                "auto 模式优先使用 Chroma/Milvus；可选依赖未安装时自动降级 numpy，"
                "接口与数据结构保持一致，便于平滑迁移生产向量库。"
            ),
        }

    def close(self) -> None:
        """释放已实例化的可选向量后端资源。"""
        for backend in self._backends.values():
            close = getattr(backend, "close", None)
            if callable(close):
                try:
                    close()
                except Exception:  # noqa: BLE001 - 关闭阶段不遮蔽主流程
                    logger.debug("向量后端关闭失败", exc_info=True)
