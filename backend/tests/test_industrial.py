"""工业 MACC 演示域单元测试（全部离线）。"""

from __future__ import annotations

import asyncio
import time
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from app.config import Settings
from app.core.rag.embeddings import MockEmbedder
from app.industrial.mqtt_bus import MQTTBridge
from app.industrial.schemas import DeviceUpdate, KnowledgeDocUpdate, ScenarioUpdate, WorkOrderUpdate
from app.industrial.service import IndustrialService
from app.industrial.store import IndustrialStore
from app.industrial.vector import ChromaVectorBackend, MilvusVectorBackend, NumpyVectorBackend, VectorStoreRouter
from app.industrial.workflow import WorkflowEngine, _validate_http_callback_url


@pytest.fixture()
def industrial_store(tmp_path):
    """创建临时工业库。"""
    store = IndustrialStore(str(tmp_path / "industrial.db"))
    yield store
    store.close()


@pytest.fixture()
def vector_router(tmp_path):
    """创建 numpy 向量路由器。"""
    return VectorStoreRouter(
        embedder=MockEmbedder(64),
        default_backend="numpy",
        numpy_path=str(tmp_path / "vectors.json"),
        chroma_dir=str(tmp_path / "chroma"),
        milvus_uri=str(tmp_path / "milvus.db"),
    )


def test_partial_update_schemas_reject_blank_required_text():
    """局部更新不能把响应模型要求非空的字段改成空字符串。"""
    for schema, field in (
        (DeviceUpdate, "name"),
        (WorkOrderUpdate, "title"),
        (KnowledgeDocUpdate, "title"),
        (KnowledgeDocUpdate, "content"),
        (ScenarioUpdate, "name"),
    ):
        with pytest.raises(ValidationError):
            schema(**{field: ""})


def test_production_cors_disables_private_origin_regex():
    """生产环境只信任显式 CORS_ORIGINS；开发模式保留局域网联调便利。"""
    assert Settings(app_env="development").effective_cors_origin_regex
    assert Settings(app_env="production").effective_cors_origin_regex is None


def test_http_callback_validation_blocks_private_targets_by_default():
    """真实 HTTP 回调默认阻断环回/内网地址，显式配置后才允许内网联调。"""
    for url in ("http://127.0.0.1:9000/hook", "http://192.168.1.10/hook", "http://localhost/hook"):
        with pytest.raises(ValueError):
            _validate_http_callback_url(url, allow_private=False)

    _validate_http_callback_url("http://8.8.8.8/hook", allow_private=False)
    _validate_http_callback_url("http://127.0.0.1:9000/hook", allow_private=True)


def test_industrial_store_crud(industrial_store):
    """设备/遥测/工单/知识/场景/事件均具备真实 CRUD。"""
    device = industrial_store.create_device(
        {
            "name": "测试 CNC",
            "type": "cnc",
            "line": "T线",
            "status": "online",
            "health": 90,
            "metadata": {"vendor": "test"},
        }
    )
    assert device["id"].startswith("dev-")
    assert device["mqtt_topic"].startswith("factory/")

    updated = industrial_store.update_device(device["id"], {"status": "warning", "health": 70})
    assert updated["status"] == "warning"
    assert updated["metadata"]["vendor"] == "test"

    point = industrial_store.add_telemetry(
        device["id"], {"metric": "temperature", "value": 81.5, "unit": "°C"}
    )
    assert point["metric"] == "temperature"
    assert industrial_store.list_telemetry(device_id=device["id"], metric="temperature")

    order = industrial_store.create_work_order(
        {"title": "测试工单", "device_id": device["id"], "priority": "high"}
    )
    assert industrial_store.get_work_order(order["id"])["status"] == "open"
    industrial_store.update_work_order(order["id"], {"status": "done"})
    assert industrial_store.get_work_order(order["id"])["status"] == "done"

    doc = industrial_store.create_knowledge_doc(
        {"title": "测试 SOP", "content": "温度越限时先降载，再检查冷却。", "tags": ["温度"]}
    )
    assert industrial_store.get_knowledge_doc(doc["id"])["tags"] == ["温度"]

    scenario = industrial_store.create_scenario(
        {
            "name": "测试场景",
            "nodes": [{"id": "n1", "type": "trigger", "name": "触发", "config": {}}],
            "edges": [],
        }
    )
    assert industrial_store.get_scenario(scenario["id"])["nodes"][0]["id"] == "n1"

    event = industrial_store.log_event(level="info", source="test", message="测试事件")
    assert event["payload"] == {}
    assert industrial_store.delete_device(device["id"]) is True


