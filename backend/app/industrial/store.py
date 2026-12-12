"""
工业演示域 SQLite 存储层。

设计目标：
- 用标准库 SQLite 提供真实 CRUD 与审计轨迹，保持 Demo 低开销、可离线运行；
- 业务对象统一以 dict 出入，JSON 字段在此处序列化/反序列化；
- 表结构覆盖设备、遥测、工单、知识条目、Agent 场景、运行记录、数据总线事件。
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

from app.utils.logger import get_logger

logger = get_logger(__name__)


def _now() -> float:
    """返回当前 Unix 时间戳。"""
    return time.time()


def _json_dumps(value: Any) -> str:
    """JSON 序列化（保留中文）。"""
    return json.dumps(value, ensure_ascii=False)


def _json_loads(value: Any, default: Any) -> Any:
    """容错 JSON 反序列化。"""
    if value in (None, ""):
        return default
    try:
        return json.loads(value)
    except (TypeError, json.JSONDecodeError):
        return default


class IndustrialStore:
    """工业演示数据访问对象（线程安全 SQLite）。"""

    def __init__(self, db_path: str) -> None:
        self._db_path = db_path
        self._lock = threading.Lock()
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()
        logger.info("工业演示库已连接: %s", db_path)

    # ------------------------------------------------------------------
    # 基础工具
    # ------------------------------------------------------------------
    def _init_schema(self) -> None:
        """初始化工业演示域全部数据表。"""
        with self._lock:
            self._conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS industrial_devices (
                    id          TEXT PRIMARY KEY,
                    name        TEXT NOT NULL,
                    type        TEXT NOT NULL,
                    line        TEXT NOT NULL,
                    location    TEXT DEFAULT '',
                    status      TEXT DEFAULT 'online',
                    health      REAL DEFAULT 95,
                    firmware    TEXT DEFAULT 'v1.0.0',
                    mqtt_topic  TEXT DEFAULT '',
                    metadata    TEXT DEFAULT '{}',
                    created_at  REAL NOT NULL,
                    updated_at  REAL NOT NULL
                );

                CREATE TABLE IF NOT EXISTS industrial_telemetry (
                    id          INTEGER PRIMARY KEY AUTOINCREMENT,
                    device_id   TEXT NOT NULL,
                    metric      TEXT NOT NULL,
                    value       REAL NOT NULL,
                    unit        TEXT DEFAULT '',
                    topic       TEXT DEFAULT '',
                    created_at  REAL NOT NULL
                );

                CREATE TABLE IF NOT EXISTS industrial_work_orders (
                    id          TEXT PRIMARY KEY,
                    title       TEXT NOT NULL,
                    device_id   TEXT,
                    type        TEXT DEFAULT 'maintenance',
                    priority    TEXT DEFAULT 'medium',
                    status      TEXT DEFAULT 'open',
                    assignee    TEXT DEFAULT '未分配',
                    description TEXT DEFAULT '',
                    created_at  REAL NOT NULL,
                    updated_at  REAL NOT NULL
                );

                CREATE TABLE IF NOT EXISTS industrial_knowledge_docs (
                    id              TEXT PRIMARY KEY,
                    title           TEXT NOT NULL,
                    category        TEXT DEFAULT 'sop',
                    content         TEXT NOT NULL,
                    tags            TEXT DEFAULT '[]',
                    indexed         INTEGER DEFAULT 0,
                    vector_backend  TEXT DEFAULT '',
                    created_at      REAL NOT NULL,
                    updated_at      REAL NOT NULL
                );

                CREATE TABLE IF NOT EXISTS industrial_scenarios (
                    id           TEXT PRIMARY KEY,
                    name         TEXT NOT NULL,
                    description  TEXT DEFAULT '',
                    trigger_type TEXT DEFAULT 'manual',
                    enabled      INTEGER DEFAULT 1,
                    nodes        TEXT DEFAULT '[]',
                    edges        TEXT DEFAULT '[]',
                    config       TEXT DEFAULT '{}',
                    created_at   REAL NOT NULL,
                    updated_at   REAL NOT NULL
                );

                CREATE TABLE IF NOT EXISTS industrial_runs (
                    id            TEXT PRIMARY KEY,
                    scenario_id   TEXT NOT NULL,
                    scenario_name TEXT DEFAULT '',
                    status        TEXT NOT NULL,
                    input         TEXT DEFAULT '{}',
                    output        TEXT DEFAULT '{}',
                    trace         TEXT DEFAULT '[]',
                    started_at    REAL NOT NULL,
                    finished_at   REAL NOT NULL
                );

                CREATE TABLE IF NOT EXISTS industrial_events (
                    id          INTEGER PRIMARY KEY AUTOINCREMENT,
                    level       TEXT DEFAULT 'info',
                    source      TEXT NOT NULL,
                    message     TEXT NOT NULL,
                    payload     TEXT DEFAULT '{}',
                    created_at  REAL NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_industrial_telemetry_device
                    ON industrial_telemetry(device_id, metric, created_at);
                CREATE INDEX IF NOT EXISTS idx_industrial_events_created
                    ON industrial_events(created_at);
                CREATE INDEX IF NOT EXISTS idx_industrial_runs_scenario
                    ON industrial_runs(scenario_id, started_at);
                """
            )
            self._conn.commit()

    def execute(self, sql: str, params: tuple = ()) -> sqlite3.Cursor:
        """执行写操作并提交。"""
        with self._lock:
            cursor = self._conn.execute(sql, params)
            self._conn.commit()
            return cursor

    def query(self, sql: str, params: tuple = ()) -> List[sqlite3.Row]:
        """执行查询并返回全部行。"""
        with self._lock:
            return self._conn.execute(sql, params).fetchall()

    def query_one(self, sql: str, params: tuple = ()) -> Optional[sqlite3.Row]:
        """执行查询并返回首行。"""
        with self._lock:
            return self._conn.execute(sql, params).fetchone()

    def close(self) -> None:
        """关闭数据库连接。"""
        with self._lock:
            self._conn.close()

    @staticmethod
    def _device_from_row(row: sqlite3.Row) -> Dict[str, Any]:
        data = dict(row)
        data["metadata"] = _json_loads(data.get("metadata"), {})
        return data

    @staticmethod
    def _knowledge_from_row(row: sqlite3.Row) -> Dict[str, Any]:
        data = dict(row)
        data["tags"] = _json_loads(data.get("tags"), [])
        data["indexed"] = bool(data.get("indexed"))
        return data

    @staticmethod
    def _scenario_from_row(row: sqlite3.Row) -> Dict[str, Any]:
        data = dict(row)
        data["enabled"] = bool(data.get("enabled"))
        data["nodes"] = _json_loads(data.get("nodes"), [])
        data["edges"] = _json_loads(data.get("edges"), [])
        data["config"] = _json_loads(data.get("config"), {})
        return data

    @staticmethod
    def _run_from_row(row: sqlite3.Row) -> Dict[str, Any]:
        data = dict(row)
        data["input"] = _json_loads(data.get("input"), {})
        data["output"] = _json_loads(data.get("output"), {})
        data["trace"] = _json_loads(data.get("trace"), [])
        return data

    @staticmethod
    def _event_from_row(row: sqlite3.Row) -> Dict[str, Any]:
        data = dict(row)
        data["payload"] = _json_loads(data.get("payload"), {})
        return data

    # ------------------------------------------------------------------
    # 设备 CRUD
    # ------------------------------------------------------------------
    def create_device(self, data: Dict[str, Any]) -> Dict[str, Any]:
        """创建设备。"""
        now = _now()
        device_id = f"dev-{uuid.uuid4().hex[:10]}"
        topic = data.get("mqtt_topic") or f"factory/{data.get('line', 'line')}/{device_id}/telemetry"
        self.execute(
            """
            INSERT INTO industrial_devices
            (id, name, type, line, location, status, health, firmware, mqtt_topic, metadata, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                device_id,
                data["name"],
                data["type"],
                data["line"],
                data.get("location", ""),
                data.get("status", "online"),
                float(data.get("health", 95)),
                data.get("firmware", "v1.0.0"),
                topic,
                _json_dumps(data.get("metadata", {})),
                now,
                now,
            ),
        )
        return self.get_device(device_id)  # type: ignore[return-value]

    def list_devices(self) -> List[Dict[str, Any]]:
        """列出设备。"""
        rows = self.query("SELECT * FROM industrial_devices ORDER BY line, name")
        return [self._device_from_row(r) for r in rows]

    def get_device(self, device_id: str) -> Optional[Dict[str, Any]]:
        """按 ID 获取设备。"""
        row = self.query_one("SELECT * FROM industrial_devices WHERE id=?", (device_id,))
        return self._device_from_row(row) if row else None

    def update_device(self, device_id: str, patch: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """局部更新设备。"""
        if not self.get_device(device_id):
            return None
        allowed = {
            "name",
            "type",
            "line",
            "location",
            "status",
            "health",
            "firmware",
            "mqtt_topic",
            "metadata",
        }
        assignments: List[str] = []
        params: List[Any] = []
        for key, value in patch.items():
            if key not in allowed or value is None:
                continue
            assignments.append(f"{key}=?")
            params.append(_json_dumps(value) if key == "metadata" else value)
        if assignments:
            assignments.append("updated_at=?")
            params.extend([_now(), device_id])
            self.execute(
                f"UPDATE industrial_devices SET {', '.join(assignments)} WHERE id=?",
                tuple(params),
            )
        return self.get_device(device_id)

    def delete_device(self, device_id: str) -> bool:
        """删除设备及其遥测。"""
        cursor = self.execute("DELETE FROM industrial_devices WHERE id=?", (device_id,))
        self.execute("DELETE FROM industrial_telemetry WHERE device_id=?", (device_id,))
        return cursor.rowcount > 0

    # ------------------------------------------------------------------
    # 遥测 / 数据总线
    # ------------------------------------------------------------------
    def add_telemetry(self, device_id: str, data: Dict[str, Any]) -> Dict[str, Any]:
        """写入一条遥测点。"""
        created_at = float(data.get("created_at") or _now())
        cursor = self.execute(
            """
            INSERT INTO industrial_telemetry (device_id, metric, value, unit, topic, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                device_id,
                data["metric"],
                float(data["value"]),
                data.get("unit", ""),
                data.get("topic", ""),
                created_at,
            ),
        )
        row = self.query_one("SELECT * FROM industrial_telemetry WHERE id=?", (cursor.lastrowid,))
        return dict(row)

    def list_telemetry(
        self,
        device_id: Optional[str] = None,
        metric: Optional[str] = None,
        limit: int = 200,
    ) -> List[Dict[str, Any]]:
        """按设备/指标查询遥测，默认返回最新记录。"""
        clauses: List[str] = []
        params: List[Any] = []
        if device_id:
            clauses.append("device_id=?")
            params.append(device_id)
        if metric:
            clauses.append("metric=?")
            params.append(metric)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        rows = self.query(
            f"SELECT * FROM industrial_telemetry {where} ORDER BY created_at DESC, id DESC LIMIT ?",
            (*params, int(limit)),
        )
        return [dict(r) for r in rows]

    def telemetry_series(self, metric: str, hours: int = 12) -> List[Dict[str, Any]]:
        """返回某指标近 N 小时的聚合序列（按半小时桶）。"""
        since = _now() - hours * 3600
        rows = self.query(
            """
            SELECT
                CAST((created_at - ?) / 1800 AS INTEGER) AS bucket,
                AVG(value) AS avg_value,
                MAX(value) AS max_value,
                MIN(created_at) AS ts
            FROM industrial_telemetry
            WHERE metric=? AND created_at>=?
            GROUP BY bucket
            ORDER BY ts ASC
            """,
            (since, metric, since),
        )
        return [dict(r) for r in rows]

    def log_event(
        self,
        *,
        level: str,
        source: str,
        message: str,
        payload: Optional[Dict[str, Any]] = None,
        created_at: Optional[float] = None,
    ) -> Dict[str, Any]:
        """写入数据总线/系统事件。"""
        cursor = self.execute(
            """
            INSERT INTO industrial_events (level, source, message, payload, created_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (level, source, message, _json_dumps(payload or {}), created_at or _now()),
        )
        row = self.query_one("SELECT * FROM industrial_events WHERE id=?", (cursor.lastrowid,))
        return self._event_from_row(row)  # type: ignore[arg-type]

    def list_events(self, limit: int = 50, source: str | None = None) -> List[Dict[str, Any]]:
        """列出最新事件，可按来源系统过滤。"""
        if source:
            rows = self.query(
                "SELECT * FROM industrial_events WHERE source=? ORDER BY created_at DESC, id DESC LIMIT ?",
                (source, int(limit)),
            )
        else:
            rows = self.query(
                "SELECT * FROM industrial_events ORDER BY created_at DESC, id DESC LIMIT ?",
                (int(limit),),
            )
        return [self._event_from_row(r) for r in rows]

    # ------------------------------------------------------------------
    # 工单 CRUD
    # ------------------------------------------------------------------
    def create_work_order(self, data: Dict[str, Any]) -> Dict[str, Any]:
        """创建工单。"""
        now = _now()
        order_id = f"wo-{uuid.uuid4().hex[:10]}"
        self.execute(
            """
            INSERT INTO industrial_work_orders
            (id, title, device_id, type, priority, status, assignee, description, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                order_id,
                data["title"],
                data.get("device_id"),
                data.get("type", "maintenance"),
                data.get("priority", "medium"),
                data.get("status", "open"),
                data.get("assignee", "未分配"),
                data.get("description", ""),
                now,
                now,
            ),
        )
        return self.get_work_order(order_id)  # type: ignore[return-value]

    def list_work_orders(self) -> List[Dict[str, Any]]:
        """列出工单。"""
        rows = self.query("SELECT * FROM industrial_work_orders ORDER BY created_at DESC")
        return [dict(r) for r in rows]

    def get_work_order(self, order_id: str) -> Optional[Dict[str, Any]]:
        """按 ID 获取工单。"""
        row = self.query_one("SELECT * FROM industrial_work_orders WHERE id=?", (order_id,))
        return dict(row) if row else None

    def update_work_order(self, order_id: str, patch: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """局部更新工单。"""
        if not self.get_work_order(order_id):
            return None
        allowed = {"title", "device_id", "type", "priority", "status", "assignee", "description"}
        assignments: List[str] = []
        params: List[Any] = []
        for key, value in patch.items():
            if key in allowed and value is not None:
                assignments.append(f"{key}=?")
                params.append(value)
        if assignments:
            assignments.append("updated_at=?")
            params.extend([_now(), order_id])
            self.execute(
                f"UPDATE industrial_work_orders SET {', '.join(assignments)} WHERE id=?",
                tuple(params),
            )
        return self.get_work_order(order_id)

    def delete_work_order(self, order_id: str) -> bool:
        """删除工单。"""
        return self.execute("DELETE FROM industrial_work_orders WHERE id=?", (order_id,)).rowcount > 0

    # ------------------------------------------------------------------
    # 知识条目 CRUD / 索引状态
    # ------------------------------------------------------------------
    def create_knowledge_doc(self, data: Dict[str, Any]) -> Dict[str, Any]:
        """创建知识条目。"""
        now = _now()
        doc_id = f"kd-{uuid.uuid4().hex[:10]}"
        self.execute(
            """
            INSERT INTO industrial_knowledge_docs
            (id, title, category, content, tags, indexed, vector_backend, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, 0, '', ?, ?)
            """,
            (
                doc_id,
                data["title"],
                data.get("category", "sop"),
                data["content"],
                _json_dumps(data.get("tags", [])),
                now,
                now,
            ),
        )
        return self.get_knowledge_doc(doc_id)  # type: ignore[return-value]

    def list_knowledge_docs(self) -> List[Dict[str, Any]]:
        """列出知识条目。"""
        rows = self.query("SELECT * FROM industrial_knowledge_docs ORDER BY created_at ASC")
        return [self._knowledge_from_row(r) for r in rows]

    def get_knowledge_doc(self, doc_id: str) -> Optional[Dict[str, Any]]:
        """按 ID 获取知识条目。"""
        row = self.query_one("SELECT * FROM industrial_knowledge_docs WHERE id=?", (doc_id,))
        return self._knowledge_from_row(row) if row else None

    def update_knowledge_doc(self, doc_id: str, patch: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """局部更新知识条目；内容变化后自动标记为待重建索引。"""
        if not self.get_knowledge_doc(doc_id):
            return None
        allowed = {"title", "category", "content", "tags"}
        assignments: List[str] = []
        params: List[Any] = []
        for key, value in patch.items():
            if key in allowed and value is not None:
                assignments.append(f"{key}=?")
                params.append(_json_dumps(value) if key == "tags" else value)
        if assignments:
            assignments.extend(["indexed=0", "vector_backend=''", "updated_at=?"])
            params.extend([_now(), doc_id])
            self.execute(
                f"UPDATE industrial_knowledge_docs SET {', '.join(assignments)} WHERE id=?",
                tuple(params),
            )
        return self.get_knowledge_doc(doc_id)

    def mark_knowledge_indexed(self, doc_ids: Iterable[str], backend: str) -> None:
        """将知识条目标记为已索引。"""
        for doc_id in doc_ids:
            self.execute(
                "UPDATE industrial_knowledge_docs SET indexed=1, vector_backend=?, updated_at=? WHERE id=?",
                (backend, _now(), doc_id),
            )

    def delete_knowledge_doc(self, doc_id: str) -> bool:
        """删除知识条目。"""
        return self.execute("DELETE FROM industrial_knowledge_docs WHERE id=?", (doc_id,)).rowcount > 0

    # ------------------------------------------------------------------
    # 场景 / 运行记录
    # ------------------------------------------------------------------
    def create_scenario(self, data: Dict[str, Any]) -> Dict[str, Any]:
        """创建 MACC 场景。"""
        now = _now()
        scenario_id = f"sc-{uuid.uuid4().hex[:10]}"
        self.execute(
            """
            INSERT INTO industrial_scenarios
            (id, name, description, trigger_type, enabled, nodes, edges, config, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                scenario_id,
                data["name"],
                data.get("description", ""),
                data.get("trigger_type", "manual"),
                1 if data.get("enabled", True) else 0,
                _json_dumps(data.get("nodes", [])),
                _json_dumps(data.get("edges", [])),
                _json_dumps(data.get("config", {})),
                now,
                now,
            ),
        )
        return self.get_scenario(scenario_id)  # type: ignore[return-value]

    def list_scenarios(self) -> List[Dict[str, Any]]:
        """列出场景。"""
        rows = self.query("SELECT * FROM industrial_scenarios ORDER BY created_at ASC")
        return [self._scenario_from_row(r) for r in rows]

    def get_scenario(self, scenario_id: str) -> Optional[Dict[str, Any]]:
        """按 ID 获取场景。"""
        row = self.query_one("SELECT * FROM industrial_scenarios WHERE id=?", (scenario_id,))
        return self._scenario_from_row(row) if row else None

    def update_scenario(self, scenario_id: str, patch: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """局部更新场景。"""
        if not self.get_scenario(scenario_id):
            return None
        allowed = {"name", "description", "trigger_type", "enabled", "nodes", "edges", "config"}
        assignments: List[str] = []
        params: List[Any] = []
        for key, value in patch.items():
            if key not in allowed or value is None:
                continue
            assignments.append(f"{key}=?")
            if key in {"nodes", "edges", "config"}:
                params.append(_json_dumps(value))
            elif key == "enabled":
                params.append(1 if value else 0)
            else:
                params.append(value)
        if assignments:
            assignments.append("updated_at=?")
            params.extend([_now(), scenario_id])
            self.execute(
                f"UPDATE industrial_scenarios SET {', '.join(assignments)} WHERE id=?",
                tuple(params),
            )
        return self.get_scenario(scenario_id)

    def delete_scenario(self, scenario_id: str) -> bool:
        """删除场景。"""
        return self.execute("DELETE FROM industrial_scenarios WHERE id=?", (scenario_id,)).rowcount > 0

    def create_run(
        self,
        *,
        scenario_id: str,
        scenario_name: str,
        status: str,
        input_data: Dict[str, Any],
        output: Dict[str, Any],
        trace: List[Dict[str, Any]],
        started_at: float,
        finished_at: float,
    ) -> Dict[str, Any]:
        """写入一次场景运行记录。"""
        run_id = f"run-{uuid.uuid4().hex[:10]}"
        self.execute(
            """
            INSERT INTO industrial_runs
            (id, scenario_id, scenario_name, status, input, output, trace, started_at, finished_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                run_id,
                scenario_id,
                scenario_name,
                status,
                _json_dumps(input_data),
                _json_dumps(output),
                _json_dumps(trace),
                started_at,
                finished_at,
            ),
        )
        return self.get_run(run_id)  # type: ignore[return-value]

    def list_runs(self, limit: int = 30) -> List[Dict[str, Any]]:
        """列出运行记录。"""
        rows = self.query(
            "SELECT * FROM industrial_runs ORDER BY started_at DESC LIMIT ?",
            (int(limit),),
        )
        return [self._run_from_row(r) for r in rows]

    def get_run(self, run_id: str) -> Optional[Dict[str, Any]]:
        """按 ID 获取运行记录。"""
        row = self.query_one("SELECT * FROM industrial_runs WHERE id=?", (run_id,))
        return self._run_from_row(row) if row else None

    # ------------------------------------------------------------------
    # 聚合统计
    # ------------------------------------------------------------------
    def count_table(self, table: str) -> int:
        """返回白名单表记录数。"""
        allowed = {
            "industrial_devices",
            "industrial_telemetry",
            "industrial_work_orders",
            "industrial_knowledge_docs",
            "industrial_scenarios",
            "industrial_runs",
            "industrial_events",
        }
        if table not in allowed:
            raise ValueError(f"不允许统计的表: {table}")
        row = self.query_one(f"SELECT COUNT(*) AS c FROM {table}")
        return int(row["c"] if row else 0)

    def count_where(self, table: str, where: str, params: tuple = ()) -> int:
        """按条件返回白名单表记录数。"""
        allowed = {
            "industrial_devices",
            "industrial_work_orders",
            "industrial_knowledge_docs",
            "industrial_scenarios",
            "industrial_runs",
        }
        if table not in allowed:
            raise ValueError(f"不允许统计的表: {table}")
        row = self.query_one(f"SELECT COUNT(*) AS c FROM {table} WHERE {where}", params)
        return int(row["c"] if row else 0)
