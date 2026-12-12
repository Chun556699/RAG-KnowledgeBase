"""
工业 MACC 演示域服务编排层。

将存储、向量库、MQTT 数据总线、LangGraph 工作流与可选真实 LLM 组装成完整业务闭环。
该层是 API 路由与核心能力之间的边界，便于单元测试与后续替换生产组件。
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import random
import time
from typing import Any, Dict, List, Optional

from app.config import Settings
from app.core.llm.base import GenerationConfig, Message, Role
from app.core.llm.factory import LLMFactory
from app.industrial.mqtt_bus import MQTTBridge
from app.industrial.store import IndustrialStore
from app.industrial.vector import VectorStoreRouter
from app.industrial.workflow import WorkflowEngine
from app.utils.logger import get_logger

logger = get_logger(__name__)


class IndustrialService:
    """工业多智能体演示服务。"""

    def __init__(
        self,
        *,
        settings: Settings,
        store: IndustrialStore,
        vector_store: VectorStoreRouter,
        mqtt_bridge: MQTTBridge,
        llm_factory: Optional[LLMFactory] = None,
    ) -> None:
        self.settings = settings
        self.store = store
        self.vector_store = vector_store
        self.mqtt = mqtt_bridge
        self.llm_factory = llm_factory
        self._vector_fingerprints: Dict[str, str] = {}
        self.workflow = WorkflowEngine(
            store=store,
            vector_store=vector_store,
            mqtt_publish=lambda topic, payload: self.mqtt.publish(topic, payload),
            llm_complete=self._llm_complete_sync,
            llm_ready=self._llm_ready,
            sync_vector_backend=self._ensure_backend_synced,
            allow_private_callback_urls=settings.industrial_http_allow_private_callbacks,
        )
        self.seed_if_empty()
        self._ensure_vector_index_fresh()

    # ------------------------------------------------------------------
    # 生命周期
    # ------------------------------------------------------------------
    async def start(self) -> None:
        """启动外部桥接。"""
        await self.mqtt.start()

    async def stop(self) -> None:
        """停止外部桥接。"""
        await self.mqtt.stop()

    # ------------------------------------------------------------------
    # 向量索引一致性：非默认后端首次选择时按需同步
    # ------------------------------------------------------------------
    @staticmethod
    def _knowledge_fingerprint(docs: List[Dict[str, Any]]) -> str:
        """计算知识内容指纹，用于判断某个向量后端是否需要同步。"""
        payload = [
            {
                "id": doc["id"],
                "title": doc["title"],
                "category": doc.get("category", "sop"),
                "content": doc["content"],
                "updated_at": doc.get("updated_at", 0),
            }
            for doc in sorted(docs, key=lambda item: item["id"])
        ]
        raw = json.dumps(payload, ensure_ascii=False, sort_keys=True)
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    def _mark_backend_synced(self, backend_name: str) -> None:
        """记录指定后端已与当前知识内容一致。"""
        docs = self.store.list_knowledge_docs()
        self._vector_fingerprints[backend_name] = self._knowledge_fingerprint(docs)

    def _ensure_backend_synced(self, backend_name: Optional[str] = None) -> None:
        """
        确保本次查询命中的后端索引与 SQLite 知识库一致。

        Chroma/Milvus 是可切换适配后端；如果用户先使用默认后端、后在页面上切换
        到另一个后端，不能因为后者尚未写入向量而返回空结果。这里采用懒同步：
        仅首次切换或内容变化时重建该后端索引，避免每次查询都付全量成本。
        """
        docs = self.store.list_knowledge_docs()
        requested = (backend_name or self.vector_store.active_backend).lower()
        if requested == "auto":
            requested = self.vector_store.active_backend
        backend, _ = self.vector_store.backend(requested)
        actual = backend.name
        fingerprint = self._knowledge_fingerprint(docs)
        if self._vector_fingerprints.get(actual) != fingerprint or backend.count() != len(docs):
            logger.info("按需同步向量后端: backend=%s docs=%d", actual, len(docs))
            self.vector_store.reindex(docs, backend_name=actual)
        self._vector_fingerprints[actual] = fingerprint

    # ------------------------------------------------------------------
    # 种子数据：保证首次启动即有完整业务场景
    # ------------------------------------------------------------------
    def seed_if_empty(self) -> None:
        """首次启动写入演示数据；已有数据时补齐过期的 12 小时趋势。"""
        if self.store.count_table("industrial_devices") == 0:
            logger.info("初始化工业 MACC 演示种子数据…")
            devices = self._seed_devices()
            self._seed_historical_telemetry(devices)
            self._seed_work_orders(devices)
            docs = self._seed_knowledge_docs()
            if docs:
                self.vector_store.reindex(docs)
                self.store.mark_knowledge_indexed([d["id"] for d in docs], self.vector_store.active_backend)
                self._mark_backend_synced(self.vector_store.active_backend)
            self._seed_scenarios()
            self.store.log_event(
                level="info",
                source="seed",
                message="工业 MACC 演示数据初始化完成",
                payload={"devices": len(devices), "knowledge_docs": len(docs)},
            )
            return
        self._refresh_stale_demo_telemetry()

    def _refresh_stale_demo_telemetry(self, stale_after_hours: int = 6) -> None:
        """服务重启后刷新过期演示趋势，避免长期运行的大屏只剩空图表。"""
        devices = self.store.list_devices()
        if not devices:
            return
        latest = self.store.list_telemetry(limit=1)
        latest_ts = float(latest[0]["created_at"]) if latest else 0.0
        if time.time() - latest_ts < stale_after_hours * 3600:
            return
        logger.info("演示遥测已超过 %d 小时未更新，重新生成近 12 小时趋势…", stale_after_hours)
        self._seed_historical_telemetry(devices)

    def _ensure_vector_index_fresh(self) -> None:
        """向量后端切换或可选依赖后装时，自动校正索引数量。"""
        docs = self.store.list_knowledge_docs()
        if len(docs) != self.vector_store.active.count():
            logger.info(
                "工业向量索引与知识条目不一致，自动重建: docs=%d vectors=%d backend=%s",
                len(docs),
                self.vector_store.active.count(),
                self.vector_store.active_backend,
            )
            self.reindex_knowledge()
        else:
            self._mark_backend_synced(self.vector_store.active_backend)

    def _seed_devices(self) -> List[Dict[str, Any]]:
        """写入产线设备。"""
        samples = [
            {
                "name": "CNC-01 五轴加工中心",
                "type": "cnc",
                "line": "A线",
                "location": "机加车间 A-01",
                "status": "warning",
                "health": 76,
                "firmware": "CNC-OS 4.2.1",
                "metadata": {"vendor": "玄数装备", "criticality": "A", "spindle_power": "22kW"},
            },
            {
                "name": "RBT-02 六轴机器人",
                "type": "robot",
                "line": "A线",
                "location": "装配工位 A-02",
                "status": "online",
                "health": 93,
                "firmware": "RCtrl 2.8.0",
                "metadata": {"vendor": "玄数机器人", "payload": "20kg", "reach": "1.8m"},
            },
            {
                "name": "CMP-03 空压机",
                "type": "compressor",
                "line": "动力站",
                "location": "公辅车间 C-03",
                "status": "critical",
                "health": 61,
                "firmware": "AirCtl 1.9.4",
                "metadata": {"rated_pressure": "0.8MPa", "criticality": "A"},
            },
            {
                "name": "CNV-04 倍速链输送线",
                "type": "conveyor",
                "line": "B线",
                "location": "装配车间 B-04",
                "status": "online",
                "health": 88,
                "firmware": "LineCtl 3.1.2",
                "metadata": {"length": "42m", "stations": 12},
            },
            {
                "name": "ENG-05 能源网关",
                "type": "energy",
                "line": "全厂",
                "location": "配电室 E-05",
                "status": "online",
                "health": 97,
                "firmware": "EMesh 5.0.3",
                "metadata": {"meters": 36, "protocols": ["MQTT", "HTTP", "ModbusTCP"]},
            },
        ]
        return [self.store.create_device(item) for item in samples]

    def _seed_historical_telemetry(self, devices: List[Dict[str, Any]]) -> None:
        """生成近 12 小时高保真遥测历史，供大屏趋势图展示。"""
        rng = random.Random(20261210)
        now = time.time()
        profiles = {
            "cnc": [("temperature", 58, 6, "°C"), ("vibration", 2.6, 0.7, "mm/s"), ("power", 18, 2.5, "kW")],
            "robot": [("temperature", 45, 4, "°C"), ("vibration", 1.7, 0.4, "mm/s"), ("power", 8.5, 1.2, "kW")],
            "compressor": [("pressure", 0.72, 0.06, "MPa"), ("temperature", 70, 5, "°C"), ("power", 24, 3, "kW")],
            "conveyor": [("temperature", 42, 3, "°C"), ("vibration", 2.0, 0.5, "mm/s"), ("power", 7, 0.8, "kW")],
            "energy": [("power", 86, 10, "kW"), ("power_factor", 0.92, 0.02, "")],
        }
        for device in devices:
            metrics = profiles.get(device["type"], profiles["cnc"])
            for step in range(24, 0, -1):
                ts = now - step * 1800
                for metric, base, spread, unit in metrics:
                    drift = 4.5 if device["status"] == "critical" and metric == "temperature" else 0
                    value = round(max(0.0, rng.gauss(base + drift, spread)), 2)
                    self.store.add_telemetry(
                        device["id"],
                        {
                            "metric": metric,
                            "value": value,
                            "unit": unit,
                            "topic": device["mqtt_topic"],
                            "created_at": ts,
                        },
                    )
        self.store.log_event(
            level="info",
            source="simulator",
            message="近 12 小时工业遥测历史已生成",
            payload={"points": len(devices) * 24 * 3},
        )

    def _seed_work_orders(self, devices: List[Dict[str, Any]]) -> None:
        """写入典型工单。"""
        by_type = {d["type"]: d for d in devices}
        samples = [
            {
                "title": "CMP-03 排气温度偏高复核",
                "device_id": by_type["compressor"]["id"],
                "type": "maintenance",
                "priority": "urgent",
                "status": "in_progress",
                "assignee": "周工",
                "description": "空压机排气温度连续越限，检查冷却水路、润滑油位与温度传感器漂移。",
            },
            {
                "title": "CNC-01 主轴振动趋势分析",
                "device_id": by_type["cnc"]["id"],
                "type": "inspection",
                "priority": "high",
                "status": "open",
                "assignee": "李工",
                "description": "结合振动频谱与最近刀具更换记录，判断是否存在轴承磨损或动平衡异常。",
            },
            {
                "title": "A线夜班能耗优化验证",
                "device_id": by_type["energy"]["id"],
                "type": "optimization",
                "priority": "medium",
                "status": "open",
                "assignee": "王工",
                "description": "验证非满产时段空压机和输送线联动停机策略，目标降低 6% 夜班能耗。",
            },
        ]
        for item in samples:
            self.store.create_work_order(item)

    def _seed_knowledge_docs(self) -> List[Dict[str, Any]]:
        """写入工业知识库条目。"""
        samples = [
            {
                "title": "CNC 主轴温度异常处置 SOP",
                "category": "sop",
                "tags": ["CNC", "温度", "主轴", "SOP"],
                "content": "当 CNC 主轴温度超过 75°C 或 30 分钟斜率持续上升时，应按以下步骤处置：1）降低主轴负载并确认切削液流量；2）检查主轴冷却机出水温度与滤网压差；3）复核最近换刀、换型与加工参数变更；4）若温度超过 82°C 或伴随振动升高，立即停机并创建高优先级工单；5）维修完成后将结果回写设备台账与数据总线。",
            },
            {
                "title": "振动升高根因分析案例：轴承磨损与动平衡",
                "category": "case",
                "tags": ["振动", "轴承", "故障案例"],
                "content": "某加工中心振动速度从 2.4mm/s 升至 5.1mm/s，频谱中一倍频与轴承特征频率明显。排查发现主轴后端轴承润滑不足并伴随轻微点蚀。处理措施：更换轴承、补充润滑、重新做动平衡。复盘要求：振动超过 4.0mm/s 时必须结合温度、负载、刀具寿命综合判断，不能仅凭单点阈值停机。",
            },
            {
                "title": "空压机排气高温与压力波动排查规范",
                "category": "sop",
                "tags": ["空压机", "压力", "高温"],
                "content": "空压机排气温度高于 85°C、压力波动超过 ±0.08MPa 时，优先检查冷却水流量、润滑油位、最小压力阀与后处理滤芯。若伴随电流上升，应评估进气滤网堵塞。处置期间保持旁路供气，避免影响产线节拍。完成后连续观察 2 小时，确认温度斜率恢复平稳。",
            },
            {
                "title": "工业 MQTT 遥测报文规范",
                "category": "spec",
                "tags": ["MQTT", "数据总线", "遥测"],
                "content": "推荐 Topic：factory/{line}/{device_id}/telemetry。Payload 使用 JSON：{device_id, metric, value, unit, ts, quality}。设备控制命令写入 factory/{line}/{device_id}/control。平台侧应保留原始报文、解析后指标、质量位与来源系统，便于追溯。断线重连需支持指数退避，主题命名避免空格与中文。",
            },
            {
                "title": "夜班能耗优化策略：空压站与输送线联动",
                "category": "case",
                "tags": ["能耗", "优化", "空压站"],
                "content": "在非满产时段，空压站可按压力上限/下限轮换加载，输送线在无工件信号 8 分钟后进入低速待机。某工厂实施后夜班能耗下降 6.8%，关键风险是压力恢复时间影响首件节拍，因此需要设置唤醒提前量并在上班前 20 分钟恢复标准压力。",
            },
            {
                "title": "告警升级与工单闭环规则",
                "category": "spec",
                "tags": ["告警", "工单", "闭环"],
                "content": "告警按提示、预警、严重三级管理。单点越限持续 3 分钟进入预警；关键设备严重告警必须自动生成工单并明确责任人；工单完成后需要回写原因分类、处理措施、停机时长与验证指标。Agent 只能建议处置，涉及停机和控制下发时必须保留人工确认或权限审计。",
            },
            {
                "title": "RAG Prompt 注入调试检查清单",
                "category": "spec",
                "tags": ["RAG", "Prompt", "调试"],
                "content": "调试 RAG 时应检查：1）检索 query 是否包含设备、指标、阈值和工况；2）注入 context 是否来自正确知识条目；3）prompt 是否明确要求依据资料、不编造；4）回答是否引用命中条目；5）无命中时必须提示资料不足。建议在 API 响应中返回 prompt、命中片段、向量后端和相似度，便于逐链路定位问题。",
            },
        ]
        return [self.store.create_knowledge_doc(item) for item in samples]

    def _seed_scenarios(self) -> None:
        """写入三类可直接运行的 MACC 场景。"""
        scenarios = [
            {
                "name": "设备异常诊断与工单闭环",
                "description": "遥测越限后检索知识库、生成诊断、按风险分支创建工单、下发 MQTT 巡检指令并回调 MES。",
                "trigger_type": "manual",
                "enabled": True,
                "nodes": [
                    {"id": "trigger", "type": "trigger", "name": "接收告警上下文", "config": {"trigger_type": "manual"}},
                    {"id": "retrieve", "type": "retrieve", "name": "知识库检索", "config": {"query_template": "{{input.device_name}} {{input.metric}} 异常 处置 SOP", "top_k": 3}},
                    {"id": "diagnose", "type": "llm", "name": "RAG 诊断生成", "config": {"use_real_llm": True}},
                    {"id": "risk", "type": "condition", "name": "风险阈值判断", "config": {"field": "input.value", "operator": "gte", "value": 75, "true_branch": "high", "false_branch": "normal"}},
                    {"id": "create_order", "type": "action", "name": "创建高优先级工单", "config": {"action": "create_work_order", "priority": "urgent", "assignee": "智能运维组"}},
                    {"id": "mqtt_cmd", "type": "mqtt", "name": "下发巡检 MQTT 指令", "config": {"topic": "factory/control/{{input.device_id}}", "command": "inspect"}},
                    {"id": "mes_callback", "type": "http", "name": "REST 回调 MES", "config": {"mock": True, "url": "https://mes.example.local/api/alarm-callback"}},
                    {"id": "notify_normal", "type": "action", "name": "普通告警通知", "config": {"action": "notify", "level": "info", "message": "{{input.device_name}} 指标轻微波动，进入观察"}},
                    {"id": "finish", "type": "end", "name": "汇总闭环结果", "config": {}},
                ],
                "edges": [
                    {"source": "trigger", "target": "retrieve"},
                    {"source": "retrieve", "target": "diagnose"},
                    {"source": "diagnose", "target": "risk"},
                    {"source": "risk", "target": "create_order", "condition": "high"},
                    {"source": "risk", "target": "notify_normal", "condition": "normal"},
                    {"source": "create_order", "target": "mqtt_cmd"},
                    {"source": "mqtt_cmd", "target": "mes_callback"},
                    {"source": "mes_callback", "target": "finish"},
                    {"source": "notify_normal", "target": "finish"},
                ],
                "config": {"owner": "工业智能体组", "version": "1.0", "human_in_loop_ready": True},
            },
            {
                "name": "夜班能耗优化建议",
                "description": "聚合能源知识、分析夜班负载，输出节能策略并通知能源管理员。",
                "trigger_type": "schedule",
                "enabled": True,
                "nodes": [
                    {"id": "trigger", "type": "trigger", "name": "定时触发", "config": {"trigger_type": "schedule"}},
                    {"id": "retrieve", "type": "retrieve", "name": "检索能耗案例", "config": {"query_template": "夜班 能耗 优化 空压站 输送线", "top_k": 3}},
                    {"id": "analyze", "type": "llm", "name": "生成节能分析", "config": {"use_real_llm": True}},
                    {"id": "notify", "type": "action", "name": "通知能源管理员", "config": {"action": "notify", "level": "info", "message": "夜班能耗优化建议已生成"}},
                    {"id": "finish", "type": "end", "name": "输出结果", "config": {}},
                ],
                "edges": [],
                "config": {"owner": "能源管理组", "schedule": "0 22 * * *"},
            },
            {
                "name": "REST 报数质量巡检",
                "description": "接收 MES/SCADA REST 报数后检查字段完整性，必要时调用知识库生成修正建议。",
                "trigger_type": "http",
                "enabled": True,
                "nodes": [
                    {"id": "trigger", "type": "trigger", "name": "REST 报数触发", "config": {"trigger_type": "http"}},
                    {"id": "quality", "type": "condition", "name": "数值质量检查", "config": {"field": "input.value", "operator": "gte", "value": 0, "true_branch": "normal", "false_branch": "high"}},
                    {"id": "retrieve", "type": "retrieve", "name": "检索报文规范", "config": {"query_template": "MQTT REST 遥测 报文 规范", "top_k": 2}},
                    {"id": "suggest", "type": "llm", "name": "生成修正建议", "config": {"use_real_llm": True}},
                    {"id": "finish", "type": "end", "name": "完成巡检", "config": {}},
                ],
                "edges": [
                    {"source": "trigger", "target": "quality"},
                    {"source": "quality", "target": "retrieve", "condition": "high"},
                    {"source": "quality", "target": "finish", "condition": "normal"},
                    {"source": "retrieve", "target": "suggest"},
                    {"source": "suggest", "target": "finish"},
                ],
                "config": {"owner": "数据平台组"},
            },
        ]
        for item in scenarios:
            self.store.create_scenario(item)

    # ------------------------------------------------------------------
    # 设备 / 遥测 / 总线
    # ------------------------------------------------------------------
    def create_device(self, data: Dict[str, Any]) -> Dict[str, Any]:
        """创建设备并写入审计事件。"""
        device = self.store.create_device(data)
        self.store.log_event(level="info", source="api", message=f"新设备接入：{device['name']}", payload=device)
        return device

    def add_telemetry(self, device_id: str, data: Dict[str, Any]) -> Dict[str, Any]:
        """写入遥测并进行轻量规则评估。"""
        point = self.store.add_telemetry(device_id, data)
        metric = data.get("metric")
        value = float(data.get("value", 0))
        if metric == "temperature" and value >= 78:
            self.store.update_device(device_id, {"status": "critical"})
            self.store.log_event(level="critical", source="rule-engine", message=f"设备 {device_id} 温度严重越限", payload=point)
        elif metric == "temperature" and value >= 68:
            self.store.update_device(device_id, {"status": "warning"})
            self.store.log_event(level="warning", source="rule-engine", message=f"设备 {device_id} 温度预警", payload=point)
        return point

    # ------------------------------------------------------------------
    # 知识库 / RAG
    # ------------------------------------------------------------------
    def create_knowledge_doc(self, data: Dict[str, Any]) -> Dict[str, Any]:
        """创建知识条目并立即索引。"""
        doc = self.store.create_knowledge_doc(data)
        self.vector_store.index_documents([doc])
        self.store.mark_knowledge_indexed([doc["id"]], self.vector_store.active_backend)
        self._mark_backend_synced(self.vector_store.active_backend)
        return self.store.get_knowledge_doc(doc["id"])  # type: ignore[return-value]

    def update_knowledge_doc(self, doc_id: str, patch: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """更新知识条目并重建该条目向量。"""
        doc = self.store.update_knowledge_doc(doc_id, patch)
        if doc:
            self.vector_store.index_documents([doc])
            self.store.mark_knowledge_indexed([doc_id], self.vector_store.active_backend)
            self._mark_backend_synced(self.vector_store.active_backend)
            doc = self.store.get_knowledge_doc(doc_id)
        return doc

    def reindex_knowledge(self) -> Dict[str, Any]:
        """全量重建工业知识向量索引。"""
        docs = self.store.list_knowledge_docs()
        count = self.vector_store.reindex(docs)
        self.store.mark_knowledge_indexed([d["id"] for d in docs], self.vector_store.active_backend)
        self._mark_backend_synced(self.vector_store.active_backend)
        self.store.log_event(
            level="info",
            source="rag-admin",
            message=f"工业知识库索引重建完成（{count} 条）",
            payload={"backend": self.vector_store.active_backend, "count": count},
        )
        return {"indexed": count, "backend": self.vector_store.active_backend}

    def delete_knowledge_doc(self, doc_id: str) -> bool:
        """删除知识条目与向量。"""
        self.vector_store.delete_documents([doc_id])
        deleted = self.store.delete_knowledge_doc(doc_id)
        if deleted:
            self._mark_backend_synced(self.vector_store.active_backend)
        return deleted

    def rag_query(
        self,
        *,
        query: str,
        top_k: int,
        backend: Optional[str] = None,
        prompt_template: Optional[str] = None,
        use_real_llm: bool = True,
    ) -> Dict[str, Any]:
        """执行工业 RAG 查询，并返回完整 prompt 注入证据链。"""
        self._ensure_backend_synced(backend)
        hits, active_backend, fallback = self.vector_store.search(query, top_k=top_k, backend_name=backend)
        context = "\n\n".join(
            f"[{idx}] {hit['title']}（{hit['category']}，相关度 {hit['score']:.2f}）\n{hit['content']}"
            for idx, hit in enumerate(hits, 1)
        ) or "（无命中知识，必须明确说明资料不足）"
        template = prompt_template or (
            "你是工业数字化智能体。请严格依据知识库上下文回答，不得编造。\n"
            "问题：{{query}}\n\n知识库上下文：\n{{context}}\n\n"
            "输出格式：结论 / 依据 / 处置步骤 / 需要人工确认的风险。"
        )
        prompt = template.replace("{{query}}", query).replace("{{context}}", context)
        answer = ""
        llm_mode = "offline_mock"
        if use_real_llm and self._llm_ready():
            try:
                answer = self._llm_complete_sync(prompt)
                llm_mode = "real_llm" if answer.strip() else "offline_mock"
            except Exception as exc:  # noqa: BLE001 - 密钥/网络故障不影响离线演示
                logger.warning("工业 RAG 真实 LLM 调用失败，使用离线生成: %s", exc)
        if not answer.strip():
            answer = self._offline_rag_answer(query, hits)
            llm_mode = "offline_mock"
        return {
            "query": query,
            "answer": answer,
            "prompt": prompt,
            "hits": hits,
            "backend": active_backend,
            "fallback_used": fallback,
            "llm_mode": llm_mode,
        }

    @staticmethod
    def _offline_rag_answer(query: str, hits: List[Dict[str, Any]]) -> str:
        """离线 RAG 答案生成，保证无密钥也可演示。"""
        if not hits:
            return "资料不足：当前工业知识库没有命中与该问题足够相关的内容。建议先补充 SOP/案例/报文规范，或放宽查询关键词。"
        top = hits[0]
        titles = "、".join(hit["title"] for hit in hits[:3])
        return (
            f"结论：优先参考《{top['title']}》。该问题命中 {len(hits)} 条工业知识：{titles}。\n"
            f"依据：最高相关度 {top['score']:.2f}，知识类别为 {top['category']}。\n"
            "建议步骤：1）核对设备、指标、阈值与工况是否一致；2）按 SOP 执行低风险检查；"
            "3）若涉及停机、控制下发或安全联锁，必须人工确认；4）处置结果回写工单与数据总线形成闭环。\n"
            "该回答为离线演示生成；接入 DeepSeek/MiMo 密钥后，可使用同一注入 prompt 调用真实模型。"
        )

    # ------------------------------------------------------------------
    # MACC 场景运行
    # ------------------------------------------------------------------
    def run_scenario(
        self,
        scenario_id: str,
        input_data: Dict[str, Any],
    ) -> Dict[str, Any]:
        """运行 MACC 场景并持久化执行轨迹。"""
        scenario = self.store.get_scenario(scenario_id)
        if not scenario:
            raise KeyError(f"场景不存在: {scenario_id}")
        if not scenario.get("enabled", True):
            raise ValueError("场景已停用")
        enriched_input = dict(input_data)
        device_id = enriched_input.get("device_id")
        if device_id and "device_name" not in enriched_input:
            device = self.store.get_device(str(device_id))
            if device:
                enriched_input["device_name"] = device["name"]
        started = time.time()
        result = self.workflow.run(scenario, enriched_input)
        finished = time.time()
        run = self.store.create_run(
            scenario_id=scenario_id,
            scenario_name=scenario["name"],
            status=result["status"],
            input_data=enriched_input,
            output=result["output"],
            trace=result["trace"],
            started_at=started,
            finished_at=finished,
        )
        self.store.log_event(
            level="info" if result["status"] == "success" else "error",
            source="macc-agent",
            message=f"场景「{scenario['name']}」运行{result['status']}",
            payload={"run_id": run["id"], "nodes": len(result["trace"])},
        )
        return run

    # ------------------------------------------------------------------
    # 聚合大屏 / 能力矩阵
    # ------------------------------------------------------------------
    def overview(self) -> Dict[str, Any]:
        """返回数据管控大屏所需聚合指标。"""
        devices = self.store.list_devices()
        work_orders = self.store.list_work_orders()
        runs = self.store.list_runs(limit=100)
        events = self.store.list_events(limit=8)
        status_counts: Dict[str, int] = {"online": 0, "warning": 0, "critical": 0, "offline": 0}
        for device in devices:
            status_counts[device["status"]] = status_counts.get(device["status"], 0) + 1
        active_orders = [o for o in work_orders if o["status"] not in {"done", "cancelled"}]
        success_runs = [r for r in runs if r["status"] == "success"]
        temperature_series = self._series_points("temperature")
        power_series = self._series_points("power")
        line_map: Dict[str, List[Dict[str, Any]]] = {}
        for device in devices:
            line_map.setdefault(device["line"], []).append(device)
        lines = [
            {
                "name": line,
                "devices": len(items),
                "avg_health": round(sum(d["health"] for d in items) / len(items), 1),
                "alarms": len([d for d in items if d["status"] in {"warning", "critical"}]),
            }
            for line, items in sorted(line_map.items())
        ]
        latest_metrics = self._latest_metrics()
        return {
            "summary": {
                "device_total": len(devices),
                "online": status_counts.get("online", 0),
                "warning": status_counts.get("warning", 0),
                "critical": status_counts.get("critical", 0),
                "active_work_orders": len(active_orders),
                "knowledge_docs": self.store.count_table("industrial_knowledge_docs"),
                "indexed_vectors": self.vector_store.active.count(),
                "scenario_total": self.store.count_table("industrial_scenarios"),
                "run_total": len(runs),
                "agent_success_rate": round(len(success_runs) / len(runs) * 100, 1) if runs else 100.0,
                "avg_health": round(sum(d["health"] for d in devices) / len(devices), 1) if devices else 0,
                "current_power_kw": latest_metrics.get("power", {}).get("value", 0),
                "max_temperature": latest_metrics.get("temperature", {}).get("value", 0),
            },
            "status_counts": status_counts,
            "lines": lines,
            "temperature_series": temperature_series,
            "power_series": power_series,
            "devices": devices,
            "latest_metrics": latest_metrics,
            "work_orders": work_orders[:6],
            "events": events,
            "vector": self.vector_store.status(),
            "mqtt": self.mqtt.status(),
        }

    def _series_points(self, metric: str) -> List[Dict[str, Any]]:
        """将 SQLite 聚合序列转换为前端图表点。"""
        points = []
        for row in self.store.telemetry_series(metric, hours=12):
            points.append(
                {
                    "time": time.strftime("%H:%M", time.localtime(row["ts"])),
                    "avg": round(float(row["avg_value"]), 2),
                    "max": round(float(row["max_value"]), 2),
                }
            )
        return points[-24:]

    def _latest_metrics(self) -> Dict[str, Dict[str, Any]]:
        """提取关键指标最新值。"""
        result: Dict[str, Dict[str, Any]] = {}
        for metric in ["temperature", "vibration", "power", "pressure", "power_factor"]:
            rows = self.store.list_telemetry(metric=metric, limit=1)
            if rows:
                result[metric] = rows[0]
        return result

    def capabilities(self) -> List[Dict[str, str]]:
        """岗位 JD 能力映射矩阵，供前端「能力证明」页展示。"""
        return [
            {
                "area": "UniApp / Vue 多端页面",
                "requirement": "数据管控大屏、管理后台、多端页面适配与效果调优",
                "implementation": "新增 Vue3 + uni-app H5 演示端，包含大屏、后台、Agent 编排、移动巡检页",
                "proof_endpoint": "GET /api/industrial/overview",
            },
            {
                "area": "Python 后端与 CRUD",
                "requirement": "熟练使用 Python 后端语言，独立写 CRUD、完成接口联调",
                "implementation": "FastAPI + SQLite Repository，覆盖设备/工单/知识/场景/运行记录完整 CRUD",
                "proof_endpoint": "GET/POST/PUT/DELETE /api/industrial/devices",
            },
            {
                "area": "MACC / Agent 场景编排",
                "requirement": "独立完成智能体场景编排、工作流串联、业务配置与调用",
                "implementation": "数据库驱动节点/边配置，真实 LangGraph StateGraph 编译执行，保留节点轨迹",
                "proof_endpoint": "POST /api/industrial/scenarios/{id}/run",
            },
            {
                "area": "LangChain / LangGraph 原理",
                "requirement": "理解 State、Node、Edge、条件路由与可观测执行",
                "implementation": "WorkflowState + Node/Edge + conditional_edges，失败降级与逐节点耗时审计",
                "proof_endpoint": "GET /api/industrial/runs/{id}",
            },
            {
                "area": "Milvus / Chroma 向量库",
                "requirement": "搭建与维护 Milvus/Chroma 向量知识库",
                "implementation": "统一 VectorStoreRouter，支持 numpy/Chroma/Milvus Lite 适配、可用性检测、平滑降级与跨后端按需同步",
                "proof_endpoint": "GET /api/industrial/vector-status",
            },
            {
                "area": "RAG 检索与 Prompt 调试",
                "requirement": "完成 RAG 检索、Prompt 调试与知识库内容注入",
                "implementation": "查询响应直接返回命中片段、相似度、最终注入 prompt、后端与 fallback 标记",
                "proof_endpoint": "POST /api/industrial/rag/query",
            },
            {
                "area": "REST API 对接 / 数据上报",
                "requirement": "标准 REST 接口对接，配合数据总线做数据上报与展示",
                "implementation": "REST 报数入口统一写数据总线，指标解析入库并实时驱动大屏",
                "proof_endpoint": "POST /api/industrial/integrations/http-report",
            },
            {
                "area": "MQTT / HTTP 通信",
                "requirement": "了解 MQTT、HTTP 等基础通信概念",
                "implementation": "aiomqtt 真实桥接 + 内置离线模拟总线，Topic/TopicFilter/发布订阅/遥测入库闭环",
                "proof_endpoint": "GET /api/industrial/mqtt/status",
            },
            {
                "area": "测试 / 部署 / 上线验证",
                "requirement": "独立负责模块开发、测试、部署与上线验证",
                "implementation": "pytest 离线测试、Docker Compose、环境样例、健康检查与端到端演示脚本",
                "proof_endpoint": "GET /api/health",
            },
            {
                "area": "系统架构与扩展意识",
                "requirement": "从整体系统视角理解模块定位，遵循架构设计并具备扩展规划",
                "implementation": "分层 API/Service/Core/Store，向量库与 LLM 均可替换，节点类型可扩展",
                "proof_endpoint": "GET /api/industrial/capabilities",
            },
        ]

    # ------------------------------------------------------------------
    # 可选真实 LLM
    # ------------------------------------------------------------------
    def _llm_ready(self) -> bool:
        """检测默认 LLM 是否已配置密钥，避免无密钥环境下产生无效网络调用。"""
        if not self.llm_factory:
            return False
        try:
            default_provider = self.llm_factory.default_provider_name()
            return any(
                item["provider"] == default_provider and item["available"]
                for item in self.llm_factory.available_models()
            )
        except Exception:  # noqa: BLE001 - 配置存储异常时保持离线演示可用
            logger.debug("LLM 可用性检测失败", exc_info=True)
            return False

    def _llm_complete_sync(self, prompt: str) -> str:
        """在工作流同步线程中调用异步 OpenAI 兼容 LLM。"""
        if not self.llm_factory:
            raise RuntimeError("LLM 工厂未配置")

        async def _call() -> str:
            provider = self.llm_factory.get_default()
            response = await provider.generate(
                [Message(role=Role.USER, content=prompt)],
                GenerationConfig(temperature=0.2, max_tokens=700),
            )
            return response.content

        return asyncio.run(_call())