def test_numpy_vector_backend_semantic_search(tmp_path):
    """numpy 向量后端可索引、检索、删除并保持确定性。"""
    backend = NumpyVectorBackend(str(tmp_path / "vectors.json"))
    embedder = MockEmbedder(64)
    docs = [
        {"id": "d1", "title": "温度 SOP", "category": "sop", "content": "主轴温度升高时检查冷却和润滑"},
        {"id": "d2", "title": "能耗案例", "category": "case", "content": "夜班空压站联动降低能耗"},
    ]
    backend.add_documents(docs, embedder.embed_documents([d["content"] for d in docs]))
    hits = backend.search(embedder.embed_query("主轴温度高怎么检查"), 2)
    assert hits[0]["doc_id"] == "d1"
    assert hits[0]["score"] > hits[-1]["score"] or len(hits) == 1
    backend.delete_documents(["d1"])
    assert backend.count() == 1


def test_workflow_high_risk_branch(industrial_store, vector_router):
    """LangGraph 场景按高风险分支执行：检索、诊断、工单、MQTT、闭环。"""
    mqtt = MQTTBridge(
        store=industrial_store,
        enabled=False,
        host="localhost",
        port=1883,
        topic_prefix="factory",
        client_id="test",
    )
    engine = WorkflowEngine(
        store=industrial_store,
        vector_store=vector_router,
        mqtt_publish=lambda topic, payload: mqtt.publish(topic, payload),
    )
    industrial_store.create_knowledge_doc(
        {"title": "温度 SOP", "content": "温度超过阈值时降载、检查冷却并创建工单"}
    )
    docs = industrial_store.list_knowledge_docs()
    vector_router.reindex(docs)
    scenario = {
        "id": "sc-test",
        "name": "高风险测试",
        "nodes": [
            {"id": "trigger", "type": "trigger", "name": "触发", "config": {}},
            {"id": "retrieve", "type": "retrieve", "name": "检索", "config": {"top_k": 1}},
            {"id": "diagnose", "type": "llm", "name": "诊断", "config": {}},
            {"id": "risk", "type": "condition", "name": "风险", "config": {"field": "input.value", "operator": "gte", "value": 75, "true_branch": "high", "false_branch": "normal"}},
            {"id": "order", "type": "action", "name": "工单", "config": {"action": "create_work_order"}},
            {"id": "normal", "type": "action", "name": "通知", "config": {"action": "notify"}},
            {"id": "finish", "type": "end", "name": "结束", "config": {}},
        ],
        "edges": [
            {"source": "trigger", "target": "retrieve"},
            {"source": "retrieve", "target": "diagnose"},
            {"source": "diagnose", "target": "risk"},
            {"source": "risk", "target": "order", "condition": "high"},
            {"source": "risk", "target": "normal", "condition": "normal"},
            {"source": "order", "target": "finish"},
            {"source": "normal", "target": "finish"},
        ],
    }
    result = engine.run(
        scenario,
        {"device_id": "dev-x", "device_name": "测试设备", "metric": "temperature", "value": 88, "query": "温度异常"},
    )
    assert result["status"] == "success"
    node_ids = [item["node_id"] for item in result["trace"]]
    assert "order" in node_ids
    assert "normal" not in node_ids
    assert result["output"]["work_order"]["priority"] in {"high", "urgent", "medium", "low"}
    assert industrial_store.list_work_orders()


def test_workflow_multiple_condition_nodes_keep_independent_branch_mappings(industrial_store, vector_router):
    """多个条件节点串联时，每个节点都使用自己的分支映射。"""
    mqtt = MQTTBridge(
        store=industrial_store,
        enabled=False,
        host="localhost",
        port=1883,
        topic_prefix="factory",
        client_id="test",
    )
    engine = WorkflowEngine(
        store=industrial_store,
        vector_store=vector_router,
        mqtt_publish=lambda topic, payload: mqtt.publish(topic, payload),
    )
    scenario = {
        "id": "sc-two-conditions",
        "name": "双条件路由",
        "nodes": [
            {"id": "trigger", "type": "trigger", "name": "触发", "config": {}},
            {"id": "cond1", "type": "condition", "name": "条件一", "config": {"field": "input.value", "operator": "gte", "value": 75, "true_branch": "first", "false_branch": "other"}},
            {"id": "cond2", "type": "condition", "name": "条件二", "config": {"field": "input.value", "operator": "gte", "value": 80, "true_branch": "second", "false_branch": "other"}},
            {"id": "wrong_first", "type": "action", "name": "错误默认一", "config": {"action": "notify"}},
            {"id": "wrong_second", "type": "action", "name": "错误默认二", "config": {"action": "notify"}},
            {"id": "finish", "type": "end", "name": "结束", "config": {}},
        ],
        "edges": [
            {"source": "trigger", "target": "cond1"},
            {"source": "cond1", "target": "cond2", "condition": "first"},
            {"source": "cond1", "target": "wrong_first"},
            {"source": "cond2", "target": "finish", "condition": "second"},
            {"source": "cond2", "target": "wrong_second"},
            {"source": "wrong_first", "target": "finish"},
            {"source": "wrong_second", "target": "finish"},
        ],
    }

    result = engine.run(scenario, {"value": 88, "device_name": "测试设备"})

    assert result["status"] == "success"
    node_ids = [item["node_id"] for item in result["trace"]]
    assert "cond2" in node_ids
    assert "finish" in node_ids
    assert "wrong_first" not in node_ids
    assert "wrong_second" not in node_ids


def test_workflow_graph_failure_does_not_execute_side_effect_nodes(industrial_store, vector_router, monkeypatch):
    """图编译/执行失败时不会退化执行条件外的工单、MQTT 等副作用节点。"""
    mqtt = MQTTBridge(
        store=industrial_store,
        enabled=False,
        host="localhost",
        port=1883,
        topic_prefix="factory",
        client_id="test",
    )
    engine = WorkflowEngine(
        store=industrial_store,
        vector_store=vector_router,
        mqtt_publish=lambda topic, payload: mqtt.publish(topic, payload),
    )

    def broken_compile(nodes, edges):
        raise RuntimeError("broken graph")

    monkeypatch.setattr(engine, "_compile_graph", broken_compile)
    scenario = {
        "id": "sc-broken",
        "name": "失败保护",
        "nodes": [
            {"id": "trigger", "type": "trigger", "name": "触发", "config": {}},
            {"id": "order", "type": "action", "name": "工单", "config": {"action": "create_work_order"}},
        ],
        "edges": [{"source": "trigger", "target": "order"}],
    }

    result = engine.run(scenario, {"device_name": "测试设备", "value": 90})

    assert result["status"] == "failed"
    assert result["trace"][0]["node_id"] == "__graph__"
    assert industrial_store.list_work_orders() == []


def test_industrial_service_seed_overview_and_rag(tmp_path, vector_router):
    """服务端到端种子数据、RAG 与聚合大屏离线可用。"""
    store = IndustrialStore(str(tmp_path / "service.db"))
    mqtt = MQTTBridge(
        store=store,
        enabled=False,
        host="localhost",
        port=1883,
        topic_prefix="factory",
        client_id="test",
    )
    service = IndustrialService(
        settings=Settings(),
        store=store,
        vector_store=vector_router,
        mqtt_bridge=mqtt,
        llm_factory=None,
    )
    try:
        assert len(store.list_devices()) == 5
        assert len(store.list_knowledge_docs()) == 7
        rag = service.rag_query(query="空压机高温怎么排查", top_k=2)
        assert rag["hits"]
        assert "知识库上下文" in rag["prompt"]
        assert rag["llm_mode"] == "offline_mock"
        overview = service.overview()
        assert overview["summary"]["device_total"] == 5
        assert overview["temperature_series"]
        scenario = store.list_scenarios()[0]
        device = store.list_devices()[0]
        run = service.run_scenario(
            scenario["id"],
            {"device_id": device["id"], "metric": "temperature", "value": 82, "alarm": "温度越限"},
        )
        assert run["status"] == "success"
        assert len(run["trace"]) >= 5
    finally:
        store.close()


def test_industrial_service_refreshes_stale_demo_telemetry(tmp_path, vector_router):
    """已有演示库重启时，如果趋势数据过期，会补齐近 12 小时遥测。"""
    store = IndustrialStore(str(tmp_path / "stale-service.db"))
    mqtt = MQTTBridge(
        store=store,
        enabled=False,
        host="localhost",
        port=1883,
        topic_prefix="factory",
        client_id="test",
    )
    IndustrialService(
        settings=Settings(),
        store=store,
        vector_store=vector_router,
        mqtt_bridge=mqtt,
        llm_factory=None,
    )
    try:
        before_count = len(store.list_telemetry(limit=10000))
        stale_ts = time.time() - 8 * 3600
        store.execute("UPDATE industrial_telemetry SET created_at=?", (stale_ts,))

        IndustrialService(
            settings=Settings(),
            store=store,
            vector_store=vector_router,
            mqtt_bridge=mqtt,
            llm_factory=None,
        )

        points = store.list_telemetry(limit=10000)
        assert len(points) > before_count
        assert points[0]["created_at"] > time.time() - 3600
    finally:
        store.close()


def test_industrial_rag_uses_real_llm_when_credentials_available(tmp_path, vector_router):
    """配置密钥后，RAG 用同一注入 Prompt 调用真实 LLM，并标记 real_llm。"""
    store = IndustrialStore(str(tmp_path / "real-llm-service.db"))
    mqtt = MQTTBridge(
        store=store,
        enabled=False,
        host="localhost",
        port=1883,
        topic_prefix="factory",
        client_id="test",
    )

    class FakeFactory:
        def __init__(self):
            self.prompts = []

        def default_provider_name(self):
            return "fake"

        def available_models(self):
            return [{"provider": "fake", "available": True}]

        def get_default(self):
            return self

        async def generate(self, messages, config):
            self.prompts.append(messages[0].content)
            return SimpleNamespace(content="真实模型回答")

    fake_factory = FakeFactory()
    service = IndustrialService(
        settings=Settings(),
        store=store,
        vector_store=vector_router,
        mqtt_bridge=mqtt,
        llm_factory=fake_factory,
    )
    try:
        rag = service.rag_query(query="空压机高温怎么排查", top_k=2, use_real_llm=True)
        assert rag["llm_mode"] == "real_llm"
        assert rag["answer"] == "真实模型回答"
        assert "知识库上下文" in fake_factory.prompts[0]
    finally:
        store.close()


@pytest.mark.skipif(not ChromaVectorBackend.available(), reason="chromadb 可选依赖未安装")
def test_rag_lazy_syncs_chroma_when_user_switches_backend(tmp_path, vector_router):
    """默认 numpy 启动后切换到 Chroma 查询时，会按需同步而不是返回空结果。"""
    store = IndustrialStore(str(tmp_path / "lazy-sync-service.db"))
    mqtt = MQTTBridge(
        store=store,
        enabled=False,
        host="localhost",
        port=1883,
        topic_prefix="factory",
        client_id="test",
    )
    service = IndustrialService(
        settings=Settings(),
        store=store,
        vector_store=vector_router,
        mqtt_bridge=mqtt,
        llm_factory=None,
    )
    try:
        assert vector_router.active_backend == "numpy"
        chroma_backend, _ = vector_router.backend("chroma")
        assert chroma_backend.count() == 0
        rag = service.rag_query(query="空压机高温怎么排查", top_k=2, backend="chroma", use_real_llm=False)
        assert rag["backend"] == "chroma"
        assert rag["hits"]
        assert chroma_backend.count() == len(store.list_knowledge_docs())
    finally:
        store.close()


def test_http_report_ingests_metrics(industrial_store):
    """标准 REST 报数会进入统一数据总线并转换成遥测点。"""
    device = industrial_store.create_device({"name": "REST 设备", "type": "cnc", "line": "T线"})
    mqtt = MQTTBridge(
        store=industrial_store,
        enabled=False,
        host="localhost",
        port=1883,
        topic_prefix="factory",
        client_id="test",
    )
    result = mqtt.ingest_http_report(
        "MES-TEST",
        {
            "device_id": device["id"],
            "metrics": {"temperature": 81.2, "vibration": "3.4", "bad": "not-a-number"},
            "units": {"temperature": "°C", "vibration": "mm/s"},
        },
    )
    assert result["ingested_metrics"] == 2
    points = industrial_store.list_telemetry(device_id=device["id"])
    assert {p["metric"] for p in points} == {"temperature", "vibration"}
    assert industrial_store.list_events(source="MES-TEST")


@pytest.mark.asyncio
async def test_mqtt_publish_inside_fastapi_event_loop_does_not_deadlock(industrial_store):
    """真实 broker 模式下，在 FastAPI 事件循环里发布会异步派发而非阻塞等待。"""
    mqtt = MQTTBridge(
        store=industrial_store,
        enabled=True,
        host="localhost",
        port=1883,
        topic_prefix="factory",
        client_id="test",
    )
    published = asyncio.Event()

    class FakeClient:
        async def publish(self, topic, message, retain=False):
            assert topic == "factory/test"
            assert retain is False
            published.set()

    mqtt._client = FakeClient()
    mqtt._connected = True
    mqtt._loop = asyncio.get_running_loop()

    result = mqtt.publish("factory/test", {"value": 1})
    assert result["mode"] == "real"
    assert result["delivered"] is True
    await asyncio.wait_for(published.wait(), timeout=1)


def test_vector_router_auto_uses_selected_active_backend(tmp_path):
    """RAG 请求传 auto 时使用当前 active 后端，而不是误降级。"""
    router = VectorStoreRouter(
        embedder=MockEmbedder(64),
        default_backend="numpy",
        numpy_path=str(tmp_path / "vectors.json"),
        chroma_dir=str(tmp_path / "chroma"),
        milvus_uri=str(tmp_path / "milvus.db"),
    )
    backend, fallback = router.backend("auto")
    assert backend is router.active
    assert fallback is False


@pytest.mark.skipif(not ChromaVectorBackend.available(), reason="chromadb 未安装")
def test_chroma_vector_backend_roundtrip(tmp_path):
    """真实 Chroma 适配层可增删查（可选依赖存在时运行）。"""
    backend = ChromaVectorBackend(str(tmp_path / "chroma"))
    embedder = MockEmbedder(64)
    docs = [
        {"id": "c1", "title": "高温 SOP", "category": "sop", "content": "排气温度高检查冷却水与润滑油"},
        {"id": "c2", "title": "能耗案例", "category": "case", "content": "夜班空压站联动节能"},
    ]
    backend.add_documents(docs, embedder.embed_documents([d["content"] for d in docs]))
    hits = backend.search(embedder.embed_query("排气温度高"), 1)
    assert backend.count() == 2
    assert hits[0]["doc_id"] == "c1"
    backend.delete_documents(["c1"])
    assert backend.count() == 1


@pytest.mark.skipif(not MilvusVectorBackend.available(), reason="pymilvus/milvus-lite 未安装")
def test_milvus_vector_backend_roundtrip(tmp_path):
    """真实 Milvus Lite 适配层可增删查（可选依赖存在时运行）。"""
    backend = MilvusVectorBackend(str(tmp_path / "milvus.db"), dimension=64)
    embedder = MockEmbedder(64)
    docs = [
        {"id": "m1", "title": "高温 SOP", "category": "sop", "content": "排气温度高检查冷却水与润滑油"},
        {"id": "m2", "title": "能耗案例", "category": "case", "content": "夜班空压站联动节能"},
    ]
    backend.add_documents(docs, embedder.embed_documents([d["content"] for d in docs]))
    hits = backend.search(embedder.embed_query("排气温度高"), 1)
    assert backend.count() == 2
    assert hits[0]["doc_id"] == "m1"
    backend.delete_documents(["m1"])
    assert backend.count() == 1
    backend.close()
